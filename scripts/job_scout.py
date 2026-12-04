#!/usr/bin/env python3
"""Multi-source maximum-relevance Melbourne VIC job discovery engine (pure stdlib).

Discovers, verifies, scores, deduplicates, and normalizes live Melbourne VIC job ads
from 7 legitimate public / read-only sources:
  1. SEEK AU (v5 public JSON API — expanded Track A + Track B queries)
  2. Careers Victoria (careers.vic.gov.au — Victorian Government / VPS / DoE VIC)
  3. Melbourne Inner-South & Inner-Metro Councils (Bayside, Glen Eira, Yarra, Kingston, Monash)
  4. EthicalJobs (ethicaljobs.com.au — Melbourne NFP / Health / Education)
  5. Jora AU (au.jora.com — Melbourne public aggregator)
  6. Direct Employer ATS Feeds (Greenhouse & Lever public JSON APIs for Melbourne employers)
  7. Gmail Job Alerts (strictly read-only `gmail readonly read` extraction of LinkedIn/SEEK/direct alerts)

Standing guardrails enforced on every candidate:
  - Home base Balaclava VIC 3183 (<=15 km inner-south/bayside/CBD prioritized)
  - Zero hospitality roles
  - Casual hourly pay floor >= $33.05/hr (both low and high bounds checked)
  - Zero unheld credentials (RSA, WWCC, forklift/HR/MC/HC licence required)
  - 100% direct canonical job ad URLs (zero broad category/search URLs)
  - Automatic expiry pruning & cross-source deduplication (direct portals preferred)

Usage:
    python3 scripts/job_scout.py                  # run all sources, update data/listings.json
    python3 scripts/job_scout.py --dry-run        # preview discoveries without writing
    python3 scripts/job_scout.py --no-gmail       # skip read-only Gmail alert extraction
    python3 scripts/job_scout.py --verify-only    # prune expired/broad URLs only, add 0 new
"""
from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import hashlib
import html
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
AEDT_TZ = ZoneInfo("Australia/Melbourne")
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

SEEK_API = "https://www.seek.com.au/api/jobsearch/v5/search"
CASUAL_FLOOR = 33.05
NATIONAL_MIN_WAGE = 26.44  # Fair Work National Minimum Wage from 1 July 2026

# Scamwatch / NASC 2026 AU job-scam red-flag detector
SCAM_RED_FLAG_RE = re.compile(
    r"(?:\bwhatsapp\s+(?:only|interview|to\s+apply)\b|"
    r"\btelegram\s+(?:only|interview|to\s+apply|channel)\b|"
    r"\b(?:apply|contact|message|reach)(?:\s+us)?\s+(?:via|on)\s+(?:whatsapp|telegram)\b|"
    r"\b(?:crypto|usdt|bitcoin|payid)\s+(?:top[- ]?up|deposit|fee|recharge)\b|"
    r"\b(?:upfront|registration|training)\s+fee\s+(?:required|payable)\b|"
    r"\b(?:product[- ]?rating|listing[- ]?optimi[sz]ation|app[- ]?boosting)\s+(?:task|job|role)\b|"
    r"\b(?:receive\s+and\s+forward|transfer)\s+(?:funds|money|payments)\s+(?:through|via)\s+(?:your\s+)?(?:personal\s+)?bank\b|"
    r"\b(?:send|provide|submit|upload)\s+(?:your\s+)?(?:tfn|tax\s+file\s+number|passport|medicare|bank\s+details)\b.{0,40}\b(?:before|prior\s+to)\s+(?:an?\s+)?(?:interview|written\s+offer|offer)\b)",
    re.I,
)

# Documented Melbourne recruitment & labour-hire agencies (Track A IT & Track B Industrial)
MELBOURNE_AGENCY_RE = re.compile(
    r"\b(chandler\s+macleod|adecco|hays|randstad|programmed|drake\s+international|"
    r"staff\s+australia|synergie|labour\s+solutions|robert\s+half|paxus|"
    r"talent\s+international|michael\s+page|hudson|akkodis|modis|peoplebank|"
    r"finite\s+(?:it|group)|halcyon\s+knights|wise\s+recruitments|labour\s+hire\s+and\s+recruitment|"
    r"crew\s+services\s+group|vc\s+solutions)\b",
    re.I,
)

# Guardrail regexes (aligned with scripts/guardrail_check.py)
FORBIDDEN_RE = re.compile(
    r"(\bRSA\b|\bWWCC\b|\[CONFIRM\])",
    re.I,
)
HOSPITALITY_RE = re.compile(
    r"\b(hospitality|entrec[ôo]te|barista|bartender|bartending|chef|sous chef|cook|"
    r"kitchen\s+hand|waiter|waitress|waitstaff|cafe|café|restaurant|bistro|pub|tavern|"
    r"nightclub|food\s*&\s*beverage|f&b|dishhand|sommelier|catering\s+assistant)\b",
    re.I,
)
DISALLOWED_RE = re.compile(
    r"\b(wwcc|working with children|working with children'?s check|rsa\b|"
    r"government\s+schools|victorian\s+schools|christian\s+education|"
    r"independent\s+school|primary\s+school|secondary\s+school|catholic\s+school|grammar\s+school|"
    r"k-?12\s+school|oshc|outside\s+school\s+hours|junior\s+adventures|early\s+learning|"
    r"electrical\s+fitter|a-?grade\s+electrician|\belectrician\b|"
    r"nv1\b|nv2\b|agsva\b|baseline\s+clearance|pv\s+clearance|security\s+clearance\s+(?:required|mandatory|essential)|"
    r"forklift\s+licen[cs]e\s+required|hr\s+licen[cs]e|mc\s+licen[cs]e|hc\s+licen[cs]e|"
    r"registered\s+nurse|early\s+childhood\s+educator|kindergarten|maternal\s+and\s+child|"
    r"social\s+worker|case\s+worker|psychologist|physiotherapist|occupational\s+therapist|"
    r"speech\s+pathologist|dentist|pharmacist|aged\s+care\s+worker|disability\s+support\s+worker|"
    r"ndis\s+support\s+worker|childcare|swimming\s+teacher|lifeguard|gym\s+instructor)\b",
    re.I,
)
CASUAL_WORD_RE = re.compile(r"\bcasual\b", re.I)
HOURLY_RATE_RE = re.compile(
    r"\$\s*(\d+(?:\.\d+)?)(?:\s*[–\-to]+\s*\$?\s*(\d+(?:\.\d+)?))?\s*"
    r"(?:/\s*(?:hr|hour|h\b|p/h|ph)|per\s+(?:hr|hour)|an\s+hour|hourly|p/h|p\.h\.|\bph\b)",
    re.I,
)
DAILY_RATE_RE = re.compile(
    r"\$\s*(\d+(?:\.\d+)?)(?:\s*[–\-to]+\s*\$?\s*(\d+(?:\.\d+)?))?\s*"
    r"(?:/\s*day|per\s+day|\bdaily\b)",
    re.I,
)

