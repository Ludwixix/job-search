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
                      ("AZ-104", "RSA", "WWCC", "Working with Children"))
# AI-slop and weak-writing patterns the research docs say recruiters reject.
SLOP_PATTERNS = (
    r"i am writing to (express|apply)",
    r"in today'?s (fast-paced|digital|competitive)",
    r"\b(leverage|synerg(?:y|ies|istic)|spearhead(?:ed|ing)?|dynamic self-starter)\b",
    r"\bresults-driven professional\b",
    r"\bproven track record of excellence\b",
    r"\bhit the ground running\b",
    r"\bpassionate about\b",
    r"\bnot only .{0,60} but (?:also|I)\b",
    r"\bresponsible for\b",
    r"i look forward to hearing from you",
    # Never expose the tailoring process inside a submitted document.
    r"\btailor(?:ed|ing)?\b",
    r"\bcustomi[sz]ed for (?:this|the) role\b",
    r"\brole match\b",
    r"\boptimised for this role\b",
    r"\bATS[- ](?:friendly|optimised|compliant)\b",
    r"\bhighly motivated\b",
    r"\bi am (?:excited|confident in my ability|particularly drawn)\b",
    r"\bthank you for considering my application\b",
    r"\bi would welcome the opportunity\b",
    r"\bas advertised\b",
    r"(?m)^\s*#{1,6}\s*paragraph\b",
    r"(?m)^\s*paragraph\s*\d+\s*$",
) + tuple(re.escape(p) for p in (_FACTS.get("banned_phrases") or []))
# A term repeated more than this many times reads as keyword stuffing.
MAX_TERM_REPEATS = 9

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
ALLOWED_CERTS = ("AZ-900", "AZ-104", "ITIL 4 Foundation", "CSM", "ISO 27001")
RESUME_MAX_WORDS = 950
# A generation normally takes ~2 minutes; anything older than this is dead.
STALE_JOB_SECONDS = 900
COVER_MIN_WORDS, COVER_MAX_WORDS = 230, 400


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


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE_FILE)


def find_listing(listing_id: str) -> dict:
    listings = json.loads((DATA / "listings.json").read_text(encoding="utf-8"))
    rows = listings.get("listings") if isinstance(listings, dict) else listings
    for row in rows or []:
        if str(row.get("id")) == str(listing_id):
            return row
    raise BespokeError(f"listing {listing_id} not found in data/listings.json")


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

FACTS (never change, never embellish):
- 8+ years of IT infrastructure and software experience, plus 2 years of
  commercial HVAC and telecommunications field work.
- Year-only dates: Empired / Capgemini Australia (Dept. of Education VIC)
  2021 - 2026; St John of God Health Care 2025 - 2026; Australia Post 2026;
  Knosys 2020 - 2021; Engage Squared 2018 - 2020; NBN HFC 2016 - 2017;
  PolaAir HVAC 2016 - 2018.
- Qualifications held: Diploma of Information Technology; Full Victorian
  Driver's Licence (Manual & Automatic) + own reliable vehicle; White Card
  (CPCCWHS101); ACMA Open Cabler Registration; AZ-900, AZ-104, ITIL 4
  Foundation, CSM, ISO 27001.
- Employment gap: May 2026 - Present. Label it honestly as "Career Transition
  & Technical Consolidation". Never conceal it and never invent work in it.
- NEVER mention RSA, WWCC or Working with Children. Sam does not hold them.
- Never invent employers, dates, metrics, certifications or qualifications.
  The ONLY verified metrics are: 660,000+ users, 1,000+ site collections,
  99.9% uptime, 95% SLA resolution (Knosys), >90% SLA compliance (40+
  escalations), 87% faster cloud data compilation, 25% faster deployment
  cycles, 20% less manual patching, 15% fewer recurring incidents, 100+
  clinical endpoints migrated, 5+ intranets, 20% M365 adoption uplift, 200+
  high-risk site collections audited, 30+ runbooks, 100+ hours/month saved,
  20% walk-up queue deflection, 35% faster deployments. Do NOT invent other
  percentages, device counts, site counts or dollar figures. If you need a number you do not have,
  describe the outcome qualitatively instead.

