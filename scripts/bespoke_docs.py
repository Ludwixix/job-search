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
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

DATA = ROOT / "data"
STATE_FILE = DATA / "bespoke_docs.json"
OUT_DIR = ROOT / "resumes" / "bespoke"
PROFILE = ROOT / "profile" / "master_profile.md"

# --- Guardrails: these are hard facts, never negotiable by the model. --------
BANNED_TOKENS = ("AZ-104", "RSA", "WWCC", "Working with Children")
PLACEHOLDER_TOKENS = ("[CONFIRM]", "[TODO]", "TBD", "XXX", "Lorem ipsum")
ALLOWED_CERTS = ("AZ-900", "ITIL 4 Foundation", "CSM", "ISO 27001")
RESUME_MAX_WORDS = 950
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
    if not PROFILE.exists():
        raise BespokeError("profile/master_profile.md is missing")
    return PROFILE.read_text(encoding="utf-8")


SYSTEM_PROMPT = """You are an expert Australian resume writer and ATS specialist.

You write for Sam Ludwig. You must obey these rules absolutely:

FACTS (never change, never embellish):
- 8+ years of IT infrastructure and software experience, plus 2 years of
  commercial HVAC and telecommunications field work.
- Year-only dates: Capgemini / Department of Education VIC 2021 - Present;
  St John of God Health Care 2025 - Present; Australia Post 2026;
  Knosys 2020 - 2021.
- Qualifications held: Diploma of Information Technology; ACMA Open Cabling
  Registration; AZ-900, ITIL 4 Foundation, CSM, ISO 27001.
- Employment gap: May 2026 - Present. Label it honestly as "Career Transition
  & Technical Consolidation". Never conceal it and never invent work in it.
- NEVER mention AZ-104, RSA, WWCC or Working with Children. Sam does not hold them.
- Never invent employers, dates, metrics, certifications or qualifications.
  If you need a number you do not have, describe the outcome qualitatively.

STYLE:
- Australian English. No US spellings.
- ATS-safe: single column, standard headings, no tables, no icons, no columns.
- Resume: at most 2 A4 pages (~900 words). Cover letter: 250-350 words, 1 page.
- Bullets use the Google XYZ pattern: "Accomplished X by doing Y, resulting in Z".
- No AI buzzwords (leverage, synergy, spearhead, passionate, dynamic, robust).
- No placeholders, no [CONFIRM], no meta commentary, no markdown fences.

Return ONLY a JSON object with exactly these keys:
{"resume_markdown": "...", "cover_letter_markdown": "...", "tailoring_notes": "..."}
resume_markdown and cover_letter_markdown are plain markdown using # for the
name, ## for section headings, and - for bullets."""


def build_prompt(listing: dict, profile: str) -> str:
    jd = listing.get("description") or listing.get("summary") or ""
    return f"""Write a tailored resume and cover letter for this job.

JOB TITLE: {listing.get('role') or listing.get('title') or ''}
COMPANY: {listing.get('company') or ''}
LOCATION: {listing.get('location') or ''}
APPLY URL: {listing.get('url') or ''}

JOB ADVERTISEMENT:
{jd[:12000]}

SAM'S VERIFIED PROFILE:
{profile[:12000]}

Tailor the resume's summary and bullet emphasis to this specific ad. Keep every
fact true. Return the JSON object only."""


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
    rw = _word_count(resume)
    if rw > RESUME_MAX_WORDS:
        problems.append(f"resume too long: {rw} words (max {RESUME_MAX_WORDS})")
    cw = _word_count(cover)
    if not (COVER_MIN_WORDS <= cw <= COVER_MAX_WORDS):
        problems.append(f"cover letter {cw} words (want {COVER_MIN_WORDS}-{COVER_MAX_WORDS})")
    # A date the profile does not support is a fabrication signal. Sam's
    # earliest verified role starts in 2020, so anything earlier is invented.
    earliest = 2020  # Knosys start; anything earlier is invented
    for year in re.findall(r"\b(19\d{2}|20\d{2})\b", blob):
        if int(year) < earliest or int(year) > datetime.now().year:
            problems.append(f"unsupported year in output: {year} (earliest verified role is {earliest})")
    return problems


def render_pdfs(listing_id: str, docs: dict) -> dict[str, Path]:
    out = OUT_DIR / str(listing_id)
    out.mkdir(parents=True, exist_ok=True)
    paths = {}
    for key, name in (("resume_markdown", "resume"), ("cover_letter_markdown", "cover_letter")):
        md = out / f"{name}.md"
        md.write_text(docs[key], encoding="utf-8")
        pdf = out / f"{name}.pdf"
        cmd = [sys.executable, str(ROOT / "scripts" / "render_resume_pdf.py"),
               "--strip-confirm", str(md), str(pdf)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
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


def generate(listing_id: str, *, force: bool = False, dry_run: bool = False,
             upload: bool = True) -> dict:
    import openrouter_client as orc

    state = load_state()
    existing = state.get(str(listing_id)) or {}
    if existing.get("status") == "ready" and not force:
        return {"ok": True, "cached": True, **existing}

    state[str(listing_id)] = {
        "listing_id": str(listing_id),
        "status": "generating",
        "started": _now(),
    }
    save_state(state)

    try:
        listing = find_listing(listing_id)
        profile = _profile_text()
        state[str(listing_id)].update({
            "company": listing.get("company", ""),
            "role": listing.get("role") or listing.get("title", ""),
        })
        model = orc.pick_model()
        result = orc.chat(
            [{"role": "system", "content": SYSTEM_PROMPT},
             {"role": "user", "content": build_prompt(listing, profile)}],
            model=model["id"], json_mode=True, max_tokens=6000, temperature=0.35,
        )
        try:
            docs = json.loads(result["text"])
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", result["text"], re.S)
            if not m:
                raise BespokeError("model did not return JSON")
            docs = json.loads(m.group(0))

        problems = validate(docs)
        if problems:
            raise BespokeError("validation failed: " + "; ".join(problems))

        if dry_run:
            state[str(listing_id)].update({"status": "validated", "model": result["model"],
                                           "usage": result.get("usage", {})})
            save_state(state)
            return {"ok": True, "dry_run": True, "problems": [], "model": result["model"]}

        paths = render_pdfs(listing_id, docs)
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
            "status": "ready",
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
