#!/usr/bin/env python3
"""Build a ready-to-paste application sheet for one listing.

This powers the dashboard's "Prepare Application" button: everything that *can*
be prepared is prepared, and the human performs the final Submit click on the
portal. Nothing here submits anything.

Design rule: never invent a value. A field that is not in the verified fact
sources is returned empty with a warning so Sam can fill it at the portal.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Fields most ATS portals ask for that are NOT stored as verified facts.
_ASK_BUT_UNSTORED = [
    ("Availability / notice period", "Not stored — answer at the portal."),
    ("Salary expectation", "Not stored — answer at the portal."),
    ("Referees (name, role, contact)", "Not stored — supply at the portal."),
]


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - missing/corrupt file must not break prep
        return default


def load_facts(base_dir: Path | str = ROOT) -> dict:
    return _load_json(Path(base_dir) / "profile" / "fact_inventory.json", {})


def load_prefs(base_dir: Path | str = ROOT) -> dict:
    return _load_json(Path(base_dir) / "memory" / "user_preferences.json", {})


def load_listings(base_dir: Path | str = ROOT) -> list[dict]:
    rows = _load_json(Path(base_dir) / "data" / "listings.json", [])
    return rows if isinstance(rows, list) else []


def _split_name(name: str) -> tuple[str, str]:
    first, _, last = str(name or "").partition(" ")
    return first.strip(), last.strip()


def build_sheet(listing: dict, facts: dict | None = None, prefs: dict | None = None) -> dict:
    """Return the application sheet for one listing (verified facts only)."""
    facts = facts if isinstance(facts, dict) else {}
    prefs = prefs if isinstance(prefs, dict) else {}
    cand = facts.get("candidate") or {}
    rights = facts.get("work_rights") or {}
    verified = prefs.get("verified_facts") or {}
    ad_meta = listing.get("ad_meta") or {}

    name = str(cand.get("name") or "")
    first, last = _split_name(name)

    fields: list[dict] = []

    def add(label: str, value, note: str = "") -> None:
        text = str(value or "").strip()
        fields.append({"label": label, "value": text, "note": "" if text else note})

    add("Full name", name)
    add("First name", first)
    add("Last name", last)
    add("Email", cand.get("email"))
    add("Phone", cand.get("phone"))
    add("Suburb", prefs.get("home_base"))
    add("Location", cand.get("location"))
    add("Work rights", rights.get("citizenship"))
    add("Driver licence", rights.get("licence"))
    add("White Card", rights.get("white_card"))
    add("Cabling registration", rights.get("cabling"))
    add("Experience", verified.get("experience"))
    add("Certifications", "; ".join(facts.get("certifications_held") or []))
    add("LinkedIn", cand.get("linkedin"))
    add("GitHub", cand.get("github"))

    for label, note in _ASK_BUT_UNSTORED:
        # Allow an explicit stored value under verified_facts in future.
        add(label, verified.get(label), note)

    warnings: list[str] = []
    for f in fields:
        if not f["value"]:
            warnings.append(f"{f['label']}: {f['note'] or 'no verified value — fill at the portal'}")

    if listing.get("knockout_warning"):
        warnings.append(f"Knockout guard: {listing['knockout_warning']}")
    if listing.get("track") == "B":
        warnings.append(
            "Track B gate: confirm shift roster, Balaclava commute and pay acceptability before submitting."
        )
    if listing.get("pool_warning"):
        warnings.append(f"High applicant pool: {listing['pool_warning']}")
    if ad_meta.get("contact_email"):
        warnings.append(f"Ad contact email: {ad_meta['contact_email']}")

    return {
        "listing_id": str(listing.get("id") or ""),
        "company": str(listing.get("company") or ""),
        "role": str(listing.get("role") or ""),
        "track": str(listing.get("track") or ""),
        "source": str(listing.get("source") or ""),
        "ats_platform": str(listing.get("ats_platform") or ""),
        "ad_url": str(listing.get("apply_url") or ""),
        "contact_email": str(ad_meta.get("contact_email") or ""),
        "resume_pdf": str(listing.get("resume_pdf") or ""),
        "cover_pdf": str(listing.get("cover_letter_pdf") or ""),
        "docs_ready": bool(listing.get("resume_pdf") or listing.get("cover_letter_pdf")),
        "fields": fields,
        "warnings": warnings,
        "ready_text": _ready_text(fields),
    }


def _ready_text(fields: list[dict]) -> str:
    """Plain-text block Sam can paste into a single free-text box."""
    return "\n".join(f"{f['label']}: {f['value']}" for f in fields if f["value"])


def prepare(
    base_dir: Path | str,
    listing_id: str,
    *,
    confirm_track_b: bool = False,
    docs_state: dict | None = None,
) -> dict:
    """Resolve one listing into a preparation payload, or a refusal."""
    listings = load_listings(base_dir)
    wanted = str(listing_id or "").strip()
    listing = next((l for l in listings if str(l.get("id")) == wanted), None)
    if not listing:
        return {"ok": False, "error": f"listing not found: {wanted}", "status": 404}

    # A failed/pending bespoke run still has downloadable drafts; prefer them.
    row = (docs_state or {}).get(wanted) or {}
    enriched = dict(listing)
    if row.get("resume_pdf"):
        enriched["resume_pdf"] = row["resume_pdf"]
    if row.get("cover_pdf"):
        enriched["cover_letter_pdf"] = row["cover_pdf"]

    sheet = build_sheet(enriched, load_facts(base_dir), load_prefs(base_dir))

    if listing.get("track") == "B" and not confirm_track_b:
        return {
            "ok": False,
            "blocked": True,
            "status": 409,
            "error": "Track B application needs the work-refusal confirmation first.",
            "sheet": sheet,
        }

    return {"ok": True, "status": 200, "sheet": sheet}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build an application sheet for a listing")
    parser.add_argument("--listing", required=True, help="listing id, e.g. L-jora-c60b189281")
    parser.add_argument("--confirm-track-b", action="store_true")
    parser.add_argument("--base-dir", type=Path, default=ROOT)
    args = parser.parse_args(argv)

    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import bespoke_docs  # noqa: PLC0415 - same-directory import

        docs_state = bespoke_docs.load_state()
    except Exception:  # noqa: BLE001
        docs_state = {}

    result = prepare(args.base_dir, args.listing, confirm_track_b=args.confirm_track_b, docs_state=docs_state)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

