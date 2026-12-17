#!/usr/bin/env python3
"""
LSC DJ Sync 5.1.0
=================
Laat LSC Smart Connect lampen (Tuya-chip) meebewegen met je muziek:
beats, buildups, breakdowns en drops worden live uit de audio gehaald.

Commando's:
  python lsc_dj.py setup              -> maakt lampen.json uit tinytuya's devices.json
  python lsc_dj.py test [--dp MODE]   -> laat alle lampen rood/groen/blauw/wit knipperen
  python lsc_dj.py audio              -> toont beschikbare audio-apparaten
  python lsc_dj.py run [opties]       -> start de lichtshow
  python lsc_dj.py run --sim --file track.wav   -> test zonder lampen (kleuren in terminal)

Tijdens 'run' gaat alles automatisch; stoppen met Ctrl+C. Op Windows kan ook: dubbelklik start.bat.
De gebruikte --input wordt onthouden. Logboek: lsc_dj.log.  Opnemen voor analyse: run --opname set.wav
Eenmalig afstellen: python lsc_dj.py run --kalibreer   ([ ] { } = eerder/later, m = modus, q = opslaan)
"""
import argparse
import colorsys
import json
import math
import os
import queue
import random
import select
import socket
import struct
import sys
import threading
import time
import wave
from collections import deque

import numpy as np

RUNNING = True
__version__ = "5.3.0"
LOG_PATH = "lsc_dj.log"
_log_f = None


def log(msg):
    """Schrijf een regel naar lsc_dj.log (tijd + bericht). Faalt nooit."""
    global _log_f
    try:
        if _log_f is None:
            _log_f = open(LOG_PATH, "a", encoding="utf-8")
        _log_f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "  " + msg + "\n")
        _log_f.flush()
    except Exception:
        pass


# --------------------------------------------------------------------------
# Audio-invoer
# --------------------------------------------------------------------------
class AudioSource:
    """Levert mono float32-blokken aan. Standaard: loopback van je speaker-uitgang."""

    def __init__(self, sr=44100, block=512, input_name=None, mic=False, wav_path=None, rec_path=None):
        self.sr, self.block = sr, block
        self.input_name, self.mic, self.wav_path = input_name, mic, wav_path
        self.rec_path, self._rec = rec_path, None

    def blocks(self):
        src = self._wav_blocks() if self.wav_path else self._live_blocks()
        for b in src:
            if self.rec_path:
                self._record(b)
            yield b
        self.close()

    def _record(self, b):
        """--opname: schrijf wat het programma hoort naar een wav (om later precies na te spelen)."""
        try:
            if self._rec is None:
                self._rec = wave.open(self.rec_path, "wb")
                self._rec.setnchannels(1)
                self._rec.setsampwidth(2)
                self._rec.setframerate(int(self.sr))
            self._rec.writeframes((np.clip(b, -1, 1) * 32767).astype(np.int16).tobytes())
        except Exception as e:
            log(f"opname-fout: {e}")
            self.rec_path = None

    def close(self):
        if self._rec is not None:
            try:
                self._rec.close()
            except Exception:
                pass
            self._rec = None

    def _wav_blocks(self):
        with wave.open(self.wav_path, "rb") as w:
            if w.getsampwidth() != 2:
                sys.exit("Alleen 16-bit PCM wav wordt ondersteund voor --file.")
            self.sr = w.getframerate()
            ch = w.getnchannels()
            raw = w.readframes(w.getnframes())
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        data = data.reshape(-1, ch).mean(axis=1)
        dt = self.block / self.sr
        nxt = time.monotonic()
        for i in range(0, len(data) - self.block, self.block):
            if not RUNNING:
                return
            yield data[i:i + self.block]
            nxt += dt
            time.sleep(max(0.0, nxt - time.monotonic()))

    def _pick_device(self):
        import soundcard as sc
        if self.input_name:
            for m in sc.all_microphones(include_loopback=True):
                if self.input_name.lower() in m.name.lower():
                    return m
            sys.exit(f"Geen audio-apparaat gevonden met '{self.input_name}'. Zie: python lsc_dj.py audio")
        if self.mic:
            return sc.default_microphone()
        spk = sc.default_speaker()
        return sc.get_microphone(id=str(spk.name), include_loopback=True)

    def _open(self, dev, rates):
        last = None
        for sr, ch in rates:
            try:
                kw = {"samplerate": sr, "blocksize": self.block}
                if ch:
                    kw["channels"] = ch
                cm = dev.recorder(**kw)
                return cm, cm.__enter__(), sr, None
            except Exception as e:
                last = e
        return None, None, None, last

    def _live_blocks(self):
        dev = self._pick_device()
        print(f"Audio-invoer: {dev.name}")
        rates = ((self.sr, None), (48000, None), (44100, 2), (48000, 2), (96000, None))
        cm, rec, sr, err = self._open(dev, rates)
        if cm is None:
            print(f"\nKan '{dev.name}' niet openen ({err}).")
            print("Wordt de geluidskaart al door een ander programma gebruikt (bv. rekordbox via ASIO)?\n"
                  "Zet in rekordbox 'PC MASTER OUT' aan en luister naar die uitgang, of gebruik --mic.")
            sys.exit(1)
        self.sr = sr
        if sr != 44100:
            print(f"   (geluidskaart draait op {sr} Hz)")
        log(f"audio geopend: {dev.name} @ {sr} Hz")
        while RUNNING:
            try:
                d = rec.record(numframes=self.block)
                if d.ndim > 1:
                    d = d.mean(axis=1)
                yield d.astype(np.float32)
            except Exception as e:
                # audio weggevallen (kabel, driver, apparaat even weg): niet crashen, opnieuw verbinden
                log(f"audio weggevallen: {e}")
                print(f"\nAudio weggevallen ({e}); opnieuw verbinden...")
                try:
                    cm.__exit__(None, None, None)
                except Exception:
                    pass
                cm = None
                while RUNNING and cm is None:
                    yield np.zeros(self.block, np.float32)        # licht loopt rustig door
                    time.sleep(1.0)
                    try:
                        dev = self._pick_device()
                    except SystemExit:
                        continue
                    cm, rec, sr2, err = self._open(dev, ((self.sr, None), (self.sr, 2)))
                if cm is not None:
                    log("audio weer verbonden")
                    print("Audio weer verbonden.")
        if cm is not None:
            try:
                cm.__exit__(None, None, None)
            except Exception:
                pass


def list_audio():
    import soundcard as sc
    print("Speakers (uitgangen):")
    for s in sc.all_speakers():
        print("   ", s.name)
    print("\nInvoer (gebruik een deel van de naam met --input):")
    for m in sc.all_microphones(include_loopback=True):
        tag = "[loopback]" if getattr(m, "isloopback", False) else "[microfoon]"
        print("   ", tag, m.name)


