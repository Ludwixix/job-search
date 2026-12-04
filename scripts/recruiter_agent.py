#!/usr/bin/env python3
"""Recruiter Reviewer Agent - independent LLM gate on generated documents.

A second agent persona that inspects every bespoke resume + cover letter the
way a skeptical Australian recruiter would, and issues an approval verdict
BEFORE the document is marked "ready" in data/bespoke_docs.json.

Design:
  - Reads the SAME source of truth the writer used
    (resumes/Sam_Ludwig_Master_Resume_LLM_Source_2026-12.md) plus
    profile/fact_inventory.json, so it can catch fabrications the writer
    introduced.
  - Runs its own LLM pass (OpenRouter, cheapest capable model) with a
    recruiter persona that is deliberately adversarial: it is told to find
    reasons to REJECT, not to rubber-stamp.
  - Combines the LLM verdict with the deterministic checks from
    bespoke_docs.validate() (banned certs, slop, unverified percentages...).
  - Writes verdicts to data/recruiter_reviews.json (keyed by listing id) and
    appends a human-readable review to resumes/bespoke/<id>/review.md.

Verdict model: {"verdict": "approved"|"rejected", "score": 0-100,
                "blockers": [...], "warnings": [...], "notes": "..."}

Usage:
  python3 scripts/recruiter_agent.py --listing <id>          # review one
  python3 scripts/recruiter_agent.py --all-pending           # review all awaiting approval
  python3 scripts/recruiter_agent.py --file resume.md --jd "text..."   # ad-hoc
  python3 scripts/recruiter_agent.py --status
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import bespoke_docs as bd  # noqa: E402  (shared constants + validate())

STATE_FILE = ROOT / "data" / "bespoke_docs.json"
REVIEWS_FILE = ROOT / "data" / "recruiter_reviews.json"
BESPOKE_DIR = ROOT / "resumes" / "bespoke"

APPROVAL_THRESHOLD = 70  # score below this is an automatic reject
MAX_BLOCKERS = 0          # any blocker rejects


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load_reviews() -> dict:
    if REVIEWS_FILE.exists():
        try:
            return json.loads(REVIEWS_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def save_reviews(reviews: dict) -> None:
    REVIEWS_FILE.write_text(json.dumps(reviews, indent=2, ensure_ascii=False),
                            encoding="utf-8")


# --- The recruiter persona ---------------------------------------------------
RECRUITER_SYSTEM = """You are a skeptical Australian technical recruiter with 15
years of experience screening IT infrastructure and trades applications. You
review a candidate's tailored resume and cover letter against a specific job
advertisement. Your job is to find reasons to REJECT, not to rubber-stamp.

You are given the candidate's verified master profile. Anything in the resume
or cover letter that contradicts it, adds to it, or cannot be traced back to
it is FABRICATION - an automatic rejection.

Check, in order:
1. FABRICATION: any employer, date, title, certification, metric, licence or
   claim not present in the verified profile. Also check the reverse: dates
   that contradict the profile's timeline rules (umbrella vs discrete).
2. KNOCKOUTS: does the resume honestly satisfy the ad's mandatory gates
   (licences, tickets, work rights)? Missing mandatory gates = reject unless
   the profile shows an honest pathway.
3. FIT: does the top third of page one answer the ad's actual need? Is the
   exact job title mirrored? Are the ad's key terms present in real context
   (not stuffed)?
4. QUALITY: AI-slop phrasing, generic claims, keyword stuffing, weak bullets
   without outcomes, cover letter that restates the resume or opens with
   "I am writing to".
5. PROCESS LEAKS: any hint the document was generated or tailored for this ad
   ("tailored", "customised", "role match", "ATS") - instant reject.
6. METRIC ATTRIBUTION: every number in the profile belongs to ONE employer.
   A metric moved onto a different employer (e.g. 87% or 100+ hours/month
   under Australia Post) is fabrication - reject. Australia Post, NBN and
   PolaAir have NO numeric metrics at all; any number under those roles is
   invented.
7. GAP HONESTY: May 2026 - Present is a career transition. The resume MUST
   contain a role entry labelled "Career Transition & Technical
   Consolidation" (or "Availability & Transition Period"); concealing the gap
   is a rejection. A cover letter or resume claiming consulting, freelancing,
   contracting, self-employment, volunteering or study during that period is
   fabricated - reject.
