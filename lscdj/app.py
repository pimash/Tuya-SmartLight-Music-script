"""The app: one window with buttons for everything, so no commands have to be typed.

`python lsc_dj.py` (or start.bat) starts a small web server on this PC and opens the app in its own
window (Microsoft Edge or Chrome in app mode, otherwise the default browser). The show runs in this
Python process; the window only shows it and sends what you click. The phone dashboard still works:
it is the /live page of the same server.

Everything that changes something on this PC (files, lamps, quitting) is only accepted from this PC
itself; the phone (and everyone else) only gets the live dashboard, and always needs the secret key.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlparse

from . import __version__, checks, discover, rekordbox_library, rekordbox_sync, runtime, takeover, tuya, updates
from .audio import AudioFileError, AudioSource, windows_audio
from .dashboard import Dashboard, _make_handler, lan_ips, validate
from .engine import MAX_LATENCY_MS, PAUSE_COLOUR, Engine
from .lamps import DP_MODES, Bulb, halt_all, set_light
from .live import apply_commands
from .runtime import PreciseTimers, log
from .settings import (LAMPS, _read_json, _write_json, _write_lock, count_lamps, load_settings, migrate,
                       save_settings, web_token)
from .show import STYLES, THEMES
from .video_timing import ShowMemory

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
ICON = os.path.join(WEB_DIR, "icon.ico")
RECORDINGS = "recordings"
AUDIO_EXT = (".wav", ".mp3", ".flac", ".m4a", ".aif", ".aiff", ".ogg")
MAX_BODY = 64 * 1024
IDENTIFY_COLOUR = (0.0, 0.0, 1.0)       # white, full
DARK = (0.0, 0.0, 0.0)                   # as dark as a lamp goes while it stays on
IDLE_RELEASE_S = 90.0
AFTER_SHOW = ("warm", "off")             # what the lamps do when a show stops


class Busy(Exception):
    """Cannot do this now (e.g. the show is running); the message says why."""


# --------------------------------------------------------------------------
# lamp list (lamps.json) for the app: all lamps, also switched-off ones, never the keys to the browser
# --------------------------------------------------------------------------
def read_lamps(path=LAMPS):
    data = _read_json(path, [])
    return [l for l in data if isinstance(l, dict) and l.get("id")] if isinstance(data, list) else []


def public_lamps(lamps):
    return [{"id": l["id"], "name": l.get("name") or l["id"], "ip": l.get("ip", ""),
             "version": str(l.get("version") or "3.3"), "enabled": bool(l.get("enabled", True)),
             "delay_ms": int(l.get("delay_ms", 0) or 0), "has_key": bool(l.get("key"))} for l in lamps]


_IP = re.compile(r"^(25[0-5]|2[0-4]\d|1?\d?\d)(\.(25[0-5]|2[0-4]\d|1?\d?\d)){3}$")


def update_lamps(current, new):
    """Apply the order, names, IP addresses, on/off and delays from the app to the lamp list (keys stay)."""
    if not isinstance(new, list):
        raise ValueError("lamps must be a list")
    by_id = {l["id"]: l for l in current}
    ids = [n.get("id") if isinstance(n, dict) else None for n in new]
    if sorted(i for i in ids if i) != sorted(by_id) or len(ids) != len(by_id):
        raise ValueError("the lamp list changed in the meantime; reload the page")
    out = []
    for n in new:
        l = dict(by_id[n["id"]])
        name = n.get("name", l.get("name"))
        if not isinstance(name, str) or not name.strip() or len(name) > 60:
            raise ValueError("every lamp needs a name (at most 60 characters)")
        l["name"] = name.strip()
        ip = n.get("ip", l.get("ip", ""))
        if not isinstance(ip, str) or (ip.strip() and not _IP.match(ip.strip())):
            raise ValueError(f"'{ip}' is not an IP address (like 192.168.1.23)")
        l["ip"] = ip.strip()
        en = n.get("enabled", l.get("enabled", True))
        if not isinstance(en, bool):
            raise ValueError("enabled must be true or false")
        l["enabled"] = en
        d = n.get("delay_ms", l.get("delay_ms", 0))
        if isinstance(d, bool) or not isinstance(d, (int, float)) or not 0 <= d <= 500:
            raise ValueError("delay must be 0-500 ms")
        l["delay_ms"] = int(round(d))
        out.append(l)
    return out


def by_id(lamps):
    return {l["id"]: l for l in lamps}


def position_names(n):
    if n == 1:
        return ["Lamp"]
    if n == 2:
        return ["Left", "Right"]
    if n == 3:
        return ["Left", "Middle", "Right"]
    return [f"Lamp {i + 1}" + (" (left)" if i == 0 else " (right)" if i == n - 1 else "") for i in range(n)]


# --------------------------------------------------------------------------
# background jobs (check, lamp test, getting the lamps from Tuya, analyzing a recording)
# --------------------------------------------------------------------------
def _lower_first(text):
    return text[:1].lower() + text[1:]


class Job:
    def __init__(self, kind, title):
        self.kind, self.title = kind, title
        self.state = "running"
        self.lines = []
        self.progress = None
        self.result = None
        self.error = ""
        self.started = time.time()
        self.ended = None
        self.stop = threading.Event()

    def log(self, text=""):
        for line in str(text).split("\n"):
            self.lines.append(line)
        del self.lines[:-400]

    def to_dict(self):
        return {"kind": self.kind, "title": self.title, "state": self.state, "lines": self.lines[-200:],
                "progress": self.progress, "result": self.result, "error": self.error,
                "seconds": round((self.ended or time.time()) - self.started, 1)}


class Jobs:
    def __init__(self):
        self.lock = threading.Lock()
        self.job = None
        self.last = {}                                   # kind -> the last job of that kind

    def busy(self):
        return self.job is not None and self.job.state == "running"

    def start(self, kind, title, fn):
        with self.lock:
            if self.busy():
                raise Busy(f"Wait until the {_lower_first(self.job.title)} is done.")
            job = self.job = self.last[kind] = Job(kind, title)

        def run():
            try:
                job.result = fn(job)
                job.state = "done"
            except Busy as e:
                job.error, job.state = str(e), "error"
            except tuya.TuyaError as e:
                job.error, job.state = str(e), "error"
            except SystemExit as e:
                job.error, job.state = e.code if isinstance(e.code, str) and e.code else "Stopped.", "error"
            except Exception as e:                     # never take the app down
                log(f"job {kind} failed: {e!r}")
                job.error, job.state = f"{e.__class__.__name__}: {e}", "error"
            finally:
                job.ended = time.time()
        threading.Thread(target=run, daemon=True).start()
        return job

    def cancel(self):
        if self.job is not None:
            self.job.stop.set()

    def to_dict(self):
        return self.job.to_dict() if self.job is not None else None

    def all(self):
        return {k: j.to_dict() for k, j in self.last.items()}


# --------------------------------------------------------------------------
# "which lamp is this?": light one lamp, the others go dark
# --------------------------------------------------------------------------
class Identifier:
    def __init__(self):
        self.lock = threading.Lock()
        self.bulbs = {}
        self.lit = None
        self.last = 0.0

    def light(self, lamps, lamp_id, dp="colour"):
        with self.lock:
            for l in lamps:
                b = self.bulbs.get(l["id"])
                if b is None or b.cfg.get("ip") != l.get("ip") or b.cfg.get("key") != l.get("key"):
                    if b is not None:
                        halt_all([b])
                    b = Bulb(dict(l, delay_ms=0), dp, max_rate=6)
                    b.start()
                    self.bulbs[l["id"]] = b
            for i, b in self.bulbs.items():
                if lamp_id is None:
                    b.set_target(PAUSE_COLOUR)
                else:
                    b.set_target(IDENTIFY_COLOUR if i == lamp_id else DARK, urgent=True)
            self.lit = lamp_id
            self.last = time.monotonic()

    def status(self):
        return {i: {"ok": bool(b.ok), "err": b.err} for i, b in list(self.bulbs.items())}

    def release(self, calm=True):
        """Give the lamps back (to the show or a test); they end in calm warm light."""
        with self.lock:
            if not self.bulbs:
                return
            if calm:
                for b in self.bulbs.values():
                    b.set_target(PAUSE_COLOUR, urgent=True)
                time.sleep(0.4)
            halt_all(list(self.bulbs.values()))
            self.bulbs = {}
            self.lit = None

    def tick(self):
        if self.bulbs and time.monotonic() - self.last > IDLE_RELEASE_S:
            self.release()


# --------------------------------------------------------------------------
# the live show in a background thread
# --------------------------------------------------------------------------
class ShowRunner:
    def __init__(self, app):
        self.app = app
        self.lock = threading.Lock()
        self.thread = None
        self.halt = None
        self.src = None
        self.bulbs = []
        self.engine = None
        self.info = {"running": False, "starting": False, "error": "", "since": None, "recording": None,
                     "sim": False, "calibrate": False, "lamps": 0, "input": ""}

    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, opts):
        with self.lock:
            if self.busy():
                raise Busy("The show is already running.")
            self.halt = threading.Event()
            self.info.update(running=False, starting=True, error="", since=None, recording=None,
                             sim=bool(opts.get("sim")), calibrate=bool(opts.get("calibrate")))
            self.thread = threading.Thread(target=self._run, args=(dict(opts), self.halt), daemon=True)
            self.thread.start()

    def stop(self, wait=4.0):
        th, halt = self.thread, self.halt
        if halt is None or th is None:
            return
        halt.set()
        src = self.src
        if src is not None:
            src.halt()
        th.join(wait)

    def status(self):
        d = dict(self.info)
        d["running"] = d["running"] and self.busy()
        d["starting"] = d["starting"] and self.busy()
        return d

    def _run(self, opts, halt):
        with windows_audio():                                # the sound card is used from this thread
            self._show(opts, halt)

    def _show(self, opts, halt):
        bulbs, src, engine, gen, rbx = [], None, None, None, None
        lamps, after = [], "warm"
        persist = not opts.get("sim") and not opts.get("file")
        dp = "colour"
        try:
            cfg = load_settings()
            dp = cfg.get("dp", "colour") if cfg.get("dp") in DP_MODES else "colour"
            lat = min(MAX_LATENCY_MS, max(0.0, float(cfg.get("latency_ms", 100.0))))
            gamma = float(cfg.get("gamma", 1.0))
            after = "warm" if opts.get("sim") else cfg.get("after_show", "warm")
            if opts.get("sim"):
                lamps = [{"name": l.get("name") or f"Lamp {i + 1}"} for i, l in
                         enumerate([l for l in read_lamps() if l.get("enabled", True)] or [{}] * 3)]
            else:
                lamps = [l for l in read_lamps() if l.get("enabled", True)]
                if not lamps:
                    raise Busy("No lamps yet. Add your lamps on the Lamps page, "
                               "or select 'Preview without lamps' to try the show on screen.")
            bulbs = [Bulb(l, dp, 10.0, sim=bool(opts.get("sim")), gamma=gamma) for l in lamps]
            self.bulbs = bulbs
            for b in bulbs:
                b.start()
            if not opts.get("sim"):
                discover.AddressWatcher(bulbs, halt).start()     # follows lamps that got a new IP address
            rec = None
            if opts.get("record") and not opts.get("file"):
                os.makedirs(RECORDINGS, exist_ok=True)
                rec = os.path.join(RECORDINGS, time.strftime("set-%Y-%m-%d_%H-%M.wav"))
            src = AudioSource(input_name=cfg.get("input") or None, wav_path=opts.get("file"), rec_path=rec,
                              input_loopback=cfg.get("input_loopback"))
            self.src = src
            gen = src.blocks()
            try:
                first = next(gen)
            except StopIteration:
                raise Busy("No audio received.") from None
            except ImportError:
                raise Busy("The 'soundcard' package is missing. Close LSC DJ Sync and start it again: it "
                           "installs what is missing.") from None
            rbx = rekordbox_sync.from_settings(cfg, src.sr)      # finds out by itself, in the background, if it can work
            now = time.monotonic()
            engine = Engine(src.sr, src.block, len(bulbs), lat, rbx=rbx, safe=bool(opts.get("safe", cfg.get("safe"))),
                            style=cfg.get("style", "mix"), theme=cfg.get("theme", "auto"),
                            max_brightness=float(cfg.get("max_brightness", 1.0)), now=now)
            if opts.get("calibrate"):
                engine.show.calib = True
            engine.memory = self.app.memory = ShowMemory(src.sr, src.block)
            self.engine = engine
            log(f"=== app: show started ({len(bulbs)} lamps, sim={bool(opts.get('sim'))}, record={rec}) ===")
            self.info.update(running=True, starting=False, since=time.time(), recording=rec, lamps=len(bulbs),
                             input=cfg.get("input") or "")
            state = {"dp": dp, "extra": {"dp": dp, "version": __version__, "recording": rec,
                                         "sim": bool(opts.get("sim"))}}
            self.app.pending()                               # forget clicks from before the start
            with PreciseTimers():
                for block in _chain(first, gen):
                    if halt.is_set() or not runtime.running():
                        break
                    now = time.monotonic()
                    cmds = self.app.pending()
                    if cmds:
                        apply_commands(cmds, engine, bulbs, state, now, persist)
                    res = engine.step(block, now)
                    if res is None:
                        continue
                    ev, colours = res
                    for b, c in zip(bulbs, colours):
                        b.set_target(c, engine.show.urgent, ev["tick_eta"])
                    if self.app.want_publish(now):
                        self.app.publish(engine.snapshot(bulbs, state["extra"]), now)
            dp = state["dp"]
        except Busy as e:
            self.info["error"] = str(e)
        except SystemExit as e:                              # audio device problems end with a message
            self.info["error"] = e.code if isinstance(e.code, str) and e.code else "The show stopped."
        except Exception as e:
            log(f"app: show crashed: {e!r}")
            self.info["error"] = f"The show stopped: {e.__class__.__name__}: {e}"
        finally:
            if gen is not None:
                try:
                    gen.close()                              # releases the sound card here, while COM still runs
                except Exception as e:
                    log(f"app: closing the audio input: {e!r}")
            if src is not None:
                src.halt()
                src.close()
            if rbx is not None:
                rbx.close()
            if bulbs:
                if after != "off":
                    for b in bulbs:
                        b.set_target(PAUSE_COLOUR, urgent=True)     # end in calm warm light
                    time.sleep(0.5)
                halt_all(bulbs)
                if after == "off":
                    failed = [e for e in set_light([b.cfg for b in bulbs if b.cfg.get("ip")], {"mode": "off"}).values() if e]
                    if failed:
                        log(f"app: {len(failed)} lamp(s) not switched off after the show: {failed[0]}")
            if engine is not None and persist:
                save_settings({"latency_ms": engine.latency_ms, "dp": dp, "style": engine.show.style,
                               "theme": engine.show.theme, "max_brightness": round(engine.max_brightness, 2)})
            if engine is not None:
                log("app: show stopped" + (f" ({engine.errors} errors caught)" if engine.errors else ""))
            self.src, self.bulbs, self.engine = None, [], None
            self.info.update(running=False, starting=False)
            self.app.publish({"stopped": True, "version": __version__})


def _chain(first, gen):
    yield first
    yield from gen


# --------------------------------------------------------------------------
# settings from the app
# --------------------------------------------------------------------------
def _num(lo, hi):
    def check(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise ValueError
        return v
    return check


def _bool(v):
    if not isinstance(v, bool):
        raise ValueError
    return v


def _input_name(v):
    if v is None or v == "":
        return None
    if not isinstance(v, str) or len(v) > 200:
        raise ValueError
    return v


def _folder(v):
    """The folder with rekordbox's library, or None = where rekordbox normally keeps it."""
    v = v.strip().strip('"') if isinstance(v, str) else v
    if v is None or v == "":
        return None
    if not isinstance(v, str) or len(v) > 400:
        raise ValueError
    if os.path.basename(v).lower() == "master.db":
        v = os.path.dirname(v)
    return v


