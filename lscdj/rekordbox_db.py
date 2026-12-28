"""Reads the rekordbox 6/7 library: tracks, cues, keys and the play history (master.db).

This only ever READS. rekordbox's own files are never opened for writing, locked or changed: the program reads
the bytes of master.db (and of master.db-wal, where rekordbox first writes every change), decrypts them in
memory and opens that copy. So it also works while rekordbox is running, and the history shows a new track
within seconds.

master.db is an SQLite file encrypted with SQLCipher 4. The key is the same for every installation and has been
public for years (pyrekordbox, rekordcrate and others use it); the format is documented at
https://pyrekordbox.readthedocs.io/en/stable/formats/db6.html. It is not an official interface: a rekordbox
update can change it. Then `LibraryError` says so and the light show simply works from the sound alone.
"""
import hashlib
import hmac
import json
import os
import sqlite3
import struct
import sys
import tempfile
import time

PAGE = 4096
RESERVED = 80                    # per page: 16 bytes IV + 64 bytes HMAC-SHA512
KEY = b"402fd482c38817c35ffa8ffb8c7d93143b749e7d315df7a81732a1ff43608497"
MAGIC = b"SQLite format 3\0"


class LibraryError(Exception):
    """The library can't be read; the message is meant for the user."""


def default_folder():
    """Folder with master.db: the place rekordbox itself wrote down, else the usual one. None if not found."""
    if sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support/Pioneer")
        usual = [os.path.expanduser("~/Library/Pioneer/rekordbox"), os.path.join(base, "rekordbox")]
    else:
        base = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Pioneer")
        usual = [os.path.join(base, "rekordbox")]
    try:                                         # a library that was moved to another drive
        with open(os.path.join(base, "rekordboxAgent", "storage", "options.json"), encoding="utf-8") as f:
            for item in json.load(f).get("options", []):
                if isinstance(item, list) and len(item) == 2 and item[0] == "db-path":
                    usual.insert(0, os.path.dirname(str(item[1])))
    except (OSError, ValueError, AttributeError):
        pass
    for folder in usual:
        if os.path.isfile(os.path.join(folder, "master.db")):
            return folder
    return None


class _Cipher:
    """Decrypts and checks single pages. The slow key derivation (0.1 s) happens once per file."""

    def __init__(self, salt):
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        self._cipher, self._modes = Cipher, modes
        self.salt = salt
        key = hashlib.pbkdf2_hmac("sha512", KEY, salt, 256000, 32)
        self._aes = algorithms.AES(key)
        self._mac = hmac.new(hashlib.pbkdf2_hmac("sha512", key, bytes(b ^ 0x3A for b in salt), 2, 32),
                             digestmod=hashlib.sha512)

    def page(self, data, number):
        """Plain page, or None when the page is damaged (half written) or the key is wrong."""
        start = 16 if number == 1 else 0
        mac = self._mac.copy()
        mac.update(data[start:PAGE - 64])
        mac.update(struct.pack("<I", number))
        if not hmac.compare_digest(mac.digest(), data[PAGE - 64:PAGE]):
            return None
        iv = data[PAGE - RESERVED:PAGE - 64]
        dec = self._cipher(self._aes, self._modes.CBC(iv)).decryptor()
        plain = dec.update(data[start:PAGE - RESERVED]) + dec.finalize()
        return (MAGIC if number == 1 else b"") + plain + bytes(RESERVED)


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return b""


