"""Light show: works like a lighting designer.

  - quiet part without kick (vocals, pads) -> slow wave in one colour, NO beat flashes
  - groove (kick running)                  -> patterns in time with the bars, bright ON the kick, dimmed in between
  - buildup                                -> one colour that gets brighter, whiter and faster
  - drop                                   -> impact in its own colour, then big patterns
Colour only changes slowly and only at a new part of the music; brightness reacts on the beat.
"""
import math
import time
from collections import deque

from .util import clip, lerp_hue

# Colour themes: 'auto' = colour follows the mood of the music (key + energy).
# The others are fixed palettes; every new scene (drop, new track) moves one step through the palette.
THEMES = {
    "auto": None,
    "warm": [0, 25, 45, 330],
    "fire": [0, 15, 30, 350],
    "sunset": [15, 340, 285, 35],
    "neon": [300, 190, 265, 330],
    "ocean": [180, 200, 225, 255],
    "toxic": [90, 120, 160, 60],
    "rave": [0, 120, 240, 55, 300, 175],
}
STYLES = ("calm", "mix", "wild")

BUILDUP_FX = {
    "pulse": "Pulse on every beat, brighter and whiter (later on half beats)",
    "accelerate": "A bright spot bounces across the lamps, faster and faster",
    "fill": "Lamps switch on one by one, one per beat",
    "siren": "Lamps swell faster and faster",
    "snare-chase": "Every snare hit moves the light one lamp further",
    "breathe": "Calm breathing that gets faster and brighter",
}
# last bar of a bright buildup: count down 3-2-1-dark, then the drop
# patterns for groove and drop: same colour, smooth movement, always on the kick
# 'fills': now and then an effect in the last bar before a new phrase (fixed order)
FILLS = ["stop", "roll", "sweep", "double", "stack"]   # brightness and movement only, colour stays
PATTERNS = {
    "frequency": "Middle lamp swells on the bass/kick, outer lamps follow vocals/synths and hi-hats",
    "together": "All lamps swell together on the kick and follow the loudness",
    "wave": "A brightness wave rolls smoothly across the lamps (one round per 2 bars)",
    "alternate": "Middle and outer lamps swell in turn, smoothly in time",
    "bounce": "A bright spot glides back and forth across the lamps in time",
    "offbeat": "House: middle lamp on the kick, outer lamps on the offbeat (hi-hat)",
    "fan-out": "Every kick bursts from the middle outwards",
}
# intensity level (like rekordbox's LOW/MID/HIGH 'Mood'): decides patterns and brightness
LEVEL_PATTERNS = {0: ["wave", "together"], 1: ["frequency", "fan-out", "together", "wave"],
                  2: ["fan-out", "offbeat", "frequency", "bounce", "alternate"]}
LEVEL_PEAK = {0: 0.75, 1: 0.88, 2: 0.97}        # groove: bright on the beat; only the drop reaches 100%
LEVEL_NAMES = {0: "LOW", 1: "MID", 2: "HIGH"}
DROP_FX = {"slam": "All lamps swell hard on the kick", **PATTERNS}
DROP_ORDER = ["fan-out", "offbeat", "bounce", "slam", "alternate", "frequency"]
# --- ROOM layer: light you see on walls and ceiling, not just in the bulbs ---
# Looking straight into a bulb you only see brightness. The room only appears to move when the lamps
# differ from each other: a colour wave (the hue rolls along the row) and a light sweep (the brightest
# spot moves back and forth). Both run all the time, underneath the beat response.
ROOM_HUE = {0: 18.0, 1: 32.0, 2: 44.0}     # degrees of hue difference between the lamps (per level)
ROOM_SWEEP = {0: 0.30, 1: 0.42, 2: 0.52}   # how deep the sweep dims on the side where the light isn't
ROOM_SAT_MIN = 0.86                        # saturated on the wall: white/pastel hardly shows there
ATTACK_COMP = 0.025    # s: light on the attack of the kick, not on the peak of the bass
GLIDE_SCENE = 8.0      # s: a normal colour change takes this long (slow, never sudden)
GLIDE_DROP = 5.0       # s: colour change at a drop
GLIDE_THEME = 2.5      # s: a different colour theme picked in the dashboard
# colour by mood (research: fast/major -> light, warm, yellow; slow/minor -> dark, blue;
# hard and energetic -> red). A few fitting hues per (mode, level).
MOOD = {
    ("minor", 2): [0, 345, 15],       # red / crimson
    ("minor", 1): [280, 300, 262],    # purple / magenta
    ("minor", 0): [228, 212, 248],    # deep blue / indigo
    ("major", 2): [32, 45, 18],       # orange / amber / gold
    ("major", 1): [330, 318, 345],    # warm pink / magenta
    ("major", 0): [186, 170, 200],    # teal / cyan
}

# time constants (hue, saturation, brighter, darker) in seconds; 0 = instant
INSTANT = (0.0, 0.0, 0.0, 0.0)
# Hue and saturation ALWAYS move slowly; only brightness may move fast (on the beat).
TC_AMBIENT = (2.0, 1.2, 0.35, 0.7)
TC_GROOVE = (1.5, 0.8, 0.015, 0.04)      # bright on the beat immediately, soft decay
TC_BUILD = (1.5, 0.7, 0.05, 0.12)
TC_DROP = (1.5, 0.8, 0.01, 0.04)
TC_SILENCE = (2.0, 1.2, 0.5, 1.0)


