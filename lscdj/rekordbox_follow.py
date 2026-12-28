"""Recognises which rekordbox track is playing, and where in the track, from the sound alone.

rekordbox has no official way to tell another program what is playing on the decks. But it stores a waveform of
every analyzed track (three bands, 150 points per second), and this program hears the mix. So:

  1. the same three bands are computed live from the sound (`LiveWave`);
  2. the last 16 beats are compared with every position of every track in the collection (`Index.search`).
     This is done per beat, so the tempo fader, key lock and EQ don't matter. The best few are checked over
     the last 32 beats. rekordbox's history helps: a track that was just started needs less proof;
  3. a track that fits is followed (`Deck`): twice a second its position is measured again, to a few
     milliseconds. Jumps (hot cues, loops) and wrong guesses are noticed and corrected.

During a mix two tracks can be followed at the same time; `Follower.lead` is the one that is heard best.
"""
import math

import numpy as np

from .envelope import FPS, LiveWave, cumulative, fft_size, log_wave, loud, pool, tempo
from .util import clip

RES = 4                                  # points per beat in the index
QUERY = 16                               # beats that are compared with the whole collection
PHASES = 8                               # places within a beat where the live sound can be cut


def beat_features(wave, times):
    """RES values per beat and band for a track: (beats x RES, 3). Follows the beat grid, also when it bends."""
    n = len(times)
    t = np.append(times, 2 * times[-1] - times[-2])
    edges = np.interp(np.arange(n * RES + 1) / RES, np.arange(n + 1), t) * FPS
    return pool(cumulative(log_wave(wave, loud(wave))), edges)


def match(query, feats):
    """How well the query fits at every position of feats: correlation per band, averaged (-1..1).
    Bands in which the query hardly moves count less."""
    q = query - query.mean(axis=0)
    size = np.sqrt((q * q).sum(axis=0))
    weight = np.clip(size / math.sqrt(len(q)) / 0.15, 0.05, 1.0)
    n, m = len(feats), len(q)
    if n < m:
        return np.zeros(0, np.float32)
    nf = fft_size(n + m)
    spec = np.fft.rfft(feats, nf, axis=0) * np.conj(np.fft.rfft(q, nf, axis=0))
    cc = np.fft.irfft(spec, nf, axis=0)[:n - m + 1]
    c1 = np.concatenate([np.zeros((1, 3)), np.cumsum(feats, axis=0, dtype=np.float64)])
    c2 = np.concatenate([np.zeros((1, 3)), np.cumsum(feats * feats, axis=0, dtype=np.float64)])
    var = c2[m:] - c2[:-m] - (c1[m:] - c1[:-m]) ** 2 / m
    r = cc / (size + 1e-6) / np.sqrt(np.maximum(var, 0.01 * m))
    return (r @ (weight / weight.sum())).astype(np.float32)


