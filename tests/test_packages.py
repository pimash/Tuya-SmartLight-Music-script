"""Installing what is missing at the start (instead of a separate install step)."""
import os
import subprocess
import sys
import time

import pytest

from conftest import ROOT
from lscdj import packages


def test_requirements_are_read():
    reqs = dict(packages.parse())
    assert set(reqs) == {"numpy", "tinytuya", "soundcard", "cryptography", "qrcode", "imageio-ffmpeg"}
    assert reqs["tinytuya"] == "1.13"
    assert packages.OPTIONAL < set(reqs)


def test_needed_sees_missing_and_old_packages():
    assert packages.needed([("numpy", ""), ("numpy", "1.0"), ("json", "")]) == []        # json: no package data
    assert packages.needed([("no-such-package-x", "1"), ("numpy", "999.1")]) == ["no-such-package-x", "numpy"]


@pytest.mark.parametrize("before,after,pip_ok,starts,installs", [
    ([], [], True, True, 0),
    (["numpy", "qrcode"], [], True, True, 1),
    (["numpy"], ["numpy"], False, False, 1),            # offline the first time: can't start, says why
    (["qrcode"], ["qrcode"], False, True, 1),           # only the optional one: start anyway
])
def test_ensure(monkeypatch, before, after, pip_ok, starts, installs):
    state = {"needed": before, "n": 0}

    def install():
        state["n"] += 1
        state["needed"] = after
        return pip_ok
    monkeypatch.setattr(packages, "needed", lambda: state["needed"])
    monkeypatch.setattr(packages, "install", install)
    lines = []
    assert packages.ensure(out=lines.append) is starts and state["n"] == installs
    assert bool(lines) == bool(installs)
    if not starts:
        assert "numpy is still missing" in lines[-1]


def test_the_launcher_can_install_before_anything_is_there():
    """lscdj.packages must not need numpy: it is what installs it."""
    code = ("import sys; sys.modules['numpy'] = sys.modules['tinytuya'] = None; "
            f"sys.path.insert(0, {ROOT!r}); import lscdj.packages as p; print(p.parse()[0][0])")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(os.name != "nt", reason="start.bat is for Windows")
def test_start_bat_opens_the_app(tmp_path):
    """Double-clicking start.bat, also in a folder with a space and an &: installs what is missing and starts."""
    import json
    import shutil
    import socket
    import urllib.request
    folder = tmp_path / "LSC & DJ"
    shutil.copytree(os.path.join(ROOT, "lscdj"), folder / "lscdj", ignore=shutil.ignore_patterns("__pycache__"))
    for f in ("lsc_dj.py", "start.bat", "requirements.txt"):
        shutil.copy(os.path.join(ROOT, f), folder / f)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # Not to a pipe: Windows gives it 4096 bytes, and pip stops halfway when nobody reads more than that.
    log = tmp_path / "output.txt"
    with open(log, "wb") as f:
        p = subprocess.Popen([str(folder / "start.bat"), "--no-window", "--web-port", str(port)],
                             stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
    try:
        end = time.monotonic() + 150
        while True:
            try:
                token = json.loads((folder / "settings.json").read_text())["web_token"]
                req = urllib.request.Request(f"http://127.0.0.1:{port}/api/quit?k={token}", data=b"{}", method="POST")
                with urllib.request.urlopen(req, timeout=5) as r:
                    assert r.status == 200
                break
            except (OSError, ValueError, KeyError):
                assert p.poll() is None and time.monotonic() < end, \
                    "start.bat did not start the app:\n" + log.read_text(errors="replace")
                time.sleep(0.5)
        assert p.wait(timeout=30) == 0 and "Stopped." in log.read_text(errors="replace")
    finally:
        if p.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
