"""Optional: rekordbox link via rkbx_link (OSC over UDP).

rkbx_link reads the beat grid and phrases from rekordbox and sends them as OSC. We use that to pin
beat, bar and phrase exactly. Without OSC data everything falls back to the audio analysis.
NOTE: not tested with a real rekordbox/rkbx_link, only with a simulated sender.
"""
import socket
import struct
import threading
import time
from collections import deque

import numpy as np

from . import runtime


def _osc_str(b, i):
    j = b.index(b"\0", i)
    return b[i:j].decode("utf-8", "replace"), (j + 4) & ~3


def parse_osc(b):
    """OSC packet (or bundle) -> list of (address, [arguments])."""
    out = []
    if b.startswith(b"#bundle"):
        i = 16
        while i + 4 <= len(b):
            n = struct.unpack(">i", b[i:i + 4])[0]
            i += 4
            out += parse_osc(b[i:i + n])
            i += n
        return out
    addr, i = _osc_str(b, 0)
    if i >= len(b) or b[i:i + 1] != b",":
        return [(addr, [])]
    tags, i = _osc_str(b, i)
    args = []
    for c in tags[1:]:
        if c == "i":
            args.append(struct.unpack(">i", b[i:i + 4])[0]); i += 4
        elif c == "f":
            args.append(struct.unpack(">f", b[i:i + 4])[0]); i += 4
        elif c == "d":
            args.append(struct.unpack(">d", b[i:i + 8])[0]); i += 8
        elif c == "h":
            args.append(struct.unpack(">q", b[i:i + 8])[0]); i += 8
        elif c == "s":
            sv, i = _osc_str(b, i); args.append(sv)
        elif c == "T":
            args.append(True)
        elif c == "F":
            args.append(False)
        elif c == "N":
            args.append(None)
        else:
            break                       # unknown type: skip the rest of this message
    return [(addr, args)]


class OscIn(threading.Thread):
    """Listens on a UDP port and keeps incoming messages with their arrival time."""

    def __init__(self, port):
        super().__init__(daemon=True)
        self.q = deque(maxlen=4000)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("0.0.0.0", port))
        self.sock.settimeout(0.3)
        self.port = port
        self.count = 0

    def run(self):
        while runtime.running():
            try:
                data, _ = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                return
            t = time.monotonic()
            try:
                for addr, args in parse_osc(data):
                    self.q.append((t, addr, args))
                    self.count += 1
            except Exception:
                pass


class RbxSync:
    """Puts the beat/bar/phrase from rekordbox (via OSC) on top of the result of the audio analysis."""

    def __init__(self, osc, deck="master", phrase=8):
        self.osc = osc
        self.deck = str(deck)
        self.phrase = phrase
        self.bpm = None
        self.prev_sub1 = None
        self.prev_sub4 = None
        self.last_wrap = None            # time of the last beat
        self.period = None
        self.bib = 0                     # beat in bar of the last beat (0-3)
        self.bar = 0                     # bar in phrase of the last beat
        self.fired = True                # has the tick for the next beat been sent yet?
        self.phrase_name = None
        self.pending_phrase = False
        self.last_phrase_t = -99.0
        self.active = False
        self.intervals = deque(maxlen=8)

    def _beat(self, t):
        if self.last_wrap is not None:
            d = t - self.last_wrap
            if 0.2 < d < 2.0:
                self.intervals.append(d)
        self.last_wrap = t
        self.bib = (self.bib + 1) % 4
        if self.bib == 0:
            self.bar = (self.bar + 1) % self.phrase
        self.fired = False

    def _bar(self):
        # start of a bar: the beat that just started is the 1
        if self.bib != 0:
            self.bib = 0
            self.bar = (self.bar + 1) % self.phrase

    def _handle(self, t, addr, args):
        p = [x for x in addr.strip("/").split("/") if x]
        if not p:
            return
        if p[0] in ("master", "1", "2", "3", "4"):
            if p[0] != self.deck:
                return
            p = p[1:]
        v = args[0] if args else None
        if p[:2] == ["bpm", "current"] and isinstance(v, (int, float)) and 40 < v < 250:
            self.bpm = float(v)
        elif p[:2] == ["beat", "subdiv"] and len(p) == 3 and isinstance(v, (int, float)):
            if p[2] == "1":
                if self.prev_sub1 is not None and v < self.prev_sub1 - 0.5:
                    self._beat(t)
                self.prev_sub1 = v
            elif p[2] == "4":
                if self.prev_sub4 is not None and v < self.prev_sub4 - 0.5:
                    self._bar_pending = True
                self.prev_sub4 = v
        elif p[:2] == ["beat", "trigger"] and len(p) == 3:
            if p[2] == "1":
                self._beat(t)
            elif p[2] == "4":
                self._bar_pending = True
        elif p[:2] == ["phrase", "current"] and isinstance(v, str):
            if self.phrase_name is not None and v != self.phrase_name:
                self.pending_phrase = True
                self.bar = 0                  # a new phrase starts now
            self.phrase_name = v

    _bar_pending = False

    def apply(self, ev, now, lead):
        """Adjust ev when there is fresh rekordbox data. Returns True when rekordbox sets the beat."""
        q = self.osc.q
        while q:
            t, addr, args = q.popleft()
            self._handle(t, addr, args)
            if self._bar_pending:
                self._bar_pending = False
                self._bar()
        self.active = self.last_wrap is not None and now - self.last_wrap < 2.0
        if not self.active:
            return False
        meas = float(np.median(self.intervals)) if len(self.intervals) >= 3 else None
        per = 60.0 / self.bpm if self.bpm else meas
        if per is not None and meas is not None and abs(per - meas) / meas > 0.08:
            per = meas                       # the BPM value does not seem to match the beats (half/double)
        if per is None:
            self.active = False
            return False
        self.period = per
        lead = min(lead, 0.85 * per)
        nxt = self.last_wrap + per
        fire_at = nxt - lead
        tick = False
        if not self.fired and now >= fire_at:
            tick = True
            self.fired = True
        nb = (self.bib + 1) % 4
        nbar = (self.bar + 1) % self.phrase if nb == 0 else self.bar
        ev["tick"] = tick
        ev["beat_period"] = per
        ev["bpm"] = 60.0 / per
        # after the (early) tick the coming beat already belongs to the new count; before it, the old one
        ev["beat_in_bar"] = nb if self.fired else self.bib
        ev["bar_pos"] = nbar if self.fired else self.bar
        ev["downbeat"] = bool(tick and nb == 0)
        ps = bool(tick and nb == 0 and nbar == 0) or (self.pending_phrase and tick)
        if self.pending_phrase and tick:
            self.pending_phrase = False
        if ps and now - self.last_phrase_t < 3.0:
            ps = False                       # do not report the same phrase boundary twice
        if ps:
            self.last_phrase_t = now
        ev["phrase_start"] = ps
        ev["tick_eta"] = max(0.0, fire_at - now) if not self.fired else max(0.0, fire_at + per - now)
        return True

