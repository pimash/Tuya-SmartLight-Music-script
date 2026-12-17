"""Audio-invoer: live (loopback of microfoon via soundcard) of uit een bestand.

Bestanden worden in stukjes gelezen (ook een set van 2 uur past zo in weinig geheugen).
WAV (8/16/24/32-bit, float) gaat altijd; mp3, flac, m4a enz. als ffmpeg geïnstalleerd is.
"""
import os
import shutil
import struct
import subprocess
import sys
import time
import wave

import numpy as np

from . import runtime
from .runtime import log

WAV_EXT = (".wav", ".wave")


# --------------------------------------------------------------------------
# Bestanden
# --------------------------------------------------------------------------
class AudioFileError(Exception):
    pass


class WavFile:
    """Minimale RIFF/WAVE-lezer: PCM 8/16/24/32-bit en 32/64-bit float, ook WAVE_FORMAT_EXTENSIBLE."""

    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
                raise AudioFileError("geen WAV-bestand (RIFF/WAVE)")
            fmt = None
            while True:
                ch = f.read(8)
                if len(ch) < 8:
                    break
                cid, size = ch[:4], struct.unpack("<I", ch[4:])[0]
                if cid == b"fmt ":
                    fmt = f.read(size)
                    if size % 2:
                        f.read(1)
                elif cid == b"data":
                    self.data_off = f.tell()
                    self.data_len = size
                    break
                else:
                    f.seek(size + (size % 2), 1)
            if fmt is None or not hasattr(self, "data_off"):
                raise AudioFileError("WAV zonder 'fmt'- of 'data'-blok")
        tag, ch, sr, _, align, bits = struct.unpack("<HHIIHH", fmt[:16])
        if tag == 0xFFFE and len(fmt) >= 26:
            tag = struct.unpack("<H", fmt[24:26])[0]          # subformaat (eerste 2 bytes van de GUID)
        if tag not in (1, 3):
            raise AudioFileError(f"WAV-codering {tag} wordt niet ondersteund (alleen PCM en float)")
        if tag == 1 and bits not in (8, 16, 24, 32):
            raise AudioFileError(f"{bits}-bit PCM wordt niet ondersteund")
        if tag == 3 and bits not in (32, 64):
            raise AudioFileError(f"{bits}-bit float wordt niet ondersteund")
        self.float, self.bits, self.channels, self.sr = tag == 3, bits, max(1, ch), sr
        self.frame_bytes = max(align, self.channels * bits // 8)
        # sommige programma's schrijven 0 of een te grote lengte als de opname niet netjes is afgesloten
        real = os.path.getsize(path) - self.data_off
        if self.data_len == 0 or self.data_len > real:
            self.data_len = real
        self.n_frames = self.data_len // self.frame_bytes

    @property
    def duration(self):
        return self.n_frames / float(self.sr)

    def _decode(self, raw):
        n = len(raw) // self.frame_bytes
        raw = raw[:n * self.frame_bytes]
        if self.float:
            x = np.frombuffer(raw, dtype="<f4" if self.bits == 32 else "<f8").astype(np.float32)
        elif self.bits == 16:
            x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        elif self.bits == 8:
            x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
        elif self.bits == 24:
            b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
            v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
            v = np.where(v >= 1 << 23, v - (1 << 24), v)
            x = v.astype(np.float32) / 8388608.0
        else:
            x = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
        return x.reshape(-1, self.channels).mean(axis=1)

    def chunks(self, frames=65536):
        """Mono float32-stukken van (maximaal) 'frames' samples."""
        with open(self.path, "rb") as f:
            f.seek(self.data_off)
            left = self.n_frames * self.frame_bytes
            step = frames * self.frame_bytes
            while left > 0:
                raw = f.read(min(step, left))
                if not raw:
                    break
                left -= len(raw)
                yield self._decode(raw)


class FfmpegFile:
    """Elk formaat dat ffmpeg kent (mp3, flac, m4a, aiff, ...), omgezet naar mono float32."""

    def __init__(self, path, sr=44100):
        self.exe = shutil.which("ffmpeg")
        if not self.exe:
            raise AudioFileError("dit formaat kan alleen met ffmpeg (niet gevonden). Zet het om naar WAV, "
                                 "of installeer ffmpeg (https://ffmpeg.org) en zet het in je PATH")
        self.path, self.sr, self.channels = path, sr, 1
        self.duration = self._probe_duration()

    def _probe_duration(self):
        probe = shutil.which("ffprobe")
        if not probe:
            return None
        try:
            out = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of",
                                  "default=noprint_wrappers=1:nokey=1", self.path],
                                 capture_output=True, text=True, timeout=30).stdout.strip()
            return float(out)
        except Exception:
            return None

    def chunks(self, frames=65536):
        cmd = [self.exe, "-v", "error", "-nostdin", "-i", self.path, "-f", "f32le", "-ac", "1",
               "-ar", str(self.sr), "-"]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            step = frames * 4
            while True:
                raw = p.stdout.read(step)
                if not raw:
                    break
                raw = raw[:len(raw) // 4 * 4]
                yield np.frombuffer(raw, dtype="<f4").copy()
        finally:
            p.stdout.close()
            err = p.stderr.read().decode("utf-8", "replace").strip()
            p.stderr.close()
            rc = p.wait()
            if rc not in (0, None) and err:
                raise AudioFileError(f"ffmpeg: {err.splitlines()[-1]}")


def open_audio_file(path):
    if not os.path.exists(path):
        raise AudioFileError(f"bestand niet gevonden: {path}")
    if path.lower().endswith(WAV_EXT):
        try:
            return WavFile(path)
        except AudioFileError:
            if shutil.which("ffmpeg"):
                return FfmpegFile(path)
            raise
    return FfmpegFile(path)


def file_blocks(af, block):
    """Blokken van precies 'block' samples (een laatste, onvolledig blok valt weg)."""
    rest = np.zeros(0, np.float32)
    for c in af.chunks():
        if len(rest):
            c = np.concatenate([rest, c])
        n = len(c) // block * block
        for i in range(0, n, block):
            yield c[i:i + block]
        rest = c[n:]


# --------------------------------------------------------------------------
# Live
# --------------------------------------------------------------------------
class AudioSource:
    """Levert mono float32-blokken aan. Standaard: loopback van je speaker-uitgang."""

    def __init__(self, sr=44100, block=512, input_name=None, mic=False, wav_path=None, rec_path=None):
        self.sr, self.block = sr, block
        self.input_name, self.mic, self.wav_path = input_name, mic, wav_path
        self.rec_path, self._rec = rec_path, None
        self._file = None
        if wav_path:
            try:
                self._file = open_audio_file(wav_path)
            except AudioFileError as e:
                sys.exit(f"Kan {wav_path} niet lezen: {e}")
            self.sr = self._file.sr

    def blocks(self):
        src = self._file_blocks() if self._file is not None else self._live_blocks()
        for b in src:
            if self.rec_path:
                self._record(b)
            yield b
        self.close()

    def _record(self, b):
        """--opname: schrijf wat het programma hoort naar een wav (om later precies na te spelen)."""
        try:
            if self._rec is None:
                self._rec = wave.open(self.rec_path, "wb")
                self._rec.setnchannels(1)
                self._rec.setsampwidth(2)
                self._rec.setframerate(int(self.sr))
            self._rec.writeframes((np.clip(b, -1, 1) * 32767).astype(np.int16).tobytes())
        except Exception as e:
            log(f"opname-fout: {e}")
            self.rec_path = None

    def close(self):
        if self._rec is not None:
            try:
                self._rec.close()
            except Exception:
                pass
            self._rec = None

    def _file_blocks(self):
        """Bestand in echte tijd afspelen (zoals live), voor --sim --file."""
        dt = self.block / self.sr
        nxt = time.monotonic()
        try:
            for b in file_blocks(self._file, self.block):
                if not runtime.running():
                    return
                yield b
                nxt += dt
                time.sleep(max(0.0, nxt - time.monotonic()))
        except AudioFileError as e:
            print(f"\nFout bij lezen van {self.wav_path}: {e}")

    def _pick_device(self):
        import soundcard as sc
        if self.input_name:
            for m in sc.all_microphones(include_loopback=True):
                if self.input_name.lower() in m.name.lower():
                    return m
            sys.exit(f"Geen audio-apparaat gevonden met '{self.input_name}'. Zie: python lsc_dj.py audio")
        if self.mic:
            return sc.default_microphone()
        spk = sc.default_speaker()
        return sc.get_microphone(id=str(spk.name), include_loopback=True)

    def _open(self, dev, rates):
        last = None
        for sr, ch in rates:
            try:
                kw = {"samplerate": sr, "blocksize": self.block}
                if ch:
                    kw["channels"] = ch
                cm = dev.recorder(**kw)
                return cm, cm.__enter__(), sr, None
            except Exception as e:
                last = e
        return None, None, None, last

    def _live_blocks(self):
        dev = self._pick_device()
        print(f"Audio-invoer: {dev.name}")
        rates = ((self.sr, None), (48000, None), (44100, 2), (48000, 2), (96000, None))
        cm, rec, sr, err = self._open(dev, rates)
        if cm is None:
            print(f"\nKan '{dev.name}' niet openen ({err}).")
            print("Wordt de geluidskaart al door een ander programma gebruikt (bv. rekordbox via ASIO)?\n"
                  "Zet in rekordbox 'PC MASTER OUT' aan en luister naar die uitgang, of gebruik --mic.")
            sys.exit(1)
        self.sr = sr
        if sr != 44100:
            print(f"   (geluidskaart draait op {sr} Hz)")
        log(f"audio geopend: {dev.name} @ {sr} Hz")
        while runtime.running():
            try:
                d = rec.record(numframes=self.block)
                if d.ndim > 1:
                    d = d.mean(axis=1)
                yield d.astype(np.float32)
            except Exception as e:
                # audio weggevallen (kabel, driver, apparaat even weg): niet crashen, opnieuw verbinden
                log(f"audio weggevallen: {e}")
                print(f"\nAudio weggevallen ({e}); opnieuw verbinden...")
                try:
                    cm.__exit__(None, None, None)
                except Exception:
                    pass
                cm = None
                while runtime.running() and cm is None:
                    yield np.zeros(self.block, np.float32)        # licht loopt rustig door
                    time.sleep(1.0)
                    try:
                        dev = self._pick_device()
                    except SystemExit:
                        continue
                    cm, rec, sr2, err = self._open(dev, ((self.sr, None), (self.sr, 2)))
                if cm is not None:
                    log("audio weer verbonden")
                    print("Audio weer verbonden.")
        if cm is not None:
            try:
                cm.__exit__(None, None, None)
            except Exception:
                pass


def list_audio():
    import soundcard as sc
    print("Speakers (uitgangen):")
    for s in sc.all_speakers():
        print("   ", s.name)
    print("\nInvoer (gebruik een deel van de naam met --input):")
    for m in sc.all_microphones(include_loopback=True):
        tag = "[loopback]" if getattr(m, "isloopback", False) else "[microfoon]"
        print("   ", tag, m.name)
