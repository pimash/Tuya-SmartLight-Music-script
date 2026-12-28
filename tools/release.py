#!/usr/bin/env python3
"""Every version on main gets a GitHub release, with the installer of the Windows program.

GitHub Actions runs this after every merge into main (.github/workflows/windows-program.yml). It looks at the versions
in lscdj/__init__.py that are newer than the newest release, and publishes each of them with its chapter of CHANGELOG.md.
The current version also gets the installer. A release is named after its version (V3.1.0) and nothing else; releases that
still have the long name from before get the short one. Nothing new: nothing happens.

  python tools/release.py --dry-run                          -> only show what would be published
  python tools/release.py LSC-DJ-Sync-Setup-3.0.0.exe        -> publish (needs the `gh` command and GH_TOKEN)
"""
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OLD_NAME = re.compile(r"([Vv]?\d+\.\d+\.\d+) Tuya SmartLight Music Script")


def run(*cmd):
    return subprocess.run(cmd, cwd=ROOT, check=True, stdout=subprocess.PIPE, encoding="utf-8").stdout


def numbers(version):
    return tuple(int(n) for n in version.split("."))


def versions_in_history():
    """{version: the last commit on this branch that has it}, oldest first."""
    out = {}
    for sha in run("git", "log", "--first-parent", "--reverse", "--format=%H").split():
        r = subprocess.run(["git", "show", f"{sha}:lscdj/__init__.py"], cwd=ROOT, encoding="utf-8",
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        m = re.search(r'__version__ = "(\d+\.\d+\.\d+)"', r.stdout or "")
        if m:
            out[m.group(1)] = sha
    return out


def to_publish(history, released):
    """The versions without a release that are newer than the newest release, oldest first."""
    newest = max((numbers(v) for v in released), default=(0,))
    return sorted((v for v in history if numbers(v) > newest), key=numbers)


def notes(changelog, version):
    """The chapter of this version, with every paragraph on one line: a release page shows each line end."""
    m = re.search(rf"^## {re.escape(version)}(?![\d.]).*?(?=^## |\Z)", changelog, re.S | re.M)
    if not m:
        raise SystemExit(f"CHANGELOG.md has no chapter for version {version}.")
    lines = []
    for line in m.group(0).strip().split("\n"):
        text = line.strip()
        before = lines[-1] if lines else ""
        own_line = re.match(r"[-*] |\d+\. |#|\|", text) or before.startswith("#") or re.fullmatch(r"\*\*[^*]+\*\*", before)
        if text and before and not own_line:
            lines[-1] += " " + text
        else:
            lines.append(line.rstrip())
    return "# Changelog\n\n" + "\n".join(lines) + "\n"


def to_rename(releases):
    """{tag: new name} for the releases that still have the long name. Any other name was chosen by hand and stays."""
    old = {r["tagName"]: OLD_NAME.fullmatch(r["name"].strip()) for r in releases}
    return {tag: m.group(1) for tag, m in old.items() if m}


def publish(version, sha, body, installer, latest):
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "notes.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        run("gh", "release", "create", "V" + version, *([installer] if installer else []), "--target", sha,
            "--title", "V" + version, "--notes-file", path, f"--latest={'true' if latest else 'false'}")


def main(args):
    dry = "--dry-run" in args
    installer = next((a for a in args if not a.startswith("--")), None)
    history = versions_in_history()
    releases = json.loads(run("gh", "release", "list", "--limit", "200", "--json", "tagName,name"))
    released = {}
    for r in releases:
        m = re.fullmatch(r"[Vv]?(\d+\.\d+\.\d+)", r["tagName"])
        if m:
            released[m.group(1)] = r["tagName"]
    with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as f:
        changelog = f.read()
    current = list(history)[-1]
    todo = to_publish(history, released)
    print("Newest release:", max(released, key=numbers, default="none"), "- to publish:", ", ".join(todo) or "nothing")
    failed = []
    for tag, name in to_rename(releases).items():
        print(f"Rename {tag} to {name!r}")
        if dry:
            continue
        try:
            run("gh", "release", "edit", tag, "--title", name)
        except subprocess.CalledProcessError as e:           # a name is no reason to hold up a new version
            print(f"{tag} was not renamed: {e}")
            failed.append(tag + " (name)")
    for v in todo:
        body = notes(changelog, v)
        print(f"\n===== V{v} at {history[v][:7]}" + (f" with {installer}" if v == current and installer else "") + f"\n{body}")
        if dry:
            continue
        try:
            publish(v, history[v], body, installer if v == current else None, latest=v == current)
        except subprocess.CalledProcessError as e:           # still publish the others
            print(f"V{v} was not published: {e}")
            failed.append(v)
    if current in released and installer and not dry:
        # published by hand before the installer was built
        assets = json.loads(run("gh", "release", "view", released[current], "--json", "assets"))["assets"]
        if not any(a["name"].endswith(".exe") for a in assets):
            run("gh", "release", "upload", released[current], installer)
            print("The installer was added to", released[current])
    if failed:
        raise SystemExit("Failed: " + ", ".join(failed))


if __name__ == "__main__":
    main(sys.argv[1:])
