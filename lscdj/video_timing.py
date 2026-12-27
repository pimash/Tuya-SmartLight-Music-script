"""Setting the timing from a short video of the lamps, made with a phone during the timing test.

How it works:
  1. While a show runs, ShowMemory keeps the last minutes of sound the program heard, and when every beat was.
  2. The sound in the video is the same music. Finding that piece back (find_sound) puts the video on the clock
     of the show, to within a few milliseconds, whatever the clock of the phone says.
  3. The brightness in the video shows when the lamps really lit up (find_flashes), and the remembered sound
     when the kicks really were (kick_offset). The difference is what the timing has to be.

The time a phone needs to make a picture is not known exactly, so the result is right to about 20 ms.
"""
import os
import re
import subprocess
import tempfile
import threading
from collections import deque

import numpy as np

from .audio import ffmpeg_exe
from .runtime import log
from .show import ATTACK_COMP

MAX_VIDEO_BYTES = 700 * 1024 * 1024
MAX_VIDEO_S = 40.0              # more of the video is not used
MIN_VIDEO_S = 5.0
GRID_W, GRID_H = 32, 18         # the picture is scaled down to this many squares
EXPOSURE = 0.008                # s: a picture is stamped when it starts, but shows the light of a little later
MIN_DELAY = 0.02                # s: no wifi lamp reacts faster
MIN_FLASHES = 6
MIN_LIKENESS = 0.05             # of the sound: the right place gives 0.1 to 0.3, other music about 0.02
MAX_LATENCY = 0.425


class VideoError(Exception):
    """The timing can't be measured with this video; the text says what to do."""


# --------------------------------------------------------------------------
# what the show heard and did
# --------------------------------------------------------------------------
class ShowMemory:
    """The last minutes of a show: the sound (mono, about 11 kHz) and the beats the light was sent for."""
    SECONDS = 600

    def __init__(self, sr, block):
        self.factor = 1
        while sr / (self.factor * 2) >= 11000 and block % (self.factor * 2) == 0:
            self.factor *= 2
        self.sr = sr / self.factor
        self.ring = np.zeros(int(self.SECONDS * self.sr), np.int16)
        self.total = 0                      # samples ever written
        self.beats = deque(maxlen=4000)     # (time of the beat, time the light was sent, in the timing test?)
        self.lock = threading.Lock()

    def add(self, block, ev, engine):
        """Called by the engine for every block of sound, after the analysis of it."""
        x = block[:len(block) // self.factor * self.factor].reshape(-1, self.factor).mean(axis=1)
        x = (np.clip(x, -1.0, 1.0) * 32767.0).astype(np.int16)
        clock = engine.an.clock
        with self.lock:
            i = self.total % len(self.ring)
            k = min(len(x), len(self.ring) - i)
            self.ring[i:i + k] = x[:k]
            self.ring[:len(x) - k] = x[k:]
            self.total += len(x)
            if ev and ev["tick"] and clock.period and (engine.rbx_on or clock.last_fired is not None):
                now = self.total / self.sr
                beat = now + engine.an.lead if engine.rbx_on else clock.last_fired      # rekordbox has its own clock
                sent = beat - min(engine.an.lead, 0.85 * clock.period)
                if self.beats and beat - self.beats[-1][0] < 0.5 * clock.period:
                    self.beats.pop()        # the same beat again, now at the right place
                self.beats.append((beat, sent, bool(engine.show.calib)))

    def sound(self):
        """(time of the first sample, samples as float32) of everything that is remembered."""
        with self.lock:
            n = min(self.total, len(self.ring))
            i = self.total % len(self.ring)
            x = self.ring[:n].copy() if self.total <= len(self.ring) else np.concatenate([self.ring[i:], self.ring[:i]])
            t0 = (self.total - n) / self.sr
        return t0, x.astype(np.float32) / 32768.0

    def beats_between(self, a, b):
        with self.lock:
            return [r for r in self.beats if a <= r[0] <= b]


# --------------------------------------------------------------------------
# reading the video
# --------------------------------------------------------------------------
def _run_ffmpeg(args, timeout):
    flags = 0
    if os.name == "nt":                     # no extra window, and the show keeps the right of way
        flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    p = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=timeout, creationflags=flags)
    return p.returncode, p.stdout, p.stderr.decode("utf-8", "replace")


