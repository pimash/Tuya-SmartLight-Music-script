"""What rekordbox knows about one track, worked out per beat for the light show.

`Plan` combines the beat grid, the phrases and the three-band waveform of a track:

  - level: how much low end every beat has (1 = the full groove of this track), and whether there is a kick;
  - drops: where the low end really comes back after a part without it, on the beat rekordbox gives;
  - breakdowns, and the buildup in front of every drop;
  - energy, for the LOW/MID/HIGH level of the show.

rekordbox's phrases say where a part starts, not whether the bass comes back there; the waveform says that. A cue
named "drop" or "no drop" in rekordbox overrules both.
"""
import numpy as np

from .envelope import FPS

NORMAL, BREAKDOWN, BUILDUP = 0, 1, 2
LOW = 0.5                                # below this part of the full groove a beat counts as 'without bass'


def _smooth(x, n):
    """Mean over n beats around every beat."""
    pad = np.pad(np.asarray(x, float), (n // 2, n - 1 - n // 2), mode="edge")
    return np.convolve(pad, np.ones(n) / n, "valid")


def _beat_values(times, wave):
    """Per beat: rms of the low band, size of the kick (rise right on the beat), mean of mid + high, loudest point."""
    n = len(times)
    edges = np.clip(np.append(np.round(times * FPS), round((2 * times[-1] - times[-2]) * FPS)), 0,
                    len(wave)).astype(int)
    low, kick, high, peak = (np.zeros(n) for _ in range(4))
    w = wave.astype(np.float32)
    for b in range(n):
        i, j = edges[b], edges[b + 1]
        if j - i < 12:
            continue
        seg = w[i:j]
        low[b] = np.sqrt(np.mean(seg[:, 0] ** 2))
        high[b] = np.mean(seg[:, 1:])
        peak[b] = np.max(seg[:-3])                 # the last points already show some of the next beat
        before = w[max(0, i - 6):max(1, i), 0]
        kick[b] = max(0.0, float(np.max(w[max(0, i - 1):i + 8, 0]) - np.min(before)))
    return low, kick, high, peak


class Plan:
    def __init__(self, times, bib, bpm, phrases=None, wave=None, cues=(), key=None):
        self.times, self.bib, self.bpm = np.asarray(times, float), np.asarray(bib), np.asarray(bpm, float)
        self.key = key
        n = self.n = len(self.times)
        self.mood, rows, self.end = phrases or (0, [], n)
        self.phrases = [(b, name, fill) for b, name, fill in rows if b < n]
        self.names = np.full(n, -1)               # index into self.phrases per beat
        for i, (b, _, _) in enumerate(self.phrases):
            self.names[b:] = i
        self.starts = np.zeros(n, bool)
        for b, _, _ in self.phrases:
            self.starts[b] = True
        self.level, self.kick, self.quiet = np.ones(n), np.ones(n, bool), np.zeros(n, bool)
        self.energy = np.full(n, 0.55)
        self.drops, self.returns = {}, set()       # beat -> beats without bass before it; beats where it just returns
        self.state = np.zeros(n, np.int8)
        self.build = np.zeros(n)                   # 0..1 through the buildup
        self.has_wave = wave is not None and n >= 32
        if self.has_wave:
            self._levels(wave)
            self._find_drops()
        self._apply_cues(cues)
        self._sections()

    # ------------------------------------------------------------------ from the waveform
    def _levels(self, wave):
        low, kick, high, peak = _beat_values(self.times, wave)
        ref = max(float(np.percentile(low, 75)), 1.0)
        self.level = np.clip(low / ref, 0.0, 1.5)
        kref = float(np.percentile(kick, 80))
        self.kick = kick > max(0.45 * kref, 8.0)
        self.kicks = _smooth(self.kick, 8)
        self.quiet = peak < 0.25 * float(np.percentile(peak, 75))
        hi = np.clip(high / max(float(np.percentile(high, 85)), 1.0), 0.0, 1.0)
        full = np.clip(self.level, 0.0, 1.0)
        self.energy = np.clip(0.05 + 0.25 * self.kicks + 0.35 * _smooth(full, 8) ** 2 + 0.15 * _smooth(hi, 8), 0, 1)

    def _before(self, b, after, part=0.72):
        """The part without the full bass right before beat b, counted in whole bars:
        (its length in beats, its mean level, the level before that part). A fill in the last bar and one stray
        bar per 8 don't end it."""
        bars = [float(np.mean(self.level[i - 4:i])) for i in range(b, 3, -4)]     # newest first
        low = [v < part * after for v in bars]
        k = 1 if len(low) > 1 and not low[0] and low[1] and bars[0] < 0.9 * after else 0
        count, stray = 0, 0
        for i in range(k, len(bars)):
            if low[i]:
                count = i + 1
            else:
                stray += 1
                if stray > (i - k) // 8 or i == k:
                    break
        if not count:
            return 0, after, after
        earlier = bars[count:count + 2]
        return 4 * count, float(np.mean(bars[:min(count, 4)])), float(np.mean(earlier)) if earlier else 0.0

    def _find_drops(self):
        found = []
        for b in np.flatnonzero(self.bib == 0):
            if b < 4 or b + 8 > self.n:
                continue
            after = float(np.median(self.level[b:b + 8]))
            if after < 0.55 or np.mean(self.kick[b:b + 8]) < 0.6 or self.level[b] < 0.6 * after:
                continue
            i = self.names[b]
            chorus = (i > 0 and self.starts[b] and self.phrases[i][1] == "Chorus"
                      and self.phrases[i - 1][1] != "Chorus")
            length, before, earlier = self._before(b, after, 0.78 if chorus else 0.72)
            step = after - before
            if not length or step < 0.25:
                continue
            no_kick = float(np.mean(self.kick[b - 4:b])) <= 0.5 or float(np.mean(self.kick[max(0, b - 8):b])) <= 0.5
            if no_kick:             # a pause of two bars only counts when more comes back than there was before
                drop = after >= 0.7 and step >= 0.3 and (length >= 12 or (length >= 8 and (
                    chorus or after - earlier >= 0.12)))
            else:                   # the kick kept running: only where rekordbox starts a chorus too
                drop = chorus and after > 0.8 and length >= (16 if step >= 0.3 else 32)
            if drop:
                found.append((step + (0.3 if no_kick else 0.0) + (0.1 if self.starts[b] else 0.0), int(b), length))
            elif no_kick and before < LOW and length >= 8 and np.mean(self.level[b:b + 16]) >= 0.55:
                self.returns.add(int(b))
        for _, b, length in sorted(found, reverse=True):
            if all(abs(b - d) >= 40 for d in self.drops):
                self.drops[b] = length
            else:
                self.returns.add(b)                # a smaller step close to a real drop

    def _apply_cues(self, cues):
        for seconds, name in cues:
            name = " ".join(name.lower().split())
            if name not in ("drop", "no drop"):
                continue
            b = int(np.argmin(np.abs(self.times - seconds)))
            for d in [d for d in self.drops if abs(d - b) < 16]:
                del self.drops[d]
            if name == "drop":
                after = float(np.median(self.level[b:b + 8]))
                self.drops[b] = max(8, self._before(b, after)[0]) if b else 0
        # just before and after a drop everything belongs to that drop
        self.returns = {b for b in self.returns if not any(-24 < b - d < 8 for d in self.drops)}

    def _sections(self):
        if self.has_wave:
            quiet = _smooth(self.level < LOW, 8) > 0.6
            self.state[quiet & (self.kicks < 0.5)] = BREAKDOWN
        bounds = [b for b, _, _ in self.phrases]
        for d, length in self.drops.items():
            since = [d - b for b in bounds if 8 <= d - b <= 32]
            size = min(length, max(since) if since else 16)
            self.state[max(0, d - length):d] = BREAKDOWN
            if size >= 4:
                self.state[d - size:d] = BUILDUP
                self.build[d - size:d] = np.arange(size) / size
            self.state[d:d + 8] = NORMAL

    # ------------------------------------------------------------------ questions
    def beat_at(self, pos):
        """(number of the last beat at this position in s, part of the way to the next beat)."""
        b = int(np.searchsorted(self.times, pos, side="right")) - 1
        if b < 0 or b >= self.n - 1:
            return b, 0.0
        return b, float((pos - self.times[b]) / (self.times[b + 1] - self.times[b]))

    def phrase_name(self, b):
        i = self.names[b] if 0 <= b < self.n else -1
        return self.phrases[i][1] if i >= 0 else ""

    def to_boundary(self, b):
        """Beats from beat b to the next start of a phrase or drop (0 when b is one), or None."""
        marks = [x for x, _, _ in self.phrases if x >= b] + [d for d in self.drops if d >= b]
        return min(marks) - b if marks else None

    def next_drop(self, b):
        later = [d for d in self.drops if d > b]
        return min(later) if later else None
