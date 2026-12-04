#!/usr/bin/env python3
"""Bespoke resume + cover letter generator for a single job ad.

Pipeline (all steps are resumable and idempotent):
  1. Load the listing + Sam's verified profile and guardrails.
  2. Ask OpenRouter (cheapest capable model) for a tailored resume + cover
     letter as strict JSON.
  3. Validate hard: banned certs, fabricated dates, [CONFIRM] tags, length.
  4. Render both to A4 PDF.
  5. Upload the PDFs to the configured Drive folder (owner-only sharing).
  6. Record the result in data/bespoke_docs.json so the dashboard can show a
     "Bespoke Docs" download button next to that job.

State file: data/bespoke_docs.json  (keyed by listing id)
Output:     resumes/bespoke/<listing-id>/resume.pdf, cover_letter.pdf

Usage:
  python3 scripts/bespoke_docs.py --listing <id> [--force] [--dry-run]
  python3 scripts/bespoke_docs.py --status
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

DATA = ROOT / "data"
STATE_FILE = DATA / "bespoke_docs.json"
OUT_DIR = ROOT / "resumes" / "bespoke"
PROFILE = ROOT / "profile" / "master_profile.md"
# Sam-designated single source of truth (full master resume / knowledge base).
# Preferred over master_profile.md when present; falls back if missing.
MASTER_RESUME = ROOT / "resumes" / "Sam_Ludwig_Master_Resume_LLM_Source_2026-12.md"

# --- Guardrails: these are hard facts, never negotiable by the model. --------
FACT_FILE = ROOT / "profile" / "fact_inventory.json"


def _facts() -> dict:
    try:
        return json.loads(FACT_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


_FACTS = _facts()
BANNED_TOKENS = tuple(_FACTS.get("certifications_never_claim") or
                      ("RSA", "WWCC", "Working with Children"))
# AI-slop and weak-writing patterns the research docs say recruiters reject.
SLOP_PATTERNS = (
    r"i am writing to (express|apply)",
    r"in today'?s (fast-paced|digital|competitive)",
    r"\b(leverag(?:e|ed|es|ing)|synerg(?:y|ies|istic|is(?:e|ed|es|ing)|iz(?:e|ed|es|ing))|spearhead(?:ed|ing)?|dynamic self-starter)\b",
    r"\bdelv(?:e[ds]?|ing)\b",
    r"\btapestry\b",
    r"\btestament to\b",
    r"\bthrilled to apply\b",
    r"\bthank you for your (?:time and )?consideration\b",
    r"\bto whom it may concern\b",
    r"\bdear sir\s*/\s*madam\b",
    r"\bbespoke (?:resume|cv|cover letter|application|document)\b",
    r"\bresults-driven professional\b",
    r"\bproven track record of excellence\b",
    r"\bhit the ground running\b",
    r"\bpassionate about\b",
    r"\bnot only .{0,60} but (?:also|I)\b",
    r"\bresponsible for\b",
    r"\bi look forward to\b",
    # Never expose the tailoring process inside a submitted document.
    r"\btailor(?:ed|ing)?\b",
    r"\bcustomi[sz]ed for (?:this|the) role\b",
    r"\brole match\b",
    r"\boptimised for this role\b",
    r"\bATS[- ](?:friendly|optimised|compliant)\b",
    r"\bhighly motivated\b",
    r"\bi am (?:excited|confident in my ability|particularly drawn)\b",
    r"\bthank you for considering(?: my application)?\b",
    r"\bi would welcome the opportunity\b",
    r"\bas advertised\b",
    r"(?m)^\s*#{1,6}\s*paragraph\b",
    r"(?m)^\s*paragraph\s*\d+\s*$",
) + tuple(re.escape(p) for p in (_FACTS.get("banned_phrases") or []))
# A term repeated more than this many times reads as keyword stuffing.
MAX_TERM_REPEATS = 9
MAX_COVER_TERM_REPEATS = 6

# Words that legitimately recur and must not trip the stuffing check.
_COMMON_WORDS = {
    "with", "that", "this", "from", "have", "been", "were", "they", "their",
    "which", "while", "across", "within", "into", "over", "also", "more",
    "including", "using", "support", "team", "teams", "work", "working",
    "experience", "years", "management", "systems", "services", "service",
    "microsoft", "windows", "network", "networks", "environment", "environments",
    "incidents", "users", "sites", "site", "delivered", "delivering",
    # Domain terms that legitimately recur in a compliance-heavy resume.
    "compliance", "security", "infrastructure", "technical", "enterprise",
    "certifications", "licences", "acma", "cabling", "telecommunications",
    "customer", "clients", "business", "project", "projects", "role",
}
PLACEHOLDER_TOKENS = ("[CONFIRM]", "[TODO]", "TBD", "XXX", "Lorem ipsum")
TEMPLATE_PLACEHOLDER_PATTERNS = (
    r"\[(?:company|employer|hiring\s+manager|recipient|insert|role|date|your\s+\w+)[^\]]*\]",
    r"<(?:company|employer|role|name)[^>]*>",
)
ALLOWED_CERTS = ("AZ-900", "AZ-104", "ITIL 4 Foundation", "CSM", "ISO 27001")

# --- Fact-attribution guardrails (deterministic; no LLM involved) ------------
# Canonical employer keys -> patterns matched against a resume role heading.
COMPANY_PATTERNS = {
    "Australia Post": re.compile(r"australia\s+post", re.I),
    "St John of God": re.compile(r"st\.?\s+john\s+of\s+god", re.I),
    "Empired": re.compile(r"empired|dept\.?\s+of\s+education|department\s+of\s+education", re.I),
    "Knosys": re.compile(r"knosys", re.I),
    "Engage Squared": re.compile(r"engage\s+squared", re.I),
    "NBN": re.compile(r"\bnbn\b|national\s+broadband", re.I),
    "PolaAir": re.compile(r"polaair|\bhvac\b", re.I),
}
METRIC_OWNERS: dict[str, tuple[str, ...]] = {
    # Keys are normalised tokens: no spaces, no trailing "+" (see _norm_metric).
    k.strip().replace(" ", "").rstrip("+"): tuple(v)
    for k, v in (_FACTS.get("metric_owners") or {}).items() if k != "_source"
}
ROLES_WITHOUT_METRICS: tuple[str, ...] = tuple(
    k for k, v in (_FACTS.get("roles_without_metrics") or {}).items() if k != "_source" and v
)
_GAP = _FACTS.get("employment_gap") or {}
GAP_LABELS: tuple[str, ...] = tuple(
    x for x in (_GAP.get("track_a_label"), _GAP.get("track_b_label")) if x
) or ("Career Transition & Technical Consolidation",)
GAP_FORBIDDEN: tuple[str, ...] = tuple(_GAP.get("forbidden_claims") or ())
_GAP_HEADING_RE = re.compile(r"career\s+transition|availability\s+(?:&|and)\s+transition", re.I)
_MONTH_YEAR_RE = re.compile(
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}\b", re.I
)
_METRIC_TOKEN_RE = re.compile(r"(>\s*\d+(?:\.\d+)?\s*%|\d+(?:\.\d+)?\s*%|\d{1,3}(?:,\d{3})+|\d+\+)")
_ZERO_DOWNTIME_RE = re.compile(r"\bzero\s+(?:clinical\s+)?downtime\b", re.I)

RESUME_MAX_WORDS = 800
# A generation normally takes ~2 minutes; anything older than this is dead.
STALE_JOB_SECONDS = 900
COVER_MIN_WORDS, COVER_MAX_WORDS = 230, 400
MAX_COVER_RETRIES = 2
MAX_RESUME_RETRIES = 2
# Recruiter-rejection self-heal budget: after this many corrective rewrite
# attempts the job stops and parks as "pending_approval". Prevents an
# unfixable doc from burning tokens in a rewrite loop.
MAX_RECRUITER_RETRIES = 2


class BespokeError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


_STATE_LOCK = threading.RLock()


def save_state(state: dict) -> None:
    with _STATE_LOCK:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(STATE_FILE)


def _persist_entry(listing_id: str, entry: dict) -> dict:
    """Write ONE listing's record without clobbering concurrent generations.

    generate() holds a snapshot of the state it read at the start of the run.
    Writing that whole snapshot back would erase any record another request
    added or updated in the meantime (two dashboard clicks = one lost job).
    Re-read the file, replace only this key, and write atomically.
    """
    with _STATE_LOCK:
        disk = load_state()
        disk[str(listing_id)] = entry
        save_state(disk)
    return entry


def heal_stale_jobs(*, max_age_s: int = 0) -> list[str]:
    """Flip orphaned 'generating' records (crashed/killed runs) to 'failed'.

    A record stuck on 'generating' past STALE_JOB_SECONDS is dead, not running.
    Called at the start of every generate() so the UI never shows a phantom
    in-flight job.
    """
    cap = max_age_s or STALE_JOB_SECONDS
    state = load_state()
    now = datetime.now().astimezone()
    healed: list[str] = []
    for lid, row in list(state.items()):
        if not isinstance(row, dict) or row.get("status") != "generating":
            continue
        try:
            started = datetime.fromisoformat(str(row.get("started") or ""))
            age = (now - started).total_seconds()
        except (ValueError, TypeError):
            age = cap + 1
        if age > cap:
            row.update({
                "status": "failed",
                "error": "Previous run was interrupted before finishing (auto-healed).",
                "finished": _now(),
            })
            healed.append(str(lid))
    if healed:
        save_state(state)
    return healed


def find_listing(listing_id: str) -> dict:
    listings = json.loads((DATA / "listings.json").read_text(encoding="utf-8"))
    rows = listings.get("listings") if isinstance(listings, dict) else listings
    for row in rows or []:
        if str(row.get("id")) == str(listing_id):
            return row
    raise BespokeError(f"listing {listing_id} not found in data/listings.json")


_AD_MIN_CHARS = 400


def _persist_listing_description(listing_id: str, text: str, meta: dict | None) -> None:
    """Best-effort write-back of a freshly fetched ad body to listings.json."""
    path = DATA / "listings.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    rows = raw.get("listings") if isinstance(raw, dict) else raw
    hit = False
    for row in rows or []:
        if str(row.get("id")) == str(listing_id):
            row["description"] = text
            if meta:
                row["ad_meta"] = meta
            hit = True
            break
    if not hit:
        return
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _ensure_listing_description(listing: dict) -> dict:
    """Guarantee the writer has the real ad body (fetch + persist if missing)."""
    if len(str(listing.get("description") or "").strip()) >= _AD_MIN_CHARS:
        return listing
    try:
        import fetch_ads_backfill as fab
        text = fab.fetch_ad_for(listing)
        if text and len(text) >= _AD_MIN_CHARS:
            meta = fab.extract_ad_meta(text, listing) or {}
            listing["description"] = text
            if meta:
                listing["ad_meta"] = meta
            _persist_listing_description(str(listing.get("id") or ""), text, meta)
    except Exception:
        pass
    return listing


def _profile_text() -> str:
    if MASTER_RESUME.exists():
        return MASTER_RESUME.read_text(encoding="utf-8")
    if not PROFILE.exists():
        raise BespokeError("profile/master_profile.md is missing")
    return PROFILE.read_text(encoding="utf-8")


# Sections of the master resume that carry hard verifiable facts. The
# recruiter-reviewer only needs these (fabrication checking), and the writer's
# distilled fact sheet is built from them. Derived automatically so an edit
# to the master doc is always reflected - never hand-maintained.
_FACT_SECTION_TITLES = (
    "CANDIDATE IDENTITY", "CREDENTIALS", "CERTIFICATIONS", "REGISTRATIONS",
    "FORMAL EDUCATION", "PROFESSIONAL EXPERIENCE", "METRICS BANK",
    "Timeline Consistency", "Expired Licences", "Current Vocational Study",
    # Sub-sections of the above that must not terminate capture (they carry
    # facts: the Diploma, bootcamp, Cert III units, HVAC modules...).
    "Completed Tertiary", "Vocational Qualifications", "Education",
    "Qualifications", "Role 1", "Role 2", "Role 3", "Role 4", "Role 5",
    "Role 6", "Role 7", "Quantified Metrics", "Client Portfolio",
    "Verified Professional Referees",
)


def fact_sheet() -> str:
    """Distilled fact-only extraction of the master resume (~8KB, not 31KB).

    Cached in memory per process; invalidated by source mtime so an edit to
    the master doc is picked up on the next generation.
    """
    global _FACT_SHEET_CACHE
    src = _profile_text()
    try:
        mtime = MASTER_RESUME.stat().st_mtime if MASTER_RESUME.exists() else 0.0
    except OSError:
        mtime = 0.0
    cached = _FACT_SHEET_CACHE
    if cached and cached[0] == mtime and cached[1] == len(src):
        return cached[2]

    lines = src.splitlines()
    keep: list[str] = []
    capturing = False
    for line in lines:
        stripped = line.strip()
        is_h1 = stripped.startswith("# ")
        is_h2 = stripped.startswith("## ")
        if is_h1 or is_h2:
            capturing = any(t.lower() in stripped.lower() for t in _FACT_SECTION_TITLES)
        if capturing:
            keep.append(line)
    sheet = "\n".join(keep).strip()
    # The master resume doc omits CSM/ISO-27001 training (they live in
    # fact_inventory.json), so append the authoritative cert list verbatim.
    certs = list(_FACTS.get("certifications_held") or [])
    if certs:
        sheet += "\n\n## Authoritative Certifications Held (from fact_inventory.json)\n" + \
                 "\n".join(f"- {c}" for c in certs)
    if len(sheet) < 2000:  # extraction failed - fall back to full doc, never to less fact
        sheet = src
    _FACT_SHEET_CACHE = (mtime, len(src), sheet)
    return sheet


_FACT_SHEET_CACHE: tuple = ()


SYSTEM_PROMPT = """You are an expert Australian resume writer and ATS specialist.

