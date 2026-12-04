#!/usr/bin/env python3
"""Pure-stdlib semantic & weighted ATS matcher (Resume2Vec-inspired + Professor Finch Gap Analysis).

Implements:
  - Overlapping sliding-window chunking (default 900 chars, 150-char overlap)
  - Concept-normalized semantic vector cosine similarity (handles domain synonyms
    such as Azure AD <-> Entra ID, MDM <-> Intune, ITSM <-> ITIL/ServiceNow,
    Structured Cabling <-> Cat6/Fibre/ACMA, etc.)
  - 5-Dimension Weighted ATS Rubric (40% keyword/semantic, 25% title alignment,
    15% experience recency, 15% achievement/scale quality, 5% credentials)
  - Professor Alistair Finch Phase 1 Strategic Gap Analysis (aligned concepts,
    missing keywords, knockout risks, recommended resume & file format)

CLI:
    python3 scripts/semantic_matcher.py --jd <path_or_text> --resume <path> [--json]
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

# Domain concept taxonomy mapping synonymous phrases to canonical semantic concepts.
# Grounded in Sam Ludwig's verified Track A (Cloud/M365/IT/Field) & Track B (Ops/Logistics) stack.
CONCEPT_GROUPS: dict[str, tuple[str, ...]] = {
    "microsoft_365": (
        "microsoft 365", "m365", "office 365", "o365", "exchange online",
        "sharepoint online", "microsoft teams", "onedrive", "m365 administration",
    ),
    "entra_id_iam": (
        "entra id", "microsoft entra", "azure ad", "azure active directory",
        "active directory", "identity and access", "iam", "conditional access",
        "rbac", "sso", "single sign-on", "mfa", "privileged identity", "pim",
    ),
    "intune_endpoint": (
        "intune", "microsoft intune", "endpoint manager", "endpoint administrator",
        "endpoint", "mem", "mdm", "sccm", "mecm", "autopilot", "windows 11",
        "windows 10", "soes", "soe", "device management", "endpoint rollout",
        "desktop deployment",
    ),
    "azure_cloud": (
        "azure", "az-900", "azure fundamentals", "cloud infrastructure",
        "cloud operations", "cloud support", "virtual machines", "hybrid cloud",
        "microsoft cloud",
    ),
    "automation_scripting": (
        "powershell", "powershell 7", "scripting", "automation", "graph api",
        "microsoft graph", "bash", "python", "runbook", "workflow automation",
    ),
    "itsm_itil": (
        "itil", "itil 4", "itsm", "servicenow", "jira", "incident management",
        "problem management", "change management", "sla", "escalation",
        "service desk", "level 2", "level 3", "l2", "l3", "tier 2", "tier 3",
    ),
    "security_compliance": (
        "iso 27001", "essential 8", "essential eight", "defender",
        "microsoft defender", "purview", "cyber security", "cybersecurity",
        "security operations", "vulnerability", "patching", "compliance",
    ),
    "networking_cabling": (
        "acma", "open cabler", "structured cabling", "cat6", "cat6a", "fibre",
        "fiber", "optical fibre", "coaxial", "cctv", "access control", "bms",
        "hvac controls", "av ", "audio visual", "rack", "patch panel", "lan",
        "wan", "wi-fi", "wifi", "tcp/ip", "dns", "dhcp", "switching", "field tech",
        "field technician", "telecommunications", "telecoms",
    ),
    "agile_delivery": (
        "scrum", "csm", "agile", "kanban", "sprint", "stakeholder",
        "project delivery", "rollout", "migration", "cutover",
    ),
    "enterprise_scale": (
        "enterprise", "government", "education", "healthcare", "clinical",
        "hospital", "public sector", "vps", "aps", "council", "university",
        "multi-site", "large-scale", "tenancy",
    ),
    "logistics_operations": (
        "warehouse", "warehousing", "logistics", "inventory", "asset tracking",
        "asset management", "dispatch", "pick pack", "stocktake", "receiving",
        "courier", "delivery driver", "parcel delivery", "goods delivery",
        "fleet delivery", "warehouse operations", "logistics operations",
        "operations coordinator", "storeperson", "supply chain",
    ),
    "whs_tickets": (
        "white card", "cpccwhs101", "ohs", "whs", "safety", "construction",
        "driver licence", "driver license", "drivers licence", "full licence",
        "manual licence", "own vehicle", "clean driving",
    ),
    "work_rights": (
        "australian citizen", "full work rights", "unrestricted work rights",
        "citizenship", "permanent resident", "eligible to work in australia",
    ),
}

# Verified credentials / knockouts for Sam Ludwig (strictly aligned with master_profile.md).
UNHELD_KNOCKOUT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("WWCC / Working With Children Check", re.compile(r"\b(?:WWCC|working\s+with\s+children)\b", re.I)),
    ("RSA required", re.compile(r"\b(?:RSA|responsible\s+service\s+of\s+alcohol)\b", re.I)),
    ("AGSVA Security Clearance (NV1/NV2/Baseline)", re.compile(r"\b(?:NV1|NV2|AGSVA|Baseline\s+clearance|Positive\s+Vetting)\b", re.I)),
    ("Forklift (LF/LO) Licence", re.compile(r"\b(?:forklift\s+licen[cs]e|LF\s+licen[cs]e|LO\s+licen[cs]e)\b", re.I)),
    ("Heavy Vehicle (MR/HR/HC/MC) Licence", re.compile(r"\b(?:MR|HR|HC|MC)\s+(?:truck\s+)?licen[cs]e\b", re.I)),
    ("A-Grade Electrician / Electrical Licence", re.compile(r"\b(?:A[- ]Grade\s+electrician|electrical\s+licen[cs]e|licensed\s+electrician)\b", re.I)),
]

VERIFIED_TITLES: tuple[str, ...] = (
    "systems engineer",
    "cloud engineer",
    "m365 engineer",
    "modern workplace engineer",
    "endpoint administrator",
    "systems administrator",
    "desktop support",
    "service desk analyst",
    "it support",
    "support engineer",
    "field technician",
    "field support",
    "rollout technician",
    "communications technician",
    "cabling technician",
    "ict support",
    "operations",
    "logistics",
    "warehouse",
    "storeperson",
    "delivery driver",
    "asset coordinator",
)

STOPWORDS: frozenset[str] = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "you", "your",
    "will", "our", "have", "has", "was", "were", "been", "being", "into", "over",
    "across", "about", "more", "than", "also", "such", "their", "they", "them",
    "within", "including", "using", "work", "working", "role", "position", "team",
    "experience", "skills", "ability", "strong", "excellent", "good", "must",
    "should", "would", "could", "able", "well", "high", "new", "all", "any",
    "not", "but", "can", "who", "what", "when", "where", "how", "per", "via",
    "etc", "may", "one", "two", "day", "days", "week", "year", "years",
    # Corporate filler that inflates keyword-gap counts without being real
    # requirements (caused false 'low JD alignment' rejections).
    "join", "joining", "opportunity", "exciting", "looking", "seeking",
    "candidate", "applicants", "successful", "ideal", "key", "core",
    "support", "provide", "providing", "ensure", "ensuring", "help", "helping",
    "various", "range", "wide", "level", "levels", "environment", "environments",
    "based", "location", "located", "melbourne", "sydney", "australia",
    "australian", "benefits", "salary", "package", "apply", "application",
    "applications", "contact", "please", "click", "here", "read", "more",
    "full", "time", "part", "casual", "permanent", "contract", "role's",
})

DOCX_PREFERRED_ATS: frozenset[str] = frozenset({
    "workday", "taleo", "successfactors", "pageup", "jobadder", "bullhorn", "greenhouse",
})

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9+#.-]{1,}")
_METRIC_RE = re.compile(
    r"(?:\b\d[\d,]*(?:\.\d+)?\s*(?:%|k\b|m\b|\+|users|endpoints|devices|sites|tickets|sla|hours|days|weeks|months|years)|"
    r"\$\d[\d,]*(?:\.\d+)?[km]?)",
    re.I,
)


def chunk_text(text: str, size: int = 900, overlap: int = 150) -> list[str]:
    """Split text into overlapping sliding-window chunks (default 900 chars, 150 overlap)."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return []
    if size <= 0:
        raise ValueError("chunk size must be positive")
    if overlap < 0 or overlap >= size:
        raise ValueError("overlap must satisfy 0 <= overlap < size")
    if len(cleaned) <= size:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    n = len(cleaned)
    while start < n:
        end = min(n, start + size)
        # Snap cleanly to a word boundary when possible without losing >80 chars
        if end < n:
            ws = cleaned.rfind(" ", start + max(1, size - 80), end + 1)
            if ws > start:
                end = ws
        chunk = cleaned[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= n:
            break
        # Advance relative to actual `end` so word-boundary snapback never drops text
        start = max(start + 1, end - overlap)
    return chunks


def extract_concepts(text: str) -> Counter[str]:
    """Map free text into canonical semantic concept frequencies."""
    low = f" {(text or '').lower()} "
    counts: Counter[str] = Counter()
    for concept, phrases in CONCEPT_GROUPS.items():
        hits = 0
        for phrase in phrases:
            # Word-boundary aware matching for short acronyms
            if len(phrase.strip()) <= 4:
                hits += len(re.findall(rf"(?<![a-z0-9]){re.escape(phrase.strip())}(?![a-z0-9])", low))
            else:
                hits += low.count(phrase)
        if hits > 0:
            counts[concept] = hits
    return counts


def extract_keywords(text: str) -> Counter[str]:
    """Extract normalized non-stopword lexical tokens."""
    tokens = _WORD_RE.findall((text or "").lower())
    return Counter(t for t in tokens if t not in STOPWORDS and len(t) >= 2)


def _vectorize(text: str) -> Counter[str]:
    """Build hybrid lexical + concept vector (concepts weighted 2.5x for semantic recall)."""
    vec: Counter[str] = Counter()
    for tok, cnt in extract_keywords(text).items():
        vec[f"tok:{tok}"] += float(cnt)
    for concept, cnt in extract_concepts(text).items():
        vec[f"concept:{concept}"] += float(cnt) * 2.5
    return vec


def cosine_similarity(vec_a: Counter[str], vec_b: Counter[str]) -> float:
    """Compute cosine similarity in [0.0, 1.0] between two non-negative sparse vectors."""
    if not vec_a or not vec_b:
        return 0.0
    common = set(vec_a.keys()) & set(vec_b.keys())
    if not common:
        return 0.0
    dot = sum(vec_a[k] * vec_b[k] for k in common)
    norm_a = math.sqrt(sum(v * v for v in vec_a.values()))
    norm_b = math.sqrt(sum(v * v for v in vec_b.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (norm_a * norm_b)))


def chunked_semantic_similarity(jd_text: str, resume_text: str, size: int = 900, overlap: int = 150) -> float:
    """Compute sliding-window semantic cosine similarity (whole-doc + best-window blend)."""
    if not (jd_text or "").strip() or not (resume_text or "").strip():
        return 0.0
    whole_sim = cosine_similarity(_vectorize(jd_text), _vectorize(resume_text))
    jd_chunks = chunk_text(jd_text, size=size, overlap=overlap)
    res_chunks = chunk_text(resume_text, size=size, overlap=overlap)
    if len(jd_chunks) == 1 and len(res_chunks) == 1:
        return whole_sim
    jd_vecs = [_vectorize(c) for c in jd_chunks]
    res_vecs = [_vectorize(c) for c in res_chunks]
    best_per_jd = [max(cosine_similarity(jv, rv) for rv in res_vecs) for jv in jd_vecs]
    avg_best = sum(best_per_jd) / len(best_per_jd)
    return round(0.55 * whole_sim + 0.45 * avg_best, 4)


def detect_knockout_risks(jd_text: str) -> list[str]:
    """Identify mandatory credential / clearance knockouts that Sam does not hold."""
    if not jd_text:
        return []
    risks: list[str] = []
    for label, rx in UNHELD_KNOCKOUT_PATTERNS:
        if rx.search(jd_text):
            risks.append(label)
    return risks


def _score_title_alignment(jd_text: str, resume_text: str = "", role_title: str = "") -> float:
    target = (role_title or jd_text[:220]).lower().strip()
    if not target:
        return 0.5
    res_low = (resume_text or "").lower()
    if not res_low.strip():
        return 0.0

    # Exact target title match inside resume
    if role_title and role_title.strip().lower() in res_low:
        return 1.0

    # Check if a verified title matches BOTH the target and the resume
    target_titles = [t for t in VERIFIED_TITLES if t in target]
    if target_titles and any(t in res_low for t in target_titles):
        return 1.0

    # Token overlap between target title and resume text
    target_tokens = set(_WORD_RE.findall(target)) - STOPWORDS
    res_tokens = set(_WORD_RE.findall(res_low)) - STOPWORDS
    if not target_tokens:
        return 0.4
    direct_overlap = len(target_tokens & res_tokens)
    overlap_ratio = direct_overlap / len(target_tokens)
    if direct_overlap >= 3 or overlap_ratio >= 0.75:
        return 0.95
    if direct_overlap >= 2 or overlap_ratio >= 0.5:
        return 0.8
    if direct_overlap == 1:
        # Boost slightly if the target is a verified title AND resume shares domain concepts
        if target_titles and (set(extract_concepts(target)) & set(extract_concepts(res_low))):
            return 0.75
        return 0.55
    # Zero direct title token overlap: check semantic concept overlap between target & resume
    if set(extract_concepts(target)) & set(extract_concepts(res_low)):
        return 0.45
    return 0.1


def _score_recency_duration(resume_text: str) -> float:
    low = (resume_text or "").lower()
    if not low.strip():
        return 0.0
    has_present = "present" in low or "2026" in low
    has_6plus = bool(
        re.search(
            r"(?<![a-z0-9])(?:6\+|8\+|six\+|eight\+|2020\s*[–\-]\s*2021|2021\s*[–\-]\s*present)(?![a-z0-9])",
            low,
        )
    )
    if has_present and has_6plus:
        return 1.0
    if has_present or has_6plus:
        return 0.75
    return 0.5


def _score_achievement_quality(resume_text: str) -> float:
    if not (resume_text or "").strip():
        return 0.0
    metrics = _METRIC_RE.findall(resume_text)
    if len(metrics) >= 6:
        return 1.0
    if len(metrics) >= 3:
        return 0.8
    if len(metrics) >= 1:
        return 0.55
    return 0.25


def _score_credentials(jd_text: str, resume_text: str, knockout_risks: list[str]) -> float:
    if knockout_risks:
        return 0.2
    jd_concepts = extract_concepts(jd_text)
    res_concepts = extract_concepts(resume_text)
    cred_keys = ("azure_cloud", "itsm_itil", "security_compliance", "networking_cabling", "whs_tickets", "work_rights")
    needed = [k for k in cred_keys if k in jd_concepts]
    if not needed:
        return 1.0
    matched = sum(1 for k in needed if k in res_concepts)
    return round(matched / len(needed), 3)


def strategic_gap_analysis(
    jd_text: str,
    resume_text: str,
    *,
    role_title: str = "",
    ats_platform: str = "",
    track: str = "A",
) -> dict[str, Any]:
    """Run Doc 2 5-Dimension Weighted ATS Match + Doc 3 Professor Finch Phase 1 Gap Analysis."""
    sim = chunked_semantic_similarity(jd_text, resume_text)
    jd_concepts = extract_concepts(jd_text)
    res_concepts = extract_concepts(resume_text)

    aligned_concepts = sorted(set(jd_concepts.keys()) & set(res_concepts.keys()))
    missing_concepts = sorted(set(jd_concepts.keys()) - set(res_concepts.keys()))

    # High-signal lexical gaps (top JD tokens absent from resume)
    jd_kw = extract_keywords(jd_text)
    res_kw = extract_keywords(resume_text)
    missing_keywords = [
        tok for tok, _ in jd_kw.most_common(40)
        if tok not in res_kw and len(tok) >= 3
    ][:10]

    knockout_risks = detect_knockout_risks(jd_text)

    # 5-Dimension Weighted ATS Rubric (Doc 2): 40 / 25 / 15 / 15 / 5
    concept_recall = (len(aligned_concepts) / len(jd_concepts)) if jd_concepts else sim
    kw_sem_ratio = min(1.0, 0.55 * sim + 0.45 * concept_recall)
    title_ratio = _score_title_alignment(jd_text, resume_text, role_title=role_title)
    recency_ratio = _score_recency_duration(resume_text)
    achieve_ratio = _score_achievement_quality(resume_text)
    cred_ratio = _score_credentials(jd_text, resume_text, knockout_risks)

    breakdown = {
        "keyword_semantic_40": round(kw_sem_ratio * 40.0, 1),
        "title_alignment_25": round(title_ratio * 25.0, 1),
        "experience_recency_15": round(recency_ratio * 15.0, 1),
        "achievement_quality_15": round(achieve_ratio * 15.0, 1),
        "credentials_5": round(cred_ratio * 5.0, 1),
    }
    overall_score = int(round(sum(breakdown.values())))
    if knockout_risks:
        overall_score = max(0, overall_score - 15 * len(knockout_risks))

    # Format recommendation (Doc 3 Section 2.4 + Doc 1 DOCX vs PDF parsing accuracy)
    recommended_resume_format = (
        "Combination (Hybrid)" if track.upper() == "B" or len(aligned_concepts) < 2
        else "Reverse-Chronological"
    )
    plat = (ats_platform or "").lower().strip()
    recommended_file_format = (
        "DOCX (98% ATS parse accuracy — legacy/enterprise ATS)"
        if plat in DOCX_PREFERRED_ATS
        else "Text-based A4 PDF (or DOCX if Word requested)"
    )

    return {
        "overall_score": max(0, min(100, overall_score)),
        "cosine_similarity": round(sim, 3),
        "breakdown": breakdown,
        "aligned_concepts": [c.replace("_", " ") for c in aligned_concepts],
        "missing_concepts": [c.replace("_", " ") for c in missing_concepts],
        "missing_keywords": missing_keywords,
        "knockout_risks": knockout_risks,
        "recommended_resume_format": recommended_resume_format,
        "recommended_file_format": recommended_file_format,
    }


def score_listing_semantic(listing: dict[str, Any], profile_text: str) -> dict[str, Any]:
    """Compute a concise, glass-box semantic match summary for a dashboard listing."""
    desc = str(listing.get("jd_text") or listing.get("description") or "").strip()
    meta_blob = " ".join(
        str(listing.get(k) or "")
        for k in ("role", "company", "notes", "gaps", "type", "location", "source")
    ).strip()
    # Score against the REAL ad body when we have it (full JD), not just the
    # thin metadata blob. Falls back to metadata when no description exists.
    jd_blob = (meta_blob + " " + desc[:8000]).strip() if desc else meta_blob
    analysis = strategic_gap_analysis(
        jd_blob,
        profile_text,
        role_title=str(listing.get("role") or ""),
        ats_platform=str(listing.get("ats_platform") or ""),
        track=str(listing.get("track") or "A"),
    )
    return {
        "score": analysis["overall_score"],
        "cosine": analysis["cosine_similarity"],
        "matched": analysis["aligned_concepts"][:5],
        "gaps": analysis["missing_concepts"][:4],
        "knockout_count": len(analysis["knockout_risks"]),
        "docx_preferred": str(listing.get("ats_platform") or "").lower().strip() in DOCX_PREFERRED_ATS,
        "file_hint": analysis["recommended_file_format"],
        "resume_format": analysis["recommended_resume_format"],
        "breakdown": analysis["breakdown"],
    }


def extract_docx_text(path: Path) -> str:
    """Extract linear paragraph text from an OOXML .docx file using pure stdlib."""
    with zipfile.ZipFile(path) as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paras: list[str] = []
    for p in root.iter(f"{ns}p"):
        txt = "".join(t.text or "" for t in p.iter(f"{ns}t")).strip()
        if txt:
            paras.append(txt)
    return "\n".join(paras)


def read_document_text(path: Path) -> str:
    """Read text from .md/.txt, .docx, or .pdf files cleanly."""
    suf = path.suffix.lower()
    if suf == ".docx":
        return extract_docx_text(path)
    if suf == ".pdf":
        try:
            from scripts import guardrail_check
        except ImportError:
            import guardrail_check  # type: ignore[no-redef]
        return guardrail_check.extract_pdf_text(path.read_bytes())
    return path.read_text(encoding="utf-8", errors="replace")


def _read_arg_text(value: str) -> str:
    if not value or "\n" in value or len(value) > 240:
        return value
    try:
        p = Path(value)
        if p.is_file():
            return read_document_text(p)
    except OSError:
        return value
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Weighted Semantic ATS Matcher & Strategic Gap Analysis")
    parser.add_argument("--jd", required=True, help="Job description file path or raw text")
    parser.add_argument("--resume", required=True, help="Resume markdown/text/docx/pdf file path")
    parser.add_argument("--title", default="", help="Optional target job title")
    parser.add_argument("--ats", default="", help="Optional ATS platform name (workday, pageup, greenhouse, etc.)")
    parser.add_argument("--track", default="A", choices=["A", "B"], help="Application track (A or B)")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    args = parser.parse_args(argv)

    jd_text = _read_arg_text(args.jd)
    res_path = Path(args.resume)
    if not res_path.is_file():
        print(f"ERROR: resume file not found: {res_path}", file=sys.stderr)
        return 1
    resume_text = read_document_text(res_path)

    result = strategic_gap_analysis(
        jd_text,
        resume_text,
        role_title=args.title,
        ats_platform=args.ats,
        track=args.track,
    )
    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        print(f"ATS Semantic Match Score: {result['overall_score']}/100 (cosine={result['cosine_similarity']})")
        b = result["breakdown"]
        print(
            f"  Breakdown: Keywords/Semantic {b['keyword_semantic_40']}/40 | "
            f"Title {b['title_alignment_25']}/25 | Recency {b['experience_recency_15']}/15 | "
            f"Achievements {b['achievement_quality_15']}/15 | Credentials {b['credentials_5']}/5"
        )
        print(f"  Aligned Concepts: {', '.join(result['aligned_concepts']) or 'none'}")
        print(f"  Missing Concepts: {', '.join(result['missing_concepts']) or 'none'}")
        print(f"  Top Missing JD Terms: {', '.join(result['missing_keywords'][:8]) or 'none'}")
        if result["knockout_risks"]:
            print(f"  KNOCKOUT RISKS: {', '.join(result['knockout_risks'])}")
        print(f"  Recommended Format: {result['recommended_resume_format']} | {result['recommended_file_format']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
