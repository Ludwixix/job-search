"""Tests for evidence-based liveness verification (scripts/verify_ads.py)."""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import verify_ads  # noqa: E402

TODAY = date(2026, 12, 4)


def test_classify_response_is_conservative():
    assert verify_ads.classify_response(404) == "closed"
    assert verify_ads.classify_response(410) == "closed"
    assert verify_ads.classify_response(200, "This job is no longer available") == "closed"
    assert verify_ads.classify_response(200, "<html>" + "role details " * 60 + "</html>") == "live"
    # Short page, blocked, rate-limited and transport errors are never evidence.
    assert verify_ads.classify_response(200, "<html><div id=app></div></html>") == "unknown"
    assert verify_ads.classify_response(403, "forbidden") == "unknown"
    assert verify_ads.classify_response(429, "") == "unknown"
    assert verify_ads.classify_response(None, "") == "unknown"


def test_stale_candidates_filters_correctly():
    rows = [
        {"id": "old", "status": "new", "apply_url": "https://x/1", "last_verified": "2026-11-01"},
        {"id": "fresh", "status": "new", "apply_url": "https://x/2", "last_verified": "2026-12-03"},
        {"id": "archived", "status": "archived", "apply_url": "https://x/3", "last_verified": "2026-11-01"},
        {"id": "nourl", "status": "new", "last_verified": "2026-11-01"},
        {"id": "baddate", "status": "new", "apply_url": "https://x/4", "last_verified": "?"},
    ]
    ids = [r["id"] for r in verify_ads.stale_candidates(rows, days=10, today=TODAY)]
    assert ids == ["old"]


def test_verify_archives_only_proven_closed_and_respects_limit():
    rows = [
        {"id": "dead", "status": "new", "apply_url": "https://x/dead", "last_verified": "2026-11-01"},
        {"id": "alive", "status": "new", "apply_url": "https://x/alive", "last_verified": "2026-11-01"},
        {"id": "blocked", "status": "new", "apply_url": "https://x/blocked", "last_verified": "2026-11-01"},
        {"id": "skipped", "status": "new", "apply_url": "https://x/skipped", "last_verified": "2026-11-01"},
    ]
    replies = {
        "https://x/dead": (404, ""),
        "https://x/alive": (200, "long description " * 50),
        "https://x/blocked": (403, ""),
        "https://x/skipped": (200, "long description " * 50),
    }
    slept: list[float] = []
    summary = verify_ads.verify(
        rows, days=10, limit=3,
        fetch=lambda url: replies[url],
        sleep=slept.append,
        today=TODAY,
    )
    assert summary == {"checked": 3, "closed": 1, "live": 1, "unknown": 1}
    assert len(slept) == 3                      # polite pacing per request
    assert rows[0]["status"] == "archived" and "verified 2026-12-04" in rows[0]["archived_reason"]
    assert rows[1]["status"] == "new" and rows[1]["last_verified"] == "2026-12-04"
    assert rows[2]["status"] == "new"           # blocked ≠ closed
    assert rows[3]["last_verified"] == "2026-11-01"  # beyond the limit: untouched