def _choice(options):
    def check(v):
        if v not in options:
            raise ValueError
        return v
    return check


SETTINGS_FIELDS = {
    "input": _input_name,
    "input_loopback": lambda v: None if v is None else _bool(v),
    "latency_ms": _num(0, MAX_LATENCY_MS),
    "dp": _choice(DP_MODES),
    "style": _choice(STYLES),
    "theme": _choice(tuple(THEMES)),
    "max_brightness": _num(0.05, 1.0),
    "gamma": _num(1.0, 3.0),
    "safe": _bool,
    "record": _bool,
    "after_show": _choice(AFTER_SHOW),
    "rekordbox": _bool,
    "rekordbox_folder": _folder,
}
LIVE_FIELDS = ("latency_ms", "dp", "style", "theme", "max_brightness")
SETTING_DEFAULTS = {"input": None, "input_loopback": None, "latency_ms": 100, "dp": "colour", "style": "mix", "theme": "auto",
                    "max_brightness": 1.0, "gamma": 1.0, "safe": False, "record": False,
                    "after_show": "warm", "rekordbox": True, "rekordbox_folder": None}


def validate_settings(d):
    if not isinstance(d, dict) or not d:
        raise ValueError("nothing to save")
    out = {}
    for k, v in d.items():
        if k not in SETTINGS_FIELDS:
            raise ValueError(f"unknown setting: {k}")
        try:
            out[k] = SETTINGS_FIELDS[k](v)
        except ValueError:
            raise ValueError(f"invalid value for {k}") from None
    return out


