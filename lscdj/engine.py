"""De verwerkingsketen per audioblok: analyse -> (rekordbox) -> lichtshow -> uitvoer.

Zowel de live show (`run`) als de set-analyse (`analyse`) gebruiken deze klasse, zodat het rapport
precies laat zien wat de lampen live zouden doen.
"""
import math
import traceback
from collections import deque

from .analysis import Analyzer
from .runtime import log
from .show import ATTACK_COMP, NIVEAU_NAAM, STIJLEN, THEMAS, Show
from .util import clip, hsv_to_hex, lerp_hue

PAUZE_KLEUR = (30.0, 0.45, 0.6)      # 'gewoon licht': warm wit-achtig, rustig
MODE_NAAM = {"ambient": "rustig stuk", "groove": "groove", "buildup": "buildup", "drop": "drop",
             "silence": "stilte", "kalibreer": "kalibreren"}
DROP_NAAM = {"buildup": "na buildup", "return": "bas terug na breakdown"}
MAX_LATENCY_MS = 425.0


def latency_to_lead(latency_ms):
    """Latency (vertraging wifi + lamp, ms) -> hoe ver vóór de beat het licht gestuurd wordt (s)."""
    return clip(float(latency_ms), 0.0, MAX_LATENCY_MS) / 1000.0 + ATTACK_COMP


def lead_to_latency(lead):
    return round((lead - ATTACK_COMP) * 1000.0)


