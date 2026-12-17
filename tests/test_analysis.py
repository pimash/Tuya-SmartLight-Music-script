"""Beat, tempo, drop and key detection on synthetic DJ tracks with known ground truth."""
import numpy as np
import pytest

import synth
from conftest import BLOCK, SR, Run


@pytest.mark.parametrize("fixture,bpm", [("std128", 128.0), ("std122c", 122.0), ("tricks126", 126.0),
                                         ("groove124", 124.0)])
def test_tempo(request, fixture, bpm):
    r = request.getfixturevalue(fixture)
    grooving = np.isin(r.modes, ["groove", "drop"]) & (r.bpm > 0)
    assert grooving.mean() > 0.3
    assert abs(np.median(r.bpm[grooving]) - bpm) < 0.3


def test_beats_land_on_the_kicks(groove124):
    """Nearly every real kick is detected, about 20 ms after its start (the light is sent ahead to cover that)."""
    true = np.array([b for b in groove124.info["beats"] if b > 8.0])
    det = groove124.t[groove124.beats]
    dist = np.array([np.min(np.abs(det - b)) for b in true])
    assert np.mean(dist < 0.06) > 0.9
    offs = np.array([det[np.argmin(np.abs(det - b))] - b for b in true])
    assert 0.0 <= np.median(offs) <= 0.04


@pytest.mark.parametrize("fixture", ["std128", "std122c"])
def test_drop_after_buildup(request, fixture):
    r = request.getfixturevalue(fixture)
    truth = r.info["drops"][0]
    assert len(r.drops) == 1
    assert abs(r.drops[0] - truth) < 0.5
    bu = [e["t"] for e in r.events if e["kind"] == "mode" and e["text"] == "buildup"]
    assert bu and truth - 16.0 < bu[0] < truth             # the buildup was seen before the drop


def test_no_drop_in_a_steady_groove(groove124):
    assert groove124.drops == []


def test_bass_back_after_eq_kill_counts_as_drop(tricks126):
    """4 bars without bass (EQ), then the bass returns: the light hits like a drop (kind 'return')."""
    eq_end = [s for s in tricks126.info["sections"] if s[0] == "eq_bass_out"][0][2]
    assert any(abs(t - eq_end) < 0.5 for t in tricks126.drops)


@pytest.mark.xfail(strict=True, reason="known limitation (also in v1.0.0): a drop right after a kick-roll "
                                       "buildup (1/4 -> 1/16 kicks) is missed; needs real recordings to tune")
def test_drop_after_kick_roll_buildup(tricks126):
    truth = tricks126.info["drops"][0]
    assert any(abs(t - truth) < 0.5 for t in tricks126.drops)


@pytest.mark.parametrize("fixture,keys", [("std128", {"Am", "C"}), ("std122c", {"C", "Am"})])
def test_key(request, fixture, keys):
    """Relative major/minor share all notes, so either one is accepted."""
    r = request.getfixturevalue(fixture)
    known = [k for k in r.keys if k != "--"]
    vals, counts = np.unique(known, return_counts=True)
    assert vals[np.argmax(counts)] in keys


def test_silence_is_quiet():
    r = Run(np.zeros(SR * 8, np.float32), {})
    assert not r.beats.any()
    assert r.drops == []
    assert np.all(r.v[-50:] < 0.35)


def test_block_size_of_the_live_audio():
    assert BLOCK == 512 and SR == 44100        # 11.6 ms per frame; the timing constants assume this
    x, _ = synth.groove_track(128.0, bars=4)
    assert len(x) > SR * 8
