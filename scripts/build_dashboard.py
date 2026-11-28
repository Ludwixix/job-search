#!/usr/bin/env python3
"""Build the self-contained Job Command Center (single HTML, works offline, no server).

Reads data/applications.jsonl (active only), data/archive.jsonl (learning metrics only),
data/listings.json (apply queue), data/last_run.json and resumes/ready_pdfs/*.pdf.
Writes app/command_center.html and (if present) the conversation artifact copy.
"""
from __future__ import annotations
import base64, json, os, re
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ART = Path(os.environ["JCC_ARTIFACT_DIR"]) if os.environ.get("JCC_ARTIFACT_DIR") else None
ORDER = {"applied": 1, "screen": 2, "technical": 3, "final": 4, "offer": 5}


def rj(p):
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []


def clean(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).strip()


def contacts(notes):
    return {"phones": sorted(set(re.findall(r"(?:\+?61|0)[\d ]{8,12}\d", notes or ""))),
            "emails": sorted(set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", notes or "")))}


def metrics(rows):
    def rate(sub):
        n = len(sub); s = sum(1 for r in sub if ORDER.get(r.get("highest_stage", "applied"), 1) >= 2)
        return {"n": n, "screens": s, "rate": round(100 * s / n, 1) if n else 0}
    ch = {}
    for r in rows:
        ch.setdefault(r.get("channel", "other") or "other", []).append(r)
    reasons = {}
    for r in rows:
        if r.get("archive_reason"):
            reasons[r["archive_reason"]] = reasons.get(r["archive_reason"], 0) + 1
    return {"overall": rate(rows), "channels": {k: rate(v) for k, v in sorted(ch.items(), key=lambda kv: -len(kv[1])) if len(v) >= 3},
            "reasons": reasons}


def main():
    t = datetime.now(ZoneInfo("Australia/Melbourne")).date()
    active, archive = rj(DATA / "applications.jsonl"), rj(DATA / "archive.jsonl")
    for r in active:
        r["role"], r["company"] = clean(r["role"]), clean(r["company"])
        r["contacts"] = contacts(r.get("notes", ""))
        r["notes"] = clean(r.get("notes", ""))
        r.pop("history", None)
    listings = []
    for l in json.loads((DATA / "listings.json").read_text()):
        closes = date.fromisoformat(l["closes"]) if l.get("closes") else None
        lv = date.fromisoformat(l["last_verified"])
        if (closes and closes < t) or (t - lv).days > 14:
            continue  # expired / stale listing -> hidden
        l["is_new"] = (t - date.fromisoformat(l["first_seen"])).days <= 1
        l["closes_in"] = (closes - t).days if closes else None
        l["cover_text"] = (ROOT / l["cover_md"]).read_text() if l.get("cover_md") and (ROOT / l["cover_md"]).exists() else ""
        listings.append(l)
    pdfs = {p.name: base64.b64encode(p.read_bytes()).decode() for p in sorted((ROOT / "resumes" / "ready_pdfs").glob("*.pdf"))}
    last = json.loads((DATA / "last_run.json").read_text()) if (DATA / "last_run.json").exists() else {}
    state = {"today": t.isoformat(), "generated": datetime.now(ZoneInfo("Australia/Melbourne")).strftime("%d %b %Y %H:%M"),
             "active": active, "listings": listings, "metrics": metrics(active + archive), "archived": len(archive),
             "archive_sample": [{k: r.get(k) for k in ("company", "role", "status", "created_at", "archive_reason")} for r in archive[-400:]],
             "last_run": last}
    html = (ROOT / "app" / "template.html").read_text()
    state_json = json.dumps(state, ensure_ascii=False).replace("</", "<\\/")
    html = html.replace("/*__STATE_START__*/null/*__STATE_END__*/", f"/*__STATE_START__*/{state_json}/*__STATE_END__*/")
    html = html.replace("/*__PDFS__*/{}", json.dumps(pdfs))
    out = ROOT / "app" / "command_center.html"
    out.write_text(html)
    if ART and ART.exists():
        (ART / "job_command_center.html").write_text(html)
    print(f"built {out} ({len(html)//1024} KB): {len(active)} active, {len(listings)} listings, {len(pdfs)} pdfs")
    if (DATA / ".jcc_passphrase").exists() or os.environ.get("JCC_PASSPHRASE"):
        import subprocess, sys
        subprocess.run([sys.executable, str(ROOT / "scripts" / "encrypt_page.py")], check=True)


if __name__ == "__main__":
    main()

