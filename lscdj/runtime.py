"""Shared runtime state: stop signal for all threads, log file and timer precision (Windows)."""
import os
import threading
import time

LOG_PATH = "lsc_dj.log"
_stop = threading.Event()
_log_f = None
_log_on = True


def running():
    """True as long as the program should keep running (all threads check this)."""
    return not _stop.is_set()


def stop():
    _stop.set()


def reset():
    """Start again (for tests or a second show in the same process)."""
    _stop.clear()


def set_logging(on):
    global _log_on
    _log_on = bool(on)


def log(msg):
    """Write a line to lsc_dj.log (time + message). Never fails."""
    global _log_f
    if not _log_on:
        return
    try:
        if _log_f is None:
            _log_f = open(LOG_PATH, "a", encoding="utf-8")
        _log_f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "  " + msg + "\n")
        _log_f.flush()
    except Exception:
        pass


class PreciseTimers:
    """Windows: set the system timer to 1 ms while the show runs.

    By default Windows sleeps in steps of ~15.6 ms. A beat command that should wait 3 ms then reaches
    the lamp 15 ms late, and that varies per beat (jitter). With 1 ms the beats land tighter.
    """

    def __init__(self):
        self._on = False

    def __enter__(self):
        if os.name == "nt":
            try:
                import ctypes
                self._on = ctypes.WinDLL("winmm").timeBeginPeriod(1) == 0
            except Exception:
                self._on = False
        return self

    def __exit__(self, *exc):
        if self._on:
            try:
                import ctypes
                ctypes.WinDLL("winmm").timeEndPeriod(1)
            except Exception:
                pass
            self._on = False
        return False
