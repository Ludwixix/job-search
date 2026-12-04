#!/usr/bin/env python3
"""Backfill job-ad text + structured metadata into data/listings.json.

Fetches the live ad page for every listing missing a `description`, extracts
the ad body plus structured `ad_meta` (pay, work type, location, posted,
closing date, contact, key requirements), and writes both back.

Usage:
    python3 fetch_ads_backfill.py            # fetch all missing
    python3 fetch_ads_backfill.py --ids L-tzv-sysengineer L-vsba-tech
    python3 fetch_ads_backfill.py --meta-only  # re-extract ad_meta from stored descriptions
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import jsonld  # noqa: E402
import multi_scraper as ms  # noqa: E402
import seek_scraper  # noqa: E402

LISTINGS_FILE = ROOT / "data" / "listings.json"
REQUEST_GAP_S = 1.5

MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"

# --- metadata extraction -------------------------------------------------------

PAY_PATTERNS = [
    r"\$\s?\d[\d,]+(?:\s*[-–—to]+\s*\$?\s?\d[\d,]+)?(?:\s*(?:per annum|p\.?a\.?|plus super(?:annuation)?|\+\s*\d+%\s*super|per hour|p/h|an hour|per day))?",
    r"\d[\d,]{2,}\s*(?:per annum|p\.?a\.?|per hour|p/h|an hour)",
]
CLOSING_PATTERNS = [
    r"(?:applications?|apps?)\s+(?:close|closing|close by|must be submitted by|due)\s*(?:at|by|:)?\s*([A-Za-z0-9 ,:/apm]+?\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s*\d{4}|[A-Za-z]{3,9}\s+\d{1,2})",
    r"clos(?:es|ing)\s*(?:on|:)?\s*([A-Za-z0-9 ,:/apm]+?\d{4}|\d{1,2}\s+[A-Za-z]{3,9})",
    r"(?:deadline|due date)\s*(?:is|:)?\s*([A-Za-z0-9 ,:/apm]+?\d{4})",
    r"(\d{1,2}(?:st|nd|rd|th)?\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})",
    r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})",
]
CONTACT_PATTERNS = [
    r"([\w.+-]+@[\w-]+\.[\w.-]+)",
]
REQ_LINE_HINTS = (
    "qualification", "certificat", "licen[cs]e", "degree", "experience in",
    "you will have", "you'll have", "about you", "who we are looking for",
    "essential", "mandatory", "must have", "requirements", "selection criteria",
    "skills and", "the successful candidate",
)


def _first(text: str, patterns: list[str], flags: int = re.I) -> str:
    for p in patterns:
        m = re.search(p, text, flags)
        if m:
            return m.group(0) if m.re.groups == 0 else m.group(1)
    return ""


def extract_ad_meta(ad_text: str, listing: dict) -> dict:
    """Pull structured fields out of the ad text. Never invents: empty = not found."""
    t = (ad_text or "").strip()
    meta: dict = {}
    if not t:
        return meta

    pay = _first(t, PAY_PATTERNS)
    if pay:
        meta["pay"] = re.sub(r"\s+", " ", pay).strip(" ,;")

    closing = _first(t, CLOSING_PATTERNS)
    if closing:
        meta["closes_text"] = re.sub(r"\s+", " ", closing).strip(" ,;:.")

    contact = _first(t, CONTACT_PATTERNS)
    if contact and "example.com" not in contact and "no-reply" not in contact.lower():
        meta["contact_email"] = contact.lower().rstrip(".\u2019'")

    # Work type: look for explicit employment-type phrases.
    m = re.search(
        r"\b(full[- ]time|part[- ]time|casual|fixed[- ]term|contract|permanent|"
        r"temporary|ongoing|max[- ]term|flexible)\b(?:\s*,\s*(?:hybrid|remote|on[- ]site|wfh)\b)?",
        t, re.I)
    if m:
        meta["work_type"] = m.group(0).lower()

    # Work arrangement.
    m = re.search(r"\b(hybrid|remote|work from home|on[- ]site|in[- ]office)\b", t, re.I)
    if m:
        meta["work_arrangement"] = m.group(1).lower()

    # Key requirements: bullet-ish lines containing requirement hints.
    reqs: list[str] = []
    for line in t.splitlines():
        ln = line.strip(" -*•\t")
        low = ln.lower()
        if 20 <= len(ln) <= 220 and any(h in low for h in REQ_LINE_HINTS):
            reqs.append(ln)
        if len(reqs) >= 8:
            break
    if reqs:
        meta["key_requirements"] = reqs

    # Seniority / level signal.
    m = re.search(r"\b(junior|entry[- ]level|mid[- ]level|senior|principal|lead|manager|head of)\b", t, re.I)
    if m:
        meta["level_signal"] = m.group(1).lower()

    # Agency vs direct employer signal.
    low = t.lower()
    agency_hits = [w for w in ("recruitment agency", "agency applications", "talent community",
                               "our client", "recruiter") if w in low]
    if agency_hits:
        meta["agency_signal"] = agency_hits[0]

    meta["ad_chars"] = len(t)
    meta["fetched_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    return meta


# --- per-site ad fetchers ------------------------------------------------------

def _strip_html(html: str) -> str:
    return ms._strip_html(html)


def extract_generic(t: str) -> str:
    m = re.search(
        r"(?:About the (?:role|job|opportunity|company)|Job description|Job Description|"
        r"Description|About the Role|The role|The opportunity|Your new role)"
        r"(.{300,}?)(?:What.{0,10}(?:you|we)|Benefits|How to apply|Skills|Experience|"
        r"Apply now|Apply on|Save job|Report job|Show more|Sign in|Do you want)",
        t, re.S | re.I)
    if m:
        return m.group(1).strip()
    return t[:6000]


def fetch_seek(url: str) -> str:
    jid = re.search(r"/job/(\d+)", url).group(1)
    r = seek_scraper.fetch_ad(jid)
    return r["ad_text"] if r["fetched"] else ""


def fetch_greenhouse(url: str) -> str:
    t = _strip_html(ms.http_get(url, accept="text/html"))
    m = re.search(r"(?:at [A-Z][\w &]+)?\n(.{300,}?)(?:Apply for this job|© )", t, re.S)
    if m:
        return m.group(1).strip()
    return extract_generic(t)


def fetch_linkedin(url: str) -> str:
    t = _strip_html(ms.http_get(url, accept="text/html"))
    m = re.search(r"Description(.{200,}?)(?:Show more|Apply now|Report job|Sign in)", t, re.S | re.I)
    if m:
        return m.group(1).strip()
    return extract_generic(t)


def fetch_jora(url: str) -> str:
    for _ in range(6):
        try:
            html = ms.http_get(url, accept="text/html")
            break
        except Exception:
            time.sleep(2 + random.random() * 3)
    else:
        return ""
    t = _strip_html(html)
    m = re.search(r"(?:Apply on company site\s+Save job|Save job)(.{300,}?)(?:Do you want|Similar jobs|Apply now)",
                  t, re.S | re.I)
    if m:
        return m.group(1).strip()
    return extract_generic(t)


def fetch_ethicaljobs(url: str) -> str:
    t = _strip_html(ms.http_get(url, accept="text/html"))
    m = re.search(r"(?:Job description|About the role|Description|The role|About the opportunity)"
                  r"(.{300,}?)(?:How to apply|Apply now|Applications close|About you)", t, re.S | re.I)
    if m:
        return m.group(1).strip()
    return extract_generic(t)


def fetch_generic_url(url: str) -> str:
    # Schema.org JobPosting is the cleanest source when a careers page provides
    # it (Greenhouse, Lever, many company sites): actual text, no nav/boilerplate.
    raw = ms.http_get(url, accept="text/html")
    from_jsonld = jsonld.best_description(raw)
    if len(from_jsonld) >= 200:
        return from_jsonld
    return extract_generic(_strip_html(raw))


FETCHERS = {
    "seek.com.au": fetch_seek,
    "greenhouse.io": fetch_greenhouse,
    "linkedin.com": fetch_linkedin,
    "jora.com": fetch_jora,
    "ethicaljobs.com.au": fetch_ethicaljobs,
}


def fetch_ad_for(listing: dict) -> str:
    url = listing.get("url") or listing.get("apply_url") or ""
    for host, fn in FETCHERS.items():
        if host in url:
            return fn(url)
    return fetch_generic_url(url)


# --- library entry point (used by job_scout / CI) ------------------------------

def backfill_missing(root: Path | None = None, *, max_ads: int = 0,
                     ids: list[str] | None = None, quiet: bool = False) -> tuple[int, int]:
    """Fetch ad text + ad_meta for listings missing a description.

    Returns (updated, failed). Non-raising: per-listing failures are counted,
    not raised, so callers can treat this as best-effort enrichment.
    """
    listings_file = (root or ROOT) / "data" / "listings.json"
    data = json.loads(listings_file.read_text(encoding="utf-8"))
    rows = data.get("listings") if isinstance(data, dict) else data
    targets = [r for r in rows if not (r.get("description") or r.get("summary"))]
    if ids:
        want = set(ids)
        targets = [r for r in rows if r["id"] in want]
    if max_ads:
        targets = targets[:max_ads]
    updated = failed = 0
    for r in targets:
        try:
            txt = fetch_ad_for(r)
            if txt and len(txt) >= 400:
                r["description"] = txt
                meta = extract_ad_meta(txt, r)
                if meta:
                    r["ad_meta"] = meta
                updated += 1
                if not quiet:
                    print(f"OK   {r['id']}: {len(txt)} chars")
            else:
                failed += 1
                if not quiet:
                    print(f"SKIP {r['id']}: no usable text")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            if not quiet:
                print(f"FAIL {r['id']}: {str(exc)[:80]}")
        time.sleep(REQUEST_GAP_S + random.random())
    if updated:
        tmp = listings_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(listings_file)
    return updated, failed


# --- main ----------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="Backfill job-ad text + metadata")
    ap.add_argument("--ids", nargs="*", default=[], help="only these listing ids")
    ap.add_argument("--max", type=int, default=0, help="cap number fetched (0 = all)")
    ap.add_argument("--meta-only", action="store_true",
                    help="re-extract ad_meta from already-stored descriptions")
    args = ap.parse_args()

    data = json.loads(LISTINGS_FILE.read_text(encoding="utf-8"))
    rows = data.get("listings") if isinstance(data, dict) else data

    if args.meta_only:
        updated = 0
        for r in rows:
            if r.get("description") and not r.get("ad_meta"):
                meta = extract_ad_meta(r["description"], r)
                if meta:
                    r["ad_meta"] = meta
                    updated += 1
        tmp = LISTINGS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(LISTINGS_FILE)
        print(f"meta-only: {updated} listings got ad_meta")
        return 0

    targets = [r for r in rows if not (r.get("description") or r.get("summary"))]
    if args.ids:
        want = set(args.ids)
        targets = [r for r in rows if r["id"] in want]
    if args.max:
        targets = targets[: args.max]
    print(f"targets: {len(targets)}")

    updated = failed = 0
    for i, r in enumerate(targets, 1):
        try:
            txt = fetch_ad_for(r)
            if txt and len(txt) >= 400:
                r["description"] = txt
                meta = extract_ad_meta(txt, r)
                if meta:
                    r["ad_meta"] = meta
                updated += 1
                print(f"[{i}/{len(targets)}] OK   {r['id']}: {len(txt)} chars, "
                      f"meta: {sorted(k for k in meta if k != 'fetched_at')}")
            else:
                failed += 1
                print(f"[{i}/{len(targets)}] SKIP {r['id']}: no usable text")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"[{i}/{len(targets)}] FAIL {r['id']}: {str(exc)[:80]}")
        time.sleep(REQUEST_GAP_S + random.random())

    tmp = LISTINGS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(LISTINGS_FILE)
    print(f"\ndone: {updated} updated, {failed} failed/skipped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
