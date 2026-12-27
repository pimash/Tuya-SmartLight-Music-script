"""Adding lamps in the app: search the network, try a lamp before it is added, and follow changed IP addresses.

Every Tuya lamp announces itself on the network every few seconds (device id, IP address, protocol version),
but never its local key. The key comes from the last import (devices.json), from the Tuya cloud when the
Access ID and Secret are saved, or is typed in by hand.
"""
import re
import threading
import time

from . import tuya
from .checks import tcp_reachable
from .runtime import log, running
from .settings import LAMPS, _read_json, _write_json, _write_lock

PROTOCOLS = ("3.3", "3.4", "3.5", "3.1")       # order in which an unknown lamp is tried
_ID = re.compile(r"^[A-Za-z0-9]{10,40}$")
KEY_LENGTH = 16


def known_devices():
    """{device id: {"name", "key", "category", ...}} from the last import (devices.json)."""
    data = _read_json(tuya.DEVICES, [])
    return {d["id"]: d for d in data if isinstance(d, dict) and d.get("id")} if isinstance(data, list) else {}


def update_addresses(lamps, found):
    """Put the IP addresses and protocol versions of a search into the lamp list.

    Returns (new list, [(name, old IP, new IP), ...])."""
    out, changes = [], []
    for l in lamps:
        s = found.get(l.get("id")) or {}
        new = dict(l)
        if s.get("ip"):
            if s["ip"] != l.get("ip"):
                changes.append((l.get("name") or l["id"], l.get("ip", ""), s["ip"]))
            new["ip"] = s["ip"]
            new["version"] = str(s.get("version") or l.get("version") or "3.3")
        out.append(new)
    return out, changes


def save_addresses(found, path=LAMPS):
    """update_addresses on the saved lamp list; only writes when something changed."""
    with _write_lock:
        lamps = _read_json(path, [])
        if not isinstance(lamps, list):
            return []
        lamps = [l for l in lamps if isinstance(l, dict) and l.get("id")]
        new, changes = update_addresses(lamps, found)
        if new != lamps:
            _write_json(path, new)
    return changes


def search(read_lamps, out=print):
    """Search the network for lamps. `read_lamps()` gives the current lamp list.

    Corrects the IP addresses of the lamps you have, and returns {"found": [...], "updated": [...],
    "missing": [names of lamps that did not answer]}. Keys are never in the result, only "has_key".
    """
    found = tuya.scan_network(out=out)
    changes = save_addresses(found)
    for name, old, new in changes:
        out(f"{name}: IP address {old or '(none)'} -> {new}")
    mine = {l["id"]: l for l in read_lamps()}
    known = known_devices()
    new_ids = [i for i in found if i not in mine and not (known.get(i) or {}).get("key")]
    if new_ids and tuya.saved_credentials()[0]:
        out(f"{len(new_ids)} new device(s) without a key. Asking your Tuya account for the keys...")
        try:
            tuya.fetch_devices(out=out)
            known = known_devices()
        except tuya.TuyaError as e:                 # e.g. the trial expired: the key can still be typed in
            out(str(e))
    rows = []
    for i, s in found.items():
        d = known.get(i) or {}
        cat = d.get("category")
        rows.append({"id": i, "ip": s.get("ip") or "", "version": str(s.get("version") or ""),
                     "name": (mine.get(i) or {}).get("name") or (d.get("name") or "").strip(),
                     "added": i in mine, "has_key": bool(d.get("key")),
                     "light": None if not cat else cat in tuya.LIGHT_CATEGORIES})
    rows.sort(key=lambda r: (r["added"], r["light"] is False, not r["has_key"], r["name"].lower(), r["id"]))
    return {"found": rows, "updated": [{"name": n, "old": a, "new": b} for n, a, b in changes],
            "missing": [l.get("name") or i for i, l in mine.items() if i not in found]}


def clean_lamp(d):
    """Check what was typed in for a new lamp. ValueError says what is wrong."""
    def text(k, limit):
        v = d.get(k, "")
        if v is None:
            v = ""
        if not isinstance(v, str) or len(v) > limit:
            raise ValueError(f"invalid value for {k}")
        return v.strip()
    lid, key, ip = text("id", 60), text("key", 60), text("ip", 60)
    name, version = text("name", 60), text("version", 10)
    if not _ID.match(lid):
        raise ValueError("The device ID is not right: it is about 20 letters and digits, without spaces.")
    if key and len(key) != KEY_LENGTH:
        raise ValueError(f"The local key must have exactly {KEY_LENGTH} characters; this one has {len(key)}.")
    if version and version not in PROTOCOLS:
        raise ValueError("unknown protocol version")
    return {"id": lid, "key": key, "ip": ip, "name": name, "version": version}


def looks_like_lamp(dps):
    """Lamps have an on/off switch plus a light mode; a smart plug has other data points."""
    return isinstance(dps.get("20"), bool) or isinstance(dps.get("21"), str) \
        or (isinstance(dps.get("1"), bool) and isinstance(dps.get("2"), str))