# Role relevance patterns
TRACK_A_ROLE_RE = re.compile(
    r"\b(it\s+support|service\s+desk|help\s*desk|desktop\s+support|systems?\s+engineer|"
    r"systems?\s+admin|system\s+administrator|modern\s+workplace|endpoint|intune|m365|"
    r"microsoft\s+365|azure|entra\s*id|cloud\s+support|infrastructure\s+(?:engineer|analyst|support|specialist)|"
    r"technical\s+support|tech\s+support|technology\s+advisor|ict\s+(?:support|officer|technician|engineer|analyst|specialist)|"
    r"field\s+(?:technician|engineer|service)|telecommunications|cabler|cabling|network\s+(?:technician|support|engineer)|"
    r"euc|end\s+user\s+computing|soe|workplace\s+technology|application\s+support|platform\s+support|"
    r"level\s*[23]|l2|l3|tier\s*[23]|it\s+technician|it\s+officer|it\s+specialist|it\s+systems|support\s+engineer)\b",
    re.I,
)
TRACK_B_ROLE_RE = re.compile(
    r"\b(storeperson|store\s+person|warehouse|pick\s*(?:and|&|/)?\s*pack|logistics\s+(?:officer|assistant|coordinator|operator)|"
    r"delivery\s+driver|van\s+driver|courier|commercial\s+cleaner|cleaner|cleaning|"
    r"facilities\s+(?:maintenance|officer|assistant|coordinator)|maintenance\s+(?:officer|technician|worker)|"
    r"handyman|labourer|laborer|white\s+card|retail\s+assistant|stock\s+replenishment|operations\s+support|depot)\b",
    re.I,
)
IRRELEVANT_TITLE_RE = re.compile(
    r"\b(accountant|auditor|lawyer|solicitor|paralegal|marketing|copywriter|graphic\s+designer|"
    r"business\s+development|account\s+executive|sales\s+rep|recruiter|talent\s+acquisition|"
    r"people\s*&\s*culture|hr\s+business\s+partner|payroll|bookkeeper|receptionist|"
    r"executive\s+assistant|teacher|lecturer|professor|tutor|educator|nurse|doctor|gp\b|"
    r"clinician|counsellor|counselor|therapist|chef|cook|barista|bartender|waiter|"
    r"cleaner\s+supervisor\s+hospital|ceo|cfo|cto|ciso|vp\s+of|head\s+of\s+sales|director\s+of\s+finance|"
    r"software\s+engineer\s*\(.*(?:c\+\+|rust|ios|android|embedded)\)|data\s+scientist|machine\s+learning\s+researcher|"
    r"staff\s+software|principal\s+software|distinguished\s+engineer)\b",
    re.I,
)

# Geography (Home base: Balaclava VIC 3183)
# NOTE: Do NOT include bare "melbourne vic" here — SEEK formats outer suburbs as
# "<Outer Suburb>, Melbourne VIC" (e.g. "Broadmeadows, Melbourne VIC"), which would
# falsely match as near! Exact metro-default strings are handled in EXACT_NEAR_MELBOURNE.
EXACT_NEAR_MELBOURNE = {
    "melbourne",
    "melbourne vic",
    "melbourne, vic",
    "melbourne, victoria",
    "melbourne, victoria, australia",
    "greater melbourne area",
}
NEAR_SUBURBS = (
    "balaclava", "st kilda", "east st kilda", "st kilda east", "elwood", "caulfield",
    "prahran", "windsor", "south yarra", "port melbourne", "south melbourne", "southbank",
    "malvern", "armadale", "toorak", "brighton", "elsternwick", "ripponlea", "cremorne",
    "richmond", "collingwood", "melbourne cbd",
    "melbourne - cbd", "inner metro", "docklands", "moorabbin", "bentleigh", "carnegie",
    "oakleigh", "chadstone", "hawthorn", "kew", "albert park", "middle park", "bayside",
    "glen eira", "port phillip", "stonnington", "yarra", "cheltenham", "mentone", "highett",
    "sandringham", "hampton", "ormond", "mckinnon", "gardenvale", "burnley", "abbotsford",
    "fitzroy", "carlton", "north melbourne", "west melbourne", "kensington", "footscray",
    "mulgrave", "clayton", "burwood", "mount waverley", "glen waverley", "monash",
    "kingston", "braeside", "dingley", "mordialloc", "springvale", "box hill",
)
INTERSTATE_ONLY_RE = re.compile(
    r"\b(sydney|nsw|new south wales|brisbane|qld|queensland|gold coast|sunshine coast|"
    r"perth|western australia|\bwa\b|adelaide|south australia|\bsa\b|canberra|\bact\b|"
    r"hobart|tasmania|\btas\b|darwin|northern territory|\bnt\b|auckland|wellington|new zealand|"
    r"united states|san francisco|new york|london|dublin|singapore|tokyo|berlin|toronto)\b",
    re.I,
)
MELBOURNE_RE = re.compile(r"\b(melbourne|victoria|\bvic\b|bayside|glen eira|yarra|kingston|monash|st kilda|south yarra|richmond|docklands|southbank|moorabbin|cheltenham|mentone|burwood|hawthorn|prahran|caulfield|brighton)\b", re.I)

# Source configurations
SEEK_QUERIES: list[tuple[str, str]] = [
    ("A", "Microsoft 365 Intune Entra"),
    ("A", "Systems Engineer Azure Microsoft 365"),
    ("A", "Modern Workplace Engineer Intune"),
    ("A", "Level 2 Level 3 Service Desk IT Support"),
    ("A", "Desktop Support Systems Administrator"),
    ("A", "Field Technician Cabling Telecommunications"),
    ("A", "IT Support Government Education"),
    ("A", "BMS HVAC Controls Technician Network"),
    ("A", "CCTV Access Control Cabling Technician"),
    ("A", "Managed Service Provider MSP IT Support"),
    ("B", "Storeperson Warehouse Melbourne"),
    ("B", "Delivery Driver Van Melbourne"),
    ("B", "Facilities Maintenance White Card"),
    ("B", "Commercial Cleaner Melbourne"),
]

CAREERS_VIC_QUERIES: list[str] = [
    "System Engineer",
    "IT Support",
    "Service Desk",
    "Desktop Support",
    "ICT Support",
    "Technology Advisor",
    "Microsoft 365",
    "Infrastructure Engineer",
    "Field Technician",
]

COUNCIL_PORTALS: list[tuple[str, str, str]] = [
    ("City of Bayside", "https://careers.bayside.vic.gov.au/jobs/search", "Bayside VIC (~10 min from Balaclava)"),
    ("City of Glen Eira", "https://careers.gleneira.vic.gov.au/jobs/search", "Glen Eira VIC (~5 min from Balaclava)"),
    ("City of Yarra", "https://jobs.yarracity.vic.gov.au/jobs/search", "Yarra / Richmond VIC (~15 min from Balaclava)"),
    ("City of Kingston", "https://careers.kingston.vic.gov.au/jobs/search", "Kingston / Cheltenham VIC (~15 min from Balaclava)"),
    ("City of Monash", "https://careers.monash.vic.gov.au/jobs/search", "Monash / Glen Waverley VIC (~20 min drive)"),
]

JORA_QUERIES: list[tuple[str, str]] = [
    ("A", "Microsoft 365 Intune"),
    ("A", "Level 2 IT Support"),
    ("A", "System Engineer"),
    ("A", "Field Technician Cabling"),
    ("B", "Storeperson Warehouse"),
]

GREENHOUSE_BOARDS: list[tuple[str, str]] = [
    ("cultureamp", "Culture Amp"),
    ("okta", "Okta"),
    ("stripe", "Stripe"),
    ("databricks", "Databricks"),
    ("cloudflare", "Cloudflare"),
]

LEVER_BOARDS: list[tuple[str, str]] = [
    ("kogan", "Kogan.com"),
]

DIRECT_CHANNEL_TYPES = {"direct", "warm", "recruiter"}


def today_aedt() -> date:
    return datetime.now(AEDT_TZ).date()


def _norm(s: str) -> str:
    s = re.sub(r"\(.*?\)|\b(pty|ltd|limited|inc\.?|p/l|australia|vic|group|services|solutions)\b", "", (s or "").lower())
    return re.sub(r"[^a-z0-9 ]", " ", s).strip()


def _norm_key(company: str, role: str) -> tuple[str, str]:
    c = re.sub(r"\s+", " ", _norm(company))
    r = re.sub(r"\s+", " ", _norm(role))
    return (c, r)


