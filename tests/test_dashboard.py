"""Dashboard web server: token, endpoints, validation, live stream."""
import json
import socket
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
    for bad in ({}, {"latency_ms": 500}, {"latency_ms": True}, {"pause": "yes"}, {"theme": "pink"}, []):
        with pytest.raises(ValueError):
            validate(bad)
    assert set(COMMANDS) == {"latency_delta", "latency_ms", "style", "theme", "max_brightness", "calibrate",
                             "pause", "new_colour", "dp"}


def test_urls(dash):
    local, lan = dash.urls()
    assert local == f"http://localhost:{dash.port}/?k={TOKEN}"
    assert all(u.endswith(f"/?k={TOKEN}") for u in lan)
