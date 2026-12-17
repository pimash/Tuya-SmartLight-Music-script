"""Synthetic DJ music with known beats, sections and drops (numpy only).

The tests use this, so it is known exactly where the beats, the buildup and the drop are.
Elements per section: kick, bass, hat, clap, pad, riser, roll (snare roll), kickroll, gap (last beat silent),
loud (everything louder). Effects per section: lowpass (mixer filter closed), nolow (bass turned out with the EQ).
"""
import numpy as np

SR = 44100
# A minor: Am - F - C - G (root notes in Hz for the bass, chords for the pads)
CHORDS_AM = [
    (55.00, [220.00, 261.63, 329.63]),   # Am
    (43.65, [174.61, 220.00, 261.63]),   # F
    (65.41, [261.63, 329.63, 392.00]),   # C
    (49.00, [196.00, 246.94, 293.66]),   # G
]
# C major: C - G - Am - F
CHORDS_C = [
    (65.41, [261.63, 329.63, 392.00]),
    (49.00, [196.00, 246.94, 293.66]),
    (55.00, [220.00, 261.63, 329.63]),
    (43.65, [174.61, 220.00, 261.63]),
]


def _t(n, sr=SR):
    return np.arange(n) / sr


def kick(sr=SR, dur=0.32, f0=160.0, f1=48.0, decay=0.20, seed=1):
    t = _t(int(dur * sr), sr)
    f = f1 + (f0 - f1) * np.exp(-t / 0.03)
    x = np.sin(2 * np.pi * np.cumsum(f) / sr) * np.exp(-t / decay)
    n = int(0.003 * sr)
    x[:n] += np.random.RandomState(seed).randn(n) * 0.25 * np.linspace(1, 0, n)
    return x


def _noise(n, seed):
    return np.random.RandomState(seed).randn(n)


def _bandpass(x, sr, lo, hi):
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1.0 / sr)
    X[(f < lo) | (f > hi)] = 0
    return np.fft.irfft(X, len(x))


def _soft_filter(x, sr, cutoff, kind):
    """Soft filter (roughly 2nd-order slope) via FFT; kind = 'low' or 'high'."""
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1.0 / sr)
    r = (f / cutoff) ** 2
    g = 1.0 / (1.0 + r * r) ** 0.5 if kind == "low" else (r / (1.0 + r * r) ** 0.5)
    return np.fft.irfft(X * g, len(x))


def hat(sr=SR, dur=0.045, seed=2):
    n = int(dur * sr)
    x = _bandpass(_noise(n, seed), sr, 7000, 16000)
    return x / (np.abs(x).max() + 1e-9) * np.exp(-_t(n, sr) / 0.012)


def clap(sr=SR, dur=0.2, seed=3):
    n = int(dur * sr)
    x = _bandpass(_noise(n, seed), sr, 900, 4000)
    x = x / (np.abs(x).max() + 1e-9)
    t = _t(n, sr)
    env = np.exp(-t / 0.06)
    for k in (0.0, 0.011, 0.022):          # clap = a few short ticks right after each other
        env = env + 0.6 * np.exp(-np.maximum(t - k, 0) / 0.004) * (t >= k)
    return x * env / env.max()


def bass_note(f, sr=SR, dur=0.22):
    n = int(dur * sr)
    t = _t(n, sr)
    env = np.minimum(1.0, t / 0.005) * np.exp(-t / 0.12)
    return (np.sin(2 * np.pi * f * t) + 0.35 * np.sin(4 * np.pi * f * t)) * env


def pad(freqs, dur, sr=SR):
    n = int(dur * sr)
    t = _t(n, sr)
    x = np.zeros(n)
    for f in freqs:
        for det in (-0.6, 0.6):
            x += np.sin(2 * np.pi * (f + det) * t)
    env = np.minimum(1.0, t / 0.4) * np.minimum(1.0, (dur - t) / 0.4)
    return x * env / (2 * len(freqs))


def riser(dur, sr=SR, seed=4):
    """Noise that keeps getting higher and louder, via a time-varying filter."""
    n = int(dur * sr)
    hop, win = 512, 1024
    noise = _noise(n + win, seed)
    out = np.zeros(n + win)
    w = np.hanning(win)
    f = np.fft.rfftfreq(win, 1.0 / sr)
    for i in range(0, n, hop):
        p = i / max(n, 1)
        lo = 400 * (20 ** p)                       # 400 Hz -> 8 kHz
        g = np.exp(-((np.log(np.maximum(f, 1) / lo)) ** 2) / 0.8) * (f > 0.5 * lo)
        X = np.fft.rfft(noise[i:i + win] * w) * g
        out[i:i + win] += np.fft.irfft(X, win) * w
    out = out[:n]
    out /= np.abs(out).max() + 1e-9
    return out * np.linspace(0.15, 1.0, n) ** 1.5


def _add(buf, x, at, gain=1.0, sr=SR):
    i = int(round(at * sr))
    if i >= len(buf) or i < 0:
        return
    j = min(len(buf), i + len(x))
    buf[i:j] += gain * x[:j - i]


