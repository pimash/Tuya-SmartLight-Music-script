"""Audio input: live (loopback or microphone via soundcard) or from a file.

Files are read in chunks (so even a 2-hour set fits in little memory).
WAV (8/16/24/32-bit, float) always works; mp3, flac, m4a etc. when ffmpeg is installed.
"""
import contextlib
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import warnings
import wave

import numpy as np

from . import runtime
from .runtime import log

WAV_EXT = (".wav", ".wave")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)     # Windows: no black window for ffmpeg


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------
class AudioFileError(Exception):
    pass


class WavFile:
    """Minimal RIFF/WAVE reader: PCM 8/16/24/32-bit and 32/64-bit float, also WAVE_FORMAT_EXTENSIBLE."""

    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
                raise AudioFileError("not a WAV file (RIFF/WAVE)")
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
                raise AudioFileError("WAV without a 'fmt' or 'data' chunk")
        tag, ch, sr, _, align, bits = struct.unpack("<HHIIHH", fmt[:16])
        if tag == 0xFFFE and len(fmt) >= 26:
            tag = struct.unpack("<H", fmt[24:26])[0]          # sub-format (first 2 bytes of the GUID)
        if tag not in (1, 3):
            raise AudioFileError(f"WAV encoding {tag} is not supported (only PCM and float)")
        if tag == 1 and bits not in (8, 16, 24, 32):
            raise AudioFileError(f"{bits}-bit PCM is not supported")
        if tag == 3 and bits not in (32, 64):
            raise AudioFileError(f"{bits}-bit float is not supported")
        self.float, self.bits, self.channels, self.sr = tag == 3, bits, max(1, ch), sr
        self.frame_bytes = max(align, self.channels * bits // 8)
        # some programs write 0 or a too large length when a recording was not closed properly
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
        """Mono float32 chunks of (at most) 'frames' samples."""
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


def ffmpeg_exe():
    """Path of ffmpeg: the one on this PC, else the one that comes with the package imageio-ffmpeg. None without."""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:                         # not installed, or without a program for this computer
        return None


class FfmpegFile:
    """Any format ffmpeg knows (mp3, flac, m4a, aiff, ...), converted to mono float32."""

    def __init__(self, path, sr=44100):
        self.exe = ffmpeg_exe()
        if not self.exe:
            raise AudioFileError("this format needs ffmpeg (not found). Start LSC DJ Sync again while this PC is online "
                                 "(it installs what is missing), or convert the file to WAV")
        self.path, self.sr, self.channels = path, sr, 1
        self.duration = self._probe_duration()

    def _probe_duration(self):
        probe = shutil.which("ffprobe")
        if not probe:
            return self._duration_from_ffmpeg()
        try:
            out = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of",
                                  "default=noprint_wrappers=1:nokey=1", self.path],
                                 capture_output=True, text=True, timeout=30,
                                 creationflags=NO_WINDOW).stdout.strip()
            return float(out)
        except Exception:
            return None

    def _duration_from_ffmpeg(self):
        """The package imageio-ffmpeg has no ffprobe, but ffmpeg itself prints the length too."""
        try:
            err = subprocess.run([self.exe, "-hide_banner", "-nostdin", "-i", self.path], capture_output=True, timeout=30,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stderr
            h, m, s = re.search(rb"Duration: (\d+):(\d+):([\d.]+)", err).groups()
            return int(h) * 3600 + int(m) * 60 + float(s)
        except Exception:
            return None

    def chunks(self, frames=65536):
        cmd = [self.exe, "-v", "error", "-nostdin", "-i", self.path, "-f", "f32le", "-ac", "1",
               "-ar", str(self.sr), "-"]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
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
        raise AudioFileError(f"file not found: {path}")
    if path.lower().endswith(WAV_EXT):
        try:
            return WavFile(path)
        except AudioFileError:
            if ffmpeg_exe():
                return FfmpegFile(path)
            raise
    return FfmpegFile(path)


def file_blocks(af, block):
    """Blocks of exactly 'block' samples (a last, incomplete block is dropped)."""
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
BUFFER_SECONDS = 0.5    # sound the sound card holds for the program; shorter hiccups on the PC lose nothing

_gaps = 0               # pieces of sound the sound card had to drop because the program read it too late
_announced = None       # the audio input last named in the window


def load_soundcard():
    """Import soundcard (ImportError when it is missing) and keep its gap warnings out of the window.

    soundcard prints "data discontinuity in recording" (two lines) for every piece of sound that was lost
    because the program read the sound card too late, so a few hiccups flood the window. Those are counted
    instead (every show writes the total to lsc_dj.log). Other warnings are shown as usual.
    """
    import soundcard
    show = warnings.showwarning
    if not getattr(show, "counts_gaps", False):
        def showwarning(message, category, filename, lineno, file=None, line=None):
            global _gaps
            if "data discontinuity" in str(message):
                _gaps += 1
                return
            show(message, category, filename, lineno, file, line)
        showwarning.counts_gaps = True
        warnings.showwarning = showwarning
    return soundcard


def buffer_frames(sr):
    return int(sr * BUFFER_SECONDS)


@contextlib.contextmanager
def windows_audio():
    """Keep Windows' COM running in this thread while it uses the sound card. Elsewhere this does nothing.

    soundcard reaches Windows audio through COM. It starts COM only in the thread that imports it, and COM
    stops again when that thread ends. The app uses the sound card from several threads (the Settings page,
    the check, the show), so without this the next thread fails with "Error 0x800401f0" (COM not started).
    """
    if os.name != "nt":
        yield
        return
    import ctypes
    import importlib
    try:
        importlib.import_module("soundcard")  # first: its import starts COM itself, and fails if this thread did
    except Exception:
        pass                                  # not installed or broken: the code that needs it reports that
    ole32 = ctypes.windll.ole32
    hr = ole32.CoInitializeEx(None, 0)        # 0 = COINIT_MULTITHREADED, the same mode as soundcard
    try:
        yield
    finally:
        if hr in (0, 1):                      # S_OK or S_FALSE: every start needs its own stop
            ole32.CoUninitialize()


def find_input(sc, name, loopback=None):
    """The audio input whose name contains `name`; with `loopback` True/False only that kind (if there is one).

    On Windows a loopback input has the name of its output, and a USB controller can have an output and a
    microphone with the same name, so the app also remembers which kind was chosen.
    """
    devs = [m for m in sc.all_microphones(include_loopback=True) if name.lower() in m.name.lower()]
    if loopback is not None:
        same = [m for m in devs if bool(getattr(m, "isloopback", False)) == bool(loopback)]
        devs = same or devs
    exact = [m for m in devs if m.name.lower() == name.lower()]
    return (exact or devs or [None])[0]


class AudioSource:
    """Delivers mono float32 blocks. Default: loopback of your speaker output."""

    def __init__(self, sr=44100, block=512, input_name=None, mic=False, wav_path=None, rec_path=None,
                 input_loopback=None):
        self.sr, self.block = sr, block
        self.input_name, self.mic, self.wav_path = input_name, mic, wav_path
        self.input_loopback = input_loopback
        self.rec_path, self._rec = rec_path, None
        self._file = None
        self._halt = threading.Event()
        if wav_path:
            try:
                self._file = open_audio_file(wav_path)
            except AudioFileError as e:
                sys.exit(f"Cannot read {wav_path}: {e}")
            self.sr = self._file.sr

    def halt(self):
        """Stop delivering audio (the app stops a show while the program keeps running)."""
        self._halt.set()

    def _alive(self):
        return runtime.running() and not self._halt.is_set()

    def blocks(self):
        src = self._file_blocks() if self._file is not None else self._live_blocks()
        try:
            for b in src:
                if self.rec_path:
                    self._record(b)
                yield b
        finally:                              # also when the show stops: release the sound card right away
            src.close()
            self.close()

    def _record(self, b):
        """--record: write what the program hears to a wav (to replay it exactly later)."""
        try:
            if self._rec is None:
                self._rec = wave.open(self.rec_path, "wb")
                self._rec.setnchannels(1)
                self._rec.setsampwidth(2)
                self._rec.setframerate(int(self.sr))
            self._rec.writeframes((np.clip(b, -1, 1) * 32767).astype(np.int16).tobytes())
        except Exception as e:
            log(f"recording error: {e}")
            self.rec_path = None

    def close(self):
        if self._rec is not None:
            try:
                self._rec.close()
            except Exception:
                pass
            self._rec = None

    def _file_blocks(self):
        """Play a file in real time (like live), for --sim --file."""
        dt = self.block / self.sr
        nxt = time.monotonic()
        try:
            for b in file_blocks(self._file, self.block):
                if not self._alive():
                    return
                yield b
                nxt += dt
                time.sleep(max(0.0, nxt - time.monotonic()))
        except AudioFileError as e:
            print(f"\nError while reading {self.wav_path}: {e}")

    def _pick_device(self):
        sc = load_soundcard()
        if self.input_name:
            m = find_input(sc, self.input_name, self.input_loopback)
            if m is not None:
                return m
            sys.exit(f"No audio device found matching '{self.input_name}'. Choose another one on the Settings "
                     "page of the app (or see: python lsc_dj.py audio).")
        if self.mic:
            return sc.default_microphone()
        spk = sc.default_speaker()
        return sc.get_microphone(id=str(spk.name), include_loopback=True)

    def _open(self, dev, rates):
        last = None
        for sr, ch in rates:
            try:
                # blocksize is the size of the sound card's buffer; record() still returns blocks of self.block
                kw = {"samplerate": sr, "blocksize": max(self.block, buffer_frames(sr))}
                if ch:
                    kw["channels"] = ch
                cm = dev.recorder(**kw)
                return cm, cm.__enter__(), sr, None
            except Exception as e:
                last = e
        return None, None, None, last

    def _live_blocks(self):
        global _announced
        dev = self._pick_device()
        rates = ((self.sr, None), (48000, None), (44100, 2), (48000, 2), (96000, None))
        cm, rec, sr, err = self._open(dev, rates)
        if cm is None:
            sys.exit(f"Cannot open '{dev.name}' ({err}). Is the sound card in use by another program "
                     "(e.g. rekordbox via ASIO)? Turn on 'PC MASTER OUT' in rekordbox and listen to that "
                     "output, or choose another input (Settings page; command line: --input or --mic).")
        self.sr = sr
        name = dev.name if sr == 44100 else f"{dev.name}, {sr} Hz"
        if name != _announced:                # the next show on the same input has nothing new to say
            print(f"Audio input: {name}")
            _announced = name
        log(f"audio opened: {dev.name} @ {sr} Hz")
        gaps = _gaps
        try:
            while self._alive():
                try:
                    d = rec.record(numframes=self.block)
                    if d.ndim > 1:
                        d = d.mean(axis=1)
                    yield d.astype(np.float32)
                except Exception as e:
                    # audio dropped out (cable, driver, device briefly gone): don't crash, reconnect
                    log(f"audio dropped out: {e}")
                    print(f"\nAudio dropped out ({e}); reconnecting...")
                    try:
                        cm.__exit__(None, None, None)
                    except Exception:
                        pass
                    cm = None
                    while self._alive() and cm is None:
                        yield np.zeros(self.block, np.float32)        # the light carries on calmly
                        time.sleep(1.0)
                        try:
                            dev = self._pick_device()
                        except SystemExit:
                            continue
                        cm, rec, sr2, err = self._open(dev, ((self.sr, None), (self.sr, 2)))
                    if cm is not None:
                        log("audio reconnected")
                        print("Audio reconnected.")
        finally:                              # also when the generator is closed (the show stops)
            if cm is not None:
                try:
                    cm.__exit__(None, None, None)
                except Exception:
                    pass
            if _gaps > gaps:
                log(f"audio: {_gaps - gaps} gaps in the sound (the program read the sound card too late)")


def list_audio():
    sc = load_soundcard()
    with windows_audio():
        print("Speakers (outputs):")
        for s in sc.all_speakers():
            print("   ", s.name)
        print("\nInputs (use part of the name with --input):")
        for m in sc.all_microphones(include_loopback=True):
            tag = "[loopback]" if getattr(m, "isloopback", False) else "[microphone]"
            print("   ", tag, m.name)


def list_inputs():
    """Audio inputs for the app: (default speaker name, [{"name", "kind": "loopback" | "microphone"}])."""
    sc = load_soundcard()
    with windows_audio():                     # called from the web server's threads
        try:
            speaker = sc.default_speaker().name
        except Exception:
            speaker = ""
        out = []
        for m in sc.all_microphones(include_loopback=True):
            out.append({"name": m.name, "kind": "loopback" if getattr(m, "isloopback", False) else "microphone"})
    return speaker, out
