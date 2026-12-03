#!/usr/bin/env python3
"""Deterministic text-quality helpers for generated documents.

Ported from the job-dashboard monorepo (Ludwixix/job-dashboard,
backend/src/job_dashboard/semantic_tailoring.py) and adapted to this
workspace's conventions:

- localize_australian(): US -> Australian spelling normalisation with
  capitalisation preservation. Used as a post-pass on generated resumes and
  cover letters before validation, and as a validator signal.
- eradicate_fluff(): strips subjective corporate buzzwords. The banned-phrase
  list in bespoke_docs.SLOP_PATTERNS *rejects* documents containing slop;
  this function is available for a soft-fix pass where rewriting is preferred
  over rejection.
- extract_quantified_metric(): pulls the first quantified metric from a
  bullet, used by the recruiter agent to check "every bullet carries a
  scale/volume/SLA outcome".

Pure stdlib, no I/O, safe to import from any script.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

# US -> Australian English. "program" only maps for the software sense per
# the master resume rules (program [software] / programme [initiative]), so
# it is intentionally NOT in this map to avoid wrong rewrites; the writer
# prompt handles that nuance.
AU_SPELLING_MAP = {
    "organize": "organise",
    "organized": "organised",
    "organizing": "organising",
    "organization": "organisation",
    "organizations": "organisations",
    "organizational": "organisational",
    "prioritize": "prioritise",
    "prioritized": "prioritised",
    "prioritizing": "prioritising",
    "prioritization": "prioritisation",
    "analyze": "analyse",
    "analyzed": "analysed",
    "analyzing": "analysing",
    "analyzer": "analyser",
    "utilize": "utilise",
    "utilized": "utilised",
    "utilizing": "utilising",
    "utilization": "utilisation",
    "optimize": "optimise",
    "optimized": "optimised",
    "optimizing": "optimising",
    "optimization": "optimisation",
    "centralize": "centralise",
    "centralized": "centralised",
    "centralizing": "centralising",
    "standardize": "standardise",
    "standardized": "standardised",
    "standardizing": "standardising",
    "customize": "customise",
    "customized": "customised",
    "customizing": "customising",
    "behavior": "behaviour",
    "behaviors": "behaviours",
    "behavioral": "behavioural",
    "center": "centre",
    "centers": "centres",
    "centered": "centred",
    "color": "colour",
    "defense": "defence",
    "fulfill": "fulfil",
    "fulfilled": "fulfilled",
    "fulfillment": "fulfilment",
    "enrollment": "enrolment",
    "enrolled": "enrolled",
    "specialize": "specialise",
    "specialized": "specialised",
    "specializing": "specialising",
    "summarize": "summarise",
    "summarized": "summarised",
    "recognize": "recognise",
    "recognized": "recognised",
    "minimize": "minimise",
    "maximize": "maximise",
    "emphasize": "emphasise",
}

# Words where a naive map would be wrong; flagged for human/LLM fix instead.
AMBIGUOUS_US = ("license", "program", "practice")

FLUFF_PATTERNS = [
    re.compile(r"\bresults[- ]driven\b", re.IGNORECASE),
    re.compile(r"\bteam player\b", re.IGNORECASE),
    re.compile(r"\bdetail[- ]oriented\b", re.IGNORECASE),
    re.compile(r"\bhardworking\b", re.IGNORECASE),
    re.compile(r"\bgo[- ]getter\b", re.IGNORECASE),
    re.compile(r"\bthink outside the box\b", re.IGNORECASE),
    re.compile(r"\bhit the ground running\b", re.IGNORECASE),
    re.compile(r"\bself[- ]starter\b", re.IGNORECASE),
    re.compile(r"\bwear(?:ing)? (?:many|multiple) hats\b", re.IGNORECASE),
    re.compile(r"\bvalue[- ]add(?:ed|ing)?\b", re.IGNORECASE),
]

# Numbers, percentages, dollar values, or scale indicators.
_METRIC_RE = re.compile(
    r"(\$\s*[\d,]+(?:\.\d+)?\s*[kKmMbB]?"
    r"|\b\d+(?:\.\d+)?%"
    r"|\b\d{1,3}(?:,\d{3})+\b"
    r"|\b\d+\+?\s*(?:users|sites|servers|endpoints|nodes|tickets|hours?|min(?:s|utes?)?|"
    r"days?|weeks?|months?|years?|engineers?|people|clinicians?|post offices?|"
    r"site collections|escalations|incidents|runbooks|intranets)\b)",
    re.IGNORECASE,
)


def find_us_spellings(text: str) -> list[str]:
    """Return US spellings present in text (including ambiguous ones)."""
    found: list[str] = []
    for us in list(AU_SPELLING_MAP) + list(AMBIGUOUS_US):
        if re.search(rf"\b{re.escape(us)}\b", text, re.IGNORECASE):
            found.append(us)
    return found


def localize_australian(text: str) -> str:
    """Convert US spellings to Australian English, preserving case."""
    result = text

    def _repl(match: re.Match) -> str:
        w = match.group(0)
        au = AU_SPELLING_MAP[w.lower()]
        if w.isupper():
            return au.upper()
        if w.istitle():
            return au.capitalize()
        return au

    for us in AU_SPELLING_MAP:
        pattern = re.compile(rf"\b{re.escape(us)}\b", re.IGNORECASE)
        result = pattern.sub(_repl, result)
    return result


def eradicate_fluff(text: str) -> str:
    """Strip subjective corporate buzzwords from narrative text."""
    cleaned = text
    for pattern in FLUFF_PATTERNS:
        cleaned = pattern.sub("", cleaned)
    cleaned = re.sub(r",\s*,", ",", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned.strip()


def extract_quantified_metric(text: str) -> str:
    """Extract the first quantified metric from text, or '' if none."""
    match = _METRIC_RE.search(text)
    return match.group(0).strip() if match else ""


@dataclass
class AnchoredAchievement:
    """Outcome-driven achievement bullet diagnostic."""
    original: str
    has_metric: bool
    metric: str
    front_loaded: bool  # metric within first ~6 words (F-pattern scan)
    us_spellings: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def audit_bullet(bullet: str) -> AnchoredAchievement:
    """Audit one bullet for metric presence, front-loading and US spellings."""
    metric = extract_quantified_metric(bullet)
    words = bullet.split()
    prefix = " ".join(words[:6])
    front_loaded = bool(re.search(r"\d|%", prefix)) if prefix else False
    return AnchoredAchievement(
        original=bullet.strip(),
        has_metric=bool(metric),
        metric=metric,
        front_loaded=front_loaded,
        us_spellings=find_us_spellings(bullet),
    )