def read_video(path, sr):
    """(frame times in s, brightness per square as float32 [frames, squares], sound as float32 at sr)."""
    exe = ffmpeg_exe()
    if not exe:
        raise VideoError("Reading videos needs the package imageio-ffmpeg. Start LSC DJ Sync again while this PC is "
                         "online: it installs what is missing.")
    with tempfile.TemporaryDirectory(prefix="lscdj-") as tmp:
        raw = os.path.join(tmp, "sound.raw")
        # Picture and sound in one run: ffmpeg starts the clock at the first of the streams it uses, so two runs
        # could each start at a different moment.
        for keep_times in (["-fps_mode", "passthrough"], ["-vsync", "passthrough"]):      # new and old ffmpeg
            args = [exe, "-hide_banner", "-nostdin", "-nostats", "-loglevel", "info", "-threads", "2", "-i", path,
                    "-map", "0:v:0", "-t", str(MAX_VIDEO_S), "-vf",
                    f"scale={GRID_W}:{GRID_H}:flags=area,format=gray,showinfo", *keep_times, "-f", "rawvideo", "pipe:1",
                    "-map", "0:a:0", "-t", str(MAX_VIDEO_S), "-af", "aresample=async=1:first_pts=0", "-ac", "1",
                    "-ar", str(int(round(sr))), "-f", "s16le", raw]
            try:
                code, out, err = _run_ffmpeg(args, 180)
            except subprocess.TimeoutExpired:
                raise VideoError("Reading the video took too long. Film about 10 seconds.") from None
            except OSError as e:
                raise VideoError(f"ffmpeg could not be started ({e}).") from None
            if code == 0 or "fps_mode" not in err:
                break
        if "0:a:0" in err and "matches no streams" in err:
            raise VideoError("This video has no sound. Film again with the sound on.")
        if code != 0:
            log("video: " + " | ".join(err.strip().splitlines()[-4:]))
            raise VideoError("This file can't be read as a video.")
        sound = np.fromfile(raw, dtype="<i2").astype(np.float32) / 32768.0
    t = np.array([float(m) for m in re.findall(r"Parsed_showinfo.*? n: *\d+ .*?pts_time:([-\d.]+)", err)])
    frames = np.frombuffer(out[:len(out) // (GRID_W * GRID_H) * GRID_W * GRID_H], np.uint8)
    frames = frames.reshape(-1, GRID_W * GRID_H).astype(np.float32)
    n = min(len(t), len(frames))
    if n < 2:
        raise VideoError("This file can't be read as a video.")
    return t[:n], frames[:n], sound


# --------------------------------------------------------------------------
# 1. the sound: when in the show was this?
# --------------------------------------------------------------------------
def _flat(x, sr):
    """The sound with every frequency between 150 and 4500 Hz equally loud, so that the speakers, the room and the
    phone's microphone hardly matter."""
    n = 1 << int(np.ceil(np.log2(max(2, len(x)))))
    X = np.fft.rfft(x, n)
    f = np.fft.rfftfreq(n, 1.0 / sr)
    w = max(3, int(120.0 * n / sr))                     # loudness per stretch of about 120 Hz
    power = np.concatenate([[0.0], np.cumsum(np.abs(X) ** 2)])
    i = np.arange(len(X))
    lo, hi = np.maximum(0, i - w // 2), np.minimum(len(X), i + w // 2 + 1)
    level = np.sqrt((power[hi] - power[lo]) / (hi - lo))
    X = X / (level + 1e-4 * level.max() + 1e-12)
    X[(f < 150) | (f > min(4500.0, 0.45 * sr))] = 0
    return np.fft.irfft(X, n)[:len(x)].astype(np.float32)


def _likeness(music, clip):
    """Correlation (0-1) of the clip with the music, for every sample of the music where the clip can start."""
    m = len(clip)
    if len(music) < m:
        return np.zeros(0)
    n = 1 << int(np.ceil(np.log2(len(music) + 1)))
    r = np.fft.irfft(np.fft.rfft(music, n) * np.conj(np.fft.rfft(clip, n)), n)[:len(music) - m + 1]
    e = np.concatenate([[0.0], np.cumsum(music.astype(np.float64) ** 2)])
    e = np.sqrt(np.maximum(0.0, e[m:] - e[:-m]))
    return np.abs(r) / ((e + 0.05 * e.max() + 1e-9) * (np.sqrt(float((clip.astype(np.float64) ** 2).sum())) + 1e-9))


def _matches(music, clip, sr):
    """Places in the music that sound like the clip: [(likeness, sample where the clip starts), ...]."""
    piece = max(int(60 * sr), 3 * len(clip))
    out = []
    for a in range(0, max(1, len(music) - len(clip)), piece - len(clip)):   # overlapping pieces, to save memory
        r = _likeness(music[a:a + piece], clip)
        for _ in range(12 if len(r) else 0):
            k = int(np.argmax(r))
            out.append((float(r[k]), a + k))
            r[max(0, k - int(0.2 * sr)):k + int(0.2 * sr)] = 0
    return out


def find_sound(memory, sound):
    """How much later the clock of the show is than the clock of the video (s)."""
    sr = memory.sr
    if len(sound) < MIN_VIDEO_S * sr:
        raise VideoError("The video is too short. Film about 10 seconds.")
    if np.sqrt(np.mean(sound ** 2)) < 1e-4:
        raise VideoError("There is no sound in this video. Film again with the sound on.")
    test = [b[0] for b in memory.beats_between(0, np.inf) if b[2]]
    if not test:
        raise VideoError("Switch on the timing test, play a track with a clear kick, and film again.")
    t0, music = memory.sound()
    skip = max(0, int((test[0] - MAX_VIDEO_S - t0) * sr))           # only where the timing test was on
    t0, music, clip = t0 + skip / sr, _flat(music[skip:], sr), _flat(sound, sr)
    clip = clip[:len(music)]
    seconds = len(clip) / sr
    found = [(c, t0 + k / sr) for c, k in _matches(music, clip, sr)]
    best = max(found, default=(0.0, 0.0))
    # A loop that repeats exactly is found at several places, all equally good for the timing: take the last one
    # with the timing test on.
    same = [f for f in found if f[0] > 0.9 * best[0]
            and sum(f[1] < b < f[1] + seconds for b in test) >= MIN_FLASHES]
    like, at = max(same, key=lambda f: f[1]) if same else best
    # chance finds a place too, but not the same one for both halves of the video
    half, halves = len(clip) // 2, []
    for a in (0, half):
        want = int(round((at - t0) * sr)) + a
        lo = max(0, want - int(3 * sr))
        r = _likeness(music[lo:want + half + int(3 * sr)], clip[a:a + half])
        here = r[max(0, want - lo - int(0.02 * sr)):want - lo + int(0.02 * sr)]
        halves.append(float(here.max()) if len(here) and here.max() > 0.7 * r.max() else 0.0)
    log(f"video: sound found at {at:.2f} s of the show, likeness {like:.2f} (halves {halves[0]:.2f} and {halves[1]:.2f})")
    if like < MIN_LIKENESS or min(halves) < MIN_LIKENESS:
        raise VideoError("The music in the video was not recognised. Film while the music plays loud enough to hear, "
                         f"and use the video within {memory.SECONDS // 60 - 1} minutes.")
    return at


# --------------------------------------------------------------------------
# 2. the kicks: where exactly in the sound?
# --------------------------------------------------------------------------
def kick_offset(memory, beats):
    """Start of the kick, compared to the beat times of the program (s, normally a little before)."""
    sr = memory.sr
    t0, music = memory.sound()
    a = max(0, int((beats[0] - 0.5 - t0) * sr))
    x = music[a:int((beats[-1] + 0.5 - t0) * sr)]
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1.0 / sr)
    low = np.fft.irfft(X * ((f > 30) & (f < 180)), len(x))
    w = max(1, int(0.020 * sr))
    env = np.sqrt(np.convolve(low ** 2, np.hanning(w) / np.hanning(w).sum(), "same"))
    d = int(0.010 * sr)
    rise = np.zeros_like(env)
    rise[d:-d] = np.maximum(0.0, env[2 * d:] - env[:-2 * d])
    grid = np.arange(-0.13, 0.13, 0.001)
    at = (np.asarray(beats)[:, None] + grid[None, :] - t0) * sr - a
    prof = np.interp(at.ravel(), np.arange(len(rise)), rise).reshape(at.shape)
    prof = np.median(prof, axis=0)
    k = int(np.argmax(prof))
    if prof[k] < 2.5 * np.median(rise) or prof[k] < 1e-4:
        raise VideoError("There is no clear kick in this part of the music. Play a track with a clear, steady kick and "
                         "film again.")
    return float(grid[k])


# --------------------------------------------------------------------------
# 3. the light: when did the lamps light up?
# --------------------------------------------------------------------------
def _beat_strength(x, phase):
    """How strongly each column of x moves with the beat: (complex amplitude, strength against the rest)."""
    w = np.hanning(len(x))
    w = (w / w.sum())[:, None]
    x = (x - (x * w).sum(axis=0)) * w

    def at(k):
        return (x * np.exp(-2j * np.pi * k * phase)[:, None]).sum(axis=0)
    z = at(1.0)
    rest = np.mean([np.abs(at(k)) ** 2 for k in (0.55, 0.7, 1.35, 1.45, 1.6)], axis=0)
    return z, np.abs(z) ** 2 / (rest + 1e-4)


def light_curve(frames, phase):
    """Brightness of the lamps over time: the squares of the picture that flash with the beat."""
    z, clear = _beat_strength(frames, phase)
    good = clear > 6.0
    curves = [frames.mean(axis=1)]
    if good.any():
        ref = int(np.argmax(np.where(good, np.abs(z), 0.0)))
        w = np.where(good, np.maximum(0.0, np.real(z * np.conj(z[ref])) / abs(z[ref])), 0.0)
        curves.append(frames @ w / w.sum())
        # the same squares with their neighbours: for a phone that is not held still
        g = np.pad(w.reshape(GRID_H, GRID_W), 2)
        wide = sum(np.roll(g, (i, j), (0, 1)) for i in range(-2, 3) for j in range(-2, 3))[2:-2, 2:-2].ravel()
        curves.append(frames @ wide / wide.sum())
    all_ = np.stack(curves, axis=1)
    z, clear = _beat_strength(all_, phase)
    k = int(np.argmax(clear))
    return all_[:, k].astype(np.float64), float(clear[k]), float(2 * abs(z[k]))


def find_flashes(t, frames, sent):
    """Time from sending the light to the lamps lighting up (half of the rise), per beat.

    t = frame times on the clock of the show, sent = when the light was sent for every beat."""
    period = float(np.median(np.diff(sent)))
    use = (t >= sent[0]) & (t <= sent[-1] + period)
    t, frames = t[use], frames[use]
    if len(t) < 40:
        raise VideoError("The video is too short. Film about 10 seconds.")
    phase = np.interp(t, np.append(sent, sent[-1] + period), np.arange(len(sent) + 1))
    y, clear, size = light_curve(frames, phase)
    log(f"video: {len(t)} pictures, {len(sent)} beats, flashes: clearness {clear:.0f}, size {size:.1f} of 255")
    if clear < 12.0 or size < 0.4:
        raise VideoError("No flashes found. Make sure the lamps are in the picture and flash white on every beat, dim "
                         "other lights, and film from closer.")
    step = 0.002
    grid = np.arange(0.0, 2.0 * period, step)          # two beats, so a flash never falls on the edge
    curves = []
    for s in sent:
        if s < t[0] or s + 2.0 * period > t[-1]:
            continue
        c = np.interp(s + grid, t, y)
        lo, hi = np.percentile(c, 5), np.percentile(c, 97)
        if hi - lo > 0.25 * size:
            curves.append((c - lo) / (hi - lo))
    if len(curves) < MIN_FLASHES:
        raise VideoError("The video shows too few flashes. Film about 10 seconds, with the lamps in the picture all the "
                         "time.")
    curves = np.array(curves)
    n = int(round(period / step))
    typical = np.median(curves, axis=0)
    one = (typical[:n] + typical[n:2 * n]) / 2 if len(typical) >= 2 * n else typical[:n]
    lo, hi = one.min(), one.max()
    if hi - lo < 0.35:
        raise VideoError("The flashes are too irregular to measure. Hold the phone still and film again.")
    k = int(np.argmax(one))
    while one[k % n] > (lo + hi) / 2:                  # back from the top to half of the rise
        k -= 1
    rise = (k + 1) * step
    while rise < MIN_DELAY:                            # it can't light up before the light is sent
        rise += period
    # the same moment in every single beat: that shows how regular the lamps are
    each = []
    for c in curves:
        above = c > (lo + hi) / 2
        ups = grid[1:][above[1:] & ~above[:-1]]
        for want in (rise, rise - period, rise + period):
            near = ups[np.abs(ups - want) < 0.15]
            if len(near):
                each.append(near[np.argmin(np.abs(near - want))] - want + rise)
                break
    if len(each) < MIN_FLASHES:
        raise VideoError("The flashes are too irregular to measure. Hold the phone still and film again.")
    return np.array(each)


# --------------------------------------------------------------------------
def measure(path, memory):
    """The timing that fits the lamps in this video: {"latency_ms", "flashes", "spread_ms", "bpm"}."""
    t, frames, sound = read_video(path, memory.sr)
    if t[-1] - t[0] < MIN_VIDEO_S:
        raise VideoError("The video is too short. Film about 10 seconds.")
    shift = find_sound(memory, sound)
    t = t + shift + EXPOSURE
    beats = memory.beats_between(t[0] - 1.0, t[-1] + 0.5)
    test = [b for b in beats if b[2]]
    if len(test) < MIN_FLASHES + 2:
        raise VideoError("The timing test was off, or there was no steady beat. Switch on the timing test, play a track "
                         "with a clear kick, and film again." if len(beats) >= MIN_FLASHES + 2 or not test else
                         "There was no steady beat during the video. Play a track with a clear kick and film again.")
    test = _steady(test)
    beat, sent = np.array([b[0] for b in test]), np.array([b[1] for b in test])
    kick = kick_offset(memory, beat)
    late = find_flashes(t, frames, sent)
    # light on the kick: sent `lead` before the beat, it lights up `late` later, and the kick is at beat + kick
    lead = float(np.median(late)) - kick
    latency = lead - ATTACK_COMP
    spread = float(np.percentile(np.abs(late - np.median(late)), 70))
    bpm = 60.0 / float(np.median(np.diff(beat)))
    log(f"video: lamps light up {np.median(late) * 1000:.0f} ms after sending (+-{spread * 1000:.0f}), kick at "
        f"{kick * 1000:.0f} ms, so latency {latency * 1000:.0f} ms ({len(late)} flashes, {bpm:.1f} BPM)")
    if spread > 0.07:
        raise VideoError("The lamps light up too irregularly to measure. Check their wifi (Run lamp test on the Lamps "
                         "page) and film again.")
    return {"latency_ms": int(round(1000 * min(MAX_LATENCY, max(0.0, latency)))), "flashes": len(late),
            "spread_ms": int(round(spread * 1000)), "bpm": round(bpm, 1)}


def _steady(beats):
    """The longest stretch of beats without a gap or a jump."""
    best = run = [beats[0]]
    period = float(np.median(np.diff([b[0] for b in beats])))
    for b in beats[1:]:
        run = run + [b] if abs(b[0] - run[-1][0] - period) < 0.12 * period else [b]
        if len(run) > len(best):
            best = run
    if len(best) < MIN_FLASHES + 2:
        raise VideoError("There was no steady beat during the video. Play a track with a clear kick and film again.")
    return best