class Index:
    """The whole collection, ready to search. Per track: RES values per beat and band, stored as bytes."""
    SCALE = 80.0                                 # log1p(15 x 1.5) = 3.2 fits in a byte

    def __init__(self, ids, bpms, feats):
        self.ids = list(ids)
        self.number = {t: i for i, t in enumerate(self.ids)}
        self.bpms = np.asarray(bpms, float)
        self.sizes = np.array([len(f) for f in feats], np.int64)
        self.offsets = np.concatenate([[0], np.cumsum(self.sizes)]).astype(np.int64)
        self.data = np.concatenate(feats) if len(feats) else np.zeros((0, 3), np.uint8)
        self.scale = None

    @classmethod
    def pack(cls, feats):
        return np.clip(np.round(feats * cls.SCALE), 0, 255).astype(np.uint8)

    def feats(self, i):
        return self.data[self.offsets[i]:self.offsets[i + 1]].astype(np.float32) / self.SCALE

    def _scale(self):
        """1 / size of every window of QUERY beats, per band and per beat where it starts (made once: 0.3 s)."""
        if self.scale is None:
            length = QUERY * RES
            self.scale = np.ones((3, len(self.data) // RES), np.float32)
            for first in range(0, len(self.data) // RES, 60000):      # little memory at a time
                rows = self.data[first * RES:(first + 60000 + QUERY) * RES].astype(np.float32) / self.SCALE
                sums = [np.cumsum(sum(v[i::RES] for i in range(RES)), axis=0, dtype=np.float64)
                        for v in (rows, rows * rows)]
                c1, c2 = (np.concatenate([np.zeros((1, 3)), c]) for c in sums)
                var = c2[QUERY:] - c2[:-QUERY] - (c1[QUERY:] - c1[:-QUERY]) ** 2 / length
                made = 1.0 / np.sqrt(np.maximum(var, 0.01 * length))
                self.scale[:, first:first + len(made)] = made.T
        return self.scale

    def search(self, live, bpm, spread=0.17, limit=8, only=None, beat=None):
        """The tracks that fit best with the last QUERY beats of the live sound, played at this tempo.
        Only tracks whose tempo can be brought to `bpm` with the tempo fader. Returns the best `limit` tracks as
        [(fit, track number, beat in the track that is playing now)].

        only = search just these track numbers. beat = where the live sound is within a beat (0-1) when that is
        known, because the track that is coming in runs in time with the one that is playing.

        The index is searched at whole beats, with the live sound cut at PHASES places within the beat. That is
        one matrix product per band: about 0.2 s for 2000 tracks, a bit less when `beat` is known."""
        length = QUERY * RES
        use = (np.abs(self.bpms / bpm - 1.0) < spread) & (self.sizes >= length + RES)
        if only is not None:
            use &= np.isin(np.arange(len(use)), only)
        use = np.flatnonzero(use)
        shifts = [i / PHASES for i in range(PHASES)] if beat is None else [(beat + d) % 1.0 for d in (-0.08, 0.0, 0.08)]
        queries = [live.beats(QUERY, bpm, s, RES) for s in shifts]
        if any(q is None for q in queries) or not len(use):
            return []
        q = np.stack(queries)                                         # shifts x points x bands
        q = q - q.mean(axis=1, keepdims=True)
        size = np.sqrt((q * q).sum(axis=1))                           # shifts x bands
        weight = np.clip(size / math.sqrt(length) / 0.15, 0.05, 1.0)
        q *= (weight / weight.sum(axis=1, keepdims=True) / (size + 1e-6))[:, None, :] / self.SCALE
        q = [np.ascontiguousarray(q[:, :, band].T, np.float32) for band in range(3)]      # points x shifts
        norm = self._scale()
        found = []
        ends = np.cumsum(self.sizes[use])
        for part in np.split(use, np.flatnonzero(np.diff(ends // 250000)) + 1):           # little memory at a time
            data = np.concatenate([self.data[self.offsets[k]:self.offsets[k + 1]] for k in part])
            data = np.ascontiguousarray(data.T, np.float32)           # bands x points
            scale = np.concatenate([norm[:, self.offsets[k] // RES:self.offsets[k + 1] // RES] for k in part], axis=1)
            beats = data.shape[1] // RES
            fit = np.zeros((beats, len(shifts)), np.float32)          # row = beat where the query starts
            for first in range(QUERY):
                rows = (beats - first) // QUERY
                at = first * RES
                total = 0.0
                for band in range(3):
                    dots = data[band, at:at + rows * length].reshape(rows, length) @ q[band]
                    total = total + dots * scale[band, first::QUERY][:rows, None]
                fit[first:first + rows * QUERY:QUERY] = total
            top = fit.max(axis=1)
            starts = np.concatenate([[0], np.cumsum(self.sizes[part]) // RES])
            top[(starts[1:, None] - np.arange(1, QUERY)).ravel()] = -1.0        # never across the end of a track
            best = np.maximum.reduceat(top, starts[:-1])
            for i in np.argsort(best)[::-1][:limit]:
                b = int(starts[i] + top[starts[i]:starts[i + 1]].argmax())
                found.append((float(top[b]), int(part[i]), float(b - starts[i]) + QUERY + shifts[int(fit[b].argmax())]))
        return sorted((f for f in found if f[0] > 0), reverse=True)[:limit]


class Deck:
    """One track that is being followed: position in the track = pos + rate x (time - t)."""
    WINDOW = 6.0                                 # s of sound used to measure the position
    REACH = 0.2                                  # s: how far off the expected position is looked

    def __init__(self, track, wave, times, bpm, t, pos, rate, score):
        self.track = track                       # id in rekordbox
        self.times = times
        self.bpm = bpm
        self.t, self.pos, self.rate = t, pos, rate
        self.started = t
        self.score = score                       # how well it fits (all bands), smoothed
        self.low = score                         # the same for the low band: who has the bass?
        self.good_t = t
        self.lg = log_wave(wave, loud(wave))
        self.feats = beat_features(wave, times)
        self.points = []                         # (time, measured position) for the speed
        self.jump = None

    def at(self, t):
        return self.pos + self.rate * (t - self.t)

    def beat(self, t):
        """Position in beats (with a fraction)."""
        return float(np.interp(self.at(t), self.times, np.arange(len(self.times))))

    def _measure(self, live, ref):
        """(difference with the expected position in s, fit, fit of the low band) over the last seconds."""
        n = int(self.WINDOW * FPS)
        if len(live.points) < n:
            return None
        q = log_wave(live.points[-n:], ref)
        reach = int(self.REACH * FPS)
        t0 = (live.end - n) / FPS
        at = self.at(t0 + np.arange(-reach, n + reach) / FPS) * FPS
        if at[-1] < 0 or at[0] > len(self.lg):
            return None
        grid = np.arange(len(self.lg))
        s = np.stack([np.interp(at, grid, self.lg[:, j], left=0.0, right=0.0) for j in range(3)], axis=1)
        q = q - q.mean(axis=0)
        size = np.sqrt((q * q).sum(axis=0)) + 1e-6
        weight = np.clip(size / math.sqrt(n) / 0.15, 0.05, 1.0)
        r = np.zeros((2 * reach + 1, 3))
        c1 = np.concatenate([np.zeros((1, 3)), np.cumsum(s, axis=0, dtype=np.float64)])
        c2 = np.concatenate([np.zeros((1, 3)), np.cumsum(s * s, axis=0, dtype=np.float64)])
        var = c2[n:] - c2[:-n] - (c1[n:] - c1[:-n]) ** 2 / n
        for j in range(3):
            r[:, j] = np.correlate(s[:, j], q[:, j], "valid") / size[j]
        r /= np.sqrt(np.maximum(var, 0.01 * n))
        total = r @ (weight / weight.sum())
        k = int(total.argmax())
        off = float(k)
        if 0 < k < len(total) - 1:
            a, b, c = total[k - 1:k + 2]
            if a - 2 * b + c < 0:
                off += float(clip(0.5 * (a - c) / (a - 2 * b + c), -0.5, 0.5))
        return (off - reach) / FPS * self.rate, float(total[k]), float(r[k, 0]) if weight[0] > 0.3 else None

    def update(self, live, ref):
        now = live.seconds
        m = self._measure(live, ref)
        if m is None:
            self.score += 0.3 * (0.0 - self.score)
            return
        err, fit, low = m
        self.score += 0.4 * (fit - self.score)
        self.low += 0.4 * ((low if low is not None else fit) - self.low)
        if fit < 0.45:
            return
        self.good_t = now
        # the measurement is the average over the window: it belongs to the middle of it
        pos = self.at(now) + err
        self.points = [p for p in self.points if now - p[0] < 10.0] + [(now, pos)]
        gain = 1.0 if len(self.points) == 1 else 0.35 if abs(err) < 0.03 else 0.7
        self.pos, self.t = self.at(now) + gain * err, now
        if len(self.points) >= 6:
            tt, pp = np.array(self.points).T
            slope = float(np.polyfit(tt - tt[-1], pp, 1)[0])
            if abs(slope / self.rate - 1.0) < 0.05:
                self.rate += 0.3 * (slope - self.rate)

    def check_position(self, live):
        """Is another place in the same track a clearly better fit? (loop, hot cue, or a wrong first guess in
        a track that repeats itself). It has to say so twice in a row before the position changes."""
        now = live.seconds
        bpm = self.bpm * self.rate
        here = self.beat(now)
        found = None
        for beats, margin in ((QUERY, 0.08), (3 * QUERY, 0.06)):
            q = live.beats(beats, bpm)
            start = here - beats
            if q is None or len(self.feats) < len(q) or start < -1:
                break                            # the track has not played long enough to compare this much
            r = match(q, self.feats)
            lo = int(clip(round(start * RES) - 1, 0, len(r) - 1))
            mine = float(r[lo:lo + 3].max())
            p = int(r.argmax())
            if abs(p / RES - start) > 0.6 and r[p] > max(0.72, mine + margin):
                found = (p / RES + beats - here, float(r[p]))         # beats to jump
                break
        if found is None:
            self.jump = None
            return False
        if self.jump is None or abs(self.jump - found[0]) > 0.6:
            self.jump = found[0]
            return False
        self.jump = None
        whole = round(found[0])                  # a DJ jumps whole beats: keep the exact place within the beat
        to = here + (whole if whole and abs(found[0] - whole) < 0.2 else found[0])
        self.pos = float(np.interp(to, np.arange(len(self.times)), self.times))
        self.t, self.points, self.good_t = now, [], now
        self.score = max(self.score, found[1] - 0.1)
        return True


class Follower:
    """Puts it together: `feed` the sound, call `work` a few times per second, read `lead`.

    load(track id) must return (waveform, beat times, bpm) or None.
    """
    ACCEPT = 0.80                                # fit from which a track is believed at once ...
    MARGIN = 0.06                                # ... if no other track comes this close
    MAYBE = 0.66                                 # fit that has to be confirmed by two later searches
    KEEP = 0.5
    HINT = 0.12                                  # head start of a track that rekordbox's history points at

    def __init__(self, sr, index, load):
        self.live = LiveWave(sr)
        self.index = index
        self.load = load
        self.decks = []
        self.lead = None
        self.hints = {}                          # track id -> until when rekordbox's history points at it
        self.maybe = {}                          # track id -> (time, beat) of an uncertain match
        self.next_search = 8.0
        self.next_check = 0.0
        self.changes = []                        # (time, text) for the log

    def feed(self, x):
        self.live.feed(x)

    def hint(self, track):
        """rekordbox says that this track was just started: a smaller fit is enough now."""
        self.hints[track] = self.live.seconds + 180.0
        self.next_search = min(self.next_search, self.live.seconds + 1.0)

    def work(self):
        now = self.live.seconds
        if now < 6.0:
            return
        ref = loud(self.live.last(30))
        silent = float(self.live.last(2).max()) < 0.02
        for d in self.decks:
            d.update(self.live, ref)
        if now >= self.next_check and not silent:
            self.next_check = now + 1.0
            for d in self.decks:
                if now - d.started > 4.0 and d.check_position(self.live):
                    self.changes.append((now, f"jump in {d.track}"))
        for d in list(self.decks):
            if now - d.good_t > 12.0 or d.at(now) > d.times[-1] + 5.0:
                self.decks.remove(d)
                self.changes.append((now, f"lost {d.track}"))
        if now >= self.next_search and not silent:
            sure = self.lead is not None and self.lead.score > 0.75
            self.next_search = now + (5.0 if sure else 1.5)
            self.search(now)
        self._choose()

    def search(self, now):
        """Which track is this? First the ones rekordbox's history points at, then the whole collection."""
        lead = self.lead
        if lead is not None and lead.score > 0.75:                    # the next track runs in time with this one
            tempos, beat = [lead.bpm * lead.rate], lead.beat(now) % 1.0
        else:
            tempos, beat = tempo(self.live.last(14)), None
        playing = {d.track for d in self.decks}
        hinted = [self.index.number[t] for t, until in self.hints.items()
                  if until > now and t in self.index.number and t not in playing]
        if not (hinted and self._search(now, tempos, beat, hinted)):
            self._search(now, tempos, beat, None)

    def _search(self, now, tempos, beat, only):
        """True when a new track was found."""
        for bpm in tempos:
            hits = []
            for raw, k, here in self.index.search(self.live, bpm, only=only, beat=beat):    # here = beat playing now
                hint = self.HINT if self.hints.get(self.index.ids[k], -1.0) > now else 0.0
                hits.append((self._longer(raw, k, here, bpm) + hint, raw, k, here))
            if not hits:
                continue
            hits.sort(reverse=True)
            total, raw, k, here = hits[0]
            track = self.index.ids[k]
            if any(d.track == track for d in self.decks):
                return False
            # a copy of the track (twice in the collection) fits just as well at the same beat: that is no doubt
            others = [h[0] for h in hits[1:] if abs(h[3] - here) > 0.5]
            clear = total - max(others, default=0.0) >= self.MARGIN
            sure = total >= self.ACCEPT and clear
            if not sure and (total >= self.ACCEPT or total >= self.MAYBE and clear):
                before = self.maybe.get(track)
                self.maybe = {t: v for t, v in self.maybe.items() if now - v[0] < 12.0}
                # the same track again, and it moved on by exactly the time that passed
                again = before is not None and now - before[0] > 1.0 and \
                    abs(here - before[1] - (now - before[0]) * bpm / 60.0) < 0.6
                times = before[2] + 1 if again else 1
                self.maybe[track] = (now, here, times)
                sure = times >= 3
            if sure and self._start(track, k, here, bpm, raw, now):
                return True
            if total >= self.ACCEPT:
                return False                                          # the tempo is right, the track not sure yet
        return False

    def _longer(self, fit, k, here, bpm):
        """The fit over the last 2 x QUERY beats, averaged with the fit over QUERY beats."""
        first = math.floor(here) - 2 * QUERY
        query = self.live.beats(2 * QUERY, bpm, here - math.floor(here), RES)
        if query is None:
            return fit
        feats = self.index.feats(k)[max(0, first) * RES:(first + 2 * QUERY) * RES]
        return 0.5 * (fit + (float(match(query, feats)[0]) if len(feats) == len(query) else 0.0))

    def _start(self, track, k, here, bpm, score, now):
        data = self.load(track)
        if data is None:
            return False
        wave, times, _ = data
        local = float(self.index.bpms[k])
        pos = float(np.interp(here, np.arange(len(times)), times))
        b = int(clip(here, 0, len(times) - 2))
        if times[b + 1] > times[b]:
            local = 60.0 / float(times[b + 1] - times[b])
        local = float(self.index.bpms[k]) if abs(local / self.index.bpms[k] - 1.0) < 0.02 else local
        deck = Deck(track, wave, times, local, now, pos, bpm / local, score)
        deck.update(self.live, loud(self.live.last(30)))
        if deck.score < self.KEEP:
            return False
        self.decks.append(deck)
        self.changes.append((now, f"found {track}"))
        if len(self.decks) > 3:
            self.decks.remove(min(self.decks, key=lambda d: d.score))
        return True

    def _choose(self):
        """The deck that is heard best is in the lead; a small difference doesn't change it."""
        def weight(d):
            return 0.5 * d.score + 0.5 * d.low + (0.08 if d is self.lead else 0.0)
        good = [d for d in self.decks if d.score > self.KEEP]
        best = max(good, key=weight, default=None)
        if best is not self.lead:
            self.lead = best
            if best is not None:
                self.changes.append((self.live.seconds, f"lead {best.track}"))
