"""Cross-source de-duplication for scraped listings.

The same role arrives from SEEK, a LinkedIn alert and a Jora ad with different
`id_hint`s. Without a shared key the queue shows it three times, each with a
different fragment of the ad. This module finds that duplicate and absorbs the
better data into the existing row instead of adding another one.

Conservative by design: it only merges when the **company** matches and the
**role** is (nearly) identical, so "Systems Engineer" and "Network Engineer" at
the same employer stay separate.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

# Higher wins when deciding which URL/channel to keep.
CHANNEL_RANK = {
    "direct": 3,
    "warm": 3,
    "recruiter": 3,
    "referral": 3,
    "seek_direct": 2,
}

_LEGAL_SUFFIX = re.compile(
    r"\b(pty\.?\s*ltd|pty|ltd|limited|inc|llc|plc|group|australia|au)\b\.?",
    re.I,
)
_TITLE_NOISE = re.compile(
    r"\b(immediate\s+start|urgent|asap|contract|permanent|full[\s-]?time|part[\s-]?time|"
    r"temp(?:orary)?|casual|hybrid|remote|on[\s-]?site|ft|pt)\b",
    re.I,
)
_PARENTHETICAL = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")
_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "msclkid", "mc_cid", "mc_eid", "ref", "referrer",
    "source", "spm", "from", "cmpid", "trk", "trackingid", "vjk", "xptdk",
}
_BROAD_LOCALITY = {"melbourne", "cbd", "victoria", "metro", "australia", "region"}
_POSTCODE = re.compile(r"\b(\d{4})\b")
_WORD = re.compile(r"[a-z]{4,}")


def norm_words(value: object) -> str:
    text = str(value or "").lower()
    text = _LEGAL_SUFFIX.sub(" ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def norm_title(value: object) -> str:
    """Role normalisation: drop parentheticals and employment-type noise words."""
    text = _PARENTHETICAL.sub(" ", str(value or ""))
    text = _TITLE_NOISE.sub(" ", text)
    return norm_words(text)


def clean_url(url: object) -> str:
    """Canonical job URL: drop fragment and tracking/affiliate query params."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    raw = raw.split("#", 1)[0]
    base, sep, query = raw.partition("?")
    if sep:
        kept = [
            kv for kv in query.split("&")
            if kv and kv.split("=", 1)[0].lower() not in _TRACKING_PARAMS
        ]
        raw = base + ("?" + "&".join(kept) if kept else "")
    return raw.rstrip("/?")


def role_similarity(a: object, b: object) -> float:
    left, right = norm_title(a), norm_title(b)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    return SequenceMatcher(None, left, right).ratio()


def _locality_tokens(value: object) -> set[str]:
    """Suburb names and postcodes, ignoring 'Melbourne'/'VIC' noise."""
    text = str(value or "").lower()
    tokens = {w for w in _WORD.findall(text) if w not in _BROAD_LOCALITY}
    tokens.update(_POSTCODE.findall(text))
    return tokens


def _locations_compatible(a: object, b: object) -> bool:
    """Unknown locality is compatible; two known, disjoint localities are not."""
    left, right = _locality_tokens(a), _locality_tokens(b)
    if not left or not right:
        return True
    return bool(left & right)


def duplicate_of(
    existing: list[dict],
    candidate: dict,
    *,
    role_threshold: float = 0.9,
    respect_source: bool = True,
) -> dict | None:
    """Return the existing row that represents the same job, if any."""
    company = norm_words(candidate.get("company"))
    role = candidate.get("role")
    if not company or not norm_title(role):
        return None
    hint = str(candidate.get("id_hint") or "")
    source = norm_words(candidate.get("source") or "")
    if not source and hint.startswith("L-"):
        parts = hint.split("-")
        source = norm_words(parts[1] if len(parts) > 1 else "")
    cand_location = candidate.get("location")
    cand_url = clean_url(candidate.get("apply_url"))

    for row in existing:
        if str(row.get("id_hint") or "") == hint or str(row.get("id")) == hint:
            continue  # same source id — the caller's own merge handles it
        row_url = clean_url(row.get("apply_url"))
        if cand_url and row_url and cand_url == row_url:
            return row  # same canonical ad URL, regardless of company formatting
        if norm_words(row.get("company")) != company:
            continue
        if role_similarity(row.get("role"), role) < role_threshold:
            continue
        if respect_source and source:
            row_source = norm_words(row.get("source") or "")
            if not row_source:
                row_hint = str(row.get("id_hint") or "")
                if row_hint.startswith("L-"):
                    row_source = norm_words(row_hint.split("-")[1])
            if row_source and row_source == source:
                continue  # same source, different id: let that scraper decide
        if not _locations_compatible(row.get("location"), cand_location):
            continue  # same title, different site
        return row
    return None


def _rank(channel: object) -> int:
    return CHANNEL_RANK.get(str(channel or "").lower(), 1)


def absorb(row: dict, candidate: dict) -> list[str]:
    """Merge a duplicate candidate into `row`. Returns the fields changed."""
    changed: list[str] = []
    for field in ("pay", "type", "location", "posted", "closes", "notes"):
        new_value = candidate.get(field)
        if new_value in (None, "", [], {}):
            continue
        if not row.get(field):
            row[field] = new_value
            changed.append(field)

    # Descriptions: keep the longest (most complete ad wins).
    new_desc = str(candidate.get("description") or "")
    if len(new_desc) > len(str(row.get("description") or "")):
        row["description"] = new_desc
        changed.append("description")

    # Tags/keywords union (useful when sources classify differently).
    merged_tags = sorted({str(t) for t in (row.get("tags") or [])} | {str(t) for t in (candidate.get("tags") or [])})
    if merged_tags:
        row["tags"] = merged_tags
        changed.append("tags")

    # Keep the most direct application path; remember the rest.
    new_channel = candidate.get("channel_type")
    if _rank(new_channel) > _rank(row.get("channel_type")):
        if candidate.get("apply_url"):
            row["apply_url"] = candidate["apply_url"]
        if candidate.get("apply_label"):
            row["apply_label"] = candidate["apply_label"]
        row["channel_type"] = new_channel
        changed.append("channel_type")

    seen = row.setdefault("also_seen_on", [])
    entry = {
        "source": str(candidate.get("source") or ""),
        "id_hint": str(candidate.get("id_hint") or ""),
        "url": str(candidate.get("apply_url") or ""),
    }
    if entry["id_hint"] and all(s.get("id_hint") != entry["id_hint"] for s in seen):
        seen.append(entry)
        changed.append("also_seen_on")
    return changed