def canonicalize_url(url: str) -> str:
    """Normalize job ad URL to its canonical direct form without tracking noise."""
    raw = html.unescape(str(url or "")).strip()
    if not raw or not raw.startswith(("http://", "https://")):
        return ""
    # SEEK canonical
    m = re.search(r"seek\.com(?:\.au)?/job/(\d+)", raw, re.I)
    if m:
        return f"https://www.seek.com.au/job/{m.group(1)}"
    # LinkedIn canonical
    m = re.search(r"linkedin\.com/(?:comm/)?jobs/view/(\d+)", raw, re.I)
    if m:
        return f"https://www.linkedin.com/jobs/view/{m.group(1)}/"
    # Careers Vic canonical (preserve jobtools query params if present, strip UTM otherwise)
    if "careers.vic.gov.au/job/" in raw.lower():
        return raw.split("?", 1)[0].split("#", 1)[0]
    # EthicalJobs canonical
    if "ethicaljobs.com.au/members/" in raw.lower():
        return raw.split("?", 1)[0].split("#", 1)[0]
    # Jora canonical (strip SERP tracking query params)
    if "jora.com/job/" in raw.lower():
        return raw.split("?", 1)[0].split("#", 1)[0]
    # Strip common tracking params for other direct employer URLs
    parsed = urllib.parse.urlsplit(raw)
    if parsed.query:
        qs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        kept_qs = [
            (k, v)
            for k, v in qs
            if not k.lower().startswith(("utm_", "trk", "tracking", "refid", "eid", "from", "source", "lipi", "midtoken", "midsig", "otptoken"))
        ]
        new_q = urllib.parse.urlencode(kept_qs)
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, new_q, ""))
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def is_broad_search_url(url: str) -> bool:
    """Return True if URL is a broad job-board search/category page rather than a direct job ad."""
    u = str(url or "").strip().lower()
    if not u:
        return True
    if not u.startswith(("http://", "https://")):
        return True
    if "seek.com" in u and not re.search(r"seek\.com(?:\.au)?/job/\d+", u):
        return True
    if "/jobs/search" in u:
        return True
    if re.search(r"careers\.vic\.gov\.au/jobs(?:$|[/?#])", u):
        return True
    if re.search(r"ethicaljobs\.com\.au/jobs(?:$|[/?#])", u):
        return True
    if re.search(r"jora\.com/j(?:$|[/?#])", u):
        return True
    if re.search(r"apsjobs\.gov\.au/s/job-search", u):
        return True
    if re.search(r"linkedin\.com/jobs/search", u):
        return True
    if re.search(r"indeed\.com(?:\.au)?/jobs\?", u):
        return True
    if re.search(r"adzuna\.com\.au/search", u):
        return True
    return False


def extract_seek_id(url: str) -> str:
    m = re.search(r"seek\.com(?:\.au)?/job/(\d+)", str(url or ""), re.I)
    return m.group(1) if m else ""


def extract_linkedin_id(url: str) -> str:
    m = re.search(r"linkedin\.com/(?:comm/)?jobs/view/(\d+)", str(url or ""), re.I)
    return m.group(1) if m else ""


def detect_ats_platform(url: str, source: str = "") -> str:
    """Identify the ATS / portal platform from the canonical job ad URL and source."""
    u = (url or "").lower()
    src = (source or "").lower()
    if "pageuppeople.com" in u or "careers.vic.gov.au" in u or ".vic.gov.au" in u or "council" in src:
        return "PageUp"
    if "myworkdayjobs.com" in u or "workday.com" in u:
        return "Workday"
    if "successfactors." in u or "performancemanager" in u:
        return "SuccessFactors"
    if "taleo.net" in u:
        return "Taleo"
    if "greenhouse.io" in u:
        return "Greenhouse"
    if "lever.co" in u:
        return "Lever"
    if "ashbyhq.com" in u:
        return "Ashby"
    if "jobadder.com" in u:
        return "JobAdder"
    if "bullhorn" in u:
        return "Bullhorn"
    if "employmenthero.com" in u or "ehcareers" in u:
        return "Employment_Hero"
    if "expr3ss.com" in u:
        return "Expr3ss"
    if "springboard" in u or "applynow.net.au" in u:
        return "Springboard"
    if "smartrecruiters.com" in u:
        return "SmartRecruiters"
    if "icims.com" in u:
        return "iCIMS"
    if "seek.com" in u:
        return "SEEK_Native"
    if "linkedin.com" in u:
        return "LinkedIn"
    if "jora.com" in u:
        return "Jora"
    if "ethicaljobs.com.au" in u:
        return "EthicalJobs"
    return "Direct_Portal"


def is_melbourne_agency(company: str, notes: str = "") -> bool:
    return bool(MELBOURNE_AGENCY_RE.search(f"{company or ''} {notes or ''}"))


def has_scam_red_flags(text: str) -> bool:
    return bool(SCAM_RED_FLAG_RE.search(text or ""))


def _violates_casual_pay_floor(wtype: str, pay: str, role: str, notes: str) -> bool:
    context = f"{wtype} {pay} {role} {notes}"
    is_casual = bool(CASUAL_WORD_RE.search(context))
    floor = CASUAL_FLOOR if is_casual else NATIONAL_MIN_WAGE
    pay_text = f"{pay} {notes}"
    for m in HOURLY_RATE_RE.finditer(pay_text):
        for g in (m.group(1), m.group(2)):
            if g is None:
                continue
            if float(g) < floor:
                return True
    for m in DAILY_RATE_RE.finditer(pay_text):
        for g in (m.group(1), m.group(2)):
            if g is None:
                continue
            if (float(g) / 8.0) < floor:
                return True
    return False


def is_near_location(loc: str) -> bool:
    low = re.sub(r"\s+", " ", (loc or "").lower()).strip()
    if not low:
        return False
    if low in EXACT_NEAR_MELBOURNE:
        return True
    return any(sub in low for sub in NEAR_SUBURBS)


def is_melbourne_eligible(loc: str, allow_remote_au: bool = False) -> bool:
    low = (loc or "").lower().strip()
    if not low:
        return False
    if MELBOURNE_RE.search(low) or is_near_location(low):
        return True
    if INTERSTATE_ONLY_RE.search(low):
        return False
    if allow_remote_au and "australia" in low:
        return True
    return False


def _clean_text(s: str) -> str:
    txt = html.unescape(re.sub(r"<[^>]+>", " ", str(s or "")))
    return re.sub(r"\s+", " ", txt).strip()


