"""Design rules of the light show (README): slow colour, beat brightness, groove below 100%, no strobe."""
import numpy as np
import pytest

import synth
from conftest import BLOCK, SR, Run, cached_run, flash_onsets, max_per_second
from lscdj.engine import Engine
from lscdj.show import LEVEL_PEAK, PATTERNS, STYLES, THEMES, Show


def _hue_step(a, b):
    return np.abs(((b - a + 180.0) % 360.0) - 180.0)


@pytest.mark.parametrize("fixture", ["std128", "tricks126"])
def test_colour_changes_slowly(request, fixture):
    """While a lamp is visibly lit, its hue never jumps (at most a few degrees per 11.6 ms frame)."""
    r = request.getfixturevalue(fixture)
    lit = (r.v[1:] > 0.15) & (r.v[:-1] > 0.15) & (r.s[1:] > 0.2) & (r.s[:-1] > 0.2)
    steps = _hue_step(r.h[:-1], r.h[1:])[lit]
    assert steps.max() < 3.0


def test_groove_stays_below_full_brightness(std128):
    groove = std128.v[std128.modes == "groove"]
    drop = std128.v[std128.modes == "drop"]
    assert groove.size and drop.size
    assert groove.max() <= max(LEVEL_PEAK.values()) + 0.03
    assert drop.max() > 0.99                     # only the drop reaches 100%


def test_brightness_follows_the_beat(groove124):
    """In the groove the middle lamp (bass) is brighter right after a kick than halfway between two kicks."""
    r = groove124
    period = 60.0 / 124.0
    kicks = [b for b in r.info["beats"] if 10.0 < b < r.t[-1] - 1.0]
    on = [r.v[np.searchsorted(r.t, b + 0.06), 1] for b in kicks]
    off = [r.v[np.searchsorted(r.t, b + period * 0.75), 1] for b in kicks]
    assert np.median(on) > np.median(off) + 0.2


@pytest.mark.parametrize("fixture", ["std128", "tricks126"])
def test_at_most_three_flashes_per_second_at_dj_tempo(request, fixture):
    r = request.getfixturevalue(fixture)
    for lamp in range(r.v.shape[1]):
        assert max_per_second(flash_onsets(r.t, r.v[:, lamp])) <= 3


@pytest.mark.parametrize("style", ["mix", "wild"])
def test_safe_mode_limits_flashes(style):
    """--safe: never more than 3 flashes per second, also at 140 BPM in the wild style."""
    r = cached_run("std140", lambda: synth.standard_track(140.0), style=style, safe=True)
    for lamp in range(r.v.shape[1]):
        assert max_per_second(flash_onsets(r.t, r.v[:, lamp])) <= 3
    assert len(flash_onsets(r.t, r.v[:, 1])) > 100          # it still pulses on the beat


def test_calibration_flashes_white_on_the_beat():
    """run --calibrate: only a white flash on every beat, so the latency can be tuned by eye."""
    x, _ = synth.groove_track(126.0, bars=12)
    eng = Engine(SR, BLOCK, 3, 0.0, now=0.0, log_events=False)
    eng.show.calib = True
    whites = 0
    for k, i in enumerate(range(0, len(x) - BLOCK, BLOCK), 1):
        res = eng.step(x[i:i + BLOCK], k * BLOCK / SR)
        if res is None:
            continue
        _, out = res
        assert eng.show.mode == "calibrate"
        if all(c[1] < 0.05 and c[2] > 0.9 for c in out):
            whites += 1
    assert whites > 20


def test_flicker_counter_is_quiet_on_clean_music(std128, groove124):
    assert sum(std128.eng.show.jumps.values()) <= 3
    assert sum(groove124.eng.show.jumps.values()) <= 5


def test_every_theme_and_style_runs():
    x, info = synth.groove_track(128.0, bars=8)
    for theme in THEMES:
        r = Run(x, info, theme=theme, style=STYLES[len(theme) % 3])
        assert r.eng.show.theme == theme
        assert np.all((r.v >= 0) & (r.v <= 1.0001))
        if THEMES[theme]:
            hues = THEMES[theme]
            lit = r.v[:, 1] > 0.3
            # the room layer spreads the hue a little around the palette colours
            d = np.min([_hue_step(r.h[lit, 1], hh) for hh in hues], axis=0)
            assert np.median(d) < 60


def test_show_constants():
    assert set(PATTERNS) >= {"frequency", "together", "wave", "alternate", "bounce", "offbeat", "fan-out"}
    assert Show(3, 10.0).min_period > 0
