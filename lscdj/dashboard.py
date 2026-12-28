"""Live dashboard in the browser (also on your phone): see the lamps live, tune the timing, settings.

Standard library only: a small web server with Server-Sent Events. Changes go through a queue to the
main loop, so the light show itself is never disturbed by the web server.
Every request to /api must carry the secret key (?k=...) from the link.
"""
import hmac
import json
import os
import queue
import socket
import sys
import tempfile
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import __version__, runtime
from .lamps import DP_MODES
from .show import STYLES, THEMES
from .video_timing import MAX_VIDEO_BYTES, VideoError, measure

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
MAX_HZ = 15.0


def _num(lo, hi):
    def check(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not (lo <= v <= hi):
            raise ValueError
        return float(v)
    return check


def _bool(v):
    if not isinstance(v, bool):
        raise ValueError
    return v


def _choice(options):
    def check(v):
        if v not in options:
            raise ValueError
        return v
    return check


COMMANDS = {
    "latency_delta": _num(-100, 100),
    "latency_ms": _num(0, 425),
    "latency_half_beat": _bool,
    "style": _choice(STYLES),
    "theme": _choice(tuple(THEMES)),
    "max_brightness": _num(0.05, 1.0),
    "calibrate": _bool,
    "pause": _bool,
    "new_colour": _bool,
    "drop_now": _bool,
    "blackout": _bool,
    "dp": _choice(DP_MODES),
}


def validate(cmd):
    """Only known settings with valid values; ValueError otherwise."""
    if not isinstance(cmd, dict) or not cmd:
        raise ValueError("empty request")
    out = {}
    for k, v in cmd.items():
        if k not in COMMANDS:
            raise ValueError(f"unknown setting: {k}")
        try:
            out[k] = COMMANDS[k](v)
        except ValueError:
            raise ValueError(f"invalid value for {k}") from None
    return out


def lan_ips():
    """IP address(es) of this PC in the home network (to open the dashboard on your phone)."""
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.254.254.254", 1))        # sends nothing; only picks the right network adapter
            ip = s.getsockname()[0]
        finally:
            s.close()
        if ip and not ip.startswith("127."):
            ips.append(ip)
    except OSError:
        pass
    if not ips:
        try:
            for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
                if not ip.startswith("127.") and ip not in ips:
                    ips.append(ip)
        except OSError:
            pass
    return ips


CLIENT_GONE = (ConnectionError, TimeoutError, socket.timeout)


class Server(ThreadingHTTPServer):
    """The web server. A phone or browser that drops its connection (screen locked, tab closed, wifi gone) is
    normal and stays out of the window; any other error is one line there, with the details in lsc_dj.log."""
    daemon_threads = True
    # Windows lets two programs share a port when this is on, so a second LSC DJ Sync would not notice the first
    allow_reuse_address = os.name != "nt"

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, CLIENT_GONE):
            return
        who = client_address[0] if client_address else "?"
        runtime.log(f"web server: error in a request from {who}: "
                    + traceback.format_exc().strip().replace("\n", " | "))
        print(f"Web server error ({exc.__class__.__name__}: {exc}). The details are in lsc_dj.log.")