# --------------------------------------------------------------------------
# recordings
# --------------------------------------------------------------------------
def _wav_seconds(path):
    import wave
    try:
        with wave.open(path, "rb") as w:
            return round(w.getnframes() / float(w.getframerate()), 1)
    except Exception:
        return None


def list_recordings(extra=(), more_folders=()):
    seen, out = set(), []
    folders = [RECORDINGS, ".", *(f for f in more_folders if isinstance(f, str))]
    for folder in folders:
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for n in names:
            p = os.path.abspath(os.path.join(folder, n))
            if n.lower().endswith(AUDIO_EXT) and os.path.isfile(p) and p not in seen:
                seen.add(p)
    for p in extra:
        if isinstance(p, str) and os.path.isfile(p):
            seen.add(os.path.abspath(p))
    from .report import default_marks_path, default_report_path
    for p in seen:
        st = os.stat(p)
        rep = default_report_path(p)
        out.append({"path": p, "name": os.path.basename(p), "folder": os.path.dirname(p), "bytes": st.st_size,
                    "modified": st.st_mtime, "seconds": _wav_seconds(p) if p.lower().endswith(".wav") else None,
                    "report": rep if os.path.exists(rep) else None,
                    "marks": os.path.exists(default_marks_path(p))})
    out.sort(key=lambda r: -r["modified"])
    return out


