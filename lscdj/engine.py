"""The processing chain per audio block: analysis -> (rekordbox) -> light show -> output.

Both the live show (`run`) and the set analysis (`analyze`) use this class, so the report shows
exactly what the lamps would do live.
"""
import math
import traceback
from collections import deque

from .analysis import Analyzer
from .runtime import log
from .show import ATTACK_COMP, LEVEL_NAMES, STYLES, THEMES, Show
from .util import clip, hsv_to_hex, lerp_hue

PAUSE_COLOUR = (30.0, 0.45, 0.6)     # 'normal light': warm, whitish, calm
MODE_NAMES = {"ambient": "quiet part", "groove": "groove", "buildup": "buildup", "drop": "drop",
              "silence": "silence", "calibrate": "calibrating"}
DROP_KIND_NAMES = {"buildup": "after buildup", "return": "bass back after breakdown", "manual": "Drop now",
                   "rekordbox": "rekordbox"}
MAX_LATENCY_MS = 425.0


class FlashLimiter:
    """--safe: at most 3 flashes per second per lamp (guideline for photosensitive epilepsy).

    A flash is the brightness rising more than DELTA above its last low point. A new flash may only
    start 1/3 s after the previous one; until then the lamp may get darker, but brighter only up to
    DELTA above the low point. In v1.0.0 --safe only slowed down the (since removed) manual strobe.
    """
    DELTA = 0.2

    def __init__(self, n, max_per_s=3.0):
        self.min_gap = 1.0 / max_per_s + 0.005
        self.t_rise = [-99.0] * n
        self.low = [None] * n
        self.rising = [False] * n
        self.prev = [0.0] * n

    def apply(self, colours, now):
        out = []
        for i, (h, s, v) in enumerate(colours):
            if self.rising[i] and v < self.prev[i] - 0.01:
                self.rising[i] = False                  # the flash is over: from here on track the low point
                self.low[i] = v
            if not self.rising[i]:
                lo = v if self.low[i] is None else min(self.low[i], v)
                self.low[i] = lo
                if v - lo > self.DELTA:
                    if now - self.t_rise[i] >= self.min_gap:
                        self.rising[i] = True
                        self.t_rise[i] = now
                    else:
                        v = lo + self.DELTA             # too soon after the previous flash
            self.prev[i] = v
            out.append((h, s, v))
        return out


def latency_to_lead(latency_ms):
    """Latency (wifi + lamp delay, ms) -> how far ahead of the beat the light is sent (s)."""
    return clip(float(latency_ms), 0.0, MAX_LATENCY_MS) / 1000.0 + ATTACK_COMP


def lead_to_latency(lead):
    """Inverse of latency_to_lead. v1.0.0 saved the lead itself, so the light moved 25 ms per session."""
    return round((lead - ATTACK_COMP) * 1000.0)


