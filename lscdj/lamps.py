"""Lamp control: the local Tuya protocol via tinytuya (LSC Smart Connect is Tuya)."""
import colorsys
import select
import threading
import time
from collections import deque

import numpy as np

from . import runtime
from .util import clip

DP_MODES = ("colour", "control", "music")


def halt_all(bulbs, timeout=2.5):
    """Stop the lamps' threads and wait (at most `timeout` s in total) until their connections are closed.

    Many Tuya lamps accept only one connection at a time, so whatever uses the lamps next (a show, a
    test, "light up") should not start while the previous connections are still open.
    """
    for b in bulbs:
        b.halt()
    end = time.monotonic() + timeout
    for b in bulbs:
        if b.is_alive():
            b.join(max(0.0, end - time.monotonic()))


def hsv_close(a, b):
    if a is None or b is None:
        return False
    dh = abs(a[0] - b[0]) % 360
    dh = min(dh, 360 - dh)
    return dh < 3 and abs(a[1] - b[1]) < 0.03 and abs(a[2] - b[2]) < 0.03


def _light_values(scheme, light):
    """The data points for plain light (no show): {"mode": "off" / "white" / "colour", "brightness": 0-1,
    "warmth": 0-1 (1 = warm), "hue": 0-360}. Scheme B = current lamps (DP 20-24), A = older ones (DP 1-5)."""
    mode = light["mode"]
    v = clip(float(light.get("brightness", 1.0)))
    if mode == "off":
        return {"20": False} if scheme == "B" else {"1": False}
    cold = 1.0 - clip(float(light.get("warmth", 1.0)))
    H = int(light.get("hue", 0)) % 360
    if scheme == "B":
        if mode == "white":
            return {"20": True, "21": "white", "22": max(10, int(1000 * v)), "23": int(1000 * cold)}
        return {"20": True, "21": "colour", "24": f"{H:04x}{1000:04x}{max(10, int(1000 * v)):04x}"}
    if mode == "white":
        return {"1": True, "2": "white", "3": max(25, int(255 * v)), "4": int(255 * cold)}
    vv = max(0.04, v)
    r, g, b = colorsys.hsv_to_rgb(H / 360, 1.0, vv)
    return {"1": True, "2": "colour",
            "5": f"{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}0{H:03x}ff{int(vv * 255):02x}"}


def set_light(lamps, light, timeout=6.0):
    """Plain light on all `lamps` at once, outside a show (off, white or one colour).

    Connects, sends one command and lets go of the lamp again. Returns {lamp id: error text, "" = OK}.
    """
    import tinytuya
    result = {l["id"]: "no answer" for l in lamps}

    def one(l):
        d = None
        try:
            d = tinytuya.Device(l["id"], address=l["ip"], local_key=l["key"], version=float(l.get("version") or 3.3))
            d.set_socketPersistent(True)
            d.set_socketTimeout(1.5)
            d.set_socketRetryLimit(1)
            st = d.status()
            if not isinstance(st, dict) or "Error" in st:
                raise RuntimeError(st.get("Error") if isinstance(st, dict) else "no answer")
            dps = st.get("dps", {})
            r = d.set_multiple_values(_light_values("A" if "1" in dps and "20" not in dps else "B", light))
            if isinstance(r, dict) and "Error" in r:
                raise RuntimeError(r["Error"])
            result[l["id"]] = ""
        except Exception as e:
            result[l["id"]] = str(e)[:80] or e.__class__.__name__
        finally:
            if d is not None:
                try:
                    d.close()
                except Exception:
                    pass
    threads = [threading.Thread(target=one, args=(l,), daemon=True) for l in lamps]
    for t in threads:
        t.start()
    end = time.monotonic() + timeout
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))
    return dict(result)