# --------------------------------------------------------------------------
# things only this PC can do: a file dialog, opening files and folders, the window
# --------------------------------------------------------------------------
def in_sta_thread(fn):
    """Windows: run fn() in a new thread with COM in single-threaded mode and return its result.

    The file dialog and Explorer want that mode. The web server's threads may already run COM in the other
    (multithreaded) mode for the sound card, and a thread can't switch.
    """
    if os.name != "nt":
        return fn()
    out = {}

    def run():
        import ctypes
        ole32 = ctypes.windll.ole32
        hr = ole32.CoInitializeEx(None, 0x2 | 0x4)       # COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE
        try:
            out["value"] = fn()
        except BaseException as e:                       # handed over to the caller below
            out["error"] = e
        finally:
            if hr in (0, 1):
                ole32.CoUninitialize()
    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join()
    if "error" in out:
        raise out["error"]
    return out.get("value")


def choose_audio_file():
    """Windows file dialog for a recording. Returns the path, "" when cancelled, None when not possible."""
    if os.name != "nt":
        return None
    return in_sta_thread(_file_dialog)


def _file_dialog():
    try:
        import ctypes
        from ctypes import wintypes

        class OPENFILENAMEW(ctypes.Structure):
            _fields_ = [("lStructSize", wintypes.DWORD), ("hwndOwner", wintypes.HWND),
                        ("hInstance", wintypes.HINSTANCE), ("lpstrFilter", wintypes.LPCWSTR),
                        ("lpstrCustomFilter", wintypes.LPWSTR), ("nMaxCustFilter", wintypes.DWORD),
                        ("nFilterIndex", wintypes.DWORD), ("lpstrFile", wintypes.LPWSTR),
                        ("nMaxFile", wintypes.DWORD), ("lpstrFileTitle", wintypes.LPWSTR),
                        ("nMaxFileTitle", wintypes.DWORD), ("lpstrInitialDir", wintypes.LPCWSTR),
                        ("lpstrTitle", wintypes.LPCWSTR), ("Flags", wintypes.DWORD),
                        ("nFileOffset", wintypes.WORD), ("nFileExtension", wintypes.WORD),
                        ("lpstrDefExt", wintypes.LPCWSTR), ("lCustData", wintypes.LPARAM),
                        ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", wintypes.LPCWSTR),
                        ("pvReserved", ctypes.c_void_p), ("dwReserved", wintypes.DWORD),
                        ("FlagsEx", wintypes.DWORD)]

        pattern = ";".join("*" + e for e in AUDIO_EXT)
        filt = ctypes.create_unicode_buffer(f"Recordings ({pattern})\0{pattern}\0All files (*.*)\0*.*\0\0")
        buf = ctypes.create_unicode_buffer(4096)
        start_dir = ctypes.create_unicode_buffer(os.path.abspath(RECORDINGS if os.path.isdir(RECORDINGS) else "."))
        title = ctypes.create_unicode_buffer("Choose a recording of a set")
        ofn = OPENFILENAMEW()
        ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
        ofn.hwndOwner = ctypes.windll.user32.GetForegroundWindow()
        ofn.lpstrFilter = ctypes.cast(filt, wintypes.LPCWSTR)
        ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
        ofn.nMaxFile = 4096
        ofn.lpstrInitialDir = ctypes.cast(start_dir, wintypes.LPCWSTR)
        ofn.lpstrTitle = ctypes.cast(title, wintypes.LPCWSTR)
        ofn.Flags = 0x00080000 | 0x00001000 | 0x00000800 | 0x00000008   # explorer, must exist, no chdir
        if ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):
            return buf.value
        return ""
    except Exception as e:
        log(f"file dialog failed: {e!r}")
        return None


def open_path(path):
    """Open a file or folder with its normal program (Explorer, the browser, ...)."""
    try:
        if os.name == "nt":
            in_sta_thread(lambda: os.startfile(path))       # noqa: S606 (local file chosen by the app)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception as e:
        log(f"cannot open {path}: {e!r}")
        return False


def _app_browsers():
    if os.name != "nt":
        return [shutil.which(n) for n in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser")
                if shutil.which(n)]
    out = []
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if not base:
            continue
        for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            p = os.path.join(base, rel)
            if os.path.isfile(p):
                out.append(p)
    return out


def open_window(url):
    """Open the app in its own window (Edge/Chrome app mode), otherwise in the normal browser."""
    for exe in _app_browsers():
        try:
            subprocess.Popen([exe, f"--app={url}", "--window-size=1280,900"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "window"
        except OSError:
            continue
    try:
        import webbrowser
        if webbrowser.open(url):
            return "browser"
    except Exception:
        pass
    return None


# Paths go in through environment variables, so no character in a folder name can break the command.
_SHORTCUT_PS = """
$ErrorActionPreference = 'Stop'
$folder = $env:LSCDJ_LINK_FOLDER
if (-not $folder) { $folder = [Environment]::GetFolderPath('Desktop') }
$link = Join-Path $folder 'LSC DJ Sync.lnk'
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
$s.TargetPath = $env:LSCDJ_TARGET
$s.WorkingDirectory = Split-Path $env:LSCDJ_TARGET
$s.IconLocation = $env:LSCDJ_ICON
$s.Description = 'LSC DJ Sync'
$s.WindowStyle = [int]$env:LSCDJ_STYLE
$s.Save()
"""


def create_shortcut(folder=None):
    """Windows: a shortcut on the desktop to the installed program, or to start.bat with its black window
    minimised. True if it worked."""
    if os.name != "nt":
        raise Busy("Shortcuts can only be made on Windows.")
    if getattr(sys, "frozen", False):
        target, icon, style = sys.executable, sys.executable + ",0", 1
    else:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        target, icon, style = os.path.join(root, "start.bat"), ICON, 7
    env = dict(os.environ, LSCDJ_TARGET=target, LSCDJ_ICON=icon, LSCDJ_STYLE=str(style),
               LSCDJ_LINK_FOLDER=folder or "")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SHORTCUT_PS], env=env,
                           capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"shortcut: {e!r}")
        raise Busy("The shortcut could not be made.") from None
    if r.returncode != 0:
        log("shortcut: " + r.stderr.decode("utf-8", "replace").strip().replace("\n", " | "))
        raise Busy("The shortcut could not be made. The details are in lsc_dj.log.")
    return True


