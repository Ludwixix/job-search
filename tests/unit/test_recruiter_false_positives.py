"""Tests for recruiter reviewer false-positive suppression (recruiter_agent.py)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import recruiter_agent as ra  # noqa: E402

RESUME = (
    "# Sam Ludwig\n"
    "linkedin.com/in/sam-ludwig | github.com/Ludwixix\n"
    "**M365 Infrastructure Engineer**\n"
    "## PROFESSIONAL EXPERIENCE\n"
    "### Empired / Capgemini Australia (Dept. of Education Victoria)\n"
    "2021 - 2026\n"
    "- Reduced data compilation 87% with PowerShell automation.\n"
    "### Career Transition & Technical Consolidation\n"
    "2026 - Present\n"
    "- Active job search and portfolio projects.\n"
    "## EDUCATION & CERTIFICATIONS\n"
    "- AZ-900, AZ-104, ACMA Open Cabler Registration, White Card CPCCWHS101\n"
)
COVER = "Acme Cloud runs a large M365 tenancy. I keep it stable. Regards, Sam."


def _run(blockers, *, role="M365 Infrastructure Engineer"):
    return ra._drop_false_positive_blockers(
        blockers, listing={"role": role}, resume_md=RESUME, cover_md=COVER
    )


def test_plain_urls_not_treated_as_markdown():
    kept, dropped = _run(["FORMATTING: raw markdown links in header"])
    assert kept == [] and dropped


def test_ad_derived_headline_title_not_a_fabrication():
    kept, dropped = _run(["FABRICATION: invented job title 'M365 Infrastructure Engineer'"])
    assert kept == [] and dropped


def test_year_only_end_date_not_december():
    kept, dropped = _run(["FABRICATION: employed through December 2026 / current date"])
    assert kept == [] and dropped


def test_held_credential_not_a_fabrication():
    for cred in ("ACMA Open Cabler Registration", "White Card", "AZ-104"):
        kept, dropped = _run([f"FABRICATION: {cred} appears but is not verified"])
        assert kept == [] and dropped, cred


def test_genuine_fabrication_still_blocked():
    kept, dropped = _run(["FABRICATION: 'Confined Space & Heights Work' skill not in master profile"])
    assert kept and not dropped


def test_review_prompt_includes_licences():
    prompt = ra._review_prompt(
        {"role": "Systems Engineer", "company": "Acme", "description": "M365 role"},
        "profile text", RESUME, COVER,
    )
    assert "ACMA" in prompt  # licences held now surfaced to the reviewer
    assert "never flag" in prompt.lower() or "genuine" in prompt.lower()
