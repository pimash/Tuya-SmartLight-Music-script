"""Getting the lamps from your Tuya account: local keys from the Tuya cloud, IP addresses from the network.

The cloud is only used once, to fetch the secret local key of every lamp (the same as tinytuya's wizard).
The show itself never uses the cloud.
"""
import threading

from .settings import _read_json, _write_json

DEVICES = "devices.json"          # tinytuya's device list (with the local keys)
TINYTUYA_CONFIG = "tinytuya.json"  # tinytuya's cloud credentials (Access ID / Secret / data center)

# Tuya data centers: code for tinytuya, name as on the Tuya developer website
REGIONS = (
    ("eu", "Central Europe"),
    ("eu-w", "Western Europe"),
    ("us", "Western America"),
    ("us-e", "Eastern America"),
    ("in", "India"),
    ("sg", "Singapore"),
    ("cn", "China"),
)

# Tuya product categories that are lights (bulbs, strips, ceiling and wall lights, ...)
LIGHT_CATEGORIES = {"dj", "dd", "fwd", "dc", "xdd", "fsd", "tgq", "tgkg", "gyd"}


class TuyaError(Exception):
    """Something went wrong with the Tuya cloud; the message says what to do."""


def explain(err):
    """Turn a Tuya cloud error into advice."""
    msg = ""
    if isinstance(err, dict):
        msg = str(err.get("Payload") or err.get("msg") or err.get("Error") or err)
    else:
        msg = str(err)
    low = msg.lower()
    if any(s in low for s in ("sign invalid", "clientid is invalid", "client_id", "1004", "1005", "secret")):
        return ("The Access ID or Access Secret is not right, or the data center does not match your project. "
                "Copy both again from your cloud project (Overview tab) and pick the data center of the project.")
    if any(s in low for s in ("28841002", "expired", "subscription")):
        return ("The free IoT Core trial of your Tuya project has expired. On platform.tuya.com open Cloud > "
                "Cloud Services (or Project Management), find IoT Core and click Extend Trial Period. Approval "
                "takes from minutes to a day or two. Then try again.")
    if any(s in low for s in ("permission", "1010", "1106", "no permissions")):
        return ("Tuya says the project has no permission. In your cloud project, open the Service API tab and "
                "make sure 'IoT Core' and 'Authorization Token Management' are authorized (subscribed). "
                "If they are, the free IoT Core trial may have expired: Cloud > Cloud Services (or Project "
                "Management) > IoT Core > Extend Trial Period.")
    if any(s in low for s in ("connection", "timed out", "timeout", "resolve", "network", "ssl")):
        return f"No connection to the Tuya cloud ({msg}). Is this PC online?"
    return f"Tuya cloud error: {msg}"


def saved_credentials():
    """(Access ID, data center) from tinytuya.json, without the secret; (None, None) if there are none."""
    cfg = _read_json(TINYTUYA_CONFIG, {})
    if not isinstance(cfg, dict) or not cfg.get("apiKey"):
        return None, None
    return cfg.get("apiKey"), cfg.get("apiRegion") or "eu"


