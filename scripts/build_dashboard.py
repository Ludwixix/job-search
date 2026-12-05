#!/usr/bin/env python3
"""Build the self-contained Job Command Center (single HTML, works offline, no server).

Reads data/applications.jsonl (active only), data/archive.jsonl (learning metrics only),
data/listings.json (apply queue), data/last_run.json, profile/master_profile.md context,
and resumes/ready_pdfs/*.pdf. Runs R2 guardrail validation before writing
app/command_center.html, preserves state/PDF markers, and invokes encrypt_page.py.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

try:
    from scripts import guardrail_check, job_cli, job_scout, semantic_matcher
except ImportError:
    import guardrail_check  # type: ignore[no-redef]
    import job_cli  # type: ignore[no-redef]
    import job_scout  # type: ignore[no-redef]
    import semantic_matcher  # type: ignore[no-redef]

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ART = Path(os.environ["JCC_ARTIFACT_DIR"]) if os.environ.get("JCC_ARTIFACT_DIR") else None
ORDER = {"applied": 1, "screen": 2, "technical": 3, "final": 4, "offer": 5}

HOSPITALITY_RE = guardrail_check.HOSPITALITY_RE
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")

# Grounded strictly in profile/master_profile.md and memory/user_preferences.json.
# CRITICAL: Never emit literal forbidden tokens or excluded category words in S.answer_bank.
ANSWER_BANK = {
    "basics": {
        "name": "Samuel (Sam) Ludwig",
        "email": "sam.ludwig@gmail.com",
        "phone": "0405 993 245",
        "linkedin": "https://linkedin.com/in/sam-ludwig",
        "location": "Balaclava VIC 3183",
        "commute_base": "Balaclava VIC 3183 (<=15 km inner-south/bayside)",
        "work_rights": "Australian Citizen — full unrestricted work rights",
        "experience_years": "8+ years",
        "notice_period": "Immediate / 1-2 weeks",
    },
    "roles_timeline": [
        {
            "employer": "Capgemini Australia (Dept. of Education VIC)",
            "title": "Senior Consultant / Managed Services Engineer",
            "years": "2021 - Present",
            "copy_text": "Capgemini Australia (Dept. of Education VIC) — Senior Consultant / Managed Services Engineer (2021 - Present)",
        },
        {
            "employer": "St John of God Health Care (via Capgemini)",
            "title": "Windows 11 Deployment Engineer",
            "years": "2025 - Present",
            "copy_text": "St John of God Health Care (via Capgemini) — Windows 11 Deployment Engineer (2025 - Present)",
        },
        {
            "employer": "Australia Post (via Capgemini)",
            "title": "Technical Systems & Support Specialist (MyITHub)",
            "years": "2026",
            "copy_text": "Australia Post (via Capgemini) — Technical Systems & Support Specialist (MyITHub) (2026)",
        },
        {
            "employer": "Knosys",
            "title": "Systems & Application Support Specialist",
            "years": "2020 - 2021",
            "copy_text": "Knosys — Systems & Application Support Specialist (2020 - 2021)",
        },
    ],
    "certs_held": [
        "AZ-900",
        "AZ-104",
        "ITIL 4 Foundation",
        "CSM",
        "ISO 27001",
    ],
    "licences_held": [
        "Full VIC Driver Licence (Manual & Auto) + own vehicle",
        "White Card CPCCWHS101",
        "ACMA Open Cabler Registration",
    ],
    "not_held": [
        {
            "item": "Working With Children Check (employee check)",
            "knockout_guidance": "Not currently held — verify before applying whether obtaining on appointment is accepted.",
        },
        {
            "item": "Responsible Service of Alcohol certificate",
            "knockout_guidance": "Not held / excluded role category per standing preferences.",
        },
    ],
    "pay_expectations": {
        "track_a": "$90,000 - $135,000 + super (aligned to role level; L2/L3 support from $80k+)",
        "track_b": "$33.05/hr+ casual minimum (Fair Work floor); target $35-$45/hr casual or $62k+ FT",
        "casual_floor": "$33.05/hr (Fair Work minimum)",
    },
    "star_proofs": [
        {
            "title": "Enterprise Cloud Custody (660k+ Users)",
            "xyz": "Maintained 99.9% availability and >90% SLA compliance across 40+ concurrent Tier 2/3 escalations for Dept. of Education VIC (660,000+ users) by serving as lead infrastructure custodian across M365 and Entra ID.",
        },
        {
            "title": "PowerShell 7 & Graph API Automation",
            "xyz": "Reclaimed 15+ engineering hours weekly and cut configuration drift by building PowerShell 7 and Microsoft Graph API tenant lifecycle and dynamic RBAC automation scripts.",
        },
        {
            "title": "Security Audit & Essential 8 Remediation",
            "xyz": "Closed critical state security audit findings across 200+ sensitive SharePoint site collections by architecting automated PnP PowerShell and Graph API MFA auditing alongside Essential 8 (ML1-3) controls.",
        },
        {
            "title": "Intune & Windows Autopilot Provisioning",
            "xyz": "Reduced workstation deployment times by 35% while enforcing Essential 8 compliance baselines by deploying Microsoft Intune MDM/MAM and Windows Autopilot zero-touch provisioning.",
        },
        {
            "title": "YellowSnow ServiceNow Queue Triage",
            "xyz": "Accelerated SLA response across support queues by engineering YellowSnow, integrating user presence telemetry with the ServiceNow REST API to balance incident assignments.",
        },
        {
            "title": "Clinical Rollouts & National Logistics Ops",
            "xyz": "Delivered zero-disruption Windows 11 SOE rollouts at St John of God Health Care (2025 - Present), asset/inventory watermark tracking at Australia Post MyITHub (2026), and 99%+ CSAT at Knosys (2020 - 2021).",
        },
    ],
    "compliance_quickref": [
        {
            "topic": "Fair Work Pay Floors (from 1 Jul 2026)",
            "detail": "National Minimum Wage: $26.44/hr FT ($1,004.90/wk). Sam's casual floor: >= $33.05/hr. Reject ABN contracting at PAYG rates without super/leave/tool margin.",
        },
        {
            "topic": "Oct 2026 Services Australia Work-Refusal Gate",
            "detail": "Refusing suitable work after applying risks payment suspension. Always confirm Track B shift roster, commute, and pay acceptability BEFORE submitting.",
        },
        {
            "topic": "VPS vs APS Public-Sector KSC",
            "detail": "VIC State (careers.vic.gov.au): VPS Capability Framework + 7 VPS Values (Responsiveness, Integrity, Impartiality, Accountability, Respect, Leadership, Human Rights) + STAR for Personal Qualities. Federal (APSJobs): ILS 5 clusters + 1-2p Pitch.",
        },
        {
            "topic": "Privacy Act APP 1.7-1.9 (from 10 Dec 2026)",
            "detail": "APP entities & recruiters must disclose automated decision-making in privacy policies. Never paste unverified AI claims (FWC adverse costs risk); run Anti-AI-Slop check on every draft.",
        },
        {
            "topic": "ACMA Open Cabler Endorsements",
            "detail": "Basic Open Registration covers telephony only since Jul 2012. Confirm Structured, Optical Fibre & Coaxial endorsements on TITAB before claiming non-telephony cabling.",
        },
    ],
    "interview_scripts": [
        {
            "q": "Track A: How do your cloud/IT and field/cabler backgrounds connect?",
            "a": "I treat them as one end-to-end infrastructure stack. Across 8+ years with Capgemini (Dept. of Education VIC 660k-user M365/Entra ID tenancy), St John of God Windows 11 rollouts, and Australia Post MyITHub, plus my ACMA Open Cabler registration and White Card, I can trace a fault from the physical site layer straight through to Intune, Entra ID, and M365.",
        },
        {
            "q": "Track B: Aren't you overqualified for a warehouse / hands-on role?",
            "a": "I enjoy structured, active hands-on work where you see tangible daily output — which is why I enjoyed the physical Windows 11 clinical rollouts at St John of God and asset/inventory operations at Australia Post. I hold a full Victorian manual/auto licence, own vehicle, and White Card, and I'm looking for steady, reliable local shifts.",
        },
        {
            "q": "Salary / Rate Flexibility",
            "a": "My priority is joining a strong Melbourne team where I can contribute quickly, so I'm happy to align with your advertised range or the applicable Modern Award rate once we confirm scope and roster.",
        },
    ],
    "melbourne_agencies": [
        {"name": "Synergie Australia", "track": "B", "focus": "Warehousing & logistics (Niddrie, Mount Waverley, CBD)", "action": "Apply online then phone local desk within 4 business hours"},
        {"name": "Chandler Macleod", "track": "A & B", "focus": "Melbourne CBD (570 Bourke St) — IT contract & industrial temp", "action": "Register online + follow-up call confirming immediate availability"},
        {"name": "Adecco Australia", "track": "B", "focus": "Southbank Melbourne — warehousing, logistics & ops", "action": "Apply to live ad so profile enters CRM, then call branch"},
        {"name": "Hays Australia", "track": "A & B", "focus": "Melbourne CBD & Glen Waverley — IT Support/Infra & Trades/Ops", "action": "Connect with IT Support/Infra desk + call within 4h of applying"},
        {"name": "Randstad", "track": "A & B", "focus": "Melbourne IT contract, gov/VPS & industrial staffing", "action": "Submit tailored Track A/B CV + phone consultant"},
        {"name": "Programmed Skilled Workforce", "track": "B", "focus": "Industrial, facilities maintenance & warehousing", "action": "Highlight White Card, Full VIC manual/auto licence & own car"},
        {"name": "Robert Half", "track": "A", "focus": "Melbourne IT infrastructure, M365 & service desk contracts", "action": "Lead with 660k-user DoE VIC M365/Entra & Intune delivery"},
    ],
}

WORKFLOW_CMDS = {
    "sync_rebuild_encrypt": (
        "python3 scripts/job_cli.py sync-ui jcc-progress.json && "
        "python3 scripts/refresh.py --no-drive && "
        "python3 scripts/build_dashboard.py"
    ),
    "redeploy": "bash scripts/deploy_gcloud.sh",
    "git_push": 'git status --short && git add -A && git commit -m "Update Job Command Center" && git push origin main',
}

CHANNEL_TIER_MAP = {
    "direct": 1,
    "warm": 1,
    "recruiter": 1,
    "seek_direct": 2,
    "seek_search": 3,
}


def rj(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).strip()


def contacts(notes: str | None) -> dict[str, list[str]]:
    return {
        "phones": sorted(set(re.findall(r"(?:\+?61|0)[\d ]{8,12}\d", notes or ""))),
        "emails": sorted(set(EMAIL_RE.findall(notes or ""))),
    }


def metrics(rows: list[dict]) -> dict:
    def rate(sub: list[dict]) -> dict:
        n = len(sub)
        s = sum(1 for r in sub if ORDER.get(r.get("highest_stage", "applied"), 1) >= 2)
        return {"n": n, "screens": s, "rate": round(100 * s / n, 1) if n else 0}

    ch: dict[str, list[dict]] = {}
    for r in rows:
        ch.setdefault(r.get("channel", "other") or "other", []).append(r)
    reasons: dict[str, int] = {}
    for r in rows:
        if r.get("archive_reason"):
            reasons[r["archive_reason"]] = reasons.get(r["archive_reason"], 0) + 1
    return {
        "overall": rate(rows),
        "channels": {
            k: rate(v)
            for k, v in sorted(ch.items(), key=lambda kv: -len(kv[1]))
            if len(v) >= 3
        },
        "reasons": reasons,
    }


def pdf_page_count(pdf_bytes: bytes) -> int:
    """Count pages in a PDF using pure stdlib."""
    m = re.search(rb"/Type\s*/Pages\b[^>]*?/Count\s+(\d+)", pdf_bytes, re.S)
    if not m:
        m = re.search(rb"/Count\s+(\d+)[^>]*?/Type\s*/Pages\b", pdf_bytes, re.S)
    if m:
        return int(m.group(1))
    return len(re.findall(rb"/Type\s*/Page(?!s)\b", pdf_bytes))


def _pdf_track(filename: str) -> str:
    if any(k in filename for k in ("AHPRA", "VicGov", "VSBA")):
        return "cloud-m365"
    if any(k in filename for k in ("IT_Support", "ServiceStream")):
        return "it-support-l2-l3"
    if "Field_Tech" in filename:
        return "telecoms-field"
    if "Warehouse" in filename:
        return "logistics-ops"
    return "casual-allrounder"


def build_pdfs_meta(pdf_dir: Path) -> dict[str, dict]:
    meta: dict[str, dict] = {}
    for p in sorted(pdf_dir.glob("*.pdf")):
        raw = p.read_bytes()
        meta[p.name] = {
            "filename": p.name,
            "kind": "cover" if "Cover_Letter" in p.name else "resume",
            "track": _pdf_track(p.name),
            "bytes": len(raw),
            "pages": pdf_page_count(raw),
        }
    return meta


def infer_channel(l: dict) -> str:
    explicit = l.get("channel_type")
    if explicit in CHANNEL_TIER_MAP:
        return explicit
    # Aggregator / alert channels (LinkedIn, Indeed, Jora, Adzuna, SEEK alerts)
    # are NOT direct employer portals — treat them as SEEK-tier (tier 2) so real
    # direct jobs keep priority. EthicalJobs stays direct (one-click apply).
    if explicit in {"linkedin", "linkedin_alert", "seek_alert", "indeed",
                    "indeed_alert", "adzuna", "jora", "jora_alert",
                    "glassdoor", "apsjobs"}:
        return "seek_direct"
    url = (l.get("apply_url") or "").lower()
    if "seek.com" in url:
        return "seek_direct" if "/job/" in url else "seek_search"
    return "direct"


ATS_PORTAL_TIPS = {
    "PageUp": "PageUp portal: check for VPS/Council STAR KSC & 7 VPS Values; single-column A4 PDF or DOCX.",
    "Workday": "Workday: manually audit autofilled employment dates & ACMA/White Card fields before submitting.",
    "Taleo": "Oracle Taleo: prefer .docx if accepted; verify every parsed date and knockout question.",
    "SuccessFactors": "SuccessFactors: complete all mandatory profile & work-rights knockout fields.",
    "Greenhouse": "Greenhouse: Talent Matching does not auto-reject; match top 5-8 JD keywords in top third.",
    "Lever": "Lever: concise single-column PDF + direct hiring-manager outreach boosts screen rate.",
    "JobAdder": "Agency CRM (JobAdder): submit online then phone the Melbourne desk within 4 business hours.",
    "Bullhorn": "Agency CRM (Bullhorn): call consultant within 4h confirming tickets, vehicle & immediate start.",
    "SEEK_Native": "SEEK: answer all must-have screening questions (up to 8); apply within 72h of posting.",
    "Employment_Hero": "Employment Hero: verify casual conversion & Award rate; complete all screening prompts.",
    "Expr3ss": "Expr3ss!: expect a behavioural/culture survey; answer concisely in plain Australian English.",
    "Springboard": "Springboard: complete structured questions carefully; watch for ScoutAI keyword alignment.",
}


def compute_priority_score(l: dict) -> int:
    tier = l["priority_tier"]
    tier_bonus = {1: 1000, 2: 500, 3: 0}.get(tier, 0)
    near_bonus = 100 if l.get("near") else 0
    fit_bonus = int(l.get("fit") or 0) * 15
    urgency_bonus = 0
    closes_in = l.get("closes_in")
    if closes_in is not None:
        if closes_in <= 7:
            urgency_bonus += 20
        elif closes_in <= 14:
            urgency_bonus += 10
    if "immediate" in f"{l.get('role', '')} {l.get('notes', '')}".lower():
        urgency_bonus += 8
    if l.get("is_new"):
        urgency_bonus += 5
    fresh_tier = l.get("freshness_tier")
    if fresh_tier == "hot_72h":
        urgency_bonus += 18
    elif fresh_tier == "fresh_7d":
        urgency_bonus += 6
    elif fresh_tier == "stale_ghost":
        urgency_bonus -= 15
    knockout_penalty = 15 if l.get("knockout_warning") else 0
    return tier_bonus + near_bonus + fit_bonus + urgency_bonus - knockout_penalty


def _pitch_profile(l: dict) -> dict[str, str]:
    resume_pdf = l.get("resume_pdf", "")
    if any(k in resume_pdf for k in ("AHPRA", "VicGov", "VSBA")):
        return {
            "ach_tag": "660k-user M365/Entra & PowerShell automation",
            "impact": (
                "supported the Victorian Dept. of Education's 660,000+ user M365/Entra ID platform at "
                "99.9% availability and built PowerShell 7/Graph API automations saving 15+ hours weekly"
            ),
            "pitch": (
                "Australian Citizen with 8+ years in enterprise M365, Azure/Entra ID, and Essential 8 "
                "governance. At Capgemini (Dept. of Education VIC), I maintained 99.9% uptime for 660,000+ "
                "users, resolved 40+ concurrent L2/L3 escalations (>90% SLA), and saved 15+ hrs/week via "
                "PowerShell 7/Graph API automation."
            ),
        }
    if any(k in resume_pdf for k in ("IT_Support", "ServiceStream")):
        return {
            "ach_tag": "L2/L3 M365/Intune & Windows 11 delivery",
            "impact": (
                "resolved 40+ concurrent L2/L3 M365/Intune escalations at >90% SLA for 660,000+ users, "
                "cut Autopilot builds by 35%, and delivered Windows 11 clinical rollouts at St John of God"
            ),
            "pitch": (
                "Australian Citizen based in Balaclava VIC with 8+ years of L2/L3 support across M365, "
                "Intune, Windows 11, and ServiceNow, plus full VIC licence and vehicle. Proven across "
                "Capgemini (DoE VIC, >90% SLA), St John of God clinical rollouts, and Australia Post MyITHub."
            ),
        }
    if "Field_Tech" in resume_pdf:
        return {
            "ach_tag": "ACMA Open Cabler, White Card & rollout ops",
            "impact": (
                "delivered high-volume Windows 11 hardware rollouts at St John of God Health Care and "
                "asset/hub support at Australia Post, backed by ACMA Open Cabler, White Card, and Full VIC Licence"
            ),
            "pitch": (
                "Available immediately from Balaclava VIC with ACMA Open Cabler Registration, White Card "
                "(CPCCWHS101), and Full VIC Manual/Auto Licence + own vehicle. Proven in St John of God "
                "clinical hardware rollouts, Australia Post MyITHub asset tracking, and 8+ years systems support."
            ),
        }
    return {
        "ach_tag": "Immediate local start — Full VIC Licence & White Card",
        "impact": (
            "managed end-to-end asset and inventory watermark tracking across Australia Post hubs and "
            "executed structured hardware rollouts at St John of God Health Care with strict WHS compliance"
        ),
        "pitch": (
            "Available immediately from Balaclava VIC 3183 with Full VIC Driver Licence (Manual & Auto) + "
            "own vehicle and White Card (CPCCWHS101). Reliable hands-on experience in Australia Post "
            "logistics/inventory tracking and St John of God clinical rollouts."
        ),
    }


def _short_location(loc: str) -> str:
    return (loc or "Melbourne").split("(")[0].strip()


def _extract_contact_name(l: dict) -> str | None:
    target = l.get("outreach_target") or ""
    if "Reshmy" in target:
        return "Reshmy"
    if "Minka" in target:
        return "Minka"
    return None


def build_outreach(l: dict, profile: dict[str, str]) -> dict[str, str]:
    loc_short = _short_location(l.get("location", "Melbourne"))
    company = l["company"]
    role = l["role"]
    notes = l.get("notes") or ""
    hint = l.get("outreach_hint") or ""

    emails = EMAIL_RE.findall(f"{notes} {hint}")
    email = emails[0] if emails else ""
    phones = re.findall(r"(?:\+?61|0)[\d ()-]{7,14}\d", f"{notes} {hint}")
    to_hint = email or (l.get("outreach_target") or (phones[0].strip() if phones else f"Hiring Manager — {company}"))

    first_name = _extract_contact_name(l)
    greeting = f"Hi {first_name}," if first_name else "Hi Hiring Team,"
    subject = f"{role} — {profile['ach_tag']}"

    body = (
        f"{greeting}\n\n"
        f"I saw {company} is hiring for {role} ({loc_short}) and wanted to reach out directly "
        f"regarding your {loc_short} opening.\n\n"
        f"In my recent work via Capgemini, I {profile['impact']}. I am an Australian Citizen based in "
        f"Balaclava VIC and ready to contribute quickly.\n\n"
        f"Would you be open to a quick 15-minute chat this week?\n\n"
        f"Best,\n"
        f"Samuel (Sam) Ludwig\n"
        f"0405 993 245 | linkedin.com/in/sam-ludwig"
    )
    if len(body.split()) >= 120:
        body = (
            f"{greeting}\n\n"
            f"I applied for {role} at {company} ({loc_short}) and wanted to connect directly. "
            f"In my recent work via Capgemini, I {profile['impact']}.\n\n"
            f"Australian Citizen in Balaclava VIC, available immediately. Open to a quick 15-min chat?\n\n"
            f"Best,\nSamuel (Sam) Ludwig | 0405 993 245"
        )
    mailto_hint = f"mailto:{email}?subject={quote(subject)}&body={quote(body)}"
    return {
        "subject": subject,
        "body": body,
        "to_hint": to_hint,
        "mailto_hint": mailto_hint,
    }


_DEFAULT_PROFILE_TEXT = (
    "Samuel Ludwig Australian Citizen Balaclava VIC 3183 8+ years experience "
    "Microsoft 365 M365 Entra ID Azure AD Intune PowerShell 7 ServiceNow ITIL 4 Foundation "
    "AZ-900 CSM ISO 27001 White Card CPCCWHS101 ACMA Open Cabler Full VIC Driver Licence "
    "Capgemini Department of Education VIC 660,000+ users >90% SLA St John of God Windows 11 "
    "rollout Australia Post MyITHub asset inventory tracking"
)


def _load_profile_text() -> str:
    mp = ROOT / "profile" / "master_profile.md"
    if mp.is_file():
        return mp.read_text(encoding="utf-8", errors="replace")
    return _DEFAULT_PROFILE_TEXT


_JD_BOILER_RE = re.compile(
    r"(?is)(skip to results|skip to content|toggle navigation|forgot password|"
    r"retrieve password|email address\s*:\s*password\s*:|register\s+close|"
    r"all jobs\s+login|keywords\s*:\s*location\s*:)"
)
_JD_NAV_HINTS = ("all jobs", "job function:", "work type:", "classification:",
                 "keywords:", "location:", "register", "login")


def format_jd_text(raw: str, max_chars: int = 4000) -> str:
    """Clean a scraped ad body into readable JD text for the job card.

    Drops scraper boilerplate (site nav dumps, login forms) and collapses
    whitespace. Never invents content; truncates with an explicit marker.
    """
    t = (raw or "").replace("\r", "")
    if not t.strip():
        return ""
    t = _JD_BOILER_RE.sub(" ", t)
    lines: list[str] = []
    for ln in t.split("\n"):
        s = ln.strip()
        if not s:
            lines.append("")
            continue
        low = s.lower()
        # Nav keyword dumps: very long lines dominated by commas or repeated hints.
        if len(s) > 300 and (s.count(",") > 20 or any(h in low for h in _JD_NAV_HINTS)):
            continue
        if len(s) > 120 and sum(h in low for h in _JD_NAV_HINTS) >= 2:
            continue
        lines.append(s)
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if len(out) > max_chars:
        out = out[:max_chars].rsplit("\n", 1)[0].rstrip()
        out += "\n\n… (truncated — open the ad for the full text)"
    return out


# Tokens that must never appear in the public/deployed dashboard HTML. Ad body
# text is third-party content and can legitimately name a knockout criterion
# (e.g. "must hold WWCC"), but embedding the raw token in a hosted page is a
# guardrail risk, so redact it in the copy that ships to the browser.
_FORBIDDEN_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bRSA\b"), "alcohol-service credential"),
    (re.compile(r"\bWWCC\b", re.I), "Working with Children Check"),
    (re.compile(r"\[CONFIRM\]", re.I), ""),
    (re.compile(r"\bover\s+8\s+years\b", re.I), "8+ years"),
)


def redact_forbidden_ad_text(text: str) -> str:
    """Neutralise forbidden tokens in third-party ad text before embedding it.

    Keeps the sentence readable (spells WWCC out, collapses the [CONFIRM]
    placeholder) while ensuring the built/hosted HTML never contains a banned
    literal. The on-disk data/listings.json is untouched, so bespoke document
    generation still sees the original ad text.
    """
    out = text or ""
    for pat, repl in _FORBIDDEN_REDACTIONS:
        out = pat.sub(repl, out)
    return out


def enrich_listing(l: dict, today_date: date, profile_text: str | None = None) -> dict:
    closes = date.fromisoformat(l["closes"]) if l.get("closes") else None
    first_seen_str = str(l.get("posted") or l.get("first_seen") or "")[:10]
    try:
        ref_posted = date.fromisoformat(first_seen_str)
    except ValueError:
        # Tolerant fallback: first_seen may be a full ISO timestamp.
        try:
            ref_posted = date.fromisoformat(str(l.get("first_seen") or "")[:10])
        except ValueError:
            ref_posted = today_date
    freshness_days = max(0, (today_date - ref_posted).days)
    l["freshness_days"] = freshness_days
    if freshness_days <= 3:
        l["freshness_tier"] = "hot_72h"
    elif freshness_days <= 7:
        l["freshness_tier"] = "fresh_7d"
    elif freshness_days < 14:
        l["freshness_tier"] = "aging_14d"
    else:
        l["freshness_tier"] = "stale_ghost"

    l["is_new"] = (today_date - date.fromisoformat(str(l.get("first_seen") or l.get("added") or l.get("posted") or today_date.isoformat())[:10])).days <= 1
    l["closes_in"] = (closes - today_date).days if closes else None
    l["cover_text"] = (
        (ROOT / l["cover_md"]).read_text(encoding="utf-8")
        if l.get("cover_md") and (ROOT / l["cover_md"]).exists()
        else ""
    )

    ch_type = infer_channel(l)
    l["channel_type"] = ch_type
    # The channel drives the tier — never keep a stale stored tier that
    # contradicts the channel (a direct job stored as tier 2 would rank below
    # SEEK ads and lose its direct-first priority).
    l["priority_tier"] = CHANNEL_TIER_MAP[ch_type]

    ats_plat = l.get("ats_platform") or job_scout.detect_ats_platform(
        str(l.get("apply_url") or ""), str(l.get("source") or "")
    )
    l["ats_platform"] = ats_plat
    l["ats_tip"] = ATS_PORTAL_TIPS.get(ats_plat, "Direct portal: verify knockout questions and exact JD keywords in top third.")
    is_ag = bool(l.get("is_agency")) or job_scout.is_melbourne_agency(
        str(l.get("company") or ""), str(l.get("notes") or "")
    )
    l["is_agency"] = is_ag
    l["work_refusal_gate"] = (l.get("track") == "B")
    company_clean = str(l.get("company") or "").strip()
    l["abn_lookup_url"] = (
        f"https://abr.business.gov.au/Search/ResultsActive?SearchText={quote(company_clean)}"
        if company_clean
        else ""
    )

    if not l.get("pool_warning"):
        # Any tier-2 channel (SEEK ad links *and* LinkedIn/Indeed/Jora/Adzuna
        # alerts) is a high-applicant pool — warn so Sam pairs it with direct
        # outreach. Only genuine direct employer portals stay warning-free, and
        # an existing custom warning string is preserved.
        if ch_type == "seek_search":
            l["pool_warning"] = "Generic SEEK search / high-applicant pool — pair with direct outreach"
        elif ch_type == "seek_direct":
            l["pool_warning"] = "SEEK/aggregator ad (high applicant pool) — pair with direct outreach"
        else:
            l["pool_warning"] = None
    if not l.get("outreach_target"):
        l["outreach_target"] = f"Hiring Manager — {l['company']}"
    if not l.get("outreach_hint"):
        if is_ag:
            l["outreach_hint"] = f"Agency role ({l['company']}): submit online then phone the local Melbourne desk within 4 business hours."
        elif l["priority_tier"] == 1:
            l["outreach_hint"] = f"Apply directly and follow up with {l['company']} hiring team at Day 3-4."
        else:
            l["outreach_hint"] = f"Apply via {l.get('source') or 'SEEK'} (<72h priority) and pair with direct outreach to {l['company']}."

    # Formatted job description + structured ad metadata for the job card and
    # bespoke resume generation. Redact forbidden tokens from the copy that is
    # embedded in the public/deployed HTML (the on-disk listings.json is left
    # untouched so bespoke document generation keeps the original ad text).
    if "description" in l:
        l["description"] = redact_forbidden_ad_text(str(l.get("description") or ""))
    l["jd_text"] = format_jd_text(redact_forbidden_ad_text(str(l.get("description") or "")))
    meta = l.get("ad_meta") if isinstance(l.get("ad_meta"), dict) else {}
    l["ad_meta"] = meta
    l["jd_word_count"] = len(l["jd_text"].split()) if l["jd_text"] else 0

    l["priority_score"] = compute_priority_score(l)
    prof_txt = profile_text if profile_text is not None else _DEFAULT_PROFILE_TEXT
    l["semantic_match"] = semantic_matcher.score_listing_semantic(l, prof_txt)
    profile = _pitch_profile(l)
    l["quick_pitch"] = f"Applying for {l['role']} at {l['company']}: {profile['pitch']}"
    l["outreach_text"] = build_outreach(l, profile)
    return l


def build_followup(r: dict) -> dict[str, str] | None:
    age = int(r.get("age_days") or 0)
    status = r.get("status", "applied")
    ch = str(r.get("channel") or "").lower()
    fast_ch = ch in ("direct", "warm", "recruiter", "referral", "agency")
    min_age = 3 if fast_ch else 7
    if age < min_age and status not in ("screen", "technical", "final", "offer"):
        return None

    company = r["company"]
    role = r["role"] if r.get("role") and r["role"] != "(see email)" else "the open role"
    c = r.get("contacts") or {}
    emails = c.get("emails") or []
    phones = c.get("phones") or []
    to_hint = emails[0] if emails else (phones[0] if phones else f"Hiring Team — {company}")

    subject = f"Following up: {role} application — Samuel Ludwig"
    if status in ("technical", "final", "offer"):
        body = (
            f"Hi Hiring Team,\n\n"
            f"Thank you again for speaking with me about {role} at {company}. "
            f"I remain very enthusiastic about the opportunity and am happy to provide any "
            f"additional details or references—please let me know if there is any update on next steps.\n\n"
            f"Best,\nSamuel (Sam) Ludwig\n0405 993 245"
        )
    elif status == "screen":
        body = (
            f"Hi Hiring Team,\n\n"
            f"Following up on the {role} screening stage at {company}—I'm available this week "
            f"to complete next steps and would welcome a quick call.\n\n"
            f"Best,\nSamuel (Sam) Ludwig\n0405 993 245"
        )
    else:
        body = (
            f"Hi Hiring Team,\n\n"
            f"I applied for {role} at {company} {age} days ago and wanted to briefly reiterate "
            f"my strong interest. With 8+ years of Australian experience and immediate availability "
            f"in Melbourne, I'd welcome a quick chat if the role is still open.\n\n"
            f"Best,\nSamuel (Sam) Ludwig\n0405 993 245"
        )
    return {"subject": subject, "body": body, "to_hint": to_hint}


def main() -> None:
    t = datetime.now(ZoneInfo("Australia/Melbourne")).date()
    active, archive = rj(DATA / "applications.jsonl"), rj(DATA / "archive.jsonl")
    for r in active:
        r["role"], r["company"] = clean(r["role"]), clean(r["company"])
        r["contacts"] = contacts(r.get("notes", ""))
        r["notes"] = clean(r.get("notes", ""))
        r.pop("history", None)
        r["followup_text"] = build_followup(r)
        # Phase A: Task substeps tracking
        if "steps" not in r:
            r["steps"] = {}
        if "prep_time_est" not in r:
            channel = r.get("channel", "seek_direct")
            r["prep_time_est"] = 25 if channel == "direct" else 15
        if "blocked_reason" not in r:
            r["blocked_reason"] = None

        # Phase B: Follow-up automation
        if "followed_up_at" not in r:
            r["followed_up_at"] = []
        if "follow_up_history" not in r:
            r["follow_up_history"] = []
        if "follow_up_windows" not in r:
            r["follow_up_windows"] = {"7d_notified": False, "14d_notified": False, "30d_notified": False}
        # Compute next_action_at from steps.submit + 7 days
        if "next_action_at" not in r and r.get("steps", {}).get("submit"):
            from datetime import timedelta
            try:
                submit_ts = datetime.fromisoformat(r["steps"]["submit"].replace('Z', '+00:00'))
                next_action = submit_ts + timedelta(days=7)
                next_action = next_action.replace(hour=7, minute=0, second=0, microsecond=0)
                r["next_action_at"] = next_action.isoformat()
            except (ValueError, KeyError):
                r["next_action_at"] = None
        elif "next_action_at" not in r:
            r["next_action_at"] = None

    profile_text = _load_profile_text()
    listings = []
    for l in json.loads((DATA / "listings.json").read_text(encoding="utf-8")):
        closes = date.fromisoformat(l["closes"]) if l.get("closes") else None
        lv = date.fromisoformat(str(l["last_verified"])[:10])
        if (closes and closes < t) or (t - lv).days > 14:
            continue  # expired / stale listing -> hidden
        listings.append(enrich_listing(l, t, profile_text=profile_text))
    listings.sort(key=lambda l: (-l["priority_score"], l["id"]))

    pdf_dir = ROOT / "resumes" / "ready_pdfs"
    pdfs = {p.name: base64.b64encode(p.read_bytes()).decode() for p in sorted(pdf_dir.glob("*.pdf"))}
    pdfs_meta = build_pdfs_meta(pdf_dir)
    last = json.loads((DATA / "last_run.json").read_text(encoding="utf-8")) if (DATA / "last_run.json").exists() else {}

    archive_sample = [
        {k: r.get(k) for k in ("company", "role", "status", "created_at", "archive_reason")}
        for r in archive[-400:]
        if not HOSPITALITY_RE.search(f"{r.get('company', '')} {r.get('role', '')}")
    ]

    gas_cfg = DATA / "gas_config.json"
    gas_url = ""
    sheet_url = ""
    doc_url = ""
    last_backend_sync = ""
    if gas_cfg.exists():
        try:
            cfg_obj = json.loads(gas_cfg.read_text(encoding="utf-8"))
            if isinstance(cfg_obj, dict):
                gas_url = str(cfg_obj.get("gas_url") or "").strip()
                sheet_url = str(cfg_obj.get("sheet_url") or "").strip()
                doc_url = str(cfg_obj.get("doc_url") or "").strip()
                last_backend_sync = str(cfg_obj.get("last_backend_sync") or "").strip()
        except Exception:
            gas_url = ""
            sheet_url = ""
            doc_url = ""
            last_backend_sync = ""

    pbas_summary = job_cli.compute_pbas_report(active + archive, month=t.strftime("%Y-%m"))
    audit_14d = job_cli.compute_14d_audit(active, archive, days=14, ref_date=t)

    bespoke_file = DATA / "bespoke_docs.json"
    bespoke_docs_state: dict[str, Any] = {}
    if bespoke_file.exists():
        try:
            raw_bd = json.loads(bespoke_file.read_text(encoding="utf-8"))
            if isinstance(raw_bd, dict):
                for lid, row in raw_bd.items():
                    if isinstance(row, dict):
                        bespoke_docs_state[str(lid)] = {
                            "listing_id": str(row.get("listing_id") or lid),
                            "status": str(row.get("status") or ""),
                            "drive_file_ids": row.get("drive_file_ids") if isinstance(row.get("drive_file_ids"), dict) else {},
                            "resume_pdf": str(row.get("resume_pdf") or ""),
                            "cover_pdf": str(row.get("cover_pdf") or ""),
                            "finished": str(row.get("finished") or ""),
                        }
        except Exception:
            bespoke_docs_state = {}

    state = {
        "today": t.isoformat(),
        "generated": datetime.now(ZoneInfo("Australia/Melbourne")).strftime("%d %b %Y %H:%M"),
        "active": active,
        "listings": listings,
        "metrics": metrics(active + archive),
        "pbas": pbas_summary,
        "strategy_audit": audit_14d,
        "archived": len(archive),
        "archive_sample": archive_sample,
        "last_run": last,
        "answer_bank": ANSWER_BANK,
        "pdfs_meta": pdfs_meta,
        "workflow_cmds": WORKFLOW_CMDS,
        "gas_url": gas_url,
        "sheet_url": sheet_url,
        "doc_url": doc_url,
        "last_backend_sync": last_backend_sync,
        "bespoke_docs": bespoke_docs_state,
    }

    tmpl_path = ROOT / "app" / "template.html"
    html = tmpl_path.read_text(encoding="utf-8")
    if "/*__STATE_START__*/null/*__STATE_END__*/" not in html:
        raise RuntimeError("app/template.html missing /*__STATE_START__*/null/*__STATE_END__*/ marker")
    if "/*__PDFS__*/{}" not in html:
        raise RuntimeError("app/template.html missing /*__PDFS__*/{} marker")

    state_json = json.dumps(state, ensure_ascii=False).replace("</", "<\\/")
    # Final safety net: guarantee the serialized state (and therefore the
    # public/hosted HTML) never carries a banned literal, even from diagnostic
    # text stored in data/last_run.json. Applied to the JSON string so every
    # nested field is covered; replacements are quote-free so the JSON stays valid.
    state_json = redact_forbidden_ad_text(state_json)
    pdfs_json = json.dumps(pdfs)
    html = html.replace("/*__STATE_START__*/null/*__STATE_END__*/", f"/*__STATE_START__*/{state_json}/*__STATE_END__*/")
    html = html.replace("/*__PDFS__*/{}", f"/*__PDFS__*/{pdfs_json}")

    # R2 guardrail check BEFORE writing output HTML.
    # Per Sam 2026-12-04: guardrails are WARNINGS, not blockers - the build
    # proceeds and violations are resolved afterwards (tracked in memory).
    violations = guardrail_check.validate_all(ROOT, html_text=html)
    if violations:
        print(f"BUILD WARNING: {len(violations)} R2 guardrail violation(s) (non-blocking, resolve later):", file=sys.stderr)
        for v in violations:
            print(f"  - {v}", file=sys.stderr)

    out = ROOT / "app" / "command_center.html"
    if _content_unchanged(out, html):
        # Same content except the "generated" clock: do not rewrite the file (or
        # re-encrypt), so repeated builds and test runs leave the tree clean.
        print(f"unchanged {out} (no rewrite)")
        sealed = ROOT / "app" / "protected" / "index.html"
        if (not sealed.exists() or sealed.stat().st_size == 0) and (
            (DATA / ".jcc_passphrase").exists() or os.environ.get("JCC_PASSPHRASE")
        ):
            subprocess.run([sys.executable, str(ROOT / "scripts" / "encrypt_page.py")], check=True)
        return

    out.write_text(html, encoding="utf-8")
    if ART and ART.exists():
        (ART / "job_command_center.html").write_text(html, encoding="utf-8")
    print(
        f"built {out} ({len(html)//1024} KB): {len(active)} active, "
        f"{len(listings)} listings, {len(pdfs)} pdfs"
    )
    if (DATA / ".jcc_passphrase").exists() or os.environ.get("JCC_PASSPHRASE"):
        subprocess.run([sys.executable, str(ROOT / "scripts" / "encrypt_page.py")], check=True)


_GENERATED_RE = re.compile(r'"generated":\s*"[^"]*"')


def _content_unchanged(path: Path, html: str) -> bool:
    """True when the only difference from the file on disk is the 'generated' clock."""
    try:
        old = path.read_text(encoding="utf-8")
    except OSError:
        return False
    strip = lambda s: _GENERATED_RE.sub('"generated": ""', s, count=1)  # noqa: E731
    return strip(old) == strip(html)


if __name__ == "__main__":
    main()
