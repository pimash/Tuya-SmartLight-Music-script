"""rekordbox in the app: the page, reading the library, the show and the analysis of a recording."""
import json
import time

import pytest

import fake_rekordbox as fake
import synth
from lscdj.report import analyze_file, summarize
from test_app import TOKEN, get, post, state, wait_job, web  # noqa: F401 (web is a fixture)

SR = synth.SR


@pytest.fixture(scope="module")
def track():
    return fake.track(1, 128.0)


@pytest.fixture
def library(tmp_path, track):
    lib = fake.Library(tmp_path / "rb")
    lib.add("1001", "Track <b>1</b>", track[0], track[1], fake.PHRASES, artist="Someone")
    lib.save()
    yield lib
    lib.close()


def page(a):
    code, body = get(a, f"/api/rekordbox?k={TOKEN}")
    assert code == 200
    return json.loads(body)


def test_page_without_and_with_a_library(web, in_tmp, library, monkeypatch):
    monkeypatch.setenv("APPDATA", str(in_tmp / "nothing"))
    monkeypatch.setenv("HOME", str(in_tmp / "nothing"))
    assert get(web, "/api/rekordbox")[0] == 403
    j = page(web)
    assert not j["found"] and "No rekordbox library was found" in j["error"]
    assert post(web, "/api/job/rekordbox", {})[0] == 200
    job = wait_job(web)
    assert job["state"] == "error" and "No rekordbox library was found" in job["error"]
    # the folder, or the file in it, as copied from the Windows Explorer
    assert post(web, "/api/settings", {"rekordbox_folder": f'"{library.folder}/master.db"'})[0] == 200
    assert state(web)["settings"]["rekordbox_folder"] == str(library.folder)
    assert post(web, "/api/settings", {"rekordbox_folder": 5})[0] == 400
    assert post(web, "/api/settings", {"rekordbox": "yes"})[0] == 400
    assert {k: page(web)[k] for k in ("found", "tracks", "ready", "new", "missing")} == \
        {"found": True, "tracks": 1, "ready": 0, "new": 1, "missing": 0}
    assert post(web, "/api/job/rekordbox", {})[0] == 200
    job = wait_job(web)
    assert job["state"] == "done" and job["progress"] == 1.0 and job["result"]["ready"] == 1, job
    assert page(web)["new"] == 0


def test_show_and_analysis_name_the_track(web, in_tmp, library, track):
    synth.write_wav("set.wav", track[0][SR * 20:SR * 60])
    post(web, "/api/settings", {"rekordbox_folder": str(library.folder)})
    post(web, "/api/job/rekordbox", {})
    assert wait_job(web)["state"] == "done"
    # the analysis
    assert post(web, "/api/job/analyze", {"path": str(in_tmp / "set.wav")})[0] == 200
    job = wait_job(web)
    assert job["state"] == "done", job["error"]
    assert job["result"]["summary"]["tracks"] == ["Someone - Track <b>1</b>"]
    assert "Track <b>1<\\/b>" in (in_tmp / "set.lightshow.html").read_text(encoding="utf-8")
    # the show tells the page what it knows
    assert post(web, "/api/show/start", {"sim": True, "file": str(in_tmp / "set.wav")})[0] == 200
    ver, info, end = 0, None, time.monotonic() + 15
    while time.monotonic() < end and not (info and info["ready"]):
        ver, data = web.wait_snapshot(ver, 1.0)
        info = json.loads(data).get("rekordbox")
    assert info["ready"] and not info["error"]
    assert post(web, "/api/job/rekordbox", {})[0] == 409                  # not during a show
    assert post(web, "/api/show/stop", {})[0] == 200


# ----------------------------------------------------------------------------- without the app
def test_analysis_with_rekordbox_switched_off(in_tmp, library, track):
    synth.write_wav("set.wav", track[0][SR * 20:SR * 85])
    cfg = {"rekordbox_folder": str(library.folder)}
    on, off = (analyze_file("set.wav", rekordbox={**cfg, "rekordbox": use}) for use in (True, False))
    assert on["meta"]["rekordbox"] and "DROP (rekordbox)" in [e["text"][:16] for e in on["events"]]
    assert len(summarize(on)["tracks"]) == 1 and abs(summarize(on)["drop_times"][0] - 55.0) < 0.2
    assert not off["meta"]["rekordbox"] and not summarize(off)["tracks"]
