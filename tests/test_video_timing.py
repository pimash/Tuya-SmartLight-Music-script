"""The timing from a phone video: real video files of simulated lamps with a known delay (see film.py)."""
import film
import numpy as np
import pytest

from lscdj import video_timing as vt
from lscdj.audio import ffmpeg_exe

pytestmark = pytest.mark.skipif(not ffmpeg_exe(), reason="needs ffmpeg (pip install imageio-ffmpeg)")
OK_MS = 25


@pytest.fixture(scope="module")
def show():
    """The timing test over a 128 BPM track, with the timing at 100 ms."""
    x = film.track(128.0, bars=22)
    return (x, *film.play_show(x, 100.0))


def error_ms(result, delay, fade=0.08):
    return result["latency_ms"] - 1000.0 * (delay + film.half_rise(fade))


@pytest.mark.parametrize("name, kw", [
    ("a.mp4", dict(delay=0.24, jitter=0.02)),
    ("handheld.mp4", dict(delay=0.18, shake=0.5, other_light=1.0, fps=29.97)),
    ("slow.mov", dict(delay=0.33, fade=0.2, sound_late=0.25)),           # iPhone: .mov, streams that start apart
    ("fast.mp4", dict(delay=0.05, fade=0.02, fps=59.94, dur=8.0)),
    ("three.mp4", dict(delay=0.25, lamp_delays=(-0.02, 0.0, 0.02))),
])
def test_the_delay_of_the_lamps_is_measured(show, tmp_path, name, kw):
    x, memory, cmds = show
    r = vt.measure(str(film.film(tmp_path / name, x, cmds, 20.3, **kw)), memory)
    assert abs(error_ms(r, kw["delay"], kw.get("fade", 0.08))) <= OK_MS
    assert r["flashes"] >= 10 and r["spread_ms"] < 30 and abs(r["bpm"] - 128.0) < 0.5


@pytest.mark.parametrize("bpm, before, delay", [(122.0, 0.0, 0.30), (140.0, 330.0, 0.12), (128.0, 380.0, 0.28)])
def test_it_does_not_matter_what_the_timing_was(tmp_path, bpm, before, delay):
    x = film.track(bpm, bars=17, seed=3)
    memory, cmds = film.play_show(x, before)
    r = vt.measure(str(film.film(tmp_path / "v.mp4", x, cmds, 17.0, delay=delay)), memory)
    assert abs(error_ms(r, delay)) <= OK_MS


def test_after_setting_it_the_light_is_on_the_kick(show, tmp_path):
    """Measure, set, film again: the second video says the same."""
    x, memory, cmds = show
    first = vt.measure(str(film.film(tmp_path / "1.mp4", x, cmds, 20.3, delay=0.26)), memory)["latency_ms"]
    memory, cmds = film.play_show(x, first)
    again = vt.measure(str(film.film(tmp_path / "2.mp4", x, cmds, 21.1, delay=0.26)), memory)["latency_ms"]
    assert abs(again - first) <= 12


def test_the_timing_changed_during_the_video(tmp_path):
    x = film.track(128.0, bars=17)
    memory, cmds = film.play_show(x, 100.0, change=(22.0, 180.0))
    r = vt.measure(str(film.film(tmp_path / "v.mp4", x, cmds, 17.0, delay=0.24)), memory)
    assert abs(error_ms(r, 0.24)) <= OK_MS


def test_videos_that_can_not_be_used(show, tmp_path):
    x, memory, cmds = show

    def why(memory=memory, x=x, cmds=cmds, **kw):
        with pytest.raises(vt.VideoError) as e:
            vt.measure(str(film.film(tmp_path / "v.mp4", x, cmds, 20.3, **kw)), memory)
        return str(e.value)
    assert "no sound" in why(sound=False)
    assert "no sound" in why(room=lambda x, sr: np.zeros(len(x), np.float32))
    assert "too short" in why(dur=3.0)
    assert "not recognised" in why(room=lambda x, sr: film.room_sound(film.track(125.0, 22, 0.1, seed=99), sr))
    assert "No flashes" in why(cmds=[(0.0, 0.0)])
    assert "No flashes" in why(cmds=[(0.0, 0.0)], other_light=1.0, shake=0.5)
    (tmp_path / "no.mp4").write_bytes(b"this is not a video" * 100)
    with pytest.raises(vt.VideoError, match="can't be read"):
        vt.measure(str(tmp_path / "no.mp4"), memory)


def test_without_the_timing_test_or_a_beat(tmp_path):
    x = film.track(128.0, bars=17)
    memory, cmds = film.play_show(x, 100.0, calib=False)
    video = str(film.film(tmp_path / "v.mp4", x, cmds, 17.0))
    with pytest.raises(vt.VideoError, match="Switch on the timing test"):
        vt.measure(video, memory)


def test_the_memory_keeps_the_last_minutes():
    m = vt.ShowMemory(48000, 512)
    assert m.sr == 12000 and vt.ShowMemory(44100, 512).sr == 11025 and vt.ShowMemory(96000, 512).sr == 12000
    m.ring = np.zeros(1000, np.int16)

    class Clock:
        last_fired, period = None, None

    class Engine:
        class an:
            clock, lead = Clock, 0.1

        class show:
            calib = True
    for k in range(30):
        m.add(np.full(512, k / 100.0, np.float32), {"tick": False}, Engine)
    t0, x = m.sound()
    assert len(x) == 1000 and abs(t0 - (30 * 128 - 1000) / 12000) < 1e-9
    assert abs(x[-1] - 0.29) < 1e-3 and abs(x[-129] - 0.28) < 1e-3 and np.all(np.diff(x) >= 0)
