"""Tests the finished installer on a real Windows PC: GitHub Actions runs this after every build.

It installs the program, uses it like a user (window, lamps, show, analysis, closing, updating) and removes it again.
Because it installs and removes the real thing, it refuses to run anywhere else.

  python windows/smoke_test.py "dist/LSC-DJ-Sync-Setup-3.0.0.exe" screenshots
"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import fake_rekordbox                          # noqa: E402
import synth                                   # noqa: E402
from fake_github import FakeGitHub             # noqa: E402
from fake_lamp import FakeLamp                 # noqa: E402
from lscdj import __version__, desktop         # noqa: E402

NAME = "LSC DJ Sync"
PROGRAM = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", NAME)
EXE = os.path.join(PROGRAM, NAME + ".exe")
DATA = os.path.join(os.environ.get("LOCALAPPDATA", ""), NAME)
KEY = "0123456789abcdef"
WM_CLOSE, WM_COMMAND = 0x10, 0x111

user32 = ctypes.WinDLL("user32") if os.name == "nt" else None


def step(text):
    print(f"--- {text}", flush=True)


def wait(what, check, seconds=30.0, every=0.25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = check()
        if value:
            return value
        time.sleep(every)
    raise SystemExit(f"FAILED: {what} (waited {seconds:.0f} s)")


def windows(title=NAME, cls=None):
    """Visible windows with this title, as [(handle, process id)]."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        text, name, pid = ctypes.create_unicode_buffer(200), ctypes.create_unicode_buffer(200), wintypes.DWORD()
        user32.GetWindowTextW(hwnd, text, 200)
        user32.GetClassNameW(hwnd, name, 200)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if user32.IsWindowVisible(hwnd) and text.value == title and (name.value == "#32770") == (cls == "dialog"):
            found.append((hwnd, pid.value))
        return True
    user32.EnumWindows(each, 0)
    return found


def screenshot(folder, name):
    from PIL import ImageGrab
    os.makedirs(folder, exist_ok=True)
    ImageGrab.grab().save(os.path.join(folder, name + ".png"))


class Client:
    def __init__(self):
        self.token = self.port = None

    def connect(self):
        try:
            with open(os.path.join(DATA, "settings.json"), encoding="utf-8") as f:
                cfg = json.load(f)
            self.token, self.port = cfg["web_token"], cfg.get("web_port", 8765)
            return self.get("/api/app")
        except (OSError, ValueError, KeyError):
            return None

    def _open(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}?k={self.token}", data=data)
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read()

    def get(self, path):
        return json.loads(self._open(path))

    def post(self, path, body=None):
        try:
            return json.loads(self._open(path, body or {}))
        except urllib.error.HTTPError as e:
            raise SystemExit(f"FAILED: {path}: {e.code} {e.read().decode('utf-8', 'replace')}") from None

    def job(self, kind, body=None, seconds=90.0):
        self.post("/api/job/" + kind, body)
        job = wait(f"job {kind} ends", lambda: (lambda j: j["state"] != "running" and j)(self.get("/api/app")["job"]),
                   seconds)
        assert job["state"] == "done", job
        return job


def read_log():
    with open(os.path.join(DATA, "lsc_dj.log"), encoding="utf-8") as f:
        return f.read()


def start(**env):
    return subprocess.Popen([EXE], cwd=os.path.expanduser("~"), env=dict(os.environ, **env))


