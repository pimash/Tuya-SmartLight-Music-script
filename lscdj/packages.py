"""Installing the Python packages from requirements.txt when the program starts, so there is no separate
install step: not the first time, and not after an update that needs a newer package.

Standard library only, because it runs before numpy and the other packages are there.
"""
import importlib
import importlib.util
import os
import re
import subprocess
import sys

REQUIREMENTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "requirements.txt")
OPTIONAL = {"qrcode"}                        # everything works without these


def parse(path=REQUIREMENTS):
    """[(name, minimum version as text or "")] from requirements.txt."""
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"^\s*([A-Za-z0-9_.-]+)\s*(?:>=\s*([0-9.]+))?", line.split("#")[0])
            if m:
                out.append((m.group(1), m.group(2) or ""))
    return out


def _numbers(version):
    return tuple(int(n) for n in re.findall(r"\d+", version)[:3])


def needed(requirements=None):
    """Names of the packages that are missing or too old."""
    from importlib import metadata
    out = []
    for name, minimum in (parse() if requirements is None else requirements):
        try:
            version = metadata.version(name)
        except metadata.PackageNotFoundError:
            if importlib.util.find_spec(name) is None:      # installed in another way: fine too
                out.append(name)
            continue
        if minimum and version and _numbers(version) < _numbers(minimum):
            out.append(name)
    return out


def install():
    """pip install -r requirements.txt with the Python that runs this program. True if pip succeeded."""
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-r", REQUIREMENTS]
    try:
        return subprocess.call(cmd) == 0
    except OSError as e:
        print(f"pip could not be started: {e}")
        return False


def ensure(out=print):
    """Install what is missing. True if the program can start."""
    todo = needed()
    if not todo:
        return True
    out(f"Installing the Python packages LSC DJ Sync needs ({', '.join(todo)}).")
    out("This happens only the first time and after some updates. It takes about a minute.\n")
    ok = install()
    importlib.invalidate_caches()
    must = [n for n in needed() if n not in OPTIONAL]
    if must:
        out(f"\nInstalling failed: {', '.join(must)} is still missing. Is this PC online? Start LSC DJ Sync again to "
            "retry, or read the README, chapter \"Problems and tips\".")
        return False
    out("\nDone.\n" if ok else "\nSome optional packages could not be installed. LSC DJ Sync works without them.\n")
    return True
