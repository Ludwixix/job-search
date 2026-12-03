#!/usr/bin/env python3
"""Adzuna API scraper — sanctioned aggregate source for AU jobs.

Adzuna aggregates postings from many boards (including jobs that also appear
on Indeed/Glassdoor/Jora), and offers a free official API. This is the
legitimate replacement for scraping bot-blocked aggregators: we use the API
they provide, with credentials Sam registers at https://developer.adzuna.com.

Credentials (either order of precedence):
  1. env ADZUNA_APP_ID / ADZUNA_APP_KEY
  2. data/.adzuna_key  (file with "app_id:app_key" on one line)

Freshness + cache semantics match multi_scraper.py: only ads posted within
7 days are ingested, results are cached (re-fetched at most daily), and
listings merge idempotently into data/listings.json.

Usage:
  python3 scripts/adzuna_scraper.py                    # default queries
  python3 scripts/adzuna_scraper.py --keywords "IT support" --max-ads 20
  python3 scripts/adzuna_scraper.py --status
"""
from __future__ import annotations

import argparse
import json
import os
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

LISTINGS_FILE = ROOT / "data" / "listings.json"
CACHE_FILE = ROOT / "data" / "ad_cache.json"
KEY_FILE = ROOT / "data" / ".adzuna_key"
PREFS_FILE = ROOT / "memory" / "user_preferences.json"

API_BASE = "https://api.adzuna.com/v1/api/jobs/au/search"
MAX_AGE_DAYS = 7
REQUEST_GAP_S = 1.0
RECHECK_HOURS = 20
DEFAULT_TTL_DAYS = 10

DEFAULT_QUERIES = ["IT support", "system engineer", "SharePoint",
                   "cabling technician", "warehouse"]


def load_credentials() -> tuple[str, str]:
    app_id = os.environ.get("ADZUNA_APP_ID", "").strip()
    app_key = os.environ.get("ADZUNA_APP_KEY", "").strip()
    if app_id and app_key:
        return app_id, app_key
    if KEY_FILE.exists():
        raw = KEY_FILE.read_text(encoding="utf-8").strip()
        if ":" in raw:
            a, b = raw.split(":", 1)
            return a.strip(), b.strip()
    return "", ""


def load_cache() -> dict:
    if CACHE_FILE.exists():
        try:
            return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"ads": {}, "meta": {"version": 2}}


def save_cache(cache: dict) -> None:
    cache.setdefault("meta", {})["updated"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tmp = CACHE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CACHE_FILE)


def cache_get_fresh(cache: dict, key: str) -> dict | None:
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


def search_adzuna(app_id: str, app_key: str, keywords: str, *,
                  where: str = "melbourne", page: int = 1,
                  max_days_old: int = MAX_AGE_DAYS) -> dict:
    params = urllib.parse.urlencode({
        "app_id": app_id, "app_key": app_key,
        "what": keywords, "where": where,
        "max_days_old": str(max_days_old),   # API-side freshness filter
        "results_per_page": "25",
        "content-type": "application/json",
    })
    url = f"{API_BASE}/{page}?{params}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _strip_html(html: str) -> str:
    html = re.sub(r"<[^>]+>", " ", html or "")
    for ent, ch in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"),
                    ("&gt;", ">"), ("&#39;", "'"), ("&quot;", '"')):
        html = html.replace(ent, ch)
    return re.sub(r"\s+", " ", html).strip()


