"""The installed Windows program (desktop.py), as far as it can be tested without its window. The real thing is
tested on Windows by windows/smoke_test.py, after GitHub Actions has built the installer."""
import json
import os
import socket
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from lscdj import app as appmod
from lscdj import desktop, runtime
from lscdj.app import App

TOKEN = "desktop-test-token"


@pytest.fixture
def app(in_tmp):
    runtime.reset()
    runtime.set_logging(False)
    a = App(port=0, token=TOKEN).start()                           # on every address, like the real program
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


def test_a_second_start_shows_the_running_window(app, monkeypatch):
    shown, said = [], []
    monkeypatch.setattr(desktop, "message", lambda text, *a: said.append(text))
    assert desktop.ask_running(app.port, TOKEN) == "closing"       # no window: just starting or already closing
    app.show_window = lambda: shown.append(1)
    assert desktop.start_app(app.port, TOKEN) is None and shown == [1] and said == []
    assert desktop.ask_running(app.port, "wrong") == "old"          # an earlier version has another code
    with pytest.raises(SystemExit):
        desktop.start_app(app.port, "wrong")
    assert "earlier version" in said[0]


def test_another_program_on_the_port(in_tmp, monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_error(404)

        def log_message(self, *args):
            pass
    said = []
    monkeypatch.setattr(desktop, "message", lambda text, *a: said.append(text))
    other = HTTPServer(("0.0.0.0", 0), Handler)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        port = other.server_address[1]
        assert desktop.ask_running(port, TOKEN) == "other"
        if os.name != "nt":                                        # Windows: this test server shares its port
            with pytest.raises(SystemExit):
                desktop.start_app(port, TOKEN)
            assert str(port) in said[0]
    finally:
        other.shutdown()
        other.server_close()
    assert desktop.ask_running(port, TOKEN) == "gone"


def test_the_port_is_not_shared(app):
    """On Windows two programs could use the same port, and then nobody notices that it already runs."""
    with pytest.raises(OSError):
        App(port=app.port, token=TOKEN).start()
    with socket.create_connection(("127.0.0.1", app.port), timeout=5):
        pass


def test_import_button(app, tmp_path_factory):
    old = tmp_path_factory.mktemp("old")
    assert post(app, "/api/takeover")[0] == 409                    # only in the program window
    app.choose_folder = lambda: ""
    assert post(app, "/api/takeover")[1]["cancelled"]
    app.choose_folder = lambda: str(old)
    code, answer = post(app, "/api/takeover")
    assert code == 409 and "start.bat" in answer["error"]
    (old / "lsc_dj.py").write_text("")
    (old / "lamps.json").write_text(json.dumps([{"id": "id-a", "name": "Left", "key": "k" * 16}]))
    assert post(app, "/api/takeover") == (200, {"ok": True, "cancelled": False})
    state = app.state()
    assert state["taken_over"]["lamps"] == 1 and state["lamps"][0]["name"] == "Left" and not state["installed"]
    assert post(app, "/api/takeover/seen")[0] == 200 and app.state()["taken_over"] is None


def test_window_closing(app):
    window = desktop.Window(app, "http://localhost")
    asked = threading.Event()
    window._ask = asked.set
    assert window._closing() is True and not asked.is_set()
    app.show.busy = lambda: True
    assert window._closing() is False and asked.wait(5)            # first the question
    app.quit_event.set()
    assert window._closing() is True


def test_without_webview2_the_app_opens_in_the_browser(app, monkeypatch):
    """Closing the browser doesn't stop the program, so the Settings page then has a button for it."""
    opened = []
    monkeypatch.setattr(desktop, "webview2_installed", lambda: False)
    monkeypatch.setattr(desktop, "message", lambda text, *a: opened.append(text) or app.quit_event.set())
    monkeypatch.setattr(appmod, "open_window", opened.append)
    desktop.run_window(app, "http://localhost/x")
    assert opened[0] == "http://localhost/x" and "WebView2" in opened[1] and "on the Settings page" in opened[1]
    assert app.state()["own_window"] is False


def test_prepare_works_from_the_data_folder(in_tmp, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(in_tmp / "Local"))
    monkeypatch.setattr(sys, "stdout", None)                       # a program without a console
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(runtime, "_log_f", None)
    before = os.getcwd()
    try:
        desktop.prepare()
        assert os.path.samefile(".", in_tmp / "Local" / "LSC DJ Sync")
        print("hello")
        sys.stdout.write("  1%\r 50%\r100%  done\nhalf a line")
        runtime._log_f.close()
        with open("lsc_dj.log", encoding="utf-8") as f:
            lines = [line.split("  ", 1)[1].strip() for line in f]
        assert lines == ["| hello", "| 100%  done"]
    finally:
        os.chdir(before)
        runtime._log_f = None


def test_window_fits_on_the_screen():
    assert desktop.place_window(0, 0, 1920, 1040) == (320, 70, 1280, 900)
    x, y, w, h = desktop.place_window(0, 0, 1280, 680)             # a laptop with 150% scaling
    assert x >= 0 and y >= 0 and x + w <= 1280 and y + h <= 680
