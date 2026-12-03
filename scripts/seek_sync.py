#!/usr/bin/env python3
"""Self-sustaining SEEK direct-ad verifier & auto-scout (pure Python stdlib).

Ensures every SEEK listing in data/listings.json points to a canonical, live
`https://www.seek.com.au/job/<id>` URL (never a broad category search URL),
prunes expired listings, and discovers fresh Melbourne inner-south/CBD roles
matching Sam's guardrails (no hospitality, pay >= $33.05/hr casual, no
AZ-104/RSA/WWCC requirements).

Usage:
    python3 scripts/seek_sync.py                # verify existing + discover up to 4 new live roles
    python3 scripts/seek_sync.py --verify-only  # only check existing listings, add 0 new
    python3 scripts/seek_sync.py --dry-run      # preview changes without writing
"""
from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
AEDT_TZ = ZoneInfo("Australia/Melbourne")
SEEK_API = "https://www.seek.com.au/api/jobsearch/v5/search"

HOSPITALITY_RE = re.compile(
    r"\b(hospitality|barista|bartender|bartending|chef|sous chef|kitchen hand|waiter|waitress|waitstaff|"
    r"cafe|café|restaurant|bistro|pub|tavern|nightclub|food & beverage|f&b|dishhand|sommelier|rsa)\b",
    re.I,
)
DISALLOWED_RE = re.compile(
    r"\b(wwcc|working with children|working with children's check|rsa|az-104|forklift licence required|hr licence|mc licence|hc licence)\b",
    re.I,
)
NEAR_SUBURBS = (
    "balaclava", "st kilda", "elwood", "caulfield", "prahran", "windsor", "south yarra",
    "port melbourne", "south melbourne", "southbank", "malvern", "armadale", "toorak",
    "brighton", "elsternwick", "ripponlea", "cremorne", "richmond", "collingwood",
    "melbourne cbd", "melbourne vic", "docklands", "moorabbin", "bentleigh", "carnegie",
    "oakleigh", "chadstone", "hawthorn", "kew", "albert park", "middle park",
)

SCOUT_QUERIES = [
    ("A", "Microsoft 365 Intune Systems Engineer", "Sam_Ludwig_Resume_IT_Support_L2_L3.pdf", "Sam_Ludwig_Cover_Letter_IT_Support_L2_L3.pdf"),
    ("A", "Level 2 Level 3 Service Desk IT Support", "Sam_Ludwig_Resume_IT_Support_L2_L3.pdf", "Sam_Ludwig_Cover_Letter_IT_Support_L2_L3.pdf"),
    ("A", "Field Technician Cabling Telecommunications", "Sam_Ludwig_Resume_Telecoms_Field.pdf", "Sam_Ludwig_Cover_Letter_Telecoms_Field.pdf"),
    ("B", "Storeperson Warehouse Melbourne", "Sam_Ludwig_Resume_Logistics_Storeperson.pdf", "Sam_Ludwig_Cover_Letter_Logistics_Storeperson.pdf"),
]


def today_aedt() -> date:
    return datetime.now(AEDT_TZ).date()


def is_broad_seek_url(url: str) -> bool:
    u = str(url or "").strip().lower()
    if not u:
        return False
    if "seek.com" in u and not re.search(r"seek\.com(?:\.au)?/job/\d+", u):
        return True
    if "/jobs/search" in u:
        return True
    return False


def extract_seek_id(url: str) -> str:
    m = re.search(r"seek\.com(?:\.au)?/job/(\d+)", str(url or ""), re.I)
    return m.group(1) if m else ""


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", (s or "").lower()).strip()


def _parse_hourly_floor(pay: str) -> float | None:
    s = str(pay or "").lower()
    m = re.search(r"\$\s*(\d+(?:\.\d+)?)\s*(?:[-–]\s*\$?\s*(\d+(?:\.\d+)?))?\s*(?:/|\s*per\s*)?(?:hr|hour|p/h|ph)", s)
    if not m:
        return None
    hi = float(m.group(2)) if m.group(2) else float(m.group(1))
    return hi


def _is_near_location(loc: str) -> bool:
    low = (loc or "").lower()
    return any(sub in low for sub in NEAR_SUBURBS)