class Bulb(threading.Thread):
    """One thread per lamp; always sends only the newest colour (old frames are dropped).

    - Commands are 'fire-and-forget': no waiting for the lamp's answer.
    - Beat moments ('urgent') may skip most of the wait between two updates, and just before an
      expected beat the channel is kept free. That way a change really lands on the beat.
    - Per lamp, 'delay_ms' in lamps.json can hold back a faster lamp (to stay in step with a slower one).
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
        self.halted = threading.Event()   # set by halt(): stop this lamp without stopping the program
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
        self.rtt_ms = None          # response time of the lamp when connecting (status request round trip)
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

    def halt(self):
        """Stop this lamp's thread (the app stops a show while the program keeps running)."""
        self.halted.set()
        self.event.set()

    def set_mode(self, dp_mode):
        """Different control mode (colour/control/music); sent along with the next command."""
        self.dp_mode, self.mode_set, self.sent = dp_mode, False, None

    def send_rate(self):
        """Commands sent per second (last few seconds)."""
        now = time.monotonic()
        r = [t for t in self._rate if now - t < 3.0]
        return len(r) / 3.0

    def status(self):
        return {"name": self.name, "ok": bool(self.ok), "err": self.err, "rtt": self.rtt_ms,
                "rate": round(self.send_rate(), 1), "reconnects": max(0, self.reconnects - 1),
                "sim": self.sim}

    def measure_rtt(self, n=8):
        """Median response time (round trip, ms) of a status request; None if not connected."""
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
        if not c.get("ip"):                 # tinytuya would search the network itself, for every lamp at once
            raise RuntimeError("no IP address yet")
        ver = float(c.get("version") or 3.3)
        d = tinytuya.Device(c["id"], address=c["ip"], local_key=c["key"], version=ver)
        d.set_socketPersistent(True)
        d.set_socketTimeout(1.0)
        d.set_socketRetryLimit(1)
        t0 = time.perf_counter()
        st = d.status()
        if not isinstance(st, dict) or "Error" in st:
            raise RuntimeError(st.get("Error") if isinstance(st, dict) else "no answer")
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
        v = clip(v) ** self.gamma            # gamma: dimming that looks even to the eye
        H = int(h) % 360
        if self.scheme == "B":
            S = int(clip(s) * 1000)
            V = max(10, int(clip(v) * 1000))
            if self.dp_mode in ("music", "control"):
                # DP 28 (control_data): jump to the colour at once. In music mode the lamp is switched to its own
                # music mode first. Not DP 27 (music_data): LSC lamps ignore it, and tinytuya also uses DP 28.
                vals = {"28": f"0{H:04x}{S:04x}{V:04x}{0:04x}{0:04x}"}
                if not self.mode_set:
                    vals.update({"20": True, "21": "music" if self.dp_mode == "music" else "colour"})
            else:
                vals = {"24": f"{H:04x}{S:04x}{V:04x}"}
                if not self.mode_set:
                    vals.update({"20": True, "21": "colour"})
        else:  # older Tuya lamps (DP 1-10)
            vv = max(0.04, clip(v))
            r, g, b = colorsys.hsv_to_rgb(H / 360, clip(s), vv)
            vals = {"5": f"{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}"
                         f"0{H:03x}{int(clip(s)*255):02x}{int(vv*255):02x}"}
            if not self.mode_set:
                vals.update({"1": True, "2": "colour"})
        return vals

    def _drain(self):
        """Throw away incoming answers from the lamp so the receive buffer does not fill up."""
        sock = getattr(self.dev, "socket", None)
        if sock is None:
            return
        while True:
            r, _, _ = select.select([sock], [], [], 0)
            if not r:
                return
            data = sock.recv(4096)
            if not data:
                raise ConnectionError("lamp closed the connection")

    def _drop_conn(self):
        self.ok = False
        try:
            self.dev.close()
        except Exception:
            pass
        self.dev = None

    def run(self):
        pend = None                      # (hsv, urgent): newest colour that still has to be sent
        while runtime.running() and not self.halted.is_set():
            now = time.monotonic()
            with self.lock:
                while self.q and self.q[0][0] <= now:
                    _, hsv, u = self.q.popleft()
                    pend = (hsv, u or (pend[1] if pend else False))
                nxt = self.q[0][0] if self.q else None
                tick_at = self.tick_at
            if pend is None:
                if self.dev is not None and not self.sim and now - self.last_send > 8:
                    try:                 # keep the connection alive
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
                time.sleep(0.003)        # a beat is coming: keep the channel free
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
        if self.halted.is_set() and self.dev is not None:
            self._drop_conn()
