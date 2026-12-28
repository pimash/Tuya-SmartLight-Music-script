"""Reads rekordbox's analysis files: beat grid, phrases and waveform of one track.

rekordbox keeps three files per track, ANLZ0000.DAT, .EXT and .2EX. Each is a list of tagged blocks:

  .DAT  PQTZ  beat grid: beat in the bar, tempo and time of every beat
  .EXT  PSSI  phrases (Intro, Up, Down, Chorus, Outro ...), counted in beats
  .2EX  PWV7  waveform in three bands (low, mid, high), 150 points per second

The format is described at https://djl-analysis.deepsymmetry.org and in pyrekordbox. Damaged or missing blocks
give None or an empty list, never an exception: a track without phrases still has a usable beat grid.
"""
import struct

import numpy as np

from .envelope import FPS


_PSSI_MASK = bytes.fromhex("CBE1EEFAE5EEADEEE9D2E9EBE1E9F3E8E9F4E1")
# rekordbox names the phrases after the 'mood' of the track: 1 = high, 2 = mid, 3 = low
_VERSES = {2: "Verse 1", 3: "Verse 2", 4: "Verse 3", 5: "Verse 4", 6: "Verse 5", 7: "Verse 6"}
PHRASES = {
    1: {1: "Intro", 2: "Up", 3: "Down", 5: "Chorus", 6: "Outro"},
    2: {1: "Intro", **_VERSES, 8: "Bridge", 9: "Chorus", 10: "Outro"},
    3: {1: "Intro", 2: "Verse 1", 3: "Verse 1", 4: "Verse 1", 5: "Verse 2", 6: "Verse 2", 7: "Verse 2",
        8: "Bridge", 9: "Chorus", 10: "Outro"},
}
MOODS = {1: "high", 2: "mid", 3: "low"}


def read_block(path, name):
    """One tagged block (with its header) from an analysis file, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] != b"PMAI":
                return None
            f.seek(struct.unpack(">I", head[4:8])[0])
            while True:
                head = f.read(12)
                if len(head) < 12:
                    return None
                size = struct.unpack(">I", head[8:12])[0]
                if size < 12:
                    return None
                if head[:4] == name:
                    block = head + f.read(size - 12)
                    return block if len(block) == size else None
                f.seek(size - 12, 1)
    except OSError:
        return None


def beat_grid(path):
    """(time in s, beat in the bar 0-3, bpm) of every beat as arrays, or None."""
    b = read_block(path, b"PQTZ")
    if b is None or len(b) < 24:
        return None
    n = min(struct.unpack(">I", b[20:24])[0], (len(b) - 24) // 8)
    if n < 8:
        return None
    g = np.frombuffer(b[24:24 + 8 * n], dtype=[("beat", ">u2"), ("bpm", ">u2"), ("ms", ">u4")])
    times = g["ms"].astype(np.float64) / 1000.0
    if np.any(np.diff(times) <= 0):
        return None
    return times, (g["beat"].astype(np.int64) - 1) % 4, g["bpm"].astype(np.float64) / 100.0


def phrases(path):
    """(mood, [(first beat counted from 0, name, first beat of the fill or None)], end beat), or None."""
    b = read_block(path, b"PSSI")
    if b is None or len(b) < 32:
        return None
    n = struct.unpack(">H", b[16:18])[0]
    if struct.unpack(">H", b[18:20])[0] not in PHRASES:          # scrambled, as in exported files
        start = struct.unpack(">H", b[12:14])[0]
        b = b[:18] + bytes(x ^ ((_PSSI_MASK[(i + start) % len(_PSSI_MASK)] + n) & 0xFF)
                           for i, x in enumerate(b[18:]))
    mood = struct.unpack(">H", b[18:20])[0]
    if mood not in PHRASES or n == 0 or len(b) < 32 + 24 * n:
        return None
    end = struct.unpack(">H", b[26:28])[0]
    out = []
    for k in range(n):
        e = b[32 + 24 * k:56 + 24 * k]
        beat, kind = struct.unpack(">HH", e[2:6])
        fill = struct.unpack(">H", e[22:24])[0] if e[21] else 0
        out.append((max(0, beat - 1), PHRASES[mood].get(kind, "?"), fill - 1 if fill else None))
    out.sort(key=lambda p: p[0])
    return mood, out, max(0, end - 1)


def waveform(path):
    """Low, mid and high of the waveform as an array of bytes (points x 3), or None."""
    b = read_block(path, b"PWV7")
    if b is None or len(b) < 24:
        return None
    n = min(struct.unpack(">I", b[16:20])[0], (len(b) - 24) // 3)
    if n < FPS:
        return None
    return np.frombuffer(b[24:24 + 3 * n], np.uint8).reshape(-1, 3)
