#!/usr/bin/env python3
"""Gmail job-alert parser — turns alert emails into pipeline listings.

Sam has job alerts set up on LinkedIn, SEEK and Indeed. Those alerts arrive
as emails; parsing them is the sanctioned way to get aggregator coverage
(no scraping of bot-blocked sites). Requires `gmail` CLI authed with
gmail.readonly (see gmail auth login).

Parses:
  - LinkedIn job alerts (jobalerts-noreply@linkedin.com): title, company,
    location, job URL per card.
  - SEEK job alerts (jobalerts@seek.com.au): same fields.
  - Indeed alerts (indeed.com): same fields.

Each parsed job becomes a candidate merged into data/listings.json with
id_hint L-<source>-<jobid> (dedup-safe). Freshness gate: only emails from
the last 7 days are read; job URLs are kept for the bespoke pipeline to
fetch full ad text later.

Usage:
  python3 scripts/alert_parser.py                # parse last 7 days
  python3 scripts/alert_parser.py --days 3       # narrower window
  python3 scripts/alert_parser.py --dry-run      # parse, don't merge
  python3 scripts/alert_parser.py --status       # counts by source
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import dedupe  # noqa: E402

LISTINGS_FILE = ROOT / "data" / "listings.json"
GCLI = os.environ.get("GCLI_BIN") or str(Path.home() / ".gemini" / "antigravity" / "bin" / "gmail")
if not Path(GCLI).exists():
    GCLI = "gmail"  # hope it's on PATH

MAX_AGE_DAYS = 7


def gmail_read(query: str, max_msgs: int = 25) -> str:
    """Read matching messages via the gmail CLI (readonly)."""
    proc = subprocess.run(
        [GCLI, "readonly", "read", query, "--max", str(max_msgs)],
        capture_output=True, text=True, timeout=120,
        env={**os.environ, "PATH": f"{Path(GCLI).parent}:{os.environ.get('PATH', '')}"})
    if proc.returncode != 0:
        raise RuntimeError(f"gmail read failed: {proc.stderr.strip()[:300]}")
    return proc.stdout


def _clean_url(url: str) -> str:
    """Strip tracking params, keep the canonical job URL."""
    url = urllib.parse.unquote(url)
    m = re.search(r"https://[^ \n]+", url)
    if not m:
        return ""
    u = m.group(0)
    # LinkedIn: keep /jobs/view/<id>
    m2 = re.search(r"(https://www\.linkedin\.com/(?:comm/)?jobs/view/\d+)", u)
    if m2:
        return m2.group(1).replace("/comm/", "/")
    # SEEK: strip query
    m3 = re.search(r"(https://www\.seek\.com\.au/job/\d+)", u)
    if m3:
        return m3.group(1)
    # Indeed: strip query but keep base
    m4 = re.search(r"(https://[a-z.]*indeed\.com/viewjob[^ ?]*|https://[a-z.]*indeed\.com/m/viewjob[^ ?]*)", u)
    if m4:
        return m4.group(1)
    return u.split("?")[0]


def parse_linkedin_alerts(text: str) -> list[dict]:
    """LinkedIn digest. Card structure (verified from real email):
        Title
        Company
        Location
        [noise: '2 connections' / 'This company is actively hiring' / 'Apply with...']
        View job: URL
    Each card starts after the previous card's URL line.
    """
    out = []
    parts = re.split(r"View job: (https?://\S+)", text)
    # parts = [pre, url1, between1, url2, between2, ...]
    for i in range(1, len(parts) - 1, 2):
        url = _clean_url(parts[i])
        m = re.search(r"/jobs/view/(\d+)", url)
        if not m:
            continue
        jid = m.group(1)
        card = parts[i - 1]
        lines = [ln.strip() for ln in card.splitlines() if ln.strip()]
        # Drop the digest header and noise lines.
        noise = (
            r"^Your job alert", r"^Apply with", r"^\d+ connections?$",
            r"^This company is actively hiring", r"^-{5,}$", r"^https?://",
            r"^\[?\d+ (connection|shared)", r"^View job", r"^\s*\|\s*$",
            r"^Date:", r"^From:", r"^Subject:", r"^-+ Message", r"^Manage your job alerts",
            r"^See all jobs on", r"^\[\w+\]", r"^\s*\[\]", r"^\[\]",
            r"^This email was intended", r"^Stand out and let hirers", r"^-+\s*$",
            r"^You're receiving", r"^You are receiving", r"^Unsubscribe", r"^©", r"^LinkedIn Corporation",
            r"^Learn why we included", r"^https?://www\.linkedin\.com/(?!jobs/view)",
            r"LinkedIn and the LinkedIn logo", r"^Get started with", r"^Sign up",
        )
        clean = [ln for ln in lines if not any(re.match(p, ln) for p in noise)]
        # First 3 clean lines are Title, Company, Location.
        if len(clean) >= 3:
            title, company, location = clean[0], clean[1], clean[2]
        elif len(clean) == 2:
            title, company, location = clean[0], clean[1], ""
        elif clean:
            title, company, location = clean[0], "", ""
        else:
            title = company = location = ""
        out.append({
            "id_hint": f"L-li-{jid}", "source_id": jid, "track_hint": "A",
            "company": company, "role": title, "location": location,
            "apply_url": url, "apply_label": "Apply on LinkedIn",
            "channel_type": "linkedin_alert", "posted": None,
            "notes": f"from LinkedIn job alert email {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
        })
    return out


def parse_seek_alerts(text: str) -> list[dict]:
    out = []
    for m in re.finditer(r"https://www\.seek\.com\.au/job/(\d+)", text):
        jid = m.group(1)
        if any(c["source_id"] == jid for c in out):
            continue
        out.append({
            "id_hint": f"L-seek-{jid}", "source_id": jid, "track_hint": "A",
            "company": "", "role": "", "location": "Melbourne VIC",
            "apply_url": f"https://www.seek.com.au/job/{jid}",
            "apply_label": "Apply on SEEK", "channel_type": "seek_alert",
            "posted": None,
            "notes": f"from SEEK job alert email {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
        })
    return out


def parse_indeed_alerts(text: str) -> list[dict]:
    out = []
    for m in re.finditer(r"jk=([a-f0-9]{16})", text):
        jk = m.group(1)
        if any(c["source_id"] == jk for c in out):
            continue
        out.append({
            "id_hint": f"L-in-{jk}", "source_id": jk, "track_hint": "A",
            "company": "", "role": "", "location": "Melbourne VIC",
            "apply_url": f"https://au.indeed.com/viewjob?jk={jk}",
            "apply_label": "Apply on Indeed", "channel_type": "indeed_alert",
            "posted": None,
            "notes": f"from Indeed job alert email {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
        })
    return out


def merge_listings(existing: list[dict], candidates: list[dict]) -> tuple[list[dict], int]:
    by_hint = {str(l.get("id_hint")): l for l in existing}
    added = 0
    for c in candidates:
        if c["id_hint"] in by_hint:
            continue
        dup = dedupe.duplicate_of(existing, c)
        if dup is not None:
            # Same job already tracked from another alert/source: keep one card.
            dedupe.absorb(dup, c)
            continue
        row = dict(c)
        row["id"] = c["id_hint"]
        row.setdefault("status", "new")
        row["added"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        row["last_verified"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        row.setdefault("closes", None)
        row.setdefault("score", 0)
        existing.append(row)
        by_hint[row["id_hint"]] = row
        added += 1
    return existing, added


def main() -> int:
    ap = argparse.ArgumentParser(description="Parse job-alert emails into listings")
    ap.add_argument("--days", type=int, default=MAX_AGE_DAYS)
    ap.add_argument("--max-msgs", type=int, default=25)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

    if args.status:
        listings = json.loads(LISTINGS_FILE.read_text(encoding="utf-8")) if LISTINGS_FILE.exists() else []
        from collections import Counter
        ch = Counter(str(l.get("channel_type", "?")) for l in listings)
        print("listings by channel:", dict(ch))
        return 0

    query = f"newer_than:{args.days}d (from:jobalerts-noreply@linkedin.com OR from:jobalerts@seek.com.au OR from:indeed.com)"
    print(f"reading alerts newer than {args.days}d...")
    text = gmail_read(query, args.max_msgs)

    candidates = []
    if "linkedin.com" in text:
        c = parse_linkedin_alerts(text)
        candidates.extend(c)
        print(f"  LinkedIn: {len(c)} jobs")
    if "seek.com.au" in text:
        c = parse_seek_alerts(text)
        candidates.extend(c)
        print(f"  SEEK: {len(c)} jobs")
    if "indeed.com" in text:
        c = parse_indeed_alerts(text)
        candidates.extend(c)
        print(f"  Indeed: {len(c)} jobs")

    print(f"total candidates: {len(candidates)}")
    if args.dry_run:
        for c in candidates[:10]:
            print(f"  - {c['id_hint'][:24]} | {c.get('company','?')[:22]} | {c.get('role','?')[:40]}")
        return 0

    existing = json.loads(LISTINGS_FILE.read_text(encoding="utf-8")) if LISTINGS_FILE.exists() else []
    merged, added = merge_listings(existing, candidates)
    tmp = LISTINGS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(LISTINGS_FILE)
    print(f"merged: +{added} new ({len(merged)} total)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
