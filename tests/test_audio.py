"""Audio: the WAV reader for all common formats, exact block sizes, finding the input, and the live sound
card (released when the show stops; on Windows COM must run in every thread that uses it)."""
import json
import os
import struct
import subprocess
import sys
import threading

import numpy as np
import pytest

import synth
from lscdj import audio
from lscdj.audio import AudioFileError, WavFile, file_blocks, open_audio_file


def write_wav(path, x, sr=44100, bits=16, fmt="pcm", channels=1, extensible=False, data_len=None):
    x = np.repeat(x[:, None], channels, axis=1) if channels > 1 else x[:, None]
    if fmt == "float":
        raw = x.astype("<f4" if bits == 32 else "<f8").tobytes()
        tag = 3
    elif bits == 8:
        raw = (np.clip(x, -1, 1) * 127 + 128).astype(np.uint8).tobytes()
        tag = 1
    elif bits == 16:
        raw = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
        tag = 1
    elif bits == 24:
        v = (np.clip(x, -1, 1) * 8388607).astype("<i4")
        raw = b"".join(int(s).to_bytes(4, "little", signed=True)[:3] for s in v.ravel())
        tag = 1
    else:
        raw = (np.clip(x, -1, 1) * 2147483647).astype("<i4").tobytes()
        tag = 1
    align = channels * bits // 8
    if extensible:
        fmt_chunk = struct.pack("<HHIIHH", 0xFFFE, channels, sr, sr * align, align, bits)
        fmt_chunk += struct.pack("<HHI", 22, bits, 0) + struct.pack("<H", tag) + b"\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71"
    else:
        fmt_chunk = struct.pack("<HHIIHH", tag, channels, sr, sr * align, align, bits)
    junk = b"LIST" + struct.pack("<I", 3) + b"abc\0"          # odd-sized chunk with a pad byte
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt_chunk)) + fmt_chunk + junk
    body += b"data" + struct.pack("<I", len(raw) if data_len is None else data_len) + raw
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", len(body)) + body)


SIG = (0.5 * np.sin(np.linspace(0, 40 * np.pi, 3000))).astype(np.float32)


@pytest.mark.parametrize("bits,fmt,tol", [(8, "pcm", 0.02), (16, "pcm", 1e-4), (24, "pcm", 1e-6), (32, "pcm", 1e-8),
                                          (32, "float", 1e-7), (64, "float", 1e-7)])
def test_formats(tmp_path, bits, fmt, tol):
    p = tmp_path / "a.wav"
    write_wav(p, SIG, bits=bits, fmt=fmt)
    w = WavFile(str(p))
    y = np.concatenate(list(w.chunks(1000)))
    assert w.sr == 44100 and len(y) == len(SIG)
    assert np.max(np.abs(y - SIG)) < tol + 1.0 / (2 ** (bits - 1))


def test_stereo_extensible_and_broken_length(tmp_path):
    p = tmp_path / "b.wav"
    write_wav(p, SIG, bits=24, channels=2, extensible=True, data_len=0)     # 0 = recording not closed properly
    w = WavFile(str(p))
    y = np.concatenate(list(w.chunks()))
    assert w.channels == 2 and len(y) == len(SIG)
    assert np.max(np.abs(y - SIG)) < 1e-5


def test_not_a_wav(tmp_path):
    p = tmp_path / "c.wav"
    p.write_bytes(b"this is not audio at all")
    with pytest.raises(AudioFileError):
        WavFile(str(p))
    with pytest.raises(AudioFileError):
        open_audio_file(str(tmp_path / "missing.wav"))


def test_blocks_are_exact(tmp_path):
    p = tmp_path / "d.wav"
    write_wav(p, SIG)
    blocks = list(file_blocks(open_audio_file(str(p)), 512))
    assert all(len(b) == 512 for b in blocks)
    assert len(blocks) == len(SIG) // 512


