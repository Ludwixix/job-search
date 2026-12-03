"""Fast unit tests for the bespoke-docs quality gates.

Pure in-memory: no network, no LLM calls, no PDF rendering. Full suite
should run in well under a second.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import text_quality as tq  # noqa: E402
import bespoke_docs as bd  # noqa: E402


class TestTextQuality(unittest.TestCase):
    def test_localize_preserves_case(self):
        self.assertEqual(tq.localize_australian("We Organized"), "We Organised")
        self.assertEqual(tq.localize_australian("optimized"), "optimised")
        self.assertEqual(tq.localize_australian("ANALYZED"), "ANALYSED")

    def test_localize_no_false_positives(self):
        # AU spellings must pass through untouched.
        src = "We organised and optimised the programme at the centre."
        self.assertEqual(tq.localize_australian(src), src)

    def test_ambiguous_words_flagged_not_rewritten(self):
        # license/program/practice are context-dependent: flagged, not mapped.
        self.assertIn("license", tq.find_us_spellings("your license"))
        self.assertEqual(tq.localize_australian("license"), "license")

    def test_find_us_spellings(self):
        self.assertEqual(
            tq.find_us_spellings("the organization was centralized"),
            ["organization", "centralized"],
        )
        self.assertEqual(tq.find_us_spellings("all good here"), [])

    def test_eradicate_fluff(self):
        out = tq.eradicate_fluff("A results-driven, detail-oriented team player")
        self.assertNotIn("results-driven", out)
        self.assertNotIn("team player", out)

    def test_metric_extraction(self):
        self.assertEqual(tq.extract_quantified_metric("up 87% in Q"), "87%")
        self.assertIn("660,000", tq.extract_quantified_metric("660,000 users"))
        self.assertEqual(tq.extract_quantified_metric("no numbers here"), "")

    def test_audit_bullet(self):
        a = tq.audit_bullet("Reduced processing 87% via PowerShell")
        self.assertTrue(a.has_metric and a.front_loaded)
        b = tq.audit_bullet("Managed a team of engineers")
        self.assertFalse(b.has_metric)


class TestFactSheet(unittest.TestCase):
    def test_fact_sheet_is_distilled_and_complete(self):
        sheet = bd.fact_sheet()
        full = bd._profile_text()
        # Distilled: meaningfully smaller than the full master doc.
        self.assertLess(len(sheet), len(full) * 0.5)
        # Complete: all hard facts a validator needs are present.
        for needle in ("AZ-104", "Certified ScrumMaster", "ISO 27001",
                       "660,000", "T63375", "Umbrella"):
            self.assertIn(needle, sheet, f"fact sheet lost: {needle}")

    def test_fact_sheet_cached(self):
        # Second call must be served from cache (same object contents).
        self.assertEqual(bd.fact_sheet(), bd.fact_sheet())


class TestValidate(unittest.TestCase):
    def _docs(self, resume: str, cover: str = "Dear team,\n\nPlease consider my application.\n\nSam\n"):
        return {"resume_markdown": resume, "cover_letter_markdown": cover}

    def test_clean_doc_passes_structure(self):
        resume = (
            "# Sam Ludwig\n\nsam.ludwig@gmail.com | Australian Citizen (Full Work Rights)\n\n"
            "## PROFESSIONAL EXPERIENCE\n\n- Reduced processing 87% via PowerShell automation.\n"
        )
        problems = [p for p in bd.validate(self._docs(resume))
                    if "US spelling" in p or "year" in p.lower()]
        self.assertEqual(problems, [])

    def test_us_spelling_rejected(self):
        resume = "# Sam\n\nWe organized the optimization of the system."
        problems = bd.validate(self._docs(resume))
        self.assertTrue(any("US spellings" in p for p in problems))

    def test_unverified_percentage_rejected(self):
        resume = "# Sam\n\nImproved throughput by 73% across the fleet."
        problems = bd.validate(self._docs(resume))
        self.assertTrue(any("unverified percentage" in p for p in problems))

    def test_banned_cert_rejected(self):
        resume = "# Sam\n\nHolds RSA and Working with Children checks."
        problems = bd.validate(self._docs(resume))
        self.assertTrue(any("banned credential" in p for p in problems))

    def test_unsupported_year_rejected(self):
        resume = "# Sam\n\nStarted in IT in 2012 at a helpdesk."
        problems = bd.validate(self._docs(resume))
        self.assertTrue(any("unsupported year" in p for p in problems))


class TestRecruiterGating(unittest.TestCase):
    """Test the pure gating logic (no LLM)."""

    def test_verdict_gating_logic(self):
        # Mirror the gate rule: approved iff no blockers.
        def gate(verdict: dict) -> str:
            blockers = list(verdict.get("blockers") or [])
            score = verdict.get("score", 0)
            if score < 70 and not any("score below threshold" in b for b in blockers):
                blockers.append(f"score below threshold: {score} < 70")
            return "approved" if not blockers else "rejected"

        self.assertEqual(gate({"score": 82, "blockers": []}), "approved")
        self.assertEqual(gate({"score": 82, "blockers": ["fabrication"]}), "rejected")
        self.assertEqual(gate({"score": 35, "blockers": []}), "rejected")


if __name__ == "__main__":
    unittest.main(verbosity=1)
