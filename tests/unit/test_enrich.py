"""Tests for the unified listing enrichment pass (scripts/enrich.py)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import enrich  # noqa: E402


def test_parse_closes_formats():
    assert enrich.parse_closes("Applications close 12 December 2026") == "2026-12-12"
    assert enrich.parse_closes("closes 31 Dec 2026") == "2026-12-31"
    assert enrich.parse_closes("Deadline: December 31, 2026") == "2026-12-31"
    assert enrich.parse_closes("applications close 05/11/2029") == "2029-11-05"
    assert enrich.parse_closes("Closing 1st Jan 2027") == "2027-01-01"
    assert enrich.parse_closes("no date here") is None
    assert enrich.parse_closes("") is None


def test_infer_source():
    assert enrich.infer_source({"apply_url": "https://www.seek.com.au/job/123", "channel_type": "seek_direct"}) == "SEEK"
    assert enrich.infer_source({"apply_url": "https://www.linkedin.com/jobs/view/1/", "channel_type": "linkedin_alert"}) == "LinkedIn"
    assert enrich.infer_source({"id_hint": "L-az-59-1", "channel_type": "adzuna"}) == "Adzuna"
    assert enrich.infer_source({"id": "L-ej-abc", "channel_type": "ethicaljobs"}) == "EthicalJobs"
    assert enrich.infer_source({"apply_url": "https://boards.greenhouse.io/x", "channel_type": "direct"}) == "Greenhouse"
    assert enrich.infer_source({"id_hint": "L-gh-acme-1", "channel_type": "direct"}) == "Greenhouse"


def _listing(**over):
    base = {
        "id": "L-seek-999",
        "channel_type": "seek_direct",
        "company": "Acme Cloud",
        "role": "Systems Engineer",
        "location": "Melbourne VIC",
        "type": "Full Time",
        "pay": "$120,000 per annum",
        "apply_url": "https://www.seek.com.au/job/999",
        "description": (
            "We are seeking a Systems Engineer to manage Microsoft 365 (M365), Entra ID, "
            "Intune, PowerShell automation and ServiceNow ITIL incident management. "
            "Applications close 12 December 2026. Hybrid Melbourne CBD role."
        ),
    }
    base.update(over)
    return base


def test_enrich_fills_required_fields():
    l = _listing()
    filled = enrich.enrich_one(l, master="", fetch_ads=False)
    assert l["source"] == "SEEK"
    assert l["track"] in ("A", "B")
    assert l["fit"] is not None
    assert l["relevance_score"] is not None
    assert l["semantic_match"] and l["semantic_match"].get("score") is not None
    assert l["closes"] == "2026-12-12"
    assert l["ad_meta"]  # extracted from description
    assert l["ats_platform"]
    assert isinstance(filled, list) and filled


def test_enrich_never_leaves_track_null_for_it_role():
    # Regression for the historical split-brain bug (raw scraped rows with track null).
    l = _listing(id="L-li-1", channel_type="linkedin_alert")
    enrich.enrich_one(l, master="", fetch_ads=False)
    assert l["track"] in ("A", "B")


def test_coverage_counts_missing():
    rows = [{"id": "a", "track": "A"}, {"id": "b"}]
    cov = enrich.coverage(rows)
    assert cov["total"] == 2
    assert cov["track"]["present"] == 1 and cov["track"]["missing"] == 1
    assert cov["source"]["missing"] == 2
