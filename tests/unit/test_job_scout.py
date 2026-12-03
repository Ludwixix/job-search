#!/usr/bin/env python3
"""Unit tests for scripts/job_scout.py (multi-source Melbourne VIC job discovery)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import guardrail_check  # noqa: E402
import job_scout  # noqa: E402


class TestJobScoutUrlsAndGuardrails(unittest.TestCase):
    def test_canonicalize_url_strips_tracking_and_normalizes(self) -> None:
        self.assertEqual(
            job_scout.canonicalize_url("https://www.seek.com.au/job/95847724?type=standard&origin=jobCard"),
            "https://www.seek.com.au/job/95847724",
        )
        self.assertEqual(
            job_scout.canonicalize_url("https://www.linkedin.com/comm/jobs/view/4494532184/?trackingId=abc&trk=eml"),
            "https://www.linkedin.com/jobs/view/4494532184/",
        )
        self.assertEqual(
            job_scout.canonicalize_url("https://au.jora.com/job/IT-Support-abc123?sl=Melbourne+VIC&sp=serp&tk=xyz"),
            "https://au.jora.com/job/IT-Support-abc123",
        )
        self.assertEqual(
            job_scout.canonicalize_url("https://www.ethicaljobs.com.au/members/org/it-officer?locations=3"),
            "https://www.ethicaljobs.com.au/members/org/it-officer",
        )

    def test_broad_search_urls_rejected_by_both_scout_and_guardrail(self) -> None:
        broad_urls = [
            "https://www.seek.com.au/it-support-jobs/in-All-Melbourne-VIC",
            "https://careers.bayside.vic.gov.au/jobs/search",
            "https://www.careers.vic.gov.au/jobs?keywords=system+engineer",
            "https://www.ethicaljobs.com.au/jobs/melbourne",
            "https://au.jora.com/j?q=IT+support&l=Melbourne+VIC",
            "https://www.apsjobs.gov.au/s/job-search?location=Melbourne",
            "https://www.linkedin.com/jobs/search/?keywords=systems+engineer",
            "https://au.indeed.com/jobs?q=IT+support",
            "https://www.adzuna.com.au/search?q=IT+support",
        ]
        for url in broad_urls:
            self.assertTrue(job_scout.is_broad_search_url(url), f"job_scout missed broad URL: {url}")
            self.assertTrue(guardrail_check._is_broad_search_url(url), f"guardrail_check missed broad URL: {url}")

        direct_urls = [
            "https://www.seek.com.au/job/95847724",
            "https://www.careers.vic.gov.au/job/system-engineer-99157",
            "https://careers.bayside.vic.gov.au/jobs/it-support-officer-bayside-vic-australia",
            "https://www.ethicaljobs.com.au/members/sacredheart/it-support-officer",
            "https://au.jora.com/job/IT-Support-Engineer-69e91fee",
            "https://www.linkedin.com/jobs/view/4494532184/",
            "https://job-boards.greenhouse.io/cultureamp/jobs/8435675",
        ]
        for url in direct_urls:
            self.assertFalse(job_scout.is_broad_search_url(url), f"job_scout falsely flagged direct URL: {url}")
            self.assertFalse(guardrail_check._is_broad_search_url(url), f"guardrail_check falsely flagged direct URL: {url}")

    def test_guardrail_exclusions_hospitality_credentials_and_casual_floor(self) -> None:
        base = {
            "source": "SEEK",
            "track_hint": "A",
            "company": "Acme Tech",
            "role": "Level 2 Service Desk Engineer",
            "pay": "$95,000 + super",
            "type": "Full Time",
            "location": "South Melbourne VIC",
            "apply_url": "https://www.seek.com.au/job/99900001",
            "channel_type": "seek_direct",
            "notes": "M365, Entra ID, Intune, PowerShell",
        }
        ok, tr, fit, score = job_scout.classify_and_score_candidate(base)
        self.assertTrue(ok)
        self.assertEqual(tr, "A")
        self.assertGreaterEqual(fit, 4)

        # Hospitality rejected
        hosp = {**base, "company": "Bistro Cafe Group", "role": "Barista / Cafe Support"}
        self.assertFalse(job_scout.classify_and_score_candidate(hosp)[0])

        # Unheld credentials rejected
        for bad_note in ("Must hold AZ-104 certification", "Valid WWCC required", "Current RSA required", "Forklift licence required"):
            bad = {**base, "notes": bad_note}
            self.assertFalse(job_scout.classify_and_score_candidate(bad)[0], f"Should reject: {bad_note}")

        # Government schools / K-12 / OSHC / Electrical Fitter / NV1 clearance rejected
        for bad_co, bad_role, bad_note in (
            ("Government schools", "ICT Support", "School support"),
            ("Christian Education Ministries", "ICT Support Officer", "Across our Victorian schools"),
            ("Junior Adventures Group", "Systems Administrator", "OSHC provider"),
            ("Australia Wide Personnel", "Field Service Technician / Electrical Fitter", "Industrial systems"),
            ("XPT Software", "Windows 365 SME with NV1", "Active NV1 required"),
        ):
            bad = {**base, "company": bad_co, "role": bad_role, "notes": bad_note}
            self.assertFalse(job_scout.classify_and_score_candidate(bad)[0], f"Should reject: {bad_co} / {bad_role}")

        # Corporate Department of Education VPS role MUST still be allowed
        doe = {**base, "company": "Department of Education", "role": "M365 Systems Engineer", "notes": "Enterprise Entra ID & Intune"}
        self.assertTrue(job_scout.classify_and_score_candidate(doe)[0])

        # Casual pay floor (< $33.05/hr on low/high bound, p.h., an hour, or < $264.40/day rejected)
        for bad_pay in ("$31.50 - $35.00/hr", "$31.00 p.h.", "$30 an hour", "$240/day"):
            low_casual = {**base, "track_hint": "B", "role": "Storeperson", "type": "Casual", "pay": bad_pay}
            self.assertFalse(job_scout.classify_and_score_candidate(low_casual)[0], f"Should reject casual pay: {bad_pay}")

        for good_pay in ("$33.05 - $36.00/hr", "$280/day"):
            ok_casual = {**base, "track_hint": "B", "role": "Storeperson", "type": "Casual", "pay": good_pay}
            ok_c, tr_c, _, _ = job_scout.classify_and_score_candidate(ok_casual)
            self.assertTrue(ok_c, f"Should accept casual pay: {good_pay}")
            self.assertEqual(tr_c, "B")

    def test_near_location_rejects_outer_suburbs_with_melbourne_vic_suffix(self) -> None:
        self.assertTrue(job_scout.is_near_location("Melbourne VIC"))
        self.assertTrue(job_scout.is_near_location("Melbourne, VIC"))
        self.assertTrue(job_scout.is_near_location("Melbourne"))
        self.assertTrue(job_scout.is_near_location("Richmond, Melbourne VIC"))
        self.assertTrue(job_scout.is_near_location("South Melbourne, VIC"))
        self.assertTrue(job_scout.is_near_location("Melbourne - CBD and Inner Metro suburbs"))
        self.assertFalse(job_scout.is_near_location("Broadmeadows, Melbourne VIC"))
        self.assertFalse(job_scout.is_near_location("Narre Warren, Melbourne VIC"))
        self.assertFalse(job_scout.is_near_location("Frankston, Melbourne VIC"))
        self.assertFalse(job_scout.is_near_location("Werribee, Melbourne VIC"))

    def test_location_eligibility_rejects_us_remote_and_interstate(self) -> None:
        self.assertTrue(job_scout.is_melbourne_eligible("Melbourne, VIC"))
        self.assertTrue(job_scout.is_melbourne_eligible("South Melbourne VIC"))
        self.assertTrue(job_scout.is_melbourne_eligible("Remote - Australia", allow_remote_au=True))
        self.assertFalse(job_scout.is_melbourne_eligible("Remote - Georgia", allow_remote_au=True))
        self.assertFalse(job_scout.is_melbourne_eligible("Remote - Texas", allow_remote_au=True))
        self.assertFalse(job_scout.is_melbourne_eligible("Remote - California", allow_remote_au=True))
        self.assertFalse(job_scout.is_melbourne_eligible("Sydney NSW", allow_remote_au=True))


class TestJobScoutParsers(unittest.TestCase):
    def test_parse_careers_vic_html(self) -> None:
        sample = """
        <rpl-content class="job-searchResult">
          <div class="job-searchResult-header__title">
            <a href="/job/system-engineer-99157"><h3>System Engineer</h3></a>
            <p>Triple Zero Victoria</p>
          </div>
          <dt>Work Type:</dt><dd>Ongoing - Full-time</dd>
          <dt>Salary:</dt><dd>$121,993 - $121,994</dd>
          <dt>Location:</dt><dd>Melbourne - CBD and Inner Metro suburbs</dd>
          <dt>Applications close:</dt><dd>Sunday 6 December 2026</dd>
          <p>Help build and maintain critical infrastructure.</p>
        </rpl-content>
        """
        items = job_scout.parse_careers_vic_html(sample)
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it["company"], "Triple Zero Victoria")
        self.assertEqual(it["role"], "System Engineer")
        self.assertEqual(it["closes"], "2026-12-06")
        self.assertEqual(it["apply_url"], "https://www.careers.vic.gov.au/job/system-engineer-99157")

    def test_parse_council_html_skips_search_link(self) -> None:
        sample = """
        <a href="https://careers.bayside.vic.gov.au/jobs/search">Search Jobs</a>
        <a href="https://careers.bayside.vic.gov.au/jobs/ict-support-officer-bayside-vic-australia">ICT Support Officer</a>
        <span>Full Time</span>
        """
        items = job_scout.parse_council_html(
            sample, "City of Bayside", "Bayside VIC", "https://careers.bayside.vic.gov.au/jobs/search"
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["role"], "ICT Support Officer")
        self.assertEqual(items[0]["apply_url"], "https://careers.bayside.vic.gov.au/jobs/ict-support-officer-bayside-vic-australia")

    def test_parse_gmail_alerts_linkedin_and_direct(self) -> None:
        sample = """
