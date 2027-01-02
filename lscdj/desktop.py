"""The installed Windows program: LSC DJ Sync in a window of its own, without a console and without Python on
the PC. windows/program.py starts it; `python lsc_dj.py` (start.bat) keeps using app.cmd_app.

Differences with running from the source folder:
- Files (lamps, settings, recordings, the log) are in %LOCALAPPDATA%\\LSC DJ Sync, so an update or a new
  install never touches them.
- What the program prints goes to lsc_dj.log.
- The window is a WebView2 window (pywebview). Closing it stops the program.
"""
import ctypes
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

from . import __version__, app as appmod, runtime, takeover, updates
from .runtime import log
from .settings import load_settings, migrate, web_token

NAME = "LSC DJ Sync"
MUTEX = "LSC-DJ-Sync-running"               # the installer looks for it: see AppMutex in windows/installer.iss
DEFAULT_PORT = 8765
START_WAIT_S = 15.0                         # an earlier one that is closing may still hold the port
WEBVIEW2_URL = "https://developer.microsoft.com/microsoft-edge/webview2/consumer/"
BACKGROUND = "#0b0d12"

MB_OK, MB_YESNO = 0x0, 0x4
MB_ERROR, MB_QUESTION, MB_INFO = 0x10, 0x20, 0x40
MB_FOREGROUND = 0x10000
IDYES = 6


# --------------------------------------------------------------------------
# Windows helpers
# --------------------------------------------------------------------------
def message(text, flags=MB_OK | MB_INFO, owner=None):
    """A Windows message box. Returns the button (IDYES, ...); 0 when there are no message boxes."""
    log("message: " + text.replace("\n", " "))
    if os.name != "nt":
        return 0
    return ctypes.windll.user32.MessageBoxW(ctypes.c_void_p(owner), text, NAME, flags | MB_FOREGROUND)


def known_folder(guid):
    """Path of a Windows folder (Desktop, ...), also when it was moved, for example into OneDrive."""
    if os.name != "nt":
        return None
    import uuid
    from ctypes import wintypes
    raw = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(guid).bytes_le)
    out = ctypes.c_wchar_p()
    get = ctypes.windll.shell32.SHGetKnownFolderPath
    get.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
    free = ctypes.windll.ole32.CoTaskMemFree
    free.argtypes = [ctypes.c_void_p]
    try:
        return out.value if get(ctypes.byref(raw), 0, None, ctypes.byref(out)) == 0 else None
    finally:
        free(out)


def usual_folders():
    """Where people unzip a program: the desktop, the downloads and the documents."""
    folders = [known_folder(g) for g in ("B4BFCC3A-DB2C-424C-B029-7FE99A87C641",        # Desktop
                                         "374DE290-123F-4565-9164-39C4925E467B",        # Downloads
                                         "FDD39AD0-238F-46AF-ADB4-6C85480369C7")]       # Documents
    return [f for f in folders if f]


def data_folder():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, NAME)


def webview2_installed():
    """Is the Microsoft Edge WebView2 Runtime there? (Part of Windows 11, and of an up-to-date Windows 10.)"""
    if os.name != "nt":
        return False
    import winreg
    client = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + client),
                       (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + client),
                       (winreg.HKEY_CURRENT_USER, "Software\\" + client)):
        try:
            with winreg.OpenKey(root, path) as key:
                version = winreg.QueryValueEx(key, "pv")[0]
            if version and version != "0.0.0.0":
                return True
        except OSError:
            continue
    return False


def work_area():
    """(left, top, width, height) of the main screen without the taskbar, in units of 1/96 inch: what pywebview
    counts in. On a screen with 150% scaling that is 2/3 of the number of pixels."""
    if os.name != "nt":
        return 0, 0, 1920, 1040
    from ctypes import wintypes
    r = wintypes.RECT()
    ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)      # SPI_GETWORKAREA
    scale = ctypes.windll.user32.GetDpiForSystem() / 96.0
    return tuple(v / scale for v in (r.left, r.top, r.right - r.left, r.bottom - r.top))


