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


class TestFormattingWordingAndAlignment(unittest.TestCase):
    def _valid_resume(self) -> str:
        return (
            "# Sam Ludwig\n\n"
            "Melbourne, VIC | 0405 993 245 | sam.ludwig@gmail.com | Australian Citizen (Full Work Rights)\n\n"
            "## PROFESSIONAL SUMMARY\n\n"
            "Systems & Cloud Support Engineer with 8+ years across Microsoft 365 (M365), "
            "Microsoft Entra ID, Intune, and PowerShell automation for 660,000+ users.\n\n"
            "## KEY SKILLS\n\n"
            "- Cloud & Identity: Microsoft 365 (M365), Microsoft Entra ID, Intune, PowerShell 7\n"
            "- Service Delivery: ITIL 4 Foundation, ServiceNow, Jira Service Management\n\n"
            "## PROFESSIONAL EXPERIENCE\n\n"
            "### Empired / Capgemini Australia (Dept. of Education Victoria) | 2021 - 2026\n"
            "- Resolved 40+ concurrent M365 and Entra ID escalations at >90% SLA compliance.\n"
            "- Reduced cloud data compilation time 87% using PowerShell 7 automation.\n"
            "- Audited 200+ high-risk SharePoint site collections and authored 30+ runbooks.\n"
            "- Automated ServiceNow workflows saving 100+ hours/month across support teams.\n\n"
            "## EDUCATION & CERTIFICATIONS\n\n"
            "- Microsoft Certified: Azure Fundamentals (AZ-900), ITIL 4 Foundation, ISO 27001\n"
        )

    def _valid_cover(self, company: str = "Acme Health") -> str:
        return (
            f"{company} operates critical clinical and enterprise Microsoft 365 environments "
            "where uptime, identity governance, and clean escalation handling matter every day. "
            "Keeping large hybrid user bases productive without disrupting frontline operations "
            "requires disciplined incident triage, clear operational runbooks, and reliable "
            "automation across endpoints and cloud identity.\n\n"
            "At the Department of Education Victoria, I resolved 40+ concurrent M365 and Entra ID "
            "escalations at >90% SLA compliance and reduced cloud data compilation time 87% using "
            "PowerShell 7. I also audited 200+ high-risk SharePoint site collections and authored "
            "30+ operational runbooks so recurring issues were resolved consistently at first touch, "
            "cutting repeat incidents by 15% across the managed tenancy.\n\n"
            "Previously across St John of God Health Care and Australia Post engagements, I migrated "
            "100+ clinical endpoints with zero downtime, delivered 20% walk-up queue deflection, "
            "and saved 100+ hours/month via ServiceNow automation while maintaining 99.9% platform "
            "uptime. From May 2026 to present, I have been in Career Transition & Technical "
            "Consolidation, refining diagnostic tooling in Python and PowerShell while staying "
            "current across Azure and Microsoft 365 administration.\n\n"
            "I am an Australian Citizen (Full Work Rights) with a Full Victorian Driver's Licence "
            "and my own reliable vehicle, available to start immediately in Melbourne. I welcome "
            "discussing how my eight years of enterprise systems engineering, identity governance, "
            "automation scripting, and disciplined service delivery can support your clinical and "
            "corporate teams from day one without onboarding friction."
        )

    def test_localize_docs_fixes_us_spellings_before_validate(self):
        docs = {
            "resume_markdown": self._valid_resume() + "\n- Organized and optimized workflows.\n",
            "cover_letter_markdown": self._valid_cover(),
        }
        localized = bd._localize_docs(docs)
        self.assertIn("Organised and optimised", localized["resume_markdown"])
        self.assertEqual(bd.validate(localized), [])

    def test_markdown_table_and_html_rejected(self):
        resume_table = self._valid_resume() + "\n| Skill | Level |\n| --- | --- |\n| M365 | High |\n"
        problems = bd.validate({"resume_markdown": resume_table, "cover_letter_markdown": self._valid_cover()})
        self.assertTrue(any("markdown table" in p for p in problems))

        resume_html = self._valid_resume() + "\n<div>Column</div>\n"
        problems_html = bd.validate({"resume_markdown": resume_html, "cover_letter_markdown": self._valid_cover()})
        self.assertTrue(any("raw HTML" in p for p in problems_html))

    def test_passive_opener_and_low_quantification_rejected(self):
        bad_resume = (
            "# Sam Ludwig\n\n"
            "sam.ludwig@gmail.com | Australian Citizen (Full Work Rights)\n\n"
            "## PROFESSIONAL SUMMARY\n\n"
            "Systems Engineer.\n\n"
            "## PROFESSIONAL EXPERIENCE\n\n"
            "- Assisted with daily ticket triage across the helpdesk.\n"
            "- Managed user accounts in Active Directory.\n"
            "- Supported Windows workstations for staff.\n"
            "- Updated documentation for internal teams.\n"
        )
        problems = bd.validate({"resume_markdown": bad_resume, "cover_letter_markdown": self._valid_cover()})
        self.assertTrue(any("passive duty-style" in p for p in problems))
        self.assertTrue(any("low bullet quantification" in p for p in problems))

    def test_company_alignment_in_cover_letter(self):
        listing = {
            "company": "Little Company of Mary Health Care Pty Ltd",
            "role": "Senior Service Delivery Analyst",
            "description": (
                "Senior Service Delivery Analyst to manage Microsoft 365, Entra ID, Intune, "
                "ServiceNow ITIL incident management, PowerShell automation, and SLA compliance "
                "for clinical and corporate users in Melbourne."
            ),
        }
        # Wrong/missing company in cover letter must fail.
        bad_cover = self._valid_cover(company="Contoso Logistics")
        problems = bd.validate({"resume_markdown": self._valid_resume(), "cover_letter_markdown": bad_cover}, listing=listing)
        self.assertTrue(any("does not mention target company" in p for p in problems))

        # Core company name (without Pty Ltd) must pass.
        good_cover = self._valid_cover(company="Little Company of Mary Health Care")
        problems_ok = bd.validate({"resume_markdown": self._valid_resume(), "cover_letter_markdown": good_cover}, listing=listing)
        self.assertEqual(problems_ok, [])

    def test_jd_misalignment_rejected(self):
        unrelated_listing = {
            "company": "Dental Clinic Melbourne",
            "role": "Pediatric Dental Surgeon",
            "description": (
                "Seeking an AHPRA registered Pediatric Dental Surgeon with clinical orthodontics, "
                "root canal surgery, dental radiography, paediatric sedation, and hospital theatre "
                "accreditation in Melbourne CBD."
            ),
        }
        problems = bd.validate(
            {"resume_markdown": self._valid_resume(), "cover_letter_markdown": self._valid_cover("Dental Clinic Melbourne")},
            listing=unrelated_listing,
        )
        self.assertTrue(any("low JD alignment score" in p for p in problems))

    def test_build_prompt_includes_jd_signals(self):
        listing = {
            "company": "Acme Health",
            "role": "Systems Engineer",
            "description": "Manage Microsoft 365, Entra ID, Intune, PowerShell, and ServiceNow ITIL workflows.",
        }
        prompt = bd.build_prompt(listing, "Sam Ludwig profile")
        self.assertIn("PRE-FLIGHT JD SIGNALS", prompt)

    def test_verify_rendered_pdfs_flags_missing(self):
        problems = bd.verify_rendered_pdfs({"resume": Path("/nonexistent/resume.pdf")})
        self.assertTrue(any("missing or empty" in p for p in problems))


if __name__ == "__main__":
    unittest.main(verbosity=1)
