#!/usr/bin/env python3
"""Job Search Pipeline & Adaptive Learning CLI."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
APPS_FILE = BASE_DIR / "data" / "applications.jsonl"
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


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            records.append(json.loads(line))
    return records


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(json.dumps(r, ensure_ascii=False) for r in records)
    path.write_text((content + "\n") if content else "", encoding="utf-8")


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def cmd_add(args: argparse.Namespace) -> None:
    app_id = uuid.uuid4().hex[:8]
    ts = now_iso()
    record = {
        "id": app_id,
        "company": args.company,
        "role": args.role,
        "status": args.status,
        "highest_stage": args.status if args.status in STAGE_ORDER else "applied",
        "channel": args.channel,
        "resume_variant": args.resume_variant,
        "fit_score": args.fit_score,
        "url": args.url or "",
        "notes": args.notes or "",
        "created_at": ts,
        "updated_at": ts,
        "history": [{"status": args.status, "at": ts, "note": args.notes or "created"}],
    }
    append_jsonl(APPS_FILE, record)
    print(f"Added application {app_id}: {args.company} — {args.role} [{args.status}]")


def cmd_update(args: argparse.Namespace) -> None:
    records = read_jsonl(APPS_FILE)
    found = False
    ts = now_iso()
    for r in records:
        if r["id"] == args.id or (
            args.company and r["company"].lower() == args.company.lower()
        ):
            r["status"] = args.status
            if args.status in STAGE_ORDER:
                prev_rank = STAGE_ORDER.get(r.get("highest_stage", "saved"), 0)
                if STAGE_ORDER[args.status] > prev_rank:
                    r["highest_stage"] = args.status
            if args.notes:
                r["notes"] = args.notes
            r["updated_at"] = ts
            r.setdefault("history", []).append(
                {"status": args.status, "at": ts, "note": args.notes or ""}
            )
            found = True
            print(f"Updated {r['id']} ({r['company']} — {r['role']}) -> {args.status}")
            break
    if not found:
        print("Error: Application not found.", file=sys.stderr)
        sys.exit(1)
    write_jsonl(APPS_FILE, records)


def cmd_list(args: argparse.Namespace) -> None:
    records = read_jsonl(APPS_FILE)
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
    record = {
        "id": uuid.uuid4().hex[:8],
        "timestamp": now_iso(),
        "category": args.category,
        "company": args.company or "",
        "signal": args.signal,
        "lesson": args.lesson,
    }
    append_jsonl(FEEDBACK_FILE, record)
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
    apps = read_jsonl(APPS_FILE)
    feedback = read_jsonl(FEEDBACK_FILE)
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
    p_add.set_defaults(func=cmd_add)

    p_upd = sub.add_parser("update", help="Update an application status")
    p_upd.add_argument("--id", default="")
    p_upd.add_argument("--company", default="")
    p_upd.add_argument("--status", required=True, choices=VALID_STATUSES)
    p_upd.add_argument("--notes", default="")
    p_upd.set_defaults(func=cmd_update)

    p_list = sub.add_parser("list", help="List applications")
    p_list.add_argument("--status", choices=VALID_STATUSES, default=None)
    p_list.set_defaults(func=cmd_list)

    p_fb = sub.add_parser("log-feedback", help="Log a learning signal or user preference")
    p_fb.add_argument(
        "--category",
        required=True,
        choices=["resume", "outreach", "interview", "user_preference", "rejection", "offer"],
    )
    p_fb.add_argument("--company", default="")
    p_fb.add_argument("--signal", required=True, help="What happened (positive/negative/specific feedback)")
    p_fb.add_argument("--lesson", required=True, help="Actionable rule or takeaway")
    p_fb.set_defaults(func=cmd_log_feedback)

    p_met = sub.add_parser("metrics", help="Show funnel conversion metrics")
    p_met.set_defaults(func=cmd_metrics)

    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
