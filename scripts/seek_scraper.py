#!/usr/bin/env python3
"""Robust SEEK job-ad scraper.

Pulls full job advertisements from SEEK and writes them into the pipeline
(data/listings.json), reusing the existing schema so listings flow straight
into scoring and bespoke generation.

Design (complements scripts/job_scout.py's fetch_seek_candidates, which only
grabs search-result teasers):
  1. SEARCH: SEEK's public v5 JSON API (same endpoint job_scout.py uses) to
     enumerate matching jobs. No login, no scraping behind auth.
  2. AD FETCH: for each job id, fetch the public job page and extract the
     full ad text from the embedded ld+json (JobPosting) blob, falling back
     to __NEXT_DATA__ and finally a visible-text strip.
  3. ROBUSTNESS: exponential backoff with jitter on 429/5xx, polite pacing
     between requests (robots-friendly ~1 req/1.5s), per-page timeout, and
     a partial-results mode — a failed ad fetch never loses the search row.
  4. IDEMPOTENT MERGE: listings are keyed by id_hint (L-seek-<jobid>).
     Existing listings are updated in place (full ad text filled in); new
     ones appended. Atomic write via tempfile.

Usage:
  python3 scripts/seek_scraper.py                       # default queries
  python3 scripts/seek_scraper.py --keywords "IT support" --pages 2
  python3 scripts/seek_scraper.py --ids 96008454 96012345   # fetch specific ads
  python3 scripts/seek_scraper.py --dry-run             # search only, no merge
  python3 scripts/seek_scraper.py --status              # show coverage stats
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import dedupe  # noqa: E402
import pay_parse  # noqa: E402

LISTINGS_FILE = ROOT / "data" / "listings.json"
SEEK_API = "https://www.seek.com.au/api/jobsearch/v5/search"
SEEK_JOB_URL = "https://www.seek.com.au/job/{jid}"
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")

# Polite pacing: SEEK's public endpoints tolerate modest, spaced requests.
REQUEST_GAP_S = 1.5
MAX_RETRIES = 3
BACKOFF_BASE_S = 2.0
# Freshness gate: only ingest ads posted within the last N days. SEEK ads
# older than this are overwhelmingly closed; the dashboard hides anything
# unverified for 14 days, so ingesting old ads just creates ghosts.
MAX_AGE_DAYS = 7

# Default search queries (mirrors job_scout.py SEEK_QUERIES intent).
DEFAULT_QUERIES: list[tuple[str, str]] = [
    ("A", "IT support"),
    ("A", "system engineer"),
    ("A", "SharePoint"),
    ("A", "Microsoft 365"),
    ("B", "cabling technician"),
    ("B", "warehouse"),
]


# --- HTTP with backoff --------------------------------------------------------
def http_get(url: str, *, accept: str, timeout: int = 15) -> str:
    """GET with exponential backoff + jitter on 429/5xx. Raises on final fail."""
    last_exc: Exception | None = None
    for attempt in range(MAX_RETRIES):
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Language": "en-AU,en;q=0.9",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES - 1:
                wait = BACKOFF_BASE_S * (2 ** attempt) + random.uniform(0, 1)
                time.sleep(wait)
                last_exc = exc
                continue
            raise
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt < MAX_RETRIES - 1:
                time.sleep(BACKOFF_BASE_S)
                last_exc = exc
                continue
            raise
    raise last_exc or RuntimeError("http_get failed")


# --- Search -------------------------------------------------------------------
def search_seek(keywords: str, *, location: str = "Melbourne VIC",
                page: int = 1, page_size: int = 25) -> list[dict]:
    params = urllib.parse.urlencode({
        "siteKey": "AU-Main",
        "sourcesystem": "houston",
        "where": location,
        "keywords": keywords,
        "page": str(page),
        "pageSize": str(page_size),
    })
    raw = http_get(f"{SEEK_API}?{params}", accept="application/json")
    return (json.loads(raw) or {}).get("data") or []


def _parse_listing_date(raw: str) -> "datetime | None":
    """Parse SEEK listingDate values: ISO timestamps and relative labels
    like '3d ago', '10h ago', 'Just now'. None if unparseable."""
    raw = str(raw or "").strip()
    if not raw:
        return None
    # Relative forms from the search API.
    m = re.match(r"(\d+)\s*([dhm])\s*a?g?o?", raw, re.I)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        delta = {"d": 86400, "h": 3600, "m": 60}[unit] * n
        return datetime.now().astimezone() - timedelta(seconds=delta)
    if raw.lower().startswith("just"):
        return datetime.now().astimezone()
    # ISO forms: 2026-12-01T08:00:00Z / 2026-12-01 08:00:00 / 2026-12-01
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(raw.replace("+00:00", "Z"), fmt)
            return dt if dt.tzinfo is None else dt.astimezone()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def search_rows(track_hint: str, keywords: str, *, pages: int,
                location: str) -> list[dict]:
    """Enumerate search rows across pages. Returns normalised candidate dicts.

    Freshness gate: only ads posted within MAX_AGE_DAYS are returned. An ad
    with an unparseable/missing date is treated as too old (fail-closed) -
    better to miss a marginal ad than ingest ghosts.
    """
    out: list[dict] = []
    seen: set[str] = set()
    cutoff = datetime.now().astimezone() - timedelta(days=MAX_AGE_DAYS)
    for page in range(1, pages + 1):
        try:
            rows = search_seek(keywords, location=location, page=page)
        except Exception as exc:  # noqa: BLE001
            print(f"  search '{keywords}' page {page}: {exc}", file=sys.stderr)
            break
        if not rows:
            break
        for j in rows:
            jid = str(j.get("id") or "").strip()
            if not jid.isdigit() or jid in seen:
                continue
            # Freshness gate: skip ads older than MAX_AGE_DAYS (or with no
            # parseable date - fail closed).
            listed_dt = _parse_listing_date(str(j.get("listingDate") or ""))
            if listed_dt is None or listed_dt < cutoff:
                continue
            seen.add(jid)
            locs = j.get("locations") or []
            loc = (str(locs[0].get("label")) if locs and isinstance(locs[0], dict)
                   else location)
            wtypes = j.get("workTypes") or []
            out.append({
                "id_hint": f"L-seek-{jid}",
                "seek_id": jid,
                "track_hint": track_hint,
                "company": str((j.get("advertiser") or {}).get("description") or "").strip(),
                "role": str(j.get("title") or "").strip(),
                "pay": str(j.get("salaryLabel") or "").strip(),
                "type": ", ".join(str(w) for w in wtypes) or "Full Time",
                "location": loc,
                "apply_url": SEEK_JOB_URL.format(jid=jid),
                "apply_label": "Apply on SEEK",
                "channel_type": "seek_direct",
                "posted": str(j.get("listingDate") or "")[:10] or None,
                "notes": str(j.get("teaser") or "").strip()[:220],
                "classification": str((j.get("classification") or {}).get("description") or ""),
            })
        time.sleep(REQUEST_GAP_S)
    return out


# --- Ad extraction ------------------------------------------------------------
def _strip_html(html: str) -> str:
    html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<br\s*/?>|</p>|</li>|</div>", "\n", html, flags=re.I)
    html = re.sub(r"<[^>]+>", " ", html)
    html = html.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<") \
               .replace("&gt;", ">").replace("&#39;", "'").replace("&quot;", '"')
    lines = [ln.strip() for ln in html.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def extract_ad_text(html: str) -> str:
    """Extract the full ad body from a SEEK job page.

    Order: ld+json JobPosting description (clean, authoritative) ->
    escaped-JSON "content2" field (the ad body SEEK embeds in the page) ->
    visible-text strip of the ad section.
    """
    # 1. ld+json
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    if m:
        try:
            ld = json.loads(m.group(1))
            desc = ld.get("description") or ""
            if len(desc) > 200:
                return _strip_html(desc)
        except (json.JSONDecodeError, AttributeError):
            pass
    # 2. Escaped-JSON "content2" field (SEEK embeds the ad body here,
    #    double-escaped as \u003C etc). Find the field, decode, strip tags.
    m = re.search(r'"content2":"((?:[^"\\]|\\.)*)"', html)
    if m and len(m.group(1)) > 200:
        try:
            text = m.group(1).encode().decode("unicode_escape")
            text = text.encode("latin-1", "ignore").decode("utf-8", "ignore")
            cleaned = _strip_html(text)
            if len(cleaned) > 200:
                return cleaned
        except (UnicodeDecodeError, UnicodeEncodeError):
            pass
    # 3. Visible-text fallback: grab the largest text chunk on the page.
    text = _strip_html(html)
    m = re.search(r"(About the role|The role|The opportunity|Your new role)(.{200,}?)(What.{0,10}(?:you|we)|Benefits|How to apply|Skills|Experience)", text, re.S | re.I)
    if m:
        return f"{m.group(1)}{m.group(2)}".strip()
    return text[:6000]


def fetch_ad(jid: str) -> dict:
    """Fetch one job ad. Returns {url, ad_text, fetched, error, live}.

    `live` is True only when SEEK served a real ad page (HTTP 200 with ad
    content). A 404/410 or a redirect to the search page means the ad is
    closed - recorded as not live so the merge can drop it.
    """
    url = SEEK_JOB_URL.format(jid=jid)
    try:
        html = http_get(url, accept="text/html", timeout=15)
        text = extract_ad_text(html)
        # Closed-ad signatures: SEEK serves a short page with no ad body.
        closed = ("no longer available" in html.lower()
                  or "this job has been filled" in html.lower()
                  or len(text) < 200)
        return {"url": url, "ad_text": "" if closed else text,
                "fetched": not closed, "live": not closed,
                "error": "" if not closed else "ad closed or empty"}
    except urllib.error.HTTPError as exc:
        return {"url": url, "ad_text": "", "fetched": False,
                "live": exc.code not in (404, 410), "error": f"HTTP {exc.code}"}
    except Exception as exc:  # noqa: BLE001
        return {"url": url, "ad_text": "", "fetched": False,
                "live": None, "error": str(exc)[:200]}


# --- Merge --------------------------------------------------------------------
def load_listings() -> list[dict]:
    if LISTINGS_FILE.exists():
        try:
            return json.loads(LISTINGS_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return []


def merge_listings(existing: list[dict], candidates: list[dict],
                   ads: dict[str, dict]) -> tuple[list[dict], int, int]:
    """Merge candidates into existing listings. Returns (list, added, updated).

    Guardrail: ads whose stated casual hourly rate is below the Fair Work
    floor are dropped at ingest (hard filter in user_preferences.json) -
    they must never reach the dashboard or bespoke generation.
    """
    prefs = {}
    prefs_path = ROOT / "memory" / "user_preferences.json"
    if prefs_path.exists():
        try:
            prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    floor = float(((prefs.get("deal_breakers") or {}).get("min_casual_hourly"))
                  or 33.05)

    by_hint = {str(l.get("id_hint")): l for l in existing}
    added = updated = dropped = archived = 0
    for c in candidates:
        hint = c["id_hint"]
        ad = ads.get(c["seek_id"], {})
        # Pay-floor guardrail (new listings only; existing rows are untouched).
        # pay_parse understands "$33.05/hr", "33.05 per hour", ranges and annual
        # salaries (never mistaken for hourly).
        if hint not in by_hint and pay_parse.below_floor(c.get("pay"), floor):
            dropped += 1
            continue
        if hint in by_hint:
            row = by_hint[hint]
            if ad.get("live") is False:
                # SEEK confirms the ad is closed - archive it so the
                # dashboard hides it on evidence, not just a stale timer.
                if row.get("status") != "archived":
                    row["status"] = "archived"
                    row["archived_reason"] = "SEEK ad closed"
                    row["last_verified"] = datetime.now().strftime("%Y-%m-%d")
                    archived += 1
                continue
            if ad.get("ad_text") and not row.get("description"):
                row["description"] = ad["ad_text"]
                updated += 1
            # refresh volatile fields + liveness
            for k in ("pay", "type", "location", "posted", "notes"):
                if c.get(k):
                    row[k] = c[k]
            if ad.get("live"):
                row["last_verified"] = datetime.now().strftime("%Y-%m-%d")
        else:
            # Cross-source duplicate? Absorb the better data instead of adding a
            # second card for the same job (SEEK + LinkedIn alert + Jora ad).
            dup = dedupe.duplicate_of(existing, c)
            if dup is not None:
                merged_c = dict(c)
                if ad.get("ad_text"):
                    merged_c.setdefault("description", ad["ad_text"])
                if dedupe.absorb(dup, merged_c):
                    updated += 1
                continue
            row = {k: v for k, v in c.items() if k not in ("seek_id",)}
            if ad.get("ad_text"):
                row["description"] = ad["ad_text"]
            # Full pipeline schema: build_dashboard.py requires id,
            # last_verified and closes; without them the listing is dropped.
            row["id"] = hint
            row.setdefault("status", "new")
            row["added"] = datetime.now().astimezone().isoformat(timespec="seconds")
            row["last_verified"] = datetime.now().strftime("%Y-%m-%d")
            row.setdefault("closes", None)
            row.setdefault("score", 0)
            existing.append(row)
            by_hint[hint] = row
            added += 1
    return existing, added, updated, dropped, archived


# --- Main ---------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description="SEEK job-ad scraper")
    ap.add_argument("--keywords", action="append", default=[],
                    help="search keyword(s); repeatable")
    ap.add_argument("--track", default="A", help="track hint for --keywords queries")
    ap.add_argument("--where", default="Melbourne VIC")
    ap.add_argument("--pages", type=int, default=1, help="search pages per query")
    ap.add_argument("--ids", nargs="*", default=[], help="fetch these SEEK job ids only")
    ap.add_argument("--max-ads", type=int, default=20, help="max ads to fetch per run")
    ap.add_argument("--dry-run", action="store_true", help="search only, no merge")
    ap.add_argument("--status", action="store_true", help="coverage stats")
    args = ap.parse_args()

    if args.status:
        listings = load_listings()
        seek = [l for l in listings if str(l.get("id_hint", "")).startswith("L-seek-")]
        with_desc = [l for l in seek if l.get("description")]
        print(f"listings: {len(listings)} total, {len(seek)} from SEEK, "
              f"{len(with_desc)} with full ad text")
        return 0

    # Build candidate list.
    if args.ids:
        candidates = [{
            "id_hint": f"L-seek-{jid}", "seek_id": jid, "track_hint": args.track,
            "company": "", "role": "", "pay": "", "type": "", "location": args.where,
            "apply_url": SEEK_JOB_URL.format(jid=jid), "apply_label": "Apply on SEEK",
            "channel_type": "seek_direct", "posted": None, "notes": "",
        } for jid in args.ids]
    else:
        queries = [(args.track, kw) for kw in args.keywords] or DEFAULT_QUERIES
        candidates = []
        for track_hint, kw in queries:
            print(f"searching: [{track_hint}] {kw} ({args.where}, {args.pages}p)")
            candidates.extend(search_rows(track_hint, kw, pages=args.pages,
                                          location=args.where))
        # de-dupe across queries
        seen: set[str] = set()
        uniq = []
        for c in candidates:
            if c["id_hint"] not in seen:
                seen.add(c["id_hint"])
                uniq.append(c)
        candidates = uniq
    print(f"candidates: {len(candidates)}")

    # Fetch ads (bounded, paced).
    ads: dict[str, dict] = {}
    to_fetch = [c for c in candidates if not c.get("company") or True][:args.max_ads]
    for i, c in enumerate(to_fetch, 1):
        jid = c["seek_id"]
        ads[jid] = fetch_ad(jid)
        status = "ok" if ads[jid]["fetched"] else f"FAIL {ads[jid]['error'][:60]}"
        print(f"  [{i}/{len(to_fetch)}] {jid}: {status}")
        time.sleep(REQUEST_GAP_S)

    if args.dry_run:
        ok = sum(1 for a in ads.values() if a["fetched"])
        print(f"dry-run: {ok}/{len(ads)} ads fetched, nothing merged")
        return 0

    existing = load_listings()
    merged, added, updated, dropped, archived = merge_listings(existing, candidates, ads)
    tmp = LISTINGS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(LISTINGS_FILE)
    print(f"merged: +{added} new, {updated} updated, {dropped} dropped (pay floor), "
          f"{archived} archived (ad closed) ({len(merged)} total)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