class RekordboxDb:
    """The library in memory. `refresh()` takes over what rekordbox wrote since the last time."""

    def __init__(self, folder):
        self.folder = folder
        self.path = os.path.join(folder, "master.db")
        self._cipher = None
        self._pages = []                 # plain pages of master.db
        self._sig = None
        self._wal_sig = None
        self._con = None

    # ------------------------------------------------------------------ reading
    def _signature(self):
        st = os.stat(self.path)
        with open(self.path, "rb") as f:
            return st.st_mtime_ns, st.st_size, f.read(PAGE)

    def _load_main(self):
        for _ in range(5):
            sig = self._signature()
            raw = _read(self.path)
            if len(raw) < PAGE:
                raise LibraryError("rekordbox's library file is empty.")
            if raw.startswith(MAGIC):
                raise LibraryError("This is not a rekordbox 6 or 7 library.")
            if self._cipher is None or self._cipher.salt != raw[:16]:
                self._cipher = _Cipher(raw[:16])
            pages = [self._cipher.page(raw[i:i + PAGE], i // PAGE + 1) for i in range(0, len(raw) - PAGE + 1, PAGE)]
            if pages[0] is None:
                raise LibraryError("rekordbox's library could not be opened. A rekordbox update may have changed "
                                   "how it is stored.")
            if self._signature() == sig:
                self._sig = sig
                self._pages = pages
                return
            time.sleep(0.2)                      # rekordbox was just writing: once more
        raise LibraryError("rekordbox keeps writing to its library. Try again in a moment.")

    def _wal_pages(self, raw):
        """(changed pages, size in pages) from the write-ahead log: only complete transactions."""
        done, size = {}, None
        if len(raw) < 32 or struct.unpack(">I", raw[:4])[0] & ~1 != 0x377F0682:
            return done, size
        salts = raw[16:24]
        pending = {}
        for off in range(32, len(raw) - PAGE - 24 + 1, PAGE + 24):
            number, commit = struct.unpack(">II", raw[off:off + 8])
            if raw[off + 8:off + 16] != salts or number == 0:
                break                            # the rest is left over from an earlier log
            plain = self._cipher.page(raw[off + 24:off + 24 + PAGE], number)
            if plain is None:
                break
            pending[number] = plain
            if commit:
                done.update(pending)
                pending = {}
                size = commit
        return done, size

    def refresh(self):
        """Read again if rekordbox changed something. Returns True when there is new data."""
        try:
            sig = self._signature()
            wal = _read(self.path + "-wal")
        except FileNotFoundError:
            raise LibraryError(f"rekordbox's library was not found in {self.folder}.") from None
        except OSError as e:
            raise LibraryError(f"rekordbox's library can't be read ({e.strerror or e}).") from None
        wal_sig = (len(wal), hashlib.blake2b(wal, digest_size=16).digest())
        if self._con is not None and sig == self._sig and wal_sig == self._wal_sig:
            return False
        try:
            if sig != self._sig or not self._pages:
                self._load_main()
                wal = _read(self.path + "-wal")
                wal_sig = (len(wal), hashlib.blake2b(wal, digest_size=16).digest())
        except OSError as e:
            raise LibraryError(f"rekordbox's library can't be read ({e.strerror or e}).") from None
        changed, size = self._wal_pages(wal)
        pages = self._pages
        if changed:
            pages = list(pages) + [None] * max(0, max(changed) - len(pages))
            for number, plain in changed.items():
                pages[number - 1] = plain
            pages = pages[:size]
        if any(p is None for p in pages):
            raise LibraryError("Part of rekordbox's library is damaged or was just being written.")
        self._open(b"".join(pages))
        self._wal_sig = wal_sig
        return True

    def _open(self, data):
        data = bytearray(data)
        data[18:20] = b"\x01\x01"                # the changes from the log are already in here
        if self._con is not None:
            self._con.close()
            self._con = None
        con = sqlite3.connect(":memory:", check_same_thread=False)
        if hasattr(con, "deserialize"):
            con.deserialize(bytes(data))
        else:                                    # Python before 3.11: through a file that is removed at once
            fd, tmp = tempfile.mkstemp(suffix=".db")
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                src = sqlite3.connect(tmp)
                src.backup(con)
                src.close()
            finally:
                os.remove(tmp)
        con.row_factory = sqlite3.Row
        try:
            con.execute("SELECT count(*) FROM djmdContent").fetchone()
        except sqlite3.DatabaseError as e:
            con.close()
            raise LibraryError(f"rekordbox's library has an unknown layout ({e}).") from None
        self._con = con

    def close(self):
        if self._con is not None:
            self._con.close()
            self._con = None

    # ------------------------------------------------------------------ questions
    def _rows(self, sql, *args):
        if self._con is None:
            self.refresh()
        try:
            return [dict(r) for r in self._con.execute(sql, args)]
        except sqlite3.DatabaseError as e:
            raise LibraryError(f"rekordbox's library has an unknown layout ({e}).") from None

    def tracks(self):
        """All analyzed tracks: id, title, artist, bpm, seconds, key, anlz (path below share/), path."""
        return self._rows(
            "SELECT c.ID AS id, c.Title AS title, a.Name AS artist, c.BPM / 100.0 AS bpm, c.Length AS seconds, "
            "k.ScaleName AS key, c.AnalysisDataPath AS anlz, c.FolderPath AS path "
            "FROM djmdContent c LEFT JOIN djmdArtist a ON a.ID = c.ArtistID LEFT JOIN djmdKey k ON k.ID = c.KeyID "
            "WHERE c.AnalysisDataPath <> '' AND c.BPM > 0 AND coalesce(c.rb_local_deleted, 0) = 0 ORDER BY c.ID")

    def cues(self):
        """Hot cues and memory cues of all tracks: track, seconds, hot (0 = memory cue), name."""
        return self._rows(
            "SELECT ContentID AS track, InMsec / 1000.0 AS seconds, Kind AS hot, trim(coalesce(Comment, '')) AS name "
            "FROM djmdCue WHERE InMsec >= 0 AND coalesce(rb_local_deleted, 0) = 0 ORDER BY ContentID, InMsec")

    def history(self, last=5):
        """The tracks that were played last, newest first: entry (unique), track, played (UTC, text)."""
        return self._rows(
            "SELECT ID AS entry, ContentID AS track, created_at AS played FROM djmdSongHistory "
            "WHERE coalesce(rb_local_deleted, 0) = 0 ORDER BY created_at DESC LIMIT ?", int(last))
