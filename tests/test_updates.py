"""Check for updates and Install update, with a pretend GitHub (fake_github.py). The real installer is tested on Windows
by windows/smoke_test.py."""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from fake_github import FakeGitHub
from lscdj import __version__, runtime, updates
from lscdj.app import App

TOKEN = "update-test-token"
SETUP = b"MZ" + bytes(range(256)) * 4000                               # 1 MB


@pytest.fixture
def github(in_tmp, monkeypatch):
    with FakeGitHub() as g:
        monkeypatch.setattr(updates, "API", g.url)
        yield g


@pytest.fixture
def app(github):
    runtime.reset()
    runtime.set_logging(False)
    a = App(port=0, token=TOKEN, host="127.0.0.1").start()
    a.installed = True
    yield a
    a.shut_down()
    runtime.reset()
    runtime.set_logging(True)


def post(a, path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{a.port}{path}?k={TOKEN}", data=json.dumps(body or {}).encode())
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def ended(a):
    end = time.monotonic() + 20
    while a.jobs.busy() and time.monotonic() < end:
        time.sleep(0.02)
    return a.jobs.job


# ---------------------------------------------------------------- is there a newer version?
def test_check(github):
    github.release("3.0.0", "**New**\n- A real Windows program", SETUP)
    assert updates.check("3.0.0") is None and updates.check("3.0.1") is None
    github.release("3.9.0", "**New**\n- Rekordbox", SETUP)
    github.release("3.10.0", "**Fixed**\n- A bug", SETUP)              # 3.10 is newer than 3.9
    found = updates.check("3.0.0")
    assert found["version"] == "3.10.0" and found["installer"]["name"] == "LSC-DJ-Sync-Setup-3.10.0.exe"
    assert found["page"].endswith("/releases/tag/V3.10.0")
    assert found["notes"].index("## 3.10.0") < found["notes"].index("A bug") < found["notes"].index("## 3.9.0")
    assert "Windows program" not in found["notes"] and "# Changelog" not in found["notes"].replace("##", "")
    sent = {k.lower(): v for k, v in github.requests[-1][1].items()}
    assert sent["user-agent"] == "LSC-DJ-Sync" and "authorization" not in sent


def test_only_finished_versions_with_an_installer(github):
    github.release("3.1.0", setup=SETUP)
    github.release("3.2.0", setup=SETUP, draft=True)
    github.release("3.3.0", setup=SETUP, prerelease=True)
    github.release("3.4.0")                                            # published by hand, without the installer
    github.release("3.5.0", setup=SETUP)["assets"][0]["digest"] = None   # can't be checked after downloading
    github.release("3.6.0", setup=SETUP)["assets"][0]["name"] = "..\\evil.exe"
    github.release("9.9.9", setup=SETUP, tag_name="nightly")
    assert updates.check("3.0.0")["version"] == "3.1.0" and updates.check("3.1.0") is None


@pytest.mark.parametrize("status, text", [(404, "private"), (403, "in an hour"), (500, "500")])
def test_github_refuses(github, status, text):
    github.status = status
    with pytest.raises(updates.UpdateError, match=text):
        updates.check()


def test_no_internet_or_a_strange_answer(github, monkeypatch):
    github.releases = {"message": "hello"}
    with pytest.raises(updates.UpdateError, match="could not be read"):
        updates.check()
    monkeypatch.setattr(updates, "API", "http://127.0.0.1:9")          # nothing listens there
    with pytest.raises(updates.UpdateError, match="connected to the internet"):
        updates.check()


# ---------------------------------------------------------------- downloading
def test_download(github):
    github.release("3.1.0", setup=SETUP)
    part = []
    path = updates.download(updates.check("3.0.0")["installer"], on_progress=part.append)
    with open(path, "rb") as f:
        assert f.read() == SETUP
    assert part == sorted(part) and part[-1] == 1.0 and len(part) > 2
    updates.clean_up()
    assert os.listdir("update") == []


@pytest.mark.parametrize("wrong", [SETUP[:-1], SETUP + b"x", SETUP[:-1] + b"x", b""],
                         ids=["too short", "too long", "changed", "empty"])      # Windows allows no long names here
def test_a_damaged_download_is_never_kept(github, wrong):
    github.release("3.1.0", setup=SETUP)
    github.files["/LSC-DJ-Sync-Setup-3.1.0.exe"] = wrong
    with pytest.raises(updates.UpdateError, match="not installed"):
        updates.download(updates.check("3.0.0")["installer"])
    assert os.listdir("update") == []


def test_cancel(github):
    github.release("3.1.0", setup=SETUP)
    stop = threading.Event()
    with pytest.raises(updates.UpdateError, match="cancelled"):
        updates.download(updates.check("3.0.0")["installer"], stop, lambda part: stop.set())
    assert os.listdir("update") == []


# ---------------------------------------------------------------- starting the installer
def test_start_installer(in_tmp, monkeypatch):
    started = []
    real = subprocess.Popen

    def popen(sleep):
        def start(cmd, env):
            started.append((cmd, env))
            return real([sys.executable, "-c", f"import time; time.sleep({sleep}); raise SystemExit(5)"])
        return start
    monkeypatch.setattr(subprocess, "Popen", popen(4))
    updates.start_installer(os.path.join("update", "setup.exe"))        # still runs after 2 s: fine
    cmd, env = started[0]
    assert os.path.isabs(cmd[0]) and {"/SILENT", "/UPDATE=1"} <= set(cmd) and env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
    monkeypatch.setattr(subprocess, "Popen", popen(0))
    with pytest.raises(updates.UpdateError, match=r"\(5\).*releases"):
        updates.start_installer("setup.exe")
    monkeypatch.setattr(subprocess, "Popen", real)
    with pytest.raises(updates.UpdateError, match="did not start"):
        updates.start_installer("does-not-exist.exe")


# ---------------------------------------------------------------- the buttons in the app
def test_the_buttons(app, github, monkeypatch):
    started = []
    monkeypatch.setattr(updates, "start_installer", started.append)
    assert post(app, "/api/job/update") == (409, {"error": "Click Check for updates first."})
    assert post(app, "/api/update/check") == (200, {"ok": True, "update": None})
    github.release("99.0.0", "**New**\n- Something", SETUP)
    code, answer = post(app, "/api/update/check")
    assert code == 200 and answer["update"]["version"] == "99.0.0" and answer["update"]["bytes"] == len(SETUP)
    assert answer["update"]["notes"].startswith("## 99.0.0") and "installer" not in answer["update"]
    assert not app.quit_event.is_set()
    assert post(app, "/api/job/update")[0] == 200
    job = ended(app)
    assert job.state == "done" and job.progress == 1.0 and started == [os.path.join("update", "LSC-DJ-Sync-Setup-99.0.0.exe")]
    assert app.quit_event.is_set()                                     # the program closes for the installer


def test_when_it_goes_wrong_the_program_stays_open(app, github, monkeypatch):
    github.release("99.0.0", setup=SETUP)
    post(app, "/api/update/check")
    github.files.clear()
    post(app, "/api/job/update")
    job = ended(app)
    assert job.state == "error" and "releases" in job.error and not app.quit_event.is_set()
    github.status = 404
    code, answer = post(app, "/api/update/check")
    assert code == 409 and "private" in answer["error"]


def test_not_during_a_show_and_not_with_start_bat(app, github, monkeypatch):
    github.release("99.0.0", setup=SETUP)
    post(app, "/api/update/check")
    monkeypatch.setattr(app.show, "busy", lambda: True)
    code, answer = post(app, "/api/job/update")
    assert code == 409 and "Stop the show first" in answer["error"]
    monkeypatch.setattr(app.show, "busy", lambda: False)
    app.installed = False
    assert post(app, "/api/job/update")[0] == 409 and not app.quit_event.is_set()


def test_the_version_can_be_compared():
    assert updates.numbers(__version__) > (3, 0, 0)
