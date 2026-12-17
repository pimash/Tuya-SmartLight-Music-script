"""Settings (settings.json) and the lamp list (lamps.json).

Version 1.0.0 used Dutch file names and keys (instellingen.json, lampen.json, "stijl": "rustig").
`migrate()` takes those over once, so an existing setup keeps working after the update. The old files
are left alone (delete them yourself once you are happy with 2.0).
"""
import json
import os
import secrets
import sys
import threading
import time

SETTINGS = "settings.json"
LAMPS = "lamps.json"
OLD_SETTINGS = "instellingen.json"   # v1.0.0
OLD_LAMPS = "lampen.json"            # v1.0.0
V1_STYLES = {"rustig": "calm", "mix": "mix", "wild": "wild"}
V1_KEYS = {"stijl": "style", "thema": "theme", "max_helderheid": "max_brightness"}
V1_ATTACK_COMP_MS = 25   # v1.0.0 saved the latency plus this compensation (see engine.lead_to_latency)


def _read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


_write_lock = threading.RLock()          # the app writes from several threads (show, jobs, clicks)


def _write_json(path, data, tries=40):
    """Atomic: write to a .tmp file first, then replace. Never a half-written file.

    On Windows a file can't be replaced while someone has it open for reading (the app window reads the
    settings and the lamp list every second), so the replace is tried again for up to a second.
    """
    with _write_lock:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        for i in range(tries):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if i == tries - 1:
                    raise
                time.sleep(0.025)


def load_settings():
    d = _read_json(SETTINGS, {})
    return d if isinstance(d, dict) else {}


def save_settings(d):
    with _write_lock:                   # read-change-write in one go, so two saves don't undo each other
        cur = load_settings()
        cur.update(d)
        try:
            _write_json(SETTINGS, cur)
            return True
        except Exception:
            return False


def convert_v1_settings(old):
    """instellingen.json (v1.0.0) -> settings.json (2.0). Returns (new dict, list of notes)."""
    new, notes = {}, []
    for k, v in old.items():
        k2 = V1_KEYS.get(k, k)
        if k2 == "style":
            v = V1_STYLES.get(v, "mix")
        new[k2] = v
    lat = old.get("latency_ms")
    if isinstance(lat, (int, float)):
        # v1.0.0 saved the lead (latency + 25 ms) and added 25 ms again at the next start.
        # Taking 25 off keeps exactly the timing of your last session.
        new["latency_ms"] = max(0, int(round(lat - V1_ATTACK_COMP_MS)))
        notes.append(f"latency {lat:.0f} -> {new['latency_ms']} ms (same timing as your last session; "
                     "v1.0.0 stored it 25 ms too high)")
    return new, notes


def migrate(verbose=True):
    """Take over the v1.0.0 files once. Returns the messages it printed (empty if nothing to do)."""
    msgs = []
    if not os.path.exists(SETTINGS) and os.path.exists(OLD_SETTINGS):
        old = _read_json(OLD_SETTINGS)
        if isinstance(old, dict):
            new, notes = convert_v1_settings(old)
            try:
                _write_json(SETTINGS, new)
                msgs.append(f"Settings taken over from {OLD_SETTINGS} -> {SETTINGS}"
                            + (f" ({'; '.join(notes)})" if notes else ""))
            except OSError as e:
                msgs.append(f"Could not write {SETTINGS}: {e}")
    if not os.path.exists(LAMPS) and os.path.exists(OLD_LAMPS):
        lamps = _read_json(OLD_LAMPS)
        if isinstance(lamps, list):
            try:
                _write_json(LAMPS, lamps)
                msgs.append(f"Lamp list taken over from {OLD_LAMPS} -> {LAMPS} ({len(lamps)} lamp(s))")
            except OSError as e:
                msgs.append(f"Could not write {LAMPS}: {e}")
        else:
            msgs.append(f"{OLD_LAMPS} is not valid JSON; not taken over. Run setup again or fix it by hand.")
    if msgs and verbose:
        for m in msgs:
            print(m)
        print(f"(The old files are left in place; you can delete {OLD_SETTINGS} and {OLD_LAMPS} "
              "once 2.0 works for you.)\n")
    return msgs


def web_token(cfg):
    """Secret key for the dashboard (part of the link). Made once and remembered."""
    tok = cfg.get("web_token")
    if not isinstance(tok, str) or len(tok) < 6:
        tok = secrets.token_urlsafe(6)
        save_settings({"web_token": tok})
    return tok


def load_lamps(path):
    if not os.path.exists(path):
        sys.exit(f"{path} not found. Run this first: python lsc_dj.py setup")
    try:
        with open(path, encoding="utf-8") as f:
            lamps = json.load(f)
    except ValueError as e:
        sys.exit(f"{path} is not valid JSON ({e}). Check the commas and quotes.")
    if not isinstance(lamps, list):
        sys.exit(f"{path} should contain a list of lamps ([ ... ]).")
    lamps = [l for l in lamps if isinstance(l, dict) and l.get("enabled", True)]
    if not lamps:
        sys.exit(f"No lamps enabled in {path}.")
    return lamps


def count_lamps(path, default=3):
    """Number of enabled lamps (for the analysis without lamps); 3 by default."""
    lamps = _read_json(path)
    if not isinstance(lamps, list):
        return default
    n = sum(1 for l in lamps if isinstance(l, dict) and l.get("enabled", True))
    return n or default