def scrape(app_id: str, app_key: str, queries: list[str], cache: dict,
           *, where: str, max_ads: int) -> tuple[list[dict], dict]:
    """Returns (candidates, ads). API filters freshness; we cache + merge."""
    candidates: list[dict] = []
    ads: dict[str, dict] = {}
    seen: set[str] = set()
    now = datetime.now(timezone.utc)
    for kw in queries:
        try:
            data = search_adzuna(app_id, app_key, kw, where=where)
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                print("  adzuna: invalid credentials (401) - check ADZUNA_APP_ID/KEY",
                      file=sys.stderr)
                return candidates, ads
            if exc.code == 429:
                print("  adzuna: rate limited (429) - stopping this run",
                      file=sys.stderr)
                return candidates, ads
            print(f"  adzuna '{kw}': HTTP {exc.code}", file=sys.stderr)
            continue
        except Exception as exc:  # noqa: BLE001
            print(f"  adzuna '{kw}': {exc}", file=sys.stderr)
            continue
        for j in data.get("results") or []:
            jid = str(j.get("id") or "").strip()
            if not jid or jid in seen:
                continue
            seen.add(jid)
            key = f"adzuna:{jid}"
            cached = cache_get_fresh(cache, key)
            if cached:
                ad_text = cached.get("ad_text", "")
            else:
                ad_text = _strip_html(j.get("description") or "")
                if len(ad_text) > 200:
                    cache_put(cache, key, {"ad_text": ad_text})
            # Freshness: API max_days_old filters, but double-check created date.
            created = str(j.get("created") or "")[:10]
            try:
                age = (now - datetime.fromisoformat(
                    str(j.get("created"))).replace(tzinfo=timezone.utc)).days
            except (ValueError, TypeError):
                age = None
            if age is not None and age > MAX_AGE_DAYS:
                continue
            if len(candidates) >= max_ads:
                break
            ads[jid] = {"ad_text": ad_text, "live": True, "error": ""}
            loc_bits = []
            loc = j.get("location")
            if isinstance(loc, dict):
                # Adzuna returns {area: [Australia, Victoria, Melbourne...], __CLASS__: ...}
                area = loc.get("area") or []
                loc_bits = [str(a) for a in area if a]
            elif loc:
                loc_bits = [str(loc)]
            company_obj = j.get("company")
            company = (str(company_obj.get("display_name") or "").strip()
                       if isinstance(company_obj, dict) else str(company_obj or "").strip())
            candidates.append({
                "id_hint": f"L-az-{jid}", "source_id": jid, "track_hint": "A",
                "company": company,
                "role": str(j.get("title") or "").strip(),
                "pay": "", "type": "",
                "location": ", ".join(loc_bits[-2:]) or where,  # keep State/City, drop country
                "apply_url": str(j.get("redirect_url") or ""),
                "apply_label": "Apply via Adzuna",
                "channel_type": "adzuna",
                "posted": created or None,
                "notes": ad_text[:220],
            })
        if len(candidates) >= max_ads:
            break
        time.sleep(REQUEST_GAP_S)
    return candidates, ads


def merge_listings(existing: list[dict], candidates: list[dict],
                   ads: dict[str, dict]) -> tuple[list[dict], int, int]:
    by_hint = {str(l.get("id_hint")): l for l in existing}
    added = updated = 0
    for c in candidates:
        hint = c["id_hint"]
        ad = ads.get(c["source_id"], {})
        if hint in by_hint:
            row = by_hint[hint]
            if ad.get("ad_text") and not row.get("description"):
                row["description"] = ad["ad_text"]
                updated += 1
            for k in ("pay", "type", "location", "posted", "notes"):
                if c.get(k):
                    row[k] = c[k]
            row["last_verified"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        else:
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
    return existing, added, updated


def main() -> int:
    ap = argparse.ArgumentParser(description="Adzuna API scraper (sanctioned source)")
    ap.add_argument("--keywords", action="append", default=[])
    ap.add_argument("--where", default="melbourne")
    ap.add_argument("--max-ads", type=int, default=20)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

    app_id, app_key = load_credentials()
    if args.status:
        cache = load_cache()
        az = [k for k in cache.get("ads", {}) if k.startswith("adzuna:")]
        print(f"adzuna cache entries: {len(az)} | credentials: "
              f"{'configured' if app_id and app_key else 'MISSING (register at developer.adzuna.com, set ADZUNA_APP_ID/KEY or data/.adzuna_key as app_id:app_key)'}")
        return 0 if app_id and app_key else 1

    if not (app_id and app_key):
        print("Adzuna credentials missing. Register free at "
              "https://developer.adzuna.com, then either:\n"
              "  export ADZUNA_APP_ID=... ADZUNA_APP_KEY=...\n"
              "  or write 'app_id:app_key' to data/.adzuna_key", file=sys.stderr)
        return 1

    queries = args.keywords or DEFAULT_QUERIES
    cache = load_cache()
    candidates, ads = scrape(app_id, app_key, queries, cache,
                             where=args.where, max_ads=args.max_ads)
    print(f"adzuna candidates: {len(candidates)}")
    if args.dry_run:
        save_cache(cache)
        print("dry-run: nothing merged")
        return 0

    existing = json.loads(LISTINGS_FILE.read_text(encoding="utf-8")) if LISTINGS_FILE.exists() else []
    merged, added, updated = merge_listings(existing, candidates, ads)
    tmp = LISTINGS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(LISTINGS_FILE)
    save_cache(cache)
    print(f"merged: +{added} new, {updated} updated ({len(merged)} total)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
