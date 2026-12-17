"""Lichtshow: werkt als een lichtontwerper.

  - rustig stuk zonder kick (zang, pads)  -> trage golf in één kleur, GEEN beatflitsen
  - groove (kick)                          -> patronen in de maat, fel óp de kick, gedimd ertussen
  - buildup                                -> één kleur die steeds feller/witter/sneller wordt
  - drop                                   -> inslag in de eigen kleur, dan dikke patronen
Kleur verandert alleen langzaam en alleen bij een nieuw deel van de muziek; helderheid reageert op de beat.
"""
import math
import time
from collections import deque

from .util import clip, lerp_hue

# Kleurthema's: 'auto' = kleur volgt de stemming van de muziek (toonsoort + energie).
# De andere zijn vaste paletten; bij elke nieuwe scène (drop, nieuw nummer) schuift de kleur één plek op.
THEMAS = {
    "auto": None,
    "warm": [0, 25, 45, 330],
    "vuur": [0, 15, 30, 350],
    "zonsondergang": [15, 340, 285, 35],
    "neon": [300, 190, 265, 330],
    "oceaan": [180, 200, 225, 255],
    "toxic": [90, 120, 160, 60],
    "rave": [0, 120, 240, 55, 300, 175],
}
STIJLEN = ("rustig", "mix", "wild")

BUILDUP_FX = {
    "opbouw": "Puls op elke beat, steeds feller en witter (later op halve beats)",
    "versnellen": "Een fel punt kaatst over de lampen, steeds sneller",
    "vullen": "Lampen gaan één voor één aan, per beat",
    "sirene": "Lampen zwellen steeds sneller aan",
    "snareloop": "Elke snare-tik schuift het licht een lamp verder",
    "ademen": "Rustig ademen dat steeds sneller en feller wordt",
}
# laatste maat van een felle buildup: aftellen 3-2-1-donker, dan de drop
# patronen voor groove en drop: zelfde kleur, vloeiende beweging, altijd op de kick
# 'fills': af en toe een effect in de laatste maat voor een nieuwe frase (vaste volgorde)
FILLS = ["stop", "rol", "trap", "dubbel", "opbouw"]   # alleen helderheid en beweging, kleur blijft
PATRONEN = {
    "frequentie": "Middelste lamp zwelt op de bas/kick, buitenlampen volgen zang/synths en hi-hats",
    "samen": "Alle lampen zwellen samen aan op de kick en volgen de luidheid",
    "golf": "Helderheidsgolf rolt vloeiend over de lampen (één ronde per 2 maten)",
    "wissel": "Middelste en buitenste lampen zwellen om de beurt aan, vloeiend in de maat",
    "loop": "Een fel punt glijdt in de maat heen en weer over de lampen",
    "offbeat": "House: middelste lamp op de kick, buitenste lampen op de offbeat (hi-hat)",
    "uitwaaier": "Elke kick knalt vanuit het midden naar buiten",
}
# intensiteitsniveau (zoals de 'Mood' LOW/MID/HIGH van rekordbox): bepaalt patronen en hoe fel
NIVEAU_PAT = {0: ["golf", "samen"], 1: ["frequentie", "uitwaaier", "samen", "golf"],
              2: ["uitwaaier", "offbeat", "frequentie", "loop", "wissel"]}
NIVEAU_PIEK = {0: 0.75, 1: 0.88, 2: 0.97}       # groove: fel op de beat; alleen de drop gaat naar 100%
NIVEAU_NAAM = {0: "LAAG", 1: "MIDDEN", 2: "HOOG"}
DROP_FX = {"klap": "Alle lampen zwellen hard aan op de kick", **PATRONEN}
DROP_ORDER = ["uitwaaier", "offbeat", "loop", "klap", "wissel", "frequentie"]
# --- RUIMTE-laag: licht dat je op muren en plafond ziet, niet alleen in de lampen ---
# Kijk je recht in een lamp, dan zie je alleen helderheid. De kamer zie je pas bewegen als de lampen
# onderling verschillen: een kleurgolf (tint rolt door de rij) en een lichtzwaai (de felste plek
# schuift heen en weer). Die twee lopen de hele tijd, onder de beat-reactie.
ROOM_HUE = {0: 18.0, 1: 32.0, 2: 44.0}     # graden tintverschil tussen de lampen (per niveau)
ROOM_SWEEP = {0: 0.30, 1: 0.42, 2: 0.52}   # hoe diep de zwaai dimt aan de kant waar het licht niet is
ROOM_SAT_MIN = 0.86                        # verzadigd op de muur: wit/pastel zie je daar nauwelijks
ATTACK_COMP = 0.025    # s: licht op de aanslag van de kick, niet op de piek van de bas
GLIDE_SCENE = 8.0      # s: zo lang duurt een gewone kleurwissel (langzaam, nooit ineens)
GLIDE_DROP = 5.0       # s: kleurwissel bij een drop
GLIDE_THEMA = 2.5      # s: ander kleurthema gekozen in het dashboard
# kleur op stemming (onderzoek: snel/majeur -> licht, warm, geel; traag/mineur -> donker, blauw;
# hard en energiek -> rood). Per (toonsoort, niveau) een paar passende tinten.
STEMMING = {
    ("mineur", 2): [0, 345, 15],      # rood / karmijn
    ("mineur", 1): [280, 300, 262],   # paars / magenta
    ("mineur", 0): [228, 212, 248],   # diepblauw / indigo
    ("majeur", 2): [32, 45, 18],      # oranje / amber / goud
    ("majeur", 1): [330, 318, 345],   # warm roze / magenta
    ("majeur", 0): [186, 170, 200],   # teal / cyaan
}

