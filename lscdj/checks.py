"""Is everything ready for a set? The checks behind `check` and the Check page of the app, and the lamp test."""
import json
import os
import platform
import socket
import sys
import threading
import time

from . import __version__
from .audio import ffmpeg_exe
from .lamps import Bulb, halt_all
from .settings import LAMPS, OLD_LAMPS, OLD_SETTINGS, SETTINGS, load_settings

TUYA_PORT = 6668
MARKS = {"ok": "OK  ", "warn": "WARN", "bad": "FAIL", "info": "    "}


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


class Results:
    """Collects check results; with `out` (e.g. print) every line is also printed right away."""

    def __init__(self, out=None):
        self.items = []
        self.problems = 0
        self.warnings = 0
        self._out = out
        self._group = ""

    def group(self, title):
        if self._out:
            self._out(("\n" if self._group else "") + title)
        self._group = title

    def line(self, label, status, detail=""):
        if status == "bad":
            self.problems += 1
        elif status == "warn":
            self.warnings += 1
        self.items.append({"group": self._group, "label": label, "status": status, "detail": detail})
        if self._out:
            self._out(f"  [{MARKS[status]}] {label:<26} {detail}")

    def summary(self):
        if self.problems:
            return f"{plural(self.problems, 'problem')} found. Fix the FAIL lines above and run the check again."
        return "Ready for a set." + (f" {plural(self.warnings, 'warning')}." if self.warnings else "")


def tcp_reachable(ip, port=TUYA_PORT, timeout=1.5):
    t0 = time.perf_counter()
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True, (time.perf_counter() - t0) * 1000.0, ""
    except OSError as e:
        return False, None, str(e) or e.__class__.__name__


def check_lamp(l):
    """(name, status, detail) for one lamp: reachable, and does the key work?"""
    ip = l.get("ip") or ""
    name = l.get("name") or l.get("id", "lamp")
    if not ip:
        return name, "bad", "No IP address. Click Update IP addresses on the Lamps page, with the lamp switched on."
    ok, ms, err = tcp_reachable(ip)
    if not ok:
        return name, "bad", (f"{ip} does not respond ({err}). Check that the lamp is switched on and on the same "
                             "network. Its IP address may have changed: click Update IP addresses on the Lamps page.")
    try:
        import tinytuya
    except ImportError:
        return name, "warn", f"{ip} responds in {ms:.0f} ms. Key not checked: tinytuya is not installed."
    try:
        d = tinytuya.Device(l["id"], address=ip, local_key=l.get("key", ""), version=float(l.get("version") or 3.3))
        d.set_socketTimeout(2.0)
        d.set_socketRetryLimit(1)
        t0 = time.perf_counter()
        st = d.status()
        rtt = (time.perf_counter() - t0) * 1000.0
        try:
            d.close()
        except Exception:
            pass
    except Exception as e:
        return name, "bad", f"{ip}: {e}"
    if not isinstance(st, dict) or "Error" in st:
        err = st.get("Error") if isinstance(st, dict) else "no answer"
        return name, "bad", (f"{ip} responds, but reports: {err}. The key or protocol version is probably wrong. "
                             "Import the lamps from Tuya again (a lamp gets a new key when it is paired again).")
    return name, "ok", f"{ip}, protocol {l.get('version') or '3.3'}, key OK, responds in {rtt:.0f} ms"


