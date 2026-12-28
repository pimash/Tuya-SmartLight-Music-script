"""Updating the installed Windows program from the releases on GitHub.

check() looks for a newer release that has the installer, download() gets that installer and compares it with the
checksum GitHub has of it, and start_installer() starts it. The installer waits until the program has ended, puts the
new version in place and starts it: see /UPDATE in windows/installer.iss.

GitHub is only contacted when you click Check for updates or Install update. Nothing about you or your lamps is sent.
"""
import ctypes
import hashlib
import http.client
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.request

from . import __version__
from .runtime import log

REPO = "pimash/Tuya-SmartLight-Music-script"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
# windows/smoke_test.py tests the update with a GitHub of its own
API = os.environ.get("LSCDJ_UPDATE_API") or "https://api.github.com"
INSTALLER = re.compile(r"LSC-DJ-Sync-Setup-\d+\.\d+\.\d+\.exe")
FOLDER = "update"                         # in the data folder: the installer, and the log of the last update
TIMEOUT_S = 20.0
CHUNK = 256 * 1024


class UpdateError(Exception):
    """The update did not work; the message says why and what to do."""


def numbers(version):
    return tuple(int(n) for n in version.split("."))


def _https():
    """Windows only has the root certificates it needed before, so use the ones that come with the program too."""
    context = ssl.create_default_context()
    try:
        import certifi
        context.load_verify_locations(certifi.where())
    except Exception as e:
        log(f"update: no certificates from certifi: {e!r}")
    return context


def _open(url, accept):
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "LSC-DJ-Sync"})
    try:
        return urllib.request.urlopen(req, timeout=TIMEOUT_S, context=_https())
    except urllib.error.HTTPError as e:
        log(f"update: {url}: {e.code} {e.reason}")
        if e.code == 404:
            raise UpdateError("GitHub does not show the releases of LSC DJ Sync. The repository is private, or it "
                              "was moved.") from None
        if e.code in (403, 429):
            raise UpdateError("GitHub allows no more requests from this network for now. Try again in an "
                              "hour.") from None
        raise UpdateError(f"GitHub gave an error ({e.code}). Try again later.") from None
    except (OSError, http.client.HTTPException, ValueError) as e:        # URLError is an OSError
        log(f"update: {url}: {e!r}")
        raise UpdateError("No connection to GitHub. Is this PC connected to the internet?") from None


def _installer(release):
    """The installer of a release: {"name", "url", "size", "sha256"}, or None."""
    for asset in release.get("assets") or []:
        digest = asset.get("digest") or ""
        if INSTALLER.fullmatch(asset.get("name") or "") and digest.startswith("sha256:"):
            return {"name": asset["name"], "url": asset["browser_download_url"], "size": int(asset["size"]),
                    "sha256": digest[len("sha256:"):].lower()}
    return None


def check(current=__version__):
    """The newest version that can be installed: {"version", "notes", "page", "installer"}, or None when `current` is
    the newest. The notes are those of every version after `current`, the newest first."""
    try:
        with _open(f"{API}/repos/{REPO}/releases?per_page=50", "application/vnd.github+json") as r:
            releases = json.loads(r.read().decode("utf-8"))
        newer = []
        for r in releases:
            m = re.fullmatch(r"[Vv]?(\d+\.\d+\.\d+)", r["tag_name"])
            if m and not r["draft"] and not r["prerelease"] and numbers(m.group(1)) > numbers(current):
                newer.append((numbers(m.group(1)), m.group(1), r, _installer(r)))
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as e:
        log(f"update: unexpected answer from GitHub: {e!r}")
        raise UpdateError("The answer of GitHub could not be read. Try again later.") from None
    newer.sort(key=lambda n: n[0], reverse=True)
    while newer and newer[0][3] is None:                     # a release without the installer
        newer.pop(0)
    if not newer:
        return None
    _, version, release, installer = newer[0]
    notes = [re.sub(r"\A\s*# Changelog\s*", "", n[2].get("body") or "").strip() for n in newer]
    return {"version": version, "notes": "\n\n".join(n for n in notes if n),
            "page": release.get("html_url") or RELEASES_PAGE, "installer": installer}


def download(installer, stop=None, on_progress=None):
    """Download the installer into FOLDER and return its path. A file that is not exactly the one of the release is
    deleted, never started."""
    path = os.path.join(FOLDER, installer["name"])
    part = path + ".part"
    sha, size = hashlib.sha256(), 0
    try:
        os.makedirs(FOLDER, exist_ok=True)
        with _open(installer["url"], "application/octet-stream") as r, open(part, "wb") as f:
            while size <= installer["size"]:
                if stop is not None and stop.is_set():
                    raise UpdateError("Update cancelled.")
                data = r.read(CHUNK)
                if not data:
                    break
                f.write(data)
                sha.update(data)
                size += len(data)
                if on_progress:
                    on_progress(min(1.0, size / installer["size"]))
        if size != installer["size"] or sha.hexdigest() != installer["sha256"]:
            log(f"update: {installer['name']}: {size} bytes, sha256 {sha.hexdigest()}, expected {installer}")
            raise UpdateError("The download was not complete or was damaged, so it was not installed. Try again.")
        os.replace(part, path)
    except (OSError, http.client.HTTPException) as e:
        log(f"update: download: {e!r}")
        raise UpdateError("The download stopped. Check your internet connection and the free disk space, and try "
                          "again.") from None
    finally:
        if os.path.exists(part):
            os.remove(part)
    return path


def start_installer(path):
    """Start the installer, which waits until this program has ended. UpdateError when it does not start."""
    cmd = [os.path.abspath(path), "/SILENT", "/NORESTART", "/NOCANCEL", "/UPDATE=1",
           "/LOG=" + os.path.abspath(os.path.join(FOLDER, "setup.log"))]
    # The new version is a program of its own, not a part of this one (see "independent instance" in the manual of
    # PyInstaller), and must not look for DLLs in the folder that is being replaced.
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    bundled = getattr(sys, "_MEIPASS", None) if os.name == "nt" else None
    log("update: starting " + " ".join(cmd))
    try:
        if bundled:
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        try:
            process = subprocess.Popen(cmd, env=env)
        finally:
            if bundled:
                ctypes.windll.kernel32.SetDllDirectoryW(ctypes.c_wchar_p(bundled))
        code = process.wait(2.0)
    except subprocess.TimeoutExpired:
        return                                               # it runs, and waits for this program to end
    except OSError as e:
        log(f"update: {e!r}")
        code = e
    raise UpdateError(f"Windows did not start the installer ({code}). Download it from {RELEASES_PAGE} and open it "
                      "yourself.")


def clean_up():
    """After an update: delete the installer, but keep its log."""
    try:
        names = os.listdir(FOLDER)
    except OSError:
        return
    for name in names:
        if INSTALLER.fullmatch(name):
            try:
                os.remove(os.path.join(FOLDER, name))
            except OSError:                                  # it is still finishing: next time
                pass
