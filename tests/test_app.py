"""The app (the window with buttons): its web server, the lamp list, calibration, the show and the jobs."""
import json
import os
import socket
import threading
import time
import types
import urllib.error
import urllib.request

import pytest

import film
import synth
from fake_lamp import FakeLamp
from lscdj import app as appmod
from lscdj import runtime
from lscdj.app import App, _is_local, position_names, update_lamps
from lscdj.audio import ffmpeg_exe

TOKEN = "app-test-token"
KEY_A, KEY_B, KEY_C = "aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb", "cccccccccccccccc"


def lamps_file(path, lamps=None):
    lamps = lamps if lamps is not None else [
        {"name": "lamp A", "id": "id-a", "key": KEY_A, "ip": "192.168.1.41", "version": "3.3"},
        {"name": "lamp B", "id": "id-b", "key": KEY_B, "ip": "192.168.1.42", "version": "3.3"},
        {"name": "lamp C", "id": "id-c", "key": KEY_C, "ip": "192.168.1.43", "version": "3.5"},
    ]
    path.joinpath("lamps.json").write_text(json.dumps(lamps), encoding="utf-8")
    return lamps


def read_lamps(path):
    return json.loads(path.joinpath("lamps.json").read_text(encoding="utf-8"))


@pytest.fixture
def web(in_tmp):
    runtime.reset()
    runtime.set_logging(False)
    a = App(port=0, token=TOKEN, host="127.0.0.1").start()
    yield a
    a.show.stop()
    a.jobs.cancel()
    a.ident.release(calm=False)
    runtime.stop()
    a.stop()
    runtime.reset()
    runtime.set_logging(True)


