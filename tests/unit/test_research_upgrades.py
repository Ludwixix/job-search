#!/usr/bin/env python3
"""Unit tests for 2026 Melbourne recruitment research upgrades across
guardrail_check, job_scout, job_cli, and build_dashboard.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import build_dashboard, guardrail_check, job_cli, job_scout


class TestResearchUpgrades(unittest.TestCase):
    def test_anti_ai_slop_detector_and_cli(self) -> None:
        sloppy = (
            "I am writing to express my enthusiastic interest in this role. "
            "In today's fast-paced digital landscape, I am a results-driven professional "
            "who spearheaded synergistic initiatives. Not only did I fix tickets, but I also led teams."
        )
        hits = guardrail_check.scan_ai_slop(sloppy)
        self.assertGreaterEqual(len(hits), 5)
        # Regression: synergised / synergized / synergising must all match
        self.assertTrue(guardrail_check.scan_ai_slop("I synergised cross-functional teams"))
        self.assertTrue(guardrail_check.scan_ai_slop("I synergized cross-functional teams"))
        self.assertTrue(guardrail_check.scan_ai_slop("synergising operations"))

        clean = (
            "Hi Hiring Team, with 6+ years supporting the Dept. of Education VIC 660,000-user "
            "Microsoft 365 and Entra ID platform via Capgemini, I resolved 40+ concurrent Tier 2/3 "
            "escalations at >90% SLA compliance and built PowerShell 7 automations saving 15+ hrs/week."
        )
        self.assertEqual(guardrail_check.scan_ai_slop(clean), [])
        self.assertEqual(guardrail_check.scan_ai_slop(""), [])

        with tempfile.TemporaryDirectory() as td:
            bad_p = Path(td) / "bad.md"
            good_p = Path(td) / "good.md"
            bad_p.write_text(sloppy, encoding="utf-8")
            good_p.write_text(clean, encoding="utf-8")

            r_bad = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "guardrail_check.py"), "--check-slop", str(bad_p)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(r_bad.returncode, 1)
            r_good = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "guardrail_check.py"), "--check-slop", str(good_p)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(r_good.returncode, 0)

    def test_job_scout_ats_agency_scam_and_nmw(self) -> None:
        self.assertEqual(job_scout.detect_ats_platform("https://careers.vic.gov.au/job/12345"), "PageUp")
        self.assertEqual(job_scout.detect_ats_platform("https://foo.myworkdayjobs.com/en-US/job/1"), "Workday")
        self.assertEqual(job_scout.detect_ats_platform("https://boards.greenhouse.io/okta/jobs/99"), "Greenhouse")
        self.assertEqual(job_scout.detect_ats_platform("https://www.seek.com.au/job/88888888"), "SEEK_Native")
        self.assertEqual(job_scout.detect_ats_platform("https://jobs.jobadder.com/au/123"), "JobAdder")

        self.assertTrue(job_scout.is_melbourne_agency("Chandler Macleod", ""))
        self.assertTrue(job_scout.is_melbourne_agency("Synergie Australia", "Warehouse"))
        self.assertFalse(job_scout.is_melbourne_agency("Department of Education VIC", "VPS4"))

        self.assertTrue(job_scout.has_scam_red_flags("Contact us on WhatsApp only for instant job"))
        self.assertTrue(job_scout.has_scam_red_flags("Apply via WhatsApp for immediate start"))
        self.assertTrue(job_scout.has_scam_red_flags("Message us on Telegram for job details"))
        self.assertTrue(job_scout.has_scam_red_flags("Please send your TFN and passport copy before interview"))
        self.assertTrue(job_scout.has_scam_red_flags("Small USDT top-up required to unlock tasks"))
        self.assertTrue(job_scout.has_scam_red_flags("Receive and forward payments through your personal bank"))
        self.assertFalse(job_scout.has_scam_red_flags("Full Time M365 Systems Engineer in Melbourne CBD"))

        # Fair Work 1 Jul 2026 NMW ($26.44/hr) rejects illegal FT hourly rate
        self.assertTrue(job_scout._violates_casual_pay_floor("Full Time", "$24.50/hr", "Storeperson", ""))
        self.assertFalse(job_scout._violates_casual_pay_floor("Full Time", "$28.00/hr", "Storeperson", ""))
        # Casual floor remains $33.05/hr
        self.assertTrue(job_scout._violates_casual_pay_floor("Casual", "$31.00/hr", "Storeperson", ""))
        self.assertFalse(job_scout._violates_casual_pay_floor("Casual", "$34.50/hr", "Storeperson", ""))

        # Scam candidate rejected by classify_and_score_candidate
        ok, _, _, _ = job_scout.classify_and_score_candidate({
            "company": "FastCash Pty",
            "role": "IT Support Assistant",
            "location": "Melbourne CBD",
            "apply_url": "https://www.seek.com.au/job/99999991",
            "notes": "WhatsApp only interview and upfront fee required",
            "source": "SEEK",
        })
        self.assertFalse(ok)

    def test_pbas_report_math_and_cli(self) -> None:
        records = [
            {"created_at": "2026-12-01T09:00:00+11:00", "updated_at": "2026-12-01T09:00:00+11:00", "company": "A", "role": "R1", "channel": "direct", "status": "applied", "highest_stage": "applied"},
            {"created_at": "2026-12-02T09:00:00+11:00", "updated_at": "2026-12-03T10:00:00+11:00", "company": "B", "role": "R2", "channel": "direct", "status": "screen", "highest_stage": "screen"},
            {"created_at": "2026-12-02T11:00:00+11:00", "updated_at": "2026-12-03T11:00:00+11:00", "company": "C", "role": "R3", "channel": "recruiter", "status": "technical", "highest_stage": "technical"},
            {"created_at": "2026-12-03T08:00:00+11:00", "updated_at": "2026-12-03T12:00:00+11:00", "company": "D", "role": "R4", "channel": "seek", "status": "final", "highest_stage": "final"},
            {"created_at": "2026-12-03T08:30:00+11:00", "updated_at": "2026-12-03T12:30:00+11:00", "company": "E", "role": "R5", "channel": "direct", "status": "offer", "highest_stage": "offer"},
            # Prior month should be excluded
            {"created_at": "2026-11-15T08:30:00+11:00", "updated_at": "2026-11-15T08:30:00+11:00", "company": "Old", "role": "ROld", "channel": "seek", "status": "applied", "highest_stage": "applied"},
        ]
        rep = job_cli.compute_pbas_report(records, month="2026-12", target_points=100, min_searches=4)
        self.assertEqual(rep["applications"], 5)
        self.assertEqual(rep["interviews"], 4)
        self.assertEqual(rep["application_points"], 25)
        self.assertEqual(rep["interview_points"], 100)
        self.assertEqual(rep["total_points"], 125)
        self.assertEqual(rep["banked_points"], 25)
        self.assertTrue(rep["compliant"])
        # Strict reconciliation invariant: sum(entry points) == total_points
        self.assertEqual(sum(e["points"] for e in rep["entries"]), rep["total_points"])

        # Regression: carry-over interview (applied Nov, screened Dec) IS included in entries,
        # while historical Oct interview whose updated_at was touched in Dec is NOT falsely counted!
        carry_records = [
            {
                "created_at": "2026-11-20",
                "updated_at": "2026-12-02",
                "company": "CarryOver Co",
                "role": "IT Support",
                "channel": "direct",
                "status": "screen",
                "highest_stage": "screen",
                "history": [
                    {"status": "applied", "at": "2026-11-20"},
                    {"status": "screen", "at": "2026-12-02"},
                ],
            },
            {
                "created_at": "2026-10-15",
                "updated_at": "2026-12-01",
                "company": "Historical Sync Co",
                "role": "IT Support",
                "channel": "seek",
                "status": "screen",
                "highest_stage": "screen",
                "history": [{"status": "screen", "at": "2026-10-15", "note": "imported"}],
            },
        ]
        carry_rep = job_cli.compute_pbas_report(carry_records, month="2026-12", target_points=100, min_searches=4)
        self.assertEqual(carry_rep["applications"], 0)
        self.assertEqual(carry_rep["interviews"], 1)
        self.assertEqual(carry_rep["total_points"], 25)
        self.assertEqual(len(carry_rep["entries"]), 1)
        self.assertEqual(carry_rep["entries"][0]["company"], "CarryOver Co")
        self.assertEqual(carry_rep["entries"][0]["activity"], "interview")
        self.assertEqual(carry_rep["entries"][0]["date"], "2026-12-02")
        self.assertEqual(sum(e["points"] for e in carry_rep["entries"]), carry_rep["total_points"])

        # Empty month edge case
        empty = job_cli.compute_pbas_report([], month="2026-12")
        self.assertEqual(empty["total_points"], 0)
        self.assertEqual(empty["points_remaining"], 100)
        self.assertEqual(empty["searches_remaining"], 4)
        self.assertFalse(empty["compliant"])

    def test_audit_14d_recommendations(self) -> None:
        # 20 recent apps with 0 screens -> triggers low screen rate recommendation
        recent_apps = [
            {
                "created_at": "2026-12-01T10:00:00+11:00",
                "company": f"Co{i}",
                "role": "IT Support",
                "channel": "seek",
                "status": "applied",
                "highest_stage": "applied",
            }
            for i in range(20)
        ]
        aud = job_cli.compute_14d_audit(recent_apps, [], days=14, ref_date=date(2026, 12, 3))
        self.assertEqual(aud["overall"]["applied"], 20)
        self.assertEqual(aud["overall"]["screen_rate"], 0.0)
        self.assertTrue(any("<5%" in r for r in aud["recommendations"]))
        self.assertTrue(any("seek" in r for r in aud["recommendations"]))

        # Regression: saved rows excluded and ghosted_21d uses ref_date (not wall-clock date)
        mixed_active = [
            {"created_at": "2026-01-01", "company": "OldApp", "role": "IT", "channel": "seek", "status": "applied", "highest_stage": "applied"},
            {"created_at": "2026-01-25", "company": "SavedApp", "role": "IT", "channel": "seek", "status": "saved", "highest_stage": "saved"},
        ]
        aud_hist = job_cli.compute_14d_audit(mixed_active, [], days=14, ref_date=date(2026, 1, 26))
        self.assertEqual(aud_hist["overall"]["applied"], 0)
        self.assertEqual(aud_hist["ghosted_21d_active"], 1)
        aud_early = job_cli.compute_14d_audit(mixed_active, [], days=14, ref_date=date(2026, 1, 10))
        self.assertEqual(aud_early["ghosted_21d_active"], 0)

    def test_build_dashboard_enrichment_freshness_ats_and_followup(self) -> None:
        today_dt = date(2026, 12, 3)
        hot_listing = {
            "id": "L-test-hot",
            "track": "B",
            "near": True,
            "company": "Synergie Australia",
            "role": "Warehouse Storeperson",
            "pay": "$36/hr casual",
            "type": "Casual",
            "location": "Moorabbin VIC",
            "apply_url": "https://www.seek.com.au/job/12345678",
            "source": "SEEK",
            "resume_pdf": "Sam_Ludwig_Resume_Casual_Warehouse_Ops.pdf",
            "posted": "2026-12-02",
            "first_seen": "2026-12-02",
            "last_verified": "2026-12-03",
            "fit": 4,
            "notes": "Immediate start",
            "gaps": "None",
        }
        enriched = build_dashboard.enrich_listing(dict(hot_listing), today_dt)
        self.assertEqual(enriched["ats_platform"], "SEEK_Native")
        self.assertEqual(enriched["freshness_tier"], "hot_72h")
        self.assertTrue(enriched["is_agency"])
        self.assertTrue(enriched["work_refusal_gate"])
        self.assertIn("abr.business.gov.au", enriched["abn_lookup_url"])

        # Empty company should not emit a blank ABR URL
        blank_co = build_dashboard.enrich_listing(dict(hot_listing, company="   "), today_dt)
        self.assertEqual(blank_co["abn_lookup_url"], "")

        stale_listing = dict(hot_listing, id="L-test-stale", posted="2026-11-10", first_seen="2026-11-10")
        enriched_stale = build_dashboard.enrich_listing(stale_listing, today_dt)
        self.assertEqual(enriched_stale["freshness_tier"], "stale_ghost")
        self.assertGreater(enriched["priority_score"], enriched_stale["priority_score"])

        # Fast-channel Day 3 follow-up vs standard Day 7
        fu_direct_d3 = build_dashboard.build_followup({"company": "Acme", "role": "IT", "channel": "direct", "status": "applied", "age_days": 3})
        self.assertIsNotNone(fu_direct_d3)
        fu_seek_d3 = build_dashboard.build_followup({"company": "Acme", "role": "IT", "channel": "seek", "status": "applied", "age_days": 3})
        self.assertIsNone(fu_seek_d3)


if __name__ == "__main__":
    unittest.main()
