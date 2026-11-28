#!/usr/bin/env python3
"""One-command pipeline refresh for Sam's job search.

    python3 scripts/refresh.py            # sync Gmail -> archive stale -> compute actions -> rebuild dashboard
    python3 scripts/refresh.py --no-gmail # skip the Gmail scan
    python3 scripts/refresh.py --dry-run  # show what would change, write nothing

Rules ("recent & active only"):
  * applied            -> active for ACTIVE_DAYS (30) after the application date
  * screen/technical.. -> active for STAGE_DAYS (45), or while notes show a live next action
  * rejected / posting closed / stale -> moved to data/archive.jsonl (never deleted; still counted in learning metrics)
Read-only on Gmail. Never sends or deletes anything.
"""
from __future__ import annotations
import argparse, json, re, shutil, sys, subprocess
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
APPS, ARCH, STATE = DATA / "applications.jsonl", DATA / "archive.jsonl", DATA / "state.json"
ACTIVE_DAYS, STAGE_DAYS, FOLLOWUP_DAYS = 30, 45, 7
LIVE = re.compile(r"(ACTION REQUIRED|awaiting client|interview|reschedule|offer|upcoming|next step|Call \d|technical talking points)", re.I)
ORDER = {"saved": 0, "applied": 1, "screen": 2, "technical": 3, "final": 4, "offer": 5, "rejected": -1}
sys.path.insert(0, str(ROOT / "scripts"))


def today() -> date:
    return datetime.now(ZoneInfo("Australia/Melbourne")).date()


def read(p: Path):
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []


def write(p: Path, rows):
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def d(s: str | None) -> date | None:
    try:
        return date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def norm(s: str) -> str:
    s = re.sub(r"\(.*?\)|pty|ltd|limited|inc\.?|p/l|group|services|solutions|via .*", "", s.lower())
    return re.sub(r"[^a-z0-9 ]", "", s).strip()


def match(row, company: str, role: str = "") -> bool:
    a, b = norm(row["company"]), norm(company)
    if not a or not b or b in ("indeed", "seek applications"):
        return bool(role) and norm(row["role"]) == norm(role) and len(norm(role)) > 6
    return a == b or (len(a) > 4 and a in b) or (len(b) > 4 and b in a) or a.split()[0] == b.split()[0] and len(a.split()[0]) > 4


def add_hist(row, status, at, note):
    row.setdefault("history", []).append({"status": status, "at": at, "note": note})


def sync_gmail(apps, archive, t, dry):
    import gmail_scan
    log = {"new": [], "updated": [], "closed": [], "rejected": []}
    items = sorted(gmail_scan.scan(), key=lambda i: i["date"])
    known = apps + archive
    for it in items:
        k, co, role, dt = it["kind"], it["company"], it["role"], it["date"]
        row = next((r for r in known if match(r, co, role)), None)
        link = "https://mail.google.com/mail/u/0/#search/" + re.sub(r"\s+", "+", it["subject"][:60])
        if k == "applied":
            if row:
                continue
            row = {"id": f"g{int(__import__("hashlib").md5((co+role+dt).encode()).hexdigest()[:6],16):08d}", "company": co, "role": role, "status": "applied",
                   "highest_stage": "applied", "channel": "gmail-sync", "resume_variant": "", "fit_score": None, "url": link,
                   "notes": "Confirmation email " + dt, "created_at": dt, "updated_at": dt, "history": []}
            add_hist(row, "applied", dt, "Gmail confirmation: " + it["subject"][:70])
            apps.append(row); known.append(row); log["new"].append(f"{co} – {role}")
        elif not row:
            continue
        elif k == "interview" and ORDER.get(row["status"], 0) < 2 and ORDER.get(row["status"], 0) >= 0:
            row["status"] = row["highest_stage"] = "screen"
            row["last_activity"] = dt; row["notes"] = (row.get("notes", "") + f" | Interview email {dt}: {it['subject'][:60]}").strip(" |")
            add_hist(row, "screen", dt, it["subject"][:70]); log["updated"].append(f"{row['company']} → screen")
        elif k == "rejected" and row["status"] != "rejected":
            row["status"] = "rejected"; add_hist(row, "rejected", dt, it["subject"][:70]); log["rejected"].append(row["company"])
        elif k == "closed" and row in apps:
            row["close_reason"] = "posting closed"; row["closed_on"] = dt; log["closed"].append(row["company"])
    return log