def fetch_devices(api_key=None, api_secret=None, region=None, out=print):
    """Fetch all devices of the linked Smart Life account from the Tuya cloud (with their local keys).

    Without a key and secret the ones saved in tinytuya.json are used. Saves tinytuya.json and
    devices.json (the same files as tinytuya's wizard) and returns the device list.
    """
    try:
        import tinytuya
    except ImportError:
        raise TuyaError("The 'tinytuya' package is missing. Close LSC DJ Sync and start it again: it "
                        "installs what is missing.") from None
    saved = _read_json(TINYTUYA_CONFIG, {}) or {}
    api_key = (api_key or "").strip() or saved.get("apiKey", "")
    api_secret = (api_secret or "").strip() or saved.get("apiSecret", "")
    region = (region or "").strip() or saved.get("apiRegion", "") or "eu"
    if not api_key or not api_secret:
        raise TuyaError("Fill in the Access ID and the Access Secret of your Tuya cloud project.")
    if region not in dict(REGIONS):
        raise TuyaError(f"Unknown data center '{region}'.")
    out(f"Connecting to the Tuya cloud ({dict(REGIONS)[region]} data center)...")
    try:
        cloud = tinytuya.Cloud(apiRegion=region, apiKey=api_key, apiSecret=api_secret)
    except Exception as e:                      # tinytuya raises on bad input or no network
        raise TuyaError(explain(str(e))) from None
    if cloud.error:
        raise TuyaError(explain(cloud.error))
    out("Connected. Fetching your devices and their local keys...")
    old = _read_json(DEVICES, [])
    try:
        devs = cloud.getdevices(False, oldlist=old if isinstance(old, list) else [])
    except Exception as e:
        raise TuyaError(explain(str(e))) from None
    if not isinstance(devs, list):
        raise TuyaError(explain(devs))
    _write_json(TINYTUYA_CONFIG, {"apiKey": api_key, "apiSecret": api_secret, "apiRegion": region,
                                  "apiDeviceID": ""})
    if not devs:
        raise TuyaError("Your Tuya project has no devices. Link your Smart Life account to the project "
                        "(Devices > Link Tuya App Account > Add App Account, scan the QR code with Smart Life). "
                        "Linked already? Then the project's data center is not the one of your Smart Life account "
                        "(Netherlands and Belgium: Central Europe). Add the right data center to the project "
                        "(Overview tab, edit) and choose it here.")
    _write_json(DEVICES, devs)
    lights = sum(1 for d in devs if d.get("category") in LIGHT_CATEGORIES)
    out(f"{len(devs)} device(s) found, {lights} of them light(s). Saved to {DEVICES}.")
    return devs


_scan_lock = threading.Lock()          # one search at a time: it listens on fixed network ports


def scan_network(out=print, want=None):
    """Find Tuya devices on the network: {device id: {"ip", "version", ...}} (takes about 20 s).

    Lamps announce themselves every few seconds, and answer a broadcast. No connection is made to them, so a
    running show is not disturbed. With `want` (device ids) it stops as soon as those are found.
    """
    import tinytuya
    out("Searching the network for your lamps (about 20 seconds)...")
    with _scan_lock:
        try:
            if want:
                from tinytuya import scanner
                found = scanner.devices(verbose=False, poll=False, byID=True, wantids=list(want))
            else:
                found = tinytuya.deviceScan(verbose=False, poll=False, byID=True)
        except (TypeError, ImportError):        # older tinytuya
            found = {v.get("gwId"): v for v in tinytuya.deviceScan(False).values()}
        except OSError as e:
            raise TuyaError(f"The network can't be searched now ({e}). Is another program searching for Tuya "
                            "devices? Close it, or enter the IP address yourself.") from None
    found = {k: v for k, v in (found or {}).items() if k}
    out(f"{len(found)} Tuya device(s) answered on the network.")
    return found


def build_lamps(devices, found=None, existing=None, include_all=False):
    """lamps.json entries for the lights in `devices`.

    Lamps that are already in `existing` keep their place, name, on/off and delay; new lamps are added
    at the end. IP addresses and protocol versions come from the network scan (`found`) when possible.
    """
    found = found or {}
    old = {l.get("id"): l for l in (existing or []) if isinstance(l, dict) and l.get("id")}
    devs = [d for d in devices if isinstance(d, dict) and d.get("id")
            and (include_all or d.get("category") in LIGHT_CATEGORIES)]
    by_id = {d["id"]: d for d in devs}

    def entry(d):
        prev = old.get(d["id"], {})
        s = found.get(d["id"]) or {}
        return {
            "name": prev.get("name") or (d.get("name") or d["id"]).strip(),
            "id": d["id"],
            "key": d.get("key", "") or prev.get("key", ""),
            "ip": s.get("ip") or d.get("ip") or prev.get("ip", ""),
            "version": str(s.get("version") or d.get("version") or prev.get("version") or "3.3"),
            "enabled": prev.get("enabled", True),
            "delay_ms": prev.get("delay_ms", 0),
        }

    out = [entry(by_id[l["id"]]) for l in (existing or []) if isinstance(l, dict) and l.get("id") in by_id]
    known = {l["id"] for l in out}
    out += [entry(d) for d in devs if d["id"] not in known]
    return out
