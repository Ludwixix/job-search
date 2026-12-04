"""Tests for the Prepare Application sheet builder (scripts/apply_prepare.py)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import apply_prepare  # noqa: E402

FACTS = {
    "candidate": {
        "name": "Sam Ludwig",
        "location": "Melbourne, VIC",
        "phone": "0405 993 245",
        "email": "sam.ludwig@gmail.com",
        "linkedin": "linkedin.com/in/sam-ludwig",
        "github": "github.com/Ludwixix",
    },
    "work_rights": {
        "citizenship": "Australian Citizen (Full Work Rights)",
        "licence": "Full Victorian Driver's Licence",
    },
    "certifications_held": ["AZ-900", "AZ-104"],
    "certifications_never_claim": ["RSA", "WWCC"],
}
PREFS = {
    "home_base": "Balaclava VIC 3183",
    "verified_facts": {"experience": "8+ years"},
}


def _write_tree(tmp_path: Path, listings: list[dict]) -> Path:
    (tmp_path / "profile").mkdir(parents=True)
    (tmp_path / "memory").mkdir(parents=True)
    (tmp_path / "data").mkdir(parents=True)
    (tmp_path / "profile" / "fact_inventory.json").write_text(json.dumps(FACTS), encoding="utf-8")
    (tmp_path / "memory" / "user_preferences.json").write_text(json.dumps(PREFS), encoding="utf-8")
    (tmp_path / "data" / "listings.json").write_text(json.dumps(listings), encoding="utf-8")
    return tmp_path


def test_build_sheet_uses_verified_facts_only():
    sheet = apply_prepare.build_sheet(
        {"id": "L-1", "company": "Acme", "role": "Engineer", "track": "A"},
        FACTS,
        PREFS,
    )
    values = {f["label"]: f["value"] for f in sheet["fields"]}
    assert values["Full name"] == "Sam Ludwig"
    assert values["First name"] == "Sam"
    assert values["Last name"] == "Ludwig"
    assert values["Email"] == "sam.ludwig@gmail.com"
    assert values["Suburb"] == "Balaclava VIC 3183"
    assert values["Work rights"].startswith("Australian Citizen")
    assert values["Experience"] == "8+ years"
    assert values["Certifications"] == "AZ-900; AZ-104"
    # Never invent: unstored answers stay blank and are flagged.
    assert values["Availability / notice period"] == ""
    assert values["Salary expectation"] == ""
    assert any("Availability" in w for w in sheet["warnings"])
    # Never include credentials Sam does not hold.
    assert "RSA" not in sheet["ready_text"]
    assert "WWCC" not in sheet["ready_text"]


def test_prepare_blocks_track_b_until_confirmed(tmp_path):
    base = _write_tree(tmp_path, [
        {"id": "L-a", "company": "Acme", "role": "Engineer", "track": "A", "apply_url": "https://x.test/a"},
        {"id": "L-b", "company": "Warehouse Co", "role": "Picker", "track": "B", "apply_url": "https://x.test/b"},
    ])
    ok = apply_prepare.prepare(base, "L-a")
    assert ok["ok"] is True
    assert ok["sheet"]["ad_url"] == "https://x.test/a"

    blocked = apply_prepare.prepare(base, "L-b")
    assert blocked["ok"] is False and blocked["blocked"] is True
    assert blocked["status"] == 409
    assert blocked["sheet"]["track"] == "B"

    confirmed = apply_prepare.prepare(base, "L-b", confirm_track_b=True)
    assert confirmed["ok"] is True


def test_prepare_unknown_listing_is_404(tmp_path):
    base = _write_tree(tmp_path, [])
    res = apply_prepare.prepare(base, "L-missing")
    assert res["ok"] is False
    assert res["status"] == 404


def test_prepare_prefers_generated_bespoke_pdfs(tmp_path):
    base = _write_tree(tmp_path, [
        {"id": "L-a", "company": "Acme", "role": "Engineer", "track": "A"},
    ])
    res = apply_prepare.prepare(
        base, "L-a",
        docs_state={"L-a": {"resume_pdf": "resumes/bespoke/L-a/resume.pdf",
                            "cover_pdf": "resumes/bespoke/L-a/cover.pdf"}},
    )
    assert res["sheet"]["resume_pdf"].endswith("resume.pdf")
    assert res["sheet"]["cover_pdf"].endswith("cover.pdf")
    assert res["sheet"]["docs_ready"] is True