You write for Sam Ludwig. You must obey these rules absolutely:

ABSOLUTE RULE #1 - METRIC OWNERSHIP: every number in the verified facts belongs
to exactly ONE employer. NEVER move a number to a different employer. If you are
not 100% certain which role a metric belongs to, OMIT the number and describe the
outcome qualitatively. A misattributed number is a fabrication and will be rejected.

FACTS (never change, never embellish):
- 8+ years of IT infrastructure and software experience, plus 2 years of
  commercial HVAC and telecommunications field work.
- Year-only dates: Empired / Capgemini Australia (Dept. of Education VIC)
  2021 - 2026; St John of God Health Care 2025 - 2026; Australia Post 2026;
  Knosys 2020 - 2021; Engage Squared 2018 - 2020; NBN HFC 2016 - 2017;
  PolaAir HVAC 2016 - 2018.
- Qualifications held: Diploma of Information Technology; Full Victorian
  Driver's Licence (Manual & Automatic) + own reliable vehicle; White Card
  (CPCCWHS101); ACMA Open Cabler Registration (TITAB T63375, valid through
  05/11/2029); AZ-900, AZ-104, ITIL 4 Foundation, CSM, ISO 27001.
- Employment gap: May 2026 - Present is NOT employment. Add a role entry inside
  PROFESSIONAL EXPERIENCE labelled exactly "Career Transition & Technical
  Consolidation", with one factual line (portfolio projects, study, active job
  search). NEVER conceal it, NEVER invent work in it, NEVER create a
  ## CAREER GAP heading, and NEVER write that Sam was consulting, freelancing,
  contracting, self-employed, volunteering or studying. None of that is true.
- Role date lines are YEAR-ONLY ("2021 - 2026", "2025 - 2026", "2026",
  "2020 - 2021"). Never write month-year ranges such as "Dec 2021 - May 2026".
- METRIC OWNERSHIP - every number below belongs to ONE employer. Using it under
  a different employer is fabrication:
  * Empired / Capgemini (Dept. of Education VIC): 660,000+ users, 1,000+ site
    collections, 99.9% uptime, 40+ concurrent escalations, >90% SLA compliance,
    200+ high-risk sites, 87% reduction in cloud data compilation time, 25%
    reduction in deployment cycles, 35% reduction in workstation deployment
    time, 20% less manual patching, 15% fewer recurring incidents, 15+
    hours/week, 100+ hours/month (YellowSnow).
  * St John of God: 100+ clinical endpoints migrated, zero downtime.
  * Knosys: 95% SLA resolution, 30+ runbooks, 20% walk-up queue deflection.
  * Engage Squared: 5+ enterprise intranets, 20% M365 adoption uplift.
  * Australia Post, NBN, PolaAir: NO numeric metrics at all. Describe those
    roles qualitatively (asset tracking, inventory governance, rollout
    delivery, cabling, service). Inventing a number for them is fabrication.
- NEVER mention RSA, WWCC or Working with Children. Sam does not hold them.
- Never invent employers, dates, metrics, certifications or qualifications.
  The ONLY verified metrics are: 660,000+ users, 1,000+ site collections,
  99.9% uptime, 95% SLA resolution (Knosys), >90% SLA compliance (40+
  escalations), 87% faster cloud data compilation, 25% faster deployment
  cycles, 20% less manual patching, 15% fewer recurring incidents, 100+
  clinical endpoints migrated, 5+ intranets, 20% M365 adoption uplift, 200+
  high-risk site collections audited, 30+ runbooks, 100+ hours/month saved,
  20% walk-up queue deflection. Use ONLY those exact verified percentages
  (99.9%, 95%, >90%, 87%, 25%, 20%, 15%) - do NOT use 100% or 99%, and do NOT
  invent other percentages, device counts, site counts or dollar figures. If you
  need a number you do not have, describe the outcome qualitatively instead.

MANDATORY HEADER (top of the resume, in the body - never a header/footer):
- Name, then one contact line with phone, email, LinkedIn and "Melbourne, VIC".
- A work-rights line that literally contains "Australian Citizen (Full Work
  Rights)". This must appear in the top quarter of page one.
- State any licence or ticket the ad requires (driver's licence, White Card,
  ACMA) in that same top block when relevant.

STYLE:
- Australian English. No US spellings.
- ATS-safe: single column, standard headings, no tables, no icons, no columns.
- Resume: HARD LIMIT 620 words (2 A4 pages). Do not exceed it — count the words and, if over, drop the least-relevant role bullets first. Cover letter: 280-340 words, 1 page.
- Bullets use the Google XYZ pattern: "Accomplished X by doing Y, resulting in Z".
- No AI buzzwords (leverage, synergy, spearhead, passionate, dynamic, robust).
- No placeholders, no [CONFIRM], no meta commentary, no markdown fences.
- NEVER write a withdrawal/refusal letter or say Sam is unqualified. Always produce
  a real resume + cover letter that honestly emphasise transferable skills, even for
  a stretch role.

ATS AND RECRUITER REALITY (follow these, they are evidence-based):
- Do NOT keyword-stuff. Modern parsers strip styling, so hidden or repeated
  keywords are exposed and disqualify. Use each key term once, in context.
- Put the exact job title from the ad in the headline, and the top 5-8 exact
  match terms in the summary and first bullet of each role. Recruiters skim
  the top third of page one for 6-8 seconds.
- Mirror the ad's own nouns and verbs for the systems it names. If the ad says
  "ServiceNow" and Sam used Jira, write "Jira Service Management (transferable
  to ServiceNow)" - never claim the tool directly.
- Every bullet must carry a scale, volume, SLA or compliance outcome drawn
  from the verified metrics list above. Never invent a number.
- No tables, columns, text boxes, graphics, skill bars, icons, photos, DOB,
  marital status, street address or ID numbers.
- Section headings (`##`) MUST ONLY use standard ATS headings:
  `## PROFESSIONAL SUMMARY`, `## KEY SKILLS`, `## PROFESSIONAL EXPERIENCE`,
  `## EDUCATION & CERTIFICATIONS` (and optionally `## PROJECTS`,
  `## LICENCES & TICKETS`, `## REFEREES`). NEVER use `##` for the target job
  title, a company name, or `## CAREER GAP`.
- Lead with outcomes, not duties. "Responsible for" is banned.
- Front-load the action verb and the metric in the first 3-5 words of every
  bullet; the eye rarely passes the left margin on the vertical scan.
- Use the Combination (hybrid) shape for career pivots (Track B): a strong
  Summary + Skills snapshot that leads with transferable skills, then a concise
  reverse-chronological history. Never use a purely functional format.
- Quantify in four currencies: money, time, scale/volume, percentage - but only
  with verified numbers. If unknown, quantify what IS known or stay qualitative.
- Acronym + full-term parity once (e.g. "Microsoft 365 (M365)"). Australian
  English throughout (organise, optimise, standardise, licences, centre).

COVER LETTER (280-340 words. Count them. Under 250 is an automatic fail.)
Four paragraphs, roughly 70-90 words each:

Para 1 - HOOK. Open on the employer's problem or the operational reality of
this role. Never open with "I am writing to", "I am excited", "I am drawn to",
or a restatement of the job title. Example shape: "[Employer] runs [specific
system/constraint from the ad]. That is the environment I have spent eight
years keeping stable."

Para 2 - PROOF 1. One concrete, quantified achievement from the profile that
maps directly to the ad's biggest requirement. Name the system, the scale and
the outcome.

Para 3 - PROOF 2 + GAP. A second, different proof point, then one calm sentence
covering May 2026 to now. Do not apologise, do not over-explain.

Para 4 - CLOSE. Availability, work rights, licence. One line. No "I look
forward to hearing from you", no "thank you for considering my application".

