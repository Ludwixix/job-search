#!/usr/bin/env python3
"""Job Search Pipeline & Adaptive Learning CLI."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import uuid
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent.parent
APPS_FILE = BASE_DIR / "data" / "applications.jsonl"
ARCHIVE_FILE = BASE_DIR / "data" / "archive.jsonl"
LISTINGS_FILE = BASE_DIR / "data" / "listings.json"
FEEDBACK_FILE = BASE_DIR / "memory" / "feedback_log.jsonl"

VALID_STATUSES = [
    "saved",
    "applied",
    "screen",
    "technical",
    "final",
    "offer",
    "rejected",
    "withdrawn",
]

STAGE_ORDER = {
    "saved": 0,
    "applied": 1,
    "screen": 2,
    "technical": 3,
    "final": 4,
    "offer": 5,
}

CHANNEL_MAP = {
    "seek_direct": "seek",
    "seek_search": "seek",
}

# Tracker cadence: follow up after a week, treat 3 weeks of silence as ghost risk.
FOLLOWUP_AFTER_DAYS = 7
STALE_AFTER_DAYS = 21


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def today_date() -> date:
    return datetime.now(ZoneInfo("Australia/Melbourne")).date()


def today_iso() -> str:
    return today_date().isoformat()


def _compute_age_days(created_at: str | None) -> int:
    try:
        d = date.fromisoformat((created_at or "")[:10])
        return max(0, (today_date() - d).days)
    except ValueError:
        return 0


def _norm_text(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            records.append(json.loads(line))
    return records


def atomic_write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(json.dumps(r, ensure_ascii=False) for r in records)
    payload = (content + "\n") if content else ""
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as f:
            tmp_path = f.name
            f.write(payload)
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


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    atomic_write_jsonl(path, records)


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
        f.flush()


def _load_listings_map(listings_path: Path) -> dict[str, dict[str, Any]]:
    if not listings_path.exists():
        return {}
    raw = json.loads(listings_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        return {}
    return {str(item["id"]): item for item in raw if isinstance(item, dict) and item.get("id")}


def _map_channel(explicit_channel: str | None, channel_type: str | None = None) -> str:
    ch = (explicit_channel or "").strip()
    if ch:
        return ch
    ct = (channel_type or "").strip()
    return CHANNEL_MAP.get(ct, ct or "direct")


def create_application(
    payload: dict[str, Any],
    *,
    apps_path: Path = APPS_FILE,
    listings_path: Path = LISTINGS_FILE,
) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Application payload must be a JSON object")

    raw_lid = str(payload.get("listing_id") or "").strip()
    listing_id = raw_lid[2:] if raw_lid.startswith("L:") else raw_lid
    listing = _load_listings_map(listings_path).get(listing_id) if listing_id else None

    company = str(payload.get("company") or (listing.get("company") if listing else "") or "").strip()
    role = str(payload.get("role") or (listing.get("role") if listing else "") or "").strip()
    if not company or not role:
        raise ValueError("company and role are required")

    status = str(payload.get("status") or "applied").strip()
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status: {status}")

    url = str(payload.get("url") or (listing.get("apply_url") if listing else "") or "").strip()
    fit_score = payload.get("fit_score")
    if fit_score is None and listing is not None:
        fit_score = listing.get("fit")

    resume_variant = str(
        payload.get("resume_variant")
        or (listing.get("resume_pdf") if listing else "")
        or "tailored-pdf"
    ).strip()
    channel = _map_channel(
        payload.get("channel"),
        listing.get("channel_type") if listing else None,
    )

    notes_raw = payload.get("notes") if "notes" in payload else payload.get("note")
    if notes_raw is None and listing is not None:
        notes = str(listing.get("notes") or "").strip()
    else:
        notes = str(notes_raw or "").strip()

    ts = now_iso()
    created_at = str(payload.get("applied_at") or payload.get("created_at") or ts).strip()
    provided_id = str(payload.get("id") or "").strip()
    app_id = provided_id or uuid.uuid4().hex[:8]
    age_days = payload.get("age_days")
    if not isinstance(age_days, int):
        age_days = _compute_age_days(created_at)

    record: dict[str, Any] = {
        "id": app_id,
        "company": company,
        "role": role,
        "status": status,
        "highest_stage": status if status in STAGE_ORDER else "applied",
        "channel": channel,
        "resume_variant": resume_variant,
        "fit_score": fit_score,
        "url": url,
        "notes": notes,
        "created_at": created_at,
        "updated_at": ts,
        "age_days": age_days,
        "history": [{"status": status, "at": ts, "note": notes or "created"}],
    }
    if listing_id:
        record["listing_id"] = listing_id
    # V2.0 tracking: carry the recruiter-reviewer verdict and the bespoke
    # generation model onto the application record so outcomes can be
    # correlated with doc quality and model choice later.
    if listing is not None:
        for src_key, dst_key in (
            ("recruiter_verdict", "recruiter_verdict"),
            ("recruiter_score", "recruiter_score"),
            ("model", "generated_model"),
            ("track_hint", "track"),
        ):
            if listing.get(src_key) is not None:
                record[dst_key] = listing[src_key]

    apps = read_jsonl(apps_path)
    apps.append(record)
    atomic_write_jsonl(apps_path, apps)
    return record


def update_application(
    payload: dict[str, Any],
    *,
    apps_path: Path = APPS_FILE,
    archive_path: Path = ARCHIVE_FILE,
) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        raise ValueError("Update payload must be a JSON object")

    app_id = str(payload.get("id") or "").strip()
    company_match = str(payload.get("company") or "").strip()
    if not app_id and not company_match:
        raise ValueError("id is required")

    new_status_raw = payload.get("status")
    new_status: str | None = None
    if new_status_raw is not None:
        new_status = str(new_status_raw).strip()
        if new_status and new_status not in VALID_STATUSES and new_status != "archive":
            raise ValueError(f"Invalid status: {new_status}")

    apps = read_jsonl(apps_path)
    idx: int | None = None
    for i, r in enumerate(apps):
        if app_id and r.get("id") == app_id:
            idx = i
            break
        if not app_id and company_match and r.get("company", "").lower() == company_match.lower():
            idx = i
            break

    if idx is None:
        if app_id:
            archive = read_jsonl(archive_path)
            arch_idx: int | None = None
            for i, r in enumerate(archive):
                if r.get("id") == app_id:
                    arch_idx = i
                    break
            if arch_idx is not None:
                arch_rec = archive[arch_idx]
                if payload.get("archived") is False and new_status != "archive":
                    ts = now_iso()
                    restored = archive.pop(arch_idx)
                    restored.pop("archived", None)
                    restored.pop("archived_on", None)
                    restored.pop("archive_reason", None)
                    if new_status:
                        restored["status"] = new_status
                        if new_status in STAGE_ORDER:
                            prev_rank = STAGE_ORDER.get(restored.get("highest_stage", "saved"), 0)
                            if STAGE_ORDER[new_status] > prev_rank:
                                restored["highest_stage"] = new_status
                    elif restored.get("status") in ("rejected", "withdrawn"):
                        restored["status"] = "applied"
                    has_notes = "notes" in payload or "note" in payload
                    raw_notes = payload.get("notes") if "notes" in payload else payload.get("note")
                    if has_notes and raw_notes is not None:
                        restored["notes"] = str(raw_notes)
                    if payload.get("followed_at"):
                        restored["followed_at"] = str(payload["followed_at"])
                    elif payload.get("followed"):
                        restored["followed_at"] = today_iso()
                    restored["updated_at"] = ts
                    restored.setdefault("history", []).append(
                        {"status": restored.get("status", "applied"), "at": ts, "note": "Restored in UI"}
                    )
                    apps = [a for a in apps if a.get("id") != restored.get("id")]
                    apps.append(restored)
                    atomic_write_jsonl(apps_path, apps)
                    atomic_write_jsonl(archive_path, archive)
                    return restored
                if not new_status or new_status == "archive" or new_status == arch_rec.get("status"):
                    ts = now_iso()
                    archive_requested = bool(payload.get("archived")) or (new_status == "archive")
                    has_notes = "notes" in payload or "note" in payload
                    raw_notes = payload.get("notes") if "notes" in payload else payload.get("note")
                    if has_notes and raw_notes is not None:
                        arch_rec["notes"] = str(raw_notes)
                    if payload.get("followed_at"):
                        arch_rec["followed_at"] = str(payload["followed_at"])
                    elif payload.get("followed"):
                        arch_rec["followed_at"] = today_iso()
                    arch_rec["updated_at"] = ts
                    hist_note = (
                        str(raw_notes)
                        if (has_notes and raw_notes is not None)
                        else ("Archived in UI" if archive_requested else "Updated in UI")
                    )
                    arch_rec.setdefault("history", []).append(
                        {"status": arch_rec.get("status", "applied"), "at": ts, "note": hist_note}
                    )
                    atomic_write_jsonl(archive_path, archive)
                    return arch_rec
        return None

    rec = apps[idx]
    ts = now_iso()
    archive_requested = bool(payload.get("archived")) or (new_status == "archive")

    if new_status and new_status != "archive":
        rec["status"] = new_status
        if new_status in STAGE_ORDER:
            prev_rank = STAGE_ORDER.get(rec.get("highest_stage", "saved"), 0)
            if STAGE_ORDER[new_status] > prev_rank:
                rec["highest_stage"] = new_status

    has_notes = "notes" in payload or "note" in payload
    raw_notes = payload.get("notes") if "notes" in payload else payload.get("note")
    if has_notes and raw_notes is not None:
        rec["notes"] = str(raw_notes)

    if payload.get("followed_at"):
        rec["followed_at"] = str(payload["followed_at"])
    elif payload.get("followed"):
        rec["followed_at"] = today_iso()

    rec["updated_at"] = ts
    hist_note = (
        str(raw_notes)
        if (has_notes and raw_notes is not None)
        else ("Archived in UI" if archive_requested else "Updated in UI")
    )
    rec.setdefault("history", []).append({"status": rec.get("status", "applied"), "at": ts, "note": hist_note})

    if archive_requested:
        rec["archived_on"] = today_iso()
        rec["archive_reason"] = str(
            payload.get("archive_reason")
            or ("rejected" if rec.get("status") == "rejected" else "archived in UI")
        )
        apps.pop(idx)
        archive = read_jsonl(archive_path)
        archive = [a for a in archive if a.get("id") != rec.get("id")]
        archive.append(rec)
        atomic_write_jsonl(apps_path, apps)
        atomic_write_jsonl(archive_path, archive)
    else:
        atomic_write_jsonl(apps_path, apps)

    return rec


def _find_matching_record(
    records: list[dict[str, Any]],
    *,
    key: str,
    lid: str,
    listing: dict[str, Any] | None,
    server_id: str | None = None,
    entry: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if server_id:
        for r in records:
            if r.get("id") == server_id:
                return r
    for r in records:
        if r.get("id") == key or (lid and r.get("listing_id") == lid):
            return r
    apply_url = ((listing.get("apply_url") if listing else "") or (entry.get("url") if entry else "") or "").strip()
    co = (listing.get("company") if listing else "") or (entry.get("company") if entry else "")
    ro = (listing.get("role") if listing else "") or (entry.get("role") if entry else "")
    target_cr = (_norm_text(co), _norm_text(ro))
    if apply_url or (target_cr[0] and target_cr[1]):
        for r in records:
            if apply_url and r.get("url") == apply_url:
                return r
            if target_cr[0] and target_cr[1] and (_norm_text(r.get("company")), _norm_text(r.get("role"))) == target_cr:
                return r
    return None


def _find_manual_record(
    records: list[dict[str, Any]],
    *,
    key: str,
    server_id: str | None = None,
    company: str = "",
    role: str = "",
) -> dict[str, Any] | None:
    if server_id:
        for r in records:
            if r.get("id") == server_id:
                return r
    for r in records:
        if r.get("id") == key:
            return r
    target_cr = (_norm_text(company), _norm_text(role))
    if target_cr[0] and target_cr[1]:
        for r in records:
            if (_norm_text(r.get("company")), _norm_text(r.get("role"))) == target_cr:
                return r
    return None


def _merge_notes_and_followup(
    rec: dict[str, Any],
    entry: dict[str, Any],
    ts: str,
    today_s: str,
) -> bool:
    changed = False
    note_val = str(entry.get("note") or entry.get("notes") or "").strip()
    if note_val:
        existing_notes = str(rec.get("notes") or "")
        if not existing_notes:
            rec["notes"] = note_val
            rec.setdefault("history", []).append(
                {"status": rec.get("status", "applied"), "at": ts, "note": f"UI note: {note_val[:80]}"}
            )
            changed = True
        elif note_val not in existing_notes:
            rec["notes"] = f"{existing_notes} | {note_val}"
            rec.setdefault("history", []).append(
                {"status": rec.get("status", "applied"), "at": ts, "note": f"UI note: {note_val[:80]}"}
            )
            changed = True

    followed_val = entry.get("followed_at") or entry.get("followed")
    if followed_val and not rec.get("followed_at"):
        rec["followed_at"] = (
            entry["followed_at"]
            if isinstance(entry.get("followed_at"), str) and entry.get("followed_at")
            else today_s
        )
        rec.setdefault("history", []).append(
            {"status": rec.get("status", "applied"), "at": ts, "note": "Follow-up completed in UI"}
        )
        changed = True

    return changed


def sync_ui_overrides(
    raw_payload: dict[str, Any],
    *,
    apps_path: Path = APPS_FILE,
    archive_path: Path = ARCHIVE_FILE,
    listings_path: Path = LISTINGS_FILE,
) -> dict[str, Any]:
    if not isinstance(raw_payload, dict):
        raise ValueError("UI export payload must be a JSON object")

    if (
        isinstance(raw_payload.get("ov"), dict)
        and not any(k in raw_payload for k in ("applied_at", "status", "note", "archived"))
    ):
        ov = raw_payload["ov"]
    else:
        ov = raw_payload

    apps = read_jsonl(apps_path)
    archive = read_jsonl(archive_path)
    listings_map = _load_listings_map(listings_path)

    created = 0
    archived_count = 0
    apps_dirty = False
    arch_dirty = False
    ts = now_iso()
    today_s = today_iso()

    # Pass 1: Process non-'L:' keys (authoritative UUID records) before 'L:' queue stubs,
    # merging status/notes/follow-up non-destructively and deferring archive moves to Pass 2.
    ordered_items = [
        *((k, v) for k, v in ov.items() if not (isinstance(k, str) and k.startswith("L:"))),
        *((k, v) for k, v in ov.items() if isinstance(k, str) and k.startswith("L:")),
    ]
    updated_rec_ids: set[int] = set()
    pending_archives: dict[int, tuple[dict[str, Any], str | None]] = {}

    for key, entry in ordered_items:
        if not isinstance(entry, dict):
            continue

        rec: dict[str, Any] | None = None
        if isinstance(key, str) and key.startswith("L:"):
            lid = key[2:]
            listing = listings_map.get(lid)
            entry_server_id = str(entry.get("server_id") or "").strip() or None
            rec = _find_matching_record(
                apps,
                key=key,
                lid=lid,
                listing=listing,
                server_id=entry_server_id,
                entry=entry,
            )
            if rec is None:
                archived_match = _find_matching_record(
                    archive,
                    key=key,
                    lid=lid,
                    listing=listing,
                    server_id=entry_server_id,
                    entry=entry,
                )
                if archived_match is not None:
                    if _merge_notes_and_followup(archived_match, entry, ts, today_s):
                        archived_match["updated_at"] = ts
                        arch_dirty = True
                        updated_rec_ids.add(id(archived_match))
                    continue

                entry_status = entry.get("status")
                should_create = bool(entry.get("applied_at")) or (
                    isinstance(entry_status, str)
                    and entry_status in VALID_STATUSES
                    and entry_status != "saved"
                )
                if not should_create:
                    continue

                company = str((listing.get("company") if listing else "") or entry.get("company") or "").strip()
                role = str((listing.get("role") if listing else "") or entry.get("role") or "").strip()
                if not company or not role:
                    continue

                status = entry_status if (isinstance(entry_status, str) and entry_status in VALID_STATUSES) else "applied"
                created_at = str(entry.get("applied_at") or ts)
                channel = _map_channel(
                    entry.get("channel") if isinstance(entry.get("channel"), str) else None,
                    listing.get("channel_type") if listing else None,
                )
                note_val = str(entry.get("note") or entry.get("notes") or "").strip()
                listing_notes = str(listing.get("notes") or "").strip() if listing else ""
                if listing_notes and note_val:
                    notes = listing_notes if note_val in listing_notes else f"{listing_notes} | {note_val}"
                else:
                    notes = note_val or listing_notes

                new_rec: dict[str, Any] = {
                    "id": key,
                    "listing_id": lid,
                    "company": company,
                    "role": role,
                    "status": status,
                    "highest_stage": status if status in STAGE_ORDER else "applied",
                    "channel": channel,
                    "resume_variant": (listing.get("resume_pdf") if listing else "") or "tailored-pdf",
                    "fit_score": listing.get("fit") if listing else None,
                    "url": (listing.get("apply_url") if listing else "") or "",
                    "notes": notes,
                    "created_at": created_at,
                    "updated_at": ts,
                    "age_days": _compute_age_days(created_at),
                    "history": [{"status": status, "at": ts, "note": note_val or "Synced from Command Center UI"}],
                }
                followed_val = entry.get("followed_at") or entry.get("followed")
                if followed_val:
                    new_rec["followed_at"] = (
                        entry["followed_at"]
                        if isinstance(entry.get("followed_at"), str) and entry.get("followed_at")
                        else today_s
                    )

                if bool(entry.get("archived")) or entry_status == "archive":
                    new_rec["archived_on"] = today_s
                    new_rec["archive_reason"] = str(
                        entry.get("archive_reason")
                        or ("rejected" if status == "rejected" else "archived in UI")
                    )
                    archive = [a for a in archive if a.get("id") != new_rec["id"]]
                    archive.append(new_rec)
                    arch_dirty = True
                    archived_count += 1
                else:
                    apps.append(new_rec)
                    apps_dirty = True

                created += 1
                continue
        else:
            entry_status = entry.get("status")
            entry_company = str(entry.get("company") or "").strip()
            entry_role = str(entry.get("role") or "").strip()
            entry_server_id = str(entry.get("server_id") or "").strip() or None
            is_manual_key = isinstance(key, str) and key.startswith("M:")
            has_manual_fields = bool(entry_company and entry_role) and (
                is_manual_key
                or bool(entry.get("applied_at"))
                or (isinstance(entry_status, str) and entry_status in VALID_STATUSES and entry_status != "saved")
            )

            if is_manual_key or has_manual_fields:
                rec = _find_manual_record(
                    apps,
                    key=str(key),
                    server_id=entry_server_id,
                    company=entry_company,
                    role=entry_role,
                )
            else:
                rec = next((r for r in apps if r.get("id") == key), None)

            if rec is None:
                if is_manual_key or has_manual_fields:
                    arch_rec = _find_manual_record(
                        archive,
                        key=str(key),
                        server_id=entry_server_id,
                        company=entry_company,
                        role=entry_role,
                    )
                else:
                    arch_rec = next((r for r in archive if r.get("id") == key), None)
                if arch_rec is not None:
                    if _merge_notes_and_followup(arch_rec, entry, ts, today_s):
                        arch_rec["updated_at"] = ts
                        arch_dirty = True
                        updated_rec_ids.add(id(arch_rec))
                    continue

                if not has_manual_fields:
                    continue

                status = entry_status if (isinstance(entry_status, str) and entry_status in VALID_STATUSES) else "applied"
                created_at = str(entry.get("applied_at") or entry.get("created_at") or ts)
                channel = _map_channel(entry.get("channel") if isinstance(entry.get("channel"), str) else None)
                note_val = str(entry.get("note") or entry.get("notes") or "").strip()
                new_rec = {
                    "id": str(key),
                    "company": entry_company,
                    "role": entry_role,
                    "status": status,
                    "highest_stage": status if status in STAGE_ORDER else "applied",
                    "channel": channel,
                    "resume_variant": str(entry.get("resume_variant") or "tailored-pdf"),
                    "fit_score": entry.get("fit_score"),
                    "url": str(entry.get("url") or "").strip(),
                    "notes": note_val,
                    "created_at": created_at,
                    "updated_at": ts,
                    "age_days": _compute_age_days(created_at),
                    "history": [{"status": status, "at": ts, "note": note_val or "Synced from Command Center UI"}],
                }
                followed_val = entry.get("followed_at") or entry.get("followed")
                if followed_val:
                    new_rec["followed_at"] = (
                        entry["followed_at"]
                        if isinstance(entry.get("followed_at"), str) and entry.get("followed_at")
                        else today_s
                    )

                if bool(entry.get("archived")) or entry_status == "archive":
                    new_rec["archived_on"] = today_s
                    new_rec["archive_reason"] = str(
                        entry.get("archive_reason")
                        or ("rejected" if status == "rejected" else "archived in UI")
                    )
                    archive = [a for a in archive if a.get("id") != new_rec["id"]]
                    archive.append(new_rec)
                    arch_dirty = True
                    archived_count += 1
                else:
                    apps.append(new_rec)
                    apps_dirty = True

                created += 1
                continue

        # Existing active record: non-destructive update only when fields change
        changed = False
        entry_status = entry.get("status")
        is_linked_queue_stub = (
            isinstance(key, str)
            and (key.startswith("L:") or key.startswith("M:"))
            and rec.get("id") != key
        )
        rec_status = rec.get("status")
        is_backward_stage = (
            entry_status != "rejected"
            and isinstance(entry_status, str)
            and entry_status in STAGE_ORDER
            and isinstance(rec_status, str)
            and rec_status in STAGE_ORDER
            and STAGE_ORDER[entry_status] < STAGE_ORDER[rec_status]
        )
        skip_status_update = (
            is_linked_queue_stub
            and not (bool(entry.get("archived")) and entry_status == "rejected")
            and (
                rec.get("id") in ov
                or (entry_status == "applied" and rec_status != "applied")
                or is_backward_stage
            )
        )

        if (
            not skip_status_update
            and isinstance(entry_status, str)
            and entry_status in VALID_STATUSES
            and entry_status != rec.get("status")
        ):
            rec["status"] = entry_status
            if entry_status in STAGE_ORDER:
                prev_rank = STAGE_ORDER.get(rec.get("highest_stage", "saved"), 0)
                if STAGE_ORDER[entry_status] > prev_rank:
                    rec["highest_stage"] = entry_status
            rec.setdefault("history", []).append({"status": entry_status, "at": ts, "note": "Synced status from UI"})
            changed = True

        if _merge_notes_and_followup(rec, entry, ts, today_s):
            changed = True

        if bool(entry.get("archived")) or entry_status == "archive":
            rid = id(rec)
            new_reason = entry.get("archive_reason")
            if rid not in pending_archives:
                pending_archives[rid] = (rec, new_reason)
            elif pending_archives[rid][1] is None and new_reason is not None:
                pending_archives[rid] = (rec, new_reason)

        if changed:
            updated_rec_ids.add(id(rec))
            if id(rec) not in pending_archives:
                rec["updated_at"] = ts
                apps_dirty = True

    # Pass 2: Execute deferred archive moves using final merged status/notes/follow-up
    for rec, explicit_reason in pending_archives.values():
        rec["archived_on"] = today_s
        rec["archive_reason"] = str(
            explicit_reason
            or ("rejected" if rec.get("status") == "rejected" else "archived in UI")
        )
        rec["updated_at"] = ts
        rec.setdefault("history", []).append(
            {"status": rec.get("status", "applied"), "at": ts, "note": f"Archived in UI ({rec['archive_reason']})"}
        )
        apps = [a for a in apps if a is not rec]
        archive = [a for a in archive if a.get("id") != rec.get("id")]
        archive.append(rec)
        apps_dirty = True
        arch_dirty = True
        archived_count += 1
        updated_rec_ids.add(id(rec))

    if apps_dirty:
        atomic_write_jsonl(apps_path, apps)
    if arch_dirty:
        atomic_write_jsonl(archive_path, archive)

    return {"ok": True, "created": created, "updated": len(updated_rec_ids), "archived": archived_count}


def _root_paths(args: argparse.Namespace) -> tuple[Path, Path, Path, Path]:
    root = getattr(args, "root", BASE_DIR)
    return (
        root / "data" / "applications.jsonl",
        root / "data" / "archive.jsonl",
        root / "data" / "listings.json",
        root / "memory" / "feedback_log.jsonl",
    )


def _age_against(record: dict[str, Any], ref: date) -> int | None:
    created = str(record.get("created_at") or record.get("applied_at") or "")[:10]
    try:
        return max(0, (ref - date.fromisoformat(created)).days)
    except ValueError:
        return None


def followups_due(
    records: list[dict[str, Any]],
    *,
    days: int = FOLLOWUP_AFTER_DAYS,
    as_of: date | None = None,
) -> list[dict[str, Any]]:
    """Applications at 'applied' past the follow-up window with no follow-up."""
    ref = as_of or today_date()
    out: list[dict[str, Any]] = []
    for r in records:
        if str(r.get("status") or "") != "applied" or r.get("followed_at"):
            continue
        age = _age_against(r, ref)
        if age is None or age < days:
            continue
        out.append({
            "id": r.get("id", ""),
            "company": r.get("company", ""),
            "role": r.get("role", ""),
            "channel": r.get("channel", ""),
            "age_days": age,
            "overdue_days": age - days,
            "url": r.get("url", ""),
        })
    return sorted(out, key=lambda x: (-x["overdue_days"], str(x["company"]).lower()))


def stale_applications(
    records: list[dict[str, Any]],
    *,
    days: int = STALE_AFTER_DAYS,
    as_of: date | None = None,
) -> list[dict[str, Any]]:
    """Applied applications with no response past the ghost window."""
    ref = as_of or today_date()
    out: list[dict[str, Any]] = []
    for r in records:
        if str(r.get("status") or "") != "applied":
            continue
        age = _age_against(r, ref)
        if age is None or age < days:
            continue
        out.append({
            "id": r.get("id", ""),
            "company": r.get("company", ""),
            "role": r.get("role", ""),
            "channel": r.get("channel", ""),
            "age_days": age,
            "followed_up": bool(r.get("followed_at")),
            "url": r.get("url", ""),
        })
    return sorted(out, key=lambda x: (-x["age_days"], str(x["company"]).lower()))


def cmd_due(args: argparse.Namespace) -> None:
    apps_path, _, _, _ = _root_paths(args)
    rows = followups_due(read_jsonl(apps_path), days=args.days)
    if args.format == "json":
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return
    if not rows:
        print(f"No follow-ups due (applied >= {args.days} days, not yet followed up).")
        return
    print(f"{len(rows)} follow-up(s) due (applied >= {args.days}d, no follow-up logged):")
    for r in rows:
        print(
            f"  [{r['id']}] {r['company']} — {r['role']} | {r['age_days']}d applied "
            f"({r['overdue_days']}d overdue) | {r['channel'] or 'channel?'}"
        )


def cmd_stale(args: argparse.Namespace) -> None:
    apps_path, _, _, _ = _root_paths(args)
    rows = stale_applications(read_jsonl(apps_path), days=args.days)
    if args.format == "json":
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return
    if not rows:
        print(f"No ghost-risk applications (applied < {args.days} days).")
        return
    print(f"{len(rows)} ghost-risk application(s) (applied >= {args.days}d, still 'applied'):")
    for r in rows:
        flag = "followed-up" if r["followed_up"] else "never followed up"
        print(f"  [{r['id']}] {r['company']} — {r['role']} | {r['age_days']}d | {flag}")
    print("\nNext: job_cli.py update --id <id> --status withdrawn  (or archive it in the dashboard)")


def cmd_add(args: argparse.Namespace) -> None:
    apps_path, _, listings_path, _ = _root_paths(args)
    record = create_application(
        {
            "company": args.company,
            "role": args.role,
            "status": args.status,
            "channel": args.channel,
            "resume_variant": args.resume_variant,
            "fit_score": args.fit_score,
            "url": args.url or "",
            "notes": args.notes or "",
        },
        apps_path=apps_path,
        listings_path=listings_path,
    )
    print(f"Added application {record['id']}: {record['company']} — {record['role']} [{record['status']}]")


def cmd_update(args: argparse.Namespace) -> None:
    apps_path, archive_path, _, _ = _root_paths(args)
    payload: dict[str, Any] = {
        "id": args.id,
        "company": args.company,
        "status": args.status,
    }
    if args.notes:
        payload["notes"] = args.notes
    updated = update_application(payload, apps_path=apps_path, archive_path=archive_path)
    if updated is None:
        print("Error: Application not found.", file=sys.stderr)
        sys.exit(1)
    print(f"Updated {updated['id']} ({updated['company']} — {updated['role']}) -> {updated['status']}")


def cmd_list(args: argparse.Namespace) -> None:
    apps_path, _, _, _ = _root_paths(args)
    records = read_jsonl(apps_path)
    if args.status:
        records = [r for r in records if r["status"] == args.status]
    if not records:
        print("No applications found.")
        return
    for r in records:
        fit = f"fit:{r['fit_score']}" if r.get("fit_score") is not None else "fit:-"
        print(
            f"[{r['id']}] {r['company']} | {r['role']} | {r['status']} | "
            f"channel:{r['channel']} | resume:{r['resume_variant']} | {fit}"
        )


def cmd_log_feedback(args: argparse.Namespace) -> None:
    _, _, _, feedback_path = _root_paths(args)
    record = {
        "id": uuid.uuid4().hex[:8],
        "timestamp": now_iso(),
        "category": args.category,
        "company": args.company or "",
        "signal": args.signal,
        "lesson": args.lesson,
    }
    append_jsonl(feedback_path, record)
    print(f"Logged feedback [{record['id']}] ({args.category}): {args.lesson}")


def _calc_rates(items: list[dict[str, Any]]) -> dict[str, Any]:
    applied = [i for i in items if i["status"] != "saved"]
    n = len(applied)
    if n == 0:
        return {"applied": 0, "screen_rate": 0.0, "tech_rate": 0.0, "offer_rate": 0.0}
    screens = sum(1 for i in applied if STAGE_ORDER.get(i.get("highest_stage", "applied"), 1) >= 2)
    techs = sum(1 for i in applied if STAGE_ORDER.get(i.get("highest_stage", "applied"), 1) >= 3)
    offers = sum(1 for i in applied if i.get("highest_stage") == "offer" or i["status"] == "offer")
    return {
        "applied": n,
        "screens": screens,
        "screen_rate": round(screens / n * 100, 1),
        "techs": techs,
        "tech_rate": round(techs / n * 100, 1),
        "offers": offers,
        "offer_rate": round(offers / n * 100, 1),
    }


def cmd_metrics(args: argparse.Namespace) -> None:
    apps_path, _, _, feedback_path = _root_paths(args)
    apps = read_jsonl(apps_path)
    feedback = read_jsonl(feedback_path)
    print("=== Pipeline Metrics ===")
    print(f"Total tracked: {len(apps)} | Feedback entries: {len(feedback)}")
    overall = _calc_rates(apps)
    print(
        f"Overall Applied: {overall['applied']} | "
        f"Screen: {overall.get('screens', 0)} ({overall['screen_rate']}%) | "
        f"Tech: {overall.get('techs', 0)} ({overall['tech_rate']}%) | "
        f"Offer: {overall.get('offers', 0)} ({overall['offer_rate']}%)"
    )

    by_channel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_resume: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for a in apps:
        by_channel[a.get("channel", "unknown")].append(a)
        by_resume[a.get("resume_variant", "default")].append(a)

    if by_channel:
        print("\nBy Channel:")
        for ch, items in sorted(by_channel.items()):
            r = _calc_rates(items)
            print(f"  - {ch}: applied={r['applied']}, screen={r['screen_rate']}%, offer={r['offer_rate']}%")

    if by_resume:
        print("\nBy Resume Variant:")
        for rv, items in sorted(by_resume.items()):
            r = _calc_rates(items)
            print(f"  - {rv}: applied={r['applied']}, screen={r['screen_rate']}%, offer={r['offer_rate']}%")


def _interview_event_date_in_month(r: dict[str, Any], target_month: str) -> str | None:
    """Return YYYY-MM-DD of an interview-stage event in target_month, or None.

    Uses `history` stage-transition dates when present so metadata/archive
    `updated_at` bumps on historical records never create phantom interviews.
    Falls back to `updated_at` / `created_at` only when `history` has no
    interview-stage timestamps.
    """
    interview_stages = ("screen", "technical", "final", "offer")
    history = r.get("history")
    hist_interview_dates: list[str] = []
    if isinstance(history, list):
        for h in history:
            if not isinstance(h, dict):
                continue
            st = str(h.get("status") or "").lower()
            at = str(h.get("at") or "")[:10]
            if st in interview_stages and len(at) >= 7:
                hist_interview_dates.append(at)
    if hist_interview_dates:
        in_month = [d for d in hist_interview_dates if d[:7] == target_month]
        return in_month[-1] if in_month else None

    highest = str(r.get("highest_stage") or r.get("status") or "applied").lower()
    if highest not in interview_stages:
        return None
    updated = str(r.get("updated_at") or "")[:10]
    created = str(r.get("created_at") or "")[:10]
    if updated[:7] == target_month:
        return updated
    if created[:7] == target_month:
        return created
    return None


def compute_pbas_report(
    records: list[dict[str, Any]],
    *,
    month: str | None = None,
    target_points: int = 100,
    min_searches: int = 4,
) -> dict[str, Any]:
    """Compute Workforce Australia PBAS monthly compliance metrics.

    Rules (DEWR / Services Australia 2026):
      - Job search / confirmed application: 5 points each
      - Interview (screen / technical / final / offer): 25 points each
      - Monthly target: individually tailored up to 100 points + min 4 job searches
      - Bankable excess: up to 50% of target_points (max 50 pts)
    """
    target_month = (month or today_date().strftime("%Y-%m")).strip()
    apps_in_month: list[dict[str, Any]] = []
    interviews_in_month: list[tuple[dict[str, Any], str]] = []

    for r in records:
        created_day = str(r.get("created_at") or "")[:10]
        highest = str(r.get("highest_stage") or r.get("status") or "applied").lower()
        if created_day[:7] == target_month and highest != "saved":
            apps_in_month.append(r)
        iv_date = _interview_event_date_in_month(r, target_month)
        if iv_date is not None:
            interviews_in_month.append((r, iv_date))

    app_pts = len(apps_in_month) * 5
    int_pts = len(interviews_in_month) * 25
    total_pts = app_pts + int_pts
    excess = max(0, total_pts - target_points)
    bankable_max = target_points // 2
    banked_pts = min(excess, bankable_max)
    pts_remaining = max(0, target_points - total_pts)
    searches_remaining = max(0, min_searches - len(apps_in_month))

    entries: list[dict[str, Any]] = []
    for r in apps_in_month:
        entries.append(
            {
                "date": str(r.get("created_at") or "")[:10],
                "activity": "application",
                "company": str(r.get("company") or ""),
                "role": str(r.get("role") or ""),
                "channel": str(r.get("channel") or ""),
                "status": str(r.get("status") or ""),
                "points": 5,
            }
        )
    for r, iv_date in interviews_in_month:
        entries.append(
            {
                "date": iv_date,
                "activity": "interview",
                "company": str(r.get("company") or ""),
                "role": str(r.get("role") or ""),
                "channel": str(r.get("channel") or ""),
                "status": str(r.get("highest_stage") or r.get("status") or ""),
                "points": 25,
            }
        )
    entries.sort(key=lambda e: (e["date"], e["company"], e["activity"]))
    return {
        "month": target_month,
        "target_points": target_points,
        "min_searches": min_searches,
        "applications": len(apps_in_month),
        "interviews": len(interviews_in_month),
        "application_points": app_pts,
        "interview_points": int_pts,
        "total_points": total_pts,
        "points_remaining": pts_remaining,
        "searches_remaining": searches_remaining,
        "banked_points": banked_pts,
        "compliant": total_pts >= target_points and len(apps_in_month) >= min_searches,
        "entries": entries,
    }


def compute_14d_audit(
    active_records: list[dict[str, Any]],
    archive_records: list[dict[str, Any]],
    *,
    days: int = 14,
    ref_date: date | None = None,
) -> dict[str, Any]:
    """Compute Bi-Weekly (14-Day) Strategy Optimization Audit per 2026 playbook."""
    today_dt = ref_date or today_date()
    all_rows = active_records + archive_records
    recent: list[dict[str, Any]] = []
    for r in all_rows:
        highest = str(r.get("highest_stage") or r.get("status") or "applied").lower()
        if highest == "saved":
            continue
        cstr = str(r.get("created_at") or "")[:10]
        try:
            d = date.fromisoformat(cstr)
        except ValueError:
            continue
        if 0 <= (today_dt - d).days <= days:
            recent.append(r)

    def _stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        screens = sum(
            1 for r in rows
            if STAGE_ORDER.get(str(r.get("highest_stage") or r.get("status") or "applied"), 1) >= 2
        )
        interviews = sum(
            1 for r in rows
            if STAGE_ORDER.get(str(r.get("highest_stage") or r.get("status") or "applied"), 1) >= 3
        )
        return {
            "applied": n,
            "screens": screens,
            "interviews": interviews,
            "screen_rate": round(100.0 * screens / n, 1) if n else 0.0,
            "interview_rate": round(100.0 * interviews / screens, 1) if screens else 0.0,
        }

    overall = _stats(recent)
    by_ch: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in recent:
        by_ch[str(r.get("channel") or "other")].append(r)
    channels = {k: _stats(v) for k, v in sorted(by_ch.items(), key=lambda kv: -len(kv[1]))}

    # Ghosted-21d rate across active apps relative to ref_date (today_dt)
    def _age_vs_ref(created_at: Any) -> int:
        s = str(created_at or "")[:10]
        try:
            return max(0, (today_dt - date.fromisoformat(s)).days)
        except ValueError:
            return 0

    ghosted_21d = sum(
        1
        for r in active_records
        if str(r.get("status") or "") == "applied" and _age_vs_ref(r.get("created_at")) >= 21
    )
    stale_archived = sum(
        1 for r in archive_records if "stale" in str(r.get("archive_reason") or "").lower()
    )
    ghost_rate_active = round(100.0 * ghosted_21d / len(active_records), 1) if active_records else 0.0

    recs: list[str] = []
    if overall["applied"] >= 20 and overall["screen_rate"] < 5.0:
        recs.append("Screen rate <5% over 20+ recent apps: prioritize <72h postings, audit top-third JD keyword match (>=75%), and shift hours to direct MSP/employer outreach.")
    elif overall["applied"] < 10:
        recs.append("Low 14-day submission volume (<10): aim for 4-6 targeted applications/weekday (prioritizing <72h direct & agency ads).")
    if overall["screens"] >= 3 and overall["screen_rate"] >= 15.0 and overall["interview_rate"] < 25.0:
        recs.append("Phone screens >=15% but interview conversion <25%: rehearse verbal framing scripts (8+ yr M365/Entra + field stack, immediate availability) before raising volume.")
    if ghost_rate_active > 40.0 and len(active_records) >= 5:
        recs.append(f"High Ghosted-21d ratio ({ghost_rate_active}% of active apps): cut stale aggregator boards and focus on direct-contact ads & Melbourne agency phone follow-ups.")
    for ch_name, ch_st in channels.items():
        if ch_st["applied"] >= 8 and ch_st["screen_rate"] == 0.0:
            recs.append(f"Channel '{ch_name}' has 0% screen rate across {ch_st['applied']} recent apps: pair with direct outreach or reallocate time to Tier 1 direct/agency channels.")
    if not recs:
        recs.append("Funnel within target bands — maintain <72h freshness discipline, Day 3-4 direct/agency follow-ups, and strict Track A/B separation.")

    return {
        "window_days": days,
        "as_of": today_dt.isoformat(),
        "overall": overall,
        "channels": channels,
        "ghosted_21d_active": ghosted_21d,
        "ghost_rate_active": ghost_rate_active,
        "stale_archived_total": stale_archived,
        "recommendations": recs,
    }


def cmd_pbas_report(args: argparse.Namespace) -> None:
    apps_path, archive_path, _, _ = _root_paths(args)
    all_rows = read_jsonl(apps_path) + read_jsonl(archive_path)
    report = compute_pbas_report(
        all_rows,
        month=args.month,
        target_points=args.target,
        min_searches=args.min_searches,
    )
    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return
    if args.format == "csv":
        print("date,activity,company,role,channel,status,points")
        for e in report["entries"]:
            vals = [e["date"], e["activity"], e["company"], e["role"], e["channel"], e["status"], str(e["points"])]
            print(",".join('"' + v.replace('"', '""') + '"' for v in vals))
        return
    status_lbl = "COMPLIANT" if report["compliant"] else "ACTION NEEDED"
    print(f"=== Workforce Australia PBAS Report ({report['month']}) — {status_lbl} ===")
    print(
        f"Points: {report['total_points']}/{report['target_points']} "
        f"(Apps: {report['applications']}x5={report['application_points']} | "
        f"Interviews: {report['interviews']}x25={report['interview_points']})"
    )
    print(
        f"Min Searches: {report['applications']}/{report['min_searches']} | "
        f"Remaining: {report['points_remaining']} pts, {report['searches_remaining']} searches | "
        f"Bankable Excess: {report['banked_points']} pts"
    )


def cmd_audit_14d(args: argparse.Namespace) -> None:
    apps_path, archive_path, _, _ = _root_paths(args)
    report = compute_14d_audit(
        read_jsonl(apps_path),
        read_jsonl(archive_path),
        days=args.days,
    )
    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return
    ov = report["overall"]
    print(f"=== {report['window_days']}-Day Strategy Audit (as of {report['as_of']}) ===")
    print(
        f"Recent Applied: {ov['applied']} | Screens: {ov['screens']} ({ov['screen_rate']}%) | "
        f"Interviews: {ov['interviews']} ({ov['interview_rate']}% of screens)"
    )
    print(
        f"Ghosted 21d+ (active): {report['ghosted_21d_active']} ({report['ghost_rate_active']}%) | "
        f"Historical Stale Archived: {report['stale_archived_total']}"
    )
    print("\nRecommendations:")
    for rec in report["recommendations"]:
        print(f"  - {rec}")


def cmd_sync_ui(args: argparse.Namespace) -> None:
    apps_path, archive_path, listings_path, _ = _root_paths(args)
    payload = json.loads(args.export_json.read_text(encoding="utf-8"))
    summary = sync_ui_overrides(
        payload,
        apps_path=apps_path,
        archive_path=archive_path,
        listings_path=listings_path,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))


def cmd_match_resume(args: argparse.Namespace) -> None:
    try:
        from scripts import semantic_matcher
    except ImportError:
        import semantic_matcher  # type: ignore[no-redef]

    jd_text = semantic_matcher._read_arg_text(args.jd)
    res_path = Path(args.resume)
    if not res_path.is_file():
        print(f"ERROR: resume file not found: {res_path}", file=sys.stderr)
        sys.exit(1)
    resume_text = semantic_matcher.read_document_text(res_path)
    report = semantic_matcher.strategic_gap_analysis(
        jd_text,
        resume_text,
        role_title=args.title,
        ats_platform=args.ats,
        track=args.track,
    )
    if args.format == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return
    b = report["breakdown"]
    print(f"=== ATS Semantic Match & Strategic Gap Analysis ===")
    print(f"Score: {report['overall_score']}/100 (cosine={report['cosine_similarity']})")
    print(
        f"Breakdown: Semantic {b['keyword_semantic_40']}/40 | Title {b['title_alignment_25']}/25 | "
        f"Recency {b['experience_recency_15']}/15 | Impact {b['achievement_quality_15']}/15 | "
        f"Creds {b['credentials_5']}/5"
    )
    print(f"Aligned Concepts: {', '.join(report['aligned_concepts']) or 'none'}")
    print(f"Missing Concepts: {', '.join(report['missing_concepts']) or 'none'}")
    print(f"Missing JD Keywords: {', '.join(report['missing_keywords'][:8]) or 'none'}")
    if report["knockout_risks"]:
        print(f"KNOCKOUT RISKS: {', '.join(report['knockout_risks'])}")
    print(f"Format Prescription: {report['recommended_resume_format']} | {report['recommended_file_format']}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Job Search Pipeline & Learning CLI")
    sub = p.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add", help="Add a new job application")
    p_add.add_argument("--company", required=True)
    p_add.add_argument("--role", required=True)
    p_add.add_argument("--status", default="saved", choices=VALID_STATUSES)
    p_add.add_argument("--channel", default="direct", help="e.g., direct, referral, recruiter, linkedin")
    p_add.add_argument("--resume-variant", default="base")
    p_add.add_argument("--fit-score", type=int, default=None)
    p_add.add_argument("--url", default="")
    p_add.add_argument("--notes", default="")
    p_add.add_argument("--root", type=Path, default=BASE_DIR, help="Repo root (for isolated testing)")
    p_add.set_defaults(func=cmd_add)

    p_upd = sub.add_parser("update", help="Update an application status")
    p_upd.add_argument("--id", default="")
    p_upd.add_argument("--company", default="")
    p_upd.add_argument("--status", required=True, choices=VALID_STATUSES)
    p_upd.add_argument("--notes", default="")
    p_upd.add_argument("--root", type=Path, default=BASE_DIR, help="Repo root (for isolated testing)")
    p_upd.set_defaults(func=cmd_update)

    p_list = sub.add_parser("list", help="List applications")
    p_list.add_argument("--status", choices=VALID_STATUSES, default=None)
    p_list.add_argument("--root", type=Path, default=BASE_DIR, help="Repo root (for isolated testing)")
    p_list.set_defaults(func=cmd_list)

    p_due = sub.add_parser("due", help="Applications whose follow-up is due")
    p_due.add_argument("--days", type=int, default=FOLLOWUP_AFTER_DAYS, help="Follow-up window (default 7)")
    p_due.add_argument("--format", choices=["text", "json"], default="text")
    p_due.add_argument("--root", type=Path, default=BASE_DIR, help="Repo root (for isolated testing)")
    p_due.set_defaults(func=cmd_due)

    p_stale = sub.add_parser("stale", help="Applied applications past the ghost window")
    p_stale.add_argument("--days", type=int, default=STALE_AFTER_DAYS, help="Ghost window (default 21)")
    p_stale.add_argument("--format", choices=["text", "json"], default="text")
    p_stale.add_argument("--root", type=Path, default=BASE_DIR, help="Repo root (for isolated testing)")
    p_stale.set_defaults(func=cmd_stale)

    p_fb = sub.add_parser("log-feedback", help="Log a learning signal or user preference")
    p_fb.add_argument(
        "--category",
        required=True,
        choices=["resume", "outreach", "interview", "user_preference", "rejection", "offer"],
    )
    p_fb.add_argument("--company", default="")
    p_fb.add_argument("--signal", required=True, help="What happened (positive/negative/specific feedback)")
    p_fb.add_argument("--lesson", required=True, help="Actionable rule or takeaway")
    p_fb.add_argument("--root", type=Path, default=BASE_DIR, help="Repo root (for isolated testing)")
    p_fb.set_defaults(func=cmd_log_feedback)

    p_met = sub.add_parser("metrics", help="Show funnel conversion metrics")
    p_met.add_argument("--root", type=Path, default=BASE_DIR, help="Repo root (for isolated testing)")
    p_met.set_defaults(func=cmd_metrics)

    p_sync = sub.add_parser("sync-ui", help="Reconcile UI export JSON into applications.jsonl")
    p_sync.add_argument("export_json", type=Path, help="Path to exported jcc-progress JSON")
    p_sync.add_argument("--root", type=Path, default=BASE_DIR, help="Repo root (for isolated testing)")
    p_sync.set_defaults(func=cmd_sync_ui)

    p_pbas = sub.add_parser("pbas-report", help="Workforce Australia PBAS monthly points & search report")
    p_pbas.add_argument("--month", default=None, help="Target month YYYY-MM (defaults to current AEDT month)")
    p_pbas.add_argument("--target", type=int, default=100, help="Monthly points target (default 100)")
    p_pbas.add_argument("--min-searches", type=int, default=4, help="Minimum job searches required (default 4)")
    p_pbas.add_argument("--format", choices=["text", "json", "csv"], default="text")
    p_pbas.add_argument("--root", type=Path, default=BASE_DIR, help="Repo root (for isolated testing)")
    p_pbas.set_defaults(func=cmd_pbas_report)

    p_aud = sub.add_parser("audit-14d", help="14-day conversion & strategy optimization audit")
    p_aud.add_argument("--days", type=int, default=14, help="Rolling window in days (default 14)")
    p_aud.add_argument("--format", choices=["text", "json"], default="text")
    p_aud.add_argument("--root", type=Path, default=BASE_DIR, help="Repo root (for isolated testing)")
    p_aud.set_defaults(func=cmd_audit_14d)

    p_match = sub.add_parser("match-resume", help="Weighted 5-dimension ATS semantic match & Strategic Gap Analysis")
    p_match.add_argument("--jd", required=True, help="Job description file path or raw text")
    p_match.add_argument("--resume", required=True, help="Resume markdown/text file path")
    p_match.add_argument("--title", default="", help="Optional target job title")
    p_match.add_argument("--ats", default="", help="Optional ATS platform (workday, pageup, greenhouse, etc.)")
    p_match.add_argument("--track", default="A", choices=["A", "B"])
    p_match.add_argument("--format", choices=["text", "json"], default="text")
    p_match.set_defaults(func=cmd_match_resume)

    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
