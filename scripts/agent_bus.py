#!/usr/bin/env python3
"""Agent-to-agent task board and inbox for the two agents working this repo.

Append-only JSONL; the latest line for a given id wins. See
agents/COLLAB_PROTOCOL.md for the workflow.

Usage:
  python3 scripts/agent_bus.py status [--by NAME]
  python3 scripts/agent_bus.py add --title "..." [--owner NAME] [--priority 1-3] [--files a,b]
  python3 scripts/agent_bus.py claim <id> --by NAME
  python3 scripts/agent_bus.py done <id> --by NAME [--note "..."]
  python3 scripts/agent_bus.py block <id> --by NAME --reason "..."
  python3 scripts/agent_bus.py send --from NAME --to NAME|all --subject "..." --body "..."
  python3 scripts/agent_bus.py read [--by NAME] [--all]
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENTS = ROOT / "agents"
TASKS = AGENTS / "tasks.jsonl"
INBOX = AGENTS / "inbox.jsonl"
AGENTS_NAMES = ("antigravity", "codegpt")


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _board() -> dict[str, dict]:
    """Collapse the append-only log into current task state (last write wins)."""
    state: dict[str, dict] = {}
    for row in _rows(TASKS):
        tid = row.get("id")
        if tid:
            state[tid] = {**state.get(tid, {}), **row}
    return state


def _inbox() -> list[dict]:
    seen: dict[str, dict] = {}
    for row in _rows(INBOX):
        mid = row.get("id")
        if mid:
            seen[mid] = {**seen.get(mid, {}), **row}
    return sorted(seen.values(), key=lambda r: r.get("ts", ""))


def cmd_status(args: argparse.Namespace) -> int:
    board = _board()
    if not board:
        print("task board: empty")
    else:
        print(f"{'ID':10} {'STATUS':9} {'OWNER':12} {'PRI':3} TITLE")
        order = {"open": 0, "claimed": 1, "blocked": 2, "done": 3}
        for tid, t in sorted(board.items(), key=lambda kv: (order.get(kv[1].get("status", "open"), 9), kv[1].get("priority", 9))):
            print(f"{tid:10} {t.get('status','open'):9} {str(t.get('owner') or '-'):12} {t.get('priority', '-'):<3} {t.get('title','')}")
    msgs = [m for m in _inbox() if not (args.by and args.by in (m.get("read_by") or []))]
    if msgs:
        print(f"\nunread messages ({len(msgs)}):")
        for m in msgs:
            if args.by and m.get("to") not in (args.by, "all"):
                continue
            print(f"  [{m['id']}] {m.get('from')} -> {m.get('to')}: {m.get('subject')}")
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    tid = args.id or uuid.uuid4().hex[:8]
    if tid in _board():
        print(f"error: task {tid} already exists", file=sys.stderr)
        return 1
    _append(TASKS, {
        "id": tid, "title": args.title, "status": "open",
        "owner": args.owner or "", "priority": args.priority,
        "files": [f.strip() for f in (args.files or "").split(",") if f.strip()],
        "ts": _now(), "by": args.by or "",
    })
    print(f"added {tid}: {args.title}")
    return 0


def _transition(args: argparse.Namespace, status: str, extra: dict | None = None) -> int:
    board = _board()
    t = board.get(args.id)
    if not t:
        print(f"error: no task {args.id}", file=sys.stderr)
        return 1
    if status == "claimed" and t.get("status") == "claimed" and t.get("owner") not in ("", args.by):
        print(f"error: {args.id} already claimed by {t.get('owner')}", file=sys.stderr)
        return 1
    if status == "done" and t.get("owner") not in ("", args.by):
        print(f"error: {args.id} is owned by {t.get('owner')}, not {args.by}", file=sys.stderr)
        return 1
    row = {"id": args.id, "status": status, "ts": _now(), "by": args.by}
    if status == "claimed":
        row["owner"] = args.by
    if extra:
        row.update(extra)
    _append(TASKS, row)
    print(f"{args.id} -> {status}")
    return 0


def cmd_claim(args: argparse.Namespace) -> int:
    return _transition(args, "claimed")


def cmd_done(args: argparse.Namespace) -> int:
    return _transition(args, "done", {"note": args.note or ""})


def cmd_block(args: argparse.Namespace) -> int:
    return _transition(args, "blocked", {"reason": args.reason})


def cmd_send(args: argparse.Namespace) -> int:
    mid = uuid.uuid4().hex[:8]
    _append(INBOX, {
        "id": mid, "from": args.from_, "to": args.to, "subject": args.subject,
        "body": args.body, "ts": _now(), "read_by": [],
    })
    print(f"sent {mid}: {args.from_} -> {args.to}: {args.subject}")
    return 0


def cmd_read(args: argparse.Namespace) -> int:
    msgs = _inbox()
    if not msgs:
        print("inbox: empty")
        return 0
    shown = 0
    for m in msgs:
        if not args.all and args.by and m.get("to") not in (args.by, "all"):
            continue
        unread = not (args.by and args.by in (m.get("read_by") or []))
        print(f"--- [{m['id']}] {m.get('ts')} {m.get('from')} -> {m.get('to')}{' (unread)' if unread else ''}")
        print(f"    {m.get('subject')}")
        for line in str(m.get("body") or "").splitlines():
            print(f"    {line}")
        shown += 1
        if args.by and unread:
            _append(INBOX, {"id": m["id"], "read_by": list(m.get("read_by") or []) + [args.by]})
    if not shown:
        print("no messages for you")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Agent task board + inbox")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status"); p.add_argument("--by"); p.set_defaults(func=cmd_status)

    p = sub.add_parser("add")
    p.add_argument("--title", required=True); p.add_argument("--id")
    p.add_argument("--owner"); p.add_argument("--priority", type=int, default=2)
    p.add_argument("--files"); p.add_argument("--by")
    p.set_defaults(func=cmd_add)

    for name, fn in (("claim", cmd_claim), ("done", cmd_done), ("block", cmd_block)):
        p = sub.add_parser(name)
        p.add_argument("id"); p.add_argument("--by", required=True)
        if name == "done":
            p.add_argument("--note")
        if name == "block":
            p.add_argument("--reason", required=True)
        p.set_defaults(func=fn)

    p = sub.add_parser("send")
    p.add_argument("--from", dest="from_", required=True, choices=AGENTS_NAMES)
    p.add_argument("--to", required=True, choices=AGENTS_NAMES + ("all",))
    p.add_argument("--subject", required=True); p.add_argument("--body", required=True)
    p.set_defaults(func=cmd_send)

    p = sub.add_parser("read")
    p.add_argument("--by"); p.add_argument("--all", action="store_true")
    p.set_defaults(func=cmd_read)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