MANDATORY HEADER (top of the resume, in the body - never a header/footer):
- Name, then one contact line with phone, email, LinkedIn and "Melbourne, VIC".
- A work-rights line that literally contains "Australian Citizen (Full Work
  Rights)". This must appear in the top quarter of page one.
- State any licence or ticket the ad requires (driver's licence, White Card,
  ACMA) in that same top block when relevant.

STYLE:
- Australian English. No US spellings.
- ATS-safe: single column, standard headings, no tables, no icons, no columns.
- Resume: HARD LIMIT 850 words (2 A4 pages). Do not exceed it. Cover letter: 280-340 words, 1 page.
- Bullets use the Google XYZ pattern: "Accomplished X by doing Y, resulting in Z".
- No AI buzzwords (leverage, synergy, spearhead, passionate, dynamic, robust).
- No placeholders, no [CONFIRM], no meta commentary, no markdown fences.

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
- Section headings must be standard: PROFESSIONAL SUMMARY, KEY SKILLS,
  PROFESSIONAL EXPERIENCE, EDUCATION & CERTIFICATIONS.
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
1. Header: name, phone, email, LinkedIn, "Melbourne, VIC". No photo, DOB,
   marital status, street address or ID numbers.
2. Targeted title: mirror the ad's exact job title.
3. PROFESSIONAL SUMMARY: 2-3 sentences, 4 lines max. Identity + years/scope +
   top 3 domain matches + one quantified achievement. Lead with technical
   authority. Banned openers: "highly motivated", "dynamic", "results-driven".
4. KEY SKILLS: grouped under 3-5 strategic pillars (e.g. Identity & Cloud,
   Endpoint Management, Automation, Security & Governance) - not one flat list.
5. PROFESSIONAL EXPERIENCE: reverse-chronological. The first 6 bullets must be
   the most relevant to this ad. At least 3 bullets must show impact, not duty.
6. EDUCATION & CERTIFICATIONS: only verified items.

NEVER EXPOSE THE TAILORING PROCESS. The document must never contain the words
"tailored", "customised for", "role match", "injected", "optimised for this
role", "ATS", or any phrase that reveals it was generated for this ad.

Return ONLY a JSON object with exactly these keys:
{"resume_markdown": "...", "cover_letter_markdown": "...", "tailoring_notes": "..."}
resume_markdown and cover_letter_markdown are plain markdown using # for the
name, ## for section headings, and - for bullets."""


def build_prompt(listing: dict, profile: str) -> str:
    jd = listing.get("description") or listing.get("summary") or ""
    facts = fact_sheet()
    return f"""Write a tailored resume and cover letter for this job.

JOB TITLE: {listing.get('role') or listing.get('title') or ''}
COMPANY: {listing.get('company') or ''}
LOCATION: {listing.get('location') or ''}
APPLY URL: {listing.get('url') or ''}

JOB ADVERTISEMENT:
{jd[:12000]}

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
and the cover letter opens on (4). Reorder or re-emphasise bullets to match
(3) - but never change a fact, date, employer or metric.

Return the JSON object only."""


def _word_count(text: str) -> int:
    return len(re.findall(r"\b[\w'-]+\b", text))