def test_find_input_by_name_and_kind():
    from types import SimpleNamespace

    from lscdj.audio import find_input
    devs = [SimpleNamespace(name="DDJ-FLX4 (Pioneer DJ)", isloopback=False),
            SimpleNamespace(name="Speakers (Realtek(R) Audio)", isloopback=True),
            SimpleNamespace(name="DDJ-FLX4 (Pioneer DJ)", isloopback=True)]
    sc = SimpleNamespace(all_microphones=lambda include_loopback=False: devs)
    assert find_input(sc, "ddj") is devs[0]                          # the name only: the first match
    assert find_input(sc, "DDJ-FLX4 (Pioneer DJ)", loopback=True) is devs[2]
    assert find_input(sc, "DDJ-FLX4 (Pioneer DJ)", loopback=False) is devs[0]
    assert find_input(sc, "Speakers", loopback=False) is devs[1]     # no microphone of that name: take it anyway
    assert find_input(sc, "Headset") is None


def test_stopping_live_audio_releases_the_sound_card(fake_soundcard):
    from lscdj import runtime
    from lscdj.audio import AudioSource
    runtime.reset()
    gen = AudioSource().blocks()
    b = next(gen)
    assert b.shape == (512,) and b.dtype == np.float32 and fake_soundcard.log == ["open"]
    gen.close()                                          # what the app does when the show stops
    assert fake_soundcard.log == ["open", "closed"]


def test_the_sound_card_keeps_half_a_second_for_hiccups(fake_soundcard):
    """2.2.0 asked for a buffer of one block (512 samples, 12 ms), so every hiccup on the PC lost sound and
    soundcard printed a warning for each piece."""
    from lscdj import runtime
    from lscdj.audio import AudioSource
    runtime.reset()
    gen = AudioSource().blocks()
    assert next(gen).shape == (512,)                     # the program still gets blocks of 512 samples
    gen.close()
    assert fake_soundcard.blocksizes == [22050]          # but the sound card keeps half a second for it


def test_lost_sound_is_counted_in_the_log_not_printed(fake_soundcard, monkeypatch):
    import warnings
    from lscdj import audio, runtime
    lines = []
    monkeypatch.setattr(audio, "log", lines.append)
    fake_soundcard.gaps = True
    runtime.reset()
    with warnings.catch_warnings(record=True) as shown:  # whatever would have been printed
        gen = audio.AudioSource().blocks()
        for _ in range(3):
            next(gen)
        gen.close()
    assert [str(w.message) for w in shown] == []
    assert "audio: 3 gaps in the sound (the program read the sound card too late)" in lines


def test_other_warnings_are_still_shown(fake_soundcard):
    import warnings
    from lscdj import audio
    with warnings.catch_warnings(record=True) as shown:
        warnings.simplefilter("always")
        audio.load_soundcard()
        audio.load_soundcard()                           # a second load adds no second layer
        hook = warnings.showwarning
        audio.load_soundcard()
        assert warnings.showwarning is hook
        before = audio._gaps
        warnings.warn("data discontinuity in recording", RuntimeWarning)
        warnings.warn("something else", UserWarning)
    assert audio._gaps == before + 1
    assert [str(w.message) for w in shown] == ["something else"]


def test_the_audio_input_is_named_once(fake_soundcard, monkeypatch, capsys):
    from lscdj import audio, runtime
    monkeypatch.setattr(audio, "_announced", None)
    runtime.reset()
    for _ in range(2):                                   # two shows on the same input
        gen = audio.AudioSource().blocks()
        next(gen)
        gen.close()
    assert capsys.readouterr().out == "Audio input: Speakers (Fake Audio)\n"