class Engine:
    def __init__(self, sr, block, n_lamps, latency_ms=100.0, *, max_rate=10.0, safe=False, phrase=8,
                 use_key=True, sens=1.0, style="mix", theme="auto", max_brightness=1.0, rbx=None, now=0.0,
                 max_events=400, log_events=True, classic=False):
        self.an = Analyzer(sr=sr, block=block, sensitivity=sens, lead=latency_to_lead(latency_ms),
                           phrase=phrase, use_key=use_key, classic=classic)
        self.show = Show(n_lamps, max_rate, safe=safe, now=now)
        self.show.phrase_len = phrase
        self.show.style = style if style in STYLES else "mix"
        if theme in THEMES and theme != "auto":
            self.show.set_theme(theme, now, instant=True)
        self.n = n_lamps
        self.phrase = phrase
        self.rbx = rbx
        self.rbx_on = False
        self.max_brightness = clip(float(max_brightness), 0.05, 1.0)
        self.pause = False
        self._pause_mix = 0.0
        self.blackout = False
        self._was_black = False
        self.limiter = FlashLimiter(n_lamps) if safe else None
        self.events = deque(maxlen=max_events)
        self.log_events = log_events
        self.errors = 0
        self.memory = None                      # live: remembers sound and beats (video_timing.ShowMemory)
        self.ev = None
        self.out = [(0.0, 0.0, 0.0)] * n_lamps
        self._prev_mode = None
        self._prev_fx = ""
        self._prev_track = ""
        self._last_bpm_log = -99.0
        self._now = now

    # ------------------------------------------------------------------ settings
    @property
    def latency_ms(self):
        return lead_to_latency(self.an.lead)

    def set_latency(self, ms):
        self.an.lead = latency_to_lead(ms)
        return self.latency_ms

    def shift_half_beat(self):
        """The light lands between the kicks ('1 and 2 and'): move the timing by half a beat at the current
        tempo, ahead if that fits, otherwise back, whichever needs the least cutting off at 0 or the maximum.
        Without a tempo nothing changes."""
        if not self.an.bpm:
            return self.latency_ms
        half = 30000.0 / self.an.bpm

        def fit(v):
            return clip(v, 0.0, MAX_LATENCY_MS)
        cur = self.latency_ms
        up, down = cur + half, cur - half
        best = up if abs(fit(up) - up) <= abs(fit(down) - down) else down
        return self.set_latency(fit(best))

    def settings(self):
        return {"latency_ms": self.latency_ms, "style": self.show.style, "theme": self.show.theme,
                "max_brightness": round(self.max_brightness, 2), "calibrate": bool(self.show.calib),
                "pause": bool(self.pause), "blackout": bool(self.blackout)}

    def apply(self, cmd, now):
        """Apply a change from the dashboard. Returns what should be saved to settings.json."""
        save = {}
        if "latency_ms" in cmd:
            save["latency_ms"] = self.set_latency(cmd["latency_ms"])
        if "latency_delta" in cmd:
            save["latency_ms"] = self.set_latency(self.latency_ms + float(cmd["latency_delta"]))
        if cmd.get("latency_half_beat"):
            save["latency_ms"] = self.shift_half_beat()
        if cmd.get("style") in STYLES:
            self.show.style = cmd["style"]
            save["style"] = self.show.style
        if cmd.get("theme") in THEMES:
            self.show.set_theme(cmd["theme"], now)
            save["theme"] = self.show.theme
        if "max_brightness" in cmd:
            self.max_brightness = clip(float(cmd["max_brightness"]), 0.05, 1.0)
            save["max_brightness"] = round(self.max_brightness, 2)
        if "calibrate" in cmd:
            self.show.calib = bool(cmd["calibrate"])
        if "pause" in cmd:
            self.pause = bool(cmd["pause"])
        if cmd.get("new_colour"):
            self.show.request_scene()
        if "blackout" in cmd:
            self.blackout = bool(cmd["blackout"])
        if cmd.get("drop_now"):                 # the DJ knows best: also ends a blackout
            self.blackout = False
            self.an.force_drop = True
        timing = ("latency_ms", "latency_delta", "latency_half_beat")
        parts = [f"latency = {self.latency_ms} ms"] if any(k in cmd for k in timing) else []
        parts += [f"{k} = {v}" for k, v in cmd.items() if k not in timing and k not in ("drop_now", "blackout")]
        if "blackout" in cmd:
            parts.append("blackout " + ("on" if self.blackout else "off"))
        if parts:                                # a manual drop gets its own line (see _track)
            self.note(self.ev["t"] if self.ev else 0.0, "setting", "setting: " + ", ".join(parts))
        return save

    # ------------------------------------------------------------------ per block
    def step(self, block, now):
        """Process one audio block. Returns (ev, colour per lamp), or None after a (caught) error."""
        dt = max(0.0, min(0.2, now - self._now))
        self._now = now
        try:
            ev = self.an.process(block)
        except Exception:                       # never crash in the middle of a set
            self.errors += 1
            if self.errors < 20:
                log("analysis error: " + traceback.format_exc().replace("\n", " | "))
            if self.memory is not None:
                self.memory.add(block, None, self)
            return None
        if self.rbx is not None and hasattr(self.rbx, "feed"):      # RekordboxSync listens too
            self.rbx.feed(block, ev["t"])
        self.rbx_on = bool(self.rbx and self.rbx.apply(ev, now, self.an.lead))
        try:
            if self.memory is not None:
                self.memory.add(block, ev, self)
            colours = self.show.frame(ev, now)
        except Exception:
            self.errors += 1
            if self.errors < 20:
                log("show error: " + traceback.format_exc().replace("\n", " | "))
            return None
        self.ev = ev
        self.out = self._output(colours, dt)
        if self.blackout:
            self.out = [(h, s, 0.0) for h, s, _ in self.out]
        if self.blackout != self._was_black:
            self._was_black = self.blackout
            self.show.urgent = True             # dark (and light again) at once, not at the next free moment
        if self.limiter is not None:
            self.out = self.limiter.apply(self.out, now)
        self._track(ev)
        return ev, self.out

    def _output(self, colours, dt):
        """Last layer: pause ('normal light', faded in and out softly) and maximum brightness."""
        k = 1.0 - math.exp(-dt / 0.6) if dt > 0 else 0.0
        self._pause_mix += ((1.0 if self.pause else 0.0) - self._pause_mix) * k
        g = self.max_brightness
        m = self._pause_mix
        if m < 0.002 and g >= 0.999:
            return colours
        out = []
        for h, s, v in colours:
            v = v * g
            if m >= 0.002:
                ph, ps, pv = PAUSE_COLOUR
                h, s, v = lerp_hue(h, ph, m), s + (ps - s) * m, v + (pv - v) * m
            out.append((h, s, v))
        return out

    # ------------------------------------------------------------------ log / events
    def note(self, t, kind, text, to_log=True):
        self.events.append({"t": round(t, 2), "kind": kind, "text": text})
        if to_log and self.log_events:
            log(f"{t:7.1f}s  {text}")

    def _track(self, ev):
        """What did the program hear and what did the light do? (log, dashboard and report)"""
        t = ev["t"]
        sh = self.show
        mode = sh.mode
        track = getattr(self.rbx, "title", "") if self.rbx_on else ""
        if track and track != self._prev_track:
            self._prev_track = track
            self.note(t, "track", f"track: {track}")
        if ev["drop"]:
            kind = DROP_KIND_NAMES.get(ev.get("drop_kind"), ev.get("drop_kind") or "")
            gone = "" if ev.get("manual_drop") else f"bass was gone for {ev.get('lowbass_len', 0):.1f} s, "
            self.note(t, "drop", f"DROP ({kind}), {ev['bpm']:.1f} BPM, {gone}pattern {sh.drop_fx}")
        if mode != self._prev_mode:
            if self._prev_mode is not None:
                if self.log_events:
                    log(f"{t:7.1f}s  {self._prev_mode} -> {mode}  (score {ev['score']:.2f}, energy {ev['energy']:.2f})")
                self.note(t, "mode", MODE_NAMES.get(mode, mode), to_log=False)
            self._prev_mode = mode
        if ev.get("drop_cancel"):
            self.note(t, "drop_cancel", "drop cancelled (single bass hit)")
        if ev.get("kick_return"):
            self.note(t, "kick_return", "kick back")
        fxl = sh.fx_label.split(" ->")[0]
        if fxl != self._prev_fx and (fxl.startswith("effect") or fxl in ("LOW-PASS", "silence before drop")):
            self.note(t, "fx", fxl)
        self._prev_fx = fxl
        if t - self._last_bpm_log > 30 and ev["bpm"]:
            self._last_bpm_log = t
            self.note(t, "tempo", f"{ev['bpm']:.1f} BPM, key {ev['key_name']}, level {LEVEL_NAMES[sh.intensity]}")

    # ------------------------------------------------------------------ dashboard
    def snapshot(self, bulbs=None, extra=None):
        ev = self.ev or {}
        sh = self.show
        lamps = []
        for i, c in enumerate(self.out):
            d = {"rgb": hsv_to_hex(c), "v": round(float(c[2]), 3), "name": f"Lamp {i + 1}", "ok": True}
            if bulbs and i < len(bulbs):
                d.update(bulbs[i].status())
            lamps.append(d)
        snap = {
            "t": round(float(ev.get("t", 0.0)), 2),
            "bpm": round(float(ev.get("bpm", 0.0)), 1),
            "key": ev.get("key_name", "--"),
            "mode": sh.mode, "mode_name": MODE_NAMES.get(sh.mode, sh.mode), "fx": sh.fx_label,
            "level": LEVEL_NAMES[sh.intensity], "energy": round(float(ev.get("energy", 0.0)), 2),
            "beat_in_bar": int(ev.get("beat_in_bar", 0)), "bar_pos": int(ev.get("bar_pos", 0)),
            "phrase": self.phrase, "beat_no": sh.beat_no, "kick": bool(ev.get("beat")),
            "lamps": lamps, "rbx": self.rbx_on, "errors": self.errors,
            "settings": self.settings(), "events": list(self.events)[-15:],
        }
        if hasattr(self.rbx, "info"):
            snap["rekordbox"] = self.rbx.info()
        if extra:
            snap.update(extra)
        return snap
