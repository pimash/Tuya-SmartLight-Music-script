"""Makes a small rekordbox library with synthetic tracks: an encrypted master.db (with a write-ahead log) and the
analysis files. Written from the published descriptions of the formats, not with the code that is tested."""
import hashlib
import hmac
import os
import sqlite3
import struct

import numpy as np

import synth

PAGE, RESERVED = 4096, 80
PASSPHRASE = b"402fd482c38817c35ffa8ffb8c7d93143b749e7d315df7a81732a1ff43608497"
SCHEMA = """
CREATE TABLE djmdContent (ID TEXT PRIMARY KEY, Title TEXT, ArtistID TEXT, BPM INTEGER, Length INTEGER, KeyID TEXT,
    AnalysisDataPath TEXT, FolderPath TEXT, rb_local_deleted INTEGER DEFAULT 0);
CREATE TABLE djmdArtist (ID TEXT PRIMARY KEY, Name TEXT);
CREATE TABLE djmdKey (ID TEXT PRIMARY KEY, ScaleName TEXT);
CREATE TABLE djmdCue (ID TEXT PRIMARY KEY, ContentID TEXT, InMsec INTEGER, Kind INTEGER, Comment TEXT,
    rb_local_deleted INTEGER DEFAULT 0);
CREATE TABLE djmdSongHistory (ID TEXT PRIMARY KEY, ContentID TEXT, created_at TEXT, rb_local_deleted INTEGER DEFAULT 0);
"""


# --------------------------------------------------------------------------- the database
class _Keys:
    def __init__(self, salt):
        self.salt = salt
        self.key = hashlib.pbkdf2_hmac("sha512", PASSPHRASE, salt, 256000, 32)
        self.mac = hashlib.pbkdf2_hmac("sha512", self.key, bytes(b ^ 0x3A for b in salt), 2, 32)

    def page(self, plain, number):
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        start = 16 if number == 1 else 0
        iv = hashlib.md5(plain + bytes([number % 256])).digest()
        enc = Cipher(algorithms.AES(self.key), modes.CBC(iv)).encryptor()
        body = enc.update(plain[start:PAGE - RESERVED]) + enc.finalize() + iv
        tag = hmac.new(self.mac, body + struct.pack("<I", number), hashlib.sha512).digest()
        return (self.salt if number == 1 else b"") + body + tag