def qr_svg(text):
    """QR code as SVG (needs the optional 'qrcode' package), else None."""
    try:
        import io

        import qrcode
        import qrcode.image.svg
    except ImportError:
        return None
    try:
        img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, border=2)
        buf = io.BytesIO()
        img.save(buf)
        return buf.getvalue()
    except Exception:
        return None


# --------------------------------------------------------------------------
# the app server
# --------------------------------------------------------------------------
class App(Dashboard):
    def __init__(self, port=8765, token="", host="0.0.0.0"):
        super().__init__(port=port, token=token, host=host)
        self.live_page = self.page                           # the phone dashboard: /live
        with open(os.path.join(WEB_DIR, "app.html"), encoding="utf-8") as f:
            page = f.read()
        page = (page.replace("__THEMES__", json.dumps(THEMES))
                    .replace("__STYLES__", json.dumps(list(STYLES)))
                    .replace("__DP_MODES__", json.dumps(list(DP_MODES)))
                    .replace("__REGIONS__", json.dumps([list(r) for r in tuya.REGIONS]))
                    .replace("__VERSION__", __version__))
        self.page = page.encode("utf-8")
        self.show = ShowRunner(self)
        self.jobs = Jobs()
        self.ident = Identifier()
        self.quit_event = threading.Event()
        self.light_lock = threading.Lock()                    # one plain-light command at a time
        with open(ICON, "rb") as f:
            self.icon = f.read()
        self._lan = (-1e9, [])                                # (when, IP addresses of this PC)
        self.installed = False                                # the installed Windows program: see desktop.py
        self.taken_over = None                                # what was taken over from an earlier version
        self.update = None                                    # the newer version that was found on GitHub
        self.show_window = None                               # brings the program window to the front
        self.choose_folder = None                             # asks for a folder; returns "" when cancelled
        self.own_window = False                               # closing the window stops the program: see desktop.py

    def _handler(self):
        return _make_app_handler(self)

    # ---- state for the window ----
    def phone_url(self):
        now = time.monotonic()
        if now - self._lan[0] > 30.0:                         # the window asks every second: look up now and then
            self._lan = (now, lan_ips())
        lan = [f"http://{ip}:{self.port}/live?k={self.token}" for ip in self._lan[1]]
        return lan[0] if lan else ""

    def state(self):
        cfg = load_settings()
        lamps = read_lamps()
        acc, region = tuya.saved_credentials()
        return {
            "version": __version__,
            "show": self.show.status(),
            "job": self.jobs.to_dict(),
            "jobs": self.jobs.all(),
            "lamps": public_lamps(lamps),
            "lamp_status": self.ident.status(),
            "identify": self.ident.lit,
            "settings": {k: cfg.get(k, d) for k, d in SETTING_DEFAULTS.items()},
            "tuya": {"access_id": acc, "region": region},
            "phone": self.phone_url(),
            "folder": os.path.abspath("."),
            "installed": self.installed,
            "own_window": self.own_window,
            "taken_over": self.taken_over,
        }

    # ---- actions ----
    def _need_stopped(self, what):
        if self.show.busy():
            raise Busy(f"Stop the show first, then {what}.")

    def start_show(self, opts):
        if self.jobs.busy():
            raise Busy(f"Wait until the {_lower_first(self.jobs.job.title)} is done.")
        self.ident.release(calm=False)
        with self.light_lock:                                 # let the last plain-light command finish
            self.show.start(opts)

    def rekordbox(self):
        """For the rekordbox page: is there a library, and how many of its tracks are ready for the show?"""
        folder = load_settings().get("rekordbox_folder") or None
        try:
            lib = rekordbox_library.Library(folder)
        except rekordbox_library.LibraryError as e:
            return {"found": False, "folder": folder or "", "error": str(e)}
        try:
            lib.read_index()
            return {"found": True, "error": "", **lib.summary()}
        finally:
            lib.close()

    def set_live(self, cmd):
        """A click on the Show page or the phone: to the running show, otherwise into the saved settings."""
        if self.show.busy():
            self.commands.put(cmd)
            return "live"
        save = {}
        cfg = load_settings()
        for k, v in cmd.items():
            if k == "latency_delta":
                cur = float(save.get("latency_ms", cfg.get("latency_ms", 100.0)))
                save["latency_ms"] = int(round(min(MAX_LATENCY_MS, max(0.0, cur + v))))
            elif k == "latency_ms":
                save["latency_ms"] = int(round(v))
            elif k == "latency_half_beat":
                raise Busy("Turn on the timing test first, so the program knows the tempo.")
            elif k in ("style", "theme", "max_brightness", "dp"):
                save[k] = round(v, 2) if k == "max_brightness" else v
            else:
                raise Busy("Start the show first.")
        save_settings(save)
        return "saved"

    def latency_ms(self):
        engine = self.show.engine
        return engine.latency_ms if engine is not None else load_settings().get("latency_ms", 100)

    def save_settings(self, d):
        d = validate_settings(d)
        if "latency_ms" in d:
            d["latency_ms"] = int(round(d["latency_ms"]))
        save_settings(d)
        live = {k: d[k] for k in LIVE_FIELDS if k in d}
        if live and self.show.busy():
            self.commands.put(live)
        return d

    def save_lamps(self, new):
        self._need_stopped("change the lamps")
        with _write_lock:                                    # read-change-write in one go (see settings)
            lamps = update_lamps(read_lamps(), new)
            _write_json(LAMPS, lamps)
        return public_lamps(lamps)

    def remove_lamp(self, lamp_id):
        self._need_stopped("remove the lamp")
        if self.jobs.busy():
            raise Busy(f"Wait until the {_lower_first(self.jobs.job.title)} is done.")
        if not isinstance(lamp_id, str):
            raise ValueError("invalid lamp")
        self.ident.release()
        return public_lamps(discover.remove_lamp(lamp_id))

    def room_light(self, body):
        """Plain light outside a show: off, white or one colour, on all enabled lamps."""
        light = {"mode": body.get("mode")}
        if light["mode"] not in ("off", "white", "colour"):
            raise ValueError("mode must be off, white or colour")
        for k, hi in (("brightness", 1.0), ("warmth", 1.0), ("hue", 360)):
            if k in body:
                try:
                    light[k] = _num(0, hi)(body[k])
                except ValueError:
                    raise ValueError(f"invalid value for {k}") from None
        self._need_stopped("change the light")
        if self.jobs.busy():
            raise Busy(f"Wait until the {_lower_first(self.jobs.job.title)} is done.")
        lamps = [l for l in read_lamps() if l.get("enabled", True) and l.get("ip") and l.get("key")]
        if not lamps:
            raise Busy("No lamps yet. Add your lamps first.")
        self.ident.release(calm=False)
        with self.light_lock:
            res = set_light(lamps, light)
        return [l.get("name") or l["id"] for l in lamps if res.get(l["id"])]

    def identify(self, lamp_id):
        self._need_stopped("identify a lamp")
        if self.jobs.busy():
            raise Busy(f"Wait until the {_lower_first(self.jobs.job.title)} is done.")
        lamps = read_lamps()
        if lamp_id is not None and lamp_id not in {l["id"] for l in lamps}:
            raise ValueError("unknown lamp")
        usable = [l for l in lamps if l.get("ip") and l.get("key")]
        if not usable:
            raise Busy("No lamp has an IP address and key yet. Add your lamps first.")
        if lamp_id is not None and lamp_id not in {l["id"] for l in usable}:
            if not by_id(lamps)[lamp_id].get("key"):
                raise Busy("This lamp has no key yet. Add it again with its key, or import your lamps from Tuya.")
            raise Busy("This lamp has no IP address yet. Click Update IP addresses, with the lamp switched on.")
        self.ident.light(usable, lamp_id, load_settings().get("dp", "colour"))

    def calibrate_positions(self, places, of, rename):
        """The guided calibration. `places` = [[lamp id, place], ...] where place 0 is the far left of `of`
        places. Lamps that were not seen keep their order, after the placed ones."""
        self._need_stopped("change the lamps")
        with _write_lock:
            new = self._place_lamps(read_lamps(), places, of, rename)
            _write_json(LAMPS, new)
        self.ident.release()
        return public_lamps(new)

    @staticmethod
    def _place_lamps(lamps, places, of, rename):
        by_id = {l["id"]: l for l in lamps}
        if isinstance(of, bool) or not isinstance(of, int) or not 1 <= of <= 64 or not isinstance(places, list):
            raise ValueError("invalid places")
        seen_ids, seen_slots, pairs = set(), set(), []
        for p in places:
            if (not isinstance(p, list) or len(p) != 2 or p[0] not in by_id or isinstance(p[1], bool)
                    or not isinstance(p[1], int) or not 0 <= p[1] < of or p[0] in seen_ids or p[1] in seen_slots):
                raise ValueError("invalid places")
            seen_ids.add(p[0])
            seen_slots.add(p[1])
            pairs.append((p[1], p[0]))
        pairs.sort()
        names = position_names(of)
        placed = []
        for slot, lid in pairs:
            l = by_id[lid]
            if rename:
                l["name"] = names[slot]
            placed.append(l)
        return placed + [l for l in lamps if l["id"] not in seen_ids]

    def start_job(self, kind, body):
        if kind in ("check", "test", "tuya", "find", "add", "analyze", "update", "rekordbox"):
            self._need_stopped({"update": "install the update",
                                "check": "run the check", "test": "test the lamps", "find": "search for lamps",
                                "add": "add the lamp", "tuya": "get the lamps", "analyze": "analyze (it needs all the computer's power)",
                                "rekordbox": "read the library"}[kind])
        new_lamp = discover.clean_lamp(body) if kind == "add" else None
        if new_lamp and new_lamp["ip"] and not _IP.match(new_lamp["ip"]):
            raise ValueError(f"'{new_lamp['ip']}' is not an IP address (like 192.168.1.23)")
        if kind == "update" and not self.installed:
            raise Busy("Only the installed Windows program can update itself.")
        update = self.update
        if kind == "update" and update is None:
            raise Busy("Click Check for updates first.")
        if kind in ("check", "test", "tuya", "find", "add"):
            self.ident.release(calm=False)
        if kind == "find":
            return self.jobs.start("find", "Lamp search", lambda job: discover.search(read_lamps, out=job.log))
        if kind == "add":
            force = body.get("force") is True
            return self.jobs.start("add", "New lamp", lambda job: discover.add_lamp(new_lamp, out=job.log, force=force))
        if kind == "rekordbox":
            return self.jobs.start("rekordbox", "Library reading", self._read_rekordbox)
        if kind == "check":
            def fn(job):
                res = checks.Results(out=job.log)
                checks.collect(res, port=None)
                job.log("")
                job.log(res.summary())
                return {"items": res.items, "problems": res.problems, "warnings": res.warnings,
                        "summary": res.summary()}
            return self.jobs.start("check", "Check", fn)
        if kind == "test":
            lamps = [l for l in read_lamps() if l.get("enabled", True)]
            if not lamps:
                raise Busy("No lamps to test. Add your lamps first.")

            def fn(job):
                return checks.lamp_test(lamps, load_settings().get("dp", "colour"), out=job.log, speed_s=3.0,
                                        stop=job.stop)
            return self.jobs.start("test", "Lamp test", fn)
        if kind == "tuya":
            key = body.get("access_id", "")
            secret = body.get("access_secret", "")
            region = body.get("region", "")
            for v in (key, secret, region):
                if not isinstance(v, str) or len(v) > 200:
                    raise ValueError("invalid Access ID, Secret or data center")

            def fn(job):
                devs = tuya.fetch_devices(key, secret, region, out=job.log)
                found = tuya.scan_network(out=job.log)
                with _write_lock:                            # keeps names/order changed meanwhile
                    lamps = tuya.build_lamps(devs, found, read_lamps())
                    if not lamps:
                        raise tuya.TuyaError("Your Tuya account has devices, but none of them is a light. "
                                             "Are the lamps in the Smart Life account you linked?")
                    _write_json(LAMPS, lamps)
                missing = [l["name"] for l in lamps if not l["ip"]]
                job.log(f"{len(lamps)} lamp(s) saved to {LAMPS}.")
                if missing:
                    job.log("No IP address found for: " + ", ".join(missing) + ". Are they switched on? Is your wifi a "
                            "Private network in Windows (on a public one the firewall blocks the search)? "
                            "Then click Update IP addresses, or type the IP address (your router shows it).")
                return {"lamps": public_lamps(lamps), "missing_ip": missing}
            return self.jobs.start("tuya", "Lamp import", fn)
        if kind == "analyze":
            path = body.get("path")
            if not isinstance(path, str) or not path.strip():
                raise ValueError("choose a recording")
            path = path.strip().strip('"')
            if not os.path.isfile(path):
                raise ValueError(f"file not found: {path}")
            if not path.lower().endswith(AUDIO_EXT):
                raise ValueError("that is not an audio file (WAV, mp3, flac, m4a)")

            def fn(job):
                from .report import Cancelled, make_report
                cfg = load_settings()
                job.progress = 0.0
                name = os.path.basename(path)
                job.log(f"Analyzing {name}...")

                def prog(t, total):
                    job.progress = round(min(1.0, t / total), 3) if total else None
                try:
                    res, summ, out, sc = make_report(
                        path, n_lamps=count_lamps(LAMPS), style=cfg.get("style", "mix"),
                        theme=cfg.get("theme", "auto"), max_brightness=float(cfg.get("max_brightness", 1.0)),
                        on_progress=prog, stop=job.stop, rekordbox=cfg)
                except Cancelled:
                    raise Busy("Analysis cancelled.") from None
                except AudioFileError as e:
                    raise Busy(f"Cannot read {name}: {e}") from None
                job.progress = 1.0
                recent = [p for p in (load_settings().get("recent_recordings") or []) if p != path]
                save_settings({"recent_recordings": ([path] + recent)[:10]})
                result = {"path": path, "name": name, "report": os.path.abspath(out),
                          "meta": res["meta"], "summary": {k: summ[k] for k in
                          ("duration", "tempo", "keys", "time_per_part", "drops", "drop_times", "buildups",
                           "breakdowns", "levels", "flicker", "tracks") if k in summ},
                          "marks_score": summ.get("marks_score")}
                job.log(f"Done in {res['meta']['elapsed']:.0f} s. Report: {out}")
                return result
            return self.jobs.start("analyze", "Analysis of " + os.path.basename(path), fn)
        if kind == "update":
            def fn(job):
                def prog(part):
                    job.progress = round(part, 3)
                try:
                    updates.start_installer(updates.download(update["installer"], job.stop, prog))
                except updates.UpdateError as e:
                    raise Busy(str(e)) from None
                log(f"update: quitting, so {update['version']} can be installed")
                self.quit_event.set()
                return {"version": update["version"]}
            return self.jobs.start("update", "Update", fn)
        raise ValueError(f"unknown job: {kind}")

    def _read_rekordbox(self, job):
        """Reads the new and changed tracks of the rekordbox library into the index."""
        job.progress = 0.0

        def progress(done, total):
            job.progress = round(done / total, 3)
        try:
            lib = rekordbox_library.Library(load_settings().get("rekordbox_folder") or None)
        except rekordbox_library.LibraryError as e:
            raise Busy(str(e)) from None
        try:
            lib.update_index(progress, job.stop.is_set)
            if job.stop.is_set():
                raise Busy("Stopped. What was read is kept.")
            job.progress = 1.0
            return {"found": True, "error": "", **lib.summary()}
        finally:
            lib.close()

    def check_updates(self):
        """Is there a newer version on GitHub? Returns what the Settings page shows about it."""
        try:
            self.update = found = updates.check()
        except updates.UpdateError as e:
            raise Busy(str(e)) from None
        if found is None:
            return {"ok": True, "update": None}
        return {"ok": True, "update": {"version": found["version"], "notes": found["notes"], "page": found["page"],
                                       "bytes": found["installer"]["size"]}}

    def take_over(self):
        """Ask for the folder of an earlier version and copy its lamps, settings and keys."""
        self._need_stopped("take over the lamps")
        if self.jobs.busy():
            raise Busy(f"Wait until the {_lower_first(self.jobs.job.title)} is done.")
        if self.choose_folder is None:
            raise Busy("This is only possible in the window of the installed program.")
        folder = self.choose_folder()
        if not folder:
            return {"ok": True, "cancelled": True}
        self.ident.release()
        # the phone link and the port of this running program stay the same
        hit = takeover.take_over(folder, keep=("web_token", "web_port"))
        if hit is None:
            raise Busy("No lamps or settings of LSC DJ Sync found in that folder. Choose the folder with start.bat in it.")
        self.taken_over = hit
        return {"ok": True, "cancelled": False}

    def open_report(self, path):
        if not isinstance(path, str) or not path.endswith(".lightshow.html") or not os.path.isfile(path):
            raise ValueError("report not found")
        from .report import open_in_browser
        if not open_in_browser(path):
            raise Busy("Could not open the report.")

    def tick(self):
        self.ident.tick()

    def shut_down(self):
        """Stop everything, in the order that leaves the lamps in a calm state."""
        self.show.stop(wait=9.0)                              # "lamps off after the show" needs a moment
        self.jobs.cancel()
        self.ident.release()
        runtime.stop()
        self.stop()
        log("app stopped")