class Smoother:
    """Smooth transition per lamp. The hue changes invisibly while the lamp is (almost) off."""
    __slots__ = ("h", "s", "v", "ok")

    def __init__(self):
        self.h = self.s = self.v = 0.0
        self.ok = False

    def step(self, tgt, dt, tc):
        th, ts, tv = tgt
        tau_h, tau_s, tau_up, tau_dn = tc

        def k(tau):
            return 1.0 if tau <= 0.001 else 1.0 - math.exp(-dt / tau)

        if not self.ok:
            self.h, self.s, self.v, self.ok = th, ts, tv, True
            return
        if self.v < 0.03:
            self.h = th                      # lamp is (almost) off: invisible
        else:
            self.h = lerp_hue(self.h, th, k(tau_h))
        self.s += (ts - self.s) * k(tau_s)
        self.v += (tv - self.v) * k(tau_up if tv > self.v else tau_dn)


class Show:
    def __init__(self, n_bulbs, max_rate, safe=False, now=None):
        now = time.monotonic() if now is None else now
        self.n = max(1, n_bulbs)
        # minimum time for one on+off cycle; safe = at most 3 flashes per second
        self.min_period = max(2.0 / max_rate, 1.0 / 3.0) if safe else 2.0 / max_rate
        self.safe = safe
        self.sm = [Smoother() for _ in range(self.n)]
        self.prev_t = now
        self.prev_state = None
        self.theme = "auto"
        self.beat_no = 0
        self.bib = 0
        self.last_tick = 0.0
        self.last_onset = 0.0
        self.crash_t = -99.0
        self.pre_drop = None
        self.calib = False
        self.last_kick = -99.0
        self.bu_seen = None
        self.kick_amp = 0.0
        self.phrase_no = 0
        self.fill_no = -1
        self.fill_active = None
        self.hi_lvl = 0.0
        self.jumps = {}            # brightness jumps BETWEEN the beats (shouldn't happen), per effect
        self.offbeats = {}         # intended accents exactly on the offbeat ('offbeat', 'double', ...)
        self.last_jump = -99.0
        self._ticks = deque(maxlen=8)
        self._rise = None          # per lamp: [rising, start time, start value, counted, previous value]
        self._emit_t = None
        self.groove_pat = "frequency"      # first groove pattern
        self.mid_s = 0.0
        self.tick_eta = None
        self.intensity = 1                 # 0 = LOW, 1 = MID, 2 = HIGH
        self.lvl = 0.0
        self.lvl_pk = 0.1
        self.level = 0.0                   # loudness (0..1), slowly scaled
        self.hi_s = 0.0
        self.snare_t = -99.0
        self.snare_pos = 0
        self.mid_pk = 0.02
        self.mid_raw = 0.0
        self.cur_ev = {}
        self.style = "mix"
        self.was_grooving = False
        self.fx_label = ""
        self.mode = "ambient"
        self.grooving = False
        self.amb_phase = 0.0
        self.room_hue_ph = 0.0     # phase of the colour wave (runs continuously)
        self.room_sw_ph = 0.0      # phase of the light sweep
        self.room_amp = 0.0        # hue difference, fades in and out smoothly
        self.room_depth = 0.0      # depth of the sweep, likewise
        self.bu_fx = "breathe"
        self.bu_start_beat = 0
        self.bu_start = 0.0
        self.bu_color = (0.0, 1.0)
        self.drop_fx = "none"
        self.drop_start_beat = 0
        self.drop_enter = -99.0
        self.scene_idx = 0
        self.scene_t = -99.0
        self.scene_hue = None
        self.scheme = ""
        self.sc = [(0.0, 1.0), (35.0, 1.0), (330.0, 0.85)]
        self.sc_tgt = list(self.sc)
        self.sc_from = list(self.sc)
        self.glide_t0, self.glide_dur = -99.0, 1.0
        self.impact_t = -99.0
        self.want_scene = False
        self.urgent = False
        self.prev_tgt = None
        self._new_scene(now, {})
        self.sc = list(self.sc_tgt)
        self.glide_t0 = -99.0

    @property
    def pal(self):
        return THEMES.get(self.theme)

    @staticmethod
    def _pick(options, current):
        """Next one in a fixed order: the same music gives the same show."""
        keys = list(options)
        return keys[(keys.index(current) + 1) % len(keys)] if current in keys else keys[0]

    # ---- controls (dashboard) ----
    def request_scene(self):
        """New colour from the next frame on (faded in slowly, as always)."""
        self.want_scene = True

    def set_theme(self, name, now, instant=False):
        """Pick a colour theme: 'auto' (mood of the music) or a fixed palette from THEMES."""
        if name not in THEMES:
            return False
        self.theme = name
        self._new_scene(now, self.cur_ev or {})
        self.glide_dur = GLIDE_THEME
        if instant:
            self.sc = list(self.sc_tgt)
            self.glide_t0 = -99.0
        return True

    # ---- scenes ----
    def _glide_to(self, now, target, dur):
        """Slowly (smoothstep) from the current colour to the new one: never sudden."""
        self.sc_from = list(self.sc)
        self.sc_tgt = list(target)
        self.glide_t0, self.glide_dur = now, max(0.5, dur)

    def _update_glide(self, now):
        f = (now - self.glide_t0) / self.glide_dur
        if f >= 1.0:
            self.sc = list(self.sc_tgt)
            return
        f = max(0.0, f)
        f = f * f * (3.0 - 2.0 * f)
        self.sc = [(lerp_hue(a[0], b[0], f), a[1] + (b[1] - a[1]) * f)
                   for a, b in zip(self.sc_from, self.sc_tgt)]

    def _new_scene(self, now, ev, contrast=False):
        self.scene_idx += 1
        self.scene_t = now
        dur = GLIDE_DROP if contrast else GLIDE_SCENE
        pal = self.pal
        if pal is not None:
            m = len(pal)
            self._glide_to(now, [(float(pal[(self.scene_idx + j) % m]), 1.0) for j in range(3)], dur)
            self.scene_hue = self.sc_tgt[0][0]
            self.scheme = "palette"
            return
        kn = ev.get("key_name") or "--"
        mode = "major" if (kn not in ("--", "") and not kn.endswith("m")) else "minor"
        lvl = 2 if contrast else self.intensity
        last = self.scene_hue
        opts = MOOD[(mode, lvl)]
        base = None
        for j in range(len(opts)):
            cand = float(opts[(self.scene_idx + j) % len(opts)])
            if last is None or abs(((cand - last + 180.0) % 360.0) - 180.0) > (45.0 if contrast else 20.0):
                base = cand
                break
        if base is None:        # everything looks like the previous colour: take the other mood
            other = MOOD[("major" if mode == "minor" else "minor", lvl)]
            base = float(other[self.scene_idx % len(other)])
        self.scheme = f"{mode}/{LEVEL_NAMES[lvl]}"
        self._glide_to(now, [(base, 1.0), ((base + 25.0) % 360.0, 1.0), (base, 0.3)], dur)
        self.scene_hue = base

    def _scene_logic(self, ev, now, state):
        """The colour stays; a new colour only at a new part of the music
        (drop: see _enter, kick back after a breakdown, or clearly different sound = often a new track)."""
        age = now - self.scene_t
        trig = self.want_scene
        self.want_scene = False
        if state in ("buildup", "silence"):
            return
        if ev["phrase_start"]:
            self.phrase_no += 1
        if state == "drop" and ev["phrase_start"] and now - self.drop_enter > 6.0:
            self.drop_fx = self._pick(DROP_ORDER, self.drop_fx)   # different pattern, same colour
            self.drop_start_beat = self.beat_no
        elif state != "drop" and self.grooving and ev["phrase_start"]:
            pool = LEVEL_PATTERNS[self.intensity]
            self.groove_pat = self._pick(pool, self.groove_pat) if self.groove_pat in pool else pool[0]
        if ev.get("kick_return"):
            self.crash_t = now                     # a little brighter in its own colour
            if age > 30.0:                         # a new colour at most once per 30 s
                trig = True
        if ev.get("section") == "novelty" and age > 30.0:
            trig = True
        if trig:
            self._new_scene(now, ev)

    def _enter(self, state, now, ev):
        if state == "buildup":
            self.bu_fx = self._pick(BUILDUP_FX, self.bu_fx)
            self.bu_start_beat, self.bu_start = self.beat_no, now
            self.bu_color = self.sc[0]
        elif state == "drop" and ev.get("drop"):
            # only on a REAL new drop: new colour + impact
            self.drop_fx = self._pick(DROP_ORDER, self.drop_fx)
            self.drop_start_beat = self.beat_no
            self.drop_enter = now
            self.pre_drop = (self.sc_tgt, self.scene_hue, self.scheme, self.scene_idx, self.scene_t)
            self._new_scene(now, ev, contrast=True)  # new colour, but slowly (5 s)
            self.impact_t = now                     # impact: everything full on in its own colour
            self.crash_t = -99.0

    # ---- one frame ----
    def frame(self, ev, now):
        dt = max(0.001, min(0.2, now - self.prev_t))
        self.prev_t = now
        n = self.n

        # groove stays groove until there has been no kick for 2 s (no flipping back and forth)
        self.grooving = ev["grooving"] or (now - self.last_kick < 2.0 and self.was_grooving)
        self.cur_ev = ev
        self.tick_eta = ev.get("tick_eta")
        # mids: follow sustained sound (vocals, synths), damp short hits (snare),
        # and rescale slowly (about 45 s) so it adapts to a different track
        m = ev.get("mid", 0.0)
        self.mid_raw += (m - self.mid_raw) * (1.0 - math.exp(-dt / (0.25 if m > self.mid_raw else 0.6)))
        self.mid_pk = max(self.mid_raw, self.mid_pk * math.exp(-dt / 45.0), 0.15)
        self.mid_s = clip(self.mid_raw / self.mid_pk)
        # loudness (bass + mids): smooth, slowly scaled -> louder = brighter, quieter = softer
        raw = 0.6 * ev.get("bass", 0.0) + 0.4 * ev.get("mid", 0.0)
        self.lvl += (raw - self.lvl) * (1.0 - math.exp(-dt / (0.5 if raw > self.lvl else 1.5)))   # slow: per part of the music
        self.lvl_pk = max(self.lvl, self.lvl_pk * math.exp(-dt / 45.0), 0.1)
        self.level = clip(self.lvl / self.lvl_pk)
        # highs (hi-hats): light up briefly, fade out softly
        hraw = ev.get("high", 0.0)
        self.hi_lvl += (hraw - self.hi_lvl) * (1.0 - math.exp(-dt / (0.3 if hraw > self.hi_lvl else 0.8)))
        self.hi_s = clip((self.hi_lvl - 0.05) / 0.35)
        # intensity level with hysteresis (only used at phrase boundaries to pick patterns)
        e = ev.get("energy", 0.0)
        if self.intensity < 2 and e > (0.62 if self.intensity == 1 else 0.40):
            self.intensity += 1
        elif self.intensity > 0 and e < (0.50 if self.intensity == 2 else 0.28):
            self.intensity -= 1
        if ev["tick"]:
            self.beat_no += 1
            self.last_tick = now
            self._ticks.append(now)
        if ev["onset"]:
            self.last_onset = now
        if ev["beat"]:
            self.last_kick = now
        bp_ = ev["beat_period"]
        tgt = 1.0 if now - self.last_kick < 1.6 * bp_ else 0.0
        self.kick_amp += (tgt - self.kick_amp) * (1.0 - math.exp(-dt / 0.4))
        if self.calib:                        # calibrating: only a short white flash on every beat
            self.mode, self.fx_label = "calibrate", "flash on the beat"
            on = now - self.last_tick < 0.12 and self.last_tick > 0
            return self._emit([(0.0, 0.0, 1.0 if on else 0.0)] * n, dt, INSTANT, True)
        self.bib = ev["beat_in_bar"]
        self._update_glide(now)

        state = ev["state"]
        # only show a buildup once it lasts a little (no short one-second 'fake buildups')
        if state == "buildup":
            if self.bu_seen is None:
                self.bu_seen = now
            if now - self.bu_seen < 1.2 and self.prev_state != "buildup":
                state = "normal"
        else:
            self.bu_seen = None
        if ev.get("drop_cancel") and self.pre_drop is not None:
            # it was only a single bass hit: calmly back to the colours from before
            tgt, self.scene_hue, self.scheme, self.scene_idx, self.scene_t = self.pre_drop
            self._glide_to(now, tgt, GLIDE_DROP)
            self.impact_t = -99.0
            self.pre_drop = None
        if state != self.prev_state or ev.get("manual_drop"):     # "Drop now" also works during a drop
            self._enter(state, now, ev)
            self.prev_state = state
        if self.grooving and not self.was_grooving:
            self.groove_pat = LEVEL_PATTERNS[self.intensity][0]
        self.was_grooving = self.grooving
        self._scene_logic(ev, now, state)

        bp = ev["beat_period"]
        since = now - self.last_tick
        if ev["gap"] and self.prev_state == "buildup" and now - self.bu_start > 3.0:
            self.fx_label = "silence before drop"
            return self._emit([(self.sc[0][0], 0.5, 0.03)] * n, dt, (1.5, 0.8, 0.05, 0.06), True)

        if state == "silence":
            self.fx_label, self.mode = "silence", "silence"
            return self._emit([(30.0, 0.6, 0.08)] * n, dt, TC_SILENCE, False)
        if state == "buildup":
            self.mode = "buildup"
            out, tc = self._buildup(ev, now, bp, since)
            return self._emit(out, dt, tc, ev["tick"])
        if state == "drop":
            self.mode = "drop"
            out, tc = self._drop(ev, now, bp, since), TC_DROP
        elif self.grooving:
            self.mode = "groove"
            out, tc = self._groove(ev, now, bp, since), TC_GROOVE
        else:
            self.mode = "ambient"
            amb = self._room(self._ambient(ev, now, dt), ev, now, dt, "ambient", bp, ambient=True)
            return self._emit(amb, dt, TC_AMBIENT, False)
        out = self._fill(out, ev, now, state, bp, since)
        out = self._apply_fx(out, ev, now, state, bp, since)
        out = self._room(out, ev, now, dt, state, bp, since=since)
        imp = now - self.impact_t
        if 0.0 <= imp < 1.0:                        # drop impact: full on, with a shock wave from the middle outwards
            res = []
            for i, (h, s_, v) in enumerate(out):
                dist = abs(i - (n - 1) / 2.0) / max((n - 1) / 2.0, 1.0)
                a = imp - 0.08 * dist                # outer lamps get the hit slightly later
                f = 0.0 if a < 0.0 else (1.0 if a < 0.15 else max(0.0, 1.0 - (a - 0.15) / 0.75))
                res.append((h, s_, max(v, 0.3 + 0.7 * f)))
            return self._emit(res, dt, tc, imp < 0.05)
        crash = max(0.0, 1.0 - (now - self.crash_t) / 1.2)   # kick back: a little brighter in its own colour
        if crash > 0:
            out = [(h, s_, max(v, 0.35 + 0.4 * crash)) for h, s_, v in out]
        return self._emit(out, dt, tc, ev["tick"])

    def _emit(self, colours, dt, tc, urgent):
        """Smooth transition per lamp; 'urgent' when this frame is a beat moment (then send without waiting)."""
        out = []
        big = False
        colours = [(c[0] % 360.0, clip(c[1]), clip(c[2])) for c in colours]
        for i, (sm, c) in enumerate(zip(self.sm, colours)):
            if self.prev_tgt is not None and i < len(self.prev_tgt):
                p = self.prev_tgt[i]
                if abs(c[2] - p[2]) > 0.25:
                    big = True
                elif c[2] > 0.15 and abs(((c[0] - p[0] + 180.0) % 360.0) - 180.0) > 40.0:
                    big = True
            sm.step(c, dt, tc)
            out.append((sm.h, sm.s, sm.v))
        self.prev_tgt = list(colours)
        self.urgent = bool(urgent or big)
        self._count_jumps([o[2] for o in out])
        return out

    def _count_jumps(self, vs):
        """Flicker check: a lamp gets more than 0.35 brighter within 0.12 s.

        Counts where the rise STARTED: on the beat (as it should, also when a pattern deliberately lets
        the outer lamps hit a little later), exactly on the offbeat (intended accent) or elsewhere (= flicker).
        """
        now = self.prev_t
        prev_t = self._emit_t if self._emit_t is not None else now
        self._emit_t = now
        if self._rise is None or len(self._rise) != len(vs):
            self._rise = [[False, now, v, False, v] for v in vs]
            return
        active = self.mode in ("groove", "drop", "ambient")
        bp = max(0.2, float(self.cur_ev.get("beat_period") or 0.5)) if self.cur_ev else 0.5
        for r, v in zip(self._rise, vs):
            if v > r[4] + 1e-6:
                if not r[0]:
                    r[0], r[1], r[2], r[3] = True, prev_t, r[4], False
                if (not r[3] and v - r[2] > 0.35 and now - r[1] <= 0.12 and active
                        and r[1] - self.last_jump > 0.2):
                    r[3] = True
                    self.last_jump = r[1]
                    kind = self._rise_kind(r[1], bp)
                    if kind != "beat":
                        lab = self.fx_label.split(" ->")[0] if self.fx_label else self.mode
                        tgt = self.offbeats if kind == "offbeat" else self.jumps
                        tgt[lab] = tgt.get(lab, 0) + 1
            else:
                r[0] = False
            r[4] = v

    def _rise_kind(self, t0, bp):
        """'beat', 'offbeat' or 'between': where does a rise that started at time t0 fall?"""
        if self.tick_eta is not None and self.tick_eta < 0.05:
            return "beat"                                   # right before the next tick
        ticks = [tk for tk in self._ticks if tk <= t0 + 0.06]
        if not ticks:
            return "beat"
        ago = t0 - ticks[-1]
        if ago < 0.12:
            return "beat"
        if abs(ago - bp / 2.0) < 0.06:
            return "offbeat"
        if bp - ago < 0.06:
            return "beat"
        return "between"

    # ---------------- room: colour wave + light sweep along the row of lamps ----------------
    def _room(self, out, ev, now, dt, state, bp, ambient=False, since=0.0):
        n = self.n
        if n < 2 or not out:
            return out
        bar = 4.0 * bp if 0.3 < bp < 0.8 else 2.0
        # targets: larger at HIGH and in the drop, smaller in quiet parts
        amp_t = ROOM_HUE[self.intensity] * (1.15 if state == "drop" else 1.0)
        dep_t = ROOM_SWEEP[self.intensity]
        if ambient:
            amp_t, dep_t = 0.7 * ROOM_HUE[0], 0.0
        elif state == "drop" and now - self.drop_enter < 8 * bp:
            dep_t = 0.0                                    # first 2 bars: all lamps together, full
        self.room_amp += (amp_t - self.room_amp) * (1.0 - math.exp(-dt / 3.0))
        self.room_depth += (dep_t - self.room_depth) * (1.0 - math.exp(-dt / 2.0))
        # colour wave: one round per 8 bars (max ±25°/s). Sweep: back and forth, 4 bars per side
        self.room_hue_ph = (self.room_hue_ph + dt / (8.0 * bar)) % 1.0
        self.room_sw_ph = (self.room_sw_ph + dt / (8.0 * bar)) % 1.0
        tri = 1.0 - abs(2.0 * self.room_sw_ph - 1.0)        # 0..1..0 (triangle)
        pos = (0.5 - 0.5 * math.cos(math.pi * tri)) * (n - 1)   # turn softly at the ends
        # the sweep only dims between the beats: the hit on the kick stays full on all lamps
        beat_w = 0.0 if ambient else self._swell(now, bp, since)
        keep = 1.0 - 0.9 * beat_w
        res = []
        for i, (h, s_, v) in enumerate(out):
            dh = self.room_amp * math.sin(2.0 * math.pi * (self.room_hue_ph - i / float(n)))
            g = math.exp(-((i - pos) ** 2) / (2.0 * 0.85 ** 2))
            vv = v * (1.0 - self.room_depth * (1.0 - g) * keep)
            ss = max(s_, ROOM_SAT_MIN) if (v > 0.05 and not ambient) else s_
            res.append(((h + dh) % 360.0, ss, vv))
        return res

    # ---------------- quiet part: vocals, pads, intro, breakdown ----------------
    def _ambient(self, ev, now, dt):
        n = self.n
        vocal = clip(ev["vocal"] * 1.3)
        self.fx_label = "ambient (vocals)" if vocal > 0.35 else "ambient"
        bp_ = ev.get("beat_period") or 0.0
        cyc = 8.0 * bp_ if 0.3 < bp_ < 0.8 else 16.0          # one wave per 2 bars
        self.amb_phase = (self.amb_phase + dt / cyc) % 1.0
        env = clip(ev["mid_env"])
        lvl = 0.12 + 0.48 * env * (0.6 + 0.4 * clip(ev["energy"] * 1.5))
        h0, s0 = self.sc[0]
        out = []
        for i in range(n):
            ph = self.amb_phase + i / max(n, 1)
            h = (h0 + 12.0 * math.sin(2 * math.pi * ph)) % 360.0     # colour stays, sways a tiny bit
            wave = 0.6 + 0.4 * math.cos(2 * math.pi * (self.amb_phase + i / max(n, 1)))
            out.append((h, clip(0.85 * s0 + 0.1), clip(lvl * wave, 0.04, 0.7)))
        return out

    # ---------------- groove ----------------
    def _swell(self, now, bp, since, decay=None):
        """Response to the beat (0..1), only when there really are kicks.
        mix/wild: a solid hit ON the beat that drops back to dimmed quickly.
        calm:     a smooth wave, bright on the beat and soft in between."""
        if self.style == "calm":
            if since < 0.5 * bp or self.tick_eta is None:
                ph = since / bp
            else:
                ph = 1.0 - min(self.tick_eta, 0.5 * bp) / bp
            w = (0.5 + 0.5 * math.cos(2 * math.pi * min(max(ph, 0.0), 1.0))) ** 1.3
            return self.kick_amp * w
        dec = 0.2 if self.style == "mix" else 0.15
        hold = 0.08                                     # stay full briefly: bulbs in colour mode fade themselves too
        w = 1.0 if since < hold else math.exp(-(since - hold) / dec)
        eta = self.tick_eta
        if eta is not None and 0.0 <= eta < 0.03:       # ramp up very briefly right before the tick
            w = max(w, 1.0 - eta / 0.03)
        return self.kick_amp * w

    def _hit(self, ago, bp, decay=None):
        """One hit that happened 'ago' seconds ago (0..1). For offbeats and delayed lamps."""
        if ago < 0.0 or ago > 2.0 * bp:
            return 0.0
        if self.style == "calm":
            ph = min(ago / bp, 1.0)
            return self.kick_amp * (0.5 + 0.5 * math.cos(2 * math.pi * ph)) ** 1.3
        dec = decay or (0.2 if self.style == "mix" else 0.15)
        return self.kick_amp * (1.0 if ago < 0.08 else math.exp(-(ago - 0.08) / dec))

    def _flow_pos(self, now, bp, since):
        """Continuous position in beats (no jumps)."""
        return self.beat_no + min(since / max(bp, 0.2), 1.0)

    def _pattern(self, name, h, s0, floor, peak, sw, k, now, bp, since):
        """One colour. Brightness = floor + range x (loudness + kick swell) x pattern weight."""
        n = self.n
        span = peak - floor
        # loudness (slow) decides how bright everything is; the kick adds a soft swell on top
        depth = {"calm": 0.35, "mix": 0.9, "wild": 0.95}[self.style]
        drive = clip((1.0 - depth + depth * sw) * (0.8 + 0.2 * self.level))
        if n == 1 or name in ("together", "slam"):
            return [(h, s0, floor + span * drive)] * n
        mid = n // 2 if n % 2 else None
        if name == "offbeat":
            # house: kick = middle, offbeat (hi-hat) = outer lamps. Both bright, dimmed in between.
            # offbeat softer than the kick and with a short ramp: pulsing, no flicker
            ago = since - bp / 2.0
            ramp = clip((ago + 0.12) / 0.12) if ago < 0 else 1.0
            off = (self._hit(max(ago, 0.0), bp, 0.18) if ago >= 0 else self.kick_amp * ramp ** 2) * 0.45 * (0.7 + 0.3 * self.hi_s)
            res = []
            for i in range(n):
                centre = (i == mid) if mid is not None else (i % 2 == 0)
                w = sw if centre else off
                res.append((h, s0, floor + span * clip((1.0 - depth + depth * w) * (0.8 + 0.2 * self.level))))
            return res
        if name == "fan-out":
            # the kick bursts from the middle outwards: outer lamps slightly later and longer
            d = min(0.045, bp / 10.0)
            res = []
            for i in range(n):
                dist = abs(i - (n - 1) / 2.0) / max((n - 1) / 2.0, 1.0)
                w = sw if dist < 0.01 else 0.92 * self._hit(since - d * dist, bp, 0.28)
                res.append((h, s0, floor + span * clip((1.0 - depth + depth * w) * (0.8 + 0.2 * self.level))))
            return res
        if name == "frequency":
            bands = (["mid", "bass", "high"] if n == 3 else ["bass", "mid", "high"]) if n >= 3 else ["bass", "mid"]
            res = []
            for i in range(n):
                b = bands[i % len(bands)]
                if b == "bass":
                    res.append((h, s0, floor + span * drive))
                elif b == "mid":
                    res.append((h, s0, floor + span * (0.25 + 0.45 * self.mid_s) * (0.35 + 0.65 * sw)))
                else:
                    res.append((h, 0.6 * s0, floor + span * (0.2 + 0.45 * self.hi_s) * (0.35 + 0.65 * sw)))
            return res
        pos = self._flow_pos(now, bp, since)
        dim = floor + span * (1.0 - depth) * 0.8
        if self.style != "calm" and name == "alternate":        # in turn, per beat
            mid = n // 2 if n % 2 else None
            res = []
            for i in range(n):
                grp = (i == mid) if mid is not None else (i % 2 == 0)
                act = grp == (k % 2 == 0)
                res.append((h, s0, floor + span * drive if act else dim))
            return res
        if self.style != "calm" and name == "bounce":           # the bright lamp jumps on per beat
            seq = list(range(n)) + list(range(n - 2, 0, -1))
            head = seq[k % len(seq)]
            return [(h, s0, floor + span * drive if i == head else floor + span * drive * 0.3)
                    for i in range(n)]
        if name == "wave":
            ph = (now / (8.0 * bp)) % 1.0
            res = []
            for i in range(n):
                w = 0.5 + 0.5 * math.cos(2 * math.pi * (ph - i / n))
                res.append((h, s0, floor + span * drive * (0.35 + 0.65 * w)))
            return res
        if name == "alternate":
            res = []
            mid = n // 2 if n % 2 else None
            for i in range(n):
                grp = (i == mid) if mid is not None else (i % 2 == 0)
                w = 0.5 + 0.5 * math.cos(math.pi * (pos + (0.0 if grp else 1.0)))
                res.append((h, s0, floor + span * drive * (0.3 + 0.7 * w)))
            return res
        # bounce: a bright spot glides back and forth (2 beats per side)
        cyc = (pos / 2.0) % (2 * (n - 1))
        p = cyc if cyc <= n - 1 else 2 * (n - 1) - cyc
        return [(h, s0, floor + span * drive * (0.3 + 0.7 * math.exp(-((i - p) ** 2) / 0.6))) for i in range(n)]

    def _groove(self, ev, now, bp, since):
        h, s0 = self.sc[0]
        lvl = self.intensity
        peak = LEVEL_PEAK[lvl] + {"calm": -0.08, "mix": 0.0, "wild": 0.07}[self.style]
        floor = {0: 0.22, 1: 0.16, 2: 0.12}[lvl]
        sw = self._swell(now, bp, since, {"calm": 0.30, "mix": 0.22, "wild": 0.17}[self.style])
        if ev.get("state") == "breakdown":
            # bass gone, beat keeps running: the middle breathes softly, outer lamps tick along on the beat
            self.fx_label = "groove without bass"
            n = self.n
            mid = n // 2 if n % 2 else None
            ph = ((self.beat_no % 4) + min(since / max(bp, 0.2), 1.0)) / 4.0
            breath = 0.5 - 0.5 * math.cos(2 * math.pi * ph)
            res = []
            for i in range(n):
                if i == mid:
                    res.append((h, s0, 0.08 + 0.22 * breath))
                else:
                    res.append((h, s0, floor + (0.6 * peak - floor) * (0.3 + 0.7 * sw)))
            return res
        pool = LEVEL_PATTERNS[lvl]
        pat = self.groove_pat if self.groove_pat in PATTERNS else pool[0]
        self.fx_label = f"groove {LEVEL_NAMES[lvl]}: {pat}"
        return self._pattern(pat, h, s0, floor, peak, sw, self.beat_no, now, bp, since)

    def _fill(self, out, ev, now, state, bp, since):
        """Every 16 bars, in the last bar before the new phrase: a short effect.
        Only with enough energy and when the bar count is locked. Nothing faster than ~3x/s per lamp."""
        plen = getattr(self, "phrase_len", 8)
        last_bar = ev["bar_pos"] == plen - 1 and (self.phrase_no % 2 == 1 or self.intensity == 2 or state == "drop")
        if not (last_bar and self.style != "calm" and self.intensity >= 1 and self.kick_amp > 0.5):
            self.fill_active = None
            return out
        if self.fill_active is None:
            self.fill_no += 1
            self.fill_active = FILLS[self.fill_no % len(FILLS)]
        n = self.n
        name = self.fill_active
        h, s0 = self.sc[0]
        sw = self._swell(now, bp, since)
        hi = 0.15 + 0.85 * sw
        self.fx_label = f"effect: {name}"
        if name == "roll":                        # light rolls across the lamps, per half beat
            step = self.beat_no * 2 + (1 if since > bp / 2 else 0)
            seq = list(range(n)) + list(range(n - 2, 0, -1)) if n > 1 else [0]
            head = seq[step % len(seq)]
            ph = (since % (bp / 2)) / (bp / 2)
            return [(h, s0, 1.0 - 0.6 * ph if i == head else 0.12) for i in range(n)]
        if name == "stop":                        # hit for 2.5 beats, then dark until the 1 of the new phrase
            if self.bib < 2 or (self.bib == 2 and since < bp / 2):
                return [(h, s0, max(v, 0.15 + 0.85 * sw)) for (_, _, v) in out]
            return [(h, s0, 0.03)] * n
        if name == "sweep":                       # every beat the light runs from left to right
            res = []
            for i in range(n):
                w = self._hit(since - i * bp / (2.0 * max(n - 1, 1)), bp, 0.15)
                res.append((h, s0, 0.08 + 0.92 * w))
            return res
        if name == "double":                      # double time: outer lamps on the beat, middle in between
            mid = n // 2 if n % 2 else None
            off = self._hit(since - bp / 2.0, bp, 0.15)
            return [(h, s0, 0.08 + 0.92 * (off if (i == mid or (mid is None and i % 2)) else sw))
                    for i in range(n)]
        lit = min(n, self.bib + 1) if n > 1 else 1   # stack: one more lamp per beat, everything bright on the 4
        return [(h, s0, hi if i < lit else 0.1) for i in range(n)]

    # ---------------- DJ effects (Color FX) as a layer on top ----------------
    def _apply_fx(self, out, ev, now, state, bp, since):
        n = self.n
        lp = ev.get("lp", 0)
        if lp > 0.35 and not (state == "drop" and now - self.drop_enter < 4.0):
            # low-pass filter on the mixer: 'tunnel', the light pulls back to the middle lamp
            self.fx_label = "LOW-PASS"
            k = clip((lp - 0.35) / 0.65)
            res = []
            for i, (h, s_, v) in enumerate(out):
                dist = abs(i - (n - 1) / 2.0) / max((n - 1) / 2.0, 1.0)   # 0 = middle, 1 = outside
                res.append((h, s_, v * (1 - (0.4 + 0.5 * dist) * k) + 0.03))
            return res
        return out

    # ---------------- buildup: one colour that gets brighter and whiter ----------------
    def _buildup(self, ev, now, bp, since):
        n = self.n
        inten = clip((ev["score"] - 0.4) / 0.55)
        h, s0 = self.bu_color
        fx = self.bu_fx if self.bu_fx in BUILDUP_FX else "pulse"
        s = clip(s0 * (1.0 - 0.85 * inten ** 1.6))
        plen = getattr(self, "phrase_len", 8)
        if inten > 0.55 and now - self.bu_start > 4.0 and ev.get("bar_pos") == plen - 1 and n >= 2:
            # last bar before the (expected) drop: count down 3-2-1-dark
            self.fx_label = f"{fx} -> countdown"
            left = n - self.bib                     # beat 1: all lamps, beat 4: none left
            res = []
            for i in range(n):
                on = (sorted(range(n), key=lambda j: -abs(j - (n - 1) / 2.0)).index(i)) >= n - left
                res.append((h, min(s, 0.4), 1.0 if on else 0.02))
            return res, (1.5, 0.7, 0.03, 0.06)
        if inten > 0.85 and now - self.bu_start > 3.0:
            # end of the buildup: everything swells calmly to bright, almost white (no flashing)
            self.fx_label = f"{fx} -> swell"
            return [(h, min(s, 0.15), 1.0)] * n, (0.3, 0.6, 0.5, 0.3)
        self.fx_label = fx
        floor = 0.08 + 0.45 * inten                 # the base rises: less contrast, more tension
        if fx == "pulse":
            per = bp if inten < 0.6 else bp / 2
            amp = 1.0 if per >= 0.34 else 0.35        # faster than 3x per second: much less contrast
            ph = (since % per) / per
            return [(h, s, floor + (1.0 - floor) * (0.45 + 0.4 * amp * (0.5 + 0.5 * math.cos(2 * math.pi * ph))))] * n, TC_BUILD
        if fx == "accelerate":
            mult = 0.5 if inten < 0.3 else (1.0 if inten < 0.65 else 2.0)   # per 2 beats -> per half beat
            pos = (self.beat_no - self.bu_start_beat) + min(since / max(bp, 0.2), 1.0)
            step = int(pos * mult)
            seq = list(range(n)) + list(range(n - 2, 0, -1)) if n > 1 else [0]
            head = seq[step % len(seq)]
            ago = (pos * mult - step) * bp / mult
            w = 1.0 if ago < 0.06 else math.exp(-(ago - 0.06) / 0.18)
            return [(h, s, (floor + (1.0 - floor) * w) if i == head else floor * 0.8) for i in range(n)], \
                (1.5, 0.7, 0.02, 0.08)
        if fx == "fill":
            k = self.beat_no - self.bu_start_beat
            if n == 1:
                return [(h, s, floor + (1.0 - floor) * ((k % 4) + 1) / 4)], TC_BUILD
            lit = k % (n + 1)
            return [(h, s, (0.4 + 0.6 * inten) if i < lit else max(floor, 0.25)) for i in range(n)], (0.3, 0.1, 0.25, 0.5)
        if fx == "siren":
            period = max(bp * (2.0 - 1.2 * inten), bp * 0.75)
            res = []
            for i in range(n):
                ph = (((now - self.bu_start) / period) + 0.5 * i / n) % 1.0
                res.append((h, s, floor + (1.0 - floor) * ph ** 1.6))
            return res, TC_BUILD
        if fx == "snare-chase":
            if self.last_onset > self.snare_t and now - self.snare_t > 0.34:   # at most ~3 steps per second
                self.snare_t = now
                self.snare_pos += 1
            j = self.snare_pos % n
            hit = math.exp(-(now - self.snare_t) / 0.3)
            return [(h, s, floor + (1.0 - floor) * (hit if (n == 1 or i == j) else 0.2 * hit))
                    for i in range(n)], TC_BUILD
        per = bp * (2.0 if inten < 0.5 else 1.0)                    # breathe
        ph = ((now - self.bu_start) % per) / per
        return [(h, s, floor + (1.0 - floor) * (0.5 - 0.5 * math.cos(2 * math.pi * ph)))] * n, TC_BUILD

    # ---------------- drop: impact, then patterns on every beat ----------------
    def _drop(self, ev, now, bp, since):
        fx = self.drop_fx if self.drop_fx in DROP_FX else "slam"
        h, s0 = self.sc[0]
        k = max(0, self.beat_no - self.drop_start_beat)
        first = now - self.drop_enter < 32 * bp            # first phrase of the drop: everything at 100%
        peak = 1.0 if first else 0.92
        floor = 0.12
        sw = self._swell(now, bp, since)
        if now - self.drop_enter < 8 * bp:                 # first 2 bars: everything hits together, stays full longer
            w = 1.0 if since < 0.14 else math.exp(-(since - 0.14) / 0.25)
            self.fx_label = "DROP: impact"
            return [(h, s0, 0.2 + 0.8 * self.kick_amp * w)] * self.n
        self.fx_label = f"DROP: {fx}"
        return self._pattern(fx, h, s0, floor, peak, sw, k, now, bp, since)
