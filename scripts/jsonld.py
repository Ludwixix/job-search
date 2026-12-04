"""Universal Schema.org JobPosting extraction from any HTML page.

Many careers pages (Greenhouse, Lever, Workday front-ends, company sites) embed a
`application/ld+json` JobPosting. Parsing that gives a clean title, company,
location, description, posted date and salary without per-site selectors — which
is exactly what the ad backfill and bespoke doc generation need.

Ported idea from the reference job-dashboard project, rewritten stdlib-only and
without any of its anti-bot evasion.
"""
from __future__ import annotations

import json
import re
from typing import Any

_LD_BLOCK = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)
_TAG = re.compile(r"<[^>]+>")


def _strip_html(text: str) -> str:
    cleaned = _TAG.sub(" ", str(text or ""))
    cleaned = cleaned.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"\s+", " ", cleaned).strip()


def jsonld_blocks(html: str) -> list[Any]:
    """Every parsed ld+json block on the page (ignores malformed ones)."""
    blocks: list[Any] = []
    for raw in _LD_BLOCK.findall(html or ""):
        payload = raw.strip().rstrip(";")
        if not payload:
            continue
        try:
            blocks.append(json.loads(payload))
        except json.JSONDecodeError:
            continue
    return blocks


def _iter_items(block: Any):
    if isinstance(block, list):
        for item in block:
            yield item
    elif isinstance(block, dict):
        graph = block.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                yield item
        else:
            yield block


def _salary_text(base: Any) -> str:
    if isinstance(base, dict):
        value = base.get("value")
        currency = str(base.get("currency") or "AUD")
        if isinstance(value, dict):
            low, high = value.get("minValue"), value.get("maxValue")
            unit = str(value.get("unitText") or "").lower()
            suffix = {"hour": "/hr", "day": "/day", "year": "/yr"}.get(unit, "")
            if low and high:
                return f"${float(low):,.0f} - ${float(high):,.0f}{suffix} {currency}".replace(f" {currency}", "") if suffix else f"${float(low):,.0f} - ${float(high):,.0f} {currency}"
            if low:
                return f"${float(low):,.0f}+{suffix} {currency}".strip()
        elif isinstance(value, (int, float)):
            return f"${float(value):,.0f} {currency}"
    if isinstance(base, str) and base.strip():
        return base.strip()
    return ""


def _location(got: Any) -> str:
    def from_address(address: Any) -> str:
        if isinstance(address, dict):
            parts = [
                address.get("addressLocality"),
                address.get("addressRegion"),
                address.get("postalCode"),
            ]
            return ", ".join(str(p).strip() for p in parts if p)
        return str(address or "").strip()

    if isinstance(got, dict):
        return from_address(got.get("address"))
    if isinstance(got, list) and got:
        first = got[0]
        if isinstance(first, dict):
            return from_address(first.get("address"))
    return ""


def jobposting_from_item(item: Any) -> dict | None:
    """Map one Schema.org item to our listing-shaped dict (None if not a job)."""
    if not isinstance(item, dict):
        return None
    if str(item.get("@type") or "").strip().lower() != "jobposting":
        return None
    title = str(item.get("title") or "").strip()
    if not title:
        return None

    org = item.get("hiringOrganization")
    if isinstance(org, dict):
        company = str(org.get("name") or "").strip()
    else:
        company = str(org or "").strip()

    location = _location(item.get("jobLocation"))
    mode = str(item.get("jobLocationType") or "").upper()
    remote = mode == "TELECOMMUTE" or "remote" in f"{location} {title}".lower()
    employment = item.get("employmentType")
    if isinstance(employment, list):
        employment = employment[0] if employment else ""

    return {
        "title": title,
        "company": company or "Confidential",
        "location": location or "Australia",
        "description": _strip_html(item.get("description")),
        "url": str(item.get("url") or "").strip(),
        "posted": str(item.get("datePosted") or "").strip()[:10],
        "closes": str(item.get("validThrough") or "").strip()[:10],
        "salary": _salary_text(item.get("baseSalary")),
        "work_mode": "remote" if remote else "onsite",
        "employment_type": str(employment or "").strip(),
        "source": "JSON-LD",
    }


def extract_jobpostings(html: str) -> list[dict]:
    """All JobPosting records found in the page's ld+json blocks."""
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for block in jsonld_blocks(html):
        for item in _iter_items(block):
            job = jobposting_from_item(item)
            if not job:
                continue
            key = (job["title"].lower(), job["company"].lower())
            if key in seen:
                continue
            seen.add(key)
            out.append(job)
    return out


def best_description(html: str) -> str:
    """Longest JobPosting description on the page ('' when none)."""
    jobs = extract_jobpostings(html)
    if not jobs:
        return ""
    return max((j["description"] for j in jobs), key=len, default="")