def check_audio(res, timeout=4.0, input_name=None, input_loopback=None):
    try:
        # here, not at the top: it needs numpy (checked above)
        from .audio import buffer_frames, find_input, load_soundcard, windows_audio
        sc = load_soundcard()
    except Exception as e:
        res.line("Audio", "bad", f"The soundcard package cannot be loaded: {e}")
        return
    result = {}

    def measure():
        if input_name:
            dev = find_input(sc, input_name, input_loopback)
            if dev is None:
                result["err"] = f"the selected input '{input_name}' was not found. Choose another one under Settings."
                return
            result["name"] = dev.name
        else:
            spk = sc.default_speaker()
            result["name"] = spk.name
            dev = sc.get_microphone(id=str(spk.name), include_loopback=True)
        with dev.recorder(samplerate=44100, blocksize=buffer_frames(44100)) as rec:
            data = rec.record(numframes=44100)
        import numpy as np
        rms = float(np.sqrt(np.mean(np.square(data)))) if data.size else 0.0
        result["db"] = 20.0 * np.log10(rms + 1e-9)

    def probe():
        try:
            with windows_audio():                         # a thread of its own: COM must run here too
                measure()
        except Exception as e:
            result["err"] = str(e)

    th = threading.Thread(target=probe, daemon=True)
    th.start()
    th.join(timeout)
    name = result.get("name", "?")
    label = "Audio input" if input_name else "System sound"
    if "err" in result:
        res.line(label, "bad", f"{name}: {result['err']}")
    elif "db" not in result:
        res.line(label, "warn", f"{name}: no sound data within {timeout:.0f} s. This is normal on some PCs "
                                "when nothing is playing.")
    elif result["db"] < -70:
        res.line(label, "ok", f"{name}: works. Silent at the moment; play music to see the level.")
    else:
        res.line(label, "ok", f"{name}: works, level {result['db']:.0f} dB")


def collect(res, lamps_path=LAMPS, port=None, lamps=True, audio=True):
    """Run all checks into `res`. port=None skips the dashboard port (the app is using it itself)."""
    res.group("Software")
    py = sys.version_info
    installed = getattr(sys, "frozen", False)              # the Windows program: Python and the packages are in it
    if installed:
        res.line("Program", "ok", f"LSC DJ Sync {__version__} on {platform.system()} {platform.release()}")
    else:
        res.line("Python", "ok" if py >= (3, 8) else "bad",
                 f"{platform.python_version()} ({platform.architecture()[0]}) on {platform.system()} "
                 f"{platform.release()}" + ("" if py >= (3, 8) else ". Python 3.8 or newer is needed."))
    for mod, need, hint in (("numpy", True, ""), ("tinytuya", True, ""), ("soundcard", True, "live audio"),
                            ("qrcode", False, "Optional, for the QR code of the phone remote. Installed at "
                                              "the next start when this PC is online.")):
        try:
            m = __import__(mod)
            if not installed:
                res.line(mod, "ok", getattr(m, "__version__", getattr(m, "version", "")) or "installed")
        except Exception as e:
            if installed:
                res.line(mod, "bad" if need else "warn", f"This part of the program cannot be loaded ({e!r}). "
                                                         "Install LSC DJ Sync again.")
            elif need:
                res.line(mod, "bad", f"Not installed ({e.__class__.__name__}). Close LSC DJ Sync and start it "
                                     "again: it installs what is missing.")
            else:
                res.line(mod, "info", hint)
    res.line("ffmpeg", "info", "Found: setting the timing with a video works, and MP3, FLAC and M4A files can be "
             "analyzed." if ffmpeg_exe() else
             "Optional, not found. Needed to set the timing with a video and to analyze MP3, FLAC or M4A files. "
             "Installed at the next start when this PC is online.")

    res.group("Files")
    if not os.path.exists(SETTINGS) and (os.path.exists(OLD_SETTINGS) or os.path.exists(OLD_LAMPS)):
        res.line("v1.0.0 files", "info", f"{OLD_SETTINGS} and {OLD_LAMPS} found. They are converted at the "
                                         "next start.")
    cfg = load_settings()
    if os.path.exists(SETTINGS):
        res.line(SETTINGS, "ok", f"Timing {cfg.get('latency_ms', 100)} ms, control mode {cfg.get('dp', 'colour')}, "
                                 f"style {cfg.get('style', 'mix')}, colour theme {cfg.get('theme', 'auto')}")
    else:
        res.line(SETTINGS, "info", "Not created yet; the defaults are used. It is made at the first run.")
    lamp_path = lamps_path if os.path.exists(lamps_path) or lamps_path != LAMPS else \
        (OLD_LAMPS if os.path.exists(OLD_LAMPS) else LAMPS)
    enabled = []
    if not os.path.exists(lamp_path):
        res.line(lamp_path, "bad", "Not found. Add your lamps first, on the Lamps page of the app.")
    else:
        try:
            with open(lamp_path, encoding="utf-8") as f:
                data = json.load(f)
            enabled = [l for l in data if isinstance(l, dict) and l.get("enabled", True)]
            res.line(lamp_path, "ok" if enabled else "bad",
                     f"{plural(len(enabled), 'lamp')} enabled" if enabled
                     else "No lamps enabled. Enable at least one on the Lamps page.")
        except ValueError as e:
            res.line(lamp_path, "bad", f"Not valid JSON: {e}")

    if enabled and lamps:
        res.group("Lamps (left to right)")
        results = [None] * len(enabled)

        def worker(i, l):
            results[i] = check_lamp(l)
        threads = [threading.Thread(target=worker, args=(i, l), daemon=True) for i, l in enumerate(enabled)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(8.0)
        for i, r in enumerate(results):
            if r is None:
                res.line(enabled[i].get("name", f"Lamp {i + 1}"), "bad", "No answer within 8 s.")
            else:
                res.line(*r)

    if audio:
        res.group("Audio")
        check_audio(res, input_name=cfg.get("input") or None, input_loopback=cfg.get("input_loopback"))

    if port is not None:
        res.group("Phone remote")
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("0.0.0.0", port))
            res.line(f"Port {port}", "ok", "Free")
        except OSError:
            res.line(f"Port {port}", "warn", "In use. Is LSC DJ Sync already running? Otherwise choose another "
                                         "port with --web-port.")
        finally:
            s.close()
    return res