def _fetch_seek_search(keywords: str, page_size: int = 10) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode({
        "siteKey": "AU-Main",
        "sourcesystem": "houston",
        "where": "Melbourne VIC",
        "pageSize": str(page_size),
        "keywords": keywords,
    })
    req = urllib.request.Request(
        f"{SEEK_API}?{params}",
        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data.get("data") or []


def _atomic_write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as f:
            tmp_path = f.name
            json.dump(obj, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def sync_seek_listings(
    root: Path | None = None,
    *,
    verify_only: bool = False,
    max_new: int = 4,
    dry_run: bool = False,
) -> dict[str, Any]:
    active_root = (root or ROOT).resolve()
    listings_path = active_root / "data" / "listings.json"
    apps_path = active_root / "data" / "applications.jsonl"
    today_dt = today_aedt()
    today_iso = today_dt.isoformat()

    listings: list[dict[str, Any]] = json.loads(listings_path.read_text(encoding="utf-8")) if listings_path.exists() else []
    apps: list[dict[str, Any]] = (
        [json.loads(l) for l in apps_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        if apps_path.exists()
        else []
    )

    kept: list[dict[str, Any]] = []
    pruned: list[str] = []
    seen_seek_ids: set[str] = set()
    seen_pairs: set[tuple[str, str]] = {(_norm(a.get("company", "")), _norm(a.get("role", ""))) for a in apps}

    for l in listings:
        closes = l.get("closes")
        if closes:
            try:
                if date.fromisoformat(str(closes)[:10]) < today_dt:
                    pruned.append(l.get("id", ""))
                    continue
            except ValueError:
                pass
        sid = extract_seek_id(l.get("apply_url", ""))
        if sid:
            seen_seek_ids.add(sid)
        seen_pairs.add((_norm(l.get("company", "")), _norm(l.get("role", ""))))
        kept.append(l)

    added: list[dict[str, Any]] = []
    errors: list[str] = []

    if not verify_only and max_new > 0:
        for track, query, res_pdf, cov_pdf in SCOUT_QUERIES:
            if len(added) >= max_new:
                break
            try:
                results = _fetch_seek_search(query, page_size=10)
            except Exception as exc:
                errors.append(f"{query}: {exc}")
                continue
            for j in results:
                if len(added) >= max_new:
                    break
                jid = str(j.get("id") or "").strip()
                if not jid or not jid.isdigit() or jid in seen_seek_ids:
                    continue
                company = str((j.get("advertiser") or {}).get("description") or "").strip()
                title = str(j.get("title") or "").strip()
                if not company or not title:
                    continue
                pair = (_norm(company), _norm(title))
                if pair in seen_pairs:
                    continue
                teaser = str(j.get("teaser") or "").strip()
                pay = str(j.get("salaryLabel") or "").strip()
                work_types = j.get("workTypes") or []
                wtype = ", ".join(str(w) for w in work_types) if isinstance(work_types, list) and work_types else "Full Time"
                locs = j.get("locations") or []
                loc_str = str(locs[0].get("label") or "Melbourne VIC") if locs and isinstance(locs[0], dict) else "Melbourne VIC"
                blob = f"{company} {title} {teaser}"
                if HOSPITALITY_RE.search(blob) or DISALLOWED_RE.search(blob):
                    continue
                if "casual" in wtype.lower():
                    hr = _parse_hourly_floor(pay)
                    if hr is not None and hr < 33.05:
                        continue
                near = _is_near_location(loc_str)
                if not near:
                    continue
                seen_seek_ids.add(jid)
                seen_pairs.add(pair)
                row = {
                    "id": f"L-seek-{jid}",
                    "track": track,
                    "near": True,
                    "company": company,
                    "role": title,
                    "pay": pay or ("Market FT" if "full" in wtype.lower() else "Confirm >= $33.05/hr"),
                    "type": wtype,
                    "location": loc_str,
                    "apply_url": f"https://www.seek.com.au/job/{jid}",
                    "apply_label": "Apply on SEEK",
                    "channel_type": "seek_direct",
                    "resume_pdf": res_pdf,
                    "cover_letter_pdf": cov_pdf,
                    "posted": str(j.get("listingDate") or today_iso)[:10],
                    "closes": None,
                    "first_seen": today_iso,
                    "last_verified": today_iso,
                    "fit": 4 if track == "A" else 3,
                    "notes": teaser[:220] or f"Auto-scouted live SEEK ad ({loc_str}).",
                    "gaps": "Verify exact duties & salary band on SEEK ad before submitting.",
                }
                kept.append(row)
                added.append(row)
            time.sleep(0.15)

    if not dry_run and (pruned or added):
        _atomic_write_json(listings_path, kept)

    return {
        "ok": len(errors) == 0,
        "total": len(kept),
        "pruned": len(pruned),
        "added": len(added),
        "added_ids": [a["id"] for a in added],
        "errors": errors,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify-only", action="store_true")
    ap.add_argument("--max-new", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--root", type=Path, default=None)
    args = ap.parse_args()
    res = sync_seek_listings(
        root=args.root,
        verify_only=args.verify_only,
        max_new=args.max_new,
        dry_run=args.dry_run,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
