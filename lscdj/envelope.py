"""The envelope of the sound in three bands, 150 points per second: low (kick and bass), mid and high.

These are the bands and the rate of the waveforms that rekordbox stores, so live sound can be compared with them
(rekordbox_follow.py). The tempo can be read from the envelope too (`tempo`), at any volume.
"""
import math

import numpy as np

FPS = 150.0                              # points per second, exactly as in rekordbox's waveforms


def log_wave(wave, ref):
    """Loudness as we hear it (logarithmic); ref = the loud level per band."""
    return np.log1p(15.0 * np.asarray(wave, np.float32) / np.maximum(ref, 1e-6)).astype(np.float32)


def loud(wave):
    return np.percentile(wave, 95, axis=0).astype(np.float32) + 1e-6


def pool(cum, edges):
    """Mean of a signal between consecutive edges (in points); cum = cumulative sum with a leading 0."""
    edges = np.clip(edges, 0, len(cum) - 1)
    i = np.minimum(edges.astype(np.int64), len(cum) - 2)
    v = cum[i] + (cum[i + 1] - cum[i]) * (edges - i)[:, None]
    return (np.diff(v, axis=0) / np.maximum(np.diff(edges), 1e-3)[:, None]).astype(np.float32)


def cumulative(wave):
    return np.concatenate([np.zeros((1, wave.shape[1])), np.cumsum(wave, axis=0, dtype=np.float64)])


def fft_size(n):
    return 1 << int(math.ceil(math.log2(max(2, n))))


class LiveWave:
    """The three bands of the live sound at 150 points per second, for the last `keep` seconds."""

    def __init__(self, sr, keep=60.0):
        self.sr = sr
        self.keep = int(keep * FPS)
        self.nfft = 1024 if sr < 60000 else 2048
        self.win = np.hanning(self.nfft).astype(np.float32)
        f = np.fft.rfftfreq(self.nfft, 1.0 / sr)
        self.bands = [f < 200, (f >= 200) & (f < 2000), (f >= 2000) & (f < 16000)]
        self.audio = np.zeros(self.nfft, np.float32)
        self.audio_from = -self.nfft             # sample number of audio[0]
        self.points = np.zeros((0, 3), np.float32)
        self.first = 0                           # number of points[0]; point k is the sound around k / FPS

    @property
    def end(self):
        return self.first + len(self.points)

    @property
    def seconds(self):
        return self.end / FPS

    def feed(self, x):
        self.audio = np.concatenate([self.audio, np.asarray(x, np.float32)])
        half = self.nfft // 2
        last = int((self.audio_from + len(self.audio) - half) * FPS / self.sr)
        k = np.arange(self.end, last)
        if len(k):
            start = np.round(k * self.sr / FPS).astype(np.int64) - half - self.audio_from
            frames = self.audio[start[:, None] + np.arange(self.nfft)] * self.win
            power = np.abs(np.fft.rfft(frames, axis=1)) ** 2
            new = np.stack([np.sqrt(power[:, b].sum(axis=1)) for b in self.bands], axis=1).astype(np.float32)
            self.points = np.concatenate([self.points, new])
            if len(self.points) > self.keep + 300:
                cut = len(self.points) - self.keep
                self.points = self.points[cut:]
                self.first += cut
            drop = max(0, int(round(last * self.sr / FPS)) - half - self.audio_from - 8)
            self.audio = self.audio[drop:]
            self.audio_from += drop

    def last(self, seconds):
        return self.points[-int(seconds * FPS):]

    def beats(self, count, bpm, shift=0.0, res=4):
        """The last `count` beats at this tempo as (count x res, 3), or None. shift = beats further back."""
        step = 60.0 * FPS / bpm / res
        end = len(self.points) - shift * step * res
        edges = end - step * np.arange(count * res, -1, -1)
        if edges[0] < 0:
            return None
        part = self.points[int(edges[0]):]
        return pool(cumulative(log_wave(part, loud(self.last(30)))), edges - int(edges[0]))


def tempo(points, low=70.0, high=180.0, count=3):
    """The most likely tempos of the last seconds, best first (half and double tempo can be among them)."""
    lg = log_wave(points, loud(points))
    on = np.maximum(0.0, np.diff(lg, axis=0)) @ np.array([1.0, 0.5, 0.5], np.float32)
    on = on - on.mean()
    n = len(on)
    if n < 6 * FPS or not np.any(on):
        return []
    nf = fft_size(2 * n)
    spec = np.fft.rfft(on, nf)
    ac = np.fft.irfft(spec * np.conj(spec), nf)[:n] / np.arange(n, 0, -1)
    grid = np.arange(low, high, 0.05)
    score = np.zeros(len(grid))
    for m in (1, 2, 4, 8, 12, 16):
        lag = m * 60.0 * FPS / grid
        ok = lag < 0.75 * n
        score += np.where(ok, np.interp(lag, np.arange(n), ac), 0.0)
    out = []
    while len(out) < count and score.max() > 0:
        k = int(score.argmax())
        out.append(float(grid[k]))
        score[np.abs(grid / grid[k] - 1.0) < 0.03] = -1.0
    return out
