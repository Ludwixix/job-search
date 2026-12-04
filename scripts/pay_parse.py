"""Parse advertised pay strings into an hourly range.

Scrapers must apply Sam's casual pay floor at ingest, but ad text is messy:
`$33.05/hr`, `$33.05 per hour`, `33.05 p/h`, `$32 - $36 an hour`, `$65,000 + super`.
Annual salaries must never be mistaken for an hourly rate.
"""
from __future__ import annotations

import re

_ANNUAL_HINTS = re.compile(
    r"per\s+annum|p\.?a\.?\b|annual(?:ly)?|salary|package|\b\d{2,3},?\d{3}\b|\b\d{2,3}\s?k\b",
    re.I,
)
_HOURLY_HINTS = re.compile(r"/\s*h(?:ou)?r?\b|per\s+hour|hourly|p\s*/\s*h\b|\bph\b", re.I)
_RANGE = re.compile(
    r"\$\s*(\d{1,3}(?:\.\d{1,2})?)\s*(?:-|–|to|and)\s*\$?\s*(\d{1,3}(?:\.\d{1,2})?)",
    re.I,
)
_SINGLE = re.compile(r"\$\s*(\d{1,3}(?:\.\d{1,2})?)|\b(\d{1,3}\.\d{2})\b")
_SUPER_ONLY = re.compile(r"\+?\s*super", re.I)


def parse_hourly(text: str | None) -> tuple[float | None, float | None]:
    """Return (low, high) hourly rates, or (None, None) when not an hourly rate.

    A bare amount is only treated as hourly when the text carries an hourly
    hint, or when it is clearly not annual (below $100 and no annual wording).
    """
    raw = str(text or "").strip()
    if not raw:
        return (None, None)
    if _ANNUAL_HINTS.search(raw) and not _HOURLY_HINTS.search(raw):
        return (None, None)

    rng = _RANGE.search(raw)
    if rng:
        low, high = float(rng.group(1)), float(rng.group(2))
        if low > high:
            low, high = high, low
        if low < 100:
            return (low, high)
        return (None, None)

    for match in _SINGLE.finditer(raw):
        value = match.group(1) or match.group(2)
        if not value:
            continue
        rate = float(value)
        if rate >= 100:
            continue  # annual figure or week total, not an hourly rate
        has_hint = bool(_HOURLY_HINTS.search(raw))
        if has_hint or (rate >= 15 and not _ANNUAL_HINTS.search(raw)):
            return (rate, rate)
    return (None, None)


def hourly_low(text: str | None) -> float | None:
    """Lowest advertised hourly rate (used for the ingest pay floor)."""
    low, _ = parse_hourly(text)
    return low


def below_floor(text: str | None, floor: float) -> bool:
    """True only when the ad states an hourly rate below the floor.

    Unknown or annual-only pay returns False: never drop a listing on a guess.
    """
    low = hourly_low(text)
    return low is not None and low < float(floor)


def format_hourly(text: str | None) -> str:
    """Human-readable normalisation, e.g. '$33.05–$36.00/hr' or ''."""
    low, high = parse_hourly(text)
    if low is None:
        return ""
    if high is None or high == low:
        return f"${low:,.2f}/hr"
    return f"${low:,.2f}–${high:,.2f}/hr"