# --------------------------------------------------------------------------
# lamp test: colours, response time, speed
# --------------------------------------------------------------------------
TEST_COLOURS = (("red", (0, 1, 1)), ("green", (120, 1, 1)), ("blue", (240, 1, 1)),
                ("white", (0, 0, 1)), ("dimmed purple", (280, 1, 0.15)))


def lamp_test(lamps, dp="colour", out=print, speed_s=5.0, wait=1.5, stop=None):
    """Make every lamp go red, green, blue, white and purple, measure response times and the speed.

    Returns {lamp name: {"ok", "err", "rtt", "rate", "delay_tip"}}. The lamps' threads are stopped
    afterwards. `stop` (a threading.Event) ends the test early.
    """
    stop = stop or threading.Event()
    bulbs = [Bulb(l, dp, max_rate=4) for l in lamps]
    for b in bulbs:
        b.start()
    result = {b.name: {"ok": False, "err": "", "rtt": None, "rate": None, "delay_tip": 0} for b in bulbs}
    try:
        for name, hsv in TEST_COLOURS:
            if stop.is_set():
                return result
            out(f"-> {name}")
            for b in bulbs:
                b.set_target(hsv)
            stop.wait(wait)
            for b in bulbs:
                out(f"   {b.name:<25} {'OK' if b.ok else 'ERROR: ' + b.err}")
                result[b.name].update(ok=bool(b.ok), err=b.err)
        out("\nResponse time per lamp (round trip, median of 8 measurements):")
        rtts = {}
        for b in bulbs:
            ms = b.measure_rtt()
            if ms is None:
                out(f"   {b.name:<25} not connected")
            else:
                rtts[b.name] = ms
                result[b.name]["rtt"] = round(ms)
                out(f"   {b.name:<25} {ms:5.0f} ms")
        if len(rtts) > 1:
            slow = max(rtts.values())
            tips = [(nm, (slow - ms) / 2.0) for nm, ms in rtts.items() if (slow - ms) / 2.0 >= 10]
            if tips:
                out(f"\nAre the lamps visibly out of step? Give the faster lamps a \"delay_ms\" in {LAMPS}:")
                for nm, d in tips:
                    out(f"   {nm:<25} delay_ms = {d:.0f}")
                    result[nm]["delay_tip"] = int(round(d))
        if speed_s > 0 and not stop.is_set():
            out(f"\nSpeed test: switching as fast as possible for {speed_s:.0f} s...")
            t0 = time.monotonic()
            i = 0
            while time.monotonic() - t0 < speed_s and not stop.is_set():
                for b in bulbs:
                    b.set_target(((i * 90) % 360, 1, 1), urgent=True)
                i += 1
                time.sleep(0.05)
            for b in bulbs:
                result[b.name]["rate"] = round(b.send_rate(), 1)
            out("   sent: " + ", ".join(f"{b.name} {b.send_rate():.1f}/s" for b in bulbs))
        return result
    finally:
        halt_all(bulbs)
