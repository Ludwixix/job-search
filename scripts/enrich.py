#!/usr/bin/env python3
"""Enrichment pass: guarantee every listing carries ALL required job-ad fields.

Every scraper should funnel new rows through here, and `refresh.py` calls
`enrich_all()` so nothing is left half-populated (historical bug: 213/289
listings had `track:null`, only 4 had a parsed `closes`, `source` empty on 243).

Fills (only when missing, unless force): source, ats_platform, near, track,
fit, relevance_score, priority_tier, ad_meta (from stored description),
closes (parsed -> ISO), semantic_match (scored against the real ad body),
resume_pdf/cover_letter_pdf, jd_word_count.

Stdlib only. No network unless --fetch-ads is passed.

CLI:
  python3 scripts/enrich.py                 # fill fields on data/listings.json
  python3 scripts/enrich.py --report        # coverage report only
  python3 scripts/enrich.py --fetch-ads      # also fetch missing ad bodies
  python3 scripts/enrich.py --ids L-a L-b    # limit to ids
  python3 scripts/enrich.py --dry-run
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import job_scout  # noqa: E402
import semantic_matcher as sm  # noqa: E402

try:
    import fetch_ads_backfill as fab  # noqa: E402
except Exception:  # pragma: no cover - optional
    fab = None

LISTINGS = ROOT / "data" / "listings.json"
MASTER = ROOT / "resumes" / "Sam_Ludwig_Master_Resume_LLM_Source_2026-12.md"

REQUIRED_FIELDS = (
    "id", "company", "role", "apply_url", "channel_type", "source", "track",
    "fit", "relevance_score", "location", "type", "pay", "near", "ats_platform",
    "description", "ad_meta", "semantic_match", "closes", "priority_tier",
    "last_verified",
)

_CHANNEL_TIER = {"direct": 1, "warm": 1, "recruiter": 1, "seek_direct": 2, "seek_search": 3}
_MONTHS = {m: i for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}


def _master_text() -> str:
    try:
        return MASTER.read_text(encoding="utf-8")
    except OSError:
        return ""


def _month(tok: str) -> int:
    tok = re.sub(r"[^a-z]", "", tok.lower())
    return _MONTHS.get(tok[:3], 0)


def parse_closes(text: str, *, ref: date | None = None) -> str | None:
    """Parse a human closing date into an ISO date string, or None."""
    if not text:
        return None
    t = re.sub(r"\s+", " ", str(text)).strip()
    ref = ref or date.today()
    m = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", t)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?\s+(20\d{2})\b", t)
    if m:
        mo = _month(m.group(2))
        if mo:
            try:
                return date(int(m.group(3)), mo, int(m.group(1))).isoformat()
            except ValueError:
                pass
    m = re.search(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d{2})\b", t)
    if m:
        mo = _month(m.group(1))
        if mo:
            try:
                return date(int(m.group(3)), mo, int(m.group(2))).isoformat()
            except ValueError:
                pass
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", t)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        if 1 <= mo <= 12 and 1 <= d <= 31:
            try:
                return date(y, mo, d).isoformat()
            except ValueError:
                pass
    m = re.search(r"\bin\s+(\d{1,2})\s+(day|week)s?\b", t, re.I)
    if m:
        n = int(m.group(1))
        return (ref + timedelta(days=n if m.group(2).lower() == "day" else n * 7)).isoformat()
    return None


def infer_source(l: dict) -> str:
    src = str(l.get("source") or "").strip()
    if src:
        return src
    hint = str(l.get("id_hint") or l.get("id") or "")
    ch = str(l.get("channel_type") or "")
    url = str(l.get("apply_url") or "").lower()
    if "seek.com" in url or hint.startswith("L-seek") or ch in ("seek_direct", "seek_search"):
        return "SEEK"
    if "linkedin.com" in url or hint.startswith("L-li") or ch == "linkedin_alert":
        return "LinkedIn"
    if "adzuna" in url or hint.startswith("L-az"):
        return "Adzuna"
    if "ethicaljobs" in url or hint.startswith("L-ej") or ch == "ethicaljobs":
        return "EthicalJobs"
    if "jora.com" in url or hint.startswith("L-jora"):
        return "Jora"
    if "greenhouse.io" in url or hint.startswith("L-gh"):
        return "Greenhouse"
    if "lever.co" in url or hint.startswith("L-lv"):
        return "Lever"
    if "careers.vic.gov.au" in url or hint.startswith("L-cvic"):
        return "Careers Vic"
    if hint.startswith("L-council"):
        return "Council Portal"
    if "indeed.com" in url:
        return "Indeed"
    return "Direct"


def _candidate(l: dict) -> dict:
    return {
        "apply_url": l.get("apply_url") or "",
        "company": l.get("company") or "",
        "role": l.get("role") or l.get("title") or "",
        "notes": l.get("notes") or "",
        "pay": l.get("pay") or "",
        "type": l.get("type") or "",
        "location": l.get("location") or "",
        "channel_type": l.get("channel_type") or "direct",
        "source": l.get("source") or "",
        "track_hint": "B" if str(l.get("track")) == "B" else "A",
    }


def _fit_from_score(score: float) -> int:
    if score >= 82:
        return 5
    if score >= 68:
        return 4
    if score >= 52:
        return 3
    return 2


def enrich_one(l: dict, *, master: str, fetch_ads: bool = False, force: bool = False) -> list[str]:
    """Fill missing required fields on one listing. Returns the list filled."""
    filled: list[str] = []
    l["source"] = infer_source(l)
    if not l.get("ats_platform"):
        l["ats_platform"] = job_scout.detect_ats_platform(str(l.get("apply_url") or ""), l["source"])
        filled.append("ats_platform")
    near_now = job_scout.is_near_location(str(l.get("location") or ""))
    if force or l.get("near") != near_now:
        l["near"] = near_now
    if fetch_ads and fab is not None and len(str(l.get("description") or "")) < 400:
        try:
            txt = fab.fetch_ad_for(l)
            if txt and len(txt) >= 400:
                l["description"] = txt
                filled.append("description")
        except Exception:
            pass
    desc = str(l.get("description") or "")
    if fab is not None and desc and (force or not l.get("ad_meta")):
        try:
            meta = fab.extract_ad_meta(desc, l)
            if meta:
                l["ad_meta"] = meta
                filled.append("ad_meta")
        except Exception:
            pass
    l["jd_word_count"] = len(desc.split()) if desc else 0
    if force or not l.get("closes"):
        meta = l.get("ad_meta") or {}
        iso = parse_closes(str(meta.get("closes_text") or "")) or (
            parse_closes(desc[:4000]) if desc else None)
        if iso:
            l["closes"] = iso
            filled.append("closes")
    ok, track, fit, rel = job_scout.classify_and_score_candidate(_candidate(l))
    if not l.get("track") or force:
        if ok:
            l["track"] = track
            filled.append("track")
        else:
            role = str(l.get("role") or "")
            notes = f"{role} {l.get('notes') or ''}"
            if job_scout.TRACK_B_ROLE_RE.search(role):
                l["track"] = "B"
                filled.append("track")
            elif job_scout.TRACK_A_ROLE_RE.search(notes):
                l["track"] = "A"
                filled.append("track")
    if ok and (force or l.get("relevance_score") is None):
        l["relevance_score"] = int(rel)
        filled.append("relevance_score")
    match = l.get("semantic_match")
    if desc and (force or not match):
        try:
            match = sm.score_listing_semantic(l, master or (l.get("notes") or ""))
            l["semantic_match"] = match
            filled.append("semantic_match")
        except Exception:
            match = l.get("semantic_match")
    sem_score = (match or {}).get("score")
    if l.get("fit") is None or force:
        if ok and isinstance(fit, int) and fit > 0:
            l["fit"] = fit
        elif isinstance(sem_score, (int, float)):
            l["fit"] = _fit_from_score(float(sem_score))
        filled.append("fit")
    if l.get("relevance_score") is None and isinstance(sem_score, (int, float)):
        l["relevance_score"] = int(sem_score)
        filled.append("relevance_score")
    if not l.get("priority_tier"):
        l["priority_tier"] = _CHANNEL_TIER.get(str(l.get("channel_type")), 2)
        filled.append("priority_tier")
    if l.get("track") and not l.get("resume_pdf"):
        try:
            res, cov = job_scout.pick_pdfs(l["track"], l.get("company") or "", l.get("role") or "",
                                           l.get("notes") or "", str(l.get("source") or ""), ROOT)
            l["resume_pdf"] = res
            if cov:
                l["cover_letter_pdf"] = l.get("cover_letter_pdf") or cov
            filled.append("resume_pdf")
        except Exception:
            pass
    return filled


def coverage(rows: list[dict]) -> dict:
    n = len(rows)
    out: dict = {"total": n}
    for f in REQUIRED_FIELDS:
        present = sum(1 for r in rows if isinstance(r, dict) and r.get(f) not in (None, "", [], {}))
        out[f] = {"present": present, "missing": n - present}
    return out


def _load(path: Path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows = raw.get("listings") if isinstance(raw, dict) else raw
    return raw, (rows or [])


def enrich_all(root: Path | None = None, *, fetch_ads: bool = False, limit: int = 0,
               dry_run: bool = False, force: bool = False,
               ids: list[str] | None = None) -> dict:
    base = (root or ROOT).resolve()
    path = base / "data" / "listings.json"
    raw, rows = _load(path)
    master = _master_text()
    want = set(ids) if ids else None
    touched = 0
    filled_counts: dict[str, int] = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        if want is not None and str(r.get("id")) not in want:
            continue
        if limit and touched >= limit:
            break
        filled = enrich_one(r, master=master, fetch_ads=fetch_ads, force=force)
        if filled:
            touched += 1
            for f in set(filled):
                filled_counts[f] = filled_counts.get(f, 0) + 1
    if touched and not dry_run:
        payload = raw if isinstance(raw, dict) else rows
        tmp = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                             prefix=".listings.", suffix=".tmp", delete=False) as f:
                tmp = f.name
                json.dump(payload, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            if tmp and os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise
    return {"ok": True, "total": len(rows), "touched": touched,
            "filled": filled_counts, "dry_run": dry_run, "coverage": coverage(rows)}


def main() -> int:
    ap = argparse.ArgumentParser(description="Enrich listings to guarantee all required fields")
    ap.add_argument("--report", action="store_true", help="coverage report only (no writes)")
    ap.add_argument("--fetch-ads", action="store_true", help="fetch ad body for rows missing a description")
    ap.add_argument("--ids", nargs="*", default=[], help="limit to these listing ids")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--force", action="store_true", help="recompute even if present")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--root", type=Path, default=None)
    args = ap.parse_args()

    if args.report:
        _, rows = _load((args.root or ROOT) / "data" / "listings.json")
        print(json.dumps(coverage(rows), indent=2))
        return 0

    res = enrich_all(args.root, fetch_ads=args.fetch_ads, limit=args.limit,
                     dry_run=args.dry_run, force=args.force, ids=args.ids or None)
    summary = {k: v for k, v in res.items() if k != "coverage"}
    print(json.dumps(summary, indent=2))
    miss = {k: res["coverage"][k]["missing"] for k in
            ("track", "fit", "closes", "ad_meta", "semantic_match", "source")}
    print("missing_after: " + json.dumps(miss))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())