# --------------------------------------------------------------------------
# Muziek-analyse: beats, buildups, breakdowns, drops
# --------------------------------------------------------------------------
def clip(x, lo=0.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x


KS_MAJ = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KS_MIN = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def steady_up(series, win, steps, thr):
    """True als de gemiddelden van opeenvolgende vensters (nieuwste laatst) steeds met > thr stijgen."""
    a = np.asarray(series)
    if len(a) < (steps + 1) * win:
        return False
    m = []
    for k in range(steps + 1):
        end = len(a) - k * win
        m.append(float(a[end - win:end].mean()))
    return all(m[i] - m[i + 1] > thr for i in range(steps))


def _key_matrix():
    rows = []
    for prof in (KS_MAJ, KS_MIN):
        for tonic in range(12):
            p = np.roll(prof, tonic)
            p = p - p.mean()
            rows.append(p / np.linalg.norm(p))
    return np.array(rows)


class BeatClock:
    """Tempo-klok die op de gedetecteerde kicks wordt bijgestuurd (zoals een PLL).

    De lampen krijgen hun 'tick' iets vóór de verwachte beat (lead), zodat de
    vertraging van wifi + lamp wordt opgevangen en het licht echt OP de beat valt.
    """

    def __init__(self):
        self.period = None
        self.next_t = None
        self.last_fired = None
        self.beat_no = 0
        self.miss = 0

    def on_beat(self, t, period):
        if self.period is None:
            self.period, self.next_t, self.last_fired = period, t + period, t
            return
        self.period += 0.1 * (period - self.period)
        cands = [c for c in (self.last_fired, self.next_t) if c is not None]
        ref = min(cands, key=lambda c: abs(t - c))
        err = t - ref
        if abs(err) < 0.22 * self.period:
            self.next_t += 0.3 * err
            self.miss = 0
            self.miss_t = []
        else:
            # afwijkende kick: alleen opnieuw synchroniseren als de laatste 3 afwijkers onderling
            # op één beat-raster liggen (anders zijn het losse tikken, bv. een hi-hat of snare)
            self.miss_t = (getattr(self, "miss_t", []) + [t])[-3:]
            self.miss = len(self.miss_t)
            if len(self.miss_t) == 3:
                ph = [((m - self.miss_t[-1]) / self.period) % 1.0 for m in self.miss_t]
                if all(min(p, 1.0 - p) < 0.12 for p in ph):
                    self.next_t, self.last_fired, self.miss, self.miss_t = t + self.period, t, 0, []

    def hard_sync(self, t):
        """Zet de klok op deze kick (bijv. bij de drop of als de kick terugkomt)."""
        if self.period is None:
            return
        self.beat_no += 1
        self.last_fired = t
        self.next_t = t + self.period
        self.miss = 0

    def advance(self, t, lead):
        if self.next_t is None:
            return False
        lead = min(lead, 0.85 * self.period)
        while self.next_t - lead < t - self.period:
            self.next_t += self.period
        if t >= self.next_t - lead:
            self.last_fired = self.next_t
            self.next_t += self.period
            self.beat_no += 1
            return True
        return False


class Analyzer:
    def __init__(self, sr=44100, block=512, sensitivity=1.0, lead=0.10, phrase=8, use_key=True):
        self.sr, self.block = sr, block
        self.phrase = phrase
        self.use_key = use_key
        self.sens = sensitivity
        self.lead = lead
        self.nfft = 2048
        self.buf = np.zeros(self.nfft, np.float32)
        self.win = np.hanning(self.nfft).astype(np.float32)
        f = np.fft.rfftfreq(self.nfft, 1.0 / sr)
        self.m_bass = (f >= 35) & (f < 115)
        self.m_mid = (f >= 150) & (f < 2500)
        self.m_high = (f >= 2500) & (f < 14000)
        self.m_up = (f >= 150) & (f < 14000)
        self.fps = sr / block
        n = self.n
        self.flux_b = deque(maxlen=n(1.5))
        self.flux_h = deque(maxlen=n(1.5))
        self.h_bass = deque(maxlen=n(8))
        self.h_high = deque(maxlen=n(8))  # dB
        self.h_rms = deque(maxlen=n(3))
        self.h_bright = deque(maxlen=n(8))  # helderheid: hoog t.o.v. laag, in dB
        self.long_bright = None
        self.long_hf = None      # referentie: hoge tonen in dB (voor low-pass)
        self.lp_since = None
        self.long_fill = None
        self.long_rms = None
        self.n_ref = 0
        self.lp = 0.0      # hoeveel low-pass filter (0..1)
        self.kick_str = deque(maxlen=32)   # (tijd, sterkte) per kick
        self.grid_str = deque(maxlen=8)    # sterkte van kicks op de verwachte beat
        self.fb_hist = deque(maxlen=int(5.0 * self.fps))   # bas-flux per frame (voor fasecontrole)
        self.phase_chk = 0.0
        self.last_kr = -99.0
        self.last_grid_t = -99.0
        self.prev_amp_b = 0.0
        self.phase_votes = 0
        self.kick_peaks = deque(maxlen=16) # piek-basniveau per afgeronde kick
        self.cur_kick_t = None
        self.prev_kick_t = None
        self.cur_peak = 0.0
        self.roll_t = -99.0
        self.drop_nback = 0
        self.bass_back = False
        self.lowbass_since = None
        self.drop_kind = ""
        self.lowbass_len = 0.0
        self.echo = 0.0    # hoeveel echo/reverb (0..1)
        self.onsets = deque()
        self.beats = deque(maxlen=24)
        self.clock = BeatClock()
        self.prev = None
        self.long_bass = None
        self.groove_bass = None
        self.gb_tick = 0
        self.pending_drop = None
        self.drop_anchor_t = None
        self.last_drop_t = -99.0
        self.drop_undo = None
        self.cancel_t = -99.0
        self.low_ended = (-99.0, 0.0)
        self.pk_b = self.pk_m = self.pk_h = 1e-9
        self.t = 0.0
        self.frame = 0
        self.last_beat = -99.0
        self.last_onset = -9.0
        self.silent_since = None
        self.score = 0.0
        self.bass_drop = 0.0
        self.in_buildup = False
        self.bu_since = None
        self.manual_start = None
        self.state = "normal"
        self.last_buildup = -99.0
        self.drop_until = -1.0
        self.drop_start = -99.0
        self.bpm = 0.0
        self.tempo_cand = None
        self.tempo_anchor = 126.0
        self.tempo_stable = 0
        self.tempo_locked = False
        self.last_tempo_scores = None

        # --- muzikale context (groove, energie, zang, toonsoort, maten/frases) ---
        self.m_voc = (f >= 200) & (f < 3500)
        self.groove = 0.0
        self.grooving = False
        self.energy = 0.0
        self.bass_s = self.mid_s = self.mid_share = 0.0
        self.tonal = self.vocal = 0.0
        self.hf_share = 0.0
        self.rms_s = 0.0
        self.rms_peak = 1e-6
        # toonsoort via chroma (langere FFT voor genoeg frequentie-resolutie)
        self.buf8 = np.zeros(8192, np.float32)
        self.win8 = np.hanning(8192).astype(np.float32)
        f8 = np.fft.rfftfreq(8192, 1.0 / sr)
        self.sel8 = (f8 >= 130) & (f8 <= 2000)
        midi = 69 + 12 * np.log2(f8[self.sel8] / 440.0)
        self.pc_bin = np.round(midi).astype(int) % 12
        self.pc_w = np.exp(-(((midi - np.round(midi)) / 0.3) ** 2))
        self.chroma_s = np.zeros(12)
        self.chroma_l = np.zeros(12)
        self.chroma_n = 0
        self.KP = _key_matrix()
        self.key_idx = None
        self.key_cand, self.key_cand_n = None, 0
        self.key_conf = 0.0
        self.ton_major = 0
        self.key_hue_t = None
        self.key_hue = None
        self.pitch_off = 0.0
        # maat- en frasetracking
        self.phase = 0
        self.bar_pos = 0
        self.bar_acc = np.zeros(4)
        self.acc_n = 0
        self.last_anchor = -99.0
        self.need_anchor = True
        self.kick_times = deque(maxlen=12)
        self.run_anchored = False
        self.run_gap = 0.0
        # sectiewissels (timbre-verandering)
        edges = np.geomspace(60, 12000, 13)
        self.nb_idx = [(f >= edges[i]) & (f < edges[i + 1]) for i in range(12)]
        self.sec_hist = deque(maxlen=65)
        self.nov_hist = deque(maxlen=600)
        self.pending_nov = None
        self.last_section = -99.0
        self.dbg = None
        self.bu_evidence = -99.0

    def key_name(self):
        if self.key_idx is None:
            return "--"
        return NOTES[self.key_idx % 12] + ("m" if self.key_idx >= 12 else "")

    def _update_key(self):
        cc = self.chroma_l - self.chroma_l.mean()
        nrm = float(np.linalg.norm(cc))
        if nrm < 1e-4:
            return
        r = self.KP @ (cc / nrm)
        i = int(np.argmax(r))
        rb = float(r[i])
        self.key_conf = rb
        if self.key_cand == i:
            self.key_cand_n += 1
        else:
            self.key_cand, self.key_cand_n = i, 1
        cur = self.key_idx
        if self.key_cand_n >= 3 and rb > 0.45 and (cur is None or (i != cur and rb - float(r[cur]) > 0.04)):
            self.key_idx = i
            tonic, minor = i % 12, i >= 12
            maj = (tonic + 3) % 12 if minor else tonic    # relatieve majeur: zelfde kleur
            self.ton_major = maj
            self.key_hue_t = ((maj * 7) % 12) * 30.0    # kwintencirkel -> kleurencirkel

    def _regular_chain(self):
        """Laatste kicks die op regelmatige afstand van elkaar liggen (oudste eerst)."""
        kt = list(self.kick_times)
        ch = [kt[-1]]
        prev_iv = None
        for k in range(len(kt) - 2, -1, -1):
            iv = ch[-1] - kt[k]
            if iv < 0.3 or iv > 1.0:
                break
            if prev_iv is not None and abs(iv - prev_iv) > 0.15 * prev_iv:
                break
            ch.append(kt[k])
            prev_iv = iv
        return ch[::-1]

    def _anchor(self, t, n_back=0):
        """Deze kick is beat n_back+1 van een maat; de kick n_back beats eerder was maat 1."""
        self.clock.hard_sync(t)
        self.phase = (self.clock.beat_no - n_back) % 4
        self.bar_pos = (n_back // 4) % self.phrase
        self.last_anchor = t
        self.last_section = t
        self.need_anchor = False
        self.bar_acc[:] = 0
        self.acc_n = 0
        self.pending_nov = None

    def n(self, seconds):
        return max(1, int(seconds * self.fps))

    _BPM_GRID = np.arange(75.0, 180.01, 0.1)

    def _tempo_estimate(self, t):
        ks = np.asarray([b for b in self.beats if b > t - 8.0])
        if len(ks) < 6:
            return None
        i, j = np.triu_indices(len(ks), 1)
        d = ks[j] - ks[i]
        d = d[(d > 0.25) & (d < 6.0)]
        if len(d) < 8:
            return None
        P = 60.0 / self._BPM_GRID                                   # kandidaat-periodes
        ph = (d[None, :] / P[:, None]) % 1.0
        dev = np.minimum(ph, 1.0 - ph) * P[:, None]                 # afwijking in seconden
        score = np.exp(-(dev / 0.012) ** 2).sum(axis=1)
        self.last_tempo_scores = score.copy()
        # voorkeur voor het tempo van de laatste minuten (een DJ verandert het tempo geleidelijk),
        # en extra wantrouwen voor 'verkeerde' rasters als 4/3, 3/4, 3/2, 2/3 daarvan
        anchor = self.tempo_anchor
        lr = np.log2(self._BPM_GRID / anchor)
        # zolang het tempo nog niet vastligt: brede voorkeur (alleen tegen half/dubbel tempo)
        prior = 0.3 + 0.7 * np.exp(-0.5 * (lr / (0.12 if self.tempo_locked else 0.45)) ** 2)
        for ratio in (4 / 3, 3 / 4, 3 / 2, 2 / 3):
            prior = prior * (1.0 - 0.6 * np.exp(-0.5 * ((lr - np.log2(ratio)) / 0.03) ** 2))
        score = score * prior
        if self.bpm:
            score = score * np.where(np.abs(self._BPM_GRID - self.bpm) / self.bpm < 0.02, 1.15, 1.0)
        k = int(np.argmax(score))
        if score[k] < 4.0:
            return None
        if 0 < k < len(score) - 1:                                  # parabolische verfijning
            y0, y1, y2 = score[k - 1], score[k], score[k + 1]
            den = y0 - 2 * y1 + y2
            off = 0.5 * (y0 - y2) / den if den < 0 else 0.0
            return float(self._BPM_GRID[k] + 0.1 * max(-0.5, min(0.5, off)))
        return float(self._BPM_GRID[k])

    def _phase_check(self, t, dt):
        """Liggen de beat-tikken op de sterkste bas-puls? Zo niet (bv. vastgeklikt op de baslijn
        tussen de kicks), schuif de klok naar de positie waar de bas-puls het sterkst is."""
        P = self.clock.period
        h = np.asarray(self.fb_hist)
        nb = 8
        if len(h) < int((nb + 1) * P / dt) + 4:
            return
        base = self.clock.last_fired
        offs = np.arange(-0.5 * P, 0.5 * P, dt)
        sc = np.zeros(len(offs))
        for k in range(nb):
            for j, o in enumerate(offs):
                idx = len(h) - 1 - int(round((t - (base - k * P + o)) / dt))
                if 1 <= idx < len(h) - 1:
                    sc[j] += h[idx - 1:idx + 2].max()
        j0 = int(np.argmin(np.abs(offs)))
        jb = int(np.argmax(sc))
        o = float(offs[jb])
        if abs(o) <= 0.08 * P:
            self.phase_votes = 0
            if abs(o) > 0.01:
                self.clock.next_t += 0.3 * o            # kleine bijsturing
        elif sc[jb] > 1.3 * sc[j0] + 1e-9:
            self.phase_votes += 1
            if self.phase_votes >= 2:                   # 2x achter elkaar: klok verschuiven
                self.clock.next_t += o
                self.clock.last_fired += o
                self.phase_votes = 0
        else:
            self.phase_votes = 0

    def beat_period(self):
        return 60.0 / self.bpm if self.bpm else 0.5

    def manual_buildup(self, on):
        self.manual_start = self.t if on else None
        self.in_buildup = on or self.in_buildup

    def process(self, x):
        n = self.n
        self.t += len(x) / self.sr
        self.frame += 1
        t = self.t
        dt = len(x) / self.sr
        prev_last_beat = self.last_beat
        self.buf8 = np.roll(self.buf8, -len(x))
        self.buf8[-len(x):] = x
        if len(x) >= self.nfft:
            self.buf[:] = x[-self.nfft:]
        else:
            self.buf = np.roll(self.buf, -len(x))
            self.buf[-len(x):] = x

        rms = float(np.sqrt(np.mean(x * x)))
        spec = np.abs(np.fft.rfft(self.buf * self.win))
        eb = float(np.mean(spec[self.m_bass] ** 2))
        em = float(np.mean(spec[self.m_mid] ** 2))
        eh = float(np.mean(spec[self.m_high] ** 2))

        logspec = np.log1p(spec * 10.0)
        if self.prev is None:
            self.prev = logspec
        d = np.maximum(0.0, logspec - self.prev)
        self.prev = logspec
        fb = float(d[self.m_bass].sum())
        fh = float(d[self.m_high].sum() + 0.5 * d[self.m_mid].sum())

        silent = rms < 0.002
        if silent:
            self.silent_since = self.silent_since or t
        else:
            self.silent_since = None
        long_silence = self.silent_since is not None and t - self.silent_since > 1.0

        if not silent:
            if self.long_bass is None:
                self.long_bass = eb
            else:
                self.long_bass += (eb - self.long_bass) / (20.0 * self.fps)
            # basniveau van de GROOVE: volgt alleen als de bas er is; zakt in een breakdown
            # nauwelijks weg (anders lijkt na 20 s stilte elk bas-tikje 'hard terug')
            if self.groove_bass is None:
                self.groove_bass = eb
            elif eb > 0.4 * self.groove_bass:
                self.groove_bass += (eb - self.groove_bass) / (20.0 * self.fps)
            else:
                self.groove_bass *= math.exp(-1.0 / (240.0 * self.fps))
            # begin van de set (intro zonder bas): niet op een veel te laag niveau blijven hangen
            self.gb_tick += 1
            if self.gb_tick % 16 == 0 and len(self.h_bass) >= int(4 * self.fps):
                rec = float(np.mean(list(self.h_bass)[-int(4 * self.fps):]))
                if rec * 0.6 > self.groove_bass:
                    self.groove_bass = 0.6 * rec

        self.pk_b = max(eb, self.pk_b * 0.998)
        self.pk_m = max(em, self.pk_m * 0.998)
        self.pk_h = max(eh, self.pk_h * 0.998)

        # --- Kick-detectie (bas-flux boven adaptieve drempel) ---
        # Zodra tempo en beat-positie bekend zijn: rond de verwachte beat volstaat een lagere drempel,
        # tussen de beats moet een tik zo sterk zijn als een echte kick (baslijn/hi-hat valt dan af).
        beat = False
        if len(self.flux_b) > 20 and not silent:
            arr = np.asarray(self.flux_b)
            thr = arr.mean() + (1.5 / self.sens) * arr.std()
            enough_bass = self.long_bass is None or eb > 0.25 * self.long_bass
            bass_share = eb / (eb + em + eh + 1e-12)
            locked = bool(self.bpm and self.clock.period and self.clock.next_t is not None
                          and len(self.grid_str) >= 3 and t - self.last_beat < 4.0)
            if locked:
                ref = float(np.median(self.grid_str))
                cands = [c for c in (self.clock.next_t, self.clock.last_fired) if c is not None]
                on_grid = min(abs(t - c) for c in cands) < 0.07
                # tijdens een buildup (snare-roll/riser) mogen kicks tussen de beats wel: kick-roll
                building = self.in_buildup or t - self.bu_evidence < 2.0
                thr_eff = min(thr, 0.45 * ref) if on_grid else (thr if building else max(thr, 1.2 * ref))
            else:
                on_grid = False
                thr_eff = thr
            # een tik tussen de beats blokkeert de verwachte kick niet
            since_prev = (t - self.last_grid_t) if on_grid else (t - self.last_beat)
            refr = 0.5 * self.beat_period() if on_grid else 0.27
            if fb > thr_eff and enough_bass and bass_share > 0.04 and since_prev > refr:
                beat = True
                self.beats.append(t)
                self.kick_str.append((t, fb))
                self.last_beat = t
                if on_grid or not locked:
                    self.grid_str.append(fb)
                    self.last_grid_t = t
        self.flux_b.append(fb)
        amp_b = math.sqrt(eb)
        self.fb_hist.append(max(0.0, amp_b - self.prev_amp_b))   # lineaire bas-toename: kick >> basnoot
        self.prev_amp_b = amp_b
        if (self.bpm and self.clock.period and self.clock.last_fired is not None and t - self.phase_chk > 0.5
                and t - self.last_beat < 2.0 and len(self.grid_str) >= 3):
            self.phase_chk = t
            self._phase_check(t, dt)

        # --- Snare/hi-hat onsets ---
        onset = False
        if len(self.flux_h) > 20 and not silent:
            arr = np.asarray(self.flux_h)
            if fh > arr.mean() + 1.5 * arr.std() and t - self.last_onset > 0.06:
                onset = True
                self.onsets.append(t)
                self.last_onset = t
        self.flux_h.append(fh)
        while self.onsets and self.onsets[0] < t - 8:
            self.onsets.popleft()

        # --- Tempo ---
        # Voor elk kandidaat-tempo (75-180 BPM, stap 0,1) tellen hoeveel kick-paren van de laatste
        # 8 s precies op dat raster vallen. Gemiste of extra kicks verstoren dit nauwelijks, en het
        # is veel nauwkeuriger dan losse afstanden (die afronden op de framegrootte van 11,6 ms).
        if beat and len(self.beats) >= 6:
            roll_now = False
            if self.bpm:
                rec = np.diff(np.asarray(self.beats)[-5:])
                roll_now = float(np.median(rec)) < 0.75 * 60.0 / self.bpm
            if not roll_now and not self.in_buildup:
                est = self._tempo_estimate(t)
                if est is not None:
                    if not self.bpm or abs(est - self.bpm) / self.bpm < 0.03:
                        self.bpm = est if not self.bpm else self.bpm + 0.35 * (est - self.bpm)
                        self.tempo_cand = None
                    else:
                        # ander tempo: alleen als het raw duidelijk beter past dan het huidige,
                        # en dat een aantal keer achter elkaar (± 4 s). Een eerste tempo mag sneller.
                        sc = self.last_tempo_scores
                        ki = int(np.argmin(np.abs(self._BPM_GRID - est)))
                        kc = int(np.argmin(np.abs(self._BPM_GRID - self.bpm)))
                        better = sc[ki] > 1.25 * sc[max(0, kc - 3):kc + 4].max()
                        c = self.tempo_cand
                        need = 3 if not self.tempo_locked else 8
                        if better and c and abs(est - c[0]) / c[0] < 0.02:
                            self.tempo_cand = (est, c[1] + 1)
                            if c[1] + 1 >= need:
                                self.bpm, self.tempo_cand = est, None
                        elif better:
                            self.tempo_cand = (est, 1)
                        else:
                            self.tempo_cand = None
                    # lange-termijn tempo (anker): volgt rustig; 'vast' na ±30 s stabiel tempo
                    if self.bpm:
                        self.tempo_anchor += 0.03 * (self.bpm - self.tempo_anchor)
                        self.tempo_stable = self.tempo_stable + 1 if abs(self.bpm - self.tempo_anchor) / self.tempo_anchor < 0.02 else 0
                        if self.tempo_stable > 50:
                            self.tempo_locked = True

        # --- piek-basniveau per kick (voor de drop na een kick-roll) ---
        if beat:
            if self.cur_kick_t is not None:
                self.kick_peaks.append(self.cur_peak)
            self.prev_kick_t = self.cur_kick_t
            self.cur_kick_t, self.cur_peak = t, eb
        elif self.cur_kick_t is not None and t - self.cur_kick_t < 0.1:
            self.cur_peak = max(self.cur_peak, eb)

        # --- Muzikale context: groove, energie, zang/melodie, toonsoort ---
        a_f = 1.0 - math.exp(-dt / 0.5)
        self.rms_s += (1.0 - math.exp(-dt / 0.3)) * (rms - self.rms_s)
        self.rms_peak = max(self.rms_s, self.rms_peak * 0.9996)
        self.bass_s += a_f * (math.sqrt(eb / self.pk_b) - self.bass_s)
        self.mid_s += (1.0 - math.exp(-dt / 0.25)) * (math.sqrt(em / self.pk_m) - self.mid_s)
        self.mid_share += a_f * (em / (eb + em + eh + 1e-12) - self.mid_share)
        pv = spec[self.m_voc] ** 2 + 1e-12
        flat = math.exp(float(np.mean(np.log(pv)))) / float(np.mean(pv))
        self.tonal += a_f * (clip((0.45 - flat) / 0.4) - self.tonal)
        self.hf_share += a_f * (eh / (eb + em + eh + 1e-12) - self.hf_share)
        self.vocal = self.tonal * clip((self.mid_share - 0.2) / 0.4)
        per0 = self.beat_period()
        kr = sum(1 for b in self.beats if b > t - 2.5)
        exp_k = max(2.0, 2.5 / per0 * 0.45)
        self.groove += (1.0 - math.exp(-dt / 0.4)) * (clip(kr / exp_k) - self.groove)
        hat = clip(sum(1 for o in self.onsets if o > t - 2.0) / 12.0)
        loud = clip((self.rms_s / self.rms_peak - 0.4) / 0.6)
        e_raw = 0.35 * self.groove + 0.25 * self.bass_s + 0.2 * hat + 0.2 * loud
        self.energy += (1.0 - math.exp(-dt / 1.5)) * (e_raw - self.energy)

        if self.frame % 4 == 0 and not silent:
            sp8 = np.abs(np.fft.rfft(self.buf8 * self.win8))[self.sel8]
            pk = (sp8[1:-1] > sp8[:-2]) & (sp8[1:-1] > sp8[2:]) & (sp8[1:-1] > 4.0 * float(np.median(sp8)))
            w8 = np.zeros_like(sp8)
            w8[1:-1][pk] = sp8[1:-1][pk]
            c = np.bincount(self.pc_bin, weights=self.pc_w * np.sqrt(w8), minlength=12)
            csum = float(c.sum())
            if csum > 0:
                c = c / csum
                if self.chroma_n == 0:
                    self.chroma_s[:] = c
                    self.chroma_l[:] = c
                else:
                    self.chroma_s += (1.0 - math.exp(-4 * dt / 0.6)) * (c - self.chroma_s)
                    self.chroma_l += (1.0 - math.exp(-4 * dt / 10.0)) * (c - self.chroma_l)
                self.chroma_n += 1
        if self.frame % 40 == 0 and self.chroma_n > 20:
            self._update_key()
        if self.key_hue_t is not None:
            if self.key_hue is None:
                self.key_hue = self.key_hue_t
            else:
                dh = ((self.key_hue_t - self.key_hue + 180) % 360) - 180
                self.key_hue = (self.key_hue + dh * (1.0 - math.exp(-dt / 3.0))) % 360
            if self.frame % 4 == 0:
                cs = self.chroma_s
                pc = int(np.argmax(cs))
                if cs[pc] > 0.14:
                    kk = ((pc - self.ton_major) * 7) % 12
                    kk = kk if kk <= 6 else kk - 12
                    self.pitch_off += (1.0 - math.exp(-4 * dt / 0.6)) * (kk * 6.0 - self.pitch_off)

        # --- Sectiewissel: klankkleur verandert plots (nieuw element, filter, ...) ---
        if self.frame % 4 == 0 and not silent:
            bv = np.array([10.0 * math.log10(float(np.mean(spec[m] ** 2)) + 1e-9) for m in self.nb_idx])
            self.sec_hist.append(bv)
            if len(self.sec_hist) >= self.sec_hist.maxlen:
                H = np.asarray(self.sec_hist)
                nov = float(np.linalg.norm(H[-21:].mean(axis=0) - H[:21].mean(axis=0)) / math.sqrt(12))
                self.nov_hist.append(nov)
                if len(self.nov_hist) > 100 and t - self.last_section > 10.0 and self.pending_nov is None:
                    nh = np.asarray(self.nov_hist)
                    if nov > max(3.0, float(nh.mean() + 2.5 * nh.std())):
                        self.pending_nov = t

        self.h_bass.append(eb)
        self.h_high.append(10 * math.log10(max(eh, 1e-5 * self.pk_h) + 1e-12))
        self.h_rms.append(rms)
        bright = 10 * math.log10(float(np.mean(spec[self.m_up] ** 2)) / (eb + 1e-12) + 1e-12)
        self.h_bright.append(bright)

        # --- DJ-effecten (rekordbox Color FX e.d.) uit het geluid halen ---
        if self.frame % 4 == 0 and len(self.h_rms) > n(1) and not silent:
            hr = np.asarray(self.h_rms)[-n(1):]
            # opvulling: hoe stil wordt het tussen de kicks? Een echo/reverb van de mixer herhaalt de
            # kick en vult de gaten in de BASband. Zang en pads vullen alleen de middentonen: telt niet.
            hbb = np.sqrt(np.asarray(self.h_bass)[-n(1):])
            fill = float(np.percentile(hbb, 10) / (np.percentile(hbb, 90) + 1e-9))
            br_short = float(np.mean(list(self.h_bright)[-n(0.5):]))
            self.n_ref += 1
            fr = self.fps / 4  # metingen per seconde
            hf_short = 10 * math.log10(float(np.mean(10.0 ** (np.asarray(list(self.h_high)[-n(0.5):]) / 10.0))) + 1e-12)
            bass_short = float(np.mean(list(self.h_bass)[-n(0.5):]))
            if self.long_bright is None:
                self.long_bright, self.long_fill, self.long_rms = br_short, fill, rms
                self.long_hf = hf_short
            else:
                # Referentie = 'droog' geluid. Alleen snel bijwerken als er géén effect lijkt te zijn,
                # anders heel langzaam (1,5 min), zodat een lang effect niet 'normaal' gaat lijken.
                warm = 1.0 / self.n_ref if self.n_ref < 3 * fr else 0.0
                neutral_b = abs(br_short - self.long_bright) < 5.0
                neutral_f = fill < 1.4 * self.long_fill + 0.02
                ab = max(warm, 1.0 / ((20.0 if neutral_b and not self.in_buildup else 90.0) * fr))
                af = max(warm, 1.0 / ((20.0 if neutral_f else 90.0) * fr))
                self.long_bright += ab * (br_short - self.long_bright)
                # hoge-tonen-referentie: volgt rustig, staat stil zolang er een low-pass lijkt te zijn,
                # maar geeft na 12 s toe (een nieuw nummer of nieuwe sectie is dan 'normaal')
                holding = self.lp > 0.35 and self.lp_since is not None and (t - self.lp_since) < 12.0
                ah = 1.0 / ((90.0 if holding else 12.0) * fr)
                # tijdens een buildup stijgen de hoge tonen juist (riser): die horen niet in de referentie
                hf_ref_in = min(hf_short, self.long_hf) if (self.in_buildup or t - self.bu_evidence < 6.0) else hf_short
                self.long_hf += max(warm, ah) * (hf_ref_in - self.long_hf)
                self.long_fill += af * (fill - self.long_fill)
                self.long_rms += max(warm, 1.0 / (20.0 * fr)) * (float(hr.mean()) - self.long_rms)
            if self.n_ref > 2 * self.fps / 4:
                echo_raw = clip((fill - max(0.08, 2.0 * self.long_fill)) / 0.08)
                # Een low-pass haalt de hoge tonen weg terwijl de bas blijft staan. Komt er juist bas bij
                # (groove start) of gaat alles zachter (breakdown), dan is het geen filter.
                bass_db = 10 * math.log10((bass_short + 1e-12) / (self.long_bass + 1e-12)) if self.long_bass else 0.0
                bass_ok = 1.0 if -6.0 < bass_db < 4.0 else 0.0
                lp_raw = (clip((self.long_hf - hf_short - 8.0) / 8.0) * bass_ok
                          * clip((self.long_bright - br_short - 4.0) / 6.0) * (1.0 - echo_raw))
                self.echo += 0.25 * (echo_raw - self.echo)
                self.lp += 0.25 * (lp_raw - self.lp)
                if self.lp > 0.35:
                    if self.lp_since is None:
                        self.lp_since = t
                else:
                    self.lp_since = None

        # --- Buildup-score ---
        if self.frame % 4 == 0 and len(self.h_bass) >= n(4) and self.long_bass:
            hb = np.asarray(self.h_bass)
            ratio = hb[-n(2):].mean() / ((self.groove_bass or self.long_bass) + 1e-12)
            self.bass_drop = clip((0.6 - ratio) / 0.45)
            hh = np.asarray(self.h_high)[-n(6):]
            xs = np.arange(len(hh)) / self.fps
            slope = float(np.polyfit(xs, hh, 1)[0])  # dB per seconde
            corr = abs(float(np.corrcoef(xs, hh)[0, 1])) if float(np.std(hh)) > 1e-6 else 0.0
            # een echte riser stijgt gelijkmatig, is hoorbaar in de hoge tonen en blijft stijgen
            hf_gate = clip((self.hf_share - 0.002) / 0.01)
            steady_hf = steady_up(self.h_high, n(1.5), 2, 0.8)
            rise = clip(slope / 1.0) * clip((corr - 0.5) / 0.4) * hf_gate * (1.0 if steady_hf else 0.3)
            # high-pass sweep: het geluid wordt stap voor stap 'dunner'; een plotselinge sprong (bas valt weg) niet
            if steady_up(self.h_bright, n(1.0), 3, 0.8):
                hb2 = np.asarray(self.h_bright)[-n(4):]
                b_slope = float(np.polyfit(np.arange(len(hb2)) / self.fps, hb2, 1)[0])
                rise = max(rise, clip(b_slope / 3.0) * hf_gate)
            recent = sum(1 for o in self.onsets if o > t - 2) / 2.0
            before = sum(1 for o in self.onsets if t - 6 < o <= t - 2) / 4.0
            accel = clip((recent - before) / 3.0)
            kicks = sum(1 for b in self.beats if b > t - 2)
            if self.bass_drop > 0.4 and kicks < 3:
                raw = 0.2 * self.bass_drop + 0.5 * rise + 0.3 * accel
            else:
                # Kick loopt door: alleen buildup bij een kick-roll (kicks sneller dan de beat)
                # plus een riser/snare-roll. Gewoon hi-hats die harder worden telt niet.
                rk = [b for b in self.beats if b > t - 2]
                # echo/delay herhaalt kicks ook sneller dan de beat: dat is geen roll
                roll = (len(rk) >= 4 and float(np.median(np.diff(rk))) < 0.8 * self.beat_period()
                        and (self.echo < 0.4 or accel > 0.6))
                if roll and max(accel, rise) > 0.3:   # kicks sneller dan de beat + snare-roll/riser
                    self.roll_t = t
                    raw = 0.4 + 0.4 * max(accel, rise)
                else:
                    raw = 0.2 * min(rise, accel)
            self.dbg = (round(self.bass_drop, 2), round(rise, 2), round(accel, 2), kicks, round(raw, 2))
            if rise > 0.3 or accel > 0.4:
                self.bu_evidence = t
            self.score += 0.12 * (raw - self.score)
        if self.manual_start is not None:
            self.score = max(self.score, min(1.0, 0.5 + (t - self.manual_start) / 12.0))

        # Hysterese: pas buildup na 1 s boven 0.5, pas weg onder 0.3
        if self.in_buildup:
            if self.manual_start is None and (self.score < 0.3 or t - self.bu_evidence > 3.5):
                self.in_buildup = False
        elif self.score > 0.5:
            self.bu_since = self.bu_since or t
            if t - self.bu_since > 1.0:
                self.in_buildup = True
        else:
            self.bu_since = None

        # hoe lang is de bas al weg? (breakdown / bas eruit gedraaid)
        if self.bass_drop > 0.6:
            if self.lowbass_since is None:
                self.lowbass_since = t
        elif self.bass_drop < 0.3:
            if self.lowbass_since is not None:
                self.low_ended = (t, t - self.lowbass_since)   # onthouden: de bas kwam net terug
            self.lowbass_since = None

        # --- Toestand ---
        drop = gap = False
        drop_cancel = False
        # Losse bas-klap in een breakdown (geen echte drop): als de bas binnen ~1 s weer weg is,
        # wordt de drop ingetrokken. Dan blokkeert hij de echte drop daarna niet.
        if self.drop_undo is not None and self.state == "drop" and self.groove_bass:
            age = t - self.drop_start
            if age > 2.5:
                self.drop_undo = None
            elif age > 0.8:
                hb_ = np.asarray(self.h_bass)
                if hb_[-n(0.6):].mean() < 0.2 * self.groove_bass:
                    self.last_drop_t, self.lowbass_since = self.drop_undo
                    self.drop_undo = None
                    self.drop_until = t
                    drop_cancel = True
                    self.cancel_t = t
        if long_silence:
            self.state = "silence"
            self.in_buildup = False
        elif t < self.drop_until and (t < self.drop_start + 3.0 or self.bass_drop < 0.6):
            self.state = "drop"
        elif t < self.drop_until:
            self.drop_until = t                     # bas weg: de drop is voorbij (niet later 'terugkomen')
            self.state = "breakdown" if self.bass_drop > 0.6 else "normal"
        elif self.in_buildup:
            self.state = "buildup"
        elif self.bass_drop > 0.6:
            self.state = "breakdown"
        else:
            self.state = "normal"
        if self.state == "buildup":
            self.last_buildup = t

        # Gat vlak voor de drop (riser stopt abrupt) -> blackout
        if (self.state == "buildup" or t - self.last_buildup < 1.5) and len(self.h_rms) > n(1):
            hr = np.asarray(self.h_rms)
            if hr[-n(0.08):].mean() < 0.2 * hr.mean():
                gap = True

        # Drop: bas komt hard terug. Drie manieren:
        #  1. na een buildup (riser/filter) die net gestopt is
        #  2. na een stuk zonder bas, ook als er geen buildup herkend is (breakdown, bas eruit gedraaid)
        #  3. na een kick-roll: de eerste kick die duidelijk zwaarder is dan de roll-kicks
        if self.state != "drop" and self.groove_bass and len(self.h_bass) > n(3) and t > 15.0:
            gb = self.groove_bass
            hb = np.asarray(self.h_bass)
            short_b = hb[-n(0.12):].mean()
            before_b = hb[-n(3):-n(0.4)].mean()
            if self.lowbass_since is not None:
                low_len = t - self.lowbass_since
            elif t - self.low_ended[0] < 1.5:
                low_len = self.low_ended[1]               # bas net terug: lengte van de pauze telt nog
            else:
                low_len = 0.0
            kind = ""
            if (t - self.last_buildup < 8.0 and short_b > 0.7 * gb
                    and short_b > 3.0 * before_b and before_b < 0.4 * gb):
                kind = "buildup"                          # bas was echt weg en komt hard terug
            elif (before_b < 0.3 * gb and short_b > 0.6 * gb
                    and short_b > 3.0 * before_b):
                kind = "return"
            elif (self.in_buildup and t - self.roll_t < 2.5 and self.cur_kick_t is not None
                    and 0.04 < t - self.cur_kick_t < 0.1 and self.cur_peak > 0.5 * gb):
                # tijdens een kick-roll: kijk 40-100 ms na elke kick (dan is de bas gemeten)
                pk = list(self.kick_peaks)[-4:]
                gap_k = (self.cur_kick_t - self.prev_kick_t) if self.prev_kick_t is not None else 0.0
                per_k = self.beat_period()
                # drop na een kick-roll alleen op de 1 van een maat aan een frase-grens (maat 1 of 5)
                def bar_start(back):
                    if not self.run_anchored or self.clock.last_fired is None:
                        return True                       # maat onbekend: niet tegenhouden
                    if abs(self.cur_kick_t - self.clock.last_fired + back * per_k) > 0.12:
                        return False
                    return ((self.clock.beat_no - back - self.phase) % 4 == 0
                            and (self.bar_pos - (1 if back and (self.clock.beat_no - self.phase) % 4 == 0 else 0)) % 4 == 0)
                if not bar_start(0) and not bar_start(1):
                    pk = []
                    gap_k = 0.0
                if len(pk) >= 3 and self.cur_peak > 1.6 * float(np.median(pk)):
                    kind = "buildup"                      # duidelijk zwaardere kick: dit is de drop
                elif gap_k > 1.5 * per_k:
                    kind = "buildup"                      # pauze en dan een kick: dit is de drop
                elif gap_k > 0.85 * per_k:
                    kind = "buildup"                      # roll gestopt, kicks weer op de beat:
                    self.drop_nback = 1                   # de vorige kick was de 1
            # een drop valt altijd op een beat: midden tussen twee beats is het geen drop
            if kind and self.bpm and self.clock.period and self.clock.last_fired is not None \
                    and len(self.grid_str) >= 3 and t - prev_last_beat < 4 * self.clock.period:
                P = self.clock.period
                near = min(abs(t - self.clock.last_fired), abs(t - (self.clock.next_t or 1e9)))
                if near > 0.12 and abs(((t - self.clock.last_fired) / P) % 1.0 - 0.5) < 0.35:
                    kind = ""
            # een drop begint met een echte kick (niet met een los bas-geluid of een sub-sweep)
            if kind and t - self.last_beat > 0.15:
                kind = ""
            # niet twee drops kort na elkaar, tenzij er weer een echte breakdown tussen zat
            if kind and t - self.last_drop_t < 20.0 and low_len < 8.0:
                kind = ""
            # Zeer duidelijk (bas was helemaal weg, komt keihard terug): direct.
            # Anders 0,12-0,3 s kijken of de bas blijft klinken (kick + baslijn; een losse kick
            # sterft dan al weg) en anders nog 1 beat bevestigen. De klok wordt altijd op de
            # echte kick gezet, niet op het moment van bevestigen.
            short_kind = kind == "return" and low_len < 4.0 and t - self.last_buildup >= 8.0
            # na een ingetrokken drop (losse bas-klappen in deze breakdown): eerst bevestigen
            very = kind in ("return", "buildup") and short_b > 1.2 * gb and before_b < 0.15 * gb \
                and self.drop_nback == 0 and t - self.cancel_t > 40.0
            if kind and not very and not short_kind:
                if self.pending_drop is None:
                    self.pending_drop = (t, kind, low_len, before_b / gb, self.drop_nback, self.last_beat)
                self.drop_nback = 0
                kind = ""
            if kind and very:
                self.drop_anchor_t = self.last_beat
            if short_kind:
                self.pending_drop = None
            if kind == "return" and low_len < 4.0 and t - self.last_buildup >= 8.0:
                kind = ""                                 # korte bas-onderbreking: geen drop
                self.bass_back = True
                self.lowbass_since = None
            pdp = self.pending_drop
            if not kind and pdp is not None:
                el = t - pdp[0]
                per_ = self.beat_period()
                span = max(1, int(round(el * self.fps)))
                stay = float(hb[-span:].mean())
                if 0.12 <= el < 0.3 and pdp[4] == 0 and pdp[3] < 0.25 and stay > 0.75 * gb \
                        and t - self.last_drop_t >= 20.0 and t - self.cancel_t > 40.0:
                    self.pending_drop = None
                    kind, low_len = pdp[1], pdp[2]
                    self.drop_nback = 0
                    self.drop_anchor_t = pdp[5]
                elif el >= 0.9 * per_:
                    self.pending_drop = None
                    kicks_since = sum(1 for b_ in self.beats if b_ >= pdp[0] - 0.05)
                    need_k = 2 if t - self.cancel_t > 40.0 else 3
                    if need_k == 3 and el < 2.1 * per_ and stay > 0.6 * gb:
                        self.pending_drop = pdp          # na losse klappen: nog een beat langer kijken
                    elif stay > 0.6 * gb and kicks_since >= need_k and t - self.last_drop_t >= 20.0:
                        kind, low_len = pdp[1], pdp[2]
                        self.drop_anchor_t = self.last_beat
                        self.drop_nback = pdp[4] + max(1, int(round((self.last_beat - pdp[5]) / per_)))
            if kind:
                if kind == "return" and t - self.last_buildup < 8.0:
                    kind = "buildup"
                drop = True
                gap = False
                self.drop_undo = (self.last_drop_t, t - low_len if low_len > 0 else None)
                self.last_drop_t = t
                self.drop_kind = kind
                self.lowbass_len = low_len
                self.drop_start = t
                self.drop_until = t + max(10.0, 32 * self.beat_period())
                self.state = "drop"
                self.score = 0.0
                self.in_buildup = False
                self.manual_start = None
                self.last_buildup = -99.0
                self.lowbass_since = None

        # --- Tick, maat- en fraseteller, sectiewissels ---
        tick = downbeat = phrase_start = anchored = False
        sect = None
        per = self.beat_period()
        new_run = beat and (t - prev_last_beat > max(1.2, 2.5 * per))
        if new_run:
            self.run_anchored = False
            self.run_gap = t - prev_last_beat
        if beat:
            self.kick_times.append(t)
        kick_return = False
        if self.bass_back and (t - self.last_beat > 0.15 or not self.bpm or self.clock.period is None):
            self.bass_back = False                # alleen direct op de kick zelf geldig
        if self.bpm and self.clock.period is not None and t - self.last_anchor > 0.6:
            if drop:
                self._anchor(self.drop_anchor_t if self.drop_anchor_t else t, self.drop_nback)  # eerste kick = maat 1
                self.drop_anchor_t = None
                self.run_anchored = True
                tick = anchored = True
                downbeat = phrase_start = self.drop_nback == 0
                self.drop_nback = 0
            elif self.bass_back:
                self._anchor(t)                       # bas terug na korte onderbreking: direct
                self.run_anchored = True
                tick = downbeat = anchored = True
                kick_return = True
                self.bass_back = False
            elif beat and not self.run_anchored:
                ch = self._regular_chain()
                if len(ch) >= 3:                      # pas bij een echte reeks kicks vastleggen
                    n_back = max(2, int(round((t - ch[0]) / per)))
                    self._anchor(t, n_back)
                    self.run_anchored = True
                    tick = anchored = True
                    downbeat = n_back % 4 == 0
                    phrase_start = self.bar_pos == 0 and downbeat
                    kick_return = self.run_gap > 4.0 and t > 8.0 and not self.bass_back
        if beat and self.bpm:
            if self.clock.period is None:
                self.clock.on_beat(t, per)
            elif not anchored and (t - prev_last_beat > 0.75 * per or self.state == "drop"):
                self.clock.on_beat(t, per)
                # maat 1 corrigeren als de bas daar steevast het hardst is
                idx = (self.clock.beat_no - self.phase) % 4
                self.bar_acc[idx] += fb
                self.acc_n += 1
                if self.acc_n >= 24:
                    j = int(np.argmax(self.bar_acc))
                    srt = np.sort(self.bar_acc)
                    if j != 0 and srt[-1] > 1.5 * srt[-2]:
                        self.phase = (self.phase + j) % 4
                    self.bar_acc[:] = 0
                    self.acc_n = 0

        if not tick:
            if self.clock.period and self.bpm:
                alive = (t - self.last_beat < 3.0) or self.state in ("buildup", "drop")
                if (not long_silence) and alive and self.clock.advance(t, self.lead):
                    tick = True
                    if (self.clock.beat_no - self.phase) % 4 == 0:
                        downbeat = True
                        self.bar_pos = (self.bar_pos + 1) % self.phrase
                        phrase_start = self.bar_pos == 0
            elif beat:
                tick = True

        if not self.grooving and self.groove > 0.6:
            self.grooving = True
            sect = "groove_start"
        elif self.grooving and self.groove < 0.3:
            self.grooving = False
            sect = "groove_end"
        if kick_return:                              # niet twee keer kort na elkaar
            if t - self.last_kr < 3.0:
                kick_return = False
            else:
                self.last_kr = t
        if self.pending_nov is not None:
            if self.grooving and downbeat and not anchored:
                sect = sect or "novelty"
                self.bar_pos = 0
                phrase_start = True
                self.pending_nov = None
                self.last_section = t
            elif not self.grooving and t - self.pending_nov > 0.5:
                sect = sect or "novelty"
                self.pending_nov = None
                self.last_section = t
            elif t - self.pending_nov > 3.0:
                self.pending_nov = None
                self.last_section = t

        return {
            "t": t, "beat": beat, "tick": tick, "onset": onset, "drop": drop, "drop_cancel": drop_cancel, "gap": gap,
            "state": self.state, "score": self.score, "bpm": self.bpm, "silent": silent,
            "bass": clip(math.sqrt(eb / self.pk_b)),
            "mid": clip(math.sqrt(em / self.pk_m)),
            "high": clip(math.sqrt(eh / self.pk_h)),
            "beat_period": self.beat_period(),
            "lp": self.lp, "echo": self.echo,
            "groove": self.groove, "grooving": self.grooving, "energy": self.energy,
            "vocal": self.vocal, "mid_env": self.mid_s,
            "key_hue": self.key_hue if self.use_key else None,
            "key_name": self.key_name() if self.use_key else "--",
            "pitch_off": self.pitch_off if self.use_key else 0.0,
            "downbeat": downbeat, "phrase_start": phrase_start, "bar_pos": self.bar_pos,
            "beat_in_bar": (self.clock.beat_no - self.phase) % 4,
            "section": sect, "kick_return": kick_return,
            "drop_kind": self.drop_kind if drop else "", "lowbass_len": self.lowbass_len if drop else 0.0,
            "tick_eta": (max(0.0, self.clock.next_t - self.lead - t)
                         if (self.clock.period and self.clock.next_t is not None) else None),
        }


# --------------------------------------------------------------------------
# Lichtshow: werkt als lichtontwerper
#   - rustig stuk zonder kick (zang, pads)  -> trage kleurwassing, volgt de melodie, GEEN beatflitsen
#   - groove (kick)                          -> kleur per maat/frase, puls op de kick, accent op de 1
#   - buildup                                -> één kleur die steeds feller/witter/sneller wordt
#   - drop                                   -> wit, dan nieuwe contrasterende scène
#   Kleurwissels gebeuren alleen op maat- en frasegrenzen, nooit midden in een beat.
# --------------------------------------------------------------------------
PALETTES = [
    ("Auto", None),   # kleur volgt de toonsoort van de muziek
    ("Warm", [0, 25, 45, 330]),
    ("Neon", [300, 190, 265, 330]),
    ("Ocean", [180, 200, 225, 255]),
    ("Rave", [0, 120, 240, 55, 300, 175]),
    ("Toxic", [90, 120, 160, 60]),
    ("Fire", [0, 15, 30, 350]),
]

# kleurschema's: hoekverschuivingen t.o.v. de hoofdkleur (hoofd, tweede, accent)
SCHEMES = {
    "analoog": [0, 35, -35],
    "complement": [0, 180, 25],
    "split": [0, 150, 210],
    "triade": [0, 120, 240],
    "warm-koud": [0, 200, 340],
}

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
NIVEAU_PIEK = {0: 0.75, 1: 0.88, 2: 0.97}       # groove (zoals versie 3: fel op de beat); drop 100%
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
GOLDEN = 137.5

# Groove-looks: per frase wordt er één gekozen (afhankelijk van energie en stijl)
GROOVE_LOOKS = {
    "golf": "Zachte kleurgolf over de lampen, geen beat-puls",
    "adem": "Rustige puls op de 1 en de 3, kleuren vloeien in elkaar over",
    "punch": "Puls op elke kick (alleen bij veel energie)",
}
# stijl -> (kansen bij lage energie, kansen bij hoge energie, kans op strobe-fill aan einde frase, drop-strobe in maten)
STIJLEN = {
    "rustig": ({"golf": 0.7, "adem": 0.3}, {"golf": 0.5, "adem": 0.5}, 0.0, 0),
    "mix":    ({"golf": 0.6, "adem": 0.4}, {"golf": 0.25, "adem": 0.45, "punch": 0.30}, 0.0, 1),
    "wild":   ({"golf": 0.3, "adem": 0.7}, {"golf": 0.1, "adem": 0.35, "punch": 0.55}, 0.5, 2),
}

# tijdconstanten (kleur, verzadiging, helderder, donkerder) in seconden; 0 = direct
INSTANT = (0.0, 0.0, 0.0, 0.0)
# Kleur (tint) en verzadiging lopen ALTIJD langzaam; alleen de helderheid mag snel (op de beat).
TC_AMBIENT = (2.0, 1.2, 0.35, 0.7)
TC_GROOVE = (1.5, 0.8, 0.015, 0.04)      # direct fel op de beat, zacht terug
TC_FLOW = TC_GROOVE
TC_BUILD = (1.5, 0.7, 0.05, 0.12)
TC_DROP = (1.5, 0.8, 0.01, 0.04)
TC_SILENCE = (2.0, 1.2, 0.5, 1.0)
TC_GOLF = (1.5, 0.8, 0.15, 0.3)
TC_ADEM = (1.5, 0.8, 0.05, 0.18)


def lerp_hue(h1, h2, f):
    d = ((h2 - h1 + 180.0) % 360.0) - 180.0
    return (h1 + d * f) % 360.0


def palette_at(colors, p):
    """Loop cyclisch door een lijst (hue, sat) heen; p in [0, 1)."""
    m = len(colors)
    x = (p % 1.0) * m
    i = int(x)
    f = x - i
    a, b = colors[i % m], colors[(i + 1) % m]
    return lerp_hue(a[0], b[0], f), a[1] + (b[1] - a[1]) * f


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
    def __init__(self, n_bulbs, max_rate, safe=False):
        self.n = max(1, n_bulbs)
        # minimale tijd voor één aan+uit-cyclus; veilig = max 3 flitsen per seconde
        self.min_period = max(2.0 / max_rate, 1.0 / 3.0) if safe else 2.0 / max_rate
        self.safe = safe
        self.sm = [Smoother() for _ in range(self.n)]
        self.prev_t = time.monotonic()
        self.prev_state = None
        self.pi = 0
        self.beat_no = 0
        self.bib = 0
        self.last_tick = 0.0
        self.onset_count = 0
        self.last_onset = 0.0
        self.flash_until = 0.0
        self.crash_t = -99.0
        self.pre_drop = None
        self.last_hit = -99.0
        self.blackout = False
        self.strobe = False
        self.calib = False
        self.last_kick = -99.0
        self.bu_seen = None
        self.crash_white = True
        self.kick_amp = 0.0
        self.phrase_no = 0
        self.fill_no = -1
        self.fill_active = None
        self.hi_lvl = 0.0
        self.jumps = {}
        self.vhist = deque(maxlen=16)
        self.last_jump = -99.0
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
        self.look = "adem"
        self.fill = False
        self.drop_strobe_until = 0.0
        self.was_grooving = False
        self.auto = True
        self.forced_drop_until = 0.0
        self.fx_label = ""
        self.mode = "ambient"
        self.grooving = False
        self.amb_phase = 0.0
        self.room_hue_ph = 0.0     # fase van de kleurgolf (loopt continu door)
        self.room_sw_ph = 0.0      # fase van de lichtzwaai
        self.room_amp = 0.0        # tintverschil, loopt zacht in en uit
        self.room_depth = 0.0      # diepte van de zwaai, idem
        self.room_label = ""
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
        self._new_scene(time.monotonic(), {})
        self.sc = list(self.sc_tgt)
        self.glide_t0 = -99.0

    @property
    def pal(self):
        return PALETTES[self.pi][1]

    @staticmethod
    def _pick(options, current):
        """Volgende in vaste volgorde: dezelfde muziek geeft dezelfde show."""
        keys = list(options)
        return keys[(keys.index(current) + 1) % len(keys)] if current in keys else keys[0]

    # ---- bediening ----
    def force_drop(self, now, period):
        self.forced_drop_until = now + max(10.0, 32 * period)

    def next_effect(self):
        if self.prev_state == "buildup":
            keys = list(BUILDUP_FX)
            self.bu_fx = keys[(keys.index(self.bu_fx) + 1) % len(keys)]
        else:
            keys = list(DROP_FX)
            self.drop_fx = keys[(keys.index(self.drop_fx) + 1) % len(keys)]

    def request_scene(self):
        self.want_scene = True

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
            self.crash_white = False
            if age > 30.0:                         # nieuwe kleur hooguit eens per 30 s
                trig = True
            self.crash_white = False
        if ev.get("section") == "novelty" and age > 30.0:
            trig = True
        if trig:
            self._new_scene(now, ev)

    def _pick_look(self, ev):
        """Vaste keuze op basis van de energie: dezelfde muziek geeft altijd hetzelfde licht."""
        e = ev["energy"]
        if self.stijl == "rustig":
            self.look = "golf" if e < 0.6 else "adem"
        elif self.stijl == "wild":
            self.look = "golf" if e < 0.35 else ("adem" if e < 0.55 else "punch")
        else:
            self.look = "golf" if e < 0.45 else ("adem" if e < 0.7 else "punch")
        self.fill = self.stijl == "wild" and e > 0.6

    def _enter(self, state, now, ev):
        if state == "buildup":
            self.bu_fx = self._pick(BUILDUP_FX, self.bu_fx)
            self.bu_start_beat, self.bu_start = self.beat_no, now
            self.bu_color = self.sc[0]
        elif state == "drop" and (ev.get("drop") or now < self.forced_drop_until):
            # alleen bij een ECHTE nieuwe drop: nieuwe kleur + witte klap
            self.drop_fx = self._pick(DROP_ORDER, self.drop_fx)
            self.drop_start_beat = self.beat_no
            self.drop_enter = now
            self.pre_drop = (self.sc_tgt, self.scene_hue, self.scheme, self.scene_idx, self.scene_t)
            self._new_scene(now, ev, contrast=True)  # nieuwe kleur, maar langzaam (5 s)
            self.inslag_t = now                     # inslag: alles keihard aan in de eigen kleur
            self.crash_white = False
            self.crash_t = -99.0

    # ---- één frame ----
    def frame(self, ev, now):
        dt = max(0.001, min(0.2, now - self.prev_t))
        self.prev_t = now
        n = self.n

        if self.blackout:
            self.fx_label, self.mode = "blackout", "blackout"
            return self._emit([(0.0, 0.0, 0.0)] * n, dt, INSTANT, True)
        if self.strobe:
            self.fx_label, self.mode = "strobe (hand)", "strobe"
            on = int(now / (self.min_period / 2)) % 2 == 0
            return self._emit([(0.0, 0.0, 1.0 if on else 0.0)] * n, dt, INSTANT, True)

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
        if ev["onset"]:
            self.onset_count += 1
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
        if not self.auto and state != "silence":
            state = "normal"
        if now < self.forced_drop_until:
            state = "drop"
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

        if now < self.flash_until:
            self.fx_label, self.mode = "FLITS", "drop"
            return self._emit([(0.0, 0.0, 1.0)] * n, dt, INSTANT, True)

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
        # sprong = een lamp wordt binnen ~0,1 s meer dan 0,35 feller -> tellen per effect
        vmax = [o[2] for o in out]
        self.vhist.append((self.prev_t, vmax))
        old = [vv for (tt, vv) in self.vhist if self.prev_t - tt >= 0.09]
        on_beat = self.prev_t - self.last_tick < 0.12 or (self.tick_eta is not None and self.tick_eta < 0.05)
        if old and not on_beat and self.mode in ("groove", "drop", "ambient") and self.prev_t - self.last_jump > 0.2:
            if any(a - b > 0.35 for a, b in zip(vmax, old[-1])):
                self.last_jump = self.prev_t
                lab = self.fx_label.split(":")[0].split(" ->")[0] if self.fx_label else self.mode
                self.jumps[lab] = self.jumps.get(lab, 0) + 1
        return out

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
        self.room_label = f"kamer: golf {self.room_amp:.0f}° zwaai {self.room_depth:.2f}"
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
        depth = {"rustig": 0.35, "mix": 0.9, "wild": 0.95}[self.stijl]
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
    def _strobe_on(self, since, period, i=0):
        return (int(since / (period / 2)) + i) % 2 == 0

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


# --------------------------------------------------------------------------
# Lamp-aansturing (Tuya lokaal protocol via tinytuya)
# --------------------------------------------------------------------------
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

    def set_target(self, hsv, urgent=False, tick_eta=None):
        now = time.monotonic()
        with self.lock:
            self.q.append((now + self.delay, hsv, urgent))
            if len(self.q) > 400:
                self.q.popleft()
            self.tick_at = (now + self.delay + tick_eta) if tick_eta is not None else 0.0
        self.event.set()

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
        st = d.status()
        if not isinstance(st, dict) or "Error" in st:
            raise RuntimeError(st.get("Error") if isinstance(st, dict) else "geen antwoord")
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
        while RUNNING:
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


# --------------------------------------------------------------------------
# Optioneel: rekordbox-koppeling via rkbx_link (OSC over UDP)
#   rkbx_link leest beatgrid/frasen uit rekordbox en stuurt ze als OSC. Hier gebruiken we dat om
#   beat, maat en frase exact vast te zetten. Zonder OSC-data valt alles terug op de audio-analyse.
#   LET OP: ongetest met echte rekordbox/rkbx_link (zie LEESMIJ.md), alleen met een nagemaakte zender.
# --------------------------------------------------------------------------
def _osc_str(b, i):
    j = b.index(b"\0", i)
    return b[i:j].decode("utf-8", "replace"), (j + 4) & ~3


def parse_osc(b):
    """OSC-pakket (of bundle) -> lijst van (adres, [argumenten])."""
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
            break                       # onbekend type: de rest van dit bericht overslaan
    return [(addr, args)]


class OscIn(threading.Thread):
    """Luistert op een UDP-poort en bewaart binnenkomende berichten met aankomsttijd."""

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
        while RUNNING:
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
    """Zet de beat/maat/frase uit rekordbox (via OSC) over de uitkomst van de audio-analyse heen."""

    def __init__(self, osc, deck="master", phrase=8):
        self.osc = osc
        self.deck = str(deck)
        self.phrase = phrase
        self.bpm = None
        self.prev_sub1 = None
        self.prev_sub4 = None
        self.last_wrap = None            # tijdstip van de laatste beat
        self.period = None
        self.bib = 0                     # beat in maat van de laatste beat (0-3)
        self.bar = 0                     # maat in frase van de laatste beat
        self.fired = True                # is de tick voor de volgende beat al verstuurd?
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
        # begin van een maat: de beat die net begon is de 1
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
                self.bar = 0                  # nieuwe frase begint nu
            self.phrase_name = v

    _bar_pending = False

    def apply(self, ev, now, lead):
        """Pas ev aan als er verse rekordbox-data is. Geeft True terug als rekordbox de maat bepaalt."""
        q = self.osc.q
        while q:
            t, addr, args = q.popleft()
            before = self.last_wrap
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
            per = meas                       # BPM-waarde lijkt niet bij de beats te passen (half/dubbel)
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
        # na de (vroege) tick hoort de komende beat al bij de nieuwe stand; daarvoor nog de vorige
        ev["beat_in_bar"] = nb if self.fired else self.bib
        ev["bar_pos"] = nbar if self.fired else self.bar
        ev["downbeat"] = bool(tick and nb == 0)
        ps = bool(tick and nb == 0 and nbar == 0) or (self.pending_phrase and tick)
        if self.pending_phrase and tick:
            self.pending_phrase = False
        if ps and now - self.last_phrase_t < 3.0:
            ps = False                       # dezelfde frasegrens niet twee keer melden
        if ps:
            self.last_phrase_t = now
        ev["phrase_start"] = ps
        ev["tick_eta"] = max(0.0, fire_at - now) if not self.fired else max(0.0, fire_at + per - now)
        return True


# --------------------------------------------------------------------------
# Toetsenbord (zonder Enter)
# --------------------------------------------------------------------------
def start_keys(q):
    if os.name == "nt":
        import msvcrt

        def loop():
            while RUNNING:
                if msvcrt.kbhit():
                    q.put(msvcrt.getwch())
                time.sleep(0.02)
        threading.Thread(target=loop, daemon=True).start()
        return lambda: None

    if not sys.stdin.isatty():
        return lambda: None
    import select
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setcbreak(fd)

    def loop():
        while RUNNING:
            r, _, _ = select.select([sys.stdin], [], [], 0.05)
            if r:
                q.put(sys.stdin.read(1))
    threading.Thread(target=loop, daemon=True).start()
    return lambda: termios.tcsetattr(fd, termios.TCSADRAIN, old)


# --------------------------------------------------------------------------
# Commando's
# --------------------------------------------------------------------------
SETTINGS = "instellingen.json"


def load_settings():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(d):
    cur = load_settings()
    cur.update(d)
    try:
        with open(SETTINGS, "w", encoding="utf-8") as f:
            json.dump(cur, f, indent=2)
        return True
    except Exception:
        return False


def load_lamps(path):
    if not os.path.exists(path):
        sys.exit(f"{path} niet gevonden. Draai eerst: python lsc_dj.py setup")
    with open(path, encoding="utf-8") as f:
        lamps = json.load(f)
    lamps = [l for l in lamps if l.get("enabled", True)]
    if not lamps:
        sys.exit(f"Geen lampen ingeschakeld in {path}.")
    return lamps


def cmd_setup(args):
    import tinytuya
    if not os.path.exists(args.devices):
        sys.exit(f"{args.devices} niet gevonden. Draai eerst: python -m tinytuya wizard")
    with open(args.devices, encoding="utf-8") as f:
        devs = json.load(f)
    known = {}
    if os.path.exists("snapshot.json"):
        with open("snapshot.json", encoding="utf-8") as f:
            for d in json.load(f).get("devices", []):
                known[d.get("id")] = d
    print("Netwerk scannen naar Tuya-apparaten (±20 s)...")
    try:
        scan = tinytuya.deviceScan(verbose=False, byID=True)
    except TypeError:
        scan = {v.get("gwId"): v for v in tinytuya.deviceScan(False).values()}
    light_cats = {"dj", "dd", "fwd", "dc", "xdd", "fsd", "tgq", "tgkg", "gyd"}
    out = []
    for d in devs:
        if not args.all and d.get("category") not in light_cats:
            continue
        s = scan.get(d["id"]) or known.get(d["id"]) or {}
        out.append({
            "name": d.get("name", d["id"]),
            "id": d["id"],
            "key": d.get("key", ""),
            "ip": s.get("ip") or d.get("ip", ""),
            "version": str(s.get("version") or d.get("version") or "3.3"),
            "enabled": True,
            "delay_ms": 0,
        })
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(f"\n{len(out)} lamp(en) opgeslagen in {args.out}:")
    for l in out:
        print(f"  - {l['name']:<25} ip={l['ip'] or '??':<15} v{l['version']}")
    if any(not l["ip"] for l in out):
        print("\nLet op: bij sommige lampen is geen IP gevonden. Vul die zelf in lampen.json in "
              "(staat in je router), of zorg dat ze aan staan en draai setup opnieuw.")


def cmd_test(args):
    global RUNNING
    lamps = load_lamps(args.lamps)
    dp = args.dp or load_settings().get("dp", "colour")
    print(f"Aanstuurmodus: {dp}")
    bulbs = [Bulb(l, dp, max_rate=4) for l in lamps]
    for b in bulbs:
        b.start()
    seq = [("rood", (0, 1, 1)), ("groen", (120, 1, 1)), ("blauw", (240, 1, 1)),
           ("wit", (0, 0, 1)), ("gedimd paars", (280, 1, 0.15))]
    for name, hsv in seq:
        print(f"-> {name}")
        for b in bulbs:
            b.set_target(hsv)
        time.sleep(1.5)
        for b in bulbs:
            print(f"   {b.name:<25} {'OK' if b.ok else 'FOUT: ' + b.err}")
    print("\nReactietijd per lamp (heen en terug, mediaan van 8 metingen):")
    rtts = {}
    for b in bulbs:
        ms = b.measure_rtt()
        if ms is None:
            print(f"   {b.name:<25} niet verbonden")
        else:
            rtts[b.name] = ms
            print(f"   {b.name:<25} {ms:5.0f} ms")
    if len(rtts) > 1:
        slow = max(rtts.values())
        print("\nLopen lampen zichtbaar uit de pas? Zet bij de snellere lampen in lampen.json een \"delay_ms\":")
        for nm, ms in rtts.items():
            d = (slow - ms) / 2.0
            if d >= 10:
                print(f"   {nm:<25} delay_ms = {d:.0f}")
    print("\nSnelheidstest: 5 s zo snel mogelijk wisselen...")
    t0 = time.monotonic()
    i = 0
    while time.monotonic() - t0 < 5:
        for b in bulbs:
            b.set_target(((i * 90) % 360, 1, 1), urgent=True)
        i += 1
        time.sleep(0.05)
    RUNNING = False


def ansi(hsv):
    r, g, b = colorsys.hsv_to_rgb((hsv[0] % 360) / 360, clip(hsv[1]), clip(hsv[2]))
    return f"\x1b[48;2;{int(r*255)};{int(g*255)};{int(b*255)}m    \x1b[0m"


def cmd_run(args):
    global RUNNING
    if os.name == "nt":
        os.system("")  # ANSI-kleuren aanzetten in Windows-console

    cfg = load_settings()
    dp = args.dp or cfg.get("dp", "colour")
    lat_ms = args.latency if args.latency is not None else float(cfg.get("latency_ms", 100.0))
    lamps = [{"name": f"sim{i+1}"} for i in range(args.sim_count)] if args.sim else load_lamps(args.lamps)
    gamma = args.gamma if args.gamma is not None else float(cfg.get("gamma", 1.0))
    bulbs = [Bulb(l, dp, args.max_rate, sim=args.sim, gamma=gamma) for l in lamps]
    for b in bulbs:
        b.start()

    log(f"=== start LSC DJ Sync {__version__} ===")
    inp = args.input
    if inp and inp.lower() in ("standaard", "default"):
        inp = None
        save_settings({"input": None})
    elif inp and not args.file:
        save_settings({"input": inp})                       # onthouden voor de volgende keer
    elif not inp and not args.mic and not args.file and cfg.get("input"):
        inp = cfg["input"]
        print(f"Opgeslagen audio-ingang: {inp}   (andere kiezen: --input ...; terug: --input standaard)")
    src = AudioSource(input_name=inp, mic=args.mic, wav_path=args.file, rec_path=args.opname)
    gen = src.blocks()
    first = next(gen)
    # ATTACK_COMP: het programma herkent een kick pas als de bas op zijn hoogst is (~25 ms na
    # de aanslag, gemeten op echte sets). Zo vroeg extra sturen = licht op de aanslag van de kick.
    an = Analyzer(sr=src.sr, block=src.block, sensitivity=args.sens, lead=lat_ms / 1000.0 + ATTACK_COMP,
                  phrase=args.phrase, use_key=not args.no_key)
    show = Show(len(bulbs), args.max_rate, safe=args.safe)
    show.phrase_len = args.phrase
    st0 = args.stijl or cfg.get("stijl", "mix")
    show.stijl = st0 if st0 in STIJLEN else "mix"
    rbx = None
    if args.osc:
        try:
            osc = OscIn(args.osc)
        except OSError as e:
            sys.exit(f"Kan niet luisteren op UDP-poort {args.osc}: {e}")
        osc.start()
        rbx = RbxSync(osc, deck=args.osc_deck, phrase=args.phrase)
        print(f"rekordbox-koppeling: luistert op UDP-poort {args.osc} (deck '{args.osc_deck}'). "
              "Geen data = automatisch terug naar audio-analyse.")

    keys = queue.Queue()
    restore = start_keys(keys) if args.kalibreer else (lambda: None)
    print(f"LSC DJ Sync {__version__} gestart. Alles gaat automatisch. Stoppen: Ctrl+C\n")
    if args.opname:
        print(f"Opname loopt naar {args.opname} (na afloop na te spelen met: run --sim --file {args.opname})\n")
    log(f"instellingen: dp={dp} latency={lat_ms:.0f}ms stijl={show.stijl} lampen={len(bulbs)} "
        f"gamma={gamma} input={inp or ('mic' if args.mic else 'loopback')}")
    prev_state, prev_fx, last_bpm_log, errors = None, "", 0.0, 0
    print(f"Aanstuurmodus: {dp}   latency: {lat_ms:.0f} ms   stijl: {show.stijl}\n")
    if args.safe:
        print("Veilige modus: maximaal 3 flitsen per seconde.\n")
    if args.kalibreer:
        show.calib = True
        print("KALIBREREN: zet een nummer op met een duidelijke kick. Alle lampen flitsen wit op de beat.\n"
              "  Flits komt NA de kick  -> druk [  (10 ms eerder)  of  {  (50 ms eerder)\n"
              "  Flits komt VOOR de kick -> druk ]  (10 ms later)   of  }  (50 ms later)\n"
              "  m = andere aanstuurmodus proberen (colour / control / music): kies de strakste\n"
              "  q = stoppen en opslaan\n")

    last_print = 0.0
    beat_flash = 0.0
    try:
        for block in _chain(first, gen):
            now = time.monotonic()
            try:
                ev = an.process(block)
            except Exception as e:                  # nooit crashen midden in een set
                errors += 1
                if errors < 20:
                    import traceback
                    log("analyse-fout: " + traceback.format_exc().replace("\n", " | "))
                continue
            rbx_on = bool(rbx and rbx.apply(ev, now, an.lead))

            while not keys.empty():                 # alleen in kalibratiemodus
                k = keys.get().lower()
                if k == "q":
                    RUNNING = False
                elif k in "[{":
                    an.lead = min(0.45, an.lead + (0.05 if k == "{" else 0.01))
                elif k in "]}":
                    an.lead = max(0.0, an.lead - (0.05 if k == "}" else 0.01))
                elif k == "m" and not args.sim:
                    modes = ["colour", "control", "music"]
                    dp = modes[(modes.index(dp) + 1) % len(modes)] if dp in modes else "colour"
                    for b in bulbs:
                        b.dp_mode, b.mode_set, b.sent = dp, False, None
            if not RUNNING:
                break

            try:
                colours = show.frame(ev, now)
            except Exception:
                errors += 1
                if errors < 20:
                    import traceback
                    log("show-fout: " + traceback.format_exc().replace("\n", " | "))
                continue
            for b, c in zip(bulbs, colours):
                b.set_target(c, show.urgent, ev["tick_eta"])

            # logboek: wat hoorde het programma en wat deed het licht?
            st = show.mode
            if ev["drop"]:
                log(f"DROP ({ev.get('drop_kind')}) bij {ev['t']:.1f}s, {ev['bpm']:.1f} BPM, "
                    f"bas weg {ev.get('lowbass_len', 0):.1f}s, effect {show.drop_fx}")
            if st != prev_state:
                log(f"{ev['t']:7.1f}s  {prev_state} -> {st}  (score {ev['score']:.2f}, energie {ev['energy']:.2f})")
                prev_state = st
            if ev.get("drop_cancel"):
                log(f"{ev['t']:7.1f}s  drop ingetrokken (losse bas-klap)")
            if ev.get("kick_return"):
                log(f"{ev['t']:7.1f}s  kick terug")
            fxl = show.fx_label.split(" ->")[0]
            if fxl != prev_fx and (fxl.startswith("effect") or fxl in ("ECHO/REVERB", "LOW-PASS", "stilte voor drop")):
                log(f"{ev['t']:7.1f}s  {fxl}")
            prev_fx = fxl
            if now - last_bpm_log > 30 and ev["bpm"]:
                last_bpm_log = now
                log(f"{ev['t']:7.1f}s  {ev['bpm']:.1f} BPM, toonsoort {ev['key_name']}, niveau {NIVEAU_NAAM[show.niveau]}")

            if ev["beat"]:
                beat_flash = now
            if now - last_print > 0.08:
                last_print = now
                st = show.mode.upper()
                if now < show.forced_drop_until:
                    st = "DROP*"
                if an.manual_start is not None:
                    st = "BUILDUP*"
                dot = "●" if now - beat_flash < 0.1 else " "
                conn = sum(1 for b in bulbs if b.ok)
                sw = "".join(ansi(c) for c in colours[:8])
                src_tag = "RBX" if rbx_on else ("rbx?" if rbx else "")
                if show.calib:
                    line = (f"\rKALIBREER {ev['bpm']:5.1f} BPM {dot} | latency {an.lead*1000:3.0f} ms "
                            f"| modus {dp:<7} | {conn}/{len(bulbs)} ok {sw}      ")
                    sys.stdout.write(line)
                    sys.stdout.flush()
                    continue
                line = (f"\r{st:<9} {ev['bpm']:5.1f} BPM {dot} {src_tag:<4}| {show.fx_label[:22]:<22} | "
                        f"{ev['key_name']:<3} {ev['bar_pos'] + 1}/8 | "
                        f"E{ev['energy']:.1f} G{ev['groove']:.1f} Z{ev['vocal']:.1f} | "
                        f"lat{an.lead*1000:3.0f} | "
                        f"{conn}/{len(bulbs)} ok {sw}   ")
                sys.stdout.write(line)
                sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        RUNNING = False
        restore()
        src.close()
        log("gestopt" + (f" ({errors} fouten opgevangen)" if errors else ""))
        print("\nGestopt.")
        if errors:
            print(f"Let op: {errors} fout(en) opgevangen; details in {LOG_PATH}.")
        if not show.jumps:
            print("Knipper-overzicht: geen sprongen tussen de beats gezien.")
        else:
            tot = sum(show.jumps.values())
            print(f"Knipper-overzicht (sprongen TUSSEN de beats, totaal {tot}):")
            for lab, c in sorted(show.jumps.items(), key=lambda x: -x[1])[:6]:
                print(f"   {c:4d}x  {lab}")
        rc = [b for b in bulbs if getattr(b, "reconnects", 0) > 1]
        for b in rc:
            print(f"   {b.name}: {b.reconnects - 1}x opnieuw verbonden (wifi)")
        if not args.sim and not args.file:
            if save_settings({"latency_ms": round(an.lead * 1000), "dp": dp, "stijl": show.stijl, "gamma": gamma}):
                print(f"Opgeslagen in {SETTINGS}: latency {an.lead*1000:.0f} ms, modus {dp}, stijl {show.stijl} "
                      "(wordt de volgende keer automatisch gebruikt).")
        errs = [b for b in bulbs if not b.ok and b.err]
        for b in errs:
            print(f"  {b.name}: {b.err}")


def _chain(first, gen):
    yield first
    yield from gen


def main():
    p = argparse.ArgumentParser(description=f"LSC Smart Connect DJ-lichtsync {__version__}")
    p.add_argument("--version", action="version", version=f"LSC DJ Sync {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("setup", help="lampen.json maken uit tinytuya devices.json")
    s.add_argument("--devices", default="devices.json")
    s.add_argument("--out", default="lampen.json")
    s.add_argument("--all", action="store_true", help="ook niet-lamp apparaten opnemen")

    t = sub.add_parser("test", help="lampen testen")
    t.add_argument("--lamps", default="lampen.json")
    t.add_argument("--dp", choices=["colour", "music", "control"], default=None)

    sub.add_parser("audio", help="audio-apparaten tonen")

    r = sub.add_parser("run", help="lichtshow starten")
    r.add_argument("--lamps", default="lampen.json")
    r.add_argument("--dp", choices=["colour", "music", "control"], default=None,
                   help="hoe kleuren gestuurd worden; 'control'/'music' springen direct, 'colour' laat "
                        "sommige lampen zelf faden (trager). Standaard: opgeslagen keuze, anders colour")
    r.add_argument("--input", help="deel van de naam van het audio-apparaat (wordt onthouden; 'standaard' = terug)")
    r.add_argument("--mic", action="store_true", help="microfoon i.p.v. loopback")
    r.add_argument("--file", help="16-bit wav-bestand afspelen als invoer (test)")
    r.add_argument("--sens", type=float, default=1.0, help="beat-gevoeligheid (0.3-3)")
    r.add_argument("--max-rate", type=float, default=10.0, help="max. updates per seconde per lamp")
    r.add_argument("--latency", type=float, default=None,
                   help="ms dat het licht vóór de beat gestuurd wordt (vertraging wifi+lamp); "
                        "standaard de opgeslagen waarde, anders 100")
    r.add_argument("--stijl", choices=list(STIJLEN), default=None,
                   help="rustig = zachte puls; mix = standaard; wild = diepe puls en meer patronen")
    r.add_argument("--gamma", type=float, default=None,
                   help="helderheidscurve: 1 = lineair (standaard), 1.8-2.2 = voor het oog gelijkmatiger dimmen")
    r.add_argument("--opname", metavar="BESTAND.wav",
                   help="neem op wat het programma hoort (om later precies na te spelen met --sim --file)")
    r.add_argument("--kalibreer", "--calibrate", action="store_true",
                   help="alleen witte flits op de beat, om latency en aanstuurmodus af te stellen")
    r.add_argument("--safe", action="store_true",
                   help="veilige modus: maximaal 3 flitsen per seconde (fotogevoelige epilepsie)")
    r.add_argument("--osc", type=int, default=0, metavar="POORT",
                   help="optioneel: luister naar rkbx_link (rekordbox) via OSC op deze UDP-poort, bv. 8000")
    r.add_argument("--osc-deck", default="master", help="welk deck: master (standaard), 1, 2, 3 of 4")
    r.add_argument("--phrase", type=int, default=8, help="maten per frase (standaard 8)")
    r.add_argument("--no-key", action="store_true", help="kleur niet laten volgen op de toonsoort")
    r.add_argument("--sim", action="store_true", help="geen lampen, kleuren in terminal")
    r.add_argument("--sim-count", type=int, default=4)

    a = p.parse_args()
    if a.cmd == "setup":
        cmd_setup(a)
    elif a.cmd == "test":
        cmd_test(a)
    elif a.cmd == "audio":
        list_audio()
    elif a.cmd == "run":
        cmd_run(a)


if __name__ == "__main__":
    main()
