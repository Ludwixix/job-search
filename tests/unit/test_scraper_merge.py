"""Integration: scrapers de-duplicate across sources and apply the pay floor."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import alert_parser  # noqa: E402
import multi_scraper  # noqa: E402
import seek_scraper  # noqa: E402

SEEK_ROW = {
    "id": "L-seek-111",
    "id_hint": "L-seek-111",
    "source": "SEEK",
    "company": "Acme Cloud Pty Ltd",
    "role": "Systems Engineer",
    "location": "Melbourne VIC 3000",
    "channel_type": "seek_direct",
    "apply_url": "https://www.seek.com.au/job/111",
    "status": "new",
}


def _li_candidate(**over):
    cand = {
        "id_hint": "L-li-777",
        "seek_id": "777",
        "source_id": "777",
        "source": "linkedin",
        "company": "Acme Cloud",
        "role": "Systems Engineer",
        "location": "Melbourne VIC 3000",
        "pay": "",
        "type": "",
        "apply_url": "https://www.linkedin.com/jobs/view/777",
        "apply_label": "Apply on LinkedIn",
        "channel_type": "seek_direct",
        "posted": None,
        "notes": "",
    }
    cand.update(over)
    return cand


def test_seek_merge_absorbs_cross_source_duplicate():
    existing = [dict(SEEK_ROW)]
    cand = _li_candidate()
    ads = {"777": {"live": True, "fetched": True, "ad_text": "Full ad body"}}
    rows, added, updated, dropped, archived = seek_scraper.merge_listings(existing, [cand], ads)
    assert len(rows) == 1, "duplicate must not become a second card"
    assert added == 0
    assert rows[0]["description"] == "Full ad body"
    assert rows[0]["also_seen_on"][0]["id_hint"] == "L-li-777"


def test_seek_merge_drops_below_floor_but_keeps_annual():
    existing: list[dict] = []
    low = _li_candidate(id_hint="L-li-low", seek_id="low", pay="$20/hour")
    annual = _li_candidate(id_hint="L-li-annual", seek_id="annual", pay="$65,000 + super")
    rows, added, _updated, dropped, _arch = seek_scraper.merge_listings(existing, [low, annual], {})
    assert dropped == 1
    assert added == 1
    assert rows[0]["id_hint"] == "L-li-annual"


def test_multi_scraper_merge_dedupes_and_respects_floor():
    existing = [dict(SEEK_ROW)]
    dup = _li_candidate(id_hint="L-li-888", source_id="888")
    cheap = _li_candidate(id_hint="L-li-999", source_id="999", pay="$25 p/h",
                          company="Other Co", role="Picker")
    rows, added, updated, dropped, _arch = multi_scraper.merge_listings(
        existing, [dup, cheap], {"888": {"live": True, "ad_text": "body"}}
    )
    assert len(rows) == 1          # dup merged, cheap dropped
    assert added == 0 and dropped == 1
    assert rows[0]["description"] == "body"
    assert updated >= 1


def test_alert_parser_merge_dedupes_same_job():
    existing = [dict(SEEK_ROW)]
    dup = {
        "id_hint": "L-li-555", "source": "linkedin", "company": "Acme Cloud",
        "role": "Systems Engineer", "location": "Melbourne VIC 3000",
        "apply_url": "https://www.linkedin.com/jobs/view/555",
    }
    fresh = {
        "id_hint": "L-li-556", "source": "linkedin", "company": "Globex",
        "role": "Support Engineer", "location": "Melbourne VIC 3000",
        "apply_url": "https://www.linkedin.com/jobs/view/556",
    }
    rows, added = alert_parser.merge_listings(existing, [dup, fresh])
    assert added == 1
    assert {r["id_hint"] for r in rows} == {"L-seek-111", "L-li-556"}