def place_window(left, top, width, height):
    """(x, y, width, height) of the window: at most 1280 x 900, in the middle of the screen."""
    w, h = min(1280, int(width * 0.94)), min(900, int(height * 0.94))
    return int(left + (width - w) / 2), int(top + (height - h) / 2), w, h


class LogStream:
    """Stands in for the console: every complete line goes to lsc_dj.log."""
    encoding = "utf-8"

    def __init__(self):
        self._line = ""
        self._lock = threading.Lock()

    def write(self, text):
        with self._lock:
            *lines, self._line = (self._line + str(text)).split("\n")
        for line in lines:
            line = line.rsplit("\r", 1)[-1].strip()          # a progress line: only how it ended
            if line:
                log("| " + line)
        return len(text)

    def flush(self):
        pass

    def isatty(self):
        return False


# --------------------------------------------------------------------------
# the window
# --------------------------------------------------------------------------
class Window:
    """The program window. run() must be called from the main thread and returns when the window is closed."""

    def __init__(self, app, url):
        self.app, self.url = app, url
        self.window = None
        self._sure = False                                   # quitting was confirmed, or needs no question
        self._asking = threading.Lock()

    def run(self):
        import webview
        webview.settings["ALLOW_FILE_URLS"] = False
        x, y, width, height = place_window(*work_area())
        self.window = webview.create_window(f"{NAME} is starting…", self.url, x=x, y=y, width=width, height=height,
                                            min_size=(720, 520), background_color=BACKGROUND, text_select=True)
        self._opened = time.monotonic()
        self.window.events.closing += self._closing
        self.window.events.loaded += self._loaded
        self.app.show_window = self.show
        self.app.choose_folder = self.choose_folder
        self.app.own_window = True
        try:
            webview.start(gui="edgechromium", private_mode=False, storage_path=os.path.abspath("window"))
        finally:
            self.app.show_window = self.app.choose_folder = None
            self.app.own_window = False

    def _loaded(self):
        log(f"window: page loaded after {time.monotonic() - self._opened:.1f} s")
        self.window.set_title(NAME)
        self._allow_right_click()

    def _allow_right_click(self):
        """Right-click menu (copy, paste) in the window; pywebview only allows it in its debug mode."""
        try:
            from System import Action
            form = self.window.native

            def allow():
                form.browser.webview.CoreWebView2.Settings.AreDefaultContextMenusEnabled = True
            form.Invoke(Action(allow))
        except Exception as e:
            log(f"no right-click menu: {e!r}")

    def _closing(self):
        """The X was clicked. False keeps the window open (asking happens in a thread of its own)."""
        if self._sure or self.app.quit_event.is_set() or not self.app.show.busy():
            return True
        log("window: closing during a show, so ask first")
        threading.Thread(target=self._ask, daemon=True).start()
        return False

    def _ask(self):
        if not self._asking.acquire(blocking=False):
            return                                           # the question is already on the screen
        try:
            if message("The show is still running. Stop the show and quit?", MB_YESNO | MB_QUESTION,
                       self._handle()) == IDYES:
                self.app.quit_event.set()
        finally:
            self._asking.release()

    def _handle(self):
        try:
            return int(self.window.native.Handle.ToInt64())
        except Exception:
            return None

    def show(self):
        """Bring the window to the front (the program was started a second time)."""
        self.window.restore()
        self.window.show()
        hwnd = self._handle()
        if hwnd:
            ctypes.windll.user32.SetForegroundWindow(ctypes.c_void_p(hwnd))

    def choose_folder(self):
        import webview
        picked = self.window.create_file_dialog(webview.FileDialog.FOLDER)
        return picked[0] if picked else ""

    def close(self):
        self._sure = True
        if self.window is not None:
            self.window.destroy()