def build_track(sections, bpm=128.0, sr=SR, chords=CHORDS_AM, start_pad=0.0, tail=2.0):
    """Build a track from sections (name, bars, set of elements). Returns (audio, info).

    info: bpm, beats (times of the kicks on the beat), downbeats, sections (name, start, end),
    drops (start times of sections whose name starts with 'drop') and buildups (start, end).
    """
    beat = 60.0 / bpm
    total_beats = sum(4 * s[1] for s in sections)
    dur = start_pad + total_beats * beat + tail
    buf = np.zeros(int(dur * sr))
    K, H, C = kick(sr), hat(sr), clap(sr)
    info = {"bpm": bpm, "beats": [], "downbeats": [], "sections": [], "drops": [], "buildups": []}
    b0 = 0
    for name, bars, el in sections:
        t0 = start_pad + b0 * beat
        t1 = t0 + 4 * bars * beat
        info["sections"].append((name, t0, t1))
        if name.startswith("drop"):
            info["drops"].append(t0)
        if "riser" in el or "roll" in el or "kickroll" in el:
            info["buildups"].append((t0, t1))
        sb = np.zeros(int((t1 - t0 + 1.0) * sr))        # build the section separately (for the filters)
        loud = 1.25 if "loud" in el else 1.0
        for b in range(4 * bars):
            t = b * beat
            if "gap" in el and b == 4 * bars - 1:
                continue
            bar = (b0 + b) // 4
            root, ch = chords[bar % len(chords)]
            if "kick" in el:
                _add(sb, K, t, 0.8 * loud, sr)
                info["beats"].append(t0 + t)
                if b % 4 == 0:
                    info["downbeats"].append(t0 + t)
            if "kickroll" in el:
                frac = b / (4 * bars)
                sub = 1 if frac < 0.5 else (2 if frac < 0.75 else 4)
                for k in range(sub):
                    _add(sb, K, t + k * beat / sub, (0.45 + 0.3 * frac) * loud, sr)
            if "bass" in el:
                _add(sb, bass_note(root, sr), t + beat / 2, 0.35 * loud, sr)
                _add(sb, bass_note(root, sr, 0.1), t + 3 * beat / 4, 0.18 * loud, sr)
            if "hat" in el:
                _add(sb, H, t + beat / 2, 0.12, sr)
                _add(sb, H, t + beat / 4, 0.04, sr)
                _add(sb, H, t + 3 * beat / 4, 0.04, sr)
            if "clap" in el and b % 2 == 1:
                _add(sb, C, t, 0.3, sr)
            if "pad" in el and b % 4 == 0:
                _add(sb, pad(ch, 4 * beat, sr), t, 0.22, sr)
            if "roll" in el:
                frac = b / (4 * bars)
                sub = 1 if frac < 0.5 else (2 if frac < 0.75 else (4 if frac < 0.875 else 8))
                for k in range(sub):
                    _add(sb, C, t + k * beat / sub, 0.12 + 0.2 * frac, sr)
        if "riser" in el:
            r = riser(4 * bars * beat - (beat if "gap" in el else 0.0), sr)
            _add(sb, r, 0.0, 0.25, sr)
        if "lowpass" in el:
            sb = _soft_filter(sb, sr, 350.0, "low") * 1.3
        if "nolow" in el:
            sb = _soft_filter(sb, sr, 250.0, "high")
        _add(buf, sb, t0, 1.0, sr)
        b0 += 4 * bars
    buf /= max(1.0, np.abs(buf).max() / 0.95)
    return buf.astype(np.float32), info


FULL = {"kick", "bass", "hat", "clap", "pad"}


def standard_track(bpm=128.0, chords=CHORDS_AM):
    """intro - groove - breakdown - buildup (with silence on the last beat) - drop - outro."""
    secs = [
        ("intro", 8, {"kick", "hat"}),
        ("groove", 16, FULL),
        ("breakdown", 8, {"pad"}),
        ("buildup", 8, {"pad", "riser", "roll", "gap"}),
        ("drop", 16, FULL | {"loud"}),
        ("outro", 8, {"kick", "hat"}),
    ]
    return build_track(secs, bpm=bpm, chords=chords)


def groove_track(bpm=128.0, bars=48):
    secs = [("intro", 4, {"kick", "hat"}), ("groove", bars, FULL)]
    return build_track(secs, bpm=bpm)


def dj_tricks_track(bpm=126.0):
    """Groove with DJ tricks: bass out with the EQ, filter closed, kick-roll buildup and a drop."""
    secs = [
        ("intro", 8, {"kick", "hat", "clap"}),
        ("groove", 8, FULL),
        ("eq_bass_out", 4, FULL | {"nolow"}),
        ("groove2", 8, FULL),
        ("filter_closed", 8, FULL | {"lowpass"}),
        ("groove3", 8, FULL),
        ("kickroll", 8, {"kickroll", "roll", "riser", "pad"}),
        ("drop", 16, FULL | {"loud"}),
    ]
    return build_track(secs, bpm=bpm)


def mix_two(a, b, sr=SR, fade=8.0):
    """Two tracks after each other with a transition (crossfade) of 'fade' seconds."""
    n = int(fade * sr)
    out = np.zeros(len(a) + len(b) - n, np.float32)
    out[:len(a)] += a
    ramp = np.linspace(0, 1, n).astype(np.float32)
    out[len(a) - n:len(a)] *= np.concatenate([1 - ramp, np.ones(0, np.float32)])[:n]
    bb = b.copy()
    bb[:n] *= ramp
    out[len(a) - n:] += bb
    return out


def write_wav(path, x, sr=SR, bits=16):
    import wave
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(bits // 8)
        w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
