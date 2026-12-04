"""Tests for the developer entry point (scripts/dev.py)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import dev  # noqa: E402


def test_tail_keeps_last_lines():
    text = "\n".join(f"line{i}" for i in range(30))
    out = dev._tail(text, lines=3)
    assert out.splitlines() == ["line27", "line28", "line29"]


def test_doctor_records_checks_and_returns_gate(capsys):
    code = dev.doctor(as_json=True)
    capsys.readouterr()
    assert code in (0, 1)
    assert dev.RESULTS, "doctor should record at least one check"
    states = {state for state, _name, _detail in dev.RESULTS}
    assert states <= {"PASS", "WARN", "FAIL"}
    names = {name for _state, name, _detail in dev.RESULTS}
    for required in ("python", "data:listings", "build artifacts"):
        assert required in names


def test_build_verify_only_accepts_current_artifacts(capsys):
    # The repo ships built artifacts; verify-only must not rewrite them.
    code = dev.cmd_build(verify_only=True)
    capsys.readouterr()
    assert code == 0