def probe(lid, key, ip, version=""):
    """Connect to a lamp with this key. Returns (protocol version, its data points); TuyaError if it fails."""
    import tinytuya
    ok, _, err = tcp_reachable(ip)
    if not ok:
        raise tuya.TuyaError(f"{ip} does not respond ({err}). Is the lamp switched on, on the same network as this PC, "
                             "and is the IP address right?")
    err = ""
    for v in ([version] if version else PROTOCOLS):
        try:
            d = tinytuya.Device(lid, address=ip, local_key=key, version=float(v))
            d.set_socketTimeout(2.0)
            d.set_socketRetryLimit(1)
            st = d.status()
            try:
                d.close()
            except Exception:
                pass
        except Exception as e:
            err = str(e)
            continue
        if isinstance(st, dict) and isinstance(st.get("dps"), dict):
            return v, st["dps"]
        err = str(st.get("Error") if isinstance(st, dict) else "no answer")
    raise tuya.TuyaError(f"{ip} responds, but not to this key ({err}). Check the device ID and the local key. A lamp gets "
                         "a new key every time it is added to the Smart Life app again.")


def add_lamp(new, out=print, force=False, path=LAMPS):
    """Add one lamp (from clean_lamp) at the end of the lamp list, after trying it.

    An empty key is looked up in the last import, an empty IP address is searched on the network.
    force=True adds it even when it can't be reached now. A lamp that is in the list already gets the new
    key, address and name. Returns {"id", "name", "connected"}.
    """
    new = dict(new)
    d = known_devices().get(new["id"]) or {}
    new["key"] = new["key"] or d.get("key", "")
    if not new["key"]:
        raise tuya.TuyaError("This lamp needs its local key. Enter it, or use Import from Tuya: that gets the keys of "
                             "all your lamps at once.")
    if not new["ip"]:
        s = tuya.scan_network(out=out, want=[new["id"]]).get(new["id"]) or {}
        new["ip"] = s.get("ip") or ""
        new["version"] = new["version"] or str(s.get("version") or "")
        if new["ip"]:
            out(f"Found at {new['ip']}.")
        elif not force:
            raise tuya.TuyaError("The lamp was not found on the network. Is it switched on, and is the device ID right? "
                                 "You can also enter its IP address (your router shows it).")
    connected = False
    if new["ip"]:
        out(f"Connecting to {new['ip']}...")
        try:
            new["version"], dps = probe(new["id"], new["key"], new["ip"], new["version"])
            connected = True
            out(f"Connected, protocol {new['version']}.")
            if not looks_like_lamp(dps) and not force:
                raise tuya.TuyaError("This device answers, but it does not look like a lamp (a smart plug?).")
        except tuya.TuyaError as e:
            if not force:
                raise
            out(str(e))
    with _write_lock:
        lamps = _read_json(path, [])
        lamps = [l for l in lamps if isinstance(l, dict) and l.get("id")] if isinstance(lamps, list) else []
        old = next((l for l in lamps if l["id"] == new["id"]), None)
        name = new["name"] or (old or {}).get("name") or (d.get("name") or "").strip() or f"Lamp {len(lamps) + 1}"
        entry = {"name": name, "id": new["id"], "key": new["key"], "ip": new["ip"], "version": new["version"] or "3.3",
                 "enabled": (old or {}).get("enabled", True), "delay_ms": (old or {}).get("delay_ms", 0)}
        if old is not None:
            lamps[lamps.index(old)] = entry
        else:
            lamps.append(entry)
        _write_json(path, lamps)
    out(f"{name} {'updated' if old is not None else 'added'}.")
    return {"id": new["id"], "name": name, "connected": connected}


def remove_lamp(lid, path=LAMPS):
    """Take a lamp out of the list. ValueError if it isn't in there."""
    with _write_lock:
        lamps = _read_json(path, [])
        lamps = lamps if isinstance(lamps, list) else []
        rest = [l for l in lamps if not (isinstance(l, dict) and l.get("id") == lid)]
        if len(rest) == len(lamps):
            raise ValueError("unknown lamp")
        _write_json(path, rest)
    return rest


class AddressWatcher(threading.Thread):
    """During a show: a lamp that can't be reached may have a new IP address (routers hand out new ones).
    Search the network for it and let its thread connect to the new address."""
    FIRST_S = 8.0           # a lamp gets this long to connect before the first search
    AGAIN_S = 90.0          # time between searches while a lamp stays away

    def __init__(self, bulbs, halt):
        super().__init__(daemon=True)
        self.bulbs, self.halt_event = bulbs, halt

    def run(self):
        wait = self.FIRST_S
        while not self.halt_event.wait(wait) and running():
            wait = self.FIRST_S
            lost = [b for b in self.bulbs if not b.ok and b.err and b.cfg.get("id")]
            if lost:
                self.look_for(lost)
                wait = self.AGAIN_S

    def look_for(self, lost):
        try:
            t0 = time.monotonic()
            found = tuya.scan_network(out=lambda *_: None, want=[b.cfg["id"] for b in lost])
        except Exception as e:                      # never disturb the show
            log(f"address search failed: {e!r}")
            return
        log(f"address search for {', '.join(b.name for b in lost)}: {len(found)} device(s) in "
            f"{time.monotonic() - t0:.0f} s")
        for b in lost:
            s = found.get(b.cfg["id"]) or {}
            if s.get("ip") and s["ip"] != b.cfg.get("ip"):
                log(f"{b.name}: IP address {b.cfg.get('ip')} -> {s['ip']}")
                b.cfg = dict(b.cfg, ip=s["ip"], version=str(s.get("version") or b.cfg.get("version") or "3.3"))
        save_addresses({b.cfg["id"]: found[b.cfg["id"]] for b in lost if b.cfg["id"] in found})
