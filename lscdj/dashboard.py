"""Live dashboard in de browser (ook op je telefoon): lampen live zien, timing afstellen, instellingen.

Alleen de standaardbibliotheek: een kleine webserver met Server-Sent Events. Wijzigingen gaan via een
wachtrij naar de hoofdlus, zodat de lichtshow zelf nooit door de webserver gestoord wordt.
Elke vraag aan /api moet de geheime sleutel (?k=...) uit de link bevatten.
"""
import hmac
import json
import os
import queue
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import __version__, runtime
from .lamps import DP_MODES
from .show import STIJLEN, THEMAS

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
    "stijl": _choice(STIJLEN),
    "thema": _choice(tuple(THEMAS)),
    "max_helderheid": _num(0.05, 1.0),
    "kalibreer": _bool,
    "pauze": _bool,
    "nieuwe_kleur": _bool,
    "dp": _choice(DP_MODES),
}


def validate(cmd):
    """Alleen bekende instellingen met geldige waarden; anders ValueError."""
    if not isinstance(cmd, dict) or not cmd:
        raise ValueError("leeg verzoek")
    out = {}
    for k, v in cmd.items():
        if k not in COMMANDS:
            raise ValueError(f"onbekende instelling: {k}")
        try:
            out[k] = COMMANDS[k](v)
        except ValueError:
            raise ValueError(f"ongeldige waarde voor {k}") from None
    return out


def lan_ips():
    """IP-adres(sen) van deze pc in het thuisnetwerk (om het dashboard op je telefoon te openen)."""
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.254.254.254", 1))        # stuurt niets; kiest alleen de juiste netwerkkaart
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
        with open(os.path.join(WEB_DIR, "dashboard.html"), encoding="utf-8") as f:
            page = f.read()
        page = (page.replace("__THEMAS__", json.dumps(THEMAS))
                    .replace("__STIJLEN__", json.dumps(list(STIJLEN)))
                    .replace("__DP_MODES__", json.dumps(list(DP_MODES)))
                    .replace("__VERSION__", __version__))
        self.page = page.encode("utf-8")

    # ---- hoofdlus-kant ----
    def start(self):
        self.httpd = ThreadingHTTPServer((self.host, self.port), _make_handler(self))
        self.httpd.daemon_threads = True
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

    # ---- webserver-kant ----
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

        def log_message(self, *args):          # geen regels in de terminal (statusregel blijft heel)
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
                return self._json(404, {"fout": "niet gevonden"})
            if not dash.authorized(self, qs):
                return self._json(403, {"fout": "verkeerde of ontbrekende sleutel"})
            if u.path == "/api/state":
                return self._send(200, dash._snap)
            if u.path == "/api/stream":
                return self._stream()
            return self._json(404, {"fout": "niet gevonden"})

        def do_POST(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if u.path != "/api/set":
                return self._json(404, {"fout": "niet gevonden"})
            if not dash.authorized(self, qs):
                return self._json(403, {"fout": "verkeerde of ontbrekende sleutel"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > 4096:
                    raise ValueError("verzoek te groot of leeg")
                cmd = validate(json.loads(self.rfile.read(n).decode("utf-8")))
            except (ValueError, UnicodeDecodeError) as e:
                return self._json(400, {"fout": str(e) or "ongeldig verzoek"})
            dash.commands.put(cmd)
            return self._json(200, {"ok": True})

        def _stream(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            dash.clients += 1
            ver = -1
            last_send = 0.0
            try:
                self.wfile.write(b"retry: 1500\n\n")
                self.wfile.flush()
                while runtime.running():
                    nv, data = dash.wait_snapshot(ver, 10.0)
                    if nv == ver:
                        self.wfile.write(b": ping\n\n")          # verbinding openhouden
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
                dash.clients -= 1
                self.close_connection = True

    return Handler


def print_qr(url):
    """QR-code in de terminal (alleen als het pakket 'qrcode' geïnstalleerd is)."""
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