class Engine:
    def __init__(self, sr, block, n_lamps, latency_ms=100.0, *, max_rate=10.0, safe=False, phrase=8,
                 use_key=True, sens=1.0, stijl="mix", thema="auto", max_helderheid=1.0, rbx=None, now=0.0,
                 max_events=400, log_events=True):
        self.an = Analyzer(sr=sr, block=block, sensitivity=sens, lead=latency_to_lead(latency_ms),
                           phrase=phrase, use_key=use_key)
        self.show = Show(n_lamps, max_rate, safe=safe, now=now)
        self.show.phrase_len = phrase
        self.show.stijl = stijl if stijl in STIJLEN else "mix"
        if thema in THEMAS and thema != "auto":
            self.show.set_theme(thema, now, instant=True)
        self.n = n_lamps
        self.phrase = phrase
        self.rbx = rbx
        self.rbx_on = False
        self.max_helderheid = clip(float(max_helderheid), 0.05, 1.0)
        self.pauze = False
        self._pauze_mix = 0.0
        self.events = deque(maxlen=max_events)
        self.log_events = log_events
        self.errors = 0
        self.ev = None
        self.out = [(0.0, 0.0, 0.0)] * n_lamps
        self._prev_mode = None
        self._prev_fx = ""
        self._last_bpm_log = -99.0
        self._now = now

    # ------------------------------------------------------------------ instellingen
    @property
    def latency_ms(self):
        return lead_to_latency(self.an.lead)

    def set_latency(self, ms):
        self.an.lead = latency_to_lead(ms)
        return self.latency_ms

    def settings(self):
        return {"latency_ms": self.latency_ms, "stijl": self.show.stijl, "thema": self.show.thema,
                "max_helderheid": round(self.max_helderheid, 2), "kalibreer": bool(self.show.calib),
                "pauze": bool(self.pauze)}

    def apply(self, cmd, now):
        """Wijziging uit het dashboard toepassen. Geeft terug wat er opgeslagen moet worden."""
        save = {}
        if "latency_ms" in cmd:
            save["latency_ms"] = self.set_latency(cmd["latency_ms"])
        if "latency_delta" in cmd:
            save["latency_ms"] = self.set_latency(self.latency_ms + float(cmd["latency_delta"]))
        if cmd.get("stijl") in STIJLEN:
            self.show.stijl = cmd["stijl"]
            save["stijl"] = self.show.stijl
        if cmd.get("thema") in THEMAS:
            self.show.set_theme(cmd["thema"], now)
            save["thema"] = self.show.thema
        if "max_helderheid" in cmd:
            self.max_helderheid = clip(float(cmd["max_helderheid"]), 0.05, 1.0)
            save["max_helderheid"] = round(self.max_helderheid, 2)
        if "kalibreer" in cmd:
            self.show.calib = bool(cmd["kalibreer"])
        if "pauze" in cmd:
            self.pauze = bool(cmd["pauze"])
        if cmd.get("nieuwe_kleur"):
            self.show.request_scene()
        if cmd:
            self.note(self.ev["t"] if self.ev else 0.0, "instelling",
                      "instelling: " + ", ".join(f"{k} = {v}" for k, v in cmd.items()))
        return save

    # ------------------------------------------------------------------ per blok
    def step(self, block, now):
        """Verwerk één audioblok. Geeft (ev, kleuren per lamp) terug, of None bij een (opgevangen) fout."""
        dt = max(0.0, min(0.2, now - self._now))
        self._now = now
        try:
            ev = self.an.process(block)
        except Exception:                       # nooit crashen midden in een set
            self.errors += 1
            if self.errors < 20:
                log("analyse-fout: " + traceback.format_exc().replace("\n", " | "))
            return None
        self.rbx_on = bool(self.rbx and self.rbx.apply(ev, now, self.an.lead))
        try:
            colours = self.show.frame(ev, now)
        except Exception:
            self.errors += 1
            if self.errors < 20:
                log("show-fout: " + traceback.format_exc().replace("\n", " | "))
            return None
        self.ev = ev
        self.out = self._output(colours, dt)
        self._track(ev)
        return ev, self.out

    def _output(self, colours, dt):
        """Laatste laag: pauze ('gewoon licht', zacht in- en uitgefaded) en maximale helderheid."""
        k = 1.0 - math.exp(-dt / 0.6) if dt > 0 else 0.0
        self._pauze_mix += ((1.0 if self.pauze else 0.0) - self._pauze_mix) * k
        g = self.max_helderheid
        m = self._pauze_mix
        if m < 0.002 and g >= 0.999:
            return colours
        out = []
        for h, s, v in colours:
            v = v * g
            if m >= 0.002:
                ph, ps, pv = PAUZE_KLEUR
                h, s, v = lerp_hue(h, ph, m), s + (ps - s) * m, v + (pv - v) * m
            out.append((h, s, v))
        return out

    # ------------------------------------------------------------------ logboek / gebeurtenissen
    def note(self, t, kind, text, to_log=True):
        self.events.append({"t": round(t, 2), "kind": kind, "text": text})
        if to_log and self.log_events:
            log(f"{t:7.1f}s  {text}")

    def _track(self, ev):
        """Wat hoorde het programma en wat deed het licht? (logboek, dashboard en rapport)"""
        t = ev["t"]
        sh = self.show
        mode = sh.mode
        if ev["drop"]:
            kind = DROP_NAAM.get(ev.get("drop_kind"), ev.get("drop_kind") or "")
            self.note(t, "drop", f"DROP ({kind}), {ev['bpm']:.1f} BPM, bas was {ev.get('lowbass_len', 0):.1f} s weg, "
                                 f"patroon {sh.drop_fx}")
        if mode != self._prev_mode:
            if self._prev_mode is not None:
                if self.log_events:
                    log(f"{t:7.1f}s  {self._prev_mode} -> {mode}  (score {ev['score']:.2f}, energie {ev['energy']:.2f})")
                self.note(t, "mode", MODE_NAAM.get(mode, mode), to_log=False)
            self._prev_mode = mode
        if ev.get("drop_cancel"):
            self.note(t, "drop_cancel", "drop ingetrokken (losse bas-klap)")
        if ev.get("kick_return"):
            self.note(t, "kick_return", "kick terug")
        fxl = sh.fx_label.split(" ->")[0]
        if fxl != self._prev_fx and (fxl.startswith("effect") or fxl in ("LOW-PASS", "stilte voor drop")):
            self.note(t, "fx", fxl)
        self._prev_fx = fxl
        if t - self._last_bpm_log > 30 and ev["bpm"]:
            self._last_bpm_log = t
            self.note(t, "tempo", f"{ev['bpm']:.1f} BPM, toonsoort {ev['key_name']}, niveau {NIVEAU_NAAM[sh.niveau]}")

    # ------------------------------------------------------------------ dashboard
    def snapshot(self, bulbs=None, extra=None):
        ev = self.ev or {}
        sh = self.show
        lamps = []
        for i, c in enumerate(self.out):
            d = {"rgb": hsv_to_hex(c), "v": round(float(c[2]), 3), "name": f"lamp {i + 1}", "ok": True}
            if bulbs and i < len(bulbs):
                d.update(bulbs[i].status())
            lamps.append(d)
        snap = {
            "t": round(float(ev.get("t", 0.0)), 2),
            "bpm": round(float(ev.get("bpm", 0.0)), 1),
            "key": ev.get("key_name", "--"),
            "mode": sh.mode, "mode_naam": MODE_NAAM.get(sh.mode, sh.mode), "fx": sh.fx_label,
            "niveau": NIVEAU_NAAM[sh.niveau], "energy": round(float(ev.get("energy", 0.0)), 2),
            "beat_in_bar": int(ev.get("beat_in_bar", 0)), "bar_pos": int(ev.get("bar_pos", 0)),
            "phrase": self.phrase, "beat_no": sh.beat_no, "kick": bool(ev.get("beat")),
            "lamps": lamps, "rbx": self.rbx_on, "errors": self.errors,
            "settings": self.settings(), "events": list(self.events)[-15:],
        }
        if extra:
            snap.update(extra)
        return snap