# tijdconstanten (kleur, verzadiging, helderder, donkerder) in seconden; 0 = direct
INSTANT = (0.0, 0.0, 0.0, 0.0)
# Kleur (tint) en verzadiging lopen ALTIJD langzaam; alleen de helderheid mag snel (op de beat).
TC_AMBIENT = (2.0, 1.2, 0.35, 0.7)
TC_GROOVE = (1.5, 0.8, 0.015, 0.04)      # direct fel op de beat, zacht terug
TC_BUILD = (1.5, 0.7, 0.05, 0.12)
TC_DROP = (1.5, 0.8, 0.01, 0.04)
TC_SILENCE = (2.0, 1.2, 0.5, 1.0)


class Smoother:
    """Zachte overgang per lamp. Kleur wisselt onzichtbaar als de lamp (bijna) uit is."""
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
            self.h = th                      # lamp is (bijna) uit: onzichtbaar
        else:
            self.h = lerp_hue(self.h, th, k(tau_h))
        self.s += (ts - self.s) * k(tau_s)
        self.v += (tv - self.v) * k(tau_up if tv > self.v else tau_dn)


class Show:
    def __init__(self, n_bulbs, max_rate, safe=False, now=None):
        now = time.monotonic() if now is None else now
        self.n = max(1, n_bulbs)
        # minimale tijd voor één aan+uit-cyclus; veilig = max 3 flitsen per seconde
        self.min_period = max(2.0 / max_rate, 1.0 / 3.0) if safe else 2.0 / max_rate
        self.safe = safe
        self.sm = [Smoother() for _ in range(self.n)]
        self.prev_t = now
        self.prev_state = None
        self.thema = "auto"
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
        self.jumps = {}            # sprongen in helderheid TUSSEN de beats (zou niet moeten), per effect
        self.offbeats = {}         # bedoelde accenten precies op de offbeat (patronen 'offbeat', 'dubbel', ...)
        self.last_jump = -99.0
        self._ticks = deque(maxlen=8)
        self._rise = None          # per lamp: [stijgt, starttijd, startwaarde, geteld, vorige waarde]
        self._emit_t = None
        self.groove_pat = "frequentie"     # eerste groove-patroon
        self.mid_s = 0.0
        self.tick_eta = None
        self.niveau = 1
        self.lvl = 0.0
        self.lvl_pk = 0.1
        self.level = 0.0
        self.hi_s = 0.0
        self.snare_t = -99.0
        self.snare_pos = 0
        self.mid_pk = 0.02
        self.mid_raw = 0.0
        self.cur_ev = {}
        self.stijl = "mix"
        self.was_grooving = False
        self.fx_label = ""
        self.mode = "ambient"
        self.grooving = False
        self.amb_phase = 0.0
        self.room_hue_ph = 0.0     # fase van de kleurgolf (loopt continu door)
        self.room_sw_ph = 0.0      # fase van de lichtzwaai
        self.room_amp = 0.0        # tintverschil, loopt zacht in en uit
        self.room_depth = 0.0      # diepte van de zwaai, idem
        self.bu_fx = "ademen"
        self.bu_start_beat = 0
        self.bu_start = 0.0
        self.bu_color = (0.0, 1.0)
        self.drop_fx = "split"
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
        self.inslag_t = -99.0
        self.want_scene = False
        self.urgent = False
        self.prev_tgt = None
        self._new_scene(now, {})
        self.sc = list(self.sc_tgt)
        self.glide_t0 = -99.0

    @property
    def pal(self):
        return THEMAS.get(self.thema)

    @staticmethod
    def _pick(options, current):
        """Volgende in vaste volgorde: dezelfde muziek geeft dezelfde show."""
        keys = list(options)
        return keys[(keys.index(current) + 1) % len(keys)] if current in keys else keys[0]

    # ---- bediening (dashboard) ----
    def request_scene(self):
        """Nieuwe kleur bij het volgende frame (langzaam ingefaded, zoals altijd)."""
        self.want_scene = True

    def set_theme(self, name, now, instant=False):
        """Kleurthema kiezen: 'auto' (stemming van de muziek) of een vast palet uit THEMAS."""
        if name not in THEMAS:
            return False
        self.thema = name
        self._new_scene(now, self.cur_ev or {})
        self.glide_dur = GLIDE_THEMA
        if instant:
            self.sc = list(self.sc_tgt)
            self.glide_t0 = -99.0
        return True

    # ---- scènes ----
    def _glide_to(self, now, target, dur):
        """Langzaam (smoothstep) van de huidige kleur naar de nieuwe: nooit ineens."""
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
            self.scheme = "palet"
            return
        kn = ev.get("key_name") or "--"
        mode = "majeur" if (kn not in ("--", "") and not kn.endswith("m")) else "mineur"
        niv = 2 if contrast else self.niveau
        last = self.scene_hue
        opts = STEMMING[(mode, niv)]
        base = None
        for j in range(len(opts)):
            cand = float(opts[(self.scene_idx + j) % len(opts)])
            if last is None or abs(((cand - last + 180.0) % 360.0) - 180.0) > (45.0 if contrast else 20.0):
                base = cand
                break
        if base is None:        # alles lijkt op de vorige kleur: neem de andere stemming
            other = STEMMING[("majeur" if mode == "mineur" else "mineur", niv)]
            base = float(other[self.scene_idx % len(other)])
        self.scheme = f"{mode}/{NIVEAU_NAAM[niv]}"
        self._glide_to(now, [(base, 1.0), ((base + 25.0) % 360.0, 1.0), (base, 0.3)], dur)
        self.scene_hue = base

    def _scene_logic(self, ev, now, state):
        """Kleur blijft staan; een nieuwe kleur alleen bij een nieuw deel van de muziek
        (drop: zie _enter, kick terug na een breakdown, of duidelijk ander geluid = vaak een nieuw nummer)."""
        age = now - self.scene_t
        trig = self.want_scene
        self.want_scene = False
        if state in ("buildup", "silence"):
            return
        if ev["phrase_start"]:
            self.phrase_no += 1
        if state == "drop" and ev["phrase_start"] and now - self.drop_enter > 6.0:
            self.drop_fx = self._pick(DROP_ORDER, self.drop_fx)   # ander patroon, zelfde kleur
            self.drop_start_beat = self.beat_no
        elif state != "drop" and self.grooving and ev["phrase_start"]:
            pool = NIVEAU_PAT[self.niveau]
            self.groove_pat = self._pick(pool, self.groove_pat) if self.groove_pat in pool else pool[0]
        if ev.get("kick_return"):
            self.crash_t = now                     # zacht feller in de eigen kleur
            if age > 30.0:                         # nieuwe kleur hooguit eens per 30 s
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
            # alleen bij een ECHTE nieuwe drop: nieuwe kleur + witte klap
            self.drop_fx = self._pick(DROP_ORDER, self.drop_fx)
            self.drop_start_beat = self.beat_no
            self.drop_enter = now
            self.pre_drop = (self.sc_tgt, self.scene_hue, self.scheme, self.scene_idx, self.scene_t)
            self._new_scene(now, ev, contrast=True)  # nieuwe kleur, maar langzaam (5 s)
            self.inslag_t = now                     # inslag: alles keihard aan in de eigen kleur
            self.crash_t = -99.0

    # ---- één frame ----
    def frame(self, ev, now):
        dt = max(0.001, min(0.2, now - self.prev_t))
        self.prev_t = now
        n = self.n

        # groove blijft groove tot er 2 s geen kick meer is geweest (geen heen-en-weer geflip)
        self.grooving = ev["grooving"] or (now - self.last_kick < 2.0 and self.was_grooving)
        self.cur_ev = ev
        self.tick_eta = ev.get("tick_eta")
        # middentonen: aanhoudend geluid (zang, synths) volgen, korte tikken (snare) dempen,
        # en traag (±45 s) meeschalen zodat het zich aanpast aan een ander nummer
        m = ev.get("mid", 0.0)
        self.mid_raw += (m - self.mid_raw) * (1.0 - math.exp(-dt / (0.25 if m > self.mid_raw else 0.6)))
        self.mid_pk = max(self.mid_raw, self.mid_pk * math.exp(-dt / 45.0), 0.15)
        self.mid_s = clip(self.mid_raw / self.mid_pk)
        # luidheid (bas + midden): vloeiend, traag geschaald -> harder = feller, zachter = zachter
        raw = 0.6 * ev.get("bass", 0.0) + 0.4 * ev.get("mid", 0.0)
        self.lvl += (raw - self.lvl) * (1.0 - math.exp(-dt / (0.5 if raw > self.lvl else 1.5)))   # traag: per stuk muziek
        self.lvl_pk = max(self.lvl, self.lvl_pk * math.exp(-dt / 45.0), 0.1)
        self.level = clip(self.lvl / self.lvl_pk)
        # hoge tonen (hi-hats): kort oplichten, zacht uitdoven
        hraw = ev.get("high", 0.0)
        self.hi_lvl += (hraw - self.hi_lvl) * (1.0 - math.exp(-dt / (0.3 if hraw > self.hi_lvl else 0.8)))
        self.hi_s = clip((self.hi_lvl - 0.05) / 0.35)
        # intensiteitsniveau met hysterese (alleen op frasegrenzen gebruikt voor de patroonkeuze)
        e = ev.get("energy", 0.0)
        if self.niveau < 2 and e > (0.62 if self.niveau == 1 else 0.40):
            self.niveau += 1
        elif self.niveau > 0 and e < (0.50 if self.niveau == 2 else 0.28):
            self.niveau -= 1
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
        if self.calib:                        # kalibreren: alleen een korte witte flits op elke beat
            self.mode, self.fx_label = "kalibreer", "flits op de beat"
            on = now - self.last_tick < 0.12 and self.last_tick > 0
            return self._emit([(0.0, 0.0, 1.0 if on else 0.0)] * n, dt, INSTANT, True)
        self.bib = ev["beat_in_bar"]
        self._update_glide(now)

        state = ev["state"]
        # buildup pas tonen als hij even aanhoudt (geen korte 'nep-buildups' van een seconde)
        if state == "buildup":
            if self.bu_seen is None:
                self.bu_seen = now
            if now - self.bu_seen < 1.2 and self.prev_state != "buildup":
                state = "normal"
        else:
            self.bu_seen = None
        if ev.get("drop_cancel") and self.pre_drop is not None:
            # het was maar een losse bas-klap: rustig terug naar de kleuren van daarvoor
            tgt, self.scene_hue, self.scheme, self.scene_idx, self.scene_t = self.pre_drop
            self._glide_to(now, tgt, GLIDE_DROP)
            self.inslag_t = -99.0
            self.pre_drop = None
        if state != self.prev_state:
            self._enter(state, now, ev)
            self.prev_state = state
        if self.grooving and not self.was_grooving:
            self.groove_pat = NIVEAU_PAT[self.niveau][0]
        self.was_grooving = self.grooving
        self._scene_logic(ev, now, state)

        bp = ev["beat_period"]
        since = now - self.last_tick
        if ev["gap"] and self.prev_state == "buildup" and now - self.bu_start > 3.0:
            self.fx_label = "stilte voor drop"
            return self._emit([(self.sc[0][0], 0.5, 0.03)] * n, dt, (1.5, 0.8, 0.05, 0.06), True)

        if state == "silence":
            self.fx_label, self.mode = "stil", "silence"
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
        ins = now - self.inslag_t
        if 0.0 <= ins < 1.0:                        # drop-inslag: vol aan, en een schokgolf van het midden naar buiten
            res = []
            for i, (h, s_, v) in enumerate(out):
                dist = abs(i - (n - 1) / 2.0) / max((n - 1) / 2.0, 1.0)
                a = ins - 0.08 * dist                # buitenlampen krijgen de klap iets later
                f = 0.0 if a < 0.0 else (1.0 if a < 0.15 else max(0.0, 1.0 - (a - 0.15) / 0.75))
                res.append((h, s_, max(v, 0.3 + 0.7 * f)))
            return self._emit(res, dt, tc, ins < 0.05)
        crash = max(0.0, 1.0 - (now - self.crash_t) / 1.2)   # kick terug: zacht feller in de eigen kleur
        if crash > 0:
            out = [(h, s_, max(v, 0.35 + 0.4 * crash)) for h, s_, v in out]
        return self._emit(out, dt, tc, ev["tick"])

    def _emit(self, colours, dt, tc, urgent):
        """Zachte overgang per lamp; 'urgent' als dit frame een beat-moment is (dan niet wachten bij het verzenden)."""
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
        """Knipper-controle: een lamp wordt binnen 0,12 s meer dan 0,35 feller.

        Telt waar de stijging BEGON: op de beat (zo hoort het, ook als een patroon de buitenlampen bewust
        iets later laat inslaan), precies op de offbeat (bedoeld accent) of ergens anders (= knipperen).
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
        """'beat', 'offbeat' of 'tussen': waar valt een stijging die op tijdstip t0 begon?"""
        if self.tick_eta is not None and self.tick_eta < 0.05:
            return "beat"                                   # vlak voor de volgende tick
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
        return "tussen"

    # ---------------- ruimte: kleurgolf + lichtzwaai door de rij lampen ----------------
    def _room(self, out, ev, now, dt, state, bp, ambient=False, since=0.0):
        n = self.n
        if n < 2 or not out:
            return out
        bar = 4.0 * bp if 0.3 < bp < 0.8 else 2.0
        # doelwaarden: groter in HOOG en in de drop, kleiner in rustige delen
        amp_t = ROOM_HUE[self.niveau] * (1.15 if state == "drop" else 1.0)
        dep_t = ROOM_SWEEP[self.niveau]
        if ambient:
            amp_t, dep_t = 0.7 * ROOM_HUE[0], 0.0
        elif state == "drop" and now - self.drop_enter < 8 * bp:
            dep_t = 0.0                                    # eerste 2 maten: alle lampen samen, vol
        self.room_amp += (amp_t - self.room_amp) * (1.0 - math.exp(-dt / 3.0))
        self.room_depth += (dep_t - self.room_depth) * (1.0 - math.exp(-dt / 2.0))
        # kleurgolf: één rondje per 8 maten (max ±25°/s). Zwaai: heen en weer, 4 maten per kant
        self.room_hue_ph = (self.room_hue_ph + dt / (8.0 * bar)) % 1.0
        self.room_sw_ph = (self.room_sw_ph + dt / (8.0 * bar)) % 1.0
        tri = 1.0 - abs(2.0 * self.room_sw_ph - 1.0)        # 0..1..0 (driehoek)
        pos = (0.5 - 0.5 * math.cos(math.pi * tri)) * (n - 1)   # zacht keren aan de uiteinden
        # de zwaai dimt alleen tussen de beats: de klap op de kick blijft op alle lampen vol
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

    # ---------------- rustig stuk: zang, pads, intro, breakdown ----------------
    def _ambient(self, ev, now, dt):
        n = self.n
        vocal = clip(ev["vocal"] * 1.3)
        self.fx_label = "ambient (zang)" if vocal > 0.35 else "ambient"
        bp_ = ev.get("beat_period") or 0.0
        cyc = 8.0 * bp_ if 0.3 < bp_ < 0.8 else 16.0          # één golf per 2 maten
        self.amb_phase = (self.amb_phase + dt / cyc) % 1.0
        env = clip(ev["mid_env"])
        lvl = 0.12 + 0.48 * env * (0.6 + 0.4 * clip(ev["energy"] * 1.5))
        h0, s0 = self.sc[0]
        out = []
        for i in range(n):
            ph = self.amb_phase + i / max(n, 1)
            h = (h0 + 12.0 * math.sin(2 * math.pi * ph)) % 360.0     # kleur blijft, schommelt een klein beetje
            wave = 0.6 + 0.4 * math.cos(2 * math.pi * (self.amb_phase + i / max(n, 1)))
            out.append((h, clip(0.85 * s0 + 0.1), clip(lvl * wave, 0.04, 0.7)))
        return out

    # ---------------- groove ----------------
    def _swell(self, now, bp, since, decay=None):
        """Reactie op de beat (0..1), alleen als er echt kicks zijn.
        mix/wild: stevige klap OP de beat die snel terugzakt naar gedimd (zoals versie 3).
        rustig:   vloeiende golf, fel op de beat en zacht ertussen."""
        if self.stijl == "rustig":
            if since < 0.5 * bp or self.tick_eta is None:
                ph = since / bp
            else:
                ph = 1.0 - min(self.tick_eta, 0.5 * bp) / bp
            w = (0.5 + 0.5 * math.cos(2 * math.pi * min(max(ph, 0.0), 1.0))) ** 1.3
            return self.kick_amp * w
        dec = 0.2 if self.stijl == "mix" else 0.15
        hold = 0.08                                     # even vol: lampen in kleur-modus faden zelf ook
        w = 1.0 if since < hold else math.exp(-(since - hold) / dec)
        eta = self.tick_eta
        if eta is not None and 0.0 <= eta < 0.03:       # heel kort oplopen vlak voor de tick
            w = max(w, 1.0 - eta / 0.03)
        return self.kick_amp * w

    def _hit(self, ago, bp, decay=None):
        """Eén klap die 'ago' seconden geleden viel (0..1). Voor offbeats en vertraagde lampen."""
        if ago < 0.0 or ago > 2.0 * bp:
            return 0.0
        if self.stijl == "rustig":
            ph = min(ago / bp, 1.0)
            return self.kick_amp * (0.5 + 0.5 * math.cos(2 * math.pi * ph)) ** 1.3
        dec = decay or (0.2 if self.stijl == "mix" else 0.15)
        return self.kick_amp * (1.0 if ago < 0.08 else math.exp(-(ago - 0.08) / dec))

    def _flow_pos(self, now, bp, since):
        """Doorlopende positie in beats (geen sprongen)."""
        return self.beat_no + min(since / max(bp, 0.2), 1.0)

    def _pattern(self, name, h, s0, floor, peak, sw, k, now, bp, since):
        """Eén kleur. Helderheid = vloer + bereik x (luidheid + kick-zwelling) x patroongewicht."""
        n = self.n
        span = peak - floor
        # luidheid (traag) bepaalt hoe fel alles is; de kick geeft er een zachte opzwelling bovenop
        depth = {"rustig": 0.35, "mix": 0.9, "wild": 0.95}[self.stijl]
        drive = clip((1.0 - depth + depth * sw) * (0.8 + 0.2 * self.level))
        if n == 1 or name in ("samen", "klap"):
            return [(h, s0, floor + span * drive)] * n
        mid = n // 2 if n % 2 else None
        if name == "offbeat":
            # house: kick = midden, offbeat (hi-hat) = buiten. Beide fel, ertussen gedimd.
            # offbeat zachter dan de kick en met een korte aanloop: pulseren, geen geknipper
            ago = since - bp / 2.0
            ramp = clip((ago + 0.12) / 0.12) if ago < 0 else 1.0
            off = (self._hit(max(ago, 0.0), bp, 0.18) if ago >= 0 else self.kick_amp * ramp ** 2) * 0.45 * (0.7 + 0.3 * self.hi_s)
            res = []
            for i in range(n):
                centre = (i == mid) if mid is not None else (i % 2 == 0)
                w = sw if centre else off
                res.append((h, s0, floor + span * clip((1.0 - depth + depth * w) * (0.8 + 0.2 * self.level))))
            return res
        if name == "uitwaaier":
            # de kick knalt vanuit het midden naar buiten: buitenlampen iets later en langer
            d = min(0.045, bp / 10.0)
            res = []
            for i in range(n):
                dist = abs(i - (n - 1) / 2.0) / max((n - 1) / 2.0, 1.0)
                w = sw if dist < 0.01 else 0.92 * self._hit(since - d * dist, bp, 0.28)
                res.append((h, s0, floor + span * clip((1.0 - depth + depth * w) * (0.8 + 0.2 * self.level))))
            return res
        if name == "frequentie":
            bands = (["mid", "bas", "hoog"] if n == 3 else ["bas", "mid", "hoog"]) if n >= 3 else ["bas", "mid"]
            res = []
            for i in range(n):
                b = bands[i % len(bands)]
                if b == "bas":
                    res.append((h, s0, floor + span * drive))
                elif b == "mid":
                    res.append((h, s0, floor + span * (0.25 + 0.45 * self.mid_s) * (0.35 + 0.65 * sw)))
                else:
                    res.append((h, 0.6 * s0, floor + span * (0.2 + 0.45 * self.hi_s) * (0.35 + 0.65 * sw)))
            return res
        pos = self._flow_pos(now, bp, since)
        dim = floor + span * (1.0 - depth) * 0.8
        if self.stijl != "rustig" and name == "wissel":         # om de beurt per beat
            mid = n // 2 if n % 2 else None
            res = []
            for i in range(n):
                grp = (i == mid) if mid is not None else (i % 2 == 0)
                act = grp == (k % 2 == 0)
                res.append((h, s0, floor + span * drive if act else dim))
            return res
        if self.stijl != "rustig" and name == "loop":           # felle lamp springt per beat door
            seq = list(range(n)) + list(range(n - 2, 0, -1))
            head = seq[k % len(seq)]
            return [(h, s0, floor + span * drive if i == head else floor + span * drive * 0.3)
                    for i in range(n)]
        if name == "golf":
            ph = (now / (8.0 * bp)) % 1.0
            res = []
            for i in range(n):
                w = 0.5 + 0.5 * math.cos(2 * math.pi * (ph - i / n))
                res.append((h, s0, floor + span * drive * (0.35 + 0.65 * w)))
            return res
        if name == "wissel":
            res = []
            mid = n // 2 if n % 2 else None
            for i in range(n):
                grp = (i == mid) if mid is not None else (i % 2 == 0)
                w = 0.5 + 0.5 * math.cos(math.pi * (pos + (0.0 if grp else 1.0)))
                res.append((h, s0, floor + span * drive * (0.3 + 0.7 * w)))
            return res
        # loop: fel punt glijdt heen en weer (2 beats per kant)
        cyc = (pos / 2.0) % (2 * (n - 1))
        p = cyc if cyc <= n - 1 else 2 * (n - 1) - cyc
        return [(h, s0, floor + span * drive * (0.3 + 0.7 * math.exp(-((i - p) ** 2) / 0.6))) for i in range(n)]

    def _groove(self, ev, now, bp, since):
        h, s0 = self.sc[0]
        niv = self.niveau
        peak = NIVEAU_PIEK[niv] + {"rustig": -0.08, "mix": 0.0, "wild": 0.07}[self.stijl]
        floor = {0: 0.22, 1: 0.16, 2: 0.12}[niv]
        sw = self._swell(now, bp, since, {"rustig": 0.30, "mix": 0.22, "wild": 0.17}[self.stijl])
        if ev.get("state") == "breakdown":
            # bas weg, beat loopt door: midden ademt zacht, buitenlampen tikken mee op de beat
            self.fx_label = "groove zonder bas"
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
        pool = NIVEAU_PAT[niv]
        pat = self.groove_pat if self.groove_pat in PATRONEN else pool[0]
        self.fx_label = f"groove {NIVEAU_NAAM[niv]}: {pat}"
        return self._pattern(pat, h, s0, floor, peak, sw, self.beat_no, now, bp, since)

    def _fill(self, out, ev, now, state, bp, since):
        """Elke 16 maten, in de laatste maat voor de nieuwe frase: een kort effect.
        Alleen bij genoeg energie en als de maattelling vastligt. Niets sneller dan ~3x/s per lamp."""
        plen = getattr(self, "phrase_len", 8)
        last_bar = ev["bar_pos"] == plen - 1 and (self.phrase_no % 2 == 1 or self.niveau == 2 or state == "drop")
        if not (last_bar and self.stijl != "rustig" and self.niveau >= 1 and self.kick_amp > 0.5):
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
        if name == "rol":                         # licht rolt over de lampen, per halve beat
            step = self.beat_no * 2 + (1 if since > bp / 2 else 0)
            seq = list(range(n)) + list(range(n - 2, 0, -1)) if n > 1 else [0]
            head = seq[step % len(seq)]
            ph = (since % (bp / 2)) / (bp / 2)
            return [(h, s0, 1.0 - 0.6 * ph if i == head else 0.12) for i in range(n)]
        if name == "stop":                        # 2,5 beat knallen, dan donker tot de 1 van de nieuwe frase
            if self.bib < 2 or (self.bib == 2 and since < bp / 2):
                return [(h, s0, max(v, 0.15 + 0.85 * sw)) for (_, _, v) in out]
            return [(h, s0, 0.03)] * n
        if name == "trap":                        # elke beat rent het licht van links naar rechts
            res = []
            for i in range(n):
                w = self._hit(since - i * bp / (2.0 * max(n - 1, 1)), bp, 0.15)
                res.append((h, s0, 0.08 + 0.92 * w))
            return res
        if name == "dubbel":                      # dubbele tijd: buiten op de beat, midden ertussen
            mid = n // 2 if n % 2 else None
            off = self._hit(since - bp / 2.0, bp, 0.15)
            return [(h, s0, 0.08 + 0.92 * (off if (i == mid or (mid is None and i % 2)) else sw))
                    for i in range(n)]
        lit = min(n, self.bib + 1) if n > 1 else 1   # opbouw: per beat een lamp meer, alles fel op de 4
        return [(h, s0, hi if i < lit else 0.1) for i in range(n)]

    # ---------------- DJ-effecten (Color FX) als laag eroverheen ----------------
    def _apply_fx(self, out, ev, now, state, bp, since):
        n = self.n
        if False and ev.get("echo", 0) > 0.5:       # uit: in house bijna altijd vals (doorlopende baslijn)
            # echo/reverb: het licht 'blijft hangen' (minder contrast), zonder opflitsende lampen
            self.fx_label = "ECHO/REVERB"
            return [(h, s_, 0.25 + 0.6 * v) for h, s_, v in out]
        lp = ev.get("lp", 0)
        if lp > 0.35 and not (state == "drop" and now - self.drop_enter < 4.0):
            self.fx_label = "LOW-PASS"
            k = clip((lp - 0.35) / 0.65)
            res = []
            for i, (h, s_, v) in enumerate(out):
                dist = abs(i - (n - 1) / 2.0) / max((n - 1) / 2.0, 1.0)   # 0 = midden, 1 = buiten
                res.append((h, s_, v * (1 - (0.4 + 0.5 * dist) * k) + 0.03))
            return res
        return out

    # ---------------- buildup: één kleur die steeds feller en witter wordt ----------------
    def _buildup(self, ev, now, bp, since):
        n = self.n
        inten = clip((ev["score"] - 0.4) / 0.55)
        h, s0 = self.bu_color
        fx = self.bu_fx if self.bu_fx in BUILDUP_FX else "opbouw"
        s = clip(s0 * (1.0 - 0.85 * inten ** 1.6))
        plen = getattr(self, "phrase_len", 8)
        if inten > 0.55 and now - self.bu_start > 4.0 and ev.get("bar_pos") == plen - 1 and n >= 2:
            # laatste maat voor de (verwachte) drop: aftellen 3-2-1-donker
            self.fx_label = f"{fx} -> aftellen"
            left = n - self.bib                     # beat 1: alle lampen, beat 4: nog 0
            res = []
            for i in range(n):
                on = (sorted(range(n), key=lambda j: -abs(j - (n - 1) / 2.0)).index(i)) >= n - left
                res.append((h, min(s, 0.4), 1.0 if on else 0.02))
            return res, (1.5, 0.7, 0.03, 0.06)
        if inten > 0.85 and now - self.bu_start > 3.0:
            # eind van de buildup: alles zwelt rustig aan naar fel, bijna wit (geen geflits)
            self.fx_label = f"{fx} -> opzwellen"
            return [(h, min(s, 0.15), 1.0)] * n, (0.3, 0.6, 0.5, 0.3)
        self.fx_label = fx
        floor = 0.08 + 0.45 * inten                 # basis wordt hoger: minder contrast, meer spanning
        if fx == "opbouw":
            per = bp if inten < 0.6 else bp / 2
            amp = 1.0 if per >= 0.34 else 0.35        # sneller dan 3x per seconde: veel minder contrast
            ph = (since % per) / per
            return [(h, s, floor + (1.0 - floor) * (0.45 + 0.4 * amp * (0.5 + 0.5 * math.cos(2 * math.pi * ph))))] * n, TC_BUILD
        if fx == "versnellen":
            mult = 0.5 if inten < 0.3 else (1.0 if inten < 0.65 else 2.0)   # per 2 beats -> per halve beat
            pos = (self.beat_no - self.bu_start_beat) + min(since / max(bp, 0.2), 1.0)
            step = int(pos * mult)
            seq = list(range(n)) + list(range(n - 2, 0, -1)) if n > 1 else [0]
            head = seq[step % len(seq)]
            ago = (pos * mult - step) * bp / mult
            w = 1.0 if ago < 0.06 else math.exp(-(ago - 0.06) / 0.18)
            return [(h, s, (floor + (1.0 - floor) * w) if i == head else floor * 0.8) for i in range(n)], \
                (1.5, 0.7, 0.02, 0.08)
        if fx == "vullen":
            k = self.beat_no - self.bu_start_beat
            if n == 1:
                return [(h, s, floor + (1.0 - floor) * ((k % 4) + 1) / 4)], TC_BUILD
            lit = k % (n + 1)
            return [(h, s, (0.4 + 0.6 * inten) if i < lit else max(floor, 0.25)) for i in range(n)], (0.3, 0.1, 0.25, 0.5)
        if fx == "sirene":
            period = max(bp * (2.0 - 1.2 * inten), bp * 0.75)
            res = []
            for i in range(n):
                ph = (((now - self.bu_start) / period) + 0.5 * i / n) % 1.0
                res.append((h, s, floor + (1.0 - floor) * ph ** 1.6))
            return res, TC_BUILD
        if fx == "snareloop":
            if self.last_onset > self.snare_t and now - self.snare_t > 0.34:   # max ~3 stappen per seconde
                self.snare_t = now
                self.snare_pos += 1
            j = self.snare_pos % n
            hit = math.exp(-(now - self.snare_t) / 0.3)
            return [(h, s, floor + (1.0 - floor) * (hit if (n == 1 or i == j) else 0.2 * hit))
                    for i in range(n)], TC_BUILD
        per = bp * (2.0 if inten < 0.5 else 1.0)                    # ademen
        ph = ((now - self.bu_start) % per) / per
        return [(h, s, floor + (1.0 - floor) * (0.5 - 0.5 * math.cos(2 * math.pi * ph)))] * n, TC_BUILD

    # ---------------- drop: kleur per maat, accent per beat ----------------
    def _drop(self, ev, now, bp, since):
        fx = self.drop_fx if self.drop_fx in DROP_FX else "klap"
        h, s0 = self.sc[0]
        k = max(0, self.beat_no - self.drop_start_beat)
        first = now - self.drop_enter < 32 * bp            # eerste frase van de drop: alles op 100%
        peak = 1.0 if first else 0.92
        floor = 0.12
        sw = self._swell(now, bp, since)
        if now - self.drop_enter < 8 * bp:                 # eerste 2 maten: alles knalt samen, langer vol
            w = 1.0 if since < 0.14 else math.exp(-(since - 0.14) / 0.25)
            self.fx_label = "DROP: inslag"
            return [(h, s0, 0.2 + 0.8 * self.kick_amp * w)] * self.n
        self.fx_label = f"DROP: {fx}"
        return self._pattern(fx, h, s0, floor, peak, sw, k, now, bp, since)

