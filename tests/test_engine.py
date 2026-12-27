"""Engine: latency bookkeeping (the v1.0.0 creep bug), dashboard commands, pause and max brightness."""
import numpy as np
import pytest

import synth
from conftest import BLOCK, SR
from lscdj.engine import (ATTACK_COMP, MAX_LATENCY_MS, PAUSE_COLOUR, Engine, FlashLimiter, latency_to_lead,
                          lead_to_latency)


@pytest.mark.parametrize("ms", [0, 1, 37, 100, 250, 425])
def test_latency_round_trip(ms):
    assert lead_to_latency(latency_to_lead(ms)) == ms
    assert latency_to_lead(ms) == pytest.approx(ms / 1000.0 + ATTACK_COMP)


def test_latency_is_stable_over_sessions():
    """v1.0.0 saved the lead (latency + 25 ms) and added 25 ms again at the next start."""
    lat = 100
    for _ in range(5):
        eng = Engine(SR, BLOCK, 3, lat, now=0.0, log_events=False)
        lat = eng.latency_ms                  # what run saves at exit
    assert lat == 100


def test_latency_limits():
    assert Engine(SR, BLOCK, 3, 999, log_events=False).latency_ms == MAX_LATENCY_MS
    assert Engine(SR, BLOCK, 3, -50, log_events=False).latency_ms == 0
    eng = Engine(SR, BLOCK, 3, 100, log_events=False)
    assert eng.set_latency(eng.latency_ms + 10) == 110


def test_shift_half_beat():
    """'Light is between the kicks': half a beat at the current tempo, later if there is room, else earlier."""
    eng = Engine(SR, BLOCK, 3, 0, log_events=False)
    assert eng.shift_half_beat() == 0                      # no tempo yet: nothing changes
    eng.an.bpm = 128.0                                      # half a beat = 234.4 ms
    assert eng.shift_half_beat() == 234
    assert eng.shift_half_beat() == 0                       # 468 ms is too much: half a beat back instead
    eng.set_latency(300)
    assert eng.shift_half_beat() == 66
    eng.an.bpm = 60.0                                       # half a beat = 500 ms: does not fit either way
    eng.set_latency(100)
    assert eng.shift_half_beat() == MAX_LATENCY_MS
    eng.an.bpm, _ = 128.0, eng.set_latency(100)
    assert eng.apply({"latency_half_beat": True}, 1.0) == {"latency_ms": 334}
    assert "latency = 334 ms" in eng.events[-1]["text"]


def test_dashboard_commands():
    eng = Engine(SR, BLOCK, 3, 100, log_events=False)
    save = eng.apply({"style": "wild", "theme": "neon", "max_brightness": 0.5, "latency_delta": -20}, 1.0)
    assert save == {"style": "wild", "theme": "neon", "max_brightness": 0.5, "latency_ms": 80}
    assert eng.settings()["theme"] == "neon" and eng.show.style == "wild"
    assert eng.apply({"pause": True, "calibrate": True, "new_colour": True}, 1.0) == {}
    assert eng.pause and eng.show.calib and eng.show.want_scene
    assert eng.apply({"style": "nonsense"}, 1.0) == {}
    assert eng.show.style == "wild"
    assert eng.events[-1]["kind"] == "setting"


def _run(eng, x, t0=0.0):
    out = None
    for k, i in enumerate(range(0, len(x) - BLOCK, BLOCK), 1):
        res = eng.step(x[i:i + BLOCK], t0 + k * BLOCK / SR)
        if res:
            out = res[1]
    return out


def test_max_brightness_and_pause():
    x, _ = synth.groove_track(128.0, bars=8)
    eng = Engine(SR, BLOCK, 3, 0.0, max_brightness=0.5, now=0.0, log_events=False)
    peak = 0.0
    for k, i in enumerate(range(0, len(x) - BLOCK, BLOCK), 1):
        res = eng.step(x[i:i + BLOCK], k * BLOCK / SR)
        if res:
            peak = max(peak, max(c[2] for c in res[1]))
    assert 0.3 < peak <= 0.5 + 1e-9
    eng.apply({"pause": True}, 20.0)
    out = _run(eng, x[: SR * 5], t0=20.0)
    for h, s, v in out:                         # faded to calm, warm 'normal light'
        assert abs(((h - PAUSE_COLOUR[0] + 180) % 360) - 180) < 3
        assert s == pytest.approx(PAUSE_COLOUR[1], abs=0.02)
        assert v == pytest.approx(PAUSE_COLOUR[2], abs=0.03)