def classify(r, t):
    """Return archive reason or None if the row is recent & active."""
    st = r.get("status")
    if st == "rejected": return "rejected"
    created = d(r.get("last_activity")) or d(r.get("created_at"))
    age = (t - created).days if created else 999
    live = bool(LIVE.search(r.get("notes", ""))) and age <= 60  # open lead with a real next step
    if r.get("close_reason") and ORDER.get(st, 0) < 2 and not live: return "posting closed"
    if live: return None
    if st == "withdrawn": return "withdrawn"
    if ORDER.get(st, 0) >= 2:
        if age <= STAGE_DAYS: return None
        return "stale (no movement)"
    return None if age <= ACTIVE_DAYS else "stale (no response in 30d)"


def enrich(r, t):
    c = d(r.get("created_at")); age = (t - c).days if c else 0
    r["age_days"] = age
    nxt, due = None, None
    st, notes = r["status"], r.get("notes", "")
    m = re.search(r"Next: ([^|]+)", notes)
    if m and LIVE.search(m.group(1)): nxt = m.group(1).strip()
    elif ORDER.get(st, 0) >= 2: nxt = "Prepare for / follow up on interview stage"
    elif st == "applied":
        due = (c + timedelta(days=FOLLOWUP_DAYS)).isoformat() if c else None
        nxt = f"Follow up (applied {age}d ago, no reply)" if age >= FOLLOWUP_DAYS else f"Wait – follow up on {due}"
    r["next_action"], r["follow_up_due"] = nxt, due
    r["priority"] = (0 if ORDER.get(st, 0) >= 2 else 1 if (st == "applied" and age >= FOLLOWUP_DAYS) else 2)
    return r


DRIVE_FILE_ID = "1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7"


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--no-gmail", action="store_true"); ap.add_argument("--no-drive", action="store_true"); ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(); t = today()
    apps, archive = read(APPS), read(ARCH)
    shutil.copy(APPS, DATA / "applications.backup.jsonl") if APPS.exists() and not a.dry_run else None
    # junk from the v1 gmail sync (HTML snippets) is dropped; v2 re-derives clean rows
    apps = [r for r in apps if not (r.get("channel") == "gmail-sync" and ("<b>" in r.get("role", "") or "Gmail Thread" in r["company"]))]
    log = {} if a.no_gmail else sync_gmail(apps, archive, t, a.dry_run)
    keep, moved = [], []
    for r in apps:
        why = classify(r, t)
        if why: r["archived_on"], r["archive_reason"] = t.isoformat(), why; moved.append(r)
        else: keep.append(enrich(r, t))
    ids = {r["id"] for r in archive}
    archive += [r for r in moved if r["id"] not in ids]
    keep.sort(key=lambda r: (r["priority"], -ORDER.get(r["status"], 0), r["age_days"]))
    summary = {"date": t.isoformat(), "active": len(keep), "archived_now": len(moved), "archive_total": len(archive), "gmail": log,
               "by_status": {s: sum(1 for r in keep if r["status"] == s) for s in ORDER if any(r["status"] == s for r in keep)}}
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    if a.dry_run: return
    write(APPS, keep); write(ARCH, archive)
    if a.no_gmail and (DATA / "last_run.json").exists(): summary["gmail"] = json.loads((DATA / "last_run.json").read_text()).get("gmail", {})
    (DATA / "last_run.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    subprocess.run([sys.executable, str(ROOT / "scripts" / "build_dashboard.py")], check=True)
    if not a.no_drive:
        subprocess.run(["gdrive", "mutate", "update", DRIVE_FILE_ID, str(ROOT / "app" / "command_center.html"), "--mime-type", "text/html"], check=True)


if __name__ == "__main__":
    main()