def run_window(app, url):
    """Show the window until the program must stop. Without WebView2 the app opens in the browser instead."""
    why = "" if webview2_installed() else "the WebView2 Runtime of Microsoft Edge is missing"
    if not why:
        window = Window(app, url)
        done = threading.Event()

        def watch():                                         # background work, and Quit in the app
            while not done.is_set() and not app.quit_event.wait(0.5):
                app.tick()
            if not done.is_set():
                window.close()
        threading.Thread(target=watch, daemon=True).start()
        try:
            window.run()
            return
        except Exception as e:
            log(f"the window could not be opened: {e!r}")
            why = f"the window could not be opened ({e.__class__.__name__})"
        finally:
            done.set()
    if app.quit_event.is_set():
        return
    app.show_window = lambda: appmod.open_window(url)
    appmod.open_window(url)
    threading.Thread(target=message, daemon=True, args=(
        f"LSC DJ Sync now runs in your browser, because {why}.\n\nTo stop it, click Quit LSC DJ Sync on the Settings page. "
        f"To get the normal window back, install the WebView2 Runtime from\n{WEBVIEW2_URL}",)).start()
    while not app.quit_event.wait(0.5):
        app.tick()


# --------------------------------------------------------------------------
# start
# --------------------------------------------------------------------------
def ask_running(port, token):
    """Ask the LSC DJ Sync that holds the port to show its window: "shown", "closing", "old" (another version,
    without this question), "other" (another program) or "gone"."""
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/window?k={token}", data=b"{}", method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return "shown" if json.loads(r.read().decode("utf-8")).get("ok") else "closing"
    except urllib.error.HTTPError as e:
        if e.code == 409:
            return "closing"
        return "old" if "LSC-DJ-Sync" in (e.headers.get("Server") or "") else "other"
    except (urllib.error.URLError, ConnectionError, TimeoutError):
        return "gone"
    except Exception:
        return "other"


def start_app(port, token):
    """The running App, or None when the window of an LSC DJ Sync that already runs was shown instead."""
    end = time.monotonic() + START_WAIT_S
    while True:
        try:
            return appmod.App(port=port, token=token).start()
        except OSError as e:
            who = ask_running(port, token)
            if who == "shown":
                return None
            if who in ("old", "other") or time.monotonic() > end:
                if who == "old":
                    text = ("An earlier version of LSC DJ Sync is still running, probably in a black window. "
                            "Close it first, then start LSC DJ Sync again.")
                else:
                    text = (f"LSC DJ Sync cannot start, because another program uses network port {port} ({e}).\n\n"
                            "Close that program or restart the PC, then start LSC DJ Sync again.")
                message(text, MB_OK | MB_ERROR)
                raise SystemExit(1) from None
            time.sleep(0.5)


def prepare():
    """Work from the data folder, and send what would be printed to the log file."""
    folder = data_folder()
    os.makedirs(folder, exist_ok=True)
    os.chdir(folder)
    stream = LogStream()
    if sys.stdout is None or getattr(sys, "frozen", False):
        sys.stdout = stream
    if sys.stderr is None or getattr(sys, "frozen", False):
        sys.stderr = stream
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW(None, False, MUTEX)            # stays until the program ends


def run():
    runtime.reset()
    taken = takeover.first_start(usual_folders())
    migrate()
    cfg = load_settings()
    token = web_token(cfg)
    port = int(cfg.get("web_port", DEFAULT_PORT))
    app = start_app(port, token)
    if app is None:
        return
    log(f"=== {NAME} {__version__} started on port {app.port} ===")
    updates.clean_up()
    app.installed = True
    app.taken_over = taken
    try:
        run_window(app, f"http://localhost:{app.port}/?k={token}")
    finally:
        app.shut_down()


def main():
    try:
        prepare()
        run()
    except SystemExit:
        raise
    except BaseException as e:
        import traceback
        log("crash: " + traceback.format_exc().strip().replace("\n", " | "))
        message(f"LSC DJ Sync stopped because of an error: {e.__class__.__name__}: {e}\n\n"
                f"The details are in {os.path.abspath(runtime.LOG_PATH)}", MB_OK | MB_ERROR)
        sys.exit(1)