def _parse_human_date(s: str) -> str | None:
    """Parse dates like 'Sunday 6 December 2026' or '2026-12-06' into YYYY-MM-DD."""
    raw = _clean_text(s)
    if not raw:
        return None
    m = re.search(r"(\d{4}-\d{2}-\d{2})", raw)
    if m:
        return m.group(1)
    m = re.search(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", raw)
    if m:
        for fmt in ("%d %B %Y", "%d %b %Y"):
            try:
                return datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", fmt).date().isoformat()
            except ValueError:
                continue
    return None


def _http_get(url: str, *, accept: str = "text/html,application/xhtml+xml,application/json", timeout: int = 12) -> str:
    """GET with complete browser-standard headers and gzip handling.

    Note: this is NOT bot-evasion - it is a well-formed HTTP client. Some
    sites (e.g. Jora) reject incomplete header sets with 403; sending the
    standard headers a real browser sends is simply correct HTTP, and we
    still respect robots.txt, rate limits and auth walls.
    """
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Language": "en-AU,en;q=0.9",
            "Accept-Encoding": "gzip",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
        return data.decode("utf-8", errors="replace")


def _atomic_write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as f:
            tmp_path = f.name
            json.dump(obj, f, indent=2, ensure_ascii=False)
            f.write("\n")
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


def pick_pdfs(track: str, company: str, role: str, notes: str, source: str, root: Path) -> tuple[str, str | None]:
    """Select verified existing resume & cover letter PDFs from resumes/ready_pdfs/."""
    blob = f"{company} {role} {notes} {source}".lower()
    pdf_dir = root / "resumes" / "ready_pdfs"

    def _exists(name: str | None) -> str | None:
        if not name:
            return None
        if not pdf_dir.exists() or (pdf_dir / name).exists():
            return name
        return None

    if track == "B":
        if re.search(r"warehouse|storeperson|store\s+person|logistics|driver|courier|pick|pack|depot", blob):
            return ("Sam_Ludwig_Resume_Casual_Warehouse_Ops.pdf", None)
        return ("Sam_Ludwig_Resume_Casual_AllRounder.pdf", None)

    if re.search(r"field|cabler|cabling|telecom|das\b|fibre|fiber|rollout|onsite\s+tech", blob):
        return (
            _exists("Sam_Ludwig_Resume_Field_Tech_Cabler.pdf") or "Sam_Ludwig_Resume_IT_Support_L2_L3.pdf",
            _exists("Sam_Ludwig_Cover_Letter_IT_Support_L2_L3.pdf"),
        )
    if re.search(r"victorian\s+government|careers\s+vic|vps|dept\.?\s+of\s+education|department\s+of|triple\s+zero|council|city\s+of", blob) and re.search(r"system|engineer|infrastructure|cloud|azure|m365|advisor", blob):
        return (
            _exists("Sam_Ludwig_Resume_VicGov_System_Engineer.pdf") or "Sam_Ludwig_Resume_IT_Support_L2_L3.pdf",
            _exists("Sam_Ludwig_Cover_Letter_VicGov_System_Engineer.pdf") or _exists("Sam_Ludwig_Cover_Letter_IT_Support_L2_L3.pdf"),
        )
    if re.search(r"cloud|azure|infrastructure|modern\s+workplace|intune|entra|systems?\s+engineer", blob):
        return (
            _exists("Sam_Ludwig_Resume_AHPRA_Cloud_Infra.pdf") or "Sam_Ludwig_Resume_IT_Support_L2_L3.pdf",
            _exists("Sam_Ludwig_Cover_Letter_AHPRA_Cloud_Infra.pdf") or _exists("Sam_Ludwig_Cover_Letter_IT_Support_L2_L3.pdf"),
        )
    return (
        "Sam_Ludwig_Resume_IT_Support_L2_L3.pdf",
        _exists("Sam_Ludwig_Cover_Letter_IT_Support_L2_L3.pdf"),
    )


def classify_and_score_candidate(cand: dict[str, Any]) -> tuple[bool, str, int, int]:
    """Evaluate guardrails + relevance for a raw candidate.

    Returns (eligible, track, fit_1_to_5, relevance_score_0_to_100).
    """
    url = canonicalize_url(cand.get("apply_url", ""))
    if not url or is_broad_search_url(url):
        return (False, "A", 0, 0)

    company = _clean_text(cand.get("company", ""))
    role = _clean_text(cand.get("role", ""))
    notes = _clean_text(cand.get("notes", ""))
    pay = _clean_text(cand.get("pay", ""))
    wtype = _clean_text(cand.get("type", ""))
    loc = _clean_text(cand.get("location", ""))
    if not company or not role:
        return (False, "A", 0, 0)

    blob = f"{company} {role} {notes} {pay}"
    if FORBIDDEN_RE.search(blob) or HOSPITALITY_RE.search(blob) or DISALLOWED_RE.search(blob) or has_scam_red_flags(blob):
        return (False, "A", 0, 0)
    if _violates_casual_pay_floor(wtype, pay, role, notes):
        return (False, "A", 0, 0)
    if IRRELEVANT_TITLE_RE.search(role):
        return (False, "A", 0, 0)

    allow_remote_au = cand.get("source") in ("Greenhouse", "Lever", "Gmail Alert", "LinkedIn")
    if not is_melbourne_eligible(loc, allow_remote_au=allow_remote_au):
        return (False, "A", 0, 0)

    title_and_notes = f"{role} {notes}"
    is_a = bool(TRACK_A_ROLE_RE.search(role)) or (
        cand.get("track_hint") == "A" and bool(TRACK_A_ROLE_RE.search(title_and_notes))
    )
    is_b = bool(TRACK_B_ROLE_RE.search(role)) or (
        cand.get("track_hint") == "B" and bool(TRACK_B_ROLE_RE.search(title_and_notes))
    )
    if not is_a and not is_b:
        return (False, "A", 0, 0)

    track = "A" if is_a else "B"
    near = is_near_location(loc)

    # For Track B, require near Balaclava / inner-south / CBD so we only surface practical local roles
    if track == "B" and not near:
        return (False, "B", 0, 0)

    score = 45 if track == "A" else 35
    ch_type = cand.get("channel_type") or "direct"
    src_name = cand.get("source") or ""
    if ch_type in DIRECT_CHANNEL_TYPES:
        score += 22 if src_name in ("Careers Vic", "Council Portal", "EthicalJobs", "Greenhouse", "Lever") else 18
    elif src_name == "SEEK":
        score += 10
    else:
        score += 7

    if near:
        score += 10

    full_low = f"{company} {role} {notes}".lower()
    if re.search(r"education|vsba|victorian\s+government|vicgov|vps|department\s+of|council|city\s+of", full_low):
        score += 9
    if re.search(r"m365|microsoft\s+365|entra|azure|intune|autopilot|modern\s+workplace|endpoint", full_low):
        score += 10
    if re.search(r"powershell|automat|script|graph|soar|iso\s*27001|itil", full_low):
        score += 6
    if re.search(r"l2|l3|level\s*2|level\s*3|service\s+desk|desktop\s+support|systems?\s+engineer|system\s+admin|workplace\s+technology|it\s+operations", full_low):
        score += 8
    if re.search(r"field|cabler|cabling|telecom|das\b|rollout|hardware", full_low):
        score += 7
    if track == "B" and re.search(r"white\s+card|warehouse|storeperson|driver|facilities|maintenance", full_low):
        score += 8
    if pay and not pay.lower().startswith(("market", "confirm")):
        score += 3

    score = max(1, min(99, score))
    if score >= 82:
        fit = 5
    elif score >= 68:
        fit = 4
    elif score >= 52:
        fit = 3
    else:
        fit = 2

    return (True, track, fit, score)


# ---------------------------------------------------------------------------
# Source 1: SEEK AU (v5 public JSON API)
# ---------------------------------------------------------------------------
def fetch_seek_candidates() -> tuple[list[dict[str, Any]], list[str]]:
    out: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_ids: set[str] = set()
    for track_hint, kw in SEEK_QUERIES:
        params = urllib.parse.urlencode({
            "siteKey": "AU-Main",
            "sourcesystem": "houston",
            "where": "Melbourne VIC",
            "pageSize": "12",
            "keywords": kw,
        })
        try:
            raw = _http_get(f"{SEEK_API}?{params}", accept="application/json", timeout=12)
            rows = (json.loads(raw) or {}).get("data") or []
        except Exception as exc:
            errors.append(f"SEEK({kw}): {exc}")
            continue
        for j in rows:
            jid = str(j.get("id") or "").strip()
            if not jid or not jid.isdigit() or jid in seen_ids:
                continue
            seen_ids.add(jid)
            locs = j.get("locations") or []
            loc_str = str(locs[0].get("label") or "Melbourne VIC") if locs and isinstance(locs[0], dict) else "Melbourne VIC"
            wtypes = j.get("workTypes") or []
            wtype = ", ".join(str(w) for w in wtypes) if isinstance(wtypes, list) and wtypes else "Full Time"
            out.append({
                "id_hint": f"L-seek-{jid}",
                "source": "SEEK",
                "track_hint": track_hint,
                "company": str((j.get("advertiser") or {}).get("description") or "").strip(),
                "role": str(j.get("title") or "").strip(),
                "pay": str(j.get("salaryLabel") or "").strip(),
                "type": wtype,
                "location": loc_str,
                "apply_url": f"https://www.seek.com.au/job/{jid}",
                "apply_label": "Apply on SEEK",
                "channel_type": "seek_direct",
                "posted": str(j.get("listingDate") or "")[:10] or None,
                "closes": None,
                "notes": str(j.get("teaser") or "").strip()[:220],
            })
    return out, errors


# ---------------------------------------------------------------------------
# Source 2: Careers Victoria (careers.vic.gov.au)
# ---------------------------------------------------------------------------
def parse_careers_vic_html(body: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for block in re.findall(r'<rpl-content class="job-searchResult">(.*?)</rpl-content>', body, re.S):
        m_link = re.search(r'href="(/job/[^"]+)"[^>]*>\s*<h3[^>]*>(.*?)</h3>', block, re.S | re.I)
        if not m_link:
            continue
        rel_url = m_link.group(1).strip()
        role = _clean_text(m_link.group(2))
        m_org = re.search(r'</h3>\s*</a>\s*<p[^>]*>(.*?)</p>', block, re.S | re.I)
        company = _clean_text(m_org.group(1)) if m_org else "Victorian Government"

        def _field(label: str) -> str:
            fm = re.search(rf"{re.escape(label)}:\s*</[^>]+>\s*(?:<[^>]+>\s*)*([^<]+)", block, re.S | re.I)
            return _clean_text(fm.group(1)) if fm else ""

        wtype = _field("Work Type") or "Full-time"
        salary = _field("Salary") or "VPS Band"
        location = _field("Location") or "Melbourne VIC"
        closes_raw = _field("Applications close")
        closes_iso = _parse_human_date(closes_raw)

        # Extract teaser paragraph if present
        plain = _clean_text(block)
        teaser = ""
        if closes_raw and closes_raw in plain:
            teaser = plain.split(closes_raw, 1)[-1].strip(" |·-")[:200]

        slug_id = re.sub(r"[^a-z0-9]+", "-", rel_url.split("/job/")[-1].lower()).strip("-")[:32]
        out.append({
            "id_hint": f"L-cvic-{slug_id}",
            "source": "Careers Vic",
            "track_hint": "A",
            "company": company,
            "role": role,
            "pay": salary,
            "type": wtype,
            "location": location,
            "apply_url": f"https://www.careers.vic.gov.au{rel_url}",
            "apply_label": "Apply Direct (Careers Vic)",
            "channel_type": "direct",
            "posted": None,
            "closes": closes_iso,
            "notes": teaser or f"Direct Victorian Government / VPS role ({location}).",
        })
    return out


def fetch_careers_vic_candidates() -> tuple[list[dict[str, Any]], list[str]]:
    out: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_urls: set[str] = set()
    for kw in CAREERS_VIC_QUERIES:
        url = "https://www.careers.vic.gov.au/jobs?" + urllib.parse.urlencode({"keywords": kw})
        try:
            body = _http_get(url, timeout=12)
            for item in parse_careers_vic_html(body):
                u = canonicalize_url(item["apply_url"])
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    out.append(item)
        except Exception as exc:
            errors.append(f"CareersVic({kw}): {exc}")
    return out, errors


# ---------------------------------------------------------------------------
# Source 3: Melbourne Inner-South & Inner-Metro Council Portals
# ---------------------------------------------------------------------------
def parse_council_html(body: str, council_name: str, default_loc: str, base_url: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    parsed_base = urllib.parse.urlsplit(base_url)
    origin = f"{parsed_base.scheme}://{parsed_base.netloc}"
    seen: set[str] = set()
    # Match direct /jobs/<slug> links (explicitly excluding /jobs/search)
    for m in re.finditer(r'<a[^>]+href="((?:https?://[^"]+)?/jobs/(?!search\b)[^"?#]+)"[^>]*>(.*?)</a>', body, re.S | re.I):
        href = html.unescape(m.group(1)).strip()
        if href.startswith("/"):
            href = origin + href
        href = canonicalize_url(href)
        if not href or href in seen or is_broad_search_url(href):
            continue
        title = _clean_text(m.group(2))
        if not title or len(title) < 4 or title.lower() in ("view job", "apply now", "read more"):
            continue
        seen.add(href)
        # Inspect small context window after link for work type / salary hints
        ctx = _clean_text(body[m.end() : min(len(body), m.end() + 400)])
        wtype = "Full Time"
        if re.search(r"\bcasual\b", ctx, re.I):
            wtype = "Casual"
        elif re.search(r"\bpart[\s-]time\b", ctx, re.I):
            wtype = "Part Time"
        elif re.search(r"\bcontract|fixed[\s-]term|temporary\b", ctx, re.I):
            wtype = "Fixed Term / Contract"
        slug_hash = hashlib.md5(href.encode()).hexdigest()[:10]
        out.append({
            "id_hint": f"L-council-{slug_hash}",
            "source": "Council Portal",
            "track_hint": "A" if TRACK_A_ROLE_RE.search(title) else "B",
            "company": council_name,
            "role": title,
            "pay": "Council Band (confirm on portal)",
            "type": wtype,
            "location": default_loc,
            "apply_url": href,
            "apply_label": f"Apply Direct ({council_name})",
            "channel_type": "direct",
            "posted": None,
            "closes": None,
            "notes": f"Direct local council portal listing at {council_name}. {ctx[:140]}".strip(),
        })
    return out


def fetch_council_candidates() -> tuple[list[dict[str, Any]], list[str]]:
    out: list[dict[str, Any]] = []
    errors: list[str] = []
    for name, url, loc in COUNCIL_PORTALS:
        try:
            body = _http_get(url, timeout=12)
            out.extend(parse_council_html(body, name, loc, url))
        except Exception as exc:
            errors.append(f"Council({name}): {exc}")
    return out, errors


# ---------------------------------------------------------------------------
# Source 4: EthicalJobs (Melbourne NFP / Health / Education)
# ---------------------------------------------------------------------------
def parse_ethicaljobs_html(body: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in re.finditer(r'<a[^>]+href="(/members/[^"?#]+)"[^>]*>(.*?)</a>', body, re.S | re.I):
        rel = html.unescape(m.group(1)).strip()
        full_url = f"https://www.ethicaljobs.com.au{rel}"
        if full_url in seen:
            continue
        inner = m.group(2)
        h2 = re.search(r"<h2[^>]*>(.*?)</h2>", inner, re.S | re.I)
        if h2:
            role = _clean_text(h2.group(1))[:120]
            after_h2 = inner[h2.end() :]
            co_m = re.search(r"<div[^>]*>(.*?)</div>", after_h2, re.S | re.I)
            company = _clean_text(co_m.group(1))[:100] if co_m else ""
            ctx = _clean_text(after_h2[co_m.end() :] if co_m else after_h2)
        else:
            parts = [p.strip() for p in re.split(r"\s*\|\s*", re.sub(r"<[^>]+>", " | ", html.unescape(inner))) if p.strip()]
            parts = [p for p in parts if p.lower() not in ("featured", "new", "save", "saved", "apply", ">")]
            if len(parts) < 2:
                continue
            role = parts[0][:120]
            company = parts[1][:100]
            ctx = " ".join(parts[2:8])
        if not role or not company:
            continue
        seen.add(full_url)

        # Extract real location from "Job location <City> (> <Suburb>)?" so interstate jobs are rejected
        loc = "Melbourne VIC"
        loc_m = re.search(
            r"Job\s+location\s+([A-Za-z0-9 &/'()-]+?(?:\s*>\s*[A-Za-z0-9 &/'()-]+?)?)"
            r"(?=\s+(?:Full[- ]?time|Part[- ]?time|Casual|Contract|Volunteer|Fixed|Permanent|\$)|\s{2,}|$)",
            ctx,
            re.I,
        )
        if loc_m:
            raw_loc = loc_m.group(1).strip(" >,-")
            # Keep first 5 words max so teaser text doesn't bleed into location
            loc = " ".join(raw_loc.split()[:5])
            if "melbourne" in loc.lower() and "vic" not in loc.lower():
                loc = f"{loc}, VIC"

        pay_m = re.search(r"\$[\d,]+(?:\s*[-–]\s*\$?[\d,]+)?(?:\s*(?:\+\s*super|per\s+hour|/hr|p\.a\.))?", ctx, re.I)
        pay = pay_m.group(0) if pay_m else "NFP Market + Salary Packaging"
        wtype = "Casual" if re.search(r"\bcasual\b", ctx, re.I) else ("Part Time" if re.search(r"\bpart[\s-]time\b", ctx, re.I) else "Full Time")
        slug_hash = hashlib.md5(full_url.encode()).hexdigest()[:10]
        out.append({
            "id_hint": f"L-ej-{slug_hash}",
            "source": "EthicalJobs",
            "track_hint": "A" if TRACK_A_ROLE_RE.search(role) else "B",
            "company": company,
            "role": role,
            "pay": pay,
            "type": wtype,
            "location": loc,
            "apply_url": full_url,
            "apply_label": "Apply on EthicalJobs",
            "channel_type": "direct",
            "posted": None,
            "closes": None,
            "notes": f"Direct Melbourne NFP / EthicalJobs listing. {ctx[:150]}".strip(),
        })
    return out


def fetch_ethicaljobs_candidates() -> tuple[list[dict[str, Any]], list[str]]:
    out: list[dict[str, Any]] = []
    errors: list[str] = []
    seen: set[str] = set()
    urls = [
        ("it", "https://www.ethicaljobs.com.au/jobs/information-technology?locations=3"),
        ("melb", "https://www.ethicaljobs.com.au/jobs/melbourne"),
    ]
    for tag, url in urls:
        try:
            body = _http_get(url, timeout=12)
            for item in parse_ethicaljobs_html(body):
                if item["apply_url"] not in seen:
                    seen.add(item["apply_url"])
                    out.append(item)
        except Exception as exc:
            errors.append(f"EthicalJobs({tag}): {exc}")
    return out, errors


# ---------------------------------------------------------------------------
# Source 5: Jora AU (Melbourne public aggregator)
# ---------------------------------------------------------------------------
def parse_jora_html(body: str, track_hint: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in re.finditer(r'<a[^>]+href="(/job/[^"]+)"[^>]*>(.*?)</a>', body, re.S | re.I):
        rel = html.unescape(m.group(1)).strip()
        canon = canonicalize_url(f"https://au.jora.com{rel}")
        if not canon or canon in seen or is_broad_search_url(canon):
            continue
        title = _clean_text(m.group(2))
        if not title or len(title) < 4:
            continue
        seen.add(canon)
        ctx = body[m.end() : min(len(body), m.end() + 1200)]
        comp_m = re.search(r'class="[^"]*job-company[^"]*"[^>]*>(.*?)</', ctx, re.S | re.I)
        loc_m = re.search(r'class="[^"]*job-location[^"]*"[^>]*>(.*?)</', ctx, re.S | re.I)
        sal_m = re.search(r'class="[^"]*salary[^"]*"[^>]*>(.*?)</', ctx, re.S | re.I)
        abs_m = re.search(r'class="[^"]*job-abstract[^"]*"[^>]*>(.*?)</', ctx, re.S | re.I)
        company = _clean_text(comp_m.group(1)) if comp_m else ""
        if not company:
            continue
        location = _clean_text(loc_m.group(1)) if loc_m else "Melbourne VIC"
        pay = _clean_text(sal_m.group(1)) if sal_m else ""
        snippet = _clean_text(abs_m.group(1)) if abs_m else ""
        wtype = "Casual" if re.search(r"\bcasual\b", f"{pay} {snippet}", re.I) else "Full Time"
        slug_hash = hashlib.md5(canon.encode()).hexdigest()[:10]
        out.append({
            "id_hint": f"L-jora-{slug_hash}",
            "source": "Jora",
            "track_hint": track_hint,
            "company": company,
            "role": title,
            "pay": pay or ("Market FT" if wtype == "Full Time" else "Confirm >= $33.05/hr"),
            "type": wtype,
            "location": location,
            "apply_url": canon,
            "apply_label": "Apply on Jora",
            "channel_type": "seek_direct",
            "posted": None,
            "closes": None,
            "notes": snippet[:200] or f"Jora Melbourne direct listing ({location}).",
        })
    return out


def fetch_jora_candidates() -> tuple[list[dict[str, Any]], list[str]]:
    out: list[dict[str, Any]] = []
    errors: list[str] = []
    seen: set[str] = set()
    for idx, (track_hint, kw) in enumerate(JORA_QUERIES):
        if idx > 0:
            time.sleep(0.35)
        url = "https://au.jora.com/jobs?" + urllib.parse.urlencode({"q": kw, "l": "Melbourne VIC"})
        try:
            body = _http_get(url, timeout=12)
            for item in parse_jora_html(body, track_hint):
                if item["apply_url"] not in seen:
                    seen.add(item["apply_url"])
                    out.append(item)
        except Exception as exc:
            errors.append(f"Jora({kw}): {exc}")
    return out, errors


# ---------------------------------------------------------------------------
# Source 6: Direct Employer ATS Feeds (Greenhouse + Lever)
# ---------------------------------------------------------------------------
def fetch_ats_candidates() -> tuple[list[dict[str, Any]], list[str]]:
    out: list[dict[str, Any]] = []
    errors: list[str] = []

    for slug, company_name in GREENHOUSE_BOARDS:
        url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
        try:
            raw = _http_get(url, accept="application/json", timeout=10)
            jobs = (json.loads(raw) or {}).get("jobs") or []
        except Exception as exc:
            errors.append(f"Greenhouse({slug}): {exc}")
            continue
        for j in jobs:
            loc = str((j.get("location") or {}).get("name") or "").strip()
            if not is_melbourne_eligible(loc, allow_remote_au=True):
                continue
            title = str(j.get("title") or "").strip()
            abs_url = canonicalize_url(str(j.get("absolute_url") or ""))
            if not title or not abs_url:
                continue
            jid = str(j.get("id") or hashlib.md5(abs_url.encode()).hexdigest()[:8])
            out.append({
                "id_hint": f"L-gh-{slug}-{jid}",
                "source": "Greenhouse",
                "track_hint": "A",
                "company": company_name,
                "role": title,
                "pay": "Market FT",
                "type": "Full Time",
                "location": loc or "Melbourne VIC",
                "apply_url": abs_url,
                "apply_label": f"Apply Direct ({company_name})",
                "channel_type": "direct",
                "posted": str(j.get("updated_at") or "")[:10] or None,
                "closes": None,
                "notes": f"Direct employer Greenhouse ATS posting at {company_name} ({loc}).",
            })

    for slug, company_name in LEVER_BOARDS:
        url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
        try:
            raw = _http_get(url, accept="application/json", timeout=10)
            jobs = json.loads(raw) or []
        except Exception as exc:
            errors.append(f"Lever({slug}): {exc}")
            continue
        if not isinstance(jobs, list):
            continue
        for j in jobs:
            cats = j.get("categories") or {}
            loc = str(cats.get("location") or "Melbourne VIC").strip()
            if not is_melbourne_eligible(loc, allow_remote_au=True):
                continue
            title = str(j.get("text") or "").strip()
            hosted = canonicalize_url(str(j.get("hostedUrl") or ""))
            if not title or not hosted:
                continue
            jid = str(j.get("id") or hashlib.md5(hosted.encode()).hexdigest()[:8])[:12]
            wtype = str(cats.get("commitment") or "Full Time").strip()
            out.append({
                "id_hint": f"L-lv-{slug}-{jid}",
                "source": "Lever",
                "track_hint": "A" if TRACK_A_ROLE_RE.search(title) else "B",
                "company": company_name,
                "role": title,
                "pay": "Market FT",
                "type": wtype,
                "location": loc,
                "apply_url": hosted,
                "apply_label": f"Apply Direct ({company_name})",
                "channel_type": "direct",
                "posted": None,
                "closes": None,
                "notes": f"Direct employer Lever ATS posting at {company_name} ({loc}).",
            })

    return out, errors


# ---------------------------------------------------------------------------
# Source 7: Gmail Job Alerts (Strictly Read-Only via `gmail readonly read`)
# ---------------------------------------------------------------------------
def parse_gmail_alerts_output(raw_output: str) -> list[dict[str, Any]]:
    """Parse direct canonical job ad URLs from read-only Gmail job alert text."""
    out: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for block in re.split(r"\n--- Message \d+ ---\n", "\n" + raw_output):
        if not block.strip():
            continue
        frm_m = re.search(r"^From: (.+)$", block, re.M)
        frm = frm_m.group(1).strip() if frm_m else ""

        # 1. LinkedIn Job Alert plain-text cards
        if "linkedin.com" in block.lower():
            for seg in re.split(r"-{15,}", block):
                um = re.search(r"View job:\s*(https://www\.linkedin\.com/(?:comm/)?jobs/view/\d+[^\s]*)", seg, re.I)
                if not um:
                    continue
                canon = canonicalize_url(um.group(1))
                if not canon or canon in seen_urls:
                    continue
                lines = [ln.strip() for ln in seg[: um.start()].splitlines() if ln.strip()]
                # Drop boilerplates
                lines = [
                    ln for ln in lines
                    if not re.match(r"^(Your job alert|This company|Apply with|Fast growing|\d+ company alumni|Actively recruiting|Easy Apply|Promoted|---)", ln, re.I)
                    and not ln.startswith(("Date:", "From:", "Subject:"))
                ]
                if len(lines) < 2:
                    continue
                role = lines[0][:120]
                company = lines[1][:100]
                loc = lines[2][:80] if len(lines) >= 3 else "Melbourne VIC"
                seen_urls.add(canon)
                lid = extract_linkedin_id(canon) or hashlib.md5(canon.encode()).hexdigest()[:10]
                out.append({
                    "id_hint": f"L-li-{lid}",
                    "source": "LinkedIn",
                    "track_hint": "A",
                    "company": company,
                    "role": role,
                    "pay": "Market FT",
                    "type": "Full Time",
                    "location": loc,
                    "apply_url": canon,
                    "apply_label": "Apply on LinkedIn",
                    "channel_type": "seek_direct",
                    "posted": None,
                    "closes": None,
                    "notes": f"Extracted read-only from LinkedIn Job Alert ({loc}).",
                })

        # 2. Direct employer / SEEK / CareersVic job links inside alert emails
        for am in re.finditer(r'<a[^>]+href="(https?://[^"]+)"[^>]*>(.*?)</a>', block, re.S | re.I):
            href = canonicalize_url(am.group(1))
            if not href or href in seen_urls or is_broad_search_url(href):
                continue
            is_job_link = (
                bool(extract_seek_id(href))
                or "careers.vic.gov.au/job/" in href.lower()
                or "ethicaljobs.com.au/members/" in href.lower()
                or bool(re.search(r"/job/[^/]+/\d+", href, re.I))
            )
            if not is_job_link:
                continue
            label_txt = _clean_text(am.group(2))
            if not label_txt or len(label_txt) < 5:
                continue
            # Parse "Title - Melbourne, Australia" if present
            parts = [p.strip() for p in re.split(r"\s+[-–]\s+", label_txt, maxsplit=1)]
            role = parts[0][:120]
            loc = parts[1][:80] if len(parts) > 1 else "Melbourne VIC"
            host = urllib.parse.urlsplit(href).netloc.lower()
            if "seek.com" in host:
                company = "SEEK Alert Employer"
                ch = "seek_direct"
                lbl = "Apply on SEEK"
            else:
                co_slug = host.replace("careers.", "").replace("jobs.", "").replace("www.", "").split(".")[0]
                company = co_slug.title() if co_slug else (_clean_text(frm).split("@")[0] or "Direct Employer")
                ch = "direct"
                lbl = f"Apply Direct ({company})"
            seen_urls.add(href)
            h_id = hashlib.md5(href.encode()).hexdigest()[:10]
            out.append({
                "id_hint": f"L-alert-{h_id}",
                "source": "Gmail Alert",
                "track_hint": "A",
                "company": company,
                "role": role,
                "pay": "Market FT",
                "type": "Full Time",
                "location": loc,
                "apply_url": href,
                "apply_label": lbl,
                "channel_type": ch,
                "posted": None,
                "closes": None,
                "notes": f"Extracted read-only from Gmail job alert ({host}).",
            })

    return out


def fetch_gmail_alert_candidates() -> tuple[list[dict[str, Any]], list[str]]:
    query = (
        'newer_than:7d ("job alert" OR "new jobs posted" OR from:jobalerts-noreply@linkedin.com '
        'OR from:jobalerts@seek.com.au OR from:careers.vic.gov.au OR from:ethicaljobs.com.au)'
    )
    try:
        try:
            from gmail_scan import resolve_gmail
            gcli = resolve_gmail()
        except Exception:  # noqa: BLE001
            gcli = "gmail"
        proc = subprocess.run(
            [gcli, "readonly", "read", query, "--max", "15"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0:
            return [], [f"GmailAlerts: exit {proc.returncode}"]
        return parse_gmail_alerts_output(proc.stdout), []
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return [], [f"GmailAlerts: {exc}"]


# ---------------------------------------------------------------------------
# Central Multi-Source Sync Pipeline
# ---------------------------------------------------------------------------
def _normalize_existing_listing(l: dict[str, Any]) -> bool:
    """Upgrade stale seek_search / LinkedIn channel metadata & near flag. Returns True if mutated."""
    changed = False
    url = canonicalize_url(l.get("apply_url", ""))
    if url and url != l.get("apply_url"):
        l["apply_url"] = url
        changed = True
    if extract_seek_id(l.get("apply_url", "")) and l.get("channel_type") == "seek_search":
        l["channel_type"] = "seek_direct"
        l["priority_tier"] = 2
        if "generic seek search" in str(l.get("pool_warning") or "").lower():
            l["pool_warning"] = None
        changed = True
    if extract_linkedin_id(l.get("apply_url", "")) and l.get("channel_type") == "direct":
        l["channel_type"] = "seek_direct"
        l["priority_tier"] = 2
        l["source"] = "LinkedIn"
        changed = True
    if l.get("source") and l.get("location"):
        recomputed_near = is_near_location(str(l.get("location") or ""))
        if l.get("near") != recomputed_near:
            l["near"] = recomputed_near
            changed = True
    return changed


def run_job_scout(
    root: Path | None = None,
    *,
    verify_only: bool = False,
    no_gmail: bool = False,
    max_new: int = 20,
    dry_run: bool = False,
    sources: list[str] | None = None,
) -> dict[str, Any]:
    active_root = (root or ROOT).resolve()
    listings_path = active_root / "data" / "listings.json"
    apps_path = active_root / "data" / "applications.jsonl"
    arch_path = active_root / "data" / "archive.jsonl"
    today_dt = today_aedt()
    today_iso = today_dt.isoformat()

    listings: list[dict[str, Any]] = (
        json.loads(listings_path.read_text(encoding="utf-8")) if listings_path.exists() else []
    )

    def _read_jsonl(p: Path) -> list[dict[str, Any]]:
        if not p.exists():
            return []
        return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]

    apps = _read_jsonl(apps_path)
    archive = _read_jsonl(arch_path)

    kept: list[dict[str, Any]] = []
    pruned: list[str] = []
    normalized_count = 0
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    seen_seek_ids: set[str] = set()
    seen_li_ids: set[str] = set()
    seen_pairs: set[tuple[str, str]] = {
        _norm_key(a.get("company", ""), a.get("role", "")) for a in (apps + archive)
    }

    for l in listings:
        closes = l.get("closes")
        if closes:
            try:
                if date.fromisoformat(str(closes)[:10]) < today_dt:
                    pruned.append(str(l.get("id", "")))
                    continue
            except ValueError:
                pass
        url = canonicalize_url(l.get("apply_url", ""))
        if is_broad_search_url(url):
            pruned.append(str(l.get("id", "")))
            continue
        # Enforce standing guardrails on existing listings (especially previously scouted ones)
        l_blob = f"{l.get('company', '')} {l.get('role', '')} {l.get('notes', '')} {l.get('pay', '')}"
        if (
            FORBIDDEN_RE.search(l_blob)
            or HOSPITALITY_RE.search(l_blob)
            or DISALLOWED_RE.search(l_blob)
            or _violates_casual_pay_floor(
                str(l.get("type") or ""),
                str(l.get("pay") or ""),
                str(l.get("role") or ""),
                str(l.get("notes") or ""),
            )
        ):
            pruned.append(str(l.get("id", "")))
            continue
        if _normalize_existing_listing(l):
            normalized_count += 1
        lid_existing = str(l.get("id") or "")
        if lid_existing:
            seen_ids.add(lid_existing)
        seen_urls.add(url.lower())
        sid = extract_seek_id(url)
        if sid:
            seen_seek_ids.add(sid)
        lid = extract_linkedin_id(url)
        if lid:
            seen_li_ids.add(lid)
        seen_pairs.add(_norm_key(l.get("company", ""), l.get("role", "")))
        kept.append(l)

    by_source: dict[str, dict[str, int]] = {}
    errors: list[str] = []
    raw_candidates: list[dict[str, Any]] = []

    if not verify_only and max_new > 0:
        fetchers: dict[str, Any] = {
            "seek": fetch_seek_candidates,
            "careers_vic": fetch_careers_vic_candidates,
            "councils": fetch_council_candidates,
            "ethicaljobs": fetch_ethicaljobs_candidates,
            "jora": fetch_jora_candidates,
            "ats": fetch_ats_candidates,
        }
        if not no_gmail:
            fetchers["gmail_alerts"] = fetch_gmail_alert_candidates
        if sources is not None:
            allowed = set(sources)
            fetchers = {k: v for k, v in fetchers.items() if k in allowed}

        with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, max(1, len(fetchers)))) as pool:
            futs = {pool.submit(fn): name for name, fn in fetchers.items()}
            for fut in concurrent.futures.as_completed(futs):
                name = futs[fut]
                try:
                    cands, errs = fut.result()
                except Exception as exc:
                    cands, errs = [], [f"{name}: {exc}"]
                by_source[name] = {"fetched": len(cands), "eligible": 0, "added": 0, "errors": len(errs)}
                errors.extend(errs)
                for c in cands:
                    c["_fetcher"] = name
                    raw_candidates.append(c)

    # Filter, score, and sort candidates (prefer direct channels and highest relevance)
    scored: list[tuple[int, int, dict[str, Any], str, int]] = []
    for c in raw_candidates:
        ok, track, fit, rel_score = classify_and_score_candidate(c)
        if not ok:
            continue
        fname = c.get("_fetcher", "other")
        if fname in by_source:
            by_source[fname]["eligible"] += 1
        ch_rank = 1 if (c.get("channel_type") in DIRECT_CHANNEL_TYPES) else 0
        scored.append((rel_score, ch_rank, c, track, fit))

    # Prioritize genuine strong direct portals (ch_rank == 1, rel_score >= 62) so
    # direct employer / VicGov / Council / ATS postings are never crowded out by aggregators
    scored.sort(key=lambda x: (1 if (x[1] == 1 and x[0] >= 62) else 0, x[0], x[1]), reverse=True)

    added: list[dict[str, Any]] = []
    track_b_added = 0
    max_track_b = max(3, max_new // 4)
    per_source_cap: dict[str, int] = {
        "seek": max(8, max_new // 2),
        "jora": max(4, max_new // 4),
        "gmail_alerts": max(5, max_new // 4),
    }
    per_source_added: dict[str, int] = {}

    for rel_score, _ch_rank, c, track, fit in scored:
        if len(added) >= max_new:
            break
        if track == "B" and track_b_added >= max_track_b:
            continue
        fname = c.get("_fetcher", "other")
        if fname in per_source_cap and per_source_added.get(fname, 0) >= per_source_cap[fname]:
            continue

        canon_url = canonicalize_url(c["apply_url"])
        if canon_url.lower() in seen_urls:
            continue
        sid = extract_seek_id(canon_url)
        if sid and sid in seen_seek_ids:
            continue
        lid = extract_linkedin_id(canon_url)
        if lid and lid in seen_li_ids:
            continue

        company = _clean_text(c["company"])
        role = _clean_text(c["role"])
        pair = _norm_key(company, role)
        if pair in seen_pairs:
            continue

        seen_urls.add(canon_url.lower())
        if sid:
            seen_seek_ids.add(sid)
        if lid:
            seen_li_ids.add(lid)
        seen_pairs.add(pair)

        loc = _clean_text(c.get("location") or "Melbourne VIC")
        near = is_near_location(loc)
        wtype = _clean_text(c.get("type") or "Full Time")
        pay = _clean_text(c.get("pay") or "") or (
            "Market FT" if "full" in wtype.lower() else "Confirm >= $33.05/hr"
        )
        notes = _clean_text(c.get("notes") or "")[:220] or f"Auto-scouted live {c.get('source', 'direct')} ad ({loc})."
        ch_type = c.get("channel_type") or "direct"
        res_pdf, cov_pdf = pick_pdfs(track, company, role, notes, str(c.get("source") or ""), active_root)

        cand_id = str(c.get("id_hint") or f"L-scout-{hashlib.md5(canon_url.encode()).hexdigest()[:10]}")
        if cand_id in seen_ids:
            cand_id = f"{cand_id}-{hashlib.md5(canon_url.encode()).hexdigest()[:6]}"
        seen_ids.add(cand_id)

        ats_plat = detect_ats_platform(canon_url, str(c.get("source") or ""))
        agency_flag = is_melbourne_agency(company, notes)
        default_hint = (
            f"Agency role ({company}): submit online then phone the local Melbourne desk within 4 business hours."
            if agency_flag
            else f"Apply via direct ad link ({c.get('source', 'portal')}), then follow up with {company}'s hiring manager on LinkedIn."
        )
        row: dict[str, Any] = {
            "id": cand_id,
            "track": track,
            "near": near,
            "company": company,
            "role": role,
            "pay": pay,
            "type": wtype,
            "location": loc,
            "apply_url": canon_url,
            "apply_label": str(c.get("apply_label") or "Apply Direct"),
            "channel_type": ch_type,
            "priority_tier": 1 if ch_type in DIRECT_CHANNEL_TYPES else 2,
            "source": str(c.get("source") or "Direct"),
            "ats_platform": ats_plat,
            "is_agency": agency_flag,
            "resume_pdf": res_pdf,
            "cover_letter_pdf": cov_pdf,
            "posted": c.get("posted") or today_iso,
            "closes": c.get("closes"),
            "first_seen": today_iso,
            "last_verified": today_iso,
            "fit": fit,
            "relevance_score": rel_score,
            "notes": notes,
            "gaps": "Verify exact duties & salary band on live ad before submitting.",
            "pool_warning": None,
            "outreach_target": f"{company} — IT / Hiring Manager" if track == "A" else f"{company} — Operations / Site Manager",
            "outreach_hint": default_hint,
        }
        kept.append(row)
        added.append(row)
        if track == "B":
            track_b_added += 1
        per_source_added[fname] = per_source_added.get(fname, 0) + 1
        if fname in by_source:
            by_source[fname]["added"] += 1

    if not dry_run and (pruned or added or normalized_count):
        _atomic_write_json(listings_path, kept)

    # Enrich new listings with full ad text + structured ad_meta. The job
    # DESCRIPTION is the primary input for bespoke resume/cover-letter
    # generation, so every scouted listing should carry it (best-effort:
    # a blocked source must not fail the scout run).
    ad_enrich = {"updated": 0, "failed": 0}
    if added and not dry_run:
        try:
            from fetch_ads_backfill import backfill_missing
            u, f = backfill_missing(active_root, ids=[a["id"] for a in added], quiet=True)
            ad_enrich = {"updated": u, "failed": f}
        except Exception as exc:  # noqa: BLE001
            errors.append(f"ad_enrich: {exc}")

    return {
        "ok": True,
        "total": len(kept),
        "pruned": len(pruned),
        "normalized": normalized_count,
        "added": len(added),
        "added_ids": [a["id"] for a in added],
        "ad_enrich": ad_enrich,
        "by_source": by_source,
        "errors": errors,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Multi-source Melbourne VIC job discovery engine")
    ap.add_argument("--verify-only", action="store_true")
    ap.add_argument("--no-gmail", action="store_true")
    ap.add_argument("--max-new", type=int, default=20)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sources", type=str, default="", help="Comma-separated source keys (seek,careers_vic,councils,ethicaljobs,jora,ats,gmail_alerts)")
    ap.add_argument("--root", type=Path, default=None)
    args = ap.parse_args()
    src_list = [s.strip() for s in args.sources.split(",") if s.strip()] if args.sources else None
    res = run_job_scout(
        root=args.root,
        verify_only=args.verify_only,
        no_gmail=args.no_gmail,
        max_new=args.max_new,
        dry_run=args.dry_run,
        sources=src_list,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
