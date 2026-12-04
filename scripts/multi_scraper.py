#!/usr/bin/env python3
"""Multi-source job-ad scraper: LinkedIn (guest), EthicalJobs, plus SEEK
(see seek_scraper.py) — with a shared ad cache and expiry.

Sources (verified Dec 2026):
  - linkedin:  guest jobs API (search + per-job pages). No login. Polite
    pacing required; 429s are backed off, not bypassed.
  - ethicaljobs: public listing pages + per-job ld+json (datePosted,
    validThrough). No login.
  - indeed/glassdoor/jora/apsjobs/gumtree: bot-blocked (403/401) for plain
    HTTP clients. NOT scraped — see BLOCKED_SOURCES notes below.

Cache design (data/ad_cache.json):
  - Every fetched ad is cached with first_seen, last_checked, ttl_days.
  - On each run, cached ads are re-validated only when older than
    recheck_after_hours; live ads get last_checked bumped, dead ads are
    archived with a reason. This avoids re-fetching every ad every run.
  - Listings are merged into data/listings.json via the same idempotent
    merge as seek_scraper (id_hint = L-<source>-<id>).

Usage:
  python3 scripts/multi_scraper.py                    # all enabled sources
  python3 scripts/multi_scraper.py --source linkedin  # one source
  python3 scripts/multi_scraper.py --status           # cache stats
  python3 scripts/multi_scraper.py --expire           # expire cache only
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
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import dedupe  # noqa: E402
import pay_parse  # noqa: E402

LISTINGS_FILE = ROOT / "data" / "listings.json"
CACHE_FILE = ROOT / "data" / "ad_cache.json"
PREFS_FILE = ROOT / "memory" / "user_preferences.json"

MAX_AGE_DAYS = 7          # freshness gate (same as SEEK)
REQUEST_GAP_S = 2.0       # polite pacing between requests
MAX_RETRIES = 3
BACKOFF_BASE_S = 2.0
RECHECK_HOURS = 20        # re-validate cached ads at most ~daily
DEFAULT_TTL_DAYS = 10     # cache entry hard-expiry

USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")

# Sources that are bot-blocked for plain HTTP clients (verified 2026-12-03).
# We do NOT bypass CAPTCHAs or bot detection (AGENTS.md Section 7).
BLOCKED_SOURCES = {
    "indeed": "403 bot-block for plain HTTP clients",
    "glassdoor": "403 bot-block",
    "jora": "403 bot-block",
    "apsjobs": "401 auth required",
    "gumtree": "403 bot-block",
}

DEFAULT_QUERIES: list[tuple[str, str]] = [
    ("A", "IT support"),
    ("A", "system engineer"),
    ("A", "SharePoint"),
    ("B", "cabling technician"),
    ("B", "warehouse"),
]


# --- Shared HTTP --------------------------------------------------------------
def http_get(url: str, *, accept: str, timeout: int = 15) -> str:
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
                time.sleep(BACKOFF_BASE_S * (2 ** attempt) + random.uniform(0, 1))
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


def _strip_html(html: str) -> str:
    html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<br\s*/?>|</p>|</li>|</div>", "\n", html, flags=re.I)
    html = re.sub(r"<[^>]+>", " ", html)
    for ent, ch in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"),
                    ("&gt;", ">"), ("&#39;", "'"), ("&quot;", '"')):
        html = html.replace(ent, ch)
    lines = [ln.strip() for ln in html.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _parse_date(raw: str) -> "datetime | None":
    raw = str(raw or "").strip()
    if not raw:
        return None
    m = re.match(r"(\d+)\s*([dhm])\s*a?g?o?", raw, re.I)
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        return datetime.now(timezone.utc) - timedelta(
            seconds={"d": 86400, "h": 3600, "m": 60}[unit] * n)
    if raw.lower().startswith("just"):
        return datetime.now(timezone.utc)
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ",
                "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(raw.replace("+00:00", "Z"), fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# --- Cache --------------------------------------------------------------------
def load_cache() -> dict:
    if CACHE_FILE.exists():
        try:
            return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"ads": {}, "meta": {"last_run": "", "version": 2}}


def save_cache(cache: dict) -> None:
    cache.setdefault("meta", {})["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tmp = CACHE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CACHE_FILE)


def cache_get_fresh(cache: dict, key: str) -> dict | None:
    """Return a cached ad if it exists and was re-checked within RECHECK_HOURS."""
    entry = cache.get("ads", {}).get(key)
    if not entry:
        return None
    try:
        checked = datetime.fromisoformat(entry["last_checked"])
        if datetime.now(timezone.utc) - checked < timedelta(hours=RECHECK_HOURS):
            return entry
    except (KeyError, ValueError):
        return None
    return None


def cache_put(cache: dict, key: str, ad: dict) -> None:
    cache.setdefault("ads", {})[key] = {
        **ad,
        "first_seen": (cache.get("ads", {}).get(key) or {}).get("first_seen")
                      or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "last_checked": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ttl_days": DEFAULT_TTL_DAYS,
    }


def expire_cache(cache: dict) -> int:
    """Hard-expire cache entries older than ttl_days. Returns expired count."""
    now = datetime.now(timezone.utc)
    ads = cache.get("ads", {})
    expired = []
    for key, entry in list(ads.items()):
        try:
            checked = datetime.fromisoformat(entry["last_checked"])
            if (now - checked).days > int(entry.get("ttl_days", DEFAULT_TTL_DAYS)):
                expired.append(key)
        except (KeyError, ValueError):
            expired.append(key)
    for key in expired:
        del ads[key]
    return len(expired)


# --- LinkedIn (guest API) -----------------------------------------------------
def linkedin_search(keywords: str, *, location: str, start: int = 0) -> list[dict]:
    url = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?"
           + urllib.parse.urlencode({"keywords": keywords, "location": location,
                                     "start": str(start)}))
    html = http_get(url, accept="text/html")
    out = []
    seen: set[str] = set()
    for m in re.finditer(
        r'urn:li:jobPosting:(\d+).*?base-search-card__title">\s*(.*?)\s*<.*?'
        r'base-search-card__subtitle">\s*<a[^>]*>\s*(.*?)\s*</a>.*?'
        r'job-search-card__location">\s*(.*?)\s*<',
        html, re.S):
        jid, title, company, loc = m.group(1), m.group(2), m.group(3), m.group(4)
        if jid in seen:
            continue
        seen.add(jid)
        out.append({
            "id": jid, "title": title.strip(), "company": company.strip(),
            "location": loc.strip(), "url": f"https://www.linkedin.com/jobs/view/{jid}/",
        })
    return out


def linkedin_ad(jid: str) -> dict:
    """Fetch one LinkedIn job page. Returns {ad_text, posted, live, error}."""
    url = f"https://www.linkedin.com/jobs/view/{jid}/"
    try:
        html = http_get(url, accept="text/html")
    except urllib.error.HTTPError as exc:
        return {"ad_text": "", "posted": None, "live": exc.code not in (404, 410),
                "error": f"HTTP {exc.code}"}
    except Exception as exc:  # noqa: BLE001
        return {"ad_text": "", "posted": None, "live": None, "error": str(exc)[:200]}
    m = re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', html, re.S)
    text = _strip_html(m.group(1)) if m else ""
    posted = None
    # Posted date: first datetime attr on the page (the ad's posted time).
    md = re.search(r'datetime="([^"]+)"', html)
    if md:
        posted = md.group(1)[:10]
    live = len(text) > 200
    return {"ad_text": text if live else "", "posted": posted, "live": live,
            "error": "" if live else "ad body too short"}


def scrape_linkedin(queries: list[tuple[str, str]], location: str,
                    cache: dict, max_ads: int) -> tuple[list[dict], dict]:
    """Returns (candidates, ads). Uses cache to avoid re-fetching fresh ads."""
    candidates: list[dict] = []
    ads: dict[str, dict] = {}
    seen: set[str] = set()
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    for track, kw in queries:
        try:
            rows = linkedin_search(kw, location=location)
        except Exception as exc:  # noqa: BLE001
            print(f"  linkedin search '{kw}': {exc}", file=sys.stderr)
            continue
        for r in rows:
            jid = r["id"]
            if jid in seen:
                continue
            seen.add(jid)
            key = f"linkedin:{jid}"
            cached = cache_get_fresh(cache, key)
            if cached:
                ads[jid] = {"ad_text": cached.get("ad_text", ""),
                            "posted": cached.get("posted"), "live": True,
                            "error": "", "from_cache": True}
            else:
                ad = linkedin_ad(jid)
                ads[jid] = ad
                if ad.get("live"):
                    cache_put(cache, key, ad)
                time.sleep(REQUEST_GAP_S)
            # Freshness gate: skip if posted date known and older than 7 days.
            listed = _parse_date(ads[jid].get("posted") or "")
            if listed is not None and listed < cutoff:
                continue
            candidates.append({
                "id_hint": f"L-li-{jid}", "source_id": jid, "track_hint": track,
                "company": r["company"], "role": r["title"],
                "pay": "", "type": "", "location": r["location"],
                "apply_url": r["url"], "apply_label": "Apply on LinkedIn",
                "channel_type": "linkedin", "posted": (ads[jid].get("posted") or "")[:10] or None,
                "notes": (ads[jid].get("ad_text") or "")[:220],
            })
    return candidates, ads


# --- EthicalJobs --------------------------------------------------------------
def ethicaljobs_search(location_slug: str = "melbourne-vic-vic") -> list[dict]:
    url = f"https://www.ethicaljobs.com.au/ethical-jobs-in-{location_slug}"
    html = http_get(url, accept="text/html")
    links = sorted(set(re.findall(r'href="(/members/[^"]+)"', html)))
    return links


def ethicaljobs_ad(path: str) -> dict:
    """Fetch one EthicalJobs page; ld+json has datePosted + validThrough."""
    url = f"https://www.ethicaljobs.com.au{path}"
    try:
        html = http_get(url, accept="text/html")
    except urllib.error.HTTPError as exc:
        return {"ad_text": "", "posted": None, "valid_through": None,
                "live": exc.code not in (404, 410), "error": f"HTTP {exc.code}"}
    except Exception as exc:  # noqa: BLE001
        return {"ad_text": "", "posted": None, "valid_through": None,
                "live": None, "error": str(exc)[:200]}
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    if not m:
        return {"ad_text": "", "posted": None, "valid_through": None,
                "live": False, "error": "no ld+json"}
    try:
        ld = json.loads(m.group(1))
    except json.JSONDecodeError:
        return {"ad_text": "", "posted": None, "valid_through": None,
                "live": False, "error": "ld+json parse fail"}
    desc = ld.get("description") or ""
    text = _strip_html(desc) if desc else ""
    live = len(text) > 200
    return {"ad_text": text if live else "", "posted": (ld.get("datePosted") or "")[:10] or None,
            "valid_through": (ld.get("validThrough") or "")[:10] or None,
            "title": str(ld.get("title") or "").strip(),
            "company": str((ld.get("hiringOrganization") or {}).get("name") or "").strip(),
            "location": str(ld.get("jobLocation") or "").strip()[:80],
            "live": live, "error": "" if live else "ad body too short"}


def scrape_ethicaljobs(queries: list[tuple[str, str]], cache: dict,
                       max_ads: int) -> tuple[list[dict], dict]:
    candidates: list[dict] = []
    ads: dict[str, dict] = {}
    seen: set[str] = set()
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    now = datetime.now(timezone.utc)
    for path in ethicaljobs_search():
        if len(candidates) >= max_ads:
            break
        jid = path.rstrip("/").split("/")[-1]
        if jid in seen:
            continue
        seen.add(jid)
        key = f"ethicaljobs:{jid}"
        cached = cache_get_fresh(cache, key)
        if cached:
            ad = cached
        else:
            ad = ethicaljobs_ad(path)
            if ad.get("live"):
                cache_put(cache, key, ad)
            time.sleep(REQUEST_GAP_S)
        ads[jid] = ad
        # Freshness: posted <=7 days ago AND not past validThrough.
        listed = _parse_date(ad.get("posted") or "")
        if listed is not None and listed < cutoff:
            continue
        vt = _parse_date(ad.get("valid_through") or "")
        if vt is not None and vt < now:
            continue
        candidates.append({
            "id_hint": f"L-ej-{jid[:40]}", "source_id": jid, "track_hint": "A",
            "company": ad.get("company", ""), "role": ad.get("title", ""),
            "pay": "", "type": "", "location": ad.get("location", ""),
            "apply_url": f"https://www.ethicaljobs.com.au{path}",
            "apply_label": "Apply on EthicalJobs",
            "channel_type": "ethicaljobs", "posted": ad.get("posted"),
            "notes": (ad.get("ad_text") or "")[:220],
        })
    return candidates, ads


# --- Merge (shared with seek_scraper semantics) --------------------------------
def _pay_floor() -> float:
    if PREFS_FILE.exists():
        try:
            prefs = json.loads(PREFS_FILE.read_text(encoding="utf-8"))
            return float(((prefs.get("deal_breakers") or {}).get("min_casual_hourly")) or 33.05)
        except (json.JSONDecodeError, ValueError):
            pass
    return 33.05


def merge_listings(existing: list[dict], candidates: list[dict],
                   ads: dict[str, dict]) -> tuple[list[dict], int, int, int, int]:
    floor = _pay_floor()
    by_hint = {str(l.get("id_hint")): l for l in existing}
    added = updated = dropped = archived = 0
    for c in candidates:
        hint = c["id_hint"]
        ad = ads.get(c["source_id"], {})
        if hint not in by_hint and pay_parse.below_floor(c.get("pay"), floor):
            dropped += 1
            continue
        if hint in by_hint:
            row = by_hint[hint]
            if ad.get("live") is False:
                if row.get("status") != "archived":
                    row["status"] = "archived"
                    row["archived_reason"] = "source ad closed"
                    row["last_verified"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                    archived += 1
                continue
            if ad.get("ad_text") and not row.get("description"):
                row["description"] = ad["ad_text"]
                updated += 1
            for k in ("pay", "type", "location", "posted", "notes"):
                if c.get(k):
                    row[k] = c[k]
            if ad.get("live"):
                row["last_verified"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        else:
            dup = dedupe.duplicate_of(existing, c)
            if dup is not None:
                merged_c = dict(c)
                if ad.get("ad_text"):
                    merged_c.setdefault("description", ad["ad_text"])
                if dedupe.absorb(dup, merged_c):
                    updated += 1
                continue
            row = {k: v for k, v in c.items() if k != "source_id"}
            if ad.get("ad_text"):
                row["description"] = ad["ad_text"]
            row["id"] = hint
            row.setdefault("status", "new")
            row["added"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            row["last_verified"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            row.setdefault("closes", None)
            row.setdefault("score", 0)
            existing.append(row)
            by_hint[hint] = row
            added += 1
    return existing, added, updated, dropped, archived


# --- Main ---------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description="Multi-source job scraper")
    ap.add_argument("--source", choices=["linkedin", "ethicaljobs", "all"], default="all")
    ap.add_argument("--keywords", action="append", default=[])
    ap.add_argument("--track", default="A")
    ap.add_argument("--where", default="Melbourne VIC")
    ap.add_argument("--max-ads", type=int, default=15)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--expire", action="store_true", help="expire cache only")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

    if args.status:
        cache = load_cache()
        listings = json.loads(LISTINGS_FILE.read_text(encoding="utf-8")) if LISTINGS_FILE.exists() else []
        from collections import Counter
        src = Counter(str(l.get("id_hint", ""))[:5] for l in listings)
        print(f"cache: {len(cache.get('ads', {}))} entries")
        print(f"listings by source: {dict(src)}")
        return 0

    cache = load_cache()
    if args.expire:
        n = expire_cache(cache)
        save_cache(cache)
        print(f"expired {n} cache entries")
        return 0

    queries = [(args.track, kw) for kw in args.keywords] or DEFAULT_QUERIES
    candidates: list[dict] = []
    ads: dict[str, dict] = {}

    if args.source in ("linkedin", "all"):
        print("scraping LinkedIn (guest)...")
        c, a = scrape_linkedin(queries, args.where, cache, args.max_ads)
        candidates.extend(c)
        ads.update(a)
        print(f"  {len(c)} candidates")
    if args.source in ("ethicaljobs", "all"):
        print("scraping EthicalJobs...")
        c, a = scrape_ethicaljobs(queries, cache, args.max_ads)
        candidates.extend(c)
        ads.update(a)
        print(f"  {len(c)} candidates")

    if args.dry_run:
        print(f"dry-run: {len(candidates)} candidates, {len(ads)} ads fetched, nothing merged")
        save_cache(cache)
        return 0

    existing = json.loads(LISTINGS_FILE.read_text(encoding="utf-8")) if LISTINGS_FILE.exists() else []
    merged, added, updated, dropped, archived = merge_listings(existing, candidates, ads)
    tmp = LISTINGS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(LISTINGS_FILE)
    save_cache(cache)
    print(f"merged: +{added} new, {updated} updated, {dropped} dropped (pay floor), "
          f"{archived} archived (ad closed) ({len(merged)} total)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
