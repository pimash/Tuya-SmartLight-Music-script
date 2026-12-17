"""Shared test helpers: synthetic tracks (tests/synth.py) run once through the real engine."""
import os
import sys
import time

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (ROOT, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import synth  # noqa: E402
from lscdj import runtime  # noqa: E402
from lscdj.engine import Engine  # noqa: E402

SR = 44100
BLOCK = 512


class Run:
    """One synthetic track through Engine.step, like the offline analysis does it."""

    def __init__(self, x, info, n_lamps=3, **kw):
        runtime.set_logging(False)
        self.info = info
        self.eng = Engine(SR, BLOCK, n_lamps, 0.0, now=0.0, max_events=None, log_events=False, **kw)
        t, v, h, s, modes, beats, bpm, keys = [], [], [], [], [], [], [], []
        k = 0
        for i in range(0, len(x) - BLOCK, BLOCK):
            k += 1
            res = self.eng.step(x[i:i + BLOCK], k * BLOCK / SR)
            if res is None:
                continue
            ev, out = res
            t.append(ev["t"])
            h.append([c[0] for c in out])
            s.append([c[1] for c in out])
            v.append([c[2] for c in out])
            modes.append(self.eng.show.mode)
            beats.append(bool(ev["beat"]))
            bpm.append(ev["bpm"])
            keys.append(ev["key_name"])
        self.t, self.h, self.s, self.v = np.array(t), np.array(h), np.array(s), np.array(v)
        self.modes, self.beats, self.bpm, self.keys = np.array(modes), np.array(beats), np.array(bpm), keys
        self.events = list(self.eng.events)

    @property
    def drops(self):
        return [e["t"] for e in self.events if e["kind"] == "drop"]


def flash_onsets(t, v, delta=0.3):
    """Times where the brightness rises more than delta above its last low point (one per rise)."""
    out = []
    trough = peak = v[0]
    counted = False
    for i in range(1, len(v)):
        if v[i] < peak - 0.02:
            trough = v[i] if counted else min(trough, v[i])
            peak = v[i]
            counted = False
            continue
        peak = max(peak, v[i])
        trough = min(trough, v[i])
        if not counted and v[i] - trough > delta:
            out.append(t[i])
            counted = True
    return np.array(out)


def max_per_second(onsets):
    return max((int(np.sum((onsets >= a) & (onsets < a + 1.0))) for a in onsets), default=0)


_CACHE = {}


def cached_run(name, make, **kw):
    key = (name, tuple(sorted(kw.items())))
    if key not in _CACHE:
        x, info = make()
        _CACHE[key] = Run(x, info, **kw)
    return _CACHE[key]


@pytest.fixture(scope="session")
def std128():
    return cached_run("std128", lambda: synth.standard_track(128.0))


@pytest.fixture(scope="session")
def std122c():
    return cached_run("std122c", lambda: synth.standard_track(122.0, chords=synth.CHORDS_C))


@pytest.fixture(scope="session")
def tricks126():
    return cached_run("tricks126", lambda: synth.dj_tricks_track(126.0))


@pytest.fixture(scope="session")
def groove124():
    return cached_run("groove124", lambda: synth.groove_track(124.0))


@pytest.fixture
def in_tmp(tmp_path, monkeypatch):
    """Run a test in an empty folder (settings.json, lamps.json ... are relative to the working folder)."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def fake_soundcard(monkeypatch):
    """Stands in for the soundcard package: one loopback input that delivers silence in real time.

    `.log` records when the sound card was opened and closed, `.blocksizes` the buffer asked for each time.
    Set `.busy` to make opening fail (another program has the sound card), `.gaps` to make every recorded
    block warn like soundcard does when a piece of sound was lost.
    """
    import types
    import warnings

    class SoundcardRuntimeWarning(RuntimeWarning):
        pass

    warnings.simplefilter("always", SoundcardRuntimeWarning)          # what soundcard does when it is imported
    log, blocksizes = [], []

    class Recorder:
        def __enter__(self):
            if mod.busy:
                raise RuntimeError("Error 0x88890004")
            log.append("open")
            return self

        def __exit__(self, *exc):
            log.append("closed")

        def record(self, numframes):
            time.sleep(numframes / 44100)
            if mod.gaps:
                warnings.warn("data discontinuity in recording", SoundcardRuntimeWarning)
            return np.zeros((numframes, 2), np.float32)

    class Input:
        name, isloopback = "Speakers (Fake Audio)", True

        def recorder(self, samplerate, blocksize=None, channels=None):
            blocksizes.append(blocksize)
            return Recorder()

    dev = Input()
    mod = types.ModuleType("soundcard")
    mod.log, mod.blocksizes, mod.busy, mod.gaps = log, blocksizes, False, False
    mod.default_speaker = lambda: dev
    mod.default_microphone = lambda: dev
    mod.get_microphone = lambda id, include_loopback=False: dev
    mod.all_microphones = lambda include_loopback=False: [dev]
    monkeypatch.setitem(sys.modules, "soundcard", mod)
    return mod
