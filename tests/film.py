"""A made-up phone video of made-up lamps during the timing test, to test lscdj/video_timing.py.

The real engine hears a synthetic track and decides when to flash. Lamps with a known delay and fade follow it, a
"room" changes the sound the way speakers, walls and a phone microphone do, and a "camera" films it: ffmpeg makes a
real video file of that.
"""
import os
import subprocess

import numpy as np
import synth

from lscdj.audio import ffmpeg_exe
from lscdj.engine import Engine
from lscdj.video_timing import ShowMemory

W, H = 160, 90


def play_show(x, latency_ms=100.0, sr=synth.SR, block=512, calib=True, seconds=None, change=None):
    """Run the timing test over a track. Returns (memory, [(time, brightness 0-1) commands to the lamps])."""
    eng = Engine(sr, block, 3, latency_ms, log_events=False)
    eng.show.calib = calib
    eng.memory = ShowMemory(sr, block)
    n = len(x) // block if seconds is None else min(len(x), int(seconds * sr)) // block
    cmds, last = [], None
    for i in range(n):
        now = (i + 1) * block / sr
        if change and now >= change[0]:
            eng.set_latency(change[1])
            change = None
        res = eng.step(x[i * block:(i + 1) * block].astype(np.float32), now)
        if res is None:
            continue
        v = res[1][0][2]
        if v != last:
            cmds.append((now, v))
            last = v
    return eng.memory, cmds


def lamp_light(cmds, t, delay, fade=0.08, jitter=0.0, seed=0):
    """Brightness of a lamp at the times t: every command arrives `delay` later, then the lamp fades to it."""
    rng = np.random.RandomState(seed)
    y, out = 0.0, np.zeros(len(t))
    arrive = [(c + delay + jitter * abs(rng.randn()), v) for c, v in cmds]
    k, target = 0, 0.0
    dt = t[1] - t[0]
    a = 1.0 - np.exp(-dt / max(fade, 1e-6))
    for i, ti in enumerate(t):
        while k < len(arrive) and arrive[k][0] <= ti:
            target = arrive[k][1]
            k += 1
        y += (target - y) * a
        out[i] = y
    return out


def half_rise(fade):
    """How long after a flash arrives a lamp is at half of the brightness it reaches (the flash lasts 0.12 s)."""
    top = 1.0 - np.exp(-0.12 / fade)
    return -fade * np.log(1.0 - 0.5 * top)


def texture(n, sr=synth.SR, seed=7):
    """What a real track has and the synthetic ones don't: sound in all frequencies that never repeats exactly."""
    X = np.fft.rfft(np.random.RandomState(seed).randn(n))
    f = np.fft.rfftfreq(n, 1.0 / sr)
    y = np.fft.irfft(X / (1.0 + f / 300.0), n)
    return y / y.std()


def track(bpm=128.0, bars=24, level=0.03, seed=7):
    """The groove of synth.py with some texture. Returns float32 samples."""
    x = np.asarray(synth.groove_track(bpm, bars=bars)[0])
    return (x + level * texture(len(x), seed=seed)).astype(np.float32)


def room_sound(x, sr, distance=0.012, noise=0.01, seed=0, level=0.3):
    """Speakers, room and phone microphone: later, without deep bass, with echoes, compressed, with noise."""
    rng = np.random.RandomState(seed)
    ir = np.zeros(int(0.35 * sr))
    ir[int(distance * sr)] = 1.0
    tail = rng.randn(len(ir)) * np.exp(-np.arange(len(ir)) / (0.07 * sr)) * 0.10
    tail[:int((distance + 0.004) * sr)] = 0
    ir += tail
    n = len(x) + len(ir)
    X = np.fft.rfft(x, n) * np.fft.rfft(ir, n)
    f = np.fft.rfftfreq(n, 1.0 / sr)
    r = (f / 110.0) ** 2
    y = np.fft.irfft(X * r / np.sqrt(1 + r * r), n)[:len(x)]
    y = np.tanh(2.5 * y / (np.abs(y).max() + 1e-9))
    return (y * level + noise * rng.randn(len(y))).astype(np.float32)


def film(path, x, cmds, start, dur=10.0, delay=0.24, fade=0.08, jitter=0.0, fps=30.0, exposure=0.012, shake=0.0,
         other_light=0.0, sr=synth.SR, seed=0, codec=("-c:v", "libx264", "-pix_fmt", "yuv420p"), sound=True,
         sound_late=0.0, exe=None, lamp_delays=(0.0, 0.0, 0.0), room=None, picture_late=0.0):
    """Write a video of the show from `start` (s). sound_late: the sound stream starts this much after the picture."""
    rng = np.random.RandomState(seed)
    fine = np.arange(start - 1.0, start + dur + 0.2, 0.001)
    lamps = [lamp_light(cmds, fine, delay + d, fade, jitter, seed + i) for i, d in enumerate(lamp_delays)]
    n = int(dur * fps)
    yy, xx = np.mgrid[0:H, 0:W]
    pos = np.zeros(2)
    frames = np.zeros((n, H, W), np.uint8)
    seen = None                                          # the camera adapts its brightness to the picture
    for i in range(n):
        t = start + i / fps + picture_late
        pos = pos * 0.97 + rng.randn(2) * shake
        img = 14.0 + 3.0 * rng.randn(H, W) + other_light * (yy < 20) * 60 * (1 + np.sin(2 * np.pi * 0.9 * t))
        for j, y in enumerate(lamps):
            a = int((t - fine[0]) * 1000)
            v = y[a:a + max(1, int(exposure * 1000))].mean()
            cx, cy = 40 + 40 * j + pos[0], 45 + pos[1]
            d2 = (xx - cx) ** 2 + (yy - cy) ** 2
            img = img + v * (400 * np.exp(-d2 / 18.0) + 45 * np.exp(-d2 / 500.0))
        mean = np.clip(img, 0, 255).mean()
        seen = mean if seen is None else seen + (mean - seen) / (0.7 * fps)
        img = img * 40.0 / (15.0 + seen)
        frames[i] = np.clip(255 * (np.clip(img, 0, 255) / 255) ** 0.8, 0, 255).astype(np.uint8)
    y = (room or room_sound)(x, sr)
    a = int((start + sound_late) * sr)
    pcm = (np.clip(y[a:a + int((dur - sound_late) * sr)], -1, 1) * 32767).astype("<i2")
    raw = str(path) + ".pcm"
    pcm.tofile(raw)
    cmd = [exe or ffmpeg_exe(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}", "-r", str(fps),
           "-i", "pipe:0"]
    if sound:
        cmd += ["-f", "s16le", "-ar", str(sr), "-ac", "1", "-i", raw]
    cmd += ["-map", "0:v"]
    if sound:
        cmd += ["-map", "1:a", "-af", f"asetpts=PTS+{sound_late}/TB", "-c:a", "aac", "-b:a", "128k"]
    cmd += [*codec, str(path)]
    try:
        subprocess.run(cmd, input=frames.tobytes(), check=True, capture_output=True)
    finally:
        os.remove(raw)
    return path