class Dashboard:
    def __init__(self, port=8765, token="", host="0.0.0.0"):
        self.port, self.token, self.host = port, token, host
        self.commands = queue.Queue()
        self._cond = threading.Condition()
        self._snap = b"{}"
        self._ver = 0
        self._last_pub = 0.0
        self.httpd = None
        self.clients = 0
        self.memory = None                          # what the (last) show heard: video_timing.ShowMemory
        self.video_lock = threading.Lock()          # one video at a time
        with open(os.path.join(WEB_DIR, "dashboard.html"), encoding="utf-8") as f:
            page = f.read()
        page = (page.replace("__THEMES__", json.dumps(THEMES))
                    .replace("__STYLES__", json.dumps(list(STYLES)))
                    .replace("__DP_MODES__", json.dumps(list(DP_MODES)))
                    .replace("__VERSION__", __version__))
        self.page = page.encode("utf-8")

    # ---- main loop side ----
    def _handler(self):
        return _make_handler(self)

    def start(self):
        self.httpd = Server((self.host, self.port), self._handler())
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.3}, daemon=True).start()
        return self

    def want_publish(self, now):
        return now - self._last_pub >= 1.0 / MAX_HZ

    def publish(self, snap, now=None):
        data = json.dumps(snap, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        with self._cond:
            self._snap = data
            self._ver += 1
            self._cond.notify_all()
        self._last_pub = time.monotonic() if now is None else now

    def pending(self):
        out = []
        while True:
            try:
                out.append(self.commands.get_nowait())
            except queue.Empty:
                return out

    def stop(self):
        with self._cond:
            self._cond.notify_all()
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass

    def urls(self):
        q = f"/?k={self.token}"
        lan = [f"http://{ip}:{self.port}{q}" for ip in lan_ips()]
        return f"http://localhost:{self.port}{q}", lan

    # ---- web server side ----
    def set_live(self, cmd):
        self.commands.put(cmd)
        return "live"

    def latency_ms(self):
        return (json.loads(self._snap).get("settings") or {}).get("latency_ms")

    def timing_from_video(self, path):
        """Measure the lamps in a video and set the timing. VideoError when that is not possible."""
        if self.memory is None:
            raise VideoError("Start the show with the timing test first, and film the lamps while music plays.")
        before = self.latency_ms()
        res = measure(path, self.memory)
        self.set_live({"latency_ms": res["latency_ms"]})
        return dict(res, before=before)

    def authorized(self, handler, qs):
        tok = (qs.get("k") or [""])[0] or handler.headers.get("X-Token", "")
        return bool(self.token) and hmac.compare_digest(tok.encode("utf-8"), self.token.encode("utf-8"))

    def wait_snapshot(self, last_ver, timeout):
        with self._cond:
            if self._ver == last_ver:
                self._cond.wait(timeout)
            return self._ver, self._snap


def _make_handler(dash):
    class Handler(BaseHTTPRequestHandler):
        server_version = "LSC-DJ-Sync"
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):          # no lines in the terminal (keeps the status line intact)
            pass

        def _send(self, code, body=b"", ctype="application/json; charset=utf-8", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

        def do_GET(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if u.path in ("/", "/index.html"):
                return self._send(200, dash.page, "text/html; charset=utf-8",
                                  {"Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                              "script-src 'self' 'unsafe-inline'; img-src 'self' data:"})
            if u.path == "/favicon.ico":
                return self._send(204)
            if not u.path.startswith("/api/"):
                return self._json(404, {"error": "not found"})
            if not dash.authorized(self, qs):
                return self._json(403, {"error": "wrong or missing key"})
            if u.path == "/api/state":
                return self._send(200, dash._snap)
            if u.path == "/api/stream":
                return self._stream()
            return self._json(404, {"error": "not found"})

        def _refuse_video(self, code, error, unread):
            """Answer, then read the rest of the video and throw it away. A connection that closes with unread data is
            reset, and the phone then gets "no connection" instead of this answer."""
            self._json(code, {"error": error})
            unread = min(unread, MAX_VIDEO_BYTES)
            try:
                self.connection.settimeout(10)
                while unread > 0:
                    data = self.rfile.read(min(unread, 1 << 20))
                    if not data:
                        return
                    unread -= len(data)
            except CLIENT_GONE:
                pass

        def _timing_video(self, qs):
            """The body of the request is a video of the lamps, as the phone saved it."""
            self.close_connection = True            # no more requests on this connection: the body may be unread
            try:
                left = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                left = 0
            if not dash.authorized(self, qs):
                return self._refuse_video(403, "wrong or missing key", left)
            if left <= 0:
                return self._json(400, {"error": "The video is empty."})
            if left > MAX_VIDEO_BYTES:
                return self._refuse_video(413, "The video is too large. Film about 10 seconds.", left)
            if not dash.video_lock.acquire(blocking=False):
                return self._refuse_video(409, "Another video is being measured. Try again in a moment.", left)
            try:
                with tempfile.TemporaryDirectory(prefix="lscdj-") as tmp:
                    path = os.path.join(tmp, "video")
                    with open(path, "wb") as f:
                        while left > 0:
                            data = self.rfile.read(min(left, 1 << 20))
                            if not data:
                                return None         # the phone went away
                            f.write(data)
                            left -= len(data)
                    return self._json(200, dash.timing_from_video(path))
            except VideoError as e:
                return self._json(422, {"error": str(e)})
            except CLIENT_GONE:
                return None
            except Exception as e:
                runtime.log("video: " + traceback.format_exc().strip().replace("\n", " | "))
                return self._json(500, {"error": f"The video could not be measured ({e.__class__.__name__}). The "
                                                 "details are in lsc_dj.log."})
            finally:
                dash.video_lock.release()

        def do_POST(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if u.path == "/api/timing/video":
                return self._timing_video(qs)
            if u.path != "/api/set":
                return self._json(404, {"error": "not found"})
            if not dash.authorized(self, qs):
                return self._json(403, {"error": "wrong or missing key"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > 4096:
                    raise ValueError("request too large or empty")
                cmd = validate(json.loads(self.rfile.read(n).decode("utf-8")))
            except (ValueError, UnicodeDecodeError) as e:
                return self._json(400, {"error": str(e) or "invalid request"})
            dash.commands.put(cmd)
            return self._json(200, {"ok": True})

        def _stream(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            with dash._cond:
                dash.clients += 1
            ver = -1
            last_send = 0.0
            try:
                self.wfile.write(b"retry: 1500\n\n")
                self.wfile.flush()
                while runtime.running():
                    nv, data = dash.wait_snapshot(ver, 10.0)
                    if nv == ver:
                        self.wfile.write(b": ping\n\n")          # keep the connection open
                        self.wfile.flush()
                        continue
                    wait = 1.0 / MAX_HZ - (time.monotonic() - last_send)
                    if wait > 0:
                        time.sleep(wait)
                        nv, data = dash.wait_snapshot(-2, 0)
                    ver = nv
                    self.wfile.write(b"data: " + data + b"\n\n")
                    self.wfile.flush()
                    last_send = time.monotonic()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                with dash._cond:
                    dash.clients -= 1
                self.close_connection = True

    return Handler


def print_qr(url):
    """QR code in the terminal (only when the 'qrcode' package is installed)."""
    try:
        import qrcode
    except ImportError:
        return False
    try:
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.make(fit=True)
        qr.print_ascii(invert=True)
        return True
    except Exception:
        return False
