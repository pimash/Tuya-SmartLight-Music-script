"""Music analysis: beats, tempo, bar/phrase position, key, buildups, breakdowns and drops.

Everything is derived live from blocks of 512 samples (11.6 ms). `Analyzer.process` runs a fixed
sequence of steps per block; each step is its own method so it can be read and tested on its own.
"""
import math
from collections import deque

import numpy as np

from .envelope import LiveWave, tempo
from .util import clip

KS_MAJ = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KS_MIN = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def steady_up(series, win, steps, thr):
    """True if the means of consecutive windows (newest last) keep rising by more than thr."""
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
    """Tempo clock that is nudged by the detected kicks (like a PLL).

    The lamps get their 'tick' slightly before the expected beat (lead), so the
    wifi + bulb delay is absorbed and the light really lands ON the beat.
    """

    def __init__(self):
        self.period = None
        self.next_t = None
        self.last_fired = None
        self.beat_no = 0
        self.miss = 0
        self.miss_t = []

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
            # off-grid kick: only resync if the last 3 outliers sit on one beat grid among themselves
            # (otherwise they are stray hits, e.g. a hi-hat or snare)
            self.miss_t = (self.miss_t + [t])[-3:]
            self.miss = len(self.miss_t)
            if len(self.miss_t) == 3:
                ph = [((m - self.miss_t[-1]) / self.period) % 1.0 for m in self.miss_t]
                if all(min(p, 1.0 - p) < 0.12 for p in ph):
                    self.next_t, self.last_fired, self.miss, self.miss_t = t + self.period, t, 0, []

    def hard_sync(self, t):
        """Snap the clock to this kick (e.g. at the drop or when the kick comes back)."""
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


class _Frame:
    """Values of one audio block that are shared between the analysis steps."""
    __slots__ = ("t", "dt", "prev_last_beat", "rms", "spec", "eb", "em", "eh", "fb", "fh", "silent",
                 "long_silence", "beat", "onset", "drop", "gap", "drop_cancel", "tick", "downbeat",
                 "phrase_start", "section", "kick_return", "manual")