def main(setup, shots):
    old = os.path.join(desktop.usual_folders()[0], "LSC-DJ-Sync-main", "LSC-DJ-Sync-main")
    wav = os.path.join(old, "recordings", "set-test.wav")
    os.makedirs(os.path.dirname(wav))
    open(os.path.join(old, "lsc_dj.py"), "w").close()
    with open(os.path.join(old, "lamps.json"), "w", encoding="utf-8") as f:
        json.dump([{"name": "Left", "id": "lamp-1", "key": KEY, "ip": "127.0.0.2", "version": "3.3"}], f)
    with open(os.path.join(old, "settings.json"), "w", encoding="utf-8") as f:
        json.dump({"latency_ms": 230, "style": "calm", "web_token": "token-of-before"}, f)
    synth.write_wav(wav, synth.standard_track(128.0)[0])

    step("install")
    subprocess.run([setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/TASKS=desktopicon", "/LOG=setup.log"],
                   check=True, timeout=300)
    assert os.path.isfile(EXE), "the program is not installed"
    desktop_link = os.path.join(desktop.usual_folders()[0], NAME + ".lnk")
    start_link = os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs", NAME + ".lnk")
    assert os.path.isfile(desktop_link) and os.path.isfile(start_link), "a shortcut is missing"
    size = sum(os.path.getsize(os.path.join(d, f)) for d, _, files in os.walk(PROGRAM) for f in files)
    print(f"setup {os.path.getsize(setup) / 1e6:.1f} MB, installed {size / 1e6:.1f} MB")
    with open(EXE, "rb") as f:
        head = f.read(4096)
    pe = int.from_bytes(head[60:64], "little")
    assert int.from_bytes(head[pe + 92:pe + 94], "little") == 2, "the program opens a console window"

    step("first start: takes over the earlier version")
    api = Client()
    t0 = time.monotonic()
    p = start()
    state = wait("the program answers", api.connect, 60)
    print(f"answers after {time.monotonic() - t0:.1f} s")
    assert state["version"] == __version__ and state["installed"], state
    assert api.token == "token-of-before" and state["settings"]["latency_ms"] == 230, "settings not taken over"
    assert [l["name"] for l in state["lamps"]] == ["Left"] and state["taken_over"]["lamps"] == 1, state["lamps"]
    wait("the window opens", lambda: [w for w in windows(NAME + " is starting…") if w[1] == p.pid], 60)
    print(f"window after {time.monotonic() - t0:.1f} s")
    window = wait("the page is loaded", lambda: [w for w in windows() if w[1] == p.pid], 60)[0][0]
    print(f"page after {time.monotonic() - t0:.1f} s")
    r, screen = wintypes.RECT(), wintypes.RECT()
    user32.GetWindowRect(window, ctypes.byref(r))
    user32.SystemParametersInfoW(0x30, 0, ctypes.byref(screen), 0)
    print("window", (r.left, r.top, r.right, r.bottom), "of", (screen.right, screen.bottom))
    assert r.left >= 0 and r.top >= 0 and r.right <= screen.right and r.bottom <= screen.bottom, "not on the screen"
    time.sleep(2)
    screenshot(shots, "1-first-start")

    step("the parts that come from packages")
    inputs = api.get("/api/inputs")
    print("inputs:", inputs)
    assert "package" not in inputs.get("error", ""), inputs
    assert b"<svg" in api._open("/api/qr.svg"), "no QR code"
    with FakeLamp("127.0.0.2", "lamp-1", KEY) as lamp:
        job = api.job("check")
        print("\n".join(job["lines"]))
        items = {i["label"]: i for i in job["result"]["items"]}
        assert items["Left"]["status"] == "ok" and items["Program"]["status"] == "ok", items
        assert "Found" in items["ffmpeg"]["detail"], "ffmpeg is not in the program"
        assert not {"numpy", "tinytuya", "soundcard", "qrcode"} & set(items), items      # only shown when broken
        api.post("/api/lamps/light", {"mode": "colour", "hue": 240, "brightness": 1.0})
        assert lamp.dps["21"] == "colour", lamp.dps

    step("analysis of a recording of the earlier version")
    recs = api.get("/api/recordings")["recordings"]
    assert [r["name"] for r in recs] == ["set-test.wav"], recs
    job = api.job("analyze", {"path": recs[0]["path"]})
    assert os.path.isfile(job["result"]["report"]) and job["result"]["summary"]["drops"] >= 1, job["result"]
    print("drops:", job["result"]["summary"]["drop_times"], "in", job["seconds"], "s")
    import imageio_ffmpeg
    flac = os.path.join(old, "set.flac")
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", wav, flac], check=True, timeout=60)
    job = api.job("analyze", {"path": flac})                 # read with the ffmpeg that is in the program
    assert job["result"]["summary"]["drops"] >= 1, job["result"]

    step("rekordbox: reading the library and recognizing a track")
    assert not api.get("/api/rekordbox")["found"]
    music, info = fake_rekordbox.track(1)
    library = fake_rekordbox.Library(os.path.join(os.environ["APPDATA"], "Pioneer", "rekordbox"))
    library.add("1001", "Track 1", music, info, fake_rekordbox.PHRASES)
    library.save()
    job = api.job("rekordbox")
    assert job["result"]["ready"] == 1 and os.path.isfile(os.path.join(DATA, "rekordbox_index.npz")), job
    track = os.path.join(old, "track.wav")
    synth.write_wav(track, music)
    job = api.job("analyze", {"path": track})
    assert job["result"]["summary"]["tracks"] == ["Test - Track 1"], job["result"]
    print("drops:", job["result"]["summary"]["drop_times"], "in", job["seconds"], "s")
    library.close()

    step("a second start shows the same window")
    user32.ShowWindow(window, 6)                             # minimised
    wait("the window is minimised", lambda: user32.IsIconic(window))
    second = start()
    assert second.wait(30) == 0
    wait("the window is back", lambda: not user32.IsIconic(window), 10)
    assert p.poll() is None and api.get("/api/app")["version"] == __version__

    step("closing the window during a show asks first")
    api.post("/api/takeover/seen")
    api.post("/api/show/start", {"sim": True, "file": wav})
    wait("the show runs", lambda: api.get("/api/app")["show"]["running"])
    time.sleep(8)
    screenshot(shots, "2-show")
    user32.PostMessageW(window, WM_CLOSE, 0, 0)
    question = wait("the question", lambda: windows(cls="dialog"))[0][0]
    time.sleep(1)
    screenshot(shots, "3-question")
    user32.PostMessageW(question, WM_COMMAND, 7, 0)          # No
    wait("the question is gone", lambda: not windows(cls="dialog"))
    time.sleep(1)                                            # nobody clicks the X again within a millisecond
    assert p.poll() is None and api.get("/api/app")["show"]["running"], "No also stopped the show"
    user32.PostMessageW(window, WM_CLOSE, 0, 0)
    question = wait("the question again", lambda: windows(cls="dialog"))[0][0]
    user32.PostMessageW(question, WM_COMMAND, 6, 0)          # Yes
    t0 = time.monotonic()
    assert p.wait(30) == 0
    print(f"stopped after {time.monotonic() - t0:.1f} s")

    step("restart, and Quit in the app")
    p = start()
    state = wait("the program answers", api.connect, 60)
    assert state["taken_over"] is None and len(state["lamps"]) == 1, "it took over the earlier version again"
    try:                                                     # the real GitHub: is a safe connection possible?
        print("releases on GitHub:", api._open("/api/update/check", {})[:200])
    except urllib.error.HTTPError as e:
        said = json.loads(e.read())["error"]
        print("releases on GitHub:", said)
        assert "GitHub does not show" in said or "no more requests" in said, said
    wait("the window opens", lambda: [w for w in windows() if w[1] == p.pid], 60)
    api.post("/api/quit")
    assert p.wait(30) == 0

    step("closing the window without a show")
    p = start()
    window = wait("the window opens", lambda: [w for w in windows() if w[1] == p.pid], 60)[0][0]
    user32.PostMessageW(window, WM_CLOSE, 0, 0)
    assert p.wait(30) == 0

    step("updating with the button in the app")
    of_before = os.path.join(PROGRAM, "_internal", "file-of-before.txt")
    open(of_before, "w").close()
    with FakeGitHub() as github:
        with open(setup, "rb") as f:
            github.release("99.0.0", "**New**\n- Something", f.read())
        p = start(LSCDJ_UPDATE_API=github.url)
        wait("the program answers", api.connect, 60)
        wait("the window opens", lambda: [w for w in windows() if w[1] == p.pid], 60)
        assert api.get("/api/app")["own_window"], "the app shows Quit, but closing the window is enough"
        assert api.post("/api/update/check")["update"]["version"] == "99.0.0"
        t0 = time.monotonic()
        api.post("/api/job/update")
        assert p.wait(60) == 0
        print(f"closed after {time.monotonic() - t0:.1f} s")
        time.sleep(1)
        screenshot(shots, "4-updating")
        wait("the new version opens by itself", windows, 180)
        print(f"open again after {time.monotonic() - t0:.1f} s")
    state = wait("the new version answers", api.connect, 60)
    assert not os.path.exists(of_before), "the files of the old version are still there"
    assert len(state["lamps"]) == 1 and state["settings"]["latency_ms"] == 230 and os.path.isfile(desktop_link), state
    time.sleep(2)
    screenshot(shots, "5-updated")
    api.post("/api/quit")
    wait("the new version stops", lambda: not windows() and api.connect() is None)
    time.sleep(2)
    log = read_log()
    print("\n".join(line for line in log.splitlines() if "page loaded" in line))
    assert "crash" not in log and "Traceback" not in log, log

    step("installing over it and removing it keeps the lamps and settings")
    subprocess.run([setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], check=True, timeout=300)
    subprocess.run([os.path.join(PROGRAM, "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES"], check=True, timeout=120)
    wait("the program is removed", lambda: not os.path.exists(EXE) and not os.path.exists(desktop_link))
    assert os.path.isfile(os.path.join(DATA, "lamps.json")) and os.path.isfile(os.path.join(DATA, "settings.json"))
    assert os.path.isfile(os.path.join(old, "lamps.json")), "the earlier version was changed"
    shutil.rmtree(os.path.dirname(old))
    shutil.rmtree(library.folder)
    print("\nEverything works.")


if __name__ == "__main__":
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("This installs and removes the program and its settings, so it only runs on GitHub Actions.")
    try:
        main(os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]))
    except BaseException:
        try:
            screenshot(os.path.abspath(sys.argv[2]), "failed")
        except Exception as e:
            print("no screenshot:", e)
        for path in (os.path.join(DATA, "lsc_dj.log"), "setup.log"):
            if os.path.isfile(path):
                with open(path, encoding="utf-8", errors="replace") as f:
                    print(f"\n===== {path}\n" + f.read()[-6000:])
        raise
