"""Lamp-aansturing: Tuya lokaal protocol via tinytuya (LSC Smart Connect is Tuya)."""
import colorsys
import select
import threading
import time
from collections import deque

import numpy as np

from . import runtime
from .util import clip

DP_MODES = ("colour", "control", "music")


def hsv_close(a, b):
    if a is None or b is None:
        return False
    dh = abs(a[0] - b[0]) % 360
    dh = min(dh, 360 - dh)
    return dh < 3 and abs(a[1] - b[1]) < 0.03 and abs(a[2] - b[2]) < 0.03


class Bulb(threading.Thread):
    """Eén thread per lamp; stuurt altijd alleen de nieuwste kleur (oude frames vallen weg).

    - Commando's gaan 'fire-and-forget': niet wachten op het antwoord van de lamp.
    - Beat-momenten ('urgent') mogen de wachttijd tussen twee updates grotendeels overslaan,
      en vlak voor een verwachte beat blijft het kanaal vrij. Zo valt een kleurwissel echt op de beat.
    - Per lamp kan 'delay_ms' in lampen.json een snellere lamp wat vertragen (gelijk lopen met een tragere).
    """

    def __init__(self, cfg, dp_mode="colour", max_rate=10.0, sim=False, gamma=1.0):
        super().__init__(daemon=True)
        self.gamma = gamma
        self.cfg = cfg
        self.name = cfg.get("name") or cfg.get("id", "lamp")
        self.dp_mode = dp_mode
        self.min_dt = 1.0 / max_rate
        self.sim = sim
        self.delay = max(0.0, float(cfg.get("delay_ms", 0) or 0) / 1000.0)
        self.lock = threading.Lock()
        self.event = threading.Event()
        self.q = deque()
        self.tick_at = 0.0
        self.sent = None
        self.dev = None
        self.scheme = "B"
        self.mode_set = False
        self.ok = sim
        self.err = ""
        self.fails = 0
        self.last_send = 0.0
        self.reconnects = 0
        self.rtt_ms = None          # reactietijd van de lamp bij het verbinden (statusvraag heen en terug)
        self.n_sent = 0
        self._rate = deque(maxlen=64)

    def set_target(self, hsv, urgent=False, tick_eta=None):
        now = time.monotonic()
        with self.lock:
            self.q.append((now + self.delay, hsv, urgent))
            if len(self.q) > 400:
                self.q.popleft()
            self.tick_at = (now + self.delay + tick_eta) if tick_eta is not None else 0.0
        self.event.set()

    def set_mode(self, dp_mode):
        """Andere aanstuurmodus (colour/control/music); wordt bij het volgende commando meegestuurd."""
        self.dp_mode, self.mode_set, self.sent = dp_mode, False, None

    def send_rate(self):
        """Verzonden commando's per seconde (laatste paar seconden)."""
        now = time.monotonic()
        r = [t for t in self._rate if now - t < 3.0]
        return len(r) / 3.0

    def status(self):
        return {"name": self.name, "ok": bool(self.ok), "err": self.err, "rtt": self.rtt_ms,
                "rate": round(self.send_rate(), 1), "reconnects": max(0, self.reconnects - 1),
                "sim": self.sim}

    def measure_rtt(self, n=8):
        """Mediane reactietijd (heen en terug, ms) van een statusvraag; None als niet verbonden."""
        if self.dev is None:
            return None
        ms = []
        for _ in range(n):
            self._drain()
            t0 = time.perf_counter()
            self.dev.status()
            ms.append((time.perf_counter() - t0) * 1000.0)
            time.sleep(0.05)
        return float(np.median(ms))

    def connect(self):
        import tinytuya
        c = self.cfg
        ver = float(c.get("version") or 3.3)
        d = tinytuya.Device(c["id"], address=c.get("ip") or None, local_key=c["key"], version=ver)
        d.set_socketPersistent(True)
        d.set_socketTimeout(1.0)
        d.set_socketRetryLimit(1)
        t0 = time.perf_counter()
        st = d.status()
        if not isinstance(st, dict) or "Error" in st:
            raise RuntimeError(st.get("Error") if isinstance(st, dict) else "geen antwoord")
        self.rtt_ms = round((time.perf_counter() - t0) * 1000.0)
        dps = st.get("dps", {})
        self.scheme = "A" if ("1" in dps and "20" not in dps) else "B"
        want = "music" if self.dp_mode == "music" else "colour"
        if self.scheme == "B":
            already = dps.get("20") is True and dps.get("21") == want
        else:
            already = dps.get("1") is True and dps.get("2") == "colour"
        self.dev, self.mode_set, self.ok, self.err, self.fails = d, already, True, "", 0
        self.reconnects += 1

    def payload(self, hsv):
        h, s, v = hsv
        v = clip(v) ** self.gamma            # gamma: dimmen dat er voor het oog gelijkmatig uitziet
        H = int(h) % 360
        if self.scheme == "B":
            S = int(clip(s) * 1000)
            V = max(10, int(clip(v) * 1000))
            if self.dp_mode == "music":
                vals = {"27": f"0{H:04x}{S:04x}{V:04x}{0:04x}{0:04x}"}
                if not self.mode_set:
                    vals.update({"20": True, "21": "music"})
            elif self.dp_mode == "control":
                vals = {"28": f"0{H:04x}{S:04x}{V:04x}{0:04x}{0:04x}"}
                if not self.mode_set:
                    vals.update({"20": True, "21": "colour"})
            else:
                vals = {"24": f"{H:04x}{S:04x}{V:04x}"}
                if not self.mode_set:
                    vals.update({"20": True, "21": "colour"})
        else:  # oudere Tuya-lampen (DP 1-10)
            vv = max(0.04, clip(v))
            r, g, b = colorsys.hsv_to_rgb(H / 360, clip(s), vv)
            vals = {"5": f"{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}"
                         f"0{H:03x}{int(clip(s)*255):02x}{int(vv*255):02x}"}
            if not self.mode_set:
                vals.update({"1": True, "2": "colour"})
        return vals

    def _drain(self):
        """Gooi binnengekomen antwoorden van de lamp weg zodat de buffer niet volloopt."""
        sock = getattr(self.dev, "socket", None)
        if sock is None:
            return
        while True:
            r, _, _ = select.select([sock], [], [], 0)
            if not r:
                return
            data = sock.recv(4096)
            if not data:
                raise ConnectionError("lamp verbrak de verbinding")

    def _drop_conn(self):
        self.ok = False
        try:
            self.dev.close()
        except Exception:
            pass
        self.dev = None

    def run(self):
        pend = None                      # (hsv, urgent): nieuwste kleur die nog verstuurd moet worden
        while runtime.running():
            now = time.monotonic()
            with self.lock:
                while self.q and self.q[0][0] <= now:
                    _, hsv, u = self.q.popleft()
                    pend = (hsv, u or (pend[1] if pend else False))
                nxt = self.q[0][0] if self.q else None
                tick_at = self.tick_at
            if pend is None:
                if self.dev is not None and not self.sim and now - self.last_send > 8:
                    try:                 # verbinding levend houden
                        self.dev.heartbeat(nowait=True)
                        self.last_send = now
                    except Exception:
                        pass
                self.event.wait(0.5 if nxt is None else max(0.002, nxt - now))
                self.event.clear()
                continue
            hsv, urgent = pend
            if self.sim:
                self.sent = hsv
                pend = None
                continue
            if self.dev is None:
                try:
                    self.connect()
                except Exception as e:
                    self.ok, self.err = False, str(e)[:60]
                    time.sleep(2)
                    continue
            gap = now - self.last_send
            need = (0.4 if urgent else 1.0) * self.min_dt
            if gap < need:
                time.sleep(min(need - gap, 0.02))
                continue
            if not urgent and 0.0 < tick_at - now < self.min_dt:
                time.sleep(0.003)        # beat komt eraan: kanaal vrijhouden
                continue
            try:
                self._drain()
                if hsv_close(hsv, self.sent):
                    pend = None
                    continue
                first = not self.mode_set
                r = self.dev.set_multiple_values(self.payload(hsv), nowait=not first)
                if first and isinstance(r, dict) and "Error" in r:
                    raise RuntimeError(r["Error"])
                self.last_send = time.monotonic()
                self._rate.append(self.last_send)
                self.n_sent += 1
                self.sent = hsv
                self.mode_set = True
                self.fails, self.ok = 0, True
                pend = None
            except Exception as e:
                self.fails += 1
                self.err = str(e)[:60]
                time.sleep(0.05)
                if self.fails >= 3:
                    self._drop_conn()
                    self.sent = None
