#!/usr/bin/env python3
"""Read-only Gmail scanner: returns (date, from, subject, kind) for recent job emails.

Uses `gmail readonly read "<query>" --max N`, parses only the Date/From/Subject headers
(never the HTML body), and uses Gmail search operators for filtering (no grep/awk).
"""
from __future__ import annotations
import os, re, subprocess, html
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

DAYS = 30
BASE = f"newer_than:{DAYS}d -category:promotions -category:social -category:forums"
QUERIES = {
    "rejected": BASE + ' (unfortunately OR "not be progressing" OR unsuccessful OR "other candidates" OR "not been successful" OR "position has been filled") subject:(application OR role OR position OR update OR outcome)',
    "interview": BASE + ' subject:(interview OR "phone screen" OR screening OR assessment OR "references" OR "invitation:")',
    "action_required": BASE + ' subject:("action required" OR "verify key information" OR "complete your application" OR "next step" OR "reschedule")',
    "viewed": BASE + ' from:seek ("viewed your application" OR subject:"viewed your application")',
    "applied": BASE + ' subject:("thank you for applying" OR "thanks for applying" OR "application received" OR "your job application" OR "recent job application" OR "Indeed Application" OR "thank you for your application" OR "received your application" OR "application submitted")',
    "closed": BASE + ' from:seek subject:("has closed")',
}
NOISE = re.compile(r"(black friday|coupon|% off|newsletter|webinar|invoice|receipt|job alert|new jobs posted|strong applicant|verify your (email|account)|recommended|digest|unsubscribe|\bsale\b|subscription|new activity|payment|donor|aliexpress|top tips|sapia)", re.I)
JOBISH = re.compile(r"(appl|interview|screen|assess|candidate|position|role|recruit|reference|closed|viewed|verify key)", re.I)


def resolve_gmail() -> str:
    """Locate the `gmail` CLI: env override -> Antigravity plugin path -> PATH.

    The CLI is not always on PATH (it lives under ~/.gemini/antigravity/bin),
    so a bare "gmail" invocation can fail silently. Resolve it once here.
    """
    env = os.environ.get("GCLI_BIN", "").strip()
    if env and Path(env).exists():
        return env
    p = Path.home() / ".gemini" / "antigravity" / "bin" / "gmail"
    if p.exists():
        return str(p)
    return "gmail"


def run(query: str, n: int = 40) -> str:
    p = subprocess.run([resolve_gmail(), "readonly", "read", query, "--max", str(n)],
                       capture_output=True, text=True, timeout=120)
    return p.stdout


def parse(out: str, kind: str):
    items = []
    for block in re.split(r"\n--- Message \d+ ---\n", "\n" + out):
        m = re.search(r"^Date: (.+)$", block, re.M)
        f = re.search(r"^From: (.+)$", block, re.M)
        s = re.search(r"^Subject: (.+)$", block, re.M)
        if not (m and f and s):
            continue
        try:
            dt = parsedate_to_datetime(m.group(1).strip())
        except Exception:
            continue
        subj = html.unescape(re.sub(r"<[^>]+>", "", s.group(1))).strip()
        frm = html.unescape(f.group(1)).strip()
        if NOISE.search(subj) or NOISE.search(frm) or not JOBISH.search(subj):
            continue
        name = re.sub(r"\s*<.*?>", "", frm).strip(' "')
        items.append({"date": dt.date().isoformat(), "from": name, "email": (re.search(r"<(.+?)>", frm) or [None, ""])[1],
                      "subject": subj, "kind": kind})
    return items


def extract(subject: str, sender: str):
    """Best-effort (role, company) from subject/sender."""
    m = re.match(r"Hi \w+, the (?P<role>.+?) job with (?P<co>.+?) has closed", subject)
    if m:
        return m["role"], m["co"]
    m = re.match(r"(?:Re: )?(?P<co>\w+) Recruitment Update", subject)
    if m:
        return "(see email)", m["co"]
    m = re.match(r"Indeed Application: (?P<role>.+)", subject)
    if m:
        return m["role"], "(Indeed)"
    pats = [
        r"application (?:for|to) (?P<role>.+?) (?:at|with|-) (?P<co>[A-Z][\w&.' ,-]+?)$",
        r"applying for (?P<role>.+?) (?:at|with) (?P<co>.+)$",
        r"job application for (?P<role>.+?) (?:at|with) (?P<co>.+)$",
        r"(?:thanks|thank you) for applying (?:to|at) (?P<co>.+?)(?: - (?P<role>.+))?$",
        r"your application (?:to|with|at) (?P<co>.+?)(?: [-–] (?P<role>.+))?$",
    ]
    for p in pats:
        m = re.search(p, subject, re.I)
        if m:
            d = m.groupdict()
            co = (d.get("co") or sender).strip(" -")
            return (d.get("role") or "(see email)").strip(" -"), (co.split("@")[1].split(".")[0].title() if "@" in co else co)
    co = sender.split("@")[1].split(".")[0].title() if "@" in sender else sender
    return "(see email)", co


def scan():
    seen, out = set(), []
    for kind, q in QUERIES.items():
        for it in parse(run(q), kind):
            k = (it["subject"].lower(), it["date"])
            if k in seen:
                continue
            seen.add(k)
            it["role"], it["company"] = extract(it["subject"], it["from"])
            out.append(it)
    return out


if __name__ == "__main__":
    for i in scan():
        print(i["date"], i["kind"], "|", i["company"], "|", i["role"], "|", i["subject"][:70])
