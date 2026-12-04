"""Tests for advertised-pay normalisation (scripts/pay_parse.py)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pay_parse  # noqa: E402


def test_hourly_shapes_parse():
    assert pay_parse.hourly_low("$33.05/hr") == 33.05
    assert pay_parse.hourly_low("$33.05 per hour") == 33.05
    assert pay_parse.hourly_low("33.05 p/h") == 33.05
    assert pay_parse.hourly_low("$38.80/hr + super") == 38.80


def test_ranges_return_low_and_high():
    assert pay_parse.parse_hourly("$32 - $36 an hour") == (32.0, 36.0)
    assert pay_parse.parse_hourly("$32–$36/hr") == (32.0, 36.0)


def test_annual_and_daily_never_look_hourly():
    assert pay_parse.parse_hourly("$65,000 + super") == (None, None)
    assert pay_parse.parse_hourly("$65k package per annum") == (None, None)
    assert pay_parse.parse_hourly("$950 per day") == (None, None)
    assert pay_parse.hourly_low("Competitive salary") is None


def test_floor_only_drops_stated_low_rates():
    assert pay_parse.below_floor("$30/hour", 33.05) is True
    assert pay_parse.below_floor("$38.80/hr + super", 33.05) is False
    # Unknown pay must never be dropped on a guess.
    assert pay_parse.below_floor("", 33.05) is False
    assert pay_parse.below_floor("$65,000 + super", 33.05) is False


def test_format_hourly_is_human_readable():
    assert pay_parse.format_hourly("$33.05/hr") == "$33.05/hr"
    assert pay_parse.format_hourly("$32 - $36 an hour") == "$32.00–$36.00/hr"
    assert pay_parse.format_hourly("$65,000 + super") == ""