def test_an_input_that_cannot_be_opened_is_not_named(fake_soundcard, monkeypatch, capsys):
    from lscdj import audio, runtime
    monkeypatch.setattr(audio, "_announced", None)
    fake_soundcard.busy = True                           # e.g. rekordbox uses it through ASIO
    runtime.reset()
    with pytest.raises(SystemExit, match=r"Cannot open 'Speakers \(Fake Audio\)'"):
        next(audio.AudioSource().blocks())
    assert "Audio input" not in capsys.readouterr().out


def _com_apartment():
    """Windows: COM's mode in this thread: "single", "multi", "implicit multi" or "none"."""
    import ctypes
    kind, qualifier = ctypes.c_int(), ctypes.c_int()
    hr = ctypes.windll.ole32.CoGetApartmentType(ctypes.byref(kind), ctypes.byref(qualifier))
    if hr != 0:
        return "none"
    if kind.value == 1:                                  # APTTYPE_MTA
        return "implicit multi" if qualifier.value == 1 else "multi"
    return "single" if kind.value in (0, 3) else str(kind.value)   # APTTYPE_STA, APTTYPE_MAINSTA


def _in_new_thread(fn):
    out = []
    th = threading.Thread(target=lambda: out.append(fn()))
    th.start()
    th.join()
    return out[0]


@pytest.mark.skipif(os.name != "nt", reason="COM only exists on Windows")
def test_com_modes_on_windows():
    from lscdj.app import in_sta_thread
    from lscdj.audio import windows_audio

    def with_audio():
        with windows_audio():
            return _com_apartment()
    assert _in_new_thread(with_audio) == "multi"         # what soundcard needs, in any thread
    assert _in_new_thread(lambda: in_sta_thread(_com_apartment)) == "single"   # the file dialog and Explorer


SOUNDCARD_IN_THREADS = r'''
import json, sys, threading
sys.path.insert(0, sys.argv[1])
from lscdj.audio import windows_audio

out = {}

def settings_page():
    import soundcard  # noqa: F401  (soundcard starts COM in this thread only)

def show(key, fixed):
    import soundcard as sc
    try:
        if fixed:
            with windows_audio():
                sc.all_microphones(include_loopback=True)
        else:
            sc.all_microphones(include_loopback=True)
        out[key] = "ok"
    except Exception as e:
        out[key] = repr(e)

for target, args in ((settings_page, ()), (show, ("without", False)), (show, ("with", True))):
    th = threading.Thread(target=target, args=args)
    th.start()
    th.join()
print(json.dumps(out))
'''


@pytest.mark.skipif(os.name != "nt", reason="COM only exists on Windows")
def test_sound_card_works_in_every_thread_on_windows():
    """The bug of 2.1.0: soundcard was imported in a thread that had ended (the Settings page or the check), and
    the show's thread then got "Error 0x800401f0". In a fresh Python, where nothing has started COM yet."""
    pytest.importorskip("soundcard")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, "-c", SOUNDCARD_IN_THREADS, root], capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert "0x800401f0" in out["without"], out           # the error as it happened
    assert "0x800401f0" not in out["with"], out          # (no sound card on a test server is fine)


def test_mp3_with_the_ffmpeg_of_the_package(tmp_path, monkeypatch):
    """Without ffmpeg on the PC, the one of imageio-ffmpeg is used (it has no ffprobe for the length)."""
    pytest.importorskip("imageio_ffmpeg")
    monkeypatch.setattr(audio.shutil, "which", lambda name: None)
    synth.write_wav(str(tmp_path / "a.wav"), np.sin(np.arange(44100 * 2) * 0.05) * 0.5)
    subprocess.run([audio.ffmpeg_exe(), "-v", "error", "-i", str(tmp_path / "a.wav"), str(tmp_path / "a.mp3")], check=True)
    f = audio.open_audio_file(str(tmp_path / "a.mp3"))
    assert abs(f.duration - 2.0) < 0.1
    x = np.concatenate(list(f.chunks()))
    assert abs(len(x) / f.sr - 2.0) < 0.1 and 0.4 < np.abs(x).max() < 0.6
