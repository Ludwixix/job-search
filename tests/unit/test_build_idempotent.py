"""The build must not rewrite artifacts when only the clock changed."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_dashboard  # noqa: E402

BASE = 'const S = {"generated": "%s", "today": "2026-12-04"};'


def test_same_content_different_clock_is_unchanged(tmp_path):
    target = tmp_path / "command_center.html"
    target.write_text(BASE % "04 Dec 2026 10:00", encoding="utf-8")
    assert build_dashboard._content_unchanged(target, BASE % "04 Dec 2026 18:30") is True


def test_real_content_change_is_detected(tmp_path):
    target = tmp_path / "command_center.html"
    target.write_text(BASE % "04 Dec 2026 10:00", encoding="utf-8")
    changed = 'const S = {"generated": "04 Dec 2026 18:30", "today": "2026-12-05"};'
    assert build_dashboard._content_unchanged(target, changed) is False


def test_missing_file_is_not_unchanged(tmp_path):
    assert build_dashboard._content_unchanged(tmp_path / "nope.html", BASE % "x") is False