def validate(docs: dict) -> list[str]:
    """Return a list of problems. Empty list means the docs are safe to send."""
    problems: list[str] = []
    resume = docs.get("resume_markdown") or ""
    cover = docs.get("cover_letter_markdown") or ""
    if not resume.strip() or not cover.strip():
        problems.append("model returned an empty resume or cover letter")
        return problems
    blob = f"{resume}\n{cover}"
    for tok in BANNED_TOKENS:
        if re.search(rf"\b{re.escape(tok)}\b", blob, re.I):
            problems.append(f"banned credential mentioned: {tok}")
    for tok in PLACEHOLDER_TOKENS:
        if tok.lower() in blob.lower():
            problems.append(f"placeholder left in output: {tok}")
    if "```" in blob:
        problems.append("markdown code fence in output")
    # Structural labels the model sometimes leaks into the cover letter.
    if re.search(r"(?im)^\s*(?:\*\*)?(?:paragraph|para|hook|proof(?: point)?|close)\s*\d*\s*[:.\-–—]", cover):
        problems.append("structural label leaked into cover letter (e.g. 'Paragraph 1')")
    # Top-quarter triage: contact email + explicit AU work rights must be present.
    top_q = resume[: max(300, len(resume) // 4)]
    if "@" not in top_q:
        problems.append("resume top quarter missing email contact")
    if not re.search(r"\b(?:australian\s+citizen|work\s+rights)\b", top_q, re.I):
        problems.append("resume top quarter missing explicit Australian work rights statement")
    # Anti-fabrication: only these metrics are verified. Any other percentage is
    # almost certainly invented, so reject it rather than ship a false claim.
    allowed_pcts = {"99.9", "90", "95", "87", "35", "25", "20", "15"}
    for pct in re.findall(r"(\d+(?:\.\d+)?)\s*%", blob):
        if pct not in allowed_pcts:
            problems.append(f"unverified percentage in output: {pct}% (not in verified metrics)")
    rw = _word_count(resume)
    if rw > RESUME_MAX_WORDS:
        problems.append(f"resume too long: {rw} words (max {RESUME_MAX_WORDS})")
    cw = _word_count(cover)
    if not (COVER_MIN_WORDS <= cw <= COVER_MAX_WORDS):
        problems.append(f"cover letter {cw} words (want {COVER_MIN_WORDS}-{COVER_MAX_WORDS})")
    for pat in SLOP_PATTERNS:
        m = re.search(pat, blob, re.I)
        if m:
            problems.append(f"AI-slop / weak phrasing: '{m.group(0)[:50]}'")
    # Keyword stuffing: any single content word repeated too often.
    words = [w.lower() for w in re.findall(r"\b[a-z][a-z+#./-]{3,}\b", blob)]
    for w, n in Counter(words).items():
        if n > MAX_TERM_REPEATS and w not in _COMMON_WORDS:
            problems.append(f"possible keyword stuffing: '{w}' x{n}")
            break
    # A date the profile does not support is a fabrication signal. Sam's
    # earliest verified role starts in 2020, so anything earlier is invented.
    earliest = int((_FACTS.get("experience") or {}).get("earliest_verified_year") or 2020)
    for year in re.findall(r"\b(19\d{2}|20\d{2})\b", blob):
        if int(year) < earliest or int(year) > datetime.now().year:
            problems.append(f"unsupported year in output: {year} (earliest verified role is {earliest})")
    # Australian English is a hard rule of the master resume. US spellings in
    # a submitted document read as carelessness to an AU recruiter.
    try:
        from text_quality import find_us_spellings
        us = find_us_spellings(blob)
        if us:
            problems.append("US spellings in output (must be Australian English): " + ", ".join(sorted(set(us))))
    except ImportError:
        pass
    return problems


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
- Four paragraphs of roughly 70-90 words each.
- Australian English. Plain, direct, confident. No adjectives doing the work
  of evidence.

PARAGRAPH 1 - HOOK (70-90 words). Open on the employer's operational reality
or the problem this role exists to solve. Do NOT open with "I am writing to",
"I am excited", "I am confident", "I am drawn to", or the job title.

PARAGRAPH 2 - PROOF (70-90 words). One quantified achievement from the profile
that maps to the ad's single biggest requirement. Name the system, the scale,
the outcome.

PARAGRAPH 3 - PROOF + GAP (70-90 words). A second, different proof point, then
one calm sentence covering May 2026 to now. No apology, no over-explaining.

PARAGRAPH 4 - CLOSE (40-60 words). Availability, work rights, licence. One or
two lines. No "I look forward to", no "thank you for considering".

BANNED: "I am writing to", "I am excited", "I am confident in my ability",
"I am particularly drawn to", "I look forward to", "Thank you for considering",
"I would welcome the opportunity", "as advertised", "highly motivated",
"passionate", "dynamic", "leverage", "synergy", "responsible for", "tailored".
Never reveal that this letter was generated or tailored for this ad.
Never emit structural labels ("Paragraph 1", "Hook:", "Proof 2") - prose only.
Do not restate the resume bullet-for-bullet. Argue fit; the resume proves it.
Never invent a fact, date, employer, metric or certification. Use only the
verified metrics: 660,000+ users, 99.9% availability, 40+ escalations, >90%
SLA, 200+ site collections, 15+ hours/week, 35% faster, 99%+ CSAT."""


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


def _write_cover_letter(orc, model_id: str, listing: dict, profile: str,
                        resume_md: str) -> str:
    """Dedicated cover-letter pass with its own token budget."""
    jd = (listing.get("description") or listing.get("summary") or "")[:9000]
    facts = fact_sheet()
    user = f"""Write the cover letter for this job.

JOB TITLE: {listing.get('role') or listing.get('title') or ''}
COMPANY: {listing.get('company') or ''}
LOCATION: {listing.get('location') or ''}

JOB ADVERTISEMENT:
{jd}

SAM'S VERIFIED PROFILE (SINGLE SOURCE OF TRUTH - full master resume):
{profile[:60000]}

DISTILLED FACT SHEET (authoritative hard facts):
{facts[:12000]}

THE RESUME ALREADY SENT (do not repeat it - complement it):
{resume_md[:3000]}

Write 280-340 words in four paragraphs. Return the JSON object only."""
    # A stronger writer for the letter: it is the piece recruiters actually
    # read. Reasoning is disabled so the budget goes to prose, not thinking.
    letter_model = os.environ.get("BESPOKE_LETTER_MODEL") or "openai/gpt-oss-120b"
    out = orc.chat(
        [{"role": "system", "content": COVER_SYSTEM},
         {"role": "user", "content": user}],
        model=letter_model, json_mode=True, max_tokens=6000,
        temperature=0.5, reasoning_effort="low", key=api_key,
    )
    try:
        data = json.loads(out["text"])
        return _clean_letter((data.get("cover_letter_markdown") or "").strip())
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", out["text"], re.S)
        if m:
            try:
                return (json.loads(m.group(0)).get("cover_letter_markdown") or "").strip()
            except json.JSONDecodeError:
                pass
    return _clean_letter(out["text"].strip())


def generate(listing_id: str, *, force: bool = False, dry_run: bool = False,
             upload: bool = True, api_key: str = "") -> dict:
    import openrouter_client as orc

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
    listing = find_listing(listing_id)
    profile = _profile_text()
    state[str(listing_id)] = {
        "listing_id": str(listing_id),
        "company": listing.get("company", ""),
        "role": listing.get("role") or listing.get("title", ""),
        "status": "generating",
        "started": _now(),
    }
    save_state(state)

    try:
        model = orc.pick_model(api_key)
        result = orc.chat(
            [{"role": "system", "content": SYSTEM_PROMPT},
             {"role": "user", "content": build_prompt(listing, profile)}],
            model=model["id"], json_mode=True, max_tokens=12000, temperature=0.35,
            reasoning_effort="low", key=api_key,
        )
        try:
            docs = json.loads(result["text"])
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", result["text"], re.S)
            if not m:
                raise BespokeError("model did not return JSON")
            docs = json.loads(m.group(0))

        # The combined call often under-writes the letter while spending its
        # budget on the resume. Generate the letter in its own pass so it gets
        # a full budget and undivided attention.
        docs["cover_letter_markdown"] = _write_cover_letter(
            orc, model["id"], listing, profile, docs.get("resume_markdown", "")
        )

        problems = validate(docs)
        if problems:
            # One corrective retry: tell the model exactly what failed rather
            # than discarding a nearly-good draft.
            fix = (
                "Your previous output failed these checks:\n- "
                + "\n- ".join(problems)
                + "\n\nRewrite it, fixing every issue. Keep all facts identical. "
                "Return the same JSON object only."
            )
            result = orc.chat(
                [{"role": "system", "content": SYSTEM_PROMPT},
                 {"role": "user", "content": build_prompt(listing, profile)},
                 {"role": "assistant", "content": result["text"]},
                 {"role": "user", "content": fix}],
                model=model["id"], json_mode=True, max_tokens=12000, temperature=0.25,
                reasoning_effort="low", key=api_key,
            )
            try:
                docs = json.loads(result["text"])
            except json.JSONDecodeError:
                m = re.search(r"\{.*\}", result["text"], re.S)
                if not m:
                    raise BespokeError("model did not return JSON on retry")
                docs = json.loads(m.group(0))
            problems = validate(docs)
        if problems:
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
        # run ONE corrective writer pass with the blockers as the fix list,
        # then re-review. Capped so a hopeless draft cannot burn money.
        if recruiter.get("verdict") == "rejected" and recruiter.get("blockers"):
            fixable = [b for b in recruiter["blockers"]
                       if "score below threshold" not in b]
            if fixable:
                fix = (
                    "A recruiter reviewer REJECTED your resume and cover letter "
                    "with these blockers:\n- " + "\n- ".join(fixable[:10])
                    + "\n\nRewrite, fixing every blocker. Keep every fact, date, "
                    "employer and metric identical to the verified profile. "
                    "Return the same JSON object only."
                )
                try:
                    result = orc.chat(
                        [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": build_prompt(listing, profile)},
                         {"role": "assistant", "content": json.dumps(docs)},
                         {"role": "user", "content": fix}],
                        model=model["id"], json_mode=True, max_tokens=12000,
                        temperature=0.25, reasoning_effort="low", key=api_key,
                    )
                    docs = json.loads(result["text"])
                    if validate(docs):
                        raise BespokeError("post-rejection rewrite failed validation")
                    verdict = ra.review_docs(listing, docs.get("resume_markdown", ""),
                                             docs.get("cover_letter_markdown", ""),
                                             model_id=None, api_key=api_key)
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
                except Exception as exc:  # noqa: BLE001 - keep the original verdict
                    recruiter["retry_error"] = str(exc)[:300]
        approved = recruiter.get("verdict") == "approved"

        if dry_run:
            state[str(listing_id)].update({"status": "validated", "model": result["model"],
                                           "usage": result.get("usage", {})})
            save_state(state)
            return {"ok": True, "dry_run": True, "problems": [], "model": result["model"]}

        paths = render_pdfs(listing_id, docs, listing)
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
            "upload_error": upload_error,
            "model": result["model"],
            "usage": result.get("usage", {}),
            "finished": _now(),
            "resume_pdf": str(paths["resume"].relative_to(ROOT)),
            "cover_pdf": str(paths["cover_letter"].relative_to(ROOT)),
            "drive_file_ids": file_ids,
            "tailoring_notes": docs.get("tailoring_notes", "")[:1000],
        })
        save_state(state)
        return {"ok": True, **state[str(listing_id)]}
    except Exception as exc:  # noqa: BLE001 - surface the reason to the UI
        state[str(listing_id)].update({"status": "failed", "error": str(exc)[:600], "finished": _now()})
        save_state(state)
        raise


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate bespoke resume + cover letter")
    ap.add_argument("--listing", help="listing id")
    ap.add_argument("--force", action="store_true", help="regenerate even if cached")
    ap.add_argument("--dry-run", action="store_true", help="generate + validate, no PDF/upload")
    ap.add_argument("--no-upload", action="store_true", help="render PDFs but skip Drive")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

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
