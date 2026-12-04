#!/usr/bin/env python3
"""Tests for the deterministic fact-attribution gates in bespoke_docs.

These guard the two failure modes that reached real documents before the
gates existed:
  * a verified metric re-attributed to a different employer (87% under
    Australia Post), including invented numbers for roles that have none;
  * the May 2026 - Present gap concealed, or "worked around" by claiming
    consulting/freelancing during it.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import bespoke_docs as bd  # noqa: E402


def _resume(roles: str) -> str:
    return (
        "# Sam Ludwig\n\n"
        "0405 993 245 | sam.ludwig@gmail.com | Melbourne, VIC\n\n"
        "## PROFESSIONAL EXPERIENCE\n\n"
        f"{roles}"
    )


GAP_ENTRY = (
    "### Career Transition & Technical Consolidation\n"
    "2026 – Present\n"
    "- Maintained a live portfolio of diagnostic tooling while pursuing roles.\n\n"
)

EMPIRED = (
    "### Senior Managed Services Engineer – Empired / Capgemini Australia\n"
    "2021 – 2026\n"
    "- Sustained 99.9% uptime for 660,000+ users across 1,000+ site collections.\n\n"
)

AUSTRALIA_POST = (
    "### Technical Systems & Support Specialist – Australia Post\n"
    "2026\n"
    "- Managed end-to-end asset tracking and inventory watermarking.\n\n"
)


class TestMetricAttribution(unittest.TestCase):
    def test_metric_under_its_owner_passes(self):
        probs = bd._check_metric_attribution(EMPIRED)
        self.assertEqual(probs, [])

    def test_metric_moved_to_another_employer_is_rejected(self):
        bad = AUSTRALIA_POST.replace(
            "Managed end-to-end asset tracking",
            "Cut data compilation time 87% and managed end-to-end asset tracking",
        )
        probs = bd._check_metric_attribution(bad)
        self.assertTrue(any("metric misattribution" in p and "87%" in p for p in probs), probs)
        self.assertTrue(any("Australia Post has no verified numeric metrics" in p for p in probs), probs)

    def test_invented_count_is_rejected(self):
        bad = EMPIRED.replace("1,000+ site collections", "1,000+ site collections and 250+ servers")
        probs = bd._check_metric_attribution(bad)
        self.assertTrue(any("unverified metric" in p and "250" in p for p in probs), probs)

    def test_runbooks_belong_to_knosys_not_empired(self):
        bad = EMPIRED.replace(
            "1,000+ site collections.", "1,000+ site collections and authored 30+ runbooks."
        )
        probs = bd._check_metric_attribution(bad)
        self.assertTrue(any("'30' belongs to Knosys" in p for p in probs), probs)

    def test_zero_downtime_belongs_to_st_john_of_god(self):
        bad = EMPIRED.replace(
            "1,000+ site collections.", "1,000+ site collections with zero downtime."
        )
        probs = bd._check_metric_attribution(bad)
        self.assertTrue(any("zerodowntime" in p for p in probs), probs)


class TestGapTreatment(unittest.TestCase):
    def test_missing_gap_entry_is_rejected(self):
        probs = bd._check_gap_treatment(_resume(EMPIRED))
        self.assertTrue(any("missing employment-gap entry" in p for p in probs), probs)

    def test_labelled_gap_entry_passes(self):
        self.assertEqual(bd._check_gap_treatment(_resume(EMPIRED + GAP_ENTRY)), [])

    def test_alternate_track_b_label_is_accepted(self):
        alt = GAP_ENTRY.replace(
            "Career Transition & Technical Consolidation", "Availability & Transition Period"
        )
        self.assertEqual(bd._check_gap_treatment(_resume(EMPIRED + alt)), [])

    def test_gap_worked_around_by_consulting_is_rejected(self):
        bad = GAP_ENTRY.replace(
            "Maintained a live portfolio of diagnostic tooling while pursuing roles.",
            "Worked as a consultant on short-term digital transformation projects.",
        )
        probs = bd._check_gap_treatment(_resume(EMPIRED + bad))
        self.assertTrue(any("gap misrepresentation" in p for p in probs), probs)

    def test_cover_letter_claiming_consulting_is_rejected(self):
        cover = (
            "Acme Health runs a large Microsoft 365 estate. Since May 2026 I have been "
            "consulting on digital transformation projects across Melbourne. Earlier I "
            "sustained 99.9% uptime for 660,000+ users at the Department of Education."
        )
        probs = bd._check_gap_fabrication(cover)
        self.assertTrue(any("consult" in p for p in probs), probs)

    def test_cover_letter_career_transition_framing_passes(self):
        cover = (
            "Acme Health runs a large Microsoft 365 estate. From May 2026 I have been in "
            "Career Transition & Technical Consolidation, keeping my tooling current. "
            "Earlier I sustained 99.9% uptime for 660,000+ users."
        )
        self.assertEqual(bd._check_gap_fabrication(cover), [])


class TestDateFormat(unittest.TestCase):
    def test_year_only_dates_pass(self):
        self.assertEqual(bd._check_year_only_dates(_resume(EMPIRED + GAP_ENTRY)), [])

    def test_month_year_role_dates_are_rejected(self):
        bad = EMPIRED.replace("2021 – 2026", "Dec 2021 – May 2026")
        probs = bd._check_year_only_dates(_resume(bad))
        self.assertTrue(any("month-year date" in p for p in probs), probs)

    def test_gap_entry_may_cite_month(self):
        gap = GAP_ENTRY.replace("2026 – Present", "May 2026 – Present")
        self.assertEqual(bd._check_year_only_dates(_resume(EMPIRED + gap)), [])


if __name__ == "__main__":
    unittest.main()
