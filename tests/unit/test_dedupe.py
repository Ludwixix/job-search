"""Tests for cross-source listing de-duplication (scripts/dedupe.py)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import dedupe  # noqa: E402

SEEK_ROW = {
    "id": "L-seek-111",
    "id_hint": "L-seek-111",
    "source": "SEEK",
    "company": "Acme Cloud Pty Ltd",
    "role": "Systems Engineer",
    "location": "Melbourne VIC 3000",
    "channel_type": "seek_direct",
    "apply_url": "https://www.seek.com.au/job/111",
}


def test_cross_source_duplicate_is_found():
    alert = {
        "id_hint": "L-li-999",
        "source": "linkedin",
        "company": "Acme Cloud",
        "role": "Systems Engineer",
        "location": "Melbourne VIC 3000",
    }
    assert dedupe.duplicate_of([SEEK_ROW], alert) is SEEK_ROW


def test_different_company_never_merges():
    other = {"id_hint": "L-li-1", "company": "Globex", "role": "Systems Engineer"}
    assert dedupe.duplicate_of([SEEK_ROW], other) is None


def test_different_role_similarity_never_merges():
    other = {"id_hint": "L-li-2", "company": "Acme Cloud", "role": "Network Engineer"}
    assert dedupe.duplicate_of([SEEK_ROW], other) is None


def test_same_title_different_suburb_never_merges():
    other = {
        "id_hint": "L-li-3", "company": "Acme Cloud", "role": "Systems Engineer",
        "location": "Geelong VIC 3220",
    }
    assert dedupe.duplicate_of([SEEK_ROW], other) is None


def test_absorb_fills_gaps_and_prefers_direct_url():
    row = {
        "id": "L-li-999", "id_hint": "L-li-999", "source": "linkedin",
        "company": "Acme Cloud", "role": "Systems Engineer",
        "channel_type": "seek_direct",
        "apply_url": "https://www.linkedin.com/jobs/view/999",
    }
    cand = {
        "id_hint": "L-seek-111", "source": "SEEK", "company": "Acme Cloud Pty Ltd",
        "role": "Systems Engineer", "description": "Full ad body",
        "pay": "$45/hr", "channel_type": "direct",
        "apply_url": "https://acme.example/careers/123", "apply_label": "Apply direct",
    }
    changed = dedupe.absorb(row, cand)
    assert row["description"] == "Full ad body"
    assert row["pay"] == "$45/hr"
    assert row["channel_type"] == "direct"
    assert row["apply_url"] == "https://acme.example/careers/123"
    assert row["apply_label"] == "Apply direct"
    assert row["also_seen_on"][0]["id_hint"] == "L-seek-111"
    assert "description" in changed and "also_seen_on" in changed


def test_clean_url_strips_tracking_and_fragment():
    assert dedupe.clean_url("https://x.test/job/1?utm_source=seek&ref=abc#apply") == "https://x.test/job/1"
    assert dedupe.clean_url("https://x.test/job/1?jobId=42&fbclid=z") == "https://x.test/job/1?jobId=42"
    assert dedupe.clean_url("https://x.test/job/1/") == "https://x.test/job/1"
    assert dedupe.clean_url("") == ""


def test_norm_title_strips_parentheticals_and_employment_noise():
    assert dedupe.norm_title("Systems Engineer (Immediate Start)") == "systems engineer"
    assert dedupe.norm_title("Warehouse Storeperson - Full Time") == "warehouse storeperson"
    assert dedupe.norm_title("IT Support - Urgent Contract") == "it support"


def test_identical_canonical_url_is_a_duplicate_even_if_company_differs():
    row = {
        "id": "L-seek-1", "id_hint": "L-seek-1", "company": "Acme Cloud Pty Ltd",
        "role": "Systems Engineer", "apply_url": "https://x.test/job/1?utm_source=seek",
    }
    cand = {
        "id_hint": "L-li-9", "company": "ACME CLOUD", "role": "Systems Engineer",
        "apply_url": "https://x.test/job/1#top",
    }
    assert dedupe.duplicate_of([row], cand) is row


def test_absorb_keeps_longest_description_and_unions_tags():
    row = {"id": "L-a", "company": "Acme", "role": "Engineer", "description": "short ad"}
    cand = {
        "id_hint": "L-li-2", "description": "much longer ad body " * 10,
        "tags": ["cloud", "m365"],
    }
    dedupe.absorb(row, cand)
    assert len(row["description"]) > len("short ad")
    assert row["tags"] == ["cloud", "m365"]

    row["tags"] = ["m365", "entra"]
    dedupe.absorb(row, {"id_hint": "L-jora-3", "tags": ["cloud"]})
    assert row["tags"] == ["cloud", "entra", "m365"]


def test_absorb_does_not_overwrite_existing_better_fields():
    row = {"id": "L-a", "company": "Acme", "role": "Engineer", "pay": "$50/hr",
           "channel_type": "direct", "apply_url": "https://acme.example/apply"}
    cand = {"id_hint": "L-jora-1", "pay": "$40/hr", "channel_type": "seek_direct",
            "apply_url": "https://jora.example/1", "description": "body"}
    dedupe.absorb(row, cand)
    assert row["pay"] == "$50/hr"
    assert row["apply_url"] == "https://acme.example/apply"
    assert row["description"] == "body"
    assert row["also_seen_on"][0]["id_hint"] == "L-jora-1"