def _is_local(handler):
    ip = handler.client_address[0] if handler.client_address else ""
    return ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1") or ip.startswith("127.")


def _make_app_handler(app):
    Base = _make_handler(app)

    class Handler(Base):
        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n < 0 or n > MAX_BODY:
                raise ValueError("request too large")
            if n == 0:
                return {}
            data = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("expected a JSON object")
            return data

        def _gate(self, qs, local=True):
            if not app.authorized(self, qs):
                self._json(403, {"error": "wrong or missing key"})
                return False
            if local and not _is_local(self):
                self._json(403, {"error": "only possible on the PC itself"})
                return False
            return True

        def do_GET(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if u.path == "/live" or (u.path in ("/", "/index.html") and not _is_local(self)):
                # the phone (or any other device) gets the live dashboard, also when it opens the main link
                return self._send(200, app.live_page, "text/html; charset=utf-8",
                                  {"Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                              "script-src 'self' 'unsafe-inline'; img-src 'self' data:"})
            if u.path == "/favicon.ico":
                return self._send(200, app.icon, "image/x-icon")
            if u.path in ("/api/app", "/api/recordings", "/api/inputs", "/api/qr.svg", "/api/rekordbox"):
                if not self._gate(qs):
                    return None
                if u.path == "/api/app":
                    return self._json(200, app.state())
                if u.path == "/api/rekordbox":
                    return self._json(200, app.rekordbox())
                if u.path == "/api/recordings":
                    cfg = load_settings()
                    return self._json(200, {"recordings": list_recordings(cfg.get("recent_recordings") or [],
                                                                          cfg.get("recording_folders") or [])})
                if u.path == "/api/inputs":
                    try:
                        from .audio import list_inputs
                        speaker, inputs = list_inputs()
                        return self._json(200, {"speaker": speaker, "inputs": inputs})
                    except ImportError:
                        return self._json(200, {"speaker": "", "inputs": [], "error":
                                                "The 'soundcard' package is missing, so no sound can be heard. "
                                                "Close LSC DJ Sync and start it again: it installs what is missing."})
                    except Exception as e:
                        return self._json(200, {"speaker": "", "inputs": [],
                                                "error": f"Could not list the sound devices: {e}"})
                if u.path == "/api/qr.svg":
                    url = app.phone_url()
                    svg = qr_svg(url) if url else None
                    if svg is None:
                        return self._json(404, {"error": "no QR code (install the 'qrcode' package)"})
                    return self._send(200, svg, "image/svg+xml")
            return super().do_GET()

        def do_POST(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if u.path == "/api/timing/video":
                return self._timing_video(qs)
            if u.path == "/api/set":
                if not self._gate(qs, local=False):
                    return None
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0 or n > 4096:
                        raise ValueError("request too large or empty")
                    cmd = validate(json.loads(self.rfile.read(n).decode("utf-8")))
                    where = app.set_live(cmd)
                except (ValueError, UnicodeDecodeError) as e:
                    return self._json(400, {"error": str(e) or "invalid request"})
                except Busy as e:
                    return self._json(409, {"error": str(e)})
                return self._json(200, {"ok": True, "applied": where})
            if not u.path.startswith("/api/"):
                return self._json(404, {"error": "not found"})
            if not self._gate(qs):
                return None
            try:
                body = self._body()
                out = self._route(u.path, body)
            except (ValueError, UnicodeDecodeError) as e:
                return self._json(400, {"error": str(e) or "invalid request"})
            except Busy as e:
                return self._json(409, {"error": str(e)})
            if out is None:
                return self._json(404, {"error": "not found"})
            return self._json(200, out)

        def _route(self, path, body):
            if path == "/api/show/start":
                opts = {k: bool(body.get(k)) for k in ("record", "sim", "safe", "calibrate")}
                if body.get("file"):
                    if not isinstance(body["file"], str) or not os.path.isfile(body["file"]):
                        raise ValueError("file not found")
                    opts["file"] = body["file"]
                app.start_show(opts)
                return {"ok": True}
            if path == "/api/show/stop":
                app.show.stop()
                return {"ok": True}
            if path == "/api/settings":
                return {"ok": True, "saved": app.save_settings(body)}
            if path == "/api/lamps":
                return {"ok": True, "lamps": app.save_lamps(body.get("lamps"))}
            if path == "/api/lamps/identify":
                lid = body.get("id")
                if lid is not None and not isinstance(lid, str):
                    raise ValueError("invalid lamp")
                app.identify(lid)
                return {"ok": True}
            if path == "/api/lamps/release":
                app.ident.release()
                return {"ok": True}
            if path == "/api/lamps/remove":
                return {"ok": True, "lamps": app.remove_lamp(body.get("id"))}
            if path == "/api/lamps/light":
                return {"ok": True, "failed": app.room_light(body)}
            if path == "/api/shortcut":
                return {"ok": create_shortcut()}
            if path == "/api/lamps/positions":
                return {"ok": True, "lamps": app.calibrate_positions(body.get("places"), body.get("of"),
                                                                     bool(body.get("rename")))}
            if path.startswith("/api/job/"):
                kind = path.rsplit("/", 1)[1]
                if kind == "cancel":
                    app.jobs.cancel()
                    return {"ok": True}
                app.start_job(kind, body)
                return {"ok": True}
            if path == "/api/choose-file":
                p = choose_audio_file()
                return {"ok": p is not None, "path": p or "", "supported": p is not None}
            if path == "/api/open":
                what = body.get("what")
                if what == "report":
                    app.open_report(body.get("path"))
                elif what in ("folder", "recordings"):
                    target = os.path.abspath(RECORDINGS if what == "recordings" else ".")
                    os.makedirs(target, exist_ok=True)
                    if not open_path(target):
                        raise Busy("Could not open the folder.")
                else:
                    raise ValueError("what?")
                return {"ok": True}
            if path == "/api/window":                        # the program was started a second time
                show = app.show_window
                if show is None:                             # just starting, or already closing
                    return {"ok": False}
                show()
                return {"ok": True}
            if path == "/api/takeover":
                return app.take_over()
            if path == "/api/takeover/seen":
                app.taken_over = None
                return {"ok": True}
            if path == "/api/update/check":
                return app.check_updates()
            if path == "/api/quit":
                app.quit_event.set()
                return {"ok": True}
            return None

    return Handler


# --------------------------------------------------------------------------
# start
# --------------------------------------------------------------------------
def cmd_app(args):
    if os.name == "nt":
        os.system("")                                        # ANSI colours in the console
    migrate()
    cfg = load_settings()
    token = web_token(cfg)
    port = args.web_port or int(cfg.get("web_port", 8765))
    url = f"http://localhost:{port}/?k={token}"
    try:
        app = App(port=port, token=token).start()
    except OSError:
        # probably already running: show that window again
        print(f"LSC DJ Sync seems to be running already (port {port} is in use). Opening its window.")
        if not args.no_window:
            open_window(url)
        return
    log(f"=== app {__version__} started on port {app.port} ===")
    url = f"http://localhost:{app.port}/?k={token}"
    print(f"LSC DJ Sync {__version__} is running.\n")
    how = None if args.no_window else open_window(url)
    if how == "window":
        print("The app window is open. Lost it? Open this link in your browser:")
    elif how == "browser":
        print("The app is open in your browser. Lost it? Open this link:")
    else:
        print("Open this link in your browser:")
    print(f"   {url}\n")
    phone = app.phone_url()
    if phone:
        print(f"On your phone (same wifi): {phone}")
        if os.name == "nt":
            print("   If Windows asks about the firewall: allow 'Private networks', otherwise your phone can't connect.")
    print("\nKeep this window open while you use LSC DJ Sync. Close it (or press Ctrl+C) to stop everything.")
    try:
        while not app.quit_event.wait(0.5):
            app.tick()
    except KeyboardInterrupt:
        pass
    finally:
        print("\nStopping...")
        app.shut_down()
        print("Stopped.")
