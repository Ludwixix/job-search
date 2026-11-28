#!/usr/bin/env python3
"""Local Web Command Center for Job Search, Quick-Apply & Gmail Sync."""

from __future__ import annotations

import json
import mimetypes
import re
import subprocess
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
APP_DIR = BASE_DIR / "app"
DATA_FILE = BASE_DIR / "data" / "applications.jsonl"
PDF_DIR = BASE_DIR / "resumes" / "ready_pdfs"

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


def read_apps() -> list[dict[str, Any]]:
    if not DATA_FILE.exists():
        return []
    out = []
    for line in DATA_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def write_apps(apps: list[dict[str, Any]]) -> None:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(json.dumps(a, ensure_ascii=False) for a in apps)
    DATA_FILE.write_text((content + "\n") if content else "", encoding="utf-8")


def read_text_safe(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def get_quick_apply_cards() -> list[dict[str, Any]]:
    return [
        {
            "id": "qa-staffaus",
            "track": "Track B (Fast Cash)",
            "company": "Staff Australia",
            "role": "Storeperson / Pick Packer (Port Melbourne)",
            "pay": "$38.80/hr + OT + super",
            "type": "Casual · Immediate",
            "apply_url": "https://mail.google.com/mail/u/0/#inbox/1a2205ec58b6c9fc",
            "apply_label": "Open Toby AI Chat (Gmail)",
            "resume_pdf": "Sam_Ludwig_Resume_Casual_Warehouse_Ops.pdf",
            "cover_letter": "",
            "notes": "Complete Toby AI chat from your Nov 28 Gmail invite; free parking onsite.",
        },
        {
            "id": "qa-chandler",
            "track": "Track B (Fast Cash)",
            "company": "Chandler Services",
            "role": "Storeperson (Pick/Pack & Delivery)",
            "pay": "$35.00/hr",
            "type": "Casual · Windsor VIC (~5 min)",
            "apply_url": "https://www.seek.com.au/warehouse-jobs/in-St-Kilda-VIC-3182",
            "apply_label": "Apply on SEEK",
            "resume_pdf": "Sam_Ludwig_Resume_Casual_Warehouse_Ops.pdf",
            "cover_letter": "",
            "notes": "5 min from Balaclava; uses your Full VIC Driver's Licence.",
        },
        {
            "id": "qa-vicgov",
            "track": "Track A (Career)",
            "company": "Victorian Government (Emergency Services)",
            "role": "System Engineer (Ref 3034)",
            "pay": "$121,993 – $121,994 + super",
            "type": "Ongoing FT · Melbourne CBD",
            "apply_url": "https://www.careers.vic.gov.au/job/system-engineer-99077",
            "apply_label": "Apply Direct (Careers Vic)",
            "resume_pdf": "Sam_Ludwig_Resume_VicGov_System_Engineer.pdf",
            "cover_letter_pdf": "Sam_Ludwig_Cover_Letter_VicGov_System_Engineer.pdf",
            "cover_letter": read_text_safe(BASE_DIR / "resumes" / "vicgov_system_engineer" / "cover_letter.md"),
            "notes": "Direct Vic Gov channel (4.1% historical screen rate).",
        },
        {
            "id": "qa-ahpra",
            "track": "Track A (Career)",
            "company": "AHPRA",
            "role": "Systems Engineer - Cloud Infrastructure",
            "pay": "$135,031 + super",
            "type": "FT Hybrid · Melbourne CBD",
            "apply_url": "https://au.seek.com/senior-cloud-engineer-jobs/in-All-Melbourne-VIC",
            "apply_label": "Apply on SEEK",
            "resume_pdf": "Sam_Ludwig_Resume_AHPRA_Cloud_Infra.pdf",
            "cover_letter_pdf": "Sam_Ludwig_Cover_Letter_AHPRA_Cloud_Infra.pdf",
            "cover_letter": read_text_safe(BASE_DIR / "resumes" / "ahpra_cloud_infra" / "cover_letter.md"),
            "notes": "Strong Azure/Entra/M365 + Essential 8 governance fit.",
        },
        {
            "id": "qa-servicestream",
            "track": "Track A (Career)",
            "company": "Service Stream Limited",
            "role": "Senior Digital Support Engineer",
            "pay": "Market (~$105k–$125k)",
            "type": "FT (5d onsite) · Melbourne",
            "apply_url": "https://au.seek.com/senior-cloud-engineer-jobs/in-All-Melbourne-VIC",
            "apply_label": "Apply on SEEK",
            "resume_pdf": "Sam_Ludwig_Resume_ServiceStream_Digital_Support.pdf",
            "cover_letter_pdf": "Sam_Ludwig_Cover_Letter_ServiceStream_Digital_Support.pdf",
            "cover_letter": read_text_safe(BASE_DIR / "resumes" / "servicestream_digital_support" / "cover_letter.md"),
            "notes": "M365, Intune, Win 11, L2/L3 + AU Citizen + full driver's licence.",
        },
        {
            "id": "qa-vsba",
            "track": "Track A (Career)",
            "company": "Vic Gov (VSBA / Dept of Education)",
            "role": "Technology Advisor - Systems Support",
            "pay": "VPS Grade (~$80k–$105k)",
            "type": "Fixed-term FT · Melbourne CBD",
            "apply_url": "https://jobs.careers.vic.gov.au/jobtools/jncustomsearch.viewFullSingle?in_organid=14184&in_jnCounter=226730463&in_jobDate=all",
            "apply_label": "Apply Direct (Careers Vic)",
            "resume_pdf": "Sam_Ludwig_Resume_VicGov_System_Engineer.pdf",
            "cover_letter": "",
            "notes": "Direct Dept of Education VIC & SharePoint overlap.",
        },
    ]


def compute_metrics(apps: list[dict[str, Any]]) -> dict[str, Any]:
    applied = [a for a in apps if a.get("status") != "saved"]
    n = len(applied)
    screens = sum(1 for a in applied if STAGE_ORDER.get(a.get("highest_stage", "applied"), 1) >= 2)
    techs = sum(1 for a in applied if STAGE_ORDER.get(a.get("highest_stage", "applied"), 1) >= 3)
    offers = sum(1 for a in applied if a.get("highest_stage") == "offer" or a.get("status") == "offer")
    active = sum(1 for a in apps if a.get("status") in ("applied", "screen", "technical", "final"))
    interviews = sum(1 for a in apps if a.get("status") in ("screen", "technical", "final"))

    by_channel: dict[str, dict[str, Any]] = defaultdict(lambda: {"applied": 0, "screens": 0})
    for a in applied:
        ch = a.get("channel", "direct")
        by_channel[ch]["applied"] += 1
        if STAGE_ORDER.get(a.get("highest_stage", "applied"), 1) >= 2:
            by_channel[ch]["screens"] += 1

    channel_summary = []
    for ch, vals in sorted(by_channel.items(), key=lambda x: -x[1]["applied"]):
        rate = round(vals["screens"] / vals["applied"] * 100, 1) if vals["applied"] else 0.0
        channel_summary.append({"channel": ch, "applied": vals["applied"], "screens": vals["screens"], "screen_rate": rate})

    return {
        "total": len(apps),
        "applied": n,
        "active": active,
        "interviews": interviews,
        "screens": screens,
        "screen_rate": round(screens / n * 100, 1) if n else 0.0,
        "techs": techs,
        "offers": offers,
        "by_channel": channel_summary[:8],
    }


def sync_gmail() -> dict[str, Any]:
    """Query Gmail for recent job threads and sync statuses into applications.jsonl."""
    query = '("your application" OR "thank you for your application" OR "interview" OR "unsuccessful" OR "shortlisted") -coupon -black -sale'
    try:
        res = subprocess.run(
            ["gmail", "readonly", "threads", query, "--max", "20", "--json"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if res.returncode != 0:
            return {"ok": False, "error": res.stderr.strip() or "gmail cli failed"}
        data = json.loads(res.stdout or "[]")
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    apps = read_apps()
    known_urls = {a.get("url", "") for a in apps if a.get("url")}
    new_items = []
    updated_items = []
    ts = now_iso()

    threads = data if isinstance(data, list) else data.get("threads", [])
    for t in threads:
        tid = t.get("id") or t.get("threadId") or ""
        snippet = (t.get("snippet") or "").strip()
        if not tid or not snippet:
            continue
        lower = snippet.lower()
        # Skip obvious non-job spam
        if any(bad in lower for bad in ("invoice", "mastercard", "music prize", "black friday", "adidas", "coupon")):
            continue
        url = f"https://mail.google.com/mail/u/0/#inbox/{tid}"

        inferred_status = "applied"
        if any(k in lower for k in ("offer of employment", "pleased to offer")):
            inferred_status = "offer"
        elif any(k in lower for k in ("operational interview", "technical interview", "coding")):
            inferred_status = "technical"
        elif any(k in lower for k in ("interview", "chat with me", "phone screen", "shortlisted")):
            inferred_status = "screen"
        elif any(k in lower for k in ("unsuccessful", "not proceeding", "moved forward with other")):
            inferred_status = "rejected"

        if url in known_urls:
            for a in apps:
                if a.get("url") == url and a.get("status") != inferred_status:
                    # Only advance or mark rejected
                    if inferred_status == "rejected" or STAGE_ORDER.get(inferred_status, 0) > STAGE_ORDER.get(a.get("status", "saved"), 0):
                        a["status"] = inferred_status
                        if inferred_status in STAGE_ORDER:
                            a["highest_stage"] = inferred_status
                        a["updated_at"] = ts
                        a.setdefault("history", []).append({"status": inferred_status, "at": ts, "note": "Gmail sync"})
                        updated_items.append({"company": a["company"], "status": inferred_status})
            continue

        # Try extracting role/company snippet cleanly
        if any(k in lower for k in ("application for", "interview", "storeperson", "technician", "engineer", "support")):
            app_rec = {
                "id": uuid.uuid4().hex[:8],
                "company": "Gmail Thread (Review)",
                "role": snippet[:70] + ("..." if len(snippet) > 70 else ""),
                "status": inferred_status,
                "highest_stage": inferred_status if inferred_status in STAGE_ORDER else "applied",
                "channel": "gmail-sync",
                "resume_variant": "unknown",
                "fit_score": None,
                "url": url,
                "notes": snippet[:180],
                "created_at": ts,
                "updated_at": ts,
                "history": [{"status": inferred_status, "at": ts, "note": "Imported by Gmail sync"}],
            }
            apps.append(app_rec)
            known_urls.add(url)
            new_items.append({"id": app_rec["id"], "role": app_rec["role"], "status": inferred_status})

    write_apps(apps)
    return {
        "ok": True,
        "threads_checked": len(threads),
        "added": len(new_items),
        "updated": len(updated_items),
        "new_items": new_items,
        "updated_items": updated_items,
        "synced_at": ts,
    }


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            html_bytes = (APP_DIR / "index.html").read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.end_headers()
            self.wfile.write(html_bytes)
            return

        if path == "/api/data":
            apps = read_apps()
            pdfs = sorted(p.name for p in PDF_DIR.glob("*.pdf")) if PDF_DIR.exists() else []
            self._send_json({
                "metrics": compute_metrics(apps),
                "quick_apply": get_quick_apply_cards(),
                "applications": list(reversed(apps)),
                "pdfs": pdfs,
            })
            return

        if path.startswith("/pdfs/"):
            fname = unquote(path[len("/pdfs/"):])
            if "/" in fname or "\\" in fname or ".." in fname:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            fpath = PDF_DIR / fname
            if not fpath.exists():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            data = fpath.read_bytes()
            ctype, _ = mimetypes.guess_type(str(fpath))
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype or "application/pdf")
            self.send_header("Content-Disposition", f'inline; filename="{fname}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/sync-gmail":
            result = sync_gmail()
            self._send_json(result, status=200 if result.get("ok") else 500)
            return

        if path == "/api/applications":
            body = self._read_json_body()
            ts = now_iso()
            status = body.get("status", "applied")
            rec = {
                "id": uuid.uuid4().hex[:8],
                "company": body.get("company", "").strip(),
                "role": body.get("role", "").strip(),
                "status": status,
                "highest_stage": status if status in STAGE_ORDER else "applied",
                "channel": body.get("channel", "direct"),
                "resume_variant": body.get("resume_variant", "tailored-pdf"),
                "fit_score": body.get("fit_score"),
                "url": body.get("url", ""),
                "notes": body.get("notes", ""),
                "created_at": ts,
                "updated_at": ts,
                "history": [{"status": status, "at": ts, "note": body.get("notes", "Logged from Command Center")}],
            }
            apps = read_apps()
            apps.append(rec)
            write_apps(apps)
            self._send_json({"ok": True, "application": rec}, status=201)
            return

        if path == "/api/applications/update":
            body = self._read_json_body()
            app_id = body.get("id")
            new_status = body.get("status")
            notes = body.get("notes")
            apps = read_apps()
            ts = now_iso()
            for a in apps:
                if a.get("id") == app_id:
                    if new_status:
                        a["status"] = new_status
                        if new_status in STAGE_ORDER:
                            if STAGE_ORDER[new_status] > STAGE_ORDER.get(a.get("highest_stage", "saved"), 0):
                                a["highest_stage"] = new_status
                    if notes is not None:
                        a["notes"] = notes
                    a["updated_at"] = ts
                    a.setdefault("history", []).append({"status": a["status"], "at": ts, "note": notes or "Updated in UI"})
                    write_apps(apps)
                    self._send_json({"ok": True, "application": a})
                    return
            self._send_json({"ok": False, "error": "Not found"}, status=404)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def log_message(self, format: str, *args: Any) -> None:
        return


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", 8765), Handler)
    print("Job Search Command Center running on http://0.0.0.0:8765", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
