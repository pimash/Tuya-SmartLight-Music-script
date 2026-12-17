"""Gedeelde looptijd-zaken: stopsignaal voor alle threads, logboek en timer-precisie (Windows)."""
import os
import threading
import time

LOG_PATH = "lsc_dj.log"
_stop = threading.Event()
_log_f = None
_log_on = True


def running():
    """True zolang het programma moet doorlopen (alle threads kijken hiernaar)."""
    return not _stop.is_set()


def stop():
    _stop.set()


def reset():
    """Opnieuw starten (voor tests of een tweede show in hetzelfde proces)."""
    _stop.clear()


def set_logging(on):
    global _log_on
    _log_on = bool(on)


def log(msg):
    """Schrijf een regel naar lsc_dj.log (tijd + bericht). Faalt nooit."""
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
    """Windows: zet de systeemtimer op 1 ms zolang de show loopt.

    Standaard slaapt Windows in stappen van ~15,6 ms. Dan komt een beat-commando dat 3 ms moet wachten
    pas 15 ms later bij de lamp, en dat wisselt per beat (jitter). Met 1 ms vallen de beats strakker.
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
