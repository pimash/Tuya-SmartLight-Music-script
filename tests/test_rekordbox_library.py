"""rekordbox: reading the library and the analysis files, recognising tracks by their sound, and what the show does
with it. With a synthetic library (fake_rekordbox.py) and synthetic music."""
import hashlib
import os
import struct

import numpy as np
import pytest

import fake_rekordbox as fake
import synth
from lscdj import rekordbox_anlz as anlz
from lscdj import runtime
from lscdj.engine import Engine
from lscdj.envelope import LiveWave, tempo
from lscdj.rekordbox_db import LibraryError, RekordboxDb, default_folder
from lscdj.rekordbox_follow import Follower
from lscdj.rekordbox_library import Library, key_name
from lscdj.rekordbox_plan import BREAKDOWN, BUILDUP, NORMAL, Plan
from lscdj.rekordbox_sync import GRID_DELAY, RekordboxSync, from_settings

SR = synth.SR
BEAT = 60.0 / 128.0
DROP = fake.DROP_BEAT * BEAT


@pytest.fixture(scope="module")
def music():
    """Three tracks that differ only in their percussion (that is hard enough)."""
    return {f"100{i}": fake.track(i, 128.0) for i in range(1, 4)}


@pytest.fixture(scope="module")
def folder(tmp_path_factory, music):
    lib = fake.Library(tmp_path_factory.mktemp("rekordbox"))
    for i, (track, (x, info)) in enumerate(music.items()):
        lib.add(track, f"Track {i + 1}", x, info, fake.PHRASES, key=["Am", "8B", "Bbm"][i])
    lib.save()
    lib.close()
    return lib.folder


@pytest.fixture
def library(folder, in_tmp):
    lib = Library(folder)
    lib.update_index()
    yield lib
    lib.close()


# ----------------------------------------------------------------------------- database
def test_database_and_live_changes(tmp_path, music):
    lib = fake.Library(tmp_path / "rb")
    x, info = music["1001"]
    lib.add("1001", "One", x[:SR * 20], info, [(0, 1)])
    lib.save(checkpoint=True)
    files = [os.path.join(lib.folder, n) for n in ("master.db", "master.db-wal")]
    before = [hashlib.sha256(open(f, "rb").read()).hexdigest() for f in files]
    db = RekordboxDb(lib.folder)
    assert [t["title"] for t in db.tracks()] == ["One"]
    t = db.tracks()[0]
    assert t["bpm"] == 128.0 and t["key"] == "Am" and t["artist"] == "Test" and t["anlz"].endswith("ANLZ0000.DAT")
    assert db.refresh() is False                              # nothing changed
    assert [hashlib.sha256(open(f, "rb").read()).hexdigest() for f in files] == before      # only read
    # what rekordbox writes while it runs is only in the write-ahead log
    lib.played("1001", "2026-12-27 20:00:00.000 +00:00")
    lib.cue("1001", 7.5, " Drop ")
    lib.save()
    assert db.refresh() is True
    assert [h["track"] for h in db.history()] == ["1001"]
    assert db.cues() == [{"track": "1001", "seconds": 7.5, "hot": 1, "name": "Drop"}]
    # half a transaction at the end of the log (rekordbox is just writing) is left out
    lib.played("1001", "2026-12-27 20:05:00.000 +00:00")
    lib.save()
    with open(files[1], "r+b") as f:
        f.truncate(os.path.getsize(files[1]) - 100)
    db.refresh()
    assert len(db.history()) == 1
    db.close()
    lib.close()