def get(a, path):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{a.port}{path}", timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def post(a, path, body=None, token=True):
    sep = "&" if "?" in path else "?"
    url = f"http://127.0.0.1:{a.port}{path}" + (f"{sep}k={TOKEN}" if token else "")
    req = urllib.request.Request(url, data=json.dumps(body if body is not None else {}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def state(a):
    code, body = get(a, f"/api/app?k={TOKEN}")
    assert code == 200
    return json.loads(body)


def wait_job(a, timeout=60):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        job = state(a)["job"]
        if job and job["state"] != "running":
            return job
        time.sleep(0.1)
    raise AssertionError("job did not finish")


# ---------------------------------------------------------------- pages and the key
def test_pages_and_key(web):
    code, body = get(web, "/")
    page = body.decode()
    assert code == 200 and "Set positions" in page
    for ph in ("__THEMES__", "__STYLES__", "__DP_MODES__", "__REGIONS__", "__VERSION__"):
        assert ph not in page
    assert get(web, "/live")[0] == 200                       # the phone dashboard
    assert get(web, "/api/app")[0] == 403
    assert get(web, "/api/app?k=wrong")[0] == 403
    assert post(web, "/api/show/start", {}, token=False)[0] == 403
    assert post(web, "/api/quit", {}, token=False)[0] == 403
    assert state(web)["show"]["running"] is False


def test_only_this_pc_may_change_things():
    def handler(ip):
        return types.SimpleNamespace(client_address=(ip, 50000))
    assert _is_local(handler("127.0.0.1")) and _is_local(handler("::1"))
    assert not _is_local(handler("192.168.1.20")) and not _is_local(handler("10.0.0.5"))


def test_state_never_contains_keys(web, in_tmp):
    lamps_file(in_tmp)
    (in_tmp / "tinytuya.json").write_text(json.dumps({"apiKey": "my-access-id", "apiSecret": "my-SECRET",
                                                      "apiRegion": "eu"}), encoding="utf-8")
    s = state(web)
    raw = json.dumps(s)
    assert KEY_A not in raw and KEY_B not in raw and "my-SECRET" not in raw
    assert [l["name"] for l in s["lamps"]] == ["lamp A", "lamp B", "lamp C"]
    assert all(l["has_key"] for l in s["lamps"])
    assert s["tuya"] == {"access_id": "my-access-id", "region": "eu"}
    assert s["settings"]["style"] == "mix" and s["settings"]["latency_ms"] == 100     # defaults


# ---------------------------------------------------------------- settings
def test_settings_are_validated(web, in_tmp):
    assert post(web, "/api/settings", {"style": "wild", "gamma": 2, "safe": True, "latency_ms": 120.4})[0] == 200
    cfg = json.loads((in_tmp / "settings.json").read_text())
    assert cfg["style"] == "wild" and cfg["gamma"] == 2 and cfg["safe"] is True and cfg["latency_ms"] == 120
    assert post(web, "/api/settings", {"gamma": 9})[0] == 400
    assert post(web, "/api/settings", {"style": "disco"})[0] == 400
    assert post(web, "/api/settings", {"web_token": "x"})[0] == 400      # not settable from the page
    assert post(web, "/api/settings", {"safe": "yes"})[0] == 400


def test_set_without_a_show_saves_for_next_time(web, in_tmp):
    code, j = post(web, "/api/set", {"latency_delta": 10, "theme": "neon"})
    assert code == 200 and j["applied"] == "saved"
    cfg = json.loads((in_tmp / "settings.json").read_text())
    assert cfg["latency_ms"] == 110 and cfg["theme"] == "neon"
    code, j = post(web, "/api/set", {"pause": True})
    assert code == 409 and "Start the show" in j["error"]
    code, j = post(web, "/api/set", {"latency_half_beat": True})          # needs the tempo of a running show
    assert code == 409 and "timing test" in j["error"]


# ---------------------------------------------------------------- lamps
def test_save_lamps_keeps_keys(web, in_tmp):
    lamps_file(in_tmp)
    new = [{"id": "id-c", "name": "Left", "ip": "192.168.1.50", "enabled": True, "delay_ms": 20},
           {"id": "id-a", "name": "Middle", "ip": "192.168.1.41", "enabled": True, "delay_ms": 0},
           {"id": "id-b", "name": "Right", "ip": "", "enabled": False, "delay_ms": 0}]
    code, j = post(web, "/api/lamps", {"lamps": new})
    assert code == 200 and [l["name"] for l in j["lamps"]] == ["Left", "Middle", "Right"]
    saved = read_lamps(in_tmp)
    assert [l["id"] for l in saved] == ["id-c", "id-a", "id-b"]
    assert [l["key"] for l in saved] == [KEY_C, KEY_A, KEY_B]
    assert saved[0]["ip"] == "192.168.1.50" and saved[0]["delay_ms"] == 20 and saved[2]["enabled"] is False
    bad_ip = [dict(new[0], ip="192.168.1.300")] + new[1:]
    assert post(web, "/api/lamps", {"lamps": bad_ip})[0] == 400
    assert post(web, "/api/lamps", {"lamps": new[:2]})[0] == 400            # a lamp is missing
    assert post(web, "/api/lamps", {"lamps": [dict(new[0], name="  ")] + new[1:]})[0] == 400
    assert read_lamps(in_tmp) == saved                                      # nothing changed by bad requests


def test_update_lamps_rejects_other_ids():
    cur = [{"id": "a", "key": "k"}, {"id": "b", "key": "k"}]
    with pytest.raises(ValueError):
        update_lamps(cur, [{"id": "a"}, {"id": "x"}])
    with pytest.raises(ValueError):
        update_lamps(cur, [{"id": "a"}, {"id": "a"}])


def test_position_names():
    assert position_names(3) == ["Left", "Middle", "Right"]
    assert position_names(2) == ["Left", "Right"]
    assert position_names(4)[0] == "Lamp 1 (left)" and position_names(4)[-1] == "Lamp 4 (right)"


def test_calibration_sets_order_and_names(web, in_tmp):
    lamps_file(in_tmp)
    # lamp C stands left, lamp A in the middle; lamp B was not seen
    code, j = post(web, "/api/lamps/positions", {"places": [["id-a", 1], ["id-c", 0]], "of": 3, "rename": True})
    assert code == 200
    saved = read_lamps(in_tmp)
    assert [(l["id"], l["name"]) for l in saved] == [("id-c", "Left"), ("id-a", "Middle"), ("id-b", "lamp B")]
    assert [l["key"] for l in saved] == [KEY_C, KEY_A, KEY_B]
    # without renaming only the order changes
    post(web, "/api/lamps/positions", {"places": [["id-b", 0], ["id-c", 1], ["id-a", 2]], "of": 3, "rename": False})
    assert [(l["id"], l["name"]) for l in read_lamps(in_tmp)] == [("id-b", "lamp B"), ("id-c", "Left"),
                                                                   ("id-a", "Middle")]
    for bad in ({"places": [["id-a", 0], ["id-c", 0]], "of": 3},           # two lamps on one place
                {"places": [["id-a", 0], ["id-a", 1]], "of": 3},           # one lamp on two places
                {"places": [["id-x", 0]], "of": 3},                        # unknown lamp
                {"places": [["id-a", 3]], "of": 3},                        # no such place
                {"places": "id-a", "of": 3}):
        assert post(web, "/api/lamps/positions", bad)[0] == 400


class FakeBulb:
    made = []

    def __init__(self, cfg, dp_mode="colour", max_rate=10.0, sim=False, gamma=1.0):
        self.cfg, self.name, self.ok, self.err, self.targets, self.halted = cfg, cfg["name"], True, "", [], False
        FakeBulb.made.append(self)

    def start(self):
        pass

    def set_target(self, hsv, urgent=False, tick_eta=None):
        self.targets.append(hsv)

    def halt(self):
        self.halted = True

    def is_alive(self):
        return False


def test_light_up_one_lamp(web, in_tmp, monkeypatch):
    FakeBulb.made = []
    monkeypatch.setattr(appmod, "Bulb", FakeBulb)
    lamps_file(in_tmp)
    assert post(web, "/api/lamps/identify", {"id": "id-b"}) == (200, {"ok": True})
    by_name = {b.name: b for b in FakeBulb.made}
    assert by_name["lamp B"].targets[-1] == appmod.IDENTIFY_COLOUR
    assert by_name["lamp A"].targets[-1] == appmod.DARK and by_name["lamp C"].targets[-1] == appmod.DARK
    s = state(web)
    assert s["identify"] == "id-b" and s["lamp_status"]["id-b"]["ok"] is True
    post(web, "/api/lamps/identify", {"id": "id-a"})                       # same connections, other lamp
    assert len(FakeBulb.made) == 3 and by_name["lamp A"].targets[-1] == appmod.IDENTIFY_COLOUR
    assert post(web, "/api/lamps/release", {})[0] == 200
    assert all(b.halted for b in FakeBulb.made) and state(web)["identify"] is None
    assert post(web, "/api/lamps/identify", {"id": "id-x"})[0] == 400


def test_light_up_needs_ip_and_key(web, in_tmp):
    lamps_file(in_tmp, [{"name": "new lamp", "id": "id-n", "key": "k" * 16, "ip": ""}])
    code, j = post(web, "/api/lamps/identify", {"id": "id-n"})
    assert code == 409 and "IP address" in j["error"]


def test_add_find_and_remove_lamps(web, in_tmp, monkeypatch):
    lid, key = "bf11aa22bb33cc44dd5a", "k1K1k1K1k1K1k1K1"
    monkeypatch.setattr(appmod.tuya, "scan_network", lambda out=print, want=None: {lid: {"ip": "127.0.0.41",
                                                                                         "version": "3.3"}})
    assert post(web, "/api/job/find", {})[0] == 200
    job = wait_job(web)
    assert job["state"] == "done" and job["result"]["found"][0]["id"] == lid and not job["result"]["found"][0]["has_key"]
    code, j = post(web, "/api/job/add", {"id": lid, "key": "too short"})
    assert code == 400 and "16 characters" in j["error"]
    assert post(web, "/api/job/add", {"id": lid, "key": key, "ip": "1.2.3"})[0] == 400
    assert post(web, "/api/job/add", {"id": lid, "key": key, "ip": "127.0.0.49"})[0] == 200
    job = wait_job(web)
    assert job["state"] == "error" and "does not respond" in job["error"]
    with FakeLamp("127.0.0.41", lid, key):
        assert post(web, "/api/job/add", {"id": lid, "key": key, "name": "Left"})[0] == 200
        job = wait_job(web)
        assert job["state"] == "done", job["error"]
    s = state(web)
    assert [(l["name"], l["ip"], l["has_key"]) for l in s["lamps"]] == [("Left", "127.0.0.41", True)]
    assert key not in json.dumps(s)
    assert post(web, "/api/lamps/remove", {"id": "other"})[0] == 400
    assert post(web, "/api/lamps/remove", {"id": lid}) == (200, {"ok": True, "lamps": []})
    assert read_lamps(in_tmp) == []


def test_light_without_a_show(web, in_tmp):
    assert post(web, "/api/lamps/light", {"mode": "off"})[0] == 409                     # no lamps yet
    lamps_file(in_tmp, [{"name": "A", "id": "id-a", "key": KEY_A, "ip": "127.0.0.42", "version": "3.3"},
                        {"name": "B", "id": "id-b", "key": KEY_B, "ip": "127.0.0.48", "version": "3.3"},
                        {"name": "C", "id": "id-c", "key": KEY_C, "ip": "127.0.0.47", "enabled": False}])
    with FakeLamp("127.0.0.42", "id-a", KEY_A) as lamp:
        code, j = post(web, "/api/lamps/light", {"mode": "white", "brightness": 0.5, "warmth": 1})
        assert code == 200 and j["failed"] == ["B"]                                    # not there; C is switched off
        assert lamp.log[-1] == {"20": True, "21": "white", "22": 500, "23": 0}
        post(web, "/api/lamps/light", {"mode": "off"})
        assert lamp.dps["20"] is False
    for bad in ({}, {"mode": "disco"}, {"mode": "white", "brightness": 2}, {"mode": "colour", "hue": "red"}):
        assert post(web, "/api/lamps/light", bad)[0] == 400


@pytest.mark.parametrize("after", ["warm", "off"])
def test_lamps_after_a_show(web, in_tmp, after):
    """A show with a real connection to a (pretend) lamp; taking over with Blackout and Drop now."""
    lamps_file(in_tmp, [{"name": "A", "id": "id-a", "key": KEY_A, "ip": "127.0.0.43", "version": "3.3"}])
    assert post(web, "/api/settings", {"after_show": after})[0] == 200
    assert post(web, "/api/settings", {"after_show": "party"})[0] == 400
    x, _ = synth.groove_track(128.0, bars=8)
    synth.write_wav("set.wav", x)
    with FakeLamp("127.0.0.43", "id-a", KEY_A) as lamp:
        assert post(web, "/api/show/start", {"file": str(in_tmp / "set.wav")})[0] == 200

        def snap_until(ok, timeout=10):
            end, ver = time.monotonic() + timeout, 0
            while time.monotonic() < end:
                ver, data = web.wait_snapshot(ver, 1.0)
                s = json.loads(data)
                if s.get("lamps") and ok(s):
                    return s
            raise AssertionError("did not happen")
        snap_until(lambda s: s["lamps"][0]["ok"])
        assert post(web, "/api/lamps/light", {"mode": "off"})[0] == 409                  # stop the show first
        assert post(web, "/api/job/find", {})[0] == 409
        assert post(web, "/api/set", {"blackout": True})[1]["applied"] == "live"
        snap_until(lambda s: s["settings"]["blackout"] and s["lamps"][0]["v"] == 0)
        post(web, "/api/set", {"drop_now": True})
        s = snap_until(lambda s: s["mode"] == "drop")
        assert not s["settings"]["blackout"] and s["lamps"][0]["v"] > 0.8
        assert any(e["kind"] == "drop" and "Drop now" in e["text"] for e in s["events"])
        assert post(web, "/api/show/stop", {})[0] == 200
        web.show.thread.join(8)
        assert lamp.dps["20"] is (after == "warm")
        assert ("24" in lamp.log[-1]) is (after == "warm")


def test_icon_and_shortcut(web, tmp_path):
    code, icon = get(web, "/favicon.ico")
    assert code == 200 and icon[:4] == b"\0\0\1\0"
    if os.name != "nt":
        assert post(web, "/api/shortcut", {})[0] == 409
        return
    folder = tmp_path / "Desktop & more"
    folder.mkdir()
    assert appmod.create_shortcut(str(folder))
    link = (folder / "LSC DJ Sync.lnk").read_bytes()
    assert "start.bat".encode("utf-16-le") in link or b"start.bat" in link


# ---------------------------------------------------------------- the show
def test_show_on_screen_with_a_file(web, in_tmp):
    x, _ = synth.groove_track(128.0, bars=4)
    synth.write_wav("short.wav", x[: 44100 * 4])
    code, _ = post(web, "/api/show/start", {"sim": True, "file": str(in_tmp / "short.wav")})
    assert code == 200
    ver, snap = 0, {}
    end = time.monotonic() + 10
    while time.monotonic() < end and not snap.get("lamps"):
        ver, data = web.wait_snapshot(ver, 1.0)
        snap = json.loads(data)
    assert len(snap["lamps"]) == 3 and snap["sim"] is True
    s = state(web)
    assert s["show"]["running"] and s["show"]["sim"]
    assert post(web, "/api/show/start", {"sim": True})[0] == 409            # already running
    assert post(web, "/api/job/check", {})[0] == 409                        # needs the computer for itself
    assert post(web, "/api/set", {"style": "wild"})[1]["applied"] == "live"
    assert post(web, "/api/show/stop", {})[0] == 200
    end = time.monotonic() + 5
    while time.monotonic() < end and not snap.get("stopped"):
        ver, data = web.wait_snapshot(ver, 1.0)
        snap = json.loads(data)
    assert snap.get("stopped") and not state(web)["show"]["running"]
    assert not (in_tmp / "settings.json").exists() or "style" not in json.loads(
        (in_tmp / "settings.json").read_text())                             # a test show saves nothing


def test_live_show_releases_the_sound_card(web, in_tmp, fake_soundcard):
    assert post(web, "/api/show/start", {"sim": True})[0] == 200             # live sound, lamps on screen
    end = time.monotonic() + 10
    while time.monotonic() < end and not state(web)["show"]["running"]:
        assert not state(web)["show"]["error"], state(web)["show"]["error"]
        time.sleep(0.05)
    assert state(web)["show"]["running"] and fake_soundcard.log == ["open"]
    assert post(web, "/api/show/stop", {})[0] == 200
    web.show.thread.join(5)
    assert fake_soundcard.log == ["open", "closed"]                       # free for the check or the next show
    assert not state(web)["show"]["error"]


def test_show_without_lamps_explains(web, in_tmp):
    post(web, "/api/show/start", {})
    end = time.monotonic() + 5
    while time.monotonic() < end and not state(web)["show"]["error"]:
        time.sleep(0.05)
    assert "No lamps yet" in state(web)["show"]["error"]


# ---------------------------------------------------------------- jobs
def test_check_job(web, in_tmp):
    (in_tmp / "lamps.json").write_text("[]", encoding="utf-8")
    assert post(web, "/api/job/check", {})[0] == 200
    job = wait_job(web)
    assert job["state"] == "done"
    groups = {i["group"] for i in job["result"]["items"]}
    assert "Software" in groups and "Files" in groups
    assert all(i["status"] in ("ok", "warn", "bad", "info") for i in job["result"]["items"])
    assert state(web)["jobs"]["check"]["state"] == "done"                  # kept per kind


def test_analyze_job(web, in_tmp):
    x, _ = synth.groove_track(126.0, bars=8)
    synth.write_wav("set.wav", x)
    assert post(web, "/api/job/analyze", {"path": "nope.wav"})[0] == 400
    assert post(web, "/api/job/analyze", {"path": str(in_tmp / "set.wav")})[0] == 200
    job = wait_job(web)
    assert job["state"] == "done", job["error"]
    assert job["progress"] == 1.0
    r = job["result"]
    assert abs(r["summary"]["tempo"]["median"] - 126.0) < 1.0
    assert (in_tmp / "set.lightshow.html").exists() and r["report"].endswith("set.lightshow.html")
    recs = json.loads(get(web, f"/api/recordings?k={TOKEN}")[1])["recordings"]
    assert recs[0]["name"] == "set.wav" and recs[0]["report"]
    assert json.loads((in_tmp / "settings.json").read_text())["recent_recordings"][0].endswith("set.wav")


def test_one_job_at_a_time(web):
    gate = threading.Event()
    web.jobs.start("test", "Lamp test", lambda job: gate.wait(5))
    code, j = post(web, "/api/job/check", {})
    assert code == 409 and "lamp test" in j["error"]
    gate.set()
    wait_job(web)


class FakeCloud:
    error = None
    devices = []

    def __init__(self, apiRegion, apiKey, apiSecret, **kw):
        self.args = (apiRegion, apiKey, apiSecret)
        if FakeCloud.error:
            self.error = {"Error": FakeCloud.error}

    def getdevices(self, verbose=False, oldlist=None):
        return FakeCloud.devices


def test_get_lamps_from_tuya(web, in_tmp, monkeypatch):
    import tinytuya
    FakeCloud.error = None
    FakeCloud.devices = [
        {"name": "Kitchen plug", "id": "id-p", "key": "pkey", "category": "cz"},
        {"name": "Bulb 1", "id": "id-a", "key": KEY_A, "category": "dj"},
        {"name": "Bulb 2", "id": "id-n", "key": "nnnnnnnnnnnnnnnn", "category": "dj"},
    ]
    monkeypatch.setattr(tinytuya, "Cloud", FakeCloud)
    monkeypatch.setattr(tinytuya, "deviceScan", lambda *a, **k: {
        "id-a": {"ip": "192.168.1.41", "version": "3.3"}, "id-n": {"ip": "192.168.1.60", "version": "3.5"}})
    lamps_file(in_tmp, [{"name": "Left", "id": "id-a", "key": "old", "ip": "", "delay_ms": 15}])
    assert post(web, "/api/job/tuya", {"access_id": "acc", "access_secret": "sec", "region": "eu"})[0] == 200
    job = wait_job(web)
    assert job["state"] == "done", job["error"]
    lamps = read_lamps(in_tmp)
    assert [(l["id"], l["name"], l["ip"]) for l in lamps] == [("id-a", "Left", "192.168.1.41"),
                                                              ("id-n", "Bulb 2", "192.168.1.60")]
    assert lamps[0]["key"] == KEY_A and lamps[0]["delay_ms"] == 15 and lamps[1]["version"] == "3.5"
    cfg = json.loads((in_tmp / "tinytuya.json").read_text())
    assert cfg["apiKey"] == "acc" and cfg["apiSecret"] == "sec" and cfg["apiRegion"] == "eu"
    assert "sec" not in json.dumps(state(web)["tuya"])
    # the next time the saved secret is used
    assert post(web, "/api/job/tuya", {"access_id": "", "access_secret": "", "region": ""})[0] == 200
    job = wait_job(web)
    assert job["state"] == "done", job["error"]


def test_tuya_errors_say_what_to_do(web, in_tmp, monkeypatch):
    import tinytuya
    monkeypatch.setattr(tinytuya, "Cloud", FakeCloud)
    FakeCloud.error = "sign invalid"
    post(web, "/api/job/tuya", {"access_id": "acc", "access_secret": "wrong", "region": "eu"})
    job = wait_job(web)
    assert job["state"] == "error" and "Access Secret" in job["error"]
    assert not (in_tmp / "tinytuya.json").exists()                          # wrong keys are not saved
    FakeCloud.error, FakeCloud.devices = None, []
    post(web, "/api/job/tuya", {"access_id": "acc", "access_secret": "sec", "region": "eu"})
    job = wait_job(web)
    assert job["state"] == "error" and "Link Tuya App Account" in job["error"]
    post(web, "/api/job/tuya", {"access_id": "", "access_secret": "", "region": "eu"})
    job = wait_job(web)
    assert job["state"] == "error"


# ---------------------------------------------------------------- starting and quitting
def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_app_command_starts_and_quits(in_tmp, capsys):
    runtime.reset()
    runtime.set_logging(False)
    port = free_port()
    args = types.SimpleNamespace(web_port=port, no_window=True)
    th = threading.Thread(target=appmod.cmd_app, args=(args,), daemon=True)
    th.start()
    end = time.monotonic() + 10
    token = None
    while time.monotonic() < end and token is None:
        try:
            token = json.loads((in_tmp / "settings.json").read_text())["web_token"]
        except (OSError, ValueError, KeyError):
            time.sleep(0.05)
    assert token
    url = f"http://127.0.0.1:{port}/api/quit?k={token}"
    end = time.monotonic() + 10
    while True:
        try:
            req = urllib.request.Request(url, data=b"{}", method="POST", headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as r:
                assert r.status == 200
            break
        except urllib.error.URLError:
            if time.monotonic() > end:
                raise
            time.sleep(0.1)
    th.join(10)
    assert not th.is_alive()
    out = capsys.readouterr().out
    assert f"http://localhost:{port}/?k={token}" in out and "Stopped." in out
    runtime.reset()
    runtime.set_logging(True)


# ---------------------------------------------------------------- the timing from a video
def send_video(a, data, token=TOKEN):
    req = urllib.request.Request(f"http://127.0.0.1:{a.port}/api/timing/video?k={token}", data=data, method="POST",
                                 headers={"Content-Type": "video/mp4"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_a_video_sets_the_timing(web, in_tmp):
    if not ffmpeg_exe():
        pytest.skip("needs ffmpeg")
    assert send_video(web, b"x" * 100, token="wrong")[0] == 403
    assert send_video(web, b"")[0] == 400
    code, j = send_video(web, b"x" * 100)
    assert code == 422 and "Start the show" in j["error"]
    x = film.track(128.0, bars=13)
    web.memory, cmds = film.play_show(x, 100.0)
    code, j = send_video(web, b"x" * 100)
    assert code == 422 and "can't be read" in j["error"]
    video = film.film(in_tmp / "phone.mov", x, cmds, 11.0, delay=0.24).read_bytes()
    code, j = send_video(web, video)
    assert code == 200 and j["before"] == 100 and 240 <= j["latency_ms"] <= 300
    assert state(web)["settings"]["latency_ms"] == j["latency_ms"]       # no show is running: saved for the next one
    web.video_lock.acquire()
    assert send_video(web, video)[0] == 409
    web.video_lock.release()


def test_the_show_remembers_what_it_heard(web, in_tmp):
    synth.write_wav("t.wav", film.track(128.0, bars=6)[: 44100 * 6])
    assert post(web, "/api/show/start", {"sim": True, "calibrate": True, "file": str(in_tmp / "t.wav")})[0] == 200
    end = time.monotonic() + 12
    while time.monotonic() < end and not (web.memory and len(web.memory.beats) >= 3):
        time.sleep(0.1)
    assert len(web.memory.beats) >= 3 and all(b[2] and 0.08 < b[0] - b[1] < 0.15 for b in web.memory.beats)
    code, j = send_video(web, b"x" * 100)                                 # also while the show runs
    assert code == 422
    assert post(web, "/api/show/stop")[0] == 200
    assert web.memory is not None                                         # a video may still come
