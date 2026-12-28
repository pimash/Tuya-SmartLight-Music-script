"""The rekordbox collection as the light show needs it: which tracks there are, an index to recognise them by
sound, and a `Plan` (beat grid, phrases, drops) for the tracks that are playing.

Making the index means reading one analysis file per track: about a minute for a few thousand tracks. The result
is kept in rekordbox_index.npz, so after that only new and changed tracks are read.
"""
import os
import threading
import zipfile
from collections import OrderedDict

import numpy as np

from . import rekordbox_anlz as anlz
from .rekordbox_db import LibraryError, RekordboxDb, default_folder
from .rekordbox_follow import RES, Index, beat_features
from .rekordbox_plan import Plan

INDEX_FILE = "rekordbox_index.npz"
INDEX_VERSION = 1
FLATS = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#", "Cb": "B", "Fb": "E"}
CAMELOT = {"minor": ["G#", "D#", "A#", "F", "C", "G", "D", "A", "E", "B", "F#", "C#"],
           "major": ["B", "F#", "C#", "G#", "D#", "A#", "F", "C", "G", "D", "A", "E"]}


def key_name(text):
    """rekordbox's key ('Abm', '8A', '1m') in the notation of this program ('G#m'), or None."""
    text = (text or "").strip()
    if text[:-1].isdigit() and 1 <= int(text[:-1]) <= 12 and text[-1] in "ABabdm":
        minor = text[-1] in "Aam"
        n = int(text[:-1]) - 1
        if text[-1] in "dm":                     # Open Key: 1m = Am = 8A
            n = (n + 7) % 12
        return CAMELOT["minor" if minor else "major"][n] + ("m" if minor else "")
    minor = text.endswith("m") or text.lower().endswith("min")
    note = text[:2] if text[1:2] in ("#", "b") else text[:1]
    note = FLATS.get(note, note)
    return note + ("m" if minor else "") if note in CAMELOT["minor"] else None