8. DATE FORMAT: role dates must be year-only ("2021 - 2026"). Month-year
   ranges ("Dec 2021 - May 2026") breach the candidate's own rules - flag
   them as a blocker.

ALLOWED FORMS - these are NOT fabrications and must NOT be blockers:
- TARGETED HEADLINE TITLE: a bold headline directly under the name that mirrors
  the job ad's title (e.g. "M365 Infrastructure Engineer") is the candidate
  positioning for the target role, NOT a claimed held job title. Only flag an
  invented title if it appears in the EMPLOYMENT HISTORY with dates.
- PLAIN URLS: "linkedin.com/in/sam-ludwig | github.com/Ludwixix" is plain text.
  Only "[text](url)" markdown syntax is a formatting blocker; plain URLs are fine.
- YEAR-ONLY END DATES: "2021 - 2026" means the role ran into 2026 and ended at
  the May 2026 career-transition start. Do NOT read "2026" as December 2026 and
  do NOT flag it as employed-through-current-date.
- HELD CREDENTIALS: anything in the "AUTHORITATIVE ... HELD" list is genuine.
  Its section placement (e.g. under Licences vs Certifications) is NOT a
  fabrication - never flag a held credential listed in that block.

Return ONLY a JSON object:
{"verdict": "approved" | "rejected",
 "score": <0-100 overall submission strength>,
 "blockers": ["..."],   // empty list required for approval
 "warnings": ["..."],   // fix-worthy but not disqualifying
 "notes": "<2-3 sentence recruiter's read, plain language>"}"""


_REVIEW_TAIL = """

Review it as a recruiter would in a real screening pass. Return the JSON object only."""


def _review_prompt(listing: dict, profile: str, resume_md: str,
                   cover_md: str) -> str:
    jd = (listing.get("description") or listing.get("summary") or "")[:9000]
    certs = list(bd._FACTS.get("certifications_held") or [])
    licences = list(bd._FACTS.get("licences_held") or [])
    held_line = ", ".join([*certs, *licences]) if (certs or licences) else "(see profile)"
    return f"""JOB TITLE: {listing.get('role') or listing.get('title') or ''}
COMPANY: {listing.get('company') or ''}
LOCATION: {listing.get('location') or ''}

JOB ADVERTISEMENT:
{jd}

CANDIDATE'S VERIFIED FACT SHEET (ground truth - the ONLY allowed facts):
{profile[:25000]}

AUTHORITATIVE CREDENTIALS HELD (these ARE genuine - never flag as fabrications):
{held_line}

CANDIDATE'S TAILORED RESUME UNDER REVIEW:
{resume_md[:12000]}

