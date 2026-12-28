"""Dashboard web server: token, endpoints, validation, live stream."""
import json
import os
import socket
import struct
import threading
import urllib.error
import urllib.request

import pytest

from lscdj import runtime
from lscdj.dashboard import COMMANDS, Dashboard, validate

TOKEN = "s3cret-token"


@pytest.fixture
def dash():
    runtime.reset()
    d = Dashboard(port=0, token=TOKEN, host="127.0.0.1").start()
    d.publish({"t": 1.0, "bpm": 128.0, "mode": "groove", "lamps": []})
    yield d
    runtime.stop()
    d.stop()
    runtime.reset()


def get(d, path, headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{d.port}{path}", headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


def post(d, path, body, raw=None):
    data = raw if raw is not None else json.dumps(body).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{d.port}{path}", data=data,
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_page(dash):
    code, body, headers = get(dash, "/")
    page = body.decode()
    assert code == 200 and "LSC DJ Sync" in page
    assert "__THEMES__" not in page and "__STYLES__" not in page and "__DP_MODES__" not in page
    assert '"neon"' in page and "Content-Security-Policy" in headers


def test_token_required(dash):
    assert get(dash, "/api/state")[0] == 403
    assert get(dash, "/api/state?k=wrong")[0] == 403
    code, body, _ = get(dash, f"/api/state?k={TOKEN}")
    assert code == 200 and json.loads(body)["bpm"] == 128.0
    assert get(dash, "/api/state", {"X-Token": TOKEN})[0] == 200
    assert post(dash, "/api/set", {"style": "wild"})[0] == 403


def test_set_is_validated_and_queued(dash):
    assert post(dash, f"/api/set?k={TOKEN}", {"style": "wild", "max_brightness": 0.5}) == (200, {"ok": True})
    assert dash.pending() == [{"style": "wild", "max_brightness": 0.5}]
    code, j = post(dash, f"/api/set?k={TOKEN}", {"style": "disco"})
    assert code == 400 and "style" in j["error"]
    assert post(dash, f"/api/set?k={TOKEN}", {"hack": 1})[0] == 400
    assert post(dash, f"/api/set?k={TOKEN}", None, raw=b"x" * 5000)[0] == 400
    assert post(dash, f"/api/set?k={TOKEN}", None, raw=b"{not json")[0] == 400
    assert dash.pending() == []


def test_stream(dash):
    s = socket.create_connection(("127.0.0.1", dash.port), timeout=5)
    s.sendall(f"GET /api/stream?k={TOKEN} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    buf = b""
    while b"data: " not in buf or not buf.rstrip().endswith(b"}"):
        chunk = s.recv(4096)
        if not chunk:
            break
        buf += chunk
    s.close()
    assert b"text/event-stream" in buf
    data = buf.split(b"data: ", 1)[1].split(b"\n\n", 1)[0]
    assert json.loads(data)["mode"] == "groove"


def test_validate():
    assert validate({"latency_delta": -10}) == {"latency_delta": -10.0}
    assert validate({"pause": True, "dp": "music"}) == {"pause": True, "dp": "music"}
    assert validate({"drop_now": True, "blackout": False}) == {"drop_now": True, "blackout": False}
    for bad in ({}, {"latency_ms": 500}, {"latency_ms": True}, {"pause": "yes"}, {"theme": "pink"},
                {"blackout": 1}, []):
        with pytest.raises(ValueError):
            validate(bad)
    assert set(COMMANDS) == {"latency_delta", "latency_ms", "latency_half_beat", "style", "theme",
                             "max_brightness", "calibrate", "pause", "new_colour", "dp", "drop_now", "blackout"}


def test_urls(dash):
    local, lan = dash.urls()
    assert local == f"http://localhost:{dash.port}/?k={TOKEN}"
    assert all(u.endswith(f"/?k={TOKEN}") for u in lan)


def test_a_dropped_connection_stays_out_of_the_window(dash, capsys):
    """2.2.0 printed a traceback (ConnectionResetError) when the phone dropped its connection, for example when
    its screen locked."""
    for exc in (ConnectionResetError(10054, "The remote host closed the connection"),
                ConnectionAbortedError(10053, "aborted"), BrokenPipeError(32, "Broken pipe"),
                socket.timeout("timed out")):
        try:
            raise exc
        except OSError:
            dash.httpd.handle_error(None, ("192.168.1.20", 59417))
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


def test_a_phone_that_resets_its_connection(dash, capsys):
    called = threading.Event()
    handle_error = dash.httpd.handle_error

    def spy(request, address):
        try:
            handle_error(request, address)
        finally:
            called.set()

    dash.httpd.handle_error = spy
    s = socket.create_connection(("127.0.0.1", dash.port), timeout=5)
    s.sendall(b"GET /favicon.ico HTTP/1.1\r\nHost: phone\r\n\r\n")
    assert s.recv(1024).startswith(b"HTTP/1.1 204")      # keep-alive: the server now waits for the next request
    s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("HH" if os.name == "nt" else "ii", 1, 0))
    s.close()                                            # gone with a reset, like a phone that locks its screen
    assert called.wait(5)
    out = capsys.readouterr()
    assert out.out == "" and "Traceback" not in out.err and "Exception occurred" not in out.err


def test_other_web_server_errors_are_one_line(dash, capsys, monkeypatch):
    lines = []
    monkeypatch.setattr(runtime, "log", lines.append)
    try:
        raise KeyError("lamps")
    except KeyError:
        dash.httpd.handle_error(None, ("127.0.0.1", 50000))
    out = capsys.readouterr()
    assert out.err == ""
    assert out.out == "Web server error (KeyError: 'lamps'). The details are in lsc_dj.log.\n"
    assert len(lines) == 1 and "Traceback" in lines[0] and "KeyError: 'lamps'" in lines[0]


def test_both_pages_have_the_half_beat_button():
    """'Light is between the kicks' on the app and the phone sends the command the engine understands."""
    import lscdj
    web = os.path.join(os.path.dirname(lscdj.__file__), "web")
    for page in ("app.html", "dashboard.html"):
        with open(os.path.join(web, page), encoding="utf-8") as f:
            html = f.read()
        assert 'id="halfBeat"' in html and "latency_half_beat: true" in html, page
    assert validate({"latency_half_beat": True}) == {"latency_half_beat": True}


def test_a_refused_video_gets_its_answer(dash):
    """The answer has to arrive, also when the phone is still sending a big video."""
    video = b"x" * 20_000_000
    code, j = post(dash, "/api/timing/video?k=wrong", None, raw=video)
    assert code == 403
    with dash.video_lock:                                                 # another video is being measured
        code, j = post(dash, f"/api/timing/video?k={TOKEN}", None, raw=video)
    assert code == 409 and "Another video" in j["error"]