class Library:
    """folder/master.db + master.db-wal, as rekordbox has them while it runs. `save()` writes what was changed."""

    def __init__(self, folder):
        self.folder = str(folder)
        os.makedirs(self.folder, exist_ok=True)
        self.plain = os.path.join(self.folder, "plain.db")
        self.keys = _Keys(hashlib.md5(b"salt").digest())
        self.written = None
        con = sqlite3.connect(self.plain)
        con.execute("PRAGMA page_size = 4096")
        con.execute("PRAGMA user_version = 1")
        con.close()
        with open(self.plain, "r+b") as f:                    # an empty database with 80 spare bytes per page
            f.seek(20)
            f.write(bytes([RESERVED]))
            f.seek(105)
            f.write(struct.pack(">H", PAGE - RESERVED))
        self.con = sqlite3.connect(self.plain, isolation_level=None)
        self.con.executescript(SCHEMA)
        self.con.execute("PRAGMA journal_mode = WAL")
        self.con.execute("PRAGMA wal_autocheckpoint = 0")

    def run(self, sql, *args):
        self.con.execute(sql, args)

    def save(self, checkpoint=False):
        if checkpoint:
            self.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with open(self.plain, "rb") as f:
            raw = f.read()
        if raw != self.written:                               # without a checkpoint only the log changes
            with open(os.path.join(self.folder, "master.db"), "wb") as f:
                for i in range(0, len(raw), PAGE):
                    f.write(self.keys.page(raw[i:i + PAGE], i // PAGE + 1))
            self.written = raw
        wal = b""
        if os.path.exists(self.plain + "-wal"):
            with open(self.plain + "-wal", "rb") as f:
                raw = f.read()
            wal = raw[:32]
            for i in range(32, len(raw) - PAGE - 23, PAGE + 24):
                number = struct.unpack(">I", raw[i:i + 4])[0]
                wal += raw[i:i + 24] + self.keys.page(raw[i + 24:i + 24 + PAGE], number)
        with open(os.path.join(self.folder, "master.db-wal"), "wb") as f:
            f.write(wal)

    def close(self):
        self.con.close()

    # ----------------------------------------------------------------------- tracks
    def add(self, track, title, audio, info, phrases, key="Am", artist="Test", sr=44100, grid_shift=0.0):
        """A track with its analysis. phrases = [(first beat, kind)] with rekordbox's numbers for a 'high' track."""
        path = f"/PIONEER/USBANLZ/{track[-3:]}/{track}/ANLZ0000.DAT"
        base = os.path.join(self.folder, "share", *path.strip("/").split("/"))[:-4]
        os.makedirs(os.path.dirname(base), exist_ok=True)
        beat = 60.0 / info["bpm"]
        beats = np.arange(int((len(audio) / sr) / beat)) * beat + grid_shift
        write_anlz(base, beats, info["bpm"], phrases, waveform(audio, sr))
        self.run("INSERT OR IGNORE INTO djmdArtist VALUES (?, ?)", artist, artist)
        self.run("INSERT OR IGNORE INTO djmdKey VALUES (?, ?)", key, key)
        self.run("INSERT INTO djmdContent VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)", track, title, artist,
                 int(round(info["bpm"] * 100)), int(len(audio) / sr), key, path, f"C:/Music/{title}.mp3")
        return base

    def cue(self, track, seconds, name, hot=1):
        n = self.con.execute("SELECT count(*) FROM djmdCue").fetchone()[0]
        self.run("INSERT INTO djmdCue VALUES (?, ?, ?, ?, ?, 0)", f"cue{n}", track, int(round(seconds * 1000)), hot, name)

    def played(self, track, when):
        n = self.con.execute("SELECT count(*) FROM djmdSongHistory").fetchone()[0]
        self.run("INSERT INTO djmdSongHistory VALUES (?, ?, ?, 0)", f"h{n}", track, when)


# --------------------------------------------------------------------------- the analysis files
def waveform(audio, sr=44100):
    """Low, mid and high at 150 points per second, as bytes (loud = about 200)."""
    n = int(len(audio) / sr * 150)
    size = 1024
    x = np.concatenate([np.zeros(size // 2), audio, np.zeros(size)])
    at = np.round(np.arange(n) * sr / 150.0).astype(int)
    f = np.fft.rfftfreq(size, 1.0 / sr)
    win = np.hanning(size)
    out = np.zeros((n, 3))
    for i in range(0, n, 2000):
        spec = np.abs(np.fft.rfft(x[at[i:i + 2000, None] + np.arange(size)] * win, axis=1)) ** 2
        for j, (lo, hi) in enumerate(((0, 200), (200, 2000), (2000, 16000))):
            out[i:i + 2000, j] = np.sqrt(spec[:, (f >= lo) & (f < hi)].sum(axis=1))
    return np.clip(200.0 * out / np.percentile(out, 97, axis=0), 0, 255).astype(np.uint8)


def _block(name, header, body):
    head = 12 + len(header)
    return name + struct.pack(">II", head, head + len(body)) + header + body


def _file(path, *blocks):
    body = b"".join(blocks)
    with open(path, "wb") as f:
        f.write(b"PMAI" + struct.pack(">II", 28, 28 + len(body)) + bytes(16) + body)


def write_anlz(base, beats, bpm, phrases, wave, mood=1):
    grid = b"".join(struct.pack(">HHI", i % 4 + 1, int(round(bpm * 100)), int(round(t * 1000)))
                    for i, t in enumerate(beats))
    _file(base + ".DAT", _block(b"PPTH", struct.pack(">I", 2), b"\0\0"),
          _block(b"PQTZ", struct.pack(">III", 0, 0x80000, len(beats)), grid))
    rows = b""
    for i, (beat, kind) in enumerate(phrases):
        row = struct.pack(">HHH", i + 1, beat + 1, kind) + bytes(18)
        rows += row
    end = len(beats) + 1
    _file(base + ".EXT", _block(b"PSSI", struct.pack(">IHH", 24, len(phrases), mood) + bytes(6) + struct.pack(">H", end)
                                + bytes(4), rows))
    _file(base + ".2EX", _block(b"PWV7", struct.pack(">III", 3, len(wave), 0x960000), wave.tobytes()))


# --------------------------------------------------------------------------- music
PHRASES = [(0, 1), (32, 2), (96, 3), (128, 2), (160, 5), (224, 6)]       # of synth.standard_track
DROP_BEAT = 160


def track(seed, bpm=128.0):
    """synth.standard_track with its own percussion, so no two bars (and no two tracks) are the same."""
    x, info = synth.standard_track(bpm)
    rng = np.random.RandomState(seed)
    beat = 60.0 / bpm
    sounds = [synth.clap(), 2.0 * synth.hat(), synth.kick(f0=500.0, f1=180.0, decay=0.05)]
    for i in range(int(len(x) / synth.SR / beat * 4) - 8):
        if rng.rand() < 0.45:
            sound = sounds[rng.randint(3)]
            at = int(i * beat / 4 * synth.SR)
            x[at:at + len(sound)] += (rng.uniform(0.1, 0.5) * sound).astype(np.float32)[:len(x) - at]
    x[int((DROP_BEAT - 1) * beat * synth.SR):int(DROP_BEAT * beat * synth.SR)] = 0.0        # silence before the drop
    return x / max(1.0, float(np.abs(x).max()) / 0.95), info


def faster(x, ratio):
    """Played with the tempo fader at ratio (1.03 = 3% faster), without key lock."""
    at = np.arange(int(len(x) / ratio) - 1) * ratio
    return np.interp(at, np.arange(len(x)), x).astype(np.float32)
