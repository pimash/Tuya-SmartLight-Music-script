"""tools/release.py: every version on main gets a release with its chapter of the changelog."""
import json
import os
import subprocess
import sys

import pytest

from lscdj import __version__

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import release  # noqa: E402

CHANGELOG = """# Changelog

## 2.1.0 (2026-01-02)

**New**
- First line
  and the rest of it.
- Second.

A paragraph over
two lines.

## 2.0.0 (2026-01-01)

Old.
"""


def test_notes_are_one_chapter_without_line_breaks():
    assert release.notes(CHANGELOG, "2.1.0") == (
        "# Changelog\n\n## 2.1.0 (2026-01-02)\n\n**New**\n- First line and the rest of it.\n- Second.\n\n"
        "A paragraph over two lines.\n")
    assert release.notes(CHANGELOG, "2.0.0").endswith("\n\nOld.\n")
    with pytest.raises(SystemExit):
        release.notes(CHANGELOG, "2.0")


def test_only_versions_after_the_newest_release():
    history = {"2.0.0": "a", "2.1.0": "b", "2.9.0": "c", "2.10.0": "d", "3.0.0": "e"}       # 2.1.0 never had one
    assert release.to_publish(history, {"2.0.0", "2.9.0"}) == ["2.10.0", "3.0.0"]
    assert release.to_publish(history, {"3.0.0"}) == []
    assert release.to_publish({"1.0.0": "a"}, set()) == ["1.0.0"]


def test_only_the_long_names_get_a_short_one():
    releases = [{"tagName": "V3.1.0", "name": "V3.1.0 Tuya SmartLight Music Script"},
                {"tagName": "V3.0.0", "name": "V3.0.0"},
                {"tagName": "V2.0.0", "name": "The big update"}]
    assert release.to_rename(releases) == {"V3.1.0": "V3.1.0"}


def fake_gh(monkeypatch, releases, fails=()):
    """Runs release.main without GitHub, and returns the `gh` commands that would change something."""
    changes, real_run = [], release.run

    def run(*cmd):
        if cmd[0] != "gh":
            return real_run(*cmd)
        if cmd[1:3] == ("release", "list"):
            return json.dumps(releases)
        if cmd[1:3] == ("release", "view"):
            return json.dumps({"assets": [{"name": "LSC-DJ-Sync-Setup.exe"}]})
        changes.append(cmd[2:])
        if cmd[3] in fails:
            raise subprocess.CalledProcessError(1, cmd)
        return ""
    monkeypatch.setattr(release, "run", run)
    monkeypatch.setattr(release, "versions_in_history", lambda: {"3.0.0": "a" * 40, __version__: "b" * 40})
    return changes


def test_renaming_publishes_nothing_new(monkeypatch):
    long_name = " Tuya SmartLight Music Script"
    releases = [{"tagName": t, "name": t + long_name} for t in ("V" + __version__, "V3.0.0")]
    changes = fake_gh(monkeypatch, releases)
    release.main(["--dry-run"])
    assert changes == []
    release.main(["setup.exe"])
    assert changes == [("edit", "V" + __version__, "--title", "V" + __version__), ("edit", "V3.0.0", "--title", "V3.0.0")]


def test_a_new_version_is_named_after_its_number_even_when_renaming_fails(monkeypatch):
    changes = fake_gh(monkeypatch, [{"tagName": "V3.0.0", "name": "V3.0.0 Tuya SmartLight Music Script"}], fails=["V3.0.0"])
    with pytest.raises(SystemExit, match="V3.0.0"):
        release.main(["setup.exe"])
    create = changes[-1]
    assert create[:3] == ("create", "V" + __version__, "setup.exe")
    assert create[create.index("--title") + 1] == "V" + __version__


def test_the_current_version_is_in_the_changelog():
    with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as f:
        assert len(release.notes(f.read(), __version__)) > 100
