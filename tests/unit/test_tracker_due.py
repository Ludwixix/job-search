"""Tests for the application tracker's due/stale surfaces (scripts/job_cli.py)."""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import job_cli  # noqa: E402

REF = date(2026, 12, 4)
RECORDS = [
    {"id": "a1", "company": "Acme", "role": "Engineer", "status": "applied",
     "created_at": "2026-11-20", "channel": "direct"},
    {"id": "a2", "company": "Globex", "role": "Support", "status": "applied",
     "created_at": "2026-11-30", "channel": "seek"},
    {"id": "a3", "company": "Initech", "role": "Analyst", "status": "screen",
     "created_at": "2026-10-01", "channel": "direct"},
    {"id": "a4", "company": "Umbrella", "role": "SysAdmin", "status": "applied",
     "created_at": "2026-11-25", "channel": "direct", "followed_at": "2026-12-01"},
    {"id": "a5", "company": "Hooli", "role": "DevOps", "status": "applied",
     "created_at": "2026-11-10", "channel": "direct"},
]


def test_followups_due_only_applied_and_unfollowed():
    due = job_cli.followups_due(RECORDS, days=7, as_of=REF)
    ids = [r["id"] for r in due]
    assert ids == ["a5", "a1"]           # most overdue first
    assert "a2" not in ids               # only 4 days old
    assert "a4" not in ids               # already followed up
    assert "a3" not in ids               # screening, not applied


def test_stale_applications_flags_ghost_risk():
    stale = job_cli.stale_applications(RECORDS, days=21, as_of=REF)
    ids = [r["id"] for r in stale]
    assert ids == ["a5"]                # only the 24-day-old application
    assert all(r["age_days"] >= 21 for r in stale)
    assert stale[0]["followed_up"] is False


def test_due_cli_subcommand_is_wired():
    parser = job_cli.build_parser()
    args = parser.parse_args(["due", "--days", "10", "--format", "json"])
    assert args.command == "due"
    assert args.days == 10 and args.format == "json"
    assert args.func is job_cli.cmd_due
    args = parser.parse_args(["stale"])
    assert args.func is job_cli.cmd_stale
