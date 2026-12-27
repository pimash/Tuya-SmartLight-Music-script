"""tools/release.py: every version on main gets a release with its chapter of the changelog."""
import os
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


def test_the_current_version_is_in_the_changelog():
    with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as f:
        assert len(release.notes(f.read(), __version__)) > 100
