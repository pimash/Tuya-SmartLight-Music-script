"""WAV reader for all common formats, and exact block sizes."""
import struct

import numpy as np
import pytest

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
