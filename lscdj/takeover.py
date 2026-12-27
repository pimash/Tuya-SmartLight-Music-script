"""Taking over the lamps and settings of an earlier LSC DJ Sync (the folder with start.bat).

The installed program keeps its files in a folder of its own, so the first time it starts it looks for the
folder of an earlier version and copies the lamp list, the settings and the Tuya keys from there. The files
stay on this PC and the old folder is left alone. Recordings are not copied (they are large): the program
remembers where they are.
"""
import os
import shutil
import time

from .runtime import log
from .settings import (LAMPS, OLD_LAMPS, OLD_SETTINGS, SETTINGS, _read_json, _write_json, _write_lock,
                       convert_v1_settings)
from .tuya import DEVICES, TINYTUYA_CONFIG

PROGRAM = "lsc_dj.py"                     # every earlier version has this file
MAX_DEPTH = 3                             # Desktop\LSC DJ Sync-main\LSC DJ Sync-main (an unzipped download)
MAX_FOLDERS = 4000
MAX_SECONDS = 5.0


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def _lamps_file(folder):
    """Name of the lamp list in the folder: lamps.json, or lampen.json from 1.0.0. None without lamps."""
    for name in (LAMPS, OLD_LAMPS):
        lamps = _read_json(os.path.join(folder, name))
        if isinstance(lamps, list) and any(isinstance(l, dict) and l.get("id") for l in lamps):
            return name
    return None


def _settings_file(folder):
    for name in (SETTINGS, OLD_SETTINGS):
        if isinstance(_read_json(os.path.join(folder, name)), dict):
            return name
    return None


def look_in(folder):
    """What an earlier version left in this folder: {"folder", "lamps", "changed"}, or None."""
    if not os.path.isfile(os.path.join(folder, PROGRAM)):
        return None
    lamps, settings = _lamps_file(folder), _settings_file(folder)
    keys = [n for n in (DEVICES, TINYTUYA_CONFIG) if os.path.isfile(os.path.join(folder, n))]
    if not (lamps or settings or keys):
        return None
    count = len([l for l in _read_json(os.path.join(folder, lamps), []) if isinstance(l, dict) and l.get("id")]) \
        if lamps else 0
    used = [n for n in (lamps, settings) if n] + keys
    return {"folder": os.path.abspath(folder), "lamps": count,
            "changed": max(_mtime(os.path.join(folder, n)) for n in used)}


def find(roots, skip=()):
    """The folder of the earlier version below `roots` that was used last, or None. A folder with lamps wins."""
    skip = {os.path.normcase(os.path.abspath(s)) for s in skip}
    end = time.monotonic() + MAX_SECONDS
    found, seen, todo = [], set(), [(r, 0) for r in roots if r and os.path.isdir(r)]
    while todo and len(seen) < MAX_FOLDERS and time.monotonic() < end:
        folder, depth = todo.pop(0)                          # the nearest folders first
        key = os.path.normcase(os.path.abspath(folder))
        if key in seen or key in skip:
            continue
        seen.add(key)
        hit = look_in(folder)
        if hit:
            found.append(hit)
        if depth >= MAX_DEPTH:
            continue
        try:
            with os.scandir(folder) as it:
                todo += [(e.path, depth + 1) for e in it
                         if not e.name.startswith((".", "$")) and e.is_dir(follow_symlinks=False)]
        except OSError:
            continue
    return max(found, key=lambda h: (h["lamps"] > 0, h["changed"])) if found else None


def take_over(folder, keep=()):
    """Copy the lamps, settings and keys from the folder of an earlier version into the current folder.

    A file that is already here is kept as <name>.before. `keep` = names of settings that stay as they are now.
    Returns what look_in() found, or None when there is nothing to take over.
    """
    hit = look_in(folder)
    if hit is None or os.path.normcase(hit["folder"]) == os.path.normcase(os.path.abspath(".")):
        return None
    lamps, settings = _lamps_file(folder), _settings_file(folder)
    with _write_lock:
        now = _read_json(SETTINGS, {})
        new = _read_json(os.path.join(folder, settings), {}) if settings else dict(now)
        if settings == OLD_SETTINGS:
            new, _ = convert_v1_settings(new)
        new.update({k: now[k] for k in keep if k in now})
        recordings = os.path.join(hit["folder"], "recordings")
        if os.path.isdir(recordings):
            known = [f for f in (new.get("recording_folders") or []) if isinstance(f, str)]
            new["recording_folders"] = [recordings] + [f for f in known if f != recordings]
        for source, target in ((lamps, LAMPS), (DEVICES, DEVICES), (TINYTUYA_CONFIG, TINYTUYA_CONFIG)):
            path = os.path.join(folder, source) if source else ""
            if os.path.isfile(path):
                _keep_old(target)
                shutil.copyfile(path, target)
        _keep_old(SETTINGS)
        _write_json(SETTINGS, new)
    log(f"taken over from {hit['folder']}: {hit['lamps']} lamp(s)")
    return hit


def _keep_old(name):
    if os.path.isfile(name):
        shutil.copyfile(name, name + ".before")


def first_start(roots):
    """Installed program, first start (no files yet): take over the earlier version by itself, if there is one."""
    if os.path.exists(SETTINGS) or os.path.exists(LAMPS):
        return None
    try:
        hit = find(roots, skip=["."])
        return take_over(hit["folder"]) if hit else None
    except Exception as e:                                   # never keep the program from starting
        log(f"taking over an earlier version failed: {e!r}")
        return None