--- Message 1 ---
Date: Thu, 3 Dec 2026 02:39:00 +0000 (GMT)
From: LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>
Subject: Ericsson is hiring
---
Your job alert for cloud support engineer
Enterprise Support Engineer
Ericsson
South Melbourne, VIC

View job: https://www.linkedin.com/comm/jobs/view/4495691799/?trackingId=abc&trk=eml
---------------------------------------------------------
"""
        items = job_scout.parse_gmail_alerts_output(sample)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["company"], "Ericsson")
        self.assertEqual(items[0]["role"], "Enterprise Support Engineer")
        self.assertEqual(items[0]["source"], "LinkedIn")
        self.assertEqual(items[0]["channel_type"], "seek_direct")
        self.assertEqual(items[0]["apply_url"], "https://www.linkedin.com/jobs/view/4495691799/")

    def test_parse_ethicaljobs_html_extracts_title_company_and_real_location(self) -> None:
        sample = """
        <div data-testid="search-result-tile">
          <a class="tile" href="/members/sacredheart/it-support-officer">
            <div>Featured</div>
            <h2>IT Support Officer</h2>
            <div>Sacred Heart Mission</div>
            <div>Job location Melbourne &gt; St Kilda Full-time $85,000 + super</div>
          </a>
        </div>
        <div data-testid="search-result-tile">
          <a class="tile" href="/members/sydneyorg/systems-engineer">
            <h2>Systems Engineer</h2>
            <div>Sydney NFP</div>
            <div>Job location Sydney &gt; Balmain Full-time</div>
          </a>
        </div>
        """
        items = job_scout.parse_ethicaljobs_html(sample)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["role"], "IT Support Officer")
        self.assertEqual(items[0]["company"], "Sacred Heart Mission")
        self.assertIn("Melbourne", items[0]["location"])
        self.assertTrue(job_scout.classify_and_score_candidate(items[0])[0])
        # Interstate EthicalJobs listing must be rejected
        self.assertIn("Sydney", items[1]["location"])
        self.assertFalse(job_scout.classify_and_score_candidate(items[1])[0])

        # Empty / malformed HTML must not raise
        self.assertEqual(job_scout.parse_ethicaljobs_html(""), [])
        self.assertEqual(job_scout.parse_ethicaljobs_html("<a href='/members/broken'>"), [])
        self.assertEqual(job_scout.parse_jora_html("", "A"), [])
        self.assertEqual(job_scout.parse_jora_html("<a href='/job/x'>Broken</a>", "A"), [])


class TestRunJobScoutPipeline(unittest.TestCase):
    def test_pruning_normalization_and_cross_source_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "data").mkdir()
            (root / "resumes" / "ready_pdfs").mkdir(parents=True)
            for pdf in (
                "Sam_Ludwig_Resume_IT_Support_L2_L3.pdf",
                "Sam_Ludwig_Cover_Letter_IT_Support_L2_L3.pdf",
                "Sam_Ludwig_Resume_VicGov_System_Engineer.pdf",
                "Sam_Ludwig_Cover_Letter_VicGov_System_Engineer.pdf",
            ):
                (root / "resumes" / "ready_pdfs" / pdf).write_bytes(b"%PDF-1.4")

            existing_listings = [
                {
                    "id": "L-expired",
                    "company": "Old Corp",
                    "role": "IT Support",
                    "apply_url": "https://www.seek.com.au/job/11111111",
                    "closes": "2020-01-01",
                },
                {
                    "id": "L-broad",
                    "company": "Broad Corp",
                    "role": "IT Support",
                    "apply_url": "https://www.seek.com.au/it-support-jobs/in-Melbourne",
                    "closes": None,
                },
                {
                    "id": "L-stale-seek",
                    "company": "Keep Corp",
                    "role": "Desktop Support",
                    "apply_url": "https://www.seek.com.au/job/22222222",
                    "channel_type": "seek_search",
                    "pool_warning": "Generic SEEK search / high-applicant pool",
                    "closes": None,
                },
            ]
            (root / "data" / "listings.json").write_text(json.dumps(existing_listings), encoding="utf-8")
            (root / "data" / "applications.jsonl").write_text(
                json.dumps({"id": "a1", "company": "Already Applied Pty Ltd", "role": "Systems Engineer"}) + "\n",
                encoding="utf-8",
            )
            (root / "data" / "archive.jsonl").write_text("", encoding="utf-8")

            # Same role appears on BOTH Careers Vic (direct) and SEEK — direct must win!
            fake_cvic = ([{
                "id_hint": "L-cvic-sys-1",
                "source": "Careers Vic",
                "track_hint": "A",
                "company": "Victorian Agency",
                "role": "Systems Engineer M365",
                "pay": "$115,000 + super",
                "type": "Full Time",
                "location": "Melbourne CBD",
                "apply_url": "https://www.careers.vic.gov.au/job/systems-engineer-10001",
                "apply_label": "Apply Direct (Careers Vic)",
                "channel_type": "direct",
                "notes": "M365 Entra Intune PowerShell",
            }], [])
            fake_seek = ([
                {
                    "id_hint": "L-seek-33333333",
                    "source": "SEEK",
                    "track_hint": "A",
                    "company": "Victorian Agency",
                    "role": "Systems Engineer M365",
                    "pay": "$115,000 + super",
                    "type": "Full Time",
                    "location": "Melbourne CBD",
                    "apply_url": "https://www.seek.com.au/job/33333333",
                    "apply_label": "Apply on SEEK",
                    "channel_type": "seek_direct",
                    "notes": "M365 Entra Intune PowerShell",
                },
                {
                    "id_hint": "L-seek-44444444",
                    "source": "SEEK",
                    "track_hint": "A",
                    "company": "Already Applied Pty Ltd",
                    "role": "Systems Engineer",
                    "pay": "$110,000",
                    "type": "Full Time",
                    "location": "Melbourne CBD",
                    "apply_url": "https://www.seek.com.au/job/44444444",
                    "apply_label": "Apply on SEEK",
                    "channel_type": "seek_direct",
                    "notes": "Duplicate of active application",
                },
            ], [])

            with (
                mock.patch.object(job_scout, "fetch_careers_vic_candidates", return_value=fake_cvic),
                mock.patch.object(job_scout, "fetch_seek_candidates", return_value=fake_seek),
                mock.patch.object(job_scout, "fetch_council_candidates", return_value=([], [])),
                mock.patch.object(job_scout, "fetch_ethicaljobs_candidates", return_value=([], [])),
                mock.patch.object(job_scout, "fetch_jora_candidates", return_value=([], [])),
                mock.patch.object(job_scout, "fetch_ats_candidates", return_value=([], [])),
                mock.patch.object(job_scout, "fetch_gmail_alert_candidates", return_value=([], [])),
            ):
                # Dry run must not mutate file
                dry_res = job_scout.run_job_scout(root=root, dry_run=True)
                self.assertEqual(dry_res["pruned"], 2)
                self.assertEqual(dry_res["added"], 1)
                self.assertEqual(len(json.loads((root / "data" / "listings.json").read_text())), 3)

                # Real run writes pruned + normalized + deduped listings
                res = job_scout.run_job_scout(root=root, dry_run=False)
                self.assertEqual(res["pruned"], 2)
                self.assertEqual(res["normalized"], 1)
                self.assertEqual(res["added"], 1)
                self.assertEqual(res["added_ids"], ["L-cvic-sys-1"])

                saved = json.loads((root / "data" / "listings.json").read_text())
                self.assertEqual(len(saved), 2)
                keep_corp = next(x for x in saved if x["id"] == "L-stale-seek")
                self.assertEqual(keep_corp["channel_type"], "seek_direct")
                self.assertIsNone(keep_corp["pool_warning"])
                new_item = next(x for x in saved if x["id"] == "L-cvic-sys-1")
                self.assertEqual(new_item["apply_url"], "https://www.careers.vic.gov.au/job/systems-engineer-10001")

    def test_direct_portal_not_crowded_out_and_existing_disallowed_pruned(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "data").mkdir()
            (root / "resumes" / "ready_pdfs").mkdir(parents=True)
            for pdf in (
                "Sam_Ludwig_Resume_IT_Support_L2_L3.pdf",
                "Sam_Ludwig_Cover_Letter_IT_Support_L2_L3.pdf",
            ):
                (root / "resumes" / "ready_pdfs" / pdf).write_bytes(b"%PDF-1.4")

            existing = [
                {
                    "id": "L-bad-school",
                    "source": "SEEK",
                    "company": "Christian Education Ministries",
                    "role": "ICT Support Officer",
                    "location": "Narre Warren, Melbourne VIC",
                    "near": True,
                    "apply_url": "https://www.seek.com.au/job/95931139",
                    "notes": "Supporting Victorian schools",
                },
                {
                    "id": "L-outer-suburb",
                    "source": "SEEK",
                    "company": "Talenza",
                    "role": "Service Desk Analyst",
                    "location": "Broadmeadows, Melbourne VIC",
                    "near": True,
                    "apply_url": "https://www.seek.com.au/job/95764956",
                    "notes": "M365 support",
                },
            ]
            (root / "data" / "listings.json").write_text(json.dumps(existing), encoding="utf-8")
            (root / "data" / "applications.jsonl").write_text("", encoding="utf-8")
            (root / "data" / "archive.jsonl").write_text("", encoding="utf-8")

            # Direct Greenhouse role (score ~75) vs keyword-stuffed SEEK role (score ~86) with max_new=1
            fake_ats = ([{
                "id_hint": "L-gh-cultureamp-8435675",
                "source": "Greenhouse",
                "track_hint": "A",
                "company": "Culture Amp",
                "role": "Workplace Technology Manager",
                "pay": "Market FT",
                "type": "Full Time",
                "location": "Melbourne",
                "apply_url": "https://job-boards.greenhouse.io/cultureamp/jobs/8435675",
                "apply_label": "Apply Direct (Culture Amp)",
                "channel_type": "direct",
                "notes": "Direct Greenhouse ATS posting at Culture Amp (Melbourne).",
            }], [])
            fake_seek = ([{
                "id_hint": "L-seek-99999999",
                "source": "SEEK",
                "track_hint": "A",
                "company": "Keyword Agency",
                "role": "Systems Engineer M365 Intune",
                "pay": "$110,000",
                "type": "Full Time",
                "location": "Melbourne VIC",
                "apply_url": "https://www.seek.com.au/job/99999999",
                "apply_label": "Apply on SEEK",
                "channel_type": "seek_direct",
                "notes": "M365 Entra Azure Intune PowerShell ITIL L3 Service Desk",
            }], [])

            with (
                mock.patch.object(job_scout, "fetch_ats_candidates", return_value=fake_ats),
                mock.patch.object(job_scout, "fetch_seek_candidates", return_value=fake_seek),
                mock.patch.object(job_scout, "fetch_careers_vic_candidates", return_value=([], [])),
                mock.patch.object(job_scout, "fetch_council_candidates", return_value=([], [])),
                mock.patch.object(job_scout, "fetch_ethicaljobs_candidates", return_value=([], [])),
                mock.patch.object(job_scout, "fetch_jora_candidates", return_value=([], [])),
                mock.patch.object(job_scout, "fetch_gmail_alert_candidates", return_value=([], [])),
            ):
                res = job_scout.run_job_scout(root=root, max_new=1, dry_run=False)
                self.assertEqual(res["pruned"], 1)
                self.assertEqual(res["added_ids"], ["L-gh-cultureamp-8435675"])
                saved = json.loads((root / "data" / "listings.json").read_text())
                outer = next(x for x in saved if x["id"] == "L-outer-suburb")
                self.assertFalse(outer["near"])


if __name__ == "__main__":
    unittest.main()