def test_unusable_libraries_say_what_is_wrong(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    assert default_folder() is None
    with pytest.raises(LibraryError, match="No rekordbox library was found"):
        Library(None)
    with pytest.raises(LibraryError, match="was not found in"):
        Library(str(tmp_path / "nothing"))
    (tmp_path / "master.db").write_bytes(b"SQLite format 3\0" + bytes(8192))
    with pytest.raises(LibraryError, match="not a rekordbox 6 or 7 library"):
        Library(str(tmp_path))
    (tmp_path / "master.db").write_bytes(os.urandom(8192))
    with pytest.raises(LibraryError, match="could not be opened"):
        Library(str(tmp_path))


# ----------------------------------------------------------------------------- analysis files
def test_analysis_files(folder, library, music, tmp_path):
    dat, ext, wave = library._files("1001")
    times, bib, bpm = anlz.beat_grid(dat)
    assert np.allclose(times[:3], [0, BEAT, 2 * BEAT], atol=0.001) and list(bib[:5]) == [0, 1, 2, 3, 0] and bpm[0] == 128
    mood, rows, end = anlz.phrases(ext)
    assert mood == 1 and [r[:2] for r in rows][:3] == [(0, "Intro"), (32, "Up"), (96, "Down")] and end == len(times)
    points = anlz.waveform(wave)
    assert points.shape[1] == 3 and abs(len(points) / 150.0 - len(music["1001"][0]) / SR) < 0.05
    # exported files have scrambled phrases
    raw = open(ext, "rb").read()
    i = raw.index(b"PSSI")
    n = struct.unpack(">H", raw[i + 16:i + 18])[0]
    mask = bytes.fromhex("CBE1EEFAE5EEADEEE9D2E9EBE1E9F3E8E9F4E1")
    body = bytes(b ^ ((mask[k % len(mask)] + n) & 0xFF) for k, b in enumerate(raw[i + 18:]))
    masked = tmp_path / "masked.EXT"
    masked.write_bytes(raw[:i + 18] + body)
    assert anlz.phrases(str(masked))[1] == rows
    # damaged or missing files are "no analysis", not an error
    broken = tmp_path / "broken"
    for size in (0, 10, 40, 200):
        broken.write_bytes(open(dat, "rb").read()[:size])
        assert anlz.beat_grid(str(broken)) is None and anlz.waveform(str(broken)) is None
    assert anlz.beat_grid(str(tmp_path / "nothing")) is None


def test_key_names():
    assert [key_name(k) for k in ("Am", "Abm", "8A", "8B", "1m", "1d", "12A", "Db", "F#m", "", None, "??")] == \
        ["Am", "G#m", "Am", "C", "Am", "C", "C#m", "C#", "F#m", None, None, None]


# ----------------------------------------------------------------------------- plan
def test_plan_finds_the_drop_and_what_leads_up_to_it(library):
    plan = library.plan("1001")
    assert list(plan.drops) == [fake.DROP_BEAT]
    assert plan.next_drop(100) == fake.DROP_BEAT and plan.next_drop(fake.DROP_BEAT) is None
    assert plan.state[50] == NORMAL and plan.state[110] == BREAKDOWN and plan.state[150] == BUILDUP
    assert plan.build[129] < 0.2 < 0.9 < plan.build[159] and plan.quiet[159]
    assert plan.phrase_name(40) == "Up" and plan.to_boundary(94) == 2 and plan.to_boundary(96) == 0
    assert plan.energy[60] > plan.energy[110] and plan.energy[170] > 0.62
    assert plan.key == "Am" and library.plan("1002").key == "C"


def test_a_cue_with_a_name_overrules_the_analysis(library):
    base = library.plan("1001")
    args = base.times, base.bib, base.bpm, anlz.phrases(library._files("1001")[1]), \
        anlz.waveform(library._files("1001")[2])
    assert not Plan(*args, cues=[(DROP + 0.01, "No  Drop")]).drops
    assert set(Plan(*args, cues=[(32 * BEAT, "DROP")]).drops) == {32, fake.DROP_BEAT}
    assert set(Plan(*args, cues=[(32 * BEAT, "nice drop")]).drops) == {fake.DROP_BEAT}
    assert Plan(*args[:3]).drops == {}                         # a beat grid alone is fine too


# ----------------------------------------------------------------------------- index
def test_index_is_kept_and_only_changes_are_read(folder, in_tmp):
    lib = Library(folder)
    assert lib.summary()["new"] == 3
    seen = []
    assert lib.update_index(lambda done, total: seen.append((done, total))) == 3 and seen[-1] == (3, 3)
    lib.close()
    again = Library(folder)
    assert again.read_index() and again.summary() == {"folder": folder, "tracks": 3, "ready": 3, "new": 0, "missing": 0}
    assert again.update_index() == 0
    assert np.array_equal(again.index.data, lib.index.data)
    wave = again._files("1002")[2]
    os.utime(wave, (1e9, 1e9))                                 # analyzed again
    assert again.summary()["new"] == 1 and again.update_index() == 1
    os.rename(wave, wave + ".away")                            # never analyzed (or an old analysis)
    try:
        assert again.summary()["missing"] == 1
        again.update_index()
        assert again.index.ids == ["1001", "1003"] and again.load("1002") is None
    finally:
        os.rename(wave + ".away", wave)
    again.close()
    (in_tmp / "rekordbox_index.npz").write_bytes(b"rubbish")
    third = Library(folder)
    assert not third.read_index() and third.update_index() == 3
    third.close()


# ----------------------------------------------------------------------------- recognising
def test_track_and_position_are_recognised_at_another_tempo(library, music):
    x = fake.faster(music["1002"][0], 1.03)
    f = Follower(SR, library.index, library.load)
    first = None
    errors = []
    for i in range(0, SR * 60, SR // 2):
        f.feed(0.1 * x[i:i + SR // 2])
        f.work()
        if f.lead is not None:
            now = f.live.seconds
            first = first or now
            assert f.lead.track == "1002"
            if now > first + 5.0:
                errors.append(abs(f.lead.at(now) - now * 1.03))
    assert first < 25.0 and max(errors) < 0.03 and abs(f.lead.rate - 1.03) < 0.002


def test_music_that_is_not_in_the_library_is_not_recognised(library):
    x, _ = fake.track(99, 128.0)
    f = Follower(SR, library.index, library.load)
    for i in range(0, SR * 45, SR // 2):
        f.feed(x[i:i + SR // 2])
        f.work()
        assert f.lead is None


def test_tempo_does_not_depend_on_the_volume(music):
    for gain in (0.01, 1.0, 5.0):
        w = LiveWave(SR)
        w.feed(gain * music["1001"][0][SR * 20:SR * 35])
        assert abs(tempo(w.last(14))[0] - 128.0) < 0.5


def test_wrong_tempo_of_the_kick_detection_is_corrected(music):
    from lscdj.analysis import Analyzer
    x = music["1001"][0]
    an = Analyzer()
    for i in range(0, SR * 40, 512):
        ev = an.process(x[i:i + 512])
        if abs(ev["t"] - 20.0) < 0.006:                        # locked on to a bassline at 4/3 of the tempo
            an.bpm = an.tempo_anchor = 170.7
            an.clock.period = 60.0 / an.bpm
    assert abs(ev["bpm"] - 128.0) < 1.0


# ----------------------------------------------------------------------------- the show
class Played:
    def __init__(self, folder, x, latency=100.0, **kw):
        runtime.set_logging(False)
        self.sync = RekordboxSync(lambda: Library(folder), SR, threaded=False)
        eng = self.eng = Engine(SR, 512, 3, latency, now=0.0, rbx=self.sync, max_events=None, log_events=False, **kw)
        self.rows = []
        for i in range(0, len(x) - 512, 512):
            ev, _ = eng.step(x[i:i + 512], (i + 512) / SR)
            self.rows.append(dict(ev, rbx=eng.rbx_on, mode=eng.show.mode))
        assert not eng.errors
        self.sync.close()

    def times(self, key, start=0.0):
        return np.array([r["t"] for r in self.rows if r[key] and r["t"] >= start])


@pytest.fixture(scope="module")
def played(folder, music, tmp_path_factory):
    cwd = os.getcwd()
    os.chdir(tmp_path_factory.mktemp("show"))
    try:
        return Played(folder, music["1001"][0])
    finally:
        os.chdir(cwd)


def test_drop_is_sent_ahead_on_the_beat_rekordbox_gives(played):
    drops = played.times("drop")
    assert len(drops) == 1
    lead = 0.125                                               # 100 ms latency + 25 ms attack
    assert abs(drops[0] + lead - (DROP + GRID_DELAY)) < 0.03
    ev = next(r for r in played.rows if r["drop"])
    assert ev["drop_kind"] == "rekordbox" and ev["downbeat"] and ev["phrase_start"] and ev["bar_pos"] == 0


def test_beats_bars_and_states_come_from_rekordbox(played):
    on = played.times("rbx")
    assert on[0] < 25.0 and len(on) > 0.9 * sum(r["t"] > on[0] for r in played.rows[:int(118 * SR / 512)])
    ticks = np.array([r["t"] for r in played.rows if r["tick"] and r["rbx"] and r["t"] < 118])
    off = (ticks + 0.125 - GRID_DELAY + BEAT / 2) % BEAT - BEAT / 2
    assert np.abs(off).max() < 0.035 and np.all(np.diff(ticks) > 0.8 * BEAT)
    at = {int(r["t"] * 10): r for r in played.rows}
    assert at[600]["bar_pos"] == 0 or at[600]["state"] == "buildup"
    assert at[500]["state"] == "breakdown" and at[700]["state"] == "buildup" and at[800]["state"] == "drop"
    assert at[735]["score"] > 0.9 and at[735]["bar_pos"] == 7       # the last bar: countdown
    assert at[400]["key_name"] == "Am" and at[400]["grooving"] and not at[550]["grooving"]
    assert [e["text"] for e in played.eng.events if e["kind"] == "track"] == ["track: Test - Track 1"]
    info = played.eng.snapshot()["rekordbox"]
    assert info["ready"] and not info["error"]


def test_drop_is_withdrawn_when_the_bass_stays_away(folder, music, in_tmp):
    x = music["1001"][0].copy()
    a, b = int((DROP - 0.1) * SR), int((DROP + 8 * BEAT) * SR)
    f = np.fft.rfftfreq(b - a, 1.0 / SR)
    x[a:b] = np.fft.irfft(np.fft.rfft(x[a:b]) * (f > 250.0), b - a)      # the DJ keeps the bass out
    p = Played(folder, x[int(30 * SR):int((DROP + 10) * SR)])
    assert len(p.times("drop")) >= 1 and len(p.times("drop_cancel")) == 1
    assert 0.3 < p.times("drop_cancel")[0] - p.times("drop")[0] < 1.0


def test_bass_taken_out_by_the_dj_is_followed(folder, music, in_tmp):
    x = music["1001"][0].copy()
    a, b = int(36 * BEAT * SR), int(60 * BEAT * SR)
    f = np.fft.rfftfreq(b - a, 1.0 / SR)
    x[a:b] = np.fft.irfft(np.fft.rfft(x[a:b]) * (f > 250.0), b - a)
    p = Played(folder, x[:int(80 * BEAT * SR)])
    quiet = [r["grooving"] for r in p.rows if 42 * BEAT < r["t"] < 58 * BEAT]
    assert np.mean(quiet) < 0.3
    assert any(r["grooving"] for r in p.rows if 64 * BEAT < r["t"] < 70 * BEAT)


def test_unknown_music_gives_exactly_the_show_of_the_sound_alone(folder, in_tmp):
    x, _ = fake.track(99, 126.0)
    x = x[:SR * 60]
    p = Played(folder, x)
    alone = Engine(SR, 512, 3, 100.0, now=0.0, log_events=False)
    for i, r in zip(range(0, len(x) - 512, 512), p.rows):
        ev, _ = alone.step(x[i:i + 512], (i + 512) / SR)
        assert not r["rbx"] and all(ev[k] == r[k] for k in ("tick", "beat", "state", "drop", "bpm", "bar_pos", "energy"))


def test_live_in_a_thread_with_the_history(tmp_path, music, in_tmp):
    """The live way: a thread listens; a track that rekordbox adds to its history is recognised with less proof."""
    import time
    from datetime import datetime, timezone
    rb = fake.Library(tmp_path / "rb")
    for i, (track, (x, info)) in enumerate(music.items()):
        rb.add(track, f"Track {i + 1}", x, info, fake.PHRASES)
    rb.save()
    s = from_settings({"rekordbox_folder": rb.folder}, SR)
    try:
        for _ in range(200):
            if s.info()["ready"]:
                break
            time.sleep(0.05)
        assert s.info()["ready"] and s.info()["track"] is None
        rb.played("1003", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.000 +00:00"))
        rb.save()
        x = music["1003"][0]
        for i in range(0, SR * 60, 4410):
            s.feed(x[i:i + 4410], (i + 4410) / SR)
            if s.playing and "1003" in s.follower.hints:
                break
            time.sleep(0.01)
        assert s.playing and s.playing[0].track == "1003" and "1003" in s.follower.hints
    finally:
        s.close()
        rb.close()
    assert not s._thread.is_alive()


def test_switched_off_or_without_a_library(in_tmp, monkeypatch):
    monkeypatch.setenv("APPDATA", str(in_tmp))
    monkeypatch.setenv("HOME", str(in_tmp))
    assert from_settings({"rekordbox": False}, SR) is None
    s = from_settings({}, SR)
    import time
    for _ in range(100):
        if s.info()["error"]:
            break
        time.sleep(0.02)
    assert "No rekordbox library was found" in s.info()["error"] and not s.info()["active"]
    s.close()