class Library:
    def __init__(self, folder=None, index_file=INDEX_FILE):
        """folder = where master.db is; None = find it. Raises LibraryError when there is no library."""
        self.folder = folder or default_folder()
        if not self.folder:
            raise LibraryError("No rekordbox library was found on this computer.")
        self.db = RekordboxDb(self.folder)
        self.index_file = index_file
        self.tracks = {}                         # id -> dict (title, artist, bpm, key, anlz, ...)
        self.index = Index([], [], [])
        self._stamps = {}                        # id -> size and time of the files as they were read
        self._cues = {}
        self._plans = OrderedDict()
        self._lock = threading.Lock()
        self._read_library()

    def _read_library(self):
        self.db.refresh()
        self.tracks = {t["id"]: t for t in self.db.tracks()}
        cues = {}
        for c in self.db.cues():
            cues.setdefault(c["track"], []).append((c["seconds"], c["name"]))
        self._cues = cues

    def refresh(self):
        """Take over what rekordbox wrote since the last time. True when something changed."""
        if not self.db.refresh():
            return False
        before = self._cues
        self._read_library()
        for track in [t for t in self._plans if before.get(t) != self._cues.get(t)]:
            self._plans.pop(track, None)         # cues were changed: make this plan again
        return True

    # ------------------------------------------------------------------ files of one track
    def _files(self, track):
        """(file with the beat grid, file with the phrases, file with the three-band waveform)."""
        base = os.path.splitext(os.path.join(self.folder, "share", *self.tracks[track]["anlz"].strip("/\\").replace(
            "\\", "/").split("/")))[0]
        return base + ".DAT", base + ".EXT", base + ".2EX"

    def _stamp(self, track):
        """Changes when rekordbox analyses the track again or the beat grid is edited. None = no analysis."""
        dat, _, wave = self._files(track)
        try:
            a, b = os.stat(dat), os.stat(wave)
        except OSError:
            return None
        return f"{a.st_size}-{a.st_mtime_ns // 1000000}-{b.st_size}-{b.st_mtime_ns // 1000000}"

    def _features(self, track):
        dat, _, wave = self._files(track)
        grid = anlz.beat_grid(dat)
        points = anlz.waveform(wave)
        if grid is None or points is None or len(grid[0]) < 32:
            return None
        times = grid[0]
        return Index.pack(beat_features(points, times)), 60.0 / float(np.median(np.diff(times)))

    # ------------------------------------------------------------------ index
    def read_index(self):
        """Use the saved index. False when there is none (or an old one)."""
        try:
            with np.load(self.index_file, allow_pickle=False) as z:
                if int(z["version"]) != INDEX_VERSION or int(z["res"]) != RES:
                    return False
                ids, bpms = [str(x) for x in z["ids"]], z["bpms"]
                stamps = dict(zip((str(x) for x in z["read"]), (str(x) for x in z["stamps"])))
                offsets = np.concatenate([[0], np.cumsum(z["sizes"])])
                data = z["data"]
        except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
            return False
        if len(data) != offsets[-1] or not len(ids) == len(bpms) == len(offsets) - 1:
            return False
        self.index = Index(ids, bpms, [data[offsets[i]:offsets[i + 1]] for i in range(len(ids))])
        self._stamps = stamps
        return True

    def _write_index(self):
        tmp = self.index_file + ".tmp"
        try:
            with open(tmp, "wb") as f:
                np.savez(f, version=INDEX_VERSION, res=RES, ids=np.array(self.index.ids, dtype=str),
                         read=np.array(list(self._stamps), dtype=str),
                         stamps=np.array(list(self._stamps.values()), dtype=str), bpms=self.index.bpms, sizes=self.index.sizes, data=self.index.data)
            os.replace(tmp, self.index_file)
        except OSError:                          # read-only folder or full disk: then again next time
            pass

    def update_index(self, progress=None, stop=None):
        """Read the tracks that are new or changed. progress(done, total); stop() -> True breaks it off (what was
        done is kept). Returns the number of tracks that were read."""
        if not len(self.index.ids):
            self.read_index()
        old, stamps = self.index, {}
        for track in self.tracks:
            stamp = self._stamp(track)
            if stamp is not None:
                stamps[track] = stamp
        todo = [t for t in stamps if stamps[t] != self._stamps.get(t)]
        keep = [t for t in old.ids if t in stamps and stamps[t] == self._stamps.get(t)]
        feats = {t: (old.data[old.offsets[old.number[t]]:old.offsets[old.number[t] + 1]],
                     float(old.bpms[old.number[t]])) for t in keep}
        read = {t: self._stamps[t] for t in stamps if stamps[t] == self._stamps.get(t)}
        done = 0
        for track in todo:
            if stop is not None and stop():
                break
            made = self._features(track)
            if made is not None:
                feats[track] = made
            read[track] = stamps[track]
            done += 1
            if progress is not None:
                progress(done, len(todo))
        if done or len(feats) != len(old.ids):
            ids = list(feats)
            self._stamps = read
            self.index = Index(ids, [feats[t][1] for t in ids], [feats[t][0] for t in ids])
            self._write_index()
        return done

    def summary(self):
        """How many tracks there are: in rekordbox, ready for the show, still to be read and never analyzed."""
        stamps = {t: self._stamp(t) for t in self.tracks}
        new = sum(1 for t, s in stamps.items() if s is not None and s != self._stamps.get(t))
        ready = sum(1 for t in self.index.ids if stamps.get(t) and stamps[t] == self._stamps.get(t))
        return {"folder": self.folder, "tracks": len(self.tracks), "ready": ready, "new": new,
                "missing": len(self.tracks) - ready - new}

    # ------------------------------------------------------------------ playing tracks
    def load(self, track):
        """(waveform, beat times, bpm) for the follower, or None."""
        if track not in self.tracks:
            return None
        dat, _, wave = self._files(track)
        grid, points = anlz.beat_grid(dat), anlz.waveform(wave)
        return None if grid is None or points is None else (points, grid[0], self.tracks[track]["bpm"])

    def plan(self, track):
        """The `Plan` of a track, or None."""
        with self._lock:
            if track in self._plans:
                self._plans.move_to_end(track)
                return self._plans[track]
        if track not in self.tracks:
            return None
        dat, ext, wave = self._files(track)
        grid = anlz.beat_grid(dat)
        if grid is None:
            return None
        plan = Plan(*grid, anlz.phrases(ext), anlz.waveform(wave), self._cues.get(track, ()),
                    key_name(self.tracks[track]["key"]))
        with self._lock:
            self._plans[track] = plan
            while len(self._plans) > 12:
                self._plans.popitem(last=False)
        return plan

    def title(self, track):
        t = self.tracks.get(track) or {}
        return " - ".join(x for x in (t.get("artist"), t.get("title")) if x) or "unknown track"

    def close(self):
        self.db.close()