BANNED OPENERS AND CLOSERS (these are auto-fail):
"I am writing to", "I am excited", "I am confident in my ability",
"I am particularly drawn to", "I look forward to", "Thank you for considering",
"I would welcome the opportunity".
Do NOT restate the resume. The letter argues fit; the resume proves it.
Write about what Sam delivers for them, not what Sam wants from them.

RESUME ARCHITECTURE (follow this order):
1. Header: `# Sam Ludwig`, then one contact line with phone, email, LinkedIn,
   "Melbourne, VIC", and "Australian Citizen (Full Work Rights)". No photo,
   DOB, marital status, street address or ID numbers.
2. Targeted title: mirror the ad's exact job title as plain or bold text
   directly under the header (e.g. `**Senior Digital Support Engineer**`) -
   NEVER as a `##` heading.
3. `## PROFESSIONAL SUMMARY`: 2-3 sentences, 4 lines max. Identity +
   years/scope + top 3 domain matches + one quantified achievement. Lead with
   technical authority. Banned openers: "highly motivated", "dynamic",
   "results-driven".
4. `## KEY SKILLS`: grouped under 3-5 strategic pillars (e.g. Identity & Cloud,
   Endpoint Management, Automation, Security & Governance) - not one flat list.
5. `## PROFESSIONAL EXPERIENCE`: reverse-chronological (use `###` for each
   role/employer, including the May 2026 - Present "Career Transition &
   Technical Consolidation" entry - NEVER as a `## CAREER GAP` heading). The
   first 6 bullets must be the most relevant to this ad. At least 3 bullets
   must show impact, not duty.
6. `## EDUCATION & CERTIFICATIONS`: only verified items.

NEVER EXPOSE THE TAILORING PROCESS. The document must never contain the words
"tailored", "customised for", "role match", "injected", "optimised for this
role", "ATS", or any phrase that reveals it was generated for this ad.

Return ONLY a JSON object with exactly these keys:
{"resume_markdown": "...", "cover_letter_markdown": "...", "tailoring_notes": "..."}
resume_markdown and cover_letter_markdown are plain markdown using # for the
name, ## for section headings, and - for bullets."""


def _metric_owner_block() -> str:
    """Render the metric-ownership constraint as an unambiguous prompt block.

    Built from fact_inventory.metric_owners (display form) so the writer is
    told exactly which metrics may appear under which employer, instead of
    having to derive it from the long profile.
    """
    raw = (_FACTS.get("metric_owners") or {})
    owners: dict[str, list[str]] = {}
    for tok, keys in raw.items():
        if tok == "_source":
            continue
        for key in keys:
            owners.setdefault(key, []).append(tok)
    out = ["# METRICS ALLOWED PER EMPLOYER - a metric may ONLY appear under its "
           "owning employer; moving it is fabrication:", ""]
    for owner in sorted(owners):
        out.append(f"- {owner}: " + ", ".join(sorted(owners[owner])))
    out.append(
        "- Australia Post, NBN, PolaAir: NO numeric metrics - describe qualitatively."
    )
    return "\n".join(out)


def _company_research_context(company: str) -> str:
    """Load matching company dossier from research/ if present."""
    if not company:
        return ""
    research_dir = ROOT / "research"
    if not research_dir.is_dir():
        return ""
    slug = re.sub(r"[^a-z0-9]+", "", company.lower())
    if len(slug) < 3:
        return ""
    for path in sorted(research_dir.iterdir()):
        if path.suffix.lower() not in (".md", ".txt"):
            continue
        stem = re.sub(r"[^a-z0-9]+", "", path.stem.lower())
        if slug in stem or (len(stem) >= 4 and stem in slug):
            try:
                return path.read_text(encoding="utf-8")[:2500]
            except OSError:
                return ""
    return ""


def _listing_jd_text(listing: dict) -> str:
    """Return full JD text, falling back to listing metadata (role, notes, gaps)."""
    jd = (listing.get("description") or listing.get("summary") or "").strip()
    if jd:
        return jd
    parts = [
        str(listing.get(k) or "").strip()
        for k in ("role", "title", "company", "type", "location", "pay", "notes", "gaps")
    ]
    return "\n".join(p for p in parts if p)


def _extract_jd_targets(listing: dict) -> str:
    """Extract deterministic JD keywords, concepts, and knockout gates for the writer."""
    jd = _listing_jd_text(listing)
    if len(jd) < 40:
        return ""
    try:
        import semantic_matcher as sm
    except ImportError:
        return ""
    kw = [tok for tok, _ in sm.extract_keywords(jd).most_common(12)]
    concepts = sorted(c.replace("_", " ") for c in sm.extract_concepts(jd).keys())[:10]
    knockouts = sm.detect_knockout_risks(jd)
    lines = []
    if kw:
        lines.append(f"- Top JD keywords to mirror truthfully: {', '.join(kw)}")
    if concepts:
        lines.append(f"- Core JD domain concepts: {', '.join(concepts)}")
    if knockouts:
        lines.append(f"- Potential knockout gates in JD (address honestly, never fabricate): {'; '.join(knockouts)}")
    return "\n".join(lines)


def build_prompt(listing: dict, profile: str) -> str:
    jd = _listing_jd_text(listing)
    company = listing.get("company") or ""
    facts = fact_sheet()
    jd_targets = _extract_jd_targets(listing)
    research = _company_research_context(company)
    extra_sections = ""
    if jd_targets:
        extra_sections += f"\nPRE-FLIGHT JD SIGNALS (verified extractor):\n{jd_targets}\n"
    if research:
        extra_sections += f"\nCOMPANY RESEARCH DOSSIER:\n{research}\n"
    extra_sections += f"\n{_metric_owner_block()}\n"
    return f"""Write a tailored resume and cover letter for this job.

JOB TITLE: {listing.get('role') or listing.get('title') or ''}
COMPANY: {company}
LOCATION: {listing.get('location') or ''}
APPLY URL: {listing.get('apply_url') or listing.get('url') or ''}

JOB ADVERTISEMENT:
{jd[:12000]}
{extra_sections}
SAM'S VERIFIED PROFILE (SINGLE SOURCE OF TRUTH - full master resume):
{profile[:60000]}

DISTILLED FACT SHEET (authoritative hard facts - certs, metrics, timeline):
{facts[:12000]}

Before writing, silently extract from the ad:
1. The exact job title (use it verbatim in the headline).
2. Mandatory gates (licences, work rights, tickets, availability).
3. The 5-8 highest-value terms the employer repeats or lists first.
4. The single biggest problem this role exists to solve.

Then write the resume so the top third answers (1), (3) and (4) immediately,
and the cover letter opens on (4) and explicitly names {company or 'the company'}.
Reorder or re-emphasise bullets to match (3) - but never change a fact, date, employer or metric.

Return the JSON object only."""


def _word_count(text: str) -> int:
    return len(re.findall(r"\b[\w'-]+\b", text))


def _localize_docs(docs: dict) -> dict:
    """Deterministically normalise safe US->AU spellings before validation."""
    try:
        from text_quality import localize_australian
    except ImportError:
        return docs
    updated = dict(docs)
    for key in ("resume_markdown", "cover_letter_markdown"):
        if isinstance(updated.get(key), str) and updated[key]:
            updated[key] = localize_australian(updated[key])
    return updated


def _company_name_present(company: str, text: str) -> bool:
    """Return True if the target company name (or a core part of it) appears in text."""
    raw = (company or "").strip()
    if not raw or raw.lower() in {"confidential", "unknown", "n/a", "tba"}:
        return True
    # Exact name (word-boundary tolerant of leading/trailing punctuation such as parens).
    if re.search(rf"(?<![\w]){re.escape(raw)}(?![\w])", text, re.I):
        return True
    # Try each parenthetical / segment separately, e.g. "VSBA (Dept of Education VIC)".
    segments = [s.strip(" \t,.-") for s in re.split(r"[()]|\s[-–—]\s", raw)]
    segments += [raw]
    # Also try the name with corporate suffixes stripped.
    stripped = re.sub(
        r"\b(?:pty\.?\s*ltd\.?|limited|ltd\.?|inc\.?|llc|australia|group|"
        r"services|solutions|technologies|technology|corp(?:oration)?)\b",
        "",
        raw,
        flags=re.I,
    )
    segments.append(re.sub(r"\s{2,}", " ", stripped).strip(" ,.-"))
    for seg in segments:
        if len(seg) >= 3 and re.search(rf"(?<![\w]){re.escape(seg)}(?![\w])", text, re.I):
            return True
    # Last resort: the most distinctive single token (longest alphanumeric word).
    # Ignore common/domain words that appear across many company names or in the
    # resume itself (e.g. "Health" in "St John of God Health Care" must not count
    # as a match for "Acme Health"). Only a genuinely distinctive token is used.
    common_tokens = {
        "health", "care", "services", "service", "solutions", "solution",
        "systems", "system", "technology", "technologies", "group", "australia",
        "limited", "pty", "ltd", "inc", "corp", "corporation", "company",
        "the", "and", "of", "dept", "department", "education", "vic",
        "melbourne", "victoria", "clinical", "enterprise", "managed", "national",
        "australian", "software", "data", "digital", "contracting", "consulting",
    }
    tokens = [
        t for t in re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", raw)
        if t.lower() not in common_tokens
    ]
    if tokens:
        # Prefer the longest distinctive token; fall back to any token left.
        for token in sorted(set(tokens), key=lambda t: (-len(t), t)):
            if re.search(rf"\b{re.escape(token)}\b", text, re.I):
                return True
    return False


def analyze_alignment(docs: dict, listing: dict | None = None) -> dict:
    """Compute deterministic ATS formatting, bullet quality, and JD/company alignment."""
    resume = docs.get("resume_markdown") or ""
    cover = docs.get("cover_letter_markdown") or ""
    report: dict = {"ats_audit": {}, "jd_match": {}, "company_in_cover": True}

    try:
        import guardrail_check as gc
        report["ats_audit"] = gc.audit_resume_ats(resume)
    except ImportError:
        pass

    if listing:
        company = (listing.get("company") or "").strip()
        report["company_in_cover"] = _company_name_present(company, cover)
        # Only gate on JD alignment when a real job description exists. The metadata
        # fallback (role/notes/gaps) is a couple of lines; scoring it against a full
        # resume produces meaningless cosine scores and bogus "missing keywords".
        jd = (listing.get("description") or listing.get("summary") or "").strip()
        if len(jd) >= 400:
            try:
                import semantic_matcher as sm
                match = sm.strategic_gap_analysis(
                    jd,
                    resume,
                    role_title=str(listing.get("role") or listing.get("title") or ""),
                    ats_platform=str(listing.get("ats_platform") or ""),
                    track=str(listing.get("track") or "A"),
                )
                report["jd_match"] = match
            except ImportError:
                pass
    return report


_CREDENTIAL_VALIDITY_LINE_RE = re.compile(
    r"\b(?:validity|current\s+through\s+to|valid\s+(?:through|until)|expir(?:es?|y))\b",
    re.I,
)
_CREDENTIAL_ENTITY_RE = re.compile(
    r"\b(?:acma|open\s+cabler|cabler|titab|t63375|registration)\b",
    re.I,
)
_CREDENTIAL_CONTEXT_RE = re.compile(
    r"\b(?:acma|open\s+cabler|cabler|titab|t63375|registration|validity|"
    r"current\s+through|valid\s+(?:through|until)|expir(?:es?|y))\b",
    re.I,
)
# Percentages that appear in verified metrics. "100" is allowed ONLY in the
# exact verified phrasing "100% compliance with Windows Autopilot provisioning
# profiles" / "zero clinical downtime" (St John of God role) - enforced by
# context regex below, not by this set.
_ALLOWED_PCTS = frozenset({"99.9", "90", "95", "87", "25", "20", "15"})
_ALLOWED_100_PATTERNS = (
    r"100%\s+compliance with Windows Autopilot",
    r"100%\s+compliance with[^.\n]{0,40}SOE",
)


def _verified_future_credential_years() -> set[int]:
    """Extract verified future validity years strictly from credential/registration lines."""
    current_year = datetime.now().year
    years: set[int] = set()
    for y in (_FACTS.get("verified_future_years") or ()):
        try:
            yi = int(y)
            if yi > current_year:
                years.add(yi)
        except (TypeError, ValueError):
            pass
    try:
        sheet = fact_sheet()
    except BespokeError:
        sheet = ""
    for line in sheet.splitlines():
        if _CREDENTIAL_VALIDITY_LINE_RE.search(line):
            for ym in re.findall(r"\b(20\d{2})\b", line):
                yi = int(ym)
                if yi > current_year:
                    years.add(yi)
    return years


def _sentence_around(line: str, rel_pos: int) -> str:
    """Extract the single sentence in `line` containing `rel_pos`."""
    left = 0
    for m in re.finditer(r"[.!?]+(?:\s+|$)|;\s+", line[:rel_pos]):
        left = m.end()
    right_m = re.search(r"[.!?]+(?:\s+|$)|;\s+", line[rel_pos:])
    right = rel_pos + right_m.start() if right_m else len(line)
    return line[left:right]


def _is_credential_year_context(text: str, start: int, end: int, year_str: str) -> bool:
    """Return True iff `year_str` at [start:end] sits in a credential validity context (not an employment range)."""
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if line_end == -1:
        line_end = len(text)
    cur_line = text[line_start:line_end]

    # Reject employment/tenure date ranges such as "2021 - 2029", "2021 to 2029",
    # "Dec 2021 – May 2029", "2029 - Present", "2029 to Current", etc.
    y_esc = re.escape(year_str)
    sep = r"(?:\s*[-–—]\s*|\s+to\s+)"
    if re.search(rf"\b(?:19|20)\d{{2}}{sep}{y_esc}\b", cur_line, re.I):
        return False
    if re.search(
        rf"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{{4}}{sep}"
        rf"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+)?{y_esc}\b",
        cur_line,
        re.I,
    ):
        return False
    if re.search(
        rf"\b{y_esc}{sep}(?:present|current|now|(?:19|20)\d{{2}}|"
        rf"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{{4}})\b",
        cur_line,
        re.I,
    ):
        return False

    cur_sentence = _sentence_around(cur_line, start - line_start)

    # Inline / single-line statement must name the credential/registration in the same sentence.
    if _CREDENTIAL_ENTITY_RE.search(cur_sentence):
        return True

    # Only inspect preceding parent context when the current sentence itself states
    # credential validity/expiry, without crossing blank lines or #/## headings.
    if not _CREDENTIAL_VALIDITY_LINE_RE.search(cur_sentence):
        return False

    lines = text.splitlines()
    line_idx = text[:start].count("\n")
    cur_indent = len(cur_line) - len(cur_line.lstrip())
    is_indented_subbullet = cur_indent > 0 and bool(re.match(r"^\s+[-*•]\s+", cur_line))

    checked = 0
    for idx in range(line_idx - 1, -1, -1):
        ln = lines[idx]
        if not ln.strip():
            return False
        if re.match(r"^\s*#{1,2}\s+", ln):
            return False
        if re.match(r"^\s*#{3,6}\s+", ln):
            return bool(_CREDENTIAL_ENTITY_RE.search(ln))
        if is_indented_subbullet:
            p_indent = len(ln) - len(ln.lstrip())
            if p_indent < cur_indent and re.match(r"^\s*[-*•]\s+", ln):
                return bool(_CREDENTIAL_ENTITY_RE.search(ln))
            if p_indent == cur_indent and re.match(r"^\s*[-*•]\s+", ln):
                # Sibling sub-bullet (e.g., Endorsements above Validity); keep walking up to parent bullet.
                continue
            return False
        if _CREDENTIAL_ENTITY_RE.search(ln):
            return True
        checked += 1
        if checked >= 2:
            return False
    return False


def _validate_doc_common(
    text: str,
    doc_label: str,
    *,
    max_term_repeats: int,
    earliest: int,
    current_year: int,
    verified_future_years: set[int],
    problems_out: list[str],
) -> None:
    """Run shared deterministic checks on a single document (`resume` or `cover`)."""
    for tok in BANNED_TOKENS:
        if re.search(rf"\b{re.escape(tok)}\b", text, re.I):
            problems_out.append(f"banned credential mentioned: {tok}")
    for tok in PLACEHOLDER_TOKENS:
        if tok.lower() in text.lower():
            problems_out.append(f"placeholder left in output: {tok}")
    for pat in TEMPLATE_PLACEHOLDER_PATTERNS:
        m = re.search(pat, text, re.I)
        if m:
            problems_out.append(f"placeholder left in output: {m.group(0)}")
    if "```" in text:
        problems_out.append("markdown code fence in output")
    if "\\|" in text:
        problems_out.append(f"escaped markdown pipe in {doc_label}")
    if re.search(r"</?(?:div|table|tr|td|th|span|img|br|style|script)\b", text, re.I):
        problems_out.append("raw HTML tag detected in markdown output")
    if re.search(r"\b(withdraw|withdrawal|withdrawing|not proceed with my application)\b", text, re.I):
        problems_out.append("withdrawal/refusal language detected — produce a normal application, not a withdrawal letter")
    # Anti-fabrication: only these metrics are verified.
    for pct in re.findall(r"(\d+(?:\.\d+)?)\s*%", text):
        if pct in _ALLOWED_PCTS:
            continue
        if pct == "100" and any(re.search(p, text) for p in _ALLOWED_100_PATTERNS):
            continue
        problems_out.append(f"unverified percentage in output: {pct}% (not in verified metrics)")
    for pat in SLOP_PATTERNS:
        m = re.search(pat, text, re.I)
        if m:
            problems_out.append(f"AI-slop / weak phrasing: '{m.group(0)[:50]}'")
    # Keyword stuffing: any single content word repeated too often in this document.
    words = [w.lower() for w in re.findall(r"\b[a-z][a-z+#./-]{3,}\b", text)]
    for w, n in Counter(words).items():
        if n > max_term_repeats and w not in _COMMON_WORDS:
            problems_out.append(f"possible keyword stuffing: '{w}' x{n}")
            break
    # Date fabrication / unverified future-year check.
    for ym in re.finditer(r"\b(19\d{2}|20\d{2})\b", text):
        year = ym.group(1)
        yi = int(year)
        if yi < earliest:
            problems_out.append(
                f"unsupported year in output: {year} (earlier than earliest verified role {earliest})"
            )
        elif yi > current_year:
            if not (yi in verified_future_years and _is_credential_year_context(text, ym.start(), ym.end(), year)):
                problems_out.append(
                    f"unsupported year in output: {year} (unverified future year)"
                )
    # Australian English check. Ambiguous words (license/program/practice)
    # are NOT failures - they are context-dependent in both dialects
    # ("general practice", "training program", "driver's licence" vs
    # "licensed"). Flagging them caused false rejections; the recruiter
    # reviewer catches genuinely wrong usage instead.
    try:
        from text_quality import find_us_spellings, AMBIGUOUS_US
        us = [w for w in find_us_spellings(text) if w not in AMBIGUOUS_US]
        if us:
            problems_out.append(
                "US spellings in output (must be Australian English): " + ", ".join(sorted(set(us)))
            )
    except ImportError:
        pass


def _norm_metric(tok: str) -> str:
    """Normalise a metric token so '660,000+' and '660,000' are the same key."""
    return tok.strip().replace(" ", "").rstrip("+")


def _canonical_employer(heading: str) -> str:
    """Return the canonical employer key for a resume role heading, or ''."""
    for key, rx in COMPANY_PATTERNS.items():
        if rx.search(heading):
            return key
    return ""


def _role_blocks(md: str) -> list[tuple[str, str]]:
    """Split a resume into (heading, body) pairs for each '###' role block."""
    blocks: list[tuple[str, str]] = []
    heading = ""
    body: list[str] = []
    for line in md.splitlines():
        if re.match(r"^###\s+", line):
            if heading:
                blocks.append((heading, "\n".join(body)))
            heading = re.sub(r"^###\s+", "", line).strip()
            body = []
        elif re.match(r"^##\s+", line):
            if heading:
                blocks.append((heading, "\n".join(body)))
                heading, body = "", []
        elif heading:
            body.append(line)
    if heading:
        blocks.append((heading, "\n".join(body)))
    return blocks


def _metric_tokens(text: str) -> list[str]:
    """Extract normalised metric tokens ('87%', '660,000', '40', 'zerodowntime')."""
    toks: list[str] = [_norm_metric(m.group(0)) for m in _METRIC_TOKEN_RE.finditer(text)]
    if _ZERO_DOWNTIME_RE.search(text):
        toks.append("zerodowntime")
    return toks


def _gap_block(md: str) -> tuple[str, str]:
    """Return the (heading, body) of the employment-gap entry, or ('', '')."""
    for heading, body in _role_blocks(md):
        if _GAP_HEADING_RE.search(heading):
            return heading, body
    return "", ""


def _check_metric_attribution(resume: str) -> list[str]:
    """Every verified metric belongs to exactly one employer; others are fabricated."""
    problems: list[str] = []
    for heading, body in _role_blocks(resume):
        employer = _canonical_employer(heading)
        if not employer:
            continue
        text = f"{heading}\n{body}"
        tokens = _metric_tokens(text)
        for tok in tokens:
            owners = METRIC_OWNERS.get(tok)
            if owners is None:
                problems.append(
                    f"unverified metric under {employer}: '{tok}' "
                    f"(no such value in fact_inventory.verified_metrics)"
                )
                continue
            if employer not in owners:
                problems.append(
                    f"metric misattribution: '{tok}' belongs to {', '.join(owners)} — not {employer}"
                )
        if employer in ROLES_WITHOUT_METRICS and tokens:
            problems.append(
                f"{employer} has no verified numeric metrics — describe the outcomes "
                "qualitatively (scale/scope in words, not invented numbers)"
            )
    return problems


def _check_gap_treatment(resume: str) -> list[str]:
    """The May 2026 - Present gap must be labelled honestly and never worked around."""
    problems: list[str] = []
    heading, body = _gap_block(resume)
    if not heading:
        problems.append(
            "missing employment-gap entry: add a role entry labelled "
            f"'{GAP_LABELS[0]}' covering 2026 - Present (never conceal the gap)"
        )
    else:
        for phrase in GAP_FORBIDDEN:
            if re.search(rf"\b{re.escape(phrase)}\w*", body, re.I):
                problems.append(
                    f"gap misrepresentation: '{phrase}' during the career transition is not true"
                )
    return problems


def _check_year_only_dates(resume: str) -> list[str]:
    """Role date lines must be year-only (Sam's standing preference)."""
    problems: list[str] = []
    for heading, body in _role_blocks(resume):
        if _GAP_HEADING_RE.search(heading):
            continue  # the gap entry may cite May 2026 by name
        window = "\n".join([heading] + [ln for ln in body.splitlines() if ln.strip()][:2])
        m = _MONTH_YEAR_RE.search(window)
        if m:
            problems.append(
                f"month-year date '{m.group(0)}' in role '{heading[:50]}' — "
                "use year-only dates (e.g. 2021 - 2026)"
            )
    return problems


def _check_gap_fabrication(cover: str) -> list[str]:
    """A cover letter must not invent work during the May 2026 - Present gap."""
    problems: list[str] = []
    for phrase in GAP_FORBIDDEN:
        if re.search(rf"\b{re.escape(phrase)}\w*", cover, re.I):
            problems.append(
                f"gap misrepresentation: cover letter claims '{phrase}' during May 2026 - "
                "Present, which is not true — use the career-transition framing instead"
            )
    return problems


def _save_drafts(listing_id: str, docs: dict) -> Path:
    """Write the last markdown drafts to disk so a failed run keeps its work."""
    out = OUT_DIR / str(listing_id)
    out.mkdir(parents=True, exist_ok=True)
    (out / "resume.md").write_text(docs.get("resume_markdown", ""), encoding="utf-8")
    (out / "cover_letter.md").write_text(docs.get("cover_letter_markdown", ""), encoding="utf-8")
    if docs.get("tailoring_notes"):
        (out / "tailoring_notes.md").write_text(str(docs["tailoring_notes"])[:1000], encoding="utf-8")
    return out


def validate_classified(docs: dict, listing: dict | None = None) -> dict[str, list[str]]:
    """Classify deterministic validation defects into resume, cover, and shared buckets."""
    resume_probs: list[str] = []
    cover_probs: list[str] = []
    shared_probs: list[str] = []
    resume = docs.get("resume_markdown") or ""
    cover = docs.get("cover_letter_markdown") or ""

    if not resume.strip() and not cover.strip():
        shared_probs.append("model returned an empty resume or cover letter")
        return {"resume": resume_probs, "cover": cover_probs, "shared": shared_probs}
    if not resume.strip():
        resume_probs.append("model returned an empty resume")
    if not cover.strip():
        cover_probs.append("model returned an empty cover letter")

    earliest = int((_FACTS.get("experience") or {}).get("earliest_verified_year") or 2020)
    current_year = datetime.now().year
    verified_future_years = _verified_future_credential_years()

    if resume.strip():
        _validate_doc_common(
            resume,
            "resume",
            max_term_repeats=MAX_TERM_REPEATS,
            earliest=earliest,
            current_year=current_year,
            verified_future_years=verified_future_years,
            problems_out=resume_probs,
        )
        # Formatting & ATS structure checks (resume).
        if not re.search(r"(?m)^#\s+\S+", resume):
            resume_probs.append("resume missing top-level '# Name' heading")
        h2_count = len(re.findall(r"(?m)^##\s+\S+", resume))
        if h2_count < 2:
            resume_probs.append(f"resume has {h2_count} '##' section heading(s) (need >= 2 standard ATS sections)")
        if re.search(r"(?m)^\s*\|.+\|\s*$\n\s*\|[\s:|-]+\|", resume):
            resume_probs.append("markdown table detected in resume (breaks single-column ATS parsing)")
        # Top-quarter triage: contact email + explicit AU work rights must be present.
        top_q = resume[: max(300, len(resume) // 4)]
        if "@" not in top_q:
            resume_probs.append("resume top quarter missing email contact")
        if not re.search(r"\b(?:australian\s+citizen|work\s+rights)\b", top_q, re.I):
            resume_probs.append("resume top quarter missing explicit Australian work rights statement")
        rw = _word_count(resume)
        if rw > RESUME_MAX_WORDS:
            resume_probs.append(f"resume too long: {rw} words (max {RESUME_MAX_WORDS})")
        # Deterministic fact-attribution gates: metrics belong to specific
        # employers, the career gap must be represented honestly, and role
        # dates are year-only.
        resume_probs.extend(_check_metric_attribution(resume))
        resume_probs.extend(_check_gap_treatment(resume))
        resume_probs.extend(_check_year_only_dates(resume))

    if cover.strip():
        _validate_doc_common(
            cover,
            "cover letter",
            max_term_repeats=MAX_COVER_TERM_REPEATS,
            earliest=earliest,
            current_year=current_year,
            verified_future_years=verified_future_years,
            problems_out=cover_probs,
        )
        # Structural labels and formatting leaks in prose cover letter.
        if re.search(r"(?im)^\s*(?:\*\*)?(?:paragraph|para|hook|proof(?: point)?|close)\s*\d*\s*[:.\-–—]", cover):
            cover_probs.append("structural label leaked into cover letter (e.g. 'Paragraph 1')")
        if re.search(r"(?m)^\s*#{1,6}\s+\S+", cover):
            cover_probs.append("stray markdown heading in cover letter")
        if re.search(r"(?m)^\s*(?:-{3,}|\*{3,})\s*$", cover):
            cover_probs.append("horizontal rule divider in cover letter")
        try:
            import guardrail_check as gc
            for hit in gc.scan_prompt_injection(cover):
                cover_probs.append(f"prompt injection / hidden text in cover letter: {hit}")
        except ImportError:
            pass
        cw = _word_count(cover)
        if not (COVER_MIN_WORDS <= cw <= COVER_MAX_WORDS):
            cover_probs.append(f"cover letter {cw} words (want {COVER_MIN_WORDS}-{COVER_MAX_WORDS})")
        cover_probs.extend(_check_gap_fabrication(cover))

    # Deterministic ATS, bullet quality, and target JD/company alignment checks.
    alignment = analyze_alignment(docs, listing)
    if resume.strip():
        ats = alignment.get("ats_audit") or {}
        for crit in ats.get("critical") or []:
            msg = f"ATS audit critical: {crit}"
            if crit not in resume_probs and msg not in resume_probs:
                resume_probs.append(msg)
        metrics = ats.get("metrics") or {}
        for warn in ats.get("warnings") or []:
            if "passive duty-style" in warn or "icon/emoji glyphs" in warn or "non-standard section heading" in warn:
                resume_probs.append(f"ATS formatting/wording: {warn}")
            elif "low bullet quantification" in warn and (metrics.get("total_bullets") or 0) >= 4:
                resume_probs.append(f"ATS bullet rigor: {warn}")

    if listing:
        company = (listing.get("company") or "").strip()
        if cover.strip() and company and not alignment.get("company_in_cover", True):
            cover_probs.append(f"cover letter does not mention target company '{company}'")
        if resume.strip():
            jd_match = alignment.get("jd_match") or {}
            if jd_match:
                overall = jd_match.get("overall_score", 100)
                breakdown = jd_match.get("breakdown") or {}
                kw_sem = breakdown.get("keyword_semantic_40", 40.0)
                title_25 = breakdown.get("title_alignment_25", 25.0)
                cos_sim = jd_match.get("cosine_similarity", 1.0)
                if overall < 50 or kw_sem < 10.0 or (cos_sim < 0.15 and title_25 < 10.0):
                    missing = ", ".join((jd_match.get("missing_keywords") or [])[:5])
                    resume_probs.append(
                        f"low JD alignment score: {overall}/100 (cosine {cos_sim:.2f}, "
                        f"title {title_25}/25; missing JD terms: {missing or 'n/a'})"
                    )

    return {
        "resume": list(dict.fromkeys(resume_probs)),
        "cover": list(dict.fromkeys(cover_probs)),
        "shared": list(dict.fromkeys(shared_probs)),
    }


def validate(docs: dict, listing: dict | None = None) -> list[str]:
    """Return a list of problems. Empty list means the docs are safe to send."""
    classified = validate_classified(docs, listing=listing)
    flat = classified["resume"] + classified["cover"] + classified["shared"]
    return list(dict.fromkeys(flat))


def _safe_slug(text: str, limit: int = 40) -> str:
    """Filename-safe slug: letters, digits and single hyphens only."""
    t = re.sub(r"[^A-Za-z0-9]+", "-", str(text or "")).strip("-")
    return (t[:limit].strip("-") or "untitled")


def _candidate_name() -> str:
    """Sam's name as it should appear in a filename."""
    name = (_FACTS.get("candidate") or {}).get("name")
    if name:
        return _safe_slug(name, 30)
    for line in _profile_text().splitlines():
        line = line.strip()
        if line.startswith("#"):
            m = re.search(r"Ludwig", line)
            if m:
                return _safe_slug(line.lstrip("#").split("—")[-1].strip(), 30)
    return "Sam-Ludwig"


def render_pdfs(listing_id: str, docs: dict, listing: dict | None = None) -> dict[str, Path]:
    out = OUT_DIR / str(listing_id)
    out.mkdir(parents=True, exist_ok=True)
    listing = listing or {}
    # Recruiter-friendly filenames: Name_Company_Role_Resume.pdf
    stem = "_".join(filter(None, (
        _candidate_name(),
        _safe_slug(listing.get("company", ""), 24),
        _safe_slug(listing.get("role") or listing.get("title", ""), 32),
    )))
    paths = {}
    jobs = []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        for key, name, label in (
            ("resume_markdown", "resume", "Resume"),
            ("cover_letter_markdown", "cover_letter", "CoverLetter"),
        ):
            md = out / f"{name}.md"
            md.write_text(docs[key], encoding="utf-8")
            pdf = out / f"{stem}_{label}.pdf"
            cmd = [sys.executable, str(ROOT / "scripts" / "render_resume_pdf.py"),
                   "--strip-confirm", str(md), str(pdf)]
            jobs.append((name, pdf, pool.submit(
                lambda: subprocess.run(cmd, capture_output=True, text=True, timeout=180))))
        for name, pdf, fut in jobs:
            proc = fut.result()
            if proc.returncode != 0 or not pdf.exists():
                raise BespokeError(f"PDF render failed for {name}: {proc.stderr.strip()[:400]}")
            paths[name] = pdf
    return paths


def verify_rendered_pdfs(paths: dict[str, Path]) -> list[str]:
    """Verify rendered PDF page limits, selectable text, and zero leaked markers."""
    problems: list[str] = []
    limits = {"resume": (1, 2), "cover_letter": (1, 1)}
    try:
        from pypdf import PdfReader
    except ImportError:
        PdfReader = None  # type: ignore[assignment]
    try:
        import guardrail_check as gc
    except ImportError:
        gc = None  # type: ignore[assignment]

    for name, pdf_path in paths.items():
        if not pdf_path.exists() or pdf_path.stat().st_size == 0:
            problems.append(f"rendered PDF missing or empty: {name}")
            continue
        if PdfReader is not None:
            try:
                pages = len(PdfReader(str(pdf_path)).pages)
                lo, hi = limits.get(name, (1, 2))
                if not (lo <= pages <= hi):
                    problems.append(f"{name} PDF is {pages} page(s) (expected {lo}-{hi})")
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{name} PDF unreadable by pypdf: {exc}")
        if gc is not None:
            try:
                extracted = gc.extract_pdf_text(pdf_path.read_bytes())
                if len(extracted.strip()) < 80:
                    problems.append(f"{name} PDF has insufficient selectable text ({len(extracted.strip())} chars)")
                for tok in PLACEHOLDER_TOKENS:
                    if tok.lower() in extracted.lower():
                        problems.append(f"{name} PDF leaked placeholder '{tok}'")
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{name} PDF text extraction failed: {exc}")
    return problems


def _find_gdrive() -> str:
    """Locate the gdrive CLI. launchd and plain shells often lack the
    Antigravity plugin bin directory on PATH, so fall back to known paths."""
    explicit = os.environ.get("GDRIVE_BIN")
    if explicit and Path(explicit).exists():
        return explicit
    found = shutil.which("gdrive")
    if found:
        return found
    for cand in (
        Path.home() / ".gemini" / "antigravity" / "bin" / "gdrive",
        Path("/opt/homebrew/bin/gdrive"),
        Path("/usr/local/bin/gdrive"),
    ):
        if cand.exists():
            return str(cand)
    raise BespokeError(
        "gdrive CLI not found. Install it or set GDRIVE_BIN to its path."
    )


def upload_to_drive(paths: dict[str, Path]) -> dict[str, str]:
    """Upload PDFs to the configured Drive folder. Returns {name: file_id}."""
    cfg = json.loads((DATA / "gas_config.json").read_text(encoding="utf-8"))
    folder = cfg.get("drive_folder_id") or ""
    if not folder:
        raise BespokeError("drive_folder_id missing from data/gas_config.json")
    gdrive = _find_gdrive()
    ids: dict[str, str] = {}
    for name, path in paths.items():
        proc = subprocess.run(
            [gdrive, "mutate", "upload", str(path), "--parent", folder,
             "--mime-type", "application/pdf", "--json"],
            capture_output=True, text=True, timeout=180,
        )
        if proc.returncode != 0:
            raise BespokeError(f"Drive upload failed for {name}: {(proc.stderr or proc.stdout).strip()[:400]}")
        try:
            payload = json.loads(proc.stdout)
            fid = payload.get("id") or (payload.get("file") or {}).get("id")
        except json.JSONDecodeError:
            fid = None
        if not fid:
            m = re.search(r'"id"\s*:\s*"([A-Za-z0-9_-]{20,})"', proc.stdout)
            fid = m.group(1) if m else ""
        if not fid:
            raise BespokeError(f"Drive upload for {name} returned no file id")
        ids[name] = fid
    return ids


COVER_SYSTEM = """You write one cover letter for Sam Ludwig. Nothing else.

Return ONLY a JSON object: {"cover_letter_markdown": "..."}

HARD REQUIREMENTS:
- 280-340 words. Count them before answering. Under 250 is a failure.
- Four paragraphs of roughly 70-90 words each, plain prose only (no `#` headings,
  no `---`/`***` dividers, no placeholders like `[Company Name]`).
- Explicitly name the target company in Paragraph 1 (and optionally Paragraph 4) -
  omitting the employer name is an automatic failure.
- Australian English. Plain, direct, confident. No adjectives doing the work
  of evidence.

PARAGRAPH 1 - HOOK (70-90 words). Name the target company and open on the
employer's operational reality or the problem this role exists to solve. Do NOT
open with "I am writing to", "I am excited", "I am confident", "I am drawn to",
"To whom it may concern", or the job title.

PARAGRAPH 2 - PROOF (70-90 words). One quantified achievement from the profile
that maps to the ad's single biggest requirement. Name the system, the scale,
the outcome.

PARAGRAPH 3 - PROOF + GAP (70-90 words). A second, different proof point, then
one calm sentence covering May 2026 to now. Do not apologise and do not
over-explain. NEVER claim consulting, freelancing, contracting, self-employed
work, volunteering or study during that period - Sam has been in a career
transition and that is the only true framing. State it plainly.

METRIC OWNERSHIP: use a verified metric only under the employer it belongs to
(87% and 100+ hours/month = Empired/Dept. of Education VIC; 95% SLA and 20%
walk-up deflection = Knosys; 100+ clinical endpoints and zero downtime = St John
of God; 5+ intranets and 20% M365 adoption = Engage Squared; Australia Post and
NBN have NO numeric metrics). Never move a metric to another employer.

PARAGRAPH 4 - CLOSE (40-60 words). Availability, work rights, licence, and
direct contact details. Never use "I look forward to", "Thank you for
considering", or "Thank you for your time and consideration". Example compliant
close:
"I am an Australian Citizen (Full Work Rights) with a Full Victorian Driver's Licence and own vehicle, available immediately in Melbourne. Please contact me on 0405 993 245 or sam.ludwig@gmail.com to arrange a discussion.

Kind regards,
Sam Ludwig"

BANNED: "I am writing to", "I am excited", "I am confident in my ability",
"I am particularly drawn to", "I look forward to", "Thank you for considering",
"Thank you for your time and consideration", "I would welcome the opportunity",
"as advertised", "highly motivated", "passionate", "dynamic", "leverage",
"leveraged", "synergy", "synergised", "delve", "tapestry", "testament to",
"thrilled to apply", "to whom it may concern", "dear sir/madam",
"responsible for", "tailored", "bespoke resume/cover letter".
Never reveal that this letter was generated or tailored for this ad.
Never emit structural labels ("Paragraph 1", "Hook:", "Proof 2") - prose only.
Do not restate the resume bullet-for-bullet. Argue fit; the resume proves it.
Never invent a fact, date, employer, metric or certification. Use only the
verified metrics: 660,000+ active users, 1,000+ site collections, 99.9%
platform uptime, 95% SLA resolution, >90% SLA compliance, 40+ concurrent
escalations, 87% faster cloud data compilation, 25% faster deployment cycles,
20% less manual patching, 15% fewer recurring incidents, 100+ clinical
endpoints migrated, 200+ high-risk site collections audited, 100+ hours/month
saved, 20% walk-up queue deflection, 30+ runbooks.
Use ONLY those exact verified percentages (99.9%, 95%, >90%, 87%, 25%, 20%,
15%) - do NOT use 100% or 99%."""


def _clean_letter(text: str) -> str:
    """Remove structural scaffolding the model sometimes emits.

    Models occasionally label their sections ("## Paragraph 1", "Hook:",
    "PROOF 2 -"). Those must never reach a recruiter, so strip any heading
    or label line that is not real prose.
    """
    out: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            out.append("")
            continue
        # Drop markdown headings and bare structural labels.
        if stripped.startswith("#"):
            continue
        # Strip bold/italic wrappers around a structural label (e.g. **Paragraph 1**).
        label_only = re.sub(r"^\*\*(.+?)\*\*$", r"\1", stripped).strip()
        if re.match(r"^(paragraph|para|hook|proof(?: point)?|close|opening|"
                    r"body|intro(?:duction)?)\s*\d*\s*[:.\-–—]?\s*$",
                    label_only, re.I):
            continue
        if re.match(r"^(paragraph|para|hook|proof(?: point)?|close)\s*\d+\s*[:.\-–—]",
                    stripped, re.I):
            stripped = re.sub(r"^(paragraph|para|hook|proof(?: point)?|close)\s*\d+\s*[:.\-–—]\s*",
                              "", stripped, flags=re.I)
        out.append(stripped)
    paras = [p.strip() for p in "\n".join(out).split("\n\n") if p.strip()]
    return "\n\n".join(paras)


def _write_cover_letter(
    orc,
    model_id: str,
    listing: dict,
    profile: str,
    resume_md: str,
    api_key: str = "",
    *,
    fix_problems: list[str] | None = None,
    previous_draft: str = "",
) -> str:
    """Dedicated cover-letter pass with its own token budget."""
    jd = _listing_jd_text(listing)[:9000]
    facts = fact_sheet()
    company = (listing.get("company") or "").strip()
    company_rule = (
        f'Explicitly name "{company}" in Paragraph 1 (and optionally Paragraph 4) - '
        "omitting the employer name is an automatic failure."
        if company else
        "Explicitly name the target employer in Paragraph 1."
    )
    user = f"""Write the cover letter for this job.

JOB TITLE: {listing.get('role') or listing.get('title') or ''}
COMPANY: {company}
LOCATION: {listing.get('location') or ''}

JOB ADVERTISEMENT:
{jd}

SAM'S VERIFIED PROFILE (SINGLE SOURCE OF TRUTH - full master resume):
{profile[:60000]}

DISTILLED FACT SHEET (authoritative hard facts):
{facts[:12000]}

THE RESUME ALREADY SENT (do not repeat it - complement it):
{resume_md[:3000]}

MANDATORY RULES FOR THIS LETTER:
- {company_rule}
- Write 280-340 words in four plain-prose paragraphs (no headings, no dividers).
- Cover May 2026 - Present as a career transition. Do NOT write that Sam was
  consulting, freelancing, contracting, self-employed, volunteering or
  studying — each of those phrases causes an automatic rejection.
- Only use a metric under the employer that owns it (see METRIC OWNERSHIP).
- Never use "I look forward to", "Thank you for considering", or unverified percentages (do NOT use 100% or 99%).
Return the JSON object only."""
    messages = [
        {"role": "system", "content": COVER_SYSTEM},
        {"role": "user", "content": user},
    ]
    temperature = 0.5
    if fix_problems:
        temperature = 0.25
        if previous_draft.strip():
            messages.append(
                {
                    "role": "assistant",
                    "content": json.dumps({"cover_letter_markdown": previous_draft}, ensure_ascii=False),
                }
            )
        fix_bullets = "\n- ".join(fix_problems)
        messages.append(
            {
                "role": "user",
                "content": (
                    "Your previous cover letter draft failed these checks:\n"
                    f"- {fix_bullets}\n\n"
                    f"Rewrite the cover letter fixing every listed issue. {company_rule} "
                    "Preserve only verified facts and metrics from the profile/fact sheet. "
                    "Return ONLY the JSON object {\"cover_letter_markdown\": \"...\"}."
                ),
            }
        )
    # The letter is the piece recruiters actually read, so it gets its own
    # pass and a full budget. Model choice: BESPOKE_LETTER_MODEL wins, then the
    # same capability-ranked model the resume used (reproducible + already
    # known to be available), then whatever pick_model() returns. The previous
    # hardcoded id made the entire run fail whenever that model was not
    # routable, which is exactly the kind of outage that must not lose the work.
    letter_model = (os.environ.get("BESPOKE_LETTER_MODEL") or "").strip()
    if not letter_model:
        letter_model = model_id or orc.route("cover_letter")[0]
    try:
        out = orc.chat(
            messages,
            model=letter_model, task="cover_letter", json_mode=True, max_tokens=6000,
            temperature=temperature, reasoning_effort="low", key=api_key,
        )
    except Exception:
        # Any provider-side failure (rate limit, outage, unknown model) falls
        # back to the model the resume already used, so a bad letter model can
        # never lose the whole run. Re-raise when there is nothing to fall back to.
        if not model_id or model_id == letter_model:
            raise
        out = orc.chat(
            messages,
            model=model_id, task="cover_letter", json_mode=True, max_tokens=6000,
            temperature=temperature, reasoning_effort="low", key=api_key,
        )
    raw_text = out["text"]
    try:
        data = json.loads(raw_text)
        if not isinstance(data, dict):
            raise BespokeError("cover letter model returned non-object JSON")
        return _clean_letter((data.get("cover_letter_markdown") or "").strip())
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw_text, re.S)
        if m:
            try:
                data = json.loads(m.group(0))
                if not isinstance(data, dict):
                    raise BespokeError("cover letter model returned non-object JSON")
                return _clean_letter((data.get("cover_letter_markdown") or "").strip())
            except json.JSONDecodeError:
                pass
    return _clean_letter(raw_text.strip())


def _parse_json_dict(text: str, error_msg: str) -> dict:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise BespokeError(error_msg)
        try:
            parsed = json.loads(m.group(0))
        except json.JSONDecodeError as exc:
            raise BespokeError(error_msg) from exc
    if not isinstance(parsed, dict):
        raise BespokeError(error_msg)
    return parsed


def _classify_recruiter_blockers(
    blockers: list[str],
    docs: dict,
    listing: dict | None = None,
) -> tuple[list[str], list[str]]:
    """Partition fixable recruiter blockers into (resume_blockers, cover_blockers)."""
    resume_blockers: list[str] = []
    cover_blockers: list[str] = []
    classified = validate_classified(docs, listing=listing)
    cover_det = set(classified["cover"])
    resume_det = set(classified["resume"])

    for blocker in blockers:
        if blocker.startswith("deterministic check: "):
            msg = blocker[len("deterministic check: "):]
            in_cover = msg in cover_det
            in_resume = msg in resume_det
            if in_cover and not in_resume:
                cover_blockers.append(blocker)
                continue
            if in_resume and not in_cover:
                resume_blockers.append(blocker)
                continue
            if in_cover and in_resume:
                resume_blockers.append(blocker)
                cover_blockers.append(blocker)
                continue

        bl = blocker.lower()
        mentions_cover = any(
            k in bl
            for k in (
                "cover letter", "cover_letter", "cover-letter",
                "target company", "opener", "closer",
                "paragraph 1", "paragraph 2", "paragraph 3", "paragraph 4",
                "structural label", "horizontal rule",
            )
        )
        mentions_resume = bool(
            re.search(r"\b(?:resume|cv|bullet|bullets|top third|section heading)\b", bl)
        )
        if mentions_cover and not mentions_resume:
            cover_blockers.append(blocker)
        elif mentions_resume and not mentions_cover:
            resume_blockers.append(blocker)
        elif mentions_cover and mentions_resume:
            resume_blockers.append(blocker)
            cover_blockers.append(blocker)
        else:
            resume_blockers.append(blocker)

    return resume_blockers, cover_blockers


def generate(listing_id: str, *, force: bool = False, dry_run: bool = False,
             upload: bool = True, api_key: str = "") -> dict:
    import openrouter_client as orc

    heal_stale_jobs()
    state = load_state()
    existing = state.get(str(listing_id)) or {}
    if existing.get("status") == "ready" and not force:
        return {"ok": True, "cached": True, **existing}
    # Recover a job that was interrupted (server restart, crash, kill). A
    # record stuck on "generating" past the max runtime is dead, not running.
    if existing.get("status") == "generating":
        try:
            started = datetime.fromisoformat(existing.get("started") or "")
            age = (datetime.now().astimezone() - started).total_seconds()
        except (ValueError, TypeError):
            age = STALE_JOB_SECONDS + 1
        if age > STALE_JOB_SECONDS:
            existing = {**existing, "status": "failed",
                        "error": "Previous run was interrupted before finishing."}

    # Resolve the listing first so the in-progress record carries the company
    # and role the UI needs to name the job in a notification.
    listing = _ensure_listing_description(find_listing(listing_id))
    profile = _profile_text()
    state[str(listing_id)] = {
        "listing_id": str(listing_id),
        "company": listing.get("company", ""),
        "role": listing.get("role") or listing.get("title", ""),
        "status": "generating",
        "started": _now(),
    }
    _persist_entry(listing_id, state[str(listing_id)])

    try:
        _model_override = (os.environ.get("BESPOKE_MODEL") or "").strip()
        model = {"id": _model_override or orc.route("resume_cover_letter")[0]}
        result = orc.chat(
            [{"role": "system", "content": SYSTEM_PROMPT},
             {"role": "user", "content": build_prompt(listing, profile)}],
            model=model["id"], task="resume_cover_letter", json_mode=True,
            max_tokens=12000, temperature=0.35,
            reasoning_effort="low", key=api_key,
        )
        docs = _parse_json_dict(result["text"], "model did not return JSON")

        # The combined call often under-writes the letter while spending its
        # budget on the resume. Generate the letter in its own pass so it gets
        # a full budget and undivided attention.
        docs["cover_letter_markdown"] = _write_cover_letter(
            orc, model["id"], listing, profile, docs.get("resume_markdown", ""),
            api_key=api_key,
        )
        docs = _localize_docs(docs)

        cover_retries = 0
        resume_retries = 0
        while True:
            classified = validate_classified(docs, listing=listing)
            resume_errs = classified["resume"] + classified["shared"]
            cover_errs = classified["cover"] + classified["shared"]
            if not resume_errs and not cover_errs:
                break

            if cover_errs and not resume_errs:
                if cover_retries >= MAX_COVER_RETRIES:
                    break
                docs["cover_letter_markdown"] = _write_cover_letter(
                    orc,
                    model["id"],
                    listing,
                    profile,
                    docs.get("resume_markdown", ""),
                    api_key=api_key,
                    fix_problems=cover_errs,
                    previous_draft=docs.get("cover_letter_markdown", ""),
                )
                docs = _localize_docs(docs)
                cover_retries += 1
                continue

            if resume_errs and not cover_errs:
                if resume_retries >= MAX_RESUME_RETRIES:
                    break
                prev_resume = docs.get("resume_markdown", "")
                passing_cover = docs.get("cover_letter_markdown", "")
                fix = (
                    "Your previous resume output failed these checks:\n- "
                    + "\n- ".join(resume_errs)
                    + "\n\nIf any check mentions 'metric misattribution' or 'unverified "
                    "metric', the number was used under the wrong employer (METRIC "
                    "OWNERSHIP is in the system prompt) or does not exist at all. Move "
                    "it to its owning employer or delete it — never reuse or invent a "
                    "metric. Rewrite the resume fixing every issue while keeping all "
                    "facts identical. "
                    "Return the same JSON object only."
                )
                result = orc.chat(
                    [{"role": "system", "content": SYSTEM_PROMPT},
                     {"role": "user", "content": build_prompt(listing, profile)},
                     {"role": "assistant", "content": json.dumps(docs, ensure_ascii=False)},
                     {"role": "user", "content": fix}],
                    model=model["id"], task="resume_repair", json_mode=True,
                    max_tokens=12000, temperature=0.25,
                    reasoning_effort="low", key=api_key,
                )
                rewritten = _parse_json_dict(result["text"], "model did not return JSON on retry")
                new_resume = (rewritten.get("resume_markdown") or "").strip()
                if new_resume:
                    docs["resume_markdown"] = rewritten["resume_markdown"]
                elif not prev_resume.strip():
                    raise BespokeError("model returned empty resume_markdown on retry")
                if rewritten.get("tailoring_notes"):
                    docs["tailoring_notes"] = rewritten["tailoring_notes"]
                docs["cover_letter_markdown"] = passing_cover
                docs = _localize_docs(docs)
                resume_retries += 1
                continue

            # Both resume and cover failed.
            if resume_retries >= MAX_RESUME_RETRIES:
                break
            prev_resume = docs.get("resume_markdown", "")
            prev_cover = docs.get("cover_letter_markdown", "")
            fix = (
                "Your previous resume output failed these checks:\n- "
                + "\n- ".join(resume_errs)
                + "\n\nRewrite the resume fixing every issue while keeping all facts identical. "
                "Return the same JSON object only."
            )
            result = orc.chat(
                [{"role": "system", "content": SYSTEM_PROMPT},
                 {"role": "user", "content": build_prompt(listing, profile)},
                 {"role": "assistant", "content": json.dumps(docs, ensure_ascii=False)},
                 {"role": "user", "content": fix}],
                model=model["id"], task="resume_repair", json_mode=True,
                max_tokens=12000, temperature=0.25,
                reasoning_effort="low", key=api_key,
            )
            rewritten = _parse_json_dict(result["text"], "model did not return JSON on retry")
            new_resume = (rewritten.get("resume_markdown") or "").strip()
            if new_resume:
                docs["resume_markdown"] = rewritten["resume_markdown"]
            elif not prev_resume.strip():
                raise BespokeError("model returned empty resume_markdown on retry")
            if rewritten.get("tailoring_notes"):
                docs["tailoring_notes"] = rewritten["tailoring_notes"]
            docs["cover_letter_markdown"] = _write_cover_letter(
                orc,
                model["id"],
                listing,
                profile,
                docs.get("resume_markdown", ""),
                api_key=api_key,
                fix_problems=cover_errs,
                previous_draft=prev_cover,
            )
            docs = _localize_docs(docs)
            resume_retries += 1

        problems = validate(docs, listing=listing)
        if problems:
            # Keep the best draft + the blockers so the failure is actionable,
            # not a dead end: Sam can see exactly what the docs claimed.
            _save_drafts(listing_id, docs)
            raise BespokeError("validation failed: " + "; ".join(problems))

        # Recruiter-agent approval gate: a second, adversarial LLM pass reviews
        # the docs against the source of truth before they are marked ready.
        # Failure is not fatal - the docs are parked as "pending_approval"
        # with the blockers recorded, and can be regenerated or reviewed again.
        recruiter: dict = {}
        try:
            import recruiter_agent as ra
            verdict = ra.review_docs(listing, docs.get("resume_markdown", ""),
                                     docs.get("cover_letter_markdown", ""),
                                     model_id=None, api_key=api_key)
            recruiter = {"verdict": verdict["verdict"], "score": verdict["score"],
                         "blockers": verdict["blockers"], "warnings": verdict["warnings"]}
            reviews = ra.load_reviews()
            reviews[str(listing_id)] = {"listing_id": str(listing_id),
                                        "company": listing.get("company", ""),
                                        "role": listing.get("role") or listing.get("title", ""),
                                        **verdict}
            ra.save_reviews(reviews)
            ra._write_review_file(listing_id, verdict)
        except Exception as exc:  # noqa: BLE001 - never lose the docs over a reviewer outage
            recruiter = {"verdict": "skipped", "error": str(exc)[:300]}

        # Self-healing loop: on a recruiter rejection with fixable blockers,
        # stage corrective rewrites in cand_docs, validate them cleanly,
        # re-review, and commit docs = cand_docs only if validation succeeds.
        # Bounded by MAX_RECRUITER_RETRIES so an unfixable doc stops instead of
        # burning tokens in an endless rewrite-review loop.
        recruiter_retries = 0
        while (recruiter.get("verdict") == "rejected"
               and recruiter.get("blockers")
               and recruiter_retries < MAX_RECRUITER_RETRIES):
            recruiter_retries += 1
            fixable = [b for b in recruiter["blockers"]
                       if "score below threshold" not in b]
            if not fixable:
                break
            try:
                cand_docs = dict(docs)
                retry_result = result
                resume_blockers, cover_blockers = _classify_recruiter_blockers(
                    fixable, cand_docs, listing=listing
                )
                if cover_blockers and not resume_blockers:
                    cand_docs["cover_letter_markdown"] = _write_cover_letter(
                        orc,
                        model["id"],
                        listing,
                        profile,
                        cand_docs.get("resume_markdown", ""),
                        api_key=api_key,
                        fix_problems=cover_blockers[:10],
                        previous_draft=cand_docs.get("cover_letter_markdown", ""),
                    )
                else:
                    target_blockers = resume_blockers or fixable
                    fix = (
                        "A recruiter reviewer REJECTED your resume with these blockers:\n- "
                        + "\n- ".join(target_blockers[:10])
                        + "\n\nRewrite, fixing every blocker. Keep every fact, date, "
                        "employer and metric identical to the verified profile. "
                        "Return the same JSON object only."
                    )
                    retry_result = orc.chat(
                        [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": build_prompt(listing, profile)},
                         {"role": "assistant", "content": json.dumps(cand_docs, ensure_ascii=False)},
                         {"role": "user", "content": fix}],
                        model=model["id"], task="doc_rewrite_after_review",
                        json_mode=True, max_tokens=12000,
                        temperature=0.25, reasoning_effort="low", key=api_key,
                    )
                    rewritten = _parse_json_dict(
                        retry_result["text"], "post-rejection rewrite did not return JSON"
                    )
                    new_resume = (rewritten.get("resume_markdown") or "").strip()
                    if not new_resume:
                        raise BespokeError("post-rejection rewrite returned empty resume_markdown")
                    cand_docs["resume_markdown"] = rewritten["resume_markdown"]
                    if rewritten.get("tailoring_notes"):
                        cand_docs["tailoring_notes"] = rewritten["tailoring_notes"]
                    if cover_blockers:
                        cand_docs["cover_letter_markdown"] = _write_cover_letter(
                            orc,
                            model["id"],
                            listing,
                            profile,
                            cand_docs.get("resume_markdown", ""),
                            api_key=api_key,
                            fix_problems=cover_blockers[:10],
                            previous_draft=docs.get("cover_letter_markdown", ""),
                        )
                    else:
                        cand_docs["cover_letter_markdown"] = docs.get("cover_letter_markdown", "")

                cand_docs = _localize_docs(cand_docs)
                post_classified = validate_classified(cand_docs, listing=listing)
                if (
                    post_classified["cover"]
                    and not post_classified["resume"]
                    and not post_classified["shared"]
                ):
                    cand_docs["cover_letter_markdown"] = _write_cover_letter(
                        orc,
                        model["id"],
                        listing,
                        profile,
                        cand_docs.get("resume_markdown", ""),
                        api_key=api_key,
                        fix_problems=post_classified["cover"],
                        previous_draft=cand_docs.get("cover_letter_markdown", ""),
                    )
                    cand_docs = _localize_docs(cand_docs)
                post_problems = validate(cand_docs, listing=listing)
                if post_problems:
                    raise BespokeError(
                        "post-rejection rewrite failed validation: " + "; ".join(post_problems)
                    )
                verdict = ra.review_docs(listing, cand_docs.get("resume_markdown", ""),
                                         cand_docs.get("cover_letter_markdown", ""),
                                         model_id=None, api_key=api_key)
                docs = cand_docs
                result = retry_result
                recruiter = {"verdict": verdict["verdict"], "score": verdict["score"],
                             "blockers": verdict["blockers"], "warnings": verdict["warnings"],
                             "retried": True}
                reviews = ra.load_reviews()
                reviews[str(listing_id)] = {"listing_id": str(listing_id),
                                            "company": listing.get("company", ""),
                                            "role": listing.get("role") or listing.get("title", ""),
                                            **verdict}
                ra.save_reviews(reviews)
                ra._write_review_file(listing_id, verdict)
            except Exception as exc:  # noqa: BLE001 - keep the original validated docs & verdict
                recruiter["retry_error"] = str(exc)[:300]
                break  # a broken retry must not loop again on the same failure
        if recruiter_retries >= MAX_RECRUITER_RETRIES and recruiter.get("verdict") == "rejected":
            recruiter["retry_budget_exhausted"] = True
        approved = recruiter.get("verdict") == "approved"

        alignment = analyze_alignment(docs, listing)
        word_counts = {
            "resume": _word_count(docs.get("resume_markdown", "")),
            "cover_letter": _word_count(docs.get("cover_letter_markdown", "")),
        }
        model_used = result.get("model", "")
        if dry_run:
            state[str(listing_id)].update({
                "status": "validated",
                "model": model_used,
                "usage": result.get("usage", {}),
                "word_counts": word_counts,
                "alignment": {
                    "jd_score": (alignment.get("jd_match") or {}).get("overall_score"),
                    "quantified_pct": ((alignment.get("ats_audit") or {}).get("metrics") or {}).get("quantified_pct"),
                    "company_in_cover": alignment.get("company_in_cover"),
                },
            })
            _persist_entry(listing_id, state[str(listing_id)])
            return {
                "ok": True,
                "dry_run": True,
                "problems": [],
                "model": model_used,
                "alignment": alignment,
                "word_counts": word_counts,
                "recruiter": recruiter,
            }

        paths = render_pdfs(listing_id, docs, listing)
        pdf_problems = verify_rendered_pdfs(paths)
        if pdf_problems:
            raise BespokeError("PDF verification failed: " + "; ".join(pdf_problems))
        file_ids: dict[str, str] = {}
        upload_error = ""
        if upload:
            try:
                file_ids = upload_to_drive(paths)
            except BespokeError as exc:
                # The PDFs exist and are valid; only the Drive copy failed.
                # Keep them usable locally instead of discarding the work.
                upload_error = str(exc)[:400]

        state[str(listing_id)].update({
            "status": "ready" if approved else "pending_approval",
            "recruiter_verdict": recruiter.get("verdict", "skipped"),
            "recruiter_score": recruiter.get("score"),
            "recruiter_blockers": (recruiter.get("blockers") or [])[:10],
            "recruiter_retries": recruiter_retries,
            "retry_budget_exhausted": recruiter.get("retry_budget_exhausted", False),
            "upload_error": upload_error,
            "model": model_used,
            "usage": result.get("usage", {}),
            "finished": _now(),
            "resume_pdf": str(paths["resume"].relative_to(ROOT)),
            "cover_pdf": str(paths["cover_letter"].relative_to(ROOT)),
            "drive_file_ids": file_ids,
            "tailoring_notes": docs.get("tailoring_notes", "")[:1000],
            "alignment": {
                "jd_score": (alignment.get("jd_match") or {}).get("overall_score"),
                "quantified_pct": ((alignment.get("ats_audit") or {}).get("metrics") or {}).get("quantified_pct"),
                "missing_keywords": ((alignment.get("jd_match") or {}).get("missing_keywords") or [])[:8],
                "company_in_cover": alignment.get("company_in_cover"),
            },
        })
        if not approved:
            # Keep the drafts (markdown + already-rendered PDFs above) so a
            # pending_approval / rejected job is always inspectable.
            try:
                _save_drafts(listing_id, docs)
            except Exception:
                pass
            state[str(listing_id)]["draft_resume_md"] = (docs.get("resume_markdown") or "")[:20000]
            state[str(listing_id)]["draft_cover_md"] = (docs.get("cover_letter_markdown") or "")[:20000]
        _persist_entry(listing_id, state[str(listing_id)])
        return {"ok": True, **state[str(listing_id)]}
    except Exception as exc:  # noqa: BLE001 - surface the reason to the UI
        state[str(listing_id)].update({"status": "failed", "error": str(exc)[:600], "finished": _now()})
        _persist_entry(listing_id, state[str(listing_id)])
        raise


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate bespoke resume + cover letter")
    ap.add_argument("--listing", help="listing id")
    ap.add_argument("--force", action="store_true", help="regenerate even if cached")
    ap.add_argument("--dry-run", action="store_true", help="generate + validate, no PDF/upload")
    ap.add_argument("--no-upload", action="store_true", help="render PDFs but skip Drive")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--heal", action="store_true", help="mark stale 'generating' jobs as failed")
    args = ap.parse_args()

    if args.heal:
        healed = heal_stale_jobs()
        print(f"healed {len(healed)} stale job(s): {', '.join(healed) if healed else 'none'}")
        return 0
    if args.status:
        st = load_state()
        if not st:
            print("no bespoke docs generated yet")
            return 0
        for lid, row in sorted(st.items()):
            print(f"{lid:12} {row.get('status','?'):10} {row.get('company','')[:24]:24} {row.get('role','')[:30]}")
        return 0
    if not args.listing:
        ap.print_help()
        return 2
    try:
        out = generate(args.listing, force=args.force, dry_run=args.dry_run,
                       upload=not args.no_upload)
        print(json.dumps(out, indent=2)[:2000])
        return 0
    except BespokeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
