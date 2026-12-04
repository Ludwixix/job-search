"""Static test: job cards render richer job info (summary, requirements, match, extra facts)."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def test_job_card_helpers_defined_and_used():
    t = (ROOT / "app" / "template.html").read_text(encoding="utf-8")
    for fn in ("jobSummaryHtml", "jobKeyReqHtml", "jobMatchWhyHtml", "jobExtraFactsHtml"):
        assert f"function {fn}" in t, f"missing {fn}"
        assert t.count(fn + "(l)") >= 2, f"{fn} not wired into cards"
    # Compact and detailed cards both surface key requirements + match reasons.
    assert t.count("jobKeyReqHtml(l)") >= 2
    assert t.count("jobMatchWhyHtml(l)") >= 2
    assert "key_requirements" in t