class Analyzer:
    def __init__(self, sr=44100, block=512, sensitivity=1.0, lead=0.10, phrase=8, use_key=True, classic=False):
        """classic: exactly as v1.0.0, without the second opinion about the tempo (tools/compare_v1.py)."""
        self.sr, self.block = sr, block
        self.classic = classic
        self.wave = LiveWave(sr, keep=20.0)
        self.wave_check = 0.0
        self.wave_bpm = deque(maxlen=4)          # the tempo of the envelope, measured every second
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
        self.h_bright = deque(maxlen=n(8))  # brightness: highs relative to lows, in dB
        self.long_bright = None
        self.long_hf = None      # reference: high frequencies in dB (for the low-pass detector)
        self.lp_since = None
        self.long_fill = None
        self.long_rms = None
        self.n_ref = 0
        self.lp = 0.0      # how much low-pass filter (0..1)
        self.kick_str = deque(maxlen=32)   # (time, strength) per kick
        self.grid_str = deque(maxlen=8)    # strength of kicks on the expected beat
        self.fb_hist = deque(maxlen=int(5.0 * self.fps))   # bass flux per frame (for the phase check)
        self.phase_chk = 0.0
        self.last_kr = -99.0
        self.last_grid_t = -99.0
        self.prev_amp_b = 0.0
        self.phase_votes = 0
        self.kick_peaks = deque(maxlen=16) # peak bass level per completed kick
        self.cur_kick_t = None
        self.prev_kick_t = None
        self.cur_peak = 0.0
        self.roll_t = -99.0
        self.drop_nback = 0
        self.bass_back = False
        self.lowbass_since = None
        self.drop_kind = ""
        self.lowbass_len = 0.0
        self.echo = 0.0    # how much echo/reverb (0..1)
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
        self.force_drop = False    # set by the "Drop now" button: the next block is a drop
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

        # --- musical context (groove, energy, vocals, key, bars/phrases) ---
        self.m_voc = (f >= 200) & (f < 3500)
        self.groove = 0.0
        self.grooving = False
        self.energy = 0.0
        self.bass_s = self.mid_s = self.mid_share = 0.0
        self.tonal = self.vocal = 0.0
        self.hf_share = 0.0
        self.rms_s = 0.0
        self.rms_peak = 1e-6
        # key via chroma (longer FFT for enough frequency resolution)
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
        # bar and phrase tracking
        self.phase = 0
        self.bar_pos = 0
        self.bar_acc = np.zeros(4)
        self.acc_n = 0
        self.last_anchor = -99.0
        self.need_anchor = True
        self.kick_times = deque(maxlen=12)
        self.run_anchored = False
        self.run_gap = 0.0
        # section changes (timbre change)
        edges = np.geomspace(60, 12000, 13)
        self.nb_idx = [(f >= edges[i]) & (f < edges[i + 1]) for i in range(12)]
        self.sec_hist = deque(maxlen=65)
        self.nov_hist = deque(maxlen=600)
        self.pending_nov = None
        self.last_section = -99.0
        self.dbg = None
        self.bu_evidence = -99.0

    # ------------------------------------------------------------------ helpers
    def key_name(self):
        if self.key_idx is None:
            return "--"
        return NOTES[self.key_idx % 12] + ("m" if self.key_idx >= 12 else "")

    def n(self, seconds):
        return max(1, int(seconds * self.fps))

    def beat_period(self):
        return 60.0 / self.bpm if self.bpm else 0.5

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
            maj = (tonic + 3) % 12 if minor else tonic    # relative major: same colour
            self.ton_major = maj
            self.key_hue_t = ((maj * 7) % 12) * 30.0    # circle of fifths -> colour wheel

    def _regular_chain(self):
        """The latest kicks that are evenly spaced (oldest first)."""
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
        """This kick is beat n_back+1 of a bar; the kick n_back beats earlier was beat 1."""
        self.clock.hard_sync(t)
        self.phase = (self.clock.beat_no - n_back) % 4
        self.bar_pos = (n_back // 4) % self.phrase
        self.last_anchor = t
        self.last_section = t
        self.need_anchor = False
        self.bar_acc[:] = 0
        self.acc_n = 0
        self.pending_nov = None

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
        P = 60.0 / self._BPM_GRID                                   # candidate periods
        ph = (d[None, :] / P[:, None]) % 1.0
        dev = np.minimum(ph, 1.0 - ph) * P[:, None]                 # deviation in seconds
        score = np.exp(-(dev / 0.012) ** 2).sum(axis=1)
        self.last_tempo_scores = score.copy()
        # prefer the tempo of the last few minutes (a DJ changes tempo gradually), and distrust
        # 'wrong' grids such as 4/3, 3/4, 3/2 and 2/3 of it
        anchor = self.tempo_anchor
        lr = np.log2(self._BPM_GRID / anchor)
        # while the tempo is not locked yet: a broad preference (only against half/double tempo)
        prior = 0.3 + 0.7 * np.exp(-0.5 * (lr / (0.12 if self.tempo_locked else 0.45)) ** 2)
        for ratio in (4 / 3, 3 / 4, 3 / 2, 2 / 3):
            prior = prior * (1.0 - 0.6 * np.exp(-0.5 * ((lr - np.log2(ratio)) / 0.03) ** 2))
        score = score * prior
        if self.bpm:
            score = score * np.where(np.abs(self._BPM_GRID - self.bpm) / self.bpm < 0.02, 1.15, 1.0)
        k = int(np.argmax(score))
        if score[k] < 4.0:
            return None
        if 0 < k < len(score) - 1:                                  # parabolic refinement
            y0, y1, y2 = score[k - 1], score[k], score[k + 1]
            den = y0 - 2 * y1 + y2
            off = 0.5 * (y0 - y2) / den if den < 0 else 0.0
            return float(self._BPM_GRID[k] + 0.1 * max(-0.5, min(0.5, off)))
        return float(self._BPM_GRID[k])

    def _phase_check(self, t, dt):
        """Do the beat ticks sit on the strongest bass pulse? If not (e.g. locked onto the bassline
        between the kicks), shift the clock to where the bass pulse is strongest."""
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
                self.clock.next_t += 0.3 * o            # small correction
        elif sc[jb] > 1.3 * sc[j0] + 1e-9:
            self.phase_votes += 1
            if self.phase_votes >= 2:                   # twice in a row: shift the clock
                self.clock.next_t += o
                self.clock.last_fired += o
                self.phase_votes = 0
        else:
            self.phase_votes = 0

    # ------------------------------------------------------------------ per block
    def process(self, x):
        """Process one audio block and return a dict describing what is happening in the music now."""
        f = _Frame()
        if not self.classic:
            self.wave.feed(x)
        self.t += len(x) / self.sr
        self.frame += 1
        f.t = self.t
        f.dt = len(x) / self.sr
        f.prev_last_beat = self.last_beat
        self._spectrum(f, x)
        self._silence(f)
        self._levels(f)
        self._detect_kick(f)
        self._detect_onset(f)
        self._update_tempo(f)
        if not self.classic:
            self._check_tempo(f)
        self._track_kick_peak(f)
        self._update_context(f)
        self._update_chroma(f)
        self._detect_novelty(f)
        self._update_histories(f)
        self._detect_dj_fx(f)
        self._update_buildup(f)
        self._update_state(f)
        self._update_bars(f)
        return self._event(f)

    def _spectrum(self, f, x):
        """Spectrum (2048-point FFT) and spectral flux in the bass and in the highs."""
        self.buf8 = np.roll(self.buf8, -len(x))
        self.buf8[-len(x):] = x
        if len(x) >= self.nfft:
            self.buf[:] = x[-self.nfft:]
        else:
            self.buf = np.roll(self.buf, -len(x))
            self.buf[-len(x):] = x
        f.rms = float(np.sqrt(np.mean(x * x)))
        spec = np.abs(np.fft.rfft(self.buf * self.win))
        f.spec = spec
        f.eb = float(np.mean(spec[self.m_bass] ** 2))
        f.em = float(np.mean(spec[self.m_mid] ** 2))
        f.eh = float(np.mean(spec[self.m_high] ** 2))
        logspec = np.log1p(spec * 10.0)
        if self.prev is None:
            self.prev = logspec
        d = np.maximum(0.0, logspec - self.prev)
        self.prev = logspec
        f.fb = float(d[self.m_bass].sum())
        f.fh = float(d[self.m_high].sum() + 0.5 * d[self.m_mid].sum())

    def _silence(self, f):
        t = f.t
        f.silent = f.rms < 0.002
        if f.silent:
            self.silent_since = self.silent_since or t
        else:
            self.silent_since = None
        f.long_silence = self.silent_since is not None and t - self.silent_since > 1.0

    def _levels(self, f):
        """Slow reference levels of the bass (for breakdowns and drops) and peak levels."""
        eb = f.eb
        if not f.silent:
            if self.long_bass is None:
                self.long_bass = eb
            else:
                self.long_bass += (eb - self.long_bass) / (20.0 * self.fps)
            # bass level of the GROOVE: only follows while the bass is there; barely sinks in a
            # breakdown (otherwise after 20 s without bass every little bass hit looks like 'back hard')
            if self.groove_bass is None:
                self.groove_bass = eb
            elif eb > 0.4 * self.groove_bass:
                self.groove_bass += (eb - self.groove_bass) / (20.0 * self.fps)
            else:
                self.groove_bass *= math.exp(-1.0 / (240.0 * self.fps))
            # start of the set (intro without bass): don't get stuck on a far too low level
            self.gb_tick += 1
            if self.gb_tick % 16 == 0 and len(self.h_bass) >= int(4 * self.fps):
                rec = float(np.mean(list(self.h_bass)[-int(4 * self.fps):]))
                if rec * 0.6 > self.groove_bass:
                    self.groove_bass = 0.6 * rec
        self.pk_b = max(eb, self.pk_b * 0.998)
        self.pk_m = max(f.em, self.pk_m * 0.998)
        self.pk_h = max(f.eh, self.pk_h * 0.998)

    def _detect_kick(self, f):
        """Kick = bass flux above an adaptive threshold.

        Once tempo and beat position are known, a lower threshold is enough around the expected beat,
        while between the beats a hit must be as strong as a real kick (so bassline/hi-hats drop out).
        """
        t, fb, eb, em, eh = f.t, f.fb, f.eb, f.em, f.eh
        beat = False
        if len(self.flux_b) > 20 and not f.silent:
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
                # during a buildup (snare roll/riser) kicks between the beats are allowed: kick roll
                building = self.in_buildup or t - self.bu_evidence < 2.0
                thr_eff = min(thr, 0.45 * ref) if on_grid else (thr if building else max(thr, 1.2 * ref))
            else:
                on_grid = False
                thr_eff = thr
            # a hit between the beats does not block the expected kick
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
        f.beat = beat
        self.flux_b.append(fb)
        amp_b = math.sqrt(eb)
        self.fb_hist.append(max(0.0, amp_b - self.prev_amp_b))   # linear bass increase: kick >> bass note
        self.prev_amp_b = amp_b
        if (self.bpm and self.clock.period and self.clock.last_fired is not None and t - self.phase_chk > 0.5
                and t - self.last_beat < 2.0 and len(self.grid_str) >= 3):
            self.phase_chk = t
            self._phase_check(t, f.dt)

    def _detect_onset(self, f):
        """Snare/hi-hat hits (flux in the highs and mids)."""
        t = f.t
        onset = False
        if len(self.flux_h) > 20 and not f.silent:
            arr = np.asarray(self.flux_h)
            if f.fh > arr.mean() + 1.5 * arr.std() and t - self.last_onset > 0.06:
                onset = True
                self.onsets.append(t)
                self.last_onset = t
        f.onset = onset
        self.flux_h.append(f.fh)
        while self.onsets and self.onsets[0] < t - 8:
            self.onsets.popleft()

    def _update_tempo(self, f):
        """Tempo: for every candidate tempo (75-180 BPM, step 0.1) count how many kick pairs of the last
        8 s fall exactly on that grid. Missed or extra kicks barely disturb this, and it is far more
        precise than single intervals (which round to the 11.6 ms frame size)."""
        t = f.t
        if not (f.beat and len(self.beats) >= 6):
            return
        roll_now = False
        if self.bpm:
            rec = np.diff(np.asarray(self.beats)[-5:])
            roll_now = float(np.median(rec)) < 0.75 * 60.0 / self.bpm
        if roll_now or self.in_buildup:
            return
        est = self._tempo_estimate(t)
        if est is None:
            return
        if not self.bpm or abs(est - self.bpm) / self.bpm < 0.03:
            self.bpm = est if not self.bpm else self.bpm + 0.35 * (est - self.bpm)
            self.tempo_cand = None
        else:
            # different tempo: only if it fits clearly better than the current one, several times
            # in a row (about 4 s). A first tempo may be accepted faster.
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
        # long-term tempo (anchor): follows slowly; 'locked' after about 30 s of stable tempo
        if self.bpm:
            self.tempo_anchor += 0.03 * (self.bpm - self.tempo_anchor)
            self.tempo_stable = self.tempo_stable + 1 if abs(self.bpm - self.tempo_anchor) / self.tempo_anchor < 0.02 else 0
            if self.tempo_stable > 50:
                self.tempo_locked = True

    def _check_tempo(self, f):
        """Counting kicks can lock on to a wrong tempo (a bassline at 4/3 of it). The repetition in the envelope of
        the last 14 s is a second opinion that hardly ever makes that mistake: if it says something else than
        the kicks four seconds in a row, it is right. Half and double tempo are left to the kicks."""
        if self.wave.seconds - self.wave_check < 1.0 or self.wave.seconds < 9.0:
            return
        self.wave_check = self.wave.seconds
        found = tempo(self.wave.last(14), count=1) if not f.silent else []
        if not found or (self.wave_bpm and abs(found[0] / self.wave_bpm[-1] - 1.0) > 0.02):
            self.wave_bpm.clear()
        self.wave_bpm.extend(found)
        if len(self.wave_bpm) < 4 or not self.bpm:
            return
        bpm = self.wave_bpm[-1]
        if all(abs(self.bpm * k / bpm - 1.0) > 0.04 for k in (0.5, 1.0, 2.0)):
            self.bpm = self.tempo_anchor = bpm
            self.tempo_cand = None
            self.tempo_stable = 0
            self.tempo_locked = False
            if self.clock.period:
                self.clock.period = 60.0 / bpm
            self.grid_str.clear()                # which kicks were 'on the beat' has to be found out again

    def _track_kick_peak(self, f):
        """Peak bass level per kick (for the drop after a kick roll)."""
        if f.beat:
            if self.cur_kick_t is not None:
                self.kick_peaks.append(self.cur_peak)
            self.prev_kick_t = self.cur_kick_t
            self.cur_kick_t, self.cur_peak = f.t, f.eb
        elif self.cur_kick_t is not None and f.t - self.cur_kick_t < 0.1:
            self.cur_peak = max(self.cur_peak, f.eb)

    def _update_context(self, f):
        """Musical context: groove (is the kick running?), energy, vocals/melody."""
        t, dt, eb, em, eh = f.t, f.dt, f.eb, f.em, f.eh
        a_f = 1.0 - math.exp(-dt / 0.5)
        self.rms_s += (1.0 - math.exp(-dt / 0.3)) * (f.rms - self.rms_s)
        self.rms_peak = max(self.rms_s, self.rms_peak * 0.9996)
        self.bass_s += a_f * (math.sqrt(eb / self.pk_b) - self.bass_s)
        self.mid_s += (1.0 - math.exp(-dt / 0.25)) * (math.sqrt(em / self.pk_m) - self.mid_s)
        self.mid_share += a_f * (em / (eb + em + eh + 1e-12) - self.mid_share)
        pv = f.spec[self.m_voc] ** 2 + 1e-12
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

    def _update_chroma(self, f):
        """Key via chroma (8192-point FFT every 4 blocks) and the current pitch relative to the key."""
        dt = f.dt
        if self.frame % 4 == 0 and not f.silent:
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

    def _detect_novelty(self, f):
        """Section change: the timbre changes suddenly (new element, filter, often a new track)."""
        if self.frame % 4 == 0 and not f.silent:
            bv = np.array([10.0 * math.log10(float(np.mean(f.spec[m] ** 2)) + 1e-9) for m in self.nb_idx])
            self.sec_hist.append(bv)
            if len(self.sec_hist) >= self.sec_hist.maxlen:
                H = np.asarray(self.sec_hist)
                nov = float(np.linalg.norm(H[-21:].mean(axis=0) - H[:21].mean(axis=0)) / math.sqrt(12))
                self.nov_hist.append(nov)
                if len(self.nov_hist) > 100 and f.t - self.last_section > 10.0 and self.pending_nov is None:
                    nh = np.asarray(self.nov_hist)
                    if nov > max(3.0, float(nh.mean() + 2.5 * nh.std())):
                        self.pending_nov = f.t

    def _update_histories(self, f):
        self.h_bass.append(f.eb)
        self.h_high.append(10 * math.log10(max(f.eh, 1e-5 * self.pk_h) + 1e-12))
        self.h_rms.append(f.rms)
        bright = 10 * math.log10(float(np.mean(f.spec[self.m_up] ** 2)) / (f.eb + 1e-12) + 1e-12)
        self.h_bright.append(bright)

    def _detect_dj_fx(self, f):
        """Detect DJ mixer effects (low-pass filter, echo) from the sound."""
        n = self.n
        t = f.t
        if not (self.frame % 4 == 0 and len(self.h_rms) > n(1) and not f.silent):
            return
        hr = np.asarray(self.h_rms)[-n(1):]
        # fill: how quiet does it get between the kicks? A mixer echo/reverb repeats the kick and
        # fills the gaps in the BASS band. Vocals and pads only fill the mids, so they don't count.
        hbb = np.sqrt(np.asarray(self.h_bass)[-n(1):])
        fill = float(np.percentile(hbb, 10) / (np.percentile(hbb, 90) + 1e-9))
        br_short = float(np.mean(list(self.h_bright)[-n(0.5):]))
        self.n_ref += 1
        fr = self.fps / 4  # measurements per second
        hf_short = 10 * math.log10(float(np.mean(10.0 ** (np.asarray(list(self.h_high)[-n(0.5):]) / 10.0))) + 1e-12)
        bass_short = float(np.mean(list(self.h_bass)[-n(0.5):]))
        if self.long_bright is None:
            self.long_bright, self.long_fill, self.long_rms = br_short, fill, f.rms
            self.long_hf = hf_short
        else:
            # Reference = 'dry' sound. Only update quickly when there seems to be NO effect, otherwise
            # very slowly (1.5 min), so that a long effect doesn't start to look 'normal'.
            warm = 1.0 / self.n_ref if self.n_ref < 3 * fr else 0.0
            neutral_b = abs(br_short - self.long_bright) < 5.0
            neutral_f = fill < 1.4 * self.long_fill + 0.02
            ab = max(warm, 1.0 / ((20.0 if neutral_b and not self.in_buildup else 90.0) * fr))
            af = max(warm, 1.0 / ((20.0 if neutral_f else 90.0) * fr))
            self.long_bright += ab * (br_short - self.long_bright)
            # high-frequency reference: follows slowly, holds while a low-pass seems active, but gives
            # in after 12 s (a new track or section is 'normal' by then)
            holding = self.lp > 0.35 and self.lp_since is not None and (t - self.lp_since) < 12.0
            ah = 1.0 / ((90.0 if holding else 12.0) * fr)
            # during a buildup the highs rise on purpose (riser): keep them out of the reference
            hf_ref_in = min(hf_short, self.long_hf) if (self.in_buildup or t - self.bu_evidence < 6.0) else hf_short
            self.long_hf += max(warm, ah) * (hf_ref_in - self.long_hf)
            self.long_fill += af * (fill - self.long_fill)
            self.long_rms += max(warm, 1.0 / (20.0 * fr)) * (float(hr.mean()) - self.long_rms)
        if self.n_ref > 2 * self.fps / 4:
            echo_raw = clip((fill - max(0.08, 2.0 * self.long_fill)) / 0.08)
            # A low-pass removes the highs while the bass stays. If bass is added (groove starts) or
            # everything gets quieter (breakdown), it is not a filter.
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

    def _update_buildup(self, f):
        """Buildup score: riser/high-pass sweep, accelerating snare roll, kick roll; with hysteresis."""
        n = self.n
        t = f.t
        if self.frame % 4 == 0 and len(self.h_bass) >= n(4) and self.long_bass:
            hb = np.asarray(self.h_bass)
            ratio = hb[-n(2):].mean() / ((self.groove_bass or self.long_bass) + 1e-12)
            self.bass_drop = clip((0.6 - ratio) / 0.45)
            hh = np.asarray(self.h_high)[-n(6):]
            xs = np.arange(len(hh)) / self.fps
            slope = float(np.polyfit(xs, hh, 1)[0])  # dB per second
            corr = abs(float(np.corrcoef(xs, hh)[0, 1])) if float(np.std(hh)) > 1e-6 else 0.0
            # a real riser rises steadily, is audible in the highs and keeps rising
            hf_gate = clip((self.hf_share - 0.002) / 0.01)
            steady_hf = steady_up(self.h_high, n(1.5), 2, 0.8)
            rise = clip(slope / 1.0) * clip((corr - 0.5) / 0.4) * hf_gate * (1.0 if steady_hf else 0.3)
            # high-pass sweep: the sound gets 'thinner' step by step; a sudden jump (bass drops out) doesn't count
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
                # Kick keeps running: only a buildup with a kick roll (kicks faster than the beat)
                # plus a riser/snare roll. Hi-hats that just get louder don't count.
                rk = [b for b in self.beats if b > t - 2]
                # echo/delay also repeats kicks faster than the beat: that is not a roll
                roll = (len(rk) >= 4 and float(np.median(np.diff(rk))) < 0.8 * self.beat_period()
                        and (self.echo < 0.4 or accel > 0.6))
                if roll and max(accel, rise) > 0.3:   # kicks faster than the beat + snare roll/riser
                    self.roll_t = t
                    raw = 0.4 + 0.4 * max(accel, rise)
                else:
                    raw = 0.2 * min(rise, accel)
            self.dbg = (round(self.bass_drop, 2), round(rise, 2), round(accel, 2), kicks, round(raw, 2))
            if rise > 0.3 or accel > 0.4:
                self.bu_evidence = t
            self.score += 0.12 * (raw - self.score)

        # Hysteresis: buildup only after 1 s above 0.5, and only over below 0.3
        if self.in_buildup:
            if self.score < 0.3 or t - self.bu_evidence > 3.5:
                self.in_buildup = False
        elif self.score > 0.5:
            self.bu_since = self.bu_since or t
            if t - self.bu_since > 1.0:
                self.in_buildup = True
        else:
            self.bu_since = None

        # how long has the bass been gone? (breakdown / bass turned down on the EQ)
        if self.bass_drop > 0.6:
            if self.lowbass_since is None:
                self.lowbass_since = t
        elif self.bass_drop < 0.3:
            if self.lowbass_since is not None:
                self.low_ended = (t, t - self.lowbass_since)   # remember: the bass just came back
            self.lowbass_since = None

    def _update_state(self, f):
        """State (silence/normal/breakdown/buildup/drop), the gap right before the drop, and the drop itself."""
        n = self.n
        t = f.t
        drop = gap = False
        drop_cancel = False
        # A single bass hit in a breakdown (not a real drop): if the bass is gone again within ~1 s,
        # the drop is withdrawn, so it doesn't block the real drop afterwards.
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
        if f.long_silence:
            self.state = "silence"
            self.in_buildup = False
        elif t < self.drop_until and (t < self.drop_start + 3.0 or self.bass_drop < 0.6):
            self.state = "drop"
        elif t < self.drop_until:
            self.drop_until = t                     # bass gone: the drop is over (don't 'come back' later)
            self.state = "breakdown" if self.bass_drop > 0.6 else "normal"
        elif self.in_buildup:
            self.state = "buildup"
        elif self.bass_drop > 0.6:
            self.state = "breakdown"
        else:
            self.state = "normal"
        if self.state == "buildup":
            self.last_buildup = t

        # Gap right before the drop (riser stops abruptly) -> blackout
        if (self.state == "buildup" or t - self.last_buildup < 1.5) and len(self.h_rms) > n(1):
            hr = np.asarray(self.h_rms)
            if hr[-n(0.08):].mean() < 0.2 * hr.mean():
                gap = True

        f.manual = self.force_drop
        if self.force_drop:
            self.force_drop = False
            self._manual_drop(t)
            drop, gap = True, False
        elif self.state != "drop" and self.groove_bass and len(self.h_bass) > n(3) and t > 15.0:
            drop = self._detect_drop(f)
            if drop:
                gap = False
        f.drop, f.gap, f.drop_cancel = drop, gap, drop_cancel

    def _manual_drop(self, t):
        """The DJ says the drop is now. It is not withdrawn, and the last real kick counts as beat 1 (a finger
        is a little late); without a recent kick the beat and bar count stay as they are."""
        self.pending_drop = None
        self.drop_nback = 0
        recent = t - self.last_beat < 0.6 * self.beat_period()
        self.drop_anchor_t = self.last_beat if recent else None
        self._start_drop(t, "manual", 0.0)
        self.drop_undo = None

    def _detect_drop(self, f):
        """Drop: the bass comes back hard. Three ways:
          1. after a buildup (riser/filter) that just stopped
          2. after a part without bass, even if no buildup was recognised (breakdown, bass EQ'd out)
          3. after a kick roll: the first kick that is clearly heavier than the roll kicks
        Doubtful cases are confirmed 0.12 s to one beat later (pending_drop)."""
        n = self.n
        t = f.t
        gb = self.groove_bass
        hb = np.asarray(self.h_bass)
        short_b = hb[-n(0.12):].mean()
        before_b = hb[-n(3):-n(0.4)].mean()
        if self.lowbass_since is not None:
            low_len = t - self.lowbass_since
        elif t - self.low_ended[0] < 1.5:
            low_len = self.low_ended[1]               # bass just back: the length of the pause still counts
        else:
            low_len = 0.0
        kind = ""
        if (t - self.last_buildup < 8.0 and short_b > 0.7 * gb
                and short_b > 3.0 * before_b and before_b < 0.4 * gb):
            kind = "buildup"                          # bass was really gone and comes back hard
        elif (before_b < 0.3 * gb and short_b > 0.6 * gb
                and short_b > 3.0 * before_b):
            kind = "return"
        elif (self.in_buildup and t - self.roll_t < 2.5 and self.cur_kick_t is not None
                and 0.04 < t - self.cur_kick_t < 0.1 and self.cur_peak > 0.5 * gb):
            # during a kick roll: look 40-100 ms after every kick (by then the bass is measured)
            pk = list(self.kick_peaks)[-4:]
            gap_k = (self.cur_kick_t - self.prev_kick_t) if self.prev_kick_t is not None else 0.0
            per_k = self.beat_period()

            # a drop after a kick roll only on the 1 of a bar at a phrase boundary (bar 1 or 5)
            def bar_start(back):
                if not self.run_anchored or self.clock.last_fired is None:
                    return True                       # bar unknown: don't block
                if abs(self.cur_kick_t - self.clock.last_fired + back * per_k) > 0.12:
                    return False
                return ((self.clock.beat_no - back - self.phase) % 4 == 0
                        and (self.bar_pos - (1 if back and (self.clock.beat_no - self.phase) % 4 == 0 else 0)) % 4 == 0)
            if not bar_start(0) and not bar_start(1):
                pk = []
                gap_k = 0.0
            if len(pk) >= 3 and self.cur_peak > 1.6 * float(np.median(pk)):
                kind = "buildup"                      # clearly heavier kick: this is the drop
            elif gap_k > 1.5 * per_k:
                kind = "buildup"                      # pause and then a kick: this is the drop
            elif gap_k > 0.85 * per_k:
                kind = "buildup"                      # roll stopped, kicks back on the beat:
                self.drop_nback = 1                   # the previous kick was the 1
        # a drop always lands on a beat: halfway between two beats it is not a drop
        if kind and self.bpm and self.clock.period and self.clock.last_fired is not None \
                and len(self.grid_str) >= 3 and t - f.prev_last_beat < 4 * self.clock.period:
            P = self.clock.period
            near = min(abs(t - self.clock.last_fired), abs(t - (self.clock.next_t or 1e9)))
            if near > 0.12 and abs(((t - self.clock.last_fired) / P) % 1.0 - 0.5) < 0.35:
                kind = ""
        # a drop starts with a real kick (not with a stray bass sound or a sub sweep)
        if kind and t - self.last_beat > 0.15:
            kind = ""
        # no two drops shortly after each other, unless a real breakdown happened in between
        if kind and t - self.last_drop_t < 20.0 and low_len < 8.0:
            kind = ""
        # Very clear (bass was completely gone and comes back very hard): immediately.
        # Otherwise watch 0.12-0.3 s whether the bass keeps sounding (kick + bassline; a single kick
        # has already died away by then), else confirm one more beat. The clock is always set to
        # the real kick, not to the moment of confirmation.
        short_kind = kind == "return" and low_len < 4.0 and t - self.last_buildup >= 8.0
        # after a withdrawn drop (single bass hits in this breakdown): confirm first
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
            kind = ""                                 # short bass interruption: not a drop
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
                    self.pending_drop = pdp          # after single hits: watch one more beat
                elif stay > 0.6 * gb and kicks_since >= need_k and t - self.last_drop_t >= 20.0:
                    kind, low_len = pdp[1], pdp[2]
                    self.drop_anchor_t = self.last_beat
                    self.drop_nback = pdp[4] + max(1, int(round((self.last_beat - pdp[5]) / per_)))
        if not kind:
            return False
        if kind == "return" and t - self.last_buildup < 8.0:
            kind = "buildup"
        self._start_drop(t, kind, low_len)
        return True

    def _start_drop(self, t, kind, low_len):
        self.drop_undo = (self.last_drop_t, t - low_len if low_len > 0 else None)
        self.last_drop_t = t
        self.drop_kind = kind
        self.lowbass_len = low_len
        self.drop_start = t
        self.drop_until = t + max(10.0, 32 * self.beat_period())
        self.state = "drop"
        self.score = 0.0
        self.in_buildup = False
        self.last_buildup = -99.0
        self.lowbass_since = None

    def _update_bars(self, f):
        """Tick (light moment just before the beat), bar and phrase counter, section changes."""
        t, beat, drop, prev_last_beat = f.t, f.beat, f.drop, f.prev_last_beat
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
            self.bass_back = False                # only valid right on the kick itself
        if self.bpm and self.clock.period is not None and t - self.last_anchor > 0.6:
            if drop and not (f.manual and self.drop_anchor_t is None):
                self._anchor(self.drop_anchor_t if self.drop_anchor_t else t, self.drop_nback)  # first kick = beat 1
                self.drop_anchor_t = None
                self.run_anchored = True
                tick = anchored = True
                downbeat = phrase_start = self.drop_nback == 0
                self.drop_nback = 0
            elif self.bass_back:
                self._anchor(t)                       # bass back after a short interruption: immediately
                self.run_anchored = True
                tick = downbeat = anchored = True
                kick_return = True
                self.bass_back = False
            elif beat and not self.run_anchored:
                ch = self._regular_chain()
                if len(ch) >= 3:                      # only lock on to a real run of kicks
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
                # correct beat 1 if the bass is consistently loudest elsewhere
                idx = (self.clock.beat_no - self.phase) % 4
                self.bar_acc[idx] += f.fb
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
                if (not f.long_silence) and alive and self.clock.advance(t, self.lead):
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
        if kick_return:                              # not twice in quick succession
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
        f.tick, f.downbeat, f.phrase_start, f.section, f.kick_return = tick, downbeat, phrase_start, sect, kick_return

    def _event(self, f):
        t, eb, em, eh = f.t, f.eb, f.em, f.eh
        return {
            "t": t, "beat": f.beat, "tick": f.tick, "onset": f.onset, "drop": f.drop,
            "drop_cancel": f.drop_cancel, "gap": f.gap,
            "state": self.state, "score": self.score, "bpm": self.bpm, "silent": f.silent,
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
            "downbeat": f.downbeat, "phrase_start": f.phrase_start, "bar_pos": self.bar_pos,
            "beat_in_bar": (self.clock.beat_no - self.phase) % 4,
            "section": f.section, "kick_return": f.kick_return,
            "drop_kind": self.drop_kind if f.drop else "", "lowbass_len": self.lowbass_len if f.drop else 0.0,
            "manual_drop": f.manual,
            "bass_level": eb / self.groove_bass if self.groove_bass else 0.0,      # 1 = the bass of the groove
            "rms": f.rms,
            "tick_eta": (max(0.0, self.clock.next_t - self.lead - t)
                         if (self.clock.period and self.clock.next_t is not None) else None),
        }