def test_snapshot_for_the_dashboard():
    x, _ = synth.groove_track(128.0, bars=6)
    eng = Engine(SR, BLOCK, 3, 100, now=0.0, log_events=False)
    _run(eng, x)
    snap = eng.snapshot(extra={"dp": "colour", "version": "x"})
    for key in ("t", "bpm", "key", "mode", "mode_name", "fx", "level", "energy", "beat_in_bar", "bar_pos",
                "phrase", "lamps", "settings", "events", "dp", "version"):
        assert key in snap
    assert len(snap["lamps"]) == 3 and snap["lamps"][0]["rgb"].startswith("#")
    assert snap["level"] in ("LOW", "MID", "HIGH")
    assert abs(snap["bpm"] - 128.0) < 0.5


def test_flash_limiter_unit():
    lim = FlashLimiter(1)
    t, flashes, prev = 0.0, 0, 0.0
    for i in range(400):                        # a square wave of 8 Hz: far too fast
        t = i * 0.01
        v = 1.0 if int(t * 16) % 2 == 0 else 0.0
        out = lim.apply([(0.0, 1.0, v)], t)[0][2]
        if out - prev > 0.5:
            flashes += 1
        prev = out
    assert flashes <= 4 * 3                    # 4 seconds, at most 3 per second


def _play(eng, x, commands):
    """Run a track through the engine; commands = {second: dict}. Returns [(t, mode, colours, urgent, ev)]."""
    out, todo = [], sorted(commands.items())
    for k in range(1, len(x) // BLOCK):
        now = k * BLOCK / SR
        while todo and now >= todo[0][0]:
            eng.apply(todo.pop(0)[1], now)
        ev, col = eng.step(x[(k - 1) * BLOCK:k * BLOCK], now)
        out.append((now, eng.show.mode, col, eng.show.urgent, ev))
    return out


def test_drop_now_and_blackout():
    x, _ = synth.groove_track(126.0, bars=10)
    eng = Engine(SR, BLOCK, 3, 0, now=0.0, log_events=False)
    fr = _play(eng, x, {12.0: {"blackout": True}, 14.0: {"drop_now": True}, 17.0: {"drop_now": True}})
    dark = [f for f in fr if 12.02 < f[0] < 14.0]
    assert dark and all(c[2] == 0.0 for f in dark for c in f[2])
    assert next(f for f in fr if f[0] >= 12.0)[3]                       # sent at once
    hit = [f for f in fr if 14.0 <= f[0] < 14.3]
    assert hit[0][1] == "drop" and max(c[2] for f in hit for c in f[2]) > 0.95 and not eng.blackout
    drops = [e for e in eng.events if e["kind"] == "drop"]
    assert [round(e["t"]) for e in drops] == [14, 17] and all("Drop now" in e["text"] for e in drops)
    # the beat keeps its place: still one light moment per beat after a manual drop
    ticks = np.array([f[0] for f in fr if f[4]["tick"] and f[0] > 14.3 and f[0] < 16.9])
    assert np.allclose(np.diff(ticks), 60 / 126.0, atol=0.03)
    assert not any("drop_now" in e["text"] for e in eng.events)


def test_drop_now_without_a_beat_changes_no_tempo():
    eng = Engine(SR, BLOCK, 3, 0, now=0.0, log_events=False)
    t = np.arange(SR * 18) / SR
    pad = (0.1 * np.sin(2 * np.pi * 440 * t) + 0.1 * np.sin(2 * np.pi * 554 * t)).astype(np.float32)      # no kicks
    fr = _play(eng, pad, {3.0: {"drop_now": True}})
    assert any(f[1] == "drop" for f in fr) and fr[-1][1] != "drop" and eng.an.bpm == 0.0