CANDIDATE'S COVER LETTER UNDER REVIEW:
{cover_md[:6000]}""" + _REVIEW_TAIL


def _held_tokens() -> set[str]:
    toks: set[str] = set()
    for src in (bd._FACTS.get("certifications_held") or [],
                bd._FACTS.get("licences_held") or []):
        for c in src:
            toks.update(re.findall(r"[a-z0-9][a-z0-9+#./-]{1,}", str(c).lower()))
    toks.update({"acma", "cabler", "white", "cpccwhs101", "driver", "licence",
                 "vehicle", "az-900", "az-104", "itil", "csm", "27001"})
    return toks


def _drop_false_positive_blockers(blockers: list[str], *, listing: dict,
                                  resume_md: str, cover_md: str) -> tuple[list[str], list[str]]:
    """Remove blockers that are known reviewer false positives (see observed
    production misfires): plain URLs flagged as markdown, an ad-derived
    headline title flagged as a held title, a year-only end date read as
    December, and a held credential flagged as fabrication."""
    text = f"{resume_md}\n{cover_md}"
    has_md_link = bool(re.search(r"\[[^\]]+\]\([^)]+\)", text))
    role = (listing.get("role") or listing.get("title") or "").strip().lower()
    year_only = bool(re.search(r"\b20\d{2}\s*[-\u2013]\s*20\d{2}\b", resume_md))
    gap = bool(re.search(r"career\s+transition|availability\s*(?:&|and)\s*transition", resume_md, re.I))
    held_cues = ("acma", "cabler", "white card", "cpccwhs101", "az-900", "az-104",
                 "itil", "csm", "iso 27001", "driver", "vehicle", "licence", "license")
    kept, dropped = [], []
    for b in blockers:
        bl = b.lower()
        false = False
        if (("markdown link" in bl) or ("raw markdown" in bl) or ("[text](url)" in bl)) and not has_md_link:
            false = True
        elif role and role in bl and any(k in bl for k in
                ("invented job title", "never held", "claimed job title", "job title")):
            false = True
        elif year_only and gap and "2026" in bl and any(k in bl for k in
                ("december 2026", "through dec", "through december", "current date",
                 "extends into", "continuing employment")):
            false = True
        elif any(k in bl for k in ("fabrication", "not held", "not verified", "unverified")) \
                and any(t in bl for t in held_cues):
            false = True
        if false:
            dropped.append(b)
        else:
            kept.append(b)
    return kept, dropped


def review_docs(listing: dict, resume_md: str, cover_md: str,
                model_id: str | None = None, api_key: str = "") -> dict:
    """Run the recruiter LLM pass + deterministic checks. Returns verdict dict."""
    import openrouter_client as orc

    profile = bd.fact_sheet()

    # Deterministic layer first - it is free and catches hard failures.
    det_problems = bd.validate({
        "resume_markdown": resume_md,
        "cover_letter_markdown": cover_md,
    }, listing=listing)
    alignment = bd.analyze_alignment({
        "resume_markdown": resume_md,
        "cover_letter_markdown": cover_md,
    }, listing=listing)

    # LLM recruiter pass.
    result = orc.chat(
        [{"role": "system", "content": RECRUITER_SYSTEM},
         {"role": "user", "content": _review_prompt(listing, profile, resume_md, cover_md)}],
        model=model_id, task="recruiter_review", json_mode=True, max_tokens=2500,
        temperature=0.2, reasoning_effort="low", key=api_key,
    )
    text = result["text"]
    try:
        verdict = json.loads(text)
    except json.JSONDecodeError:
        import re
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise bd.BespokeError("recruiter model did not return JSON")
        verdict = json.loads(m.group(0))

    blockers = list(verdict.get("blockers") or [])
    warnings = list(verdict.get("warnings") or [])
    for p in det_problems:
        blockers.append(f"deterministic check: {p}")

    # Drop known reviewer false positives (held creds, ad-derived headline
    # title, plain URLs, year-only end dates). Deterministic blockers are not
    # affected unless they match these exact false-positive signatures.
    blockers, dropped_fp = _drop_false_positive_blockers(
        blockers, listing=listing, resume_md=resume_md, cover_md=cover_md
    )
    for d in dropped_fp:
        warnings.append(f"ignored false-positive: {d}")

    score = verdict.get("score")
    try:
        score = int(score)
    except (TypeError, ValueError):
        score = 0
    if score < APPROVAL_THRESHOLD and not any(
            "score below threshold" in b for b in blockers):
        blockers.append(f"score below threshold: {score} < {APPROVAL_THRESHOLD}")

    approved = (not blockers) and (len(warnings) <= MAX_BLOCKERS + 3)
    verdict.update({
        "verdict": "approved" if approved else "rejected",
        "score": score,
        "blockers": blockers,
        "warnings": warnings,
        "deterministic_problems": det_problems,
        "false_positives": dropped_fp,
        "alignment": {
            "jd_score": (alignment.get("jd_match") or {}).get("overall_score"),
            "quantified_pct": ((alignment.get("ats_audit") or {}).get("metrics") or {}).get("quantified_pct"),
            "company_in_cover": alignment.get("company_in_cover"),
        },
        "model": result.get("model", ""),
        "reviewed": _now(),
    })
    return verdict


def _write_review_file(listing_id: str, verdict: dict) -> None:
    out = BESPOKE_DIR / str(listing_id) / "review.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# Recruiter Review - {listing_id}",
        f"- Reviewed: {verdict.get('reviewed', '')}",
        f"- Verdict: **{verdict.get('verdict', '').upper()}**",
        f"- Score: {verdict.get('score', 0)}/100",
        f"- Model: {verdict.get('model', '')}",
        "",
        "## Blockers",
        *(f"- {b}" for b in (verdict.get("blockers") or ["(none)"])),
        "",
        "## Warnings",
        *(f"- {w}" for w in (verdict.get("warnings") or ["(none)"])),
        "",
        "## Notes",
        verdict.get("notes", ""),
        "",
    ]
    out.write_text("\n".join(lines), encoding="utf-8")


def review_listing(listing_id: str) -> dict:
    """Review the generated docs for a listing and gate its 'ready' status."""
    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
    entry = state.get(str(listing_id))
    # 'validated' = deterministic checks passed but recruiter not yet run
    # (e.g. the recruiter pass was skipped by an outage). Reviewing it is
    # exactly the recovery path - don't refuse.
    if not entry or entry.get("status") not in ("ready", "pending_approval", "validated"):
        raise bd.BespokeError(f"listing {listing_id} has no generated docs to review")

    doc_dir = BESPOKE_DIR / str(listing_id)
    resume_path = doc_dir / "resume.md"
    cover_path = doc_dir / "cover_letter.md"
    if not resume_path.exists():
        raise bd.BespokeError(f"missing {resume_path}")
    cover_md = cover_path.read_text(encoding="utf-8") if cover_path.exists() else ""
    resume_md = resume_path.read_text(encoding="utf-8")

    listing = bd.find_listing(listing_id)
    verdict = review_docs(listing, resume_md, cover_md)

    reviews = load_reviews()
    reviews[str(listing_id)] = {
        "listing_id": str(listing_id),
        "company": entry.get("company", ""),
        "role": entry.get("role", ""),
        **verdict,
    }
    save_reviews(reviews)
    _write_review_file(listing_id, verdict)

    # Gate: only an approved verdict leaves the status as "ready". A rejection
    # demotes the entry so the UI shows it is NOT submission-ready.
    if verdict["verdict"] == "approved":
        entry["status"] = "ready"
        entry["recruiter_verdict"] = "approved"
        entry["recruiter_score"] = verdict["score"]
    else:
        entry["status"] = "pending_approval"
        entry["recruiter_verdict"] = "rejected"
        entry["recruiter_score"] = verdict["score"]
        entry["recruiter_blockers"] = verdict["blockers"][:10]
    entry["reviewed"] = verdict["reviewed"]
    state[str(listing_id)] = entry
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False),
                          encoding="utf-8")
    return verdict


def main() -> int:
    ap = argparse.ArgumentParser(description="Recruiter reviewer agent")
    ap.add_argument("--listing", help="review one listing's generated docs")
    ap.add_argument("--all-pending", action="store_true",
                    help="review every bespoke doc awaiting approval")
    ap.add_argument("--model", default=None, help="override OpenRouter model id")
    ap.add_argument("--status", action="store_true", help="show review state")
    args = ap.parse_args()

    if args.status:
        reviews = load_reviews()
        if not reviews:
            print("no reviews recorded yet")
            return 0
        for lid, r in reviews.items():
            print(f"{lid}: {r.get('verdict','?').upper():8s} "
                  f"score={r.get('score','?'):>3} {r.get('company','')} - {r.get('role','')}")
        return 0

    if args.all_pending:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}
        targets = [lid for lid, e in state.items()
                   if e.get("status") in ("ready", "pending_approval")]
        if not targets:
            print("nothing awaiting review")
            return 0
        failed = 0
        for lid in targets:
            try:
                v = review_listing(lid)
                print(f"{lid}: {v['verdict'].upper()} ({v['score']}/100) "
                      f"{'; '.join(v['blockers'][:3]) or 'clean'}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"{lid}: ERROR {exc}", file=sys.stderr)
        return 1 if failed else 0

    if args.listing:
        v = review_listing(args.listing)
        print(f"{v['verdict'].upper()} ({v['score']}/100)")
        for b in v["blockers"]:
            print(f"  BLOCKER: {b}")
        for w in v["warnings"]:
            print(f"  warning: {w}")
        print(v.get("notes", ""))
        return 0 if v["verdict"] == "approved" else 1

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
