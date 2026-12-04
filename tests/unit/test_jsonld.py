"""Tests for Schema.org JobPosting extraction (scripts/jsonld.py)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import jsonld  # noqa: E402


def _page(payload: object, *, graph: bool = False) -> str:
    body = {"@graph": payload} if graph else payload
    return (
        "<html><head><script type=\"application/ld+json\">"
        + json.dumps(body)
        + "</script></head><body><p>nav</p></body></html>"
    )


JOB = {
    "@type": "JobPosting",
    "title": "Senior Systems Engineer",
    "hiringOrganization": {"@type": "Organization", "name": "Acme Cloud"},
    "jobLocation": {
        "@type": "Place",
        "address": {"addressLocality": "Melbourne", "addressRegion": "VIC", "postalCode": "3000"},
    },
    "description": "<p>Maintain <b>M365</b> and Entra ID.</p><ul><li>Intune</li></ul>",
    "url": "https://acme.example/jobs/1",
    "datePosted": "2026-11-30",
    "validThrough": "2026-12-20",
    "baseSalary": {
        "@type": "MonetaryAmount",
        "currency": "AUD",
        "value": {"@type": "QuantitativeValue", "minValue": 60, "maxValue": 70, "unitText": "HOUR"},
    },
}


def test_single_jobposting_is_mapped():
    jobs = jsonld.extract_jobpostings(_page(JOB))
    assert len(jobs) == 1
    job = jobs[0]
    assert job["title"] == "Senior Systems Engineer"
    assert job["company"] == "Acme Cloud"
    assert job["location"] == "Melbourne, VIC, 3000"
    assert "Entra ID" in job["description"]
    assert "<" not in job["description"]          # html stripped
    assert job["posted"] == "2026-11-30"
    assert job["closes"] == "2026-12-20"
    assert "/hr" in job["salary"]
    assert job["work_mode"] == "onsite"


def test_graph_and_list_wrappers():
    assert len(jsonld.extract_jobpostings(_page([JOB], graph=True))) == 1
    assert len(jsonld.extract_jobpostings(_page([JOB]))) == 1


def test_remote_and_missing_fields_are_safe():
    remote = dict(JOB, jobLocationType="TELECOMMUTE", hiringOrganization=None, jobLocation=None)
    job = jsonld.extract_jobpostings(_page(remote))[0]
    assert job["work_mode"] == "remote"
    assert job["company"] == "Confidential"
    assert job["location"] == "Australia"


def test_non_job_and_malformed_blocks_are_ignored():
    assert jsonld.extract_jobpostings(_page({"@type": "Organization", "name": "Acme"})) == []
    assert jsonld.extract_jobpostings("<script type='application/ld+json'>{broken</script>") == []
    assert jsonld.extract_jobpostings("<html>no structured data</html>") == []


def test_best_description_prefers_longest():
    short = dict(JOB, description="Short.")
    long = dict(JOB, title="Other Role", description="Longer ad text. " * 40)
    html = _page([short, long])
    assert jsonld.best_description(html).startswith("Longer ad text.")
