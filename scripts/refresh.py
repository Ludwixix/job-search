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
import argparse, json, os, re, shutil, sys, subprocess, tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
APPS, ARCH, STATE = DATA / "applications.jsonl", DATA / "archive.jsonl", DATA / "state.json"
ACTIVE_DAYS, STAGE_DAYS, FOLLOWUP_DAYS = 30, 45, 7
LIVE = re.compile(r"(ACTION REQUIRED|awaiting client|interview|reschedule|offer|upcoming|next step|Call \d|technical talking points)", re.I)
ORDER = {"saved": 0, "applied": 1, "screen": 2, "technical": 3, "final": 4, "offer": 5, "rejected": -1}
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))


def today() -> date:
    return datetime.now(ZoneInfo("Australia/Melbourne")).date()


def read(p: Path):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def atomic_write_text(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=p.parent,
            prefix=f".{p.name}.",
            suffix=".tmp",
            delete=False,
        ) as f:
            tmp_path = f.name
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, p)
    except BaseException:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def write(p: Path, rows):
    atomic_write_text(p, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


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


def sync_gmail(apps, archive, t, dry, status_out: dict[str, Any] | None = None):
    gmail_scan = sys.modules.get("scripts.gmail_scan") or sys.modules.get("gmail_scan")
    if gmail_scan is None:
        if __package__:
            from . import gmail_scan
        else:
            import gmail_scan
    log = {"new": [], "updated": [], "closed": [], "rejected": []}
    try:
        items = sorted(gmail_scan.scan(), key=lambda i: i["date"])
        if status_out is not None:
            status_out.update({"ok": True, "skipped": False, "reason": ""})
    except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
        if status_out is not None:
            status_out.update(
                {
                    "ok": False,
                    "skipped": isinstance(exc, FileNotFoundError),
                    "reason": str(exc),
                }
            )
        return log
    known = apps + archive
    for it in items:
        k, co, role, dt = it["kind"], it["company"], it["role"], it["date"]
        row = next((r for r in known if match(r, co, role)), None)
        link = "https://mail.google.com/mail/u/0/#search/" + re.sub(r"\s+", "+", it["subject"][:60])
        if k == "applied":
            if row:
                continue
            h = int(__import__('hashlib').md5((co+role+dt).encode()).hexdigest()[:6], 16)
            row = {"id": f"g{h:08d}", "company": co, "role": role, "status": "applied",
                   "highest_stage": "applied", "channel": "gmail-sync", "resume_variant": "", "fit_score": None, "url": link,
                   "notes": "Confirmation email " + dt, "created_at": dt, "updated_at": dt, "history": []}
            add_hist(row, "applied", dt, "Gmail confirmation: " + it["subject"][:70])
            apps.append(row); known.append(row); log["new"].append(f"{co} – {role}")
        elif not row:
            continue
        elif k == "interview" and ORDER.get(row["status"], 0) < 2 and ORDER.get(row["status"], 0) >= 0:
            row["status"] = row["highest_stage"] = "screen"
            row["sub_status"] = "Interview / Assessment"
            row["last_activity"] = dt; row["notes"] = (row.get("notes", "") + f" | Interview email {dt}: {it['subject'][:60]}").strip(" |")
            add_hist(row, "screen", dt, it["subject"][:70]); log["updated"].append(f"{row['company']} → screen")
        elif k == "action_required" and row in apps and ORDER.get(row["status"], 0) >= 0:
            if row.get("sub_status") != "Action Required":
                row["sub_status"] = "Action Required"
                row["last_activity"] = dt
                add_hist(row, row["status"], dt, "Action Required: " + it["subject"][:60])
                log["updated"].append(f"{row['company']} → Action Required")
        elif k == "viewed" and row in apps and ORDER.get(row["status"], 0) == 1:
            if not row.get("sub_status"):
                row["sub_status"] = "Viewed by Employer"
                row["last_activity"] = dt
                add_hist(row, row["status"], dt, "Employer viewed on SEEK")
                log["updated"].append(f"{row['company']} → Viewed by Employer")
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


def run_refresh(
    root: Path | None = None,
    *,
    no_gmail: bool = False,
    no_drive: bool = True,
    dry_run: bool = False,
    rebuild: bool = True,
    sync_seek: bool = False,
    scout: bool = False,
) -> dict[str, Any]:
    active_root = (root or ROOT).resolve()
    data_dir = active_root / "data"
    apps_path = data_dir / "applications.jsonl"
    arch_path = data_dir / "archive.jsonl"
    last_run_path = data_dir / "last_run.json"

    t = today()
    if apps_path.exists() and not dry_run:
        shutil.copy(apps_path, data_dir / "applications.backup.jsonl")

    backend_mod = sys.modules.get("scripts.backend_sync") or sys.modules.get("backend_sync")
    if backend_mod is None:
        try:
            if __package__:
                from . import backend_sync as backend_mod  # type: ignore[no-redef]
            else:
                import backend_sync as backend_mod  # type: ignore[no-redef]
        except ImportError:
            backend_mod = None

    has_gdrive = bool(shutil.which("gdrive"))
    prev_sheet_url = ""
    prev_doc_url = ""
    pull_merged: dict[str, int] = {"created": 0, "updated": 0, "archived": 0, "restored": 0, "skipped_stale": 0}
    pull_error = ""

    if not no_drive and not dry_run and has_gdrive and backend_mod is not None:
        cfg_before = backend_mod.load_gas_config(active_root)
        prev_sheet_url = str(cfg_before.get("sheet_url") or "")
        prev_doc_url = str(cfg_before.get("doc_url") or "")
        if cfg_before.get("sheet_id") or cfg_before.get("gas_url"):
            pull_res = backend_mod.sync_backend(
                active_root,
                pull_remote=True,
                push_drive=False,
                push_html=False,
                dry_run=False,
            )
            pull_merged = dict(pull_res.get("merged") or pull_merged)
            if not pull_res.get("ok"):
                pull_error = str(pull_res.get("error") or "")

    apps, archive = read(apps_path), read(arch_path)

    # junk from the v1 gmail sync (HTML snippets) is dropped; v2 re-derives clean rows
    apps = [
        r for r in apps
        if not (r.get("channel") == "gmail-sync" and ("<b>" in r.get("role", "") or "Gmail Thread" in r.get("company", "")))
    ]

    prior_gmail: dict[str, Any] = {}
    if last_run_path.exists():
        try:
            prior_gmail = json.loads(last_run_path.read_text(encoding="utf-8")).get("gmail", {}) or {}
        except (json.JSONDecodeError, OSError):
            prior_gmail = {}

    gmail_status: dict[str, Any]
    if no_gmail:
        gmail_status = {"ok": True, "skipped": True, "reason": "--no-gmail"}
        log: dict[str, Any] = prior_gmail
    else:
        gmail_status = {"ok": True, "skipped": False, "reason": ""}
        log = sync_gmail(apps, archive, t, dry_run, status_out=gmail_status)
        if not gmail_status.get("ok"):
            log = prior_gmail

    keep, moved = [], []
    for r in apps:
        why = classify(r, t)
        if why:
            r["archived_on"], r["archive_reason"] = t.isoformat(), why
            moved.append(r)
        else:
            keep.append(enrich(r, t))

    ids = {r["id"] for r in archive}
    archive += [r for r in moved if r["id"] not in ids]
    keep.sort(key=lambda r: (r["priority"], -ORDER.get(r["status"], 0), r["age_days"]))

    summary: dict[str, Any] = {
        "date": t.isoformat(),
        "active": len(keep),
        "archived_now": len(moved),
        "archive_total": len(archive),
        "gmail": log,
        "gmail_status": gmail_status,
        "by_status": {s: sum(1 for r in keep if r["status"] == s) for s in ORDER if any(r["status"] == s for r in keep)},
    }

    build_script = active_root / "scripts" / "build_dashboard.py"
    drive_status: dict[str, Any] = {
        "ok": True,
        "skipped": True,
        "reason": "dry-run" if dry_run else ("--no-drive" if no_drive else "pending"),
        "file_id": DRIVE_FILE_ID,
    }
    backend_status: dict[str, Any] = {
        "ok": True,
        "skipped": True,
        "reason": "dry-run" if dry_run else ("--no-drive" if no_drive else "pending"),
        "merged": pull_merged,
    }

    if dry_run:
        summary["drive"] = drive_status
        summary["backend"] = backend_status
        return summary

    write(apps_path, keep)
    write(arch_path, archive)

    if scout:
        try:
            scout_mod = sys.modules.get("scripts.job_scout") or sys.modules.get("job_scout")
            if scout_mod is None:
                if __package__:
                    from . import job_scout as scout_mod  # type: ignore[no-redef]
                else:
                    import job_scout as scout_mod  # type: ignore[no-redef]
            summary["scout"] = scout_mod.run_job_scout(root=active_root, no_gmail=no_gmail, dry_run=False)
        except Exception as exc:
            summary["scout"] = {"ok": False, "error": str(exc)}
    elif sync_seek:
        try:
            seek_mod = sys.modules.get("scripts.seek_sync") or sys.modules.get("seek_sync")
            if seek_mod is None:
                if __package__:
                    from . import seek_sync as seek_mod  # type: ignore[no-redef]
                else:
                    import seek_sync as seek_mod  # type: ignore[no-redef]
            summary["seek"] = seek_mod.sync_seek_listings(root=active_root, dry_run=False)
        except Exception as exc:
            summary["seek"] = {"ok": False, "error": str(exc)}

    # Guarantee every listing carries all required fields (track/fit/source/
    # ad_meta/closes/semantic_match) after any scout/sync, so nothing is missed.
    try:
        enrich_mod = sys.modules.get("scripts.enrich") or sys.modules.get("enrich")
        if enrich_mod is None:
            if __package__:
                from . import enrich as enrich_mod  # type: ignore[no-redef]
            else:
                import enrich as enrich_mod  # type: ignore[no-redef]
        _enrich = enrich_mod.enrich_all(active_root, fetch_ads=False)
        summary["enrich"] = {k: v for k, v in _enrich.items() if k != "coverage"}
    except Exception as exc:  # noqa: BLE001
        summary["enrich"] = {"ok": False, "error": str(exc)}

    atomic_write_text(last_run_path, json.dumps(summary, indent=1, ensure_ascii=False))

    if rebuild and build_script.exists():
        subprocess.run([sys.executable, str(build_script)], cwd=str(active_root), check=True)

    if not no_drive:
        cc_file = active_root / "app" / "command_center.html"
        if not shutil.which("gdrive"):
            drive_status = {
                "ok": False,
                "skipped": True,
                "reason": "gdrive CLI not found",
                "file_id": DRIVE_FILE_ID,
            }
            backend_status = {
                "ok": False,
                "skipped": True,
                "reason": "gdrive CLI not found",
                "merged": pull_merged,
            }
        elif backend_mod is not None:
            backend_res = backend_mod.sync_backend(
                active_root,
                pull_remote=False,
                push_drive=True,
                push_html=True,
                dry_run=False,
            )
            newly_linked = (
                (not prev_sheet_url and bool(backend_res.get("sheet_url")))
                or (not prev_doc_url and bool(backend_res.get("doc_url")))
            )
            drive_html_id = str(backend_res.get("drive_html_id") or DRIVE_FILE_ID)
            second_push_err = ""
            if backend_res.get("ok") and newly_linked and rebuild and build_script.exists():
                subprocess.run([sys.executable, str(build_script)], cwd=str(active_root), check=True)
                if cc_file.exists():
                    try:
                        subprocess.run(
                            ["gdrive", "mutate", "update", drive_html_id, str(cc_file), "--mime-type", "text/html"],
                            check=True,
                            capture_output=True,
                            text=True,
                            timeout=120,
                        )
                    except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
                        second_push_err = str(exc)

            ok_final = bool(backend_res.get("ok")) and not second_push_err
            err_final = second_push_err or str(backend_res.get("error") or "")
            drive_status = {
                "ok": ok_final,
                "skipped": False,
                "reason": err_final,
                "file_id": drive_html_id,
            }
            backend_status = {
                "ok": ok_final,
                "skipped": False,
                "sheet_id": str(backend_res.get("sheet_id") or ""),
                "sheet_url": str(backend_res.get("sheet_url") or ""),
                "doc_id": str(backend_res.get("doc_id") or ""),
                "doc_url": str(backend_res.get("doc_url") or ""),
                "permissions_ok": bool(backend_res.get("permissions_ok")),
                "merged": pull_merged,
                "error": err_final or pull_error,
            }
        else:
            try:
                subprocess.run(
                    ["gdrive", "mutate", "update", DRIVE_FILE_ID, str(cc_file), "--mime-type", "text/html"],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                drive_status = {
                    "ok": True,
                    "skipped": False,
                    "reason": "",
                    "file_id": DRIVE_FILE_ID,
                }
            except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
                drive_status = {
                    "ok": False,
                    "skipped": False,
                    "reason": str(exc),
                    "file_id": DRIVE_FILE_ID,
                }

    summary["drive"] = drive_status
    summary["backend"] = backend_status
    atomic_write_text(last_run_path, json.dumps(summary, indent=1, ensure_ascii=False))
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-gmail", action="store_true")
    ap.add_argument("--no-drive", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--sync-seek", action="store_true")
    ap.add_argument("--scout", action="store_true")
    ap.add_argument("--root", type=Path, default=None)
    a = ap.parse_args()
    summary = run_refresh(
        root=a.root,
        no_gmail=a.no_gmail,
        no_drive=a.no_drive,
        dry_run=a.dry_run,
        rebuild=not a.no_build,
        sync_seek=a.sync_seek,
        scout=a.scout,
    )
    print(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()

