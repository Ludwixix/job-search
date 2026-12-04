#!/usr/bin/env python3
"""Re-verify stale listings and archive only the ones that are provably gone.

Scrapers archive on evidence when they fetch an ad (404/410/closed page). Listings
that were never re-fetched just age out via the dashboard's 14-day rule, which
hides live jobs and keeps dead ones. This script closes that gap:

  - pick active listings whose `last_verified` is older than N days
  - fetch the public apply URL (polite pacing, bounded count)
  - 404/410 or a "no longer available" page -> archive with a reason
  - 200 with content -> bump `last_verified`
  - anything else (403, 429, timeout, bot wall) -> leave untouched

Never guesses, never bypasses a block: a refusal is simply "unknown".
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LISTINGS_FILE = ROOT / "data" / "listings.json"
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")
CLOSED_MARKERS = (
    "no longer available",
    "this job has been filled",
    "position has been filled",
    "ad has expired",
    "job expired",
    "this job is no longer",
)
REQUEST_GAP_S = 2.0
DEFAULT_DAYS = 10
DEFAULT_LIMIT = 25


def classify_response(status: int | None, body: str = "") -> str:
    """Return 'live', 'closed' or 'unknown' — never a guess."""
    if status in (404, 410):
        return "closed"
    if status is None:
        return "unknown"
    if status != 200:
        return "unknown"  # 403/429/5xx: blocked or transient, not evidence
    lowered = (body or "").lower()
    if any(marker in lowered for marker in CLOSED_MARKERS):
        return "closed"
    if len(lowered.strip()) < 200:
        return "unknown"  # JS shell or empty page: not proof of closure
    return "live"


def stale_candidates(listings: list[dict], *, days: int, today: date | None = None) -> list[dict]:
    """Active listings with a URL whose last_verified is older than `days`."""
    ref = today or date.today()
    cutoff = ref - timedelta(days=days)
    out: list[dict] = []
    for l in listings:
        if str(l.get("status") or "new") in ("archived", "closed"):
            continue
        if not l.get("apply_url"):
            continue
        raw = str(l.get("last_verified") or l.get("posted") or "")[:10]
        try:
            seen = date.fromisoformat(raw)
        except ValueError:
            continue
        if seen <= cutoff:
            out.append(l)
    return out


def _fetch(url: str, timeout: int = 12) -> tuple[int | None, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(200_000).decode("utf-8", "ignore")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except Exception:  # noqa: BLE001 - timeout/DNS/TLS all mean "unknown"
        return None, ""


def verify(
    listings: list[dict],
    *,
    days: int = DEFAULT_DAYS,
    limit: int = DEFAULT_LIMIT,
    fetch=_fetch,
    sleep=time.sleep,
    today: date | None = None,
) -> dict:
    candidates = stale_candidates(listings, days=days, today=today)[:limit]
    closed = live = unknown = 0
    stamp = (today or date.today()).isoformat()
    for row in candidates:
        status, body = fetch(str(row.get("apply_url") or ""))
        verdict = classify_response(status, body)
        if verdict == "closed":
            row["status"] = "archived"
            row["archived_reason"] = f"ad closed (verified {stamp})"
            row["last_verified"] = stamp
            closed += 1
        elif verdict == "live":
            row["last_verified"] = stamp
            live += 1
        else:
            unknown += 1
        sleep(REQUEST_GAP_S)
    return {"checked": len(candidates), "closed": closed, "live": live, "unknown": unknown}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify stale listings and archive closed ads")
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS, help="stale after N days (default 10)")
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="max URLs per run (default 25)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args(argv)

    listings = json.loads(LISTINGS_FILE.read_text(encoding="utf-8")) if LISTINGS_FILE.exists() else []
    if args.status:
        cands = stale_candidates(listings, days=args.days)
        print(f"listings: {len(listings)} total, {len(cands)} stale (>= {args.days}d unverified)")
        return 0

    summary = verify(listings, days=args.days, limit=args.limit)
    print(f"checked {summary['checked']}: {summary['closed']} closed, "
          f"{summary['live']} live, {summary['unknown']} unknown")
    if args.dry_run:
        return 0
    if summary["closed"] or summary["live"]:
        tmp = LISTINGS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(listings, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(LISTINGS_FILE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
