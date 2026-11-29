"""Tier 1 (F1-F6): Pipeline, Hygiene, Guardrails, Build/Crypto, Server API, CLI & Deploy E2E Tests."""

from __future__ import annotations

import base64
import json
import re
import shutil
import unittest
from datetime import date, timedelta
from pathlib import Path

try:
    from tests.e2e.cdp_client import ChromeSession
    from tests.e2e.harness import (
        REPO_ROOT,
        IsolatedWorkspace,
        LocalAppServer,
        count_pdf_pages,
        decrypt_protected_html,
        extract_built_state,
        extract_pdf_text,
        scan_forbidden_literals,
        tier,
        tok_8plus,
        tok_az104,
        tok_confirm,
        tok_over8,
        tok_rsa,
        tok_wwcc,
    )
except ImportError:
    from cdp_client import ChromeSession
    from harness import (
        REPO_ROOT,
        IsolatedWorkspace,
        LocalAppServer,
        count_pdf_pages,
        decrypt_protected_html,
        extract_built_state,
        extract_pdf_text,
        scan_forbidden_literals,
        tier,
        tok_8plus,
        tok_az104,
        tok_confirm,
        tok_over8,
        tok_rsa,
        tok_wwcc,
    )


@tier(1)
class TestTier1F1CoverLettersAndPDFs(unittest.TestCase):
    def test_t1_f1_01_ready_pdfs_inventory_count(self) -> None:
        pdfs = sorted((REPO_ROOT / "resumes" / "ready_pdfs").glob("*.pdf"))
        self.assertEqual(len(pdfs), 13, [p.name for p in pdfs])
        covers = [p for p in pdfs if p.name.startswith("Sam_Ludwig_Cover_Letter_")]
        resumes = [p for p in pdfs if p.name.startswith("Sam_Ludwig_Resume_")]
        self.assertEqual(len(covers), 5)
        self.assertEqual(len(resumes), 8)
        for p in pdfs:
            data = p.read_bytes()
            self.assertGreater(len(data), 10_240, p.name)
            self.assertTrue(data.startswith(b"%PDF-"), p.name)

    def test_t1_f1_02_cover_letter_page_limits(self) -> None:
        covers = sorted((REPO_ROOT / "resumes" / "ready_pdfs").glob("Sam_Ludwig_Cover_Letter_*.pdf"))
        self.assertEqual(len(covers), 5)
        for p in covers:
            self.assertEqual(count_pdf_pages(p), 1, f"{p.name} must be strictly 1 page")

    def test_t1_f1_03_resume_page_limits(self) -> None:
        resumes = sorted((REPO_ROOT / "resumes" / "ready_pdfs").glob("Sam_Ludwig_Resume_*.pdf"))
        self.assertEqual(len(resumes), 8)
        for p in resumes:
            pages = count_pdf_pages(p)
            self.assertIn(pages, (1, 2), f"{p.name} has {pages} pages (max 2)")

    def test_t1_f1_04_experience_claim_fixed_in_three_cover_letters_and_pdfs(self) -> None:
        pairs = [
            ("resumes/ahpra_cloud_infra/cover_letter.md", "resumes/ready_pdfs/Sam_Ludwig_Cover_Letter_AHPRA_Cloud_Infra.pdf"),
            ("resumes/servicestream_digital_support/cover_letter.md", "resumes/ready_pdfs/Sam_Ludwig_Cover_Letter_ServiceStream_Digital_Support.pdf"),
            ("resumes/vicgov_system_engineer/cover_letter.md", "resumes/ready_pdfs/Sam_Ludwig_Cover_Letter_VicGov_System_Engineer.pdf"),
        ]
        for md_rel, pdf_rel in pairs:
            md_txt = (REPO_ROOT / md_rel).read_text(encoding="utf-8")
            pdf_txt = extract_pdf_text(REPO_ROOT / pdf_rel)
            for label, txt in ((md_rel, md_txt), (pdf_rel, pdf_txt)):
                self.assertNotRegex(txt, r"over\s+8\s+years", label)
                self.assertNotRegex(txt, r"8\+\s*years", label)
                self.assertIn("6+ years", txt, label)

    def test_t1_f1_05_vicgov_cover_letter_typo_fixed(self) -> None:
        md_txt = (REPO_ROOT / "resumes/vicgov_system_engineer/cover_letter.md").read_text(encoding="utf-8")
        pdf_txt = extract_pdf_text(REPO_ROOT / "resumes/ready_pdfs/Sam_Ludwig_Cover_Letter_VicGov_System_Engineer.pdf")
        for txt in (md_txt, pdf_txt):
            self.assertIn("Victoria's 24x7 operations", txt)
            self.assertNotIn("Victoria' 24x7", txt)

    def test_t1_f1_06_render_resume_pdf_strip_confirm(self) -> None:
        with IsolatedWorkspace() as ws:
            src_md = ws.root / "resumes" / "vsba_tech_advisor" / "cover_letter.md"
            patched = ws.root / "patched_cover.md"
            out_pdf = ws.root / "patched_cover.pdf"
            body = src_md.read_text(encoding="utf-8")
            patched.write_text(
                f"## What Changed & Why\n- Internal note\n\n---\n\n{body}\n\nNote: {tok_confirm()} verify.\n",
                encoding="utf-8",
            )
            res = ws.run_python("scripts/render_resume_pdf.py", str(patched), str(out_pdf), "--strip-confirm")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(out_pdf.exists())
            self.assertEqual(count_pdf_pages(out_pdf), 1)
            txt = extract_pdf_text(out_pdf)
            self.assertIn("Samuel Ludwig", txt)
            self.assertNotIn(tok_confirm(), txt)
            self.assertNotIn("What Changed", txt)


@tier(1)
class TestTier1F2ListingsAndArchiveHygiene(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ws = IsolatedWorkspace().create()
        cls.ws.build_dashboard(check=True)
        cls.listings = cls.ws.read_listings()
        cls.state, _ = extract_built_state(cls.ws.root / "app" / "command_center.html")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.ws.cleanup()

    def test_t1_f2_01_listings_valid_and_zero_forbidden_tokens(self) -> None:
        self.assertIsInstance(self.listings, list)
        self.assertGreaterEqual(len(self.listings), 20)
        serialized = json.dumps(self.listings, ensure_ascii=False)
        self.assertEqual(scan_forbidden_literals(serialized), [], "Forbidden R2 tokens found in data/listings.json")
        self.assertNotRegex(serialized, re.compile(r"\b(barista|bartender|kitchen hand|hospitality|waitstaff|sommelier)\b", re.I))

    def test_t1_f2_02_edadv_and_pmps_sanitized(self) -> None:
        by_id = {x["id"]: x for x in self.listings}
        for lid in ("L-edadv-portmelb", "L-pmps-grounds"):
            self.assertIn(lid, by_id)
            blob = json.dumps(by_id[lid], ensure_ascii=False)
            self.assertNotIn(tok_wwcc(), blob)
            self.assertRegex(blob, re.compile(r"working with children", re.I))

    def test_t1_f2_03_hkroofing_casual_pay_floor_resolved(self) -> None:
        by_id = {x["id"]: x for x in self.listings}
        if "L-hkroofing-elwood" in by_id:
            item = by_id["L-hkroofing-elwood"]
            # Must not be an unflagged sub-$33.05/hr casual role
            is_casual = "casual" in (item.get("type") or "").lower()
            pay = item.get("pay") or ""
            nums = [float(x) for x in re.findall(r"\$(\d+(?:\.\d+)?)\s*(?:/hr)?", pay)]
            if is_casual and any(n < 33.05 for n in nums):
                # If kept at all, must be explicitly resolved/non-casual or explicitly flagged by guardrail-compliant metadata
                self.assertTrue(
                    item.get("casual_floor_flag") or "33.05" in (item.get("gaps") or ""),
                    "Sub-$33.05/hr casual listing must be excluded or resolved",
                )
                # And guardrail_check.py must accept the clean workspace
                res = self.ws.guardrail_check()
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_t1_f2_04_listings_enriched_with_channel_priority_pool_metadata(self) -> None:
        allowed_channels = {"direct", "warm", "recruiter", "seek_direct", "seek_search"}
        for item in self.state["listings"]:
            self.assertIn(item.get("channel_type"), allowed_channels, item.get("id"))
            self.assertIn(item.get("priority_tier"), (1, 2, 3), item.get("id"))
            self.assertIsInstance(item.get("priority_score"), (int, float), item.get("id"))
            self.assertIn("pool_warning", item, item.get("id"))
            pw = item["pool_warning"]
            self.assertTrue(pw is None or isinstance(pw, str), item.get("id"))

    def test_t1_f2_05_hospitality_excluded_from_built_archive_sample(self) -> None:
        sample = self.state.get("archive_sample", [])
        self.assertGreater(len(sample), 0)
        blob = json.dumps(sample, ensure_ascii=False)
        self.assertNotIn("Entrecôte", blob)
        self.assertNotRegex(blob, re.compile(r"\b(hospitality|" + tok_rsa() + r")\b", re.I))
        self.assertGreaterEqual(self.state["archived"], 300)

    def test_t1_f2_06_active_listings_schema_and_ready_pdf_refs(self) -> None:
        ready_names = {p.name for p in (self.ws.root / "resumes" / "ready_pdfs").glob("*.pdf")}
        for item in self.listings:
            for k in ("id", "company", "role", "apply_url", "resume_pdf"):
                self.assertTrue(item.get(k), f"Missing {k} on {item.get('id')}")
            self.assertIn(item.get("track"), ("A", "B"), item.get("id"))
            self.assertIsInstance(item.get("near"), bool, item.get("id"))
            self.assertIn(item["resume_pdf"], ready_names, item.get("id"))


@tier(1)
class TestTier1F3GuardrailValidator(unittest.TestCase):
    def test_t1_f3_01_clean_workspace_passes_guardrail_check(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            res = ws.guardrail_check()
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertRegex(res.stdout + res.stderr, re.compile(r"(0\s+violations|pass|ok|clean)", re.I))

    def test_t1_f3_02_rejects_forbidden_certs_and_licences_in_html_or_json(self) -> None:
        for token in (tok_az104(), tok_rsa(), tok_wwcc()):
            with self.subTest(token=token), IsolatedWorkspace() as ws:
                listings = ws.read_listings()
                listings[0]["notes"] = f"{listings[0].get('notes', '')} Requires {token}."
                ws.write_listings(listings)
                res = ws.guardrail_check()
                self.assertNotEqual(res.returncode, 0, f"Expected failure for {token}")
                self.assertIn("listings.json", res.stdout + res.stderr)

    def test_t1_f3_03_rejects_confirm_tag_and_over8_years(self) -> None:
        for token in (tok_confirm(), tok_over8(), tok_8plus()):
            with self.subTest(token=token), IsolatedWorkspace() as ws:
                listings = ws.read_listings()
                listings[0]["notes"] = f"{listings[0].get('notes', '')} Claim: {token}"
                ws.write_listings(listings)
                res = ws.guardrail_check()
                self.assertNotEqual(res.returncode, 0, f"Expected failure for {token}")
                self.assertRegex(res.stdout + res.stderr, re.compile(r"(listings\.json|confirm|years)", re.I))

            with self.subTest(cover_build_token=token), IsolatedWorkspace() as ws:
                md = ws.root / "resumes" / "vsba_tech_advisor" / "cover_letter.md"
                md.write_text(md.read_text(encoding="utf-8") + f"\nAdditional claim: {token}\n", encoding="utf-8")
                res_b = ws.build_dashboard(check=False)
                self.assertNotEqual(res_b.returncode, 0, f"Expected build_dashboard failure for {token} in cover_letter.md")
                self.assertRegex(res_b.stdout + res_b.stderr, re.compile(r"(command_center|confirm|years)", re.I))

    def test_t1_f3_04_rejects_hospitality_and_sub_floor_casual_pay(self) -> None:
        with IsolatedWorkspace() as ws:
            listings = ws.read_listings()
            listings[0]["type"] = "Casual"
            listings[0]["pay"] = "$29.50/hr"
            ws.write_listings(listings)
            res1 = ws.guardrail_check()
            self.assertNotEqual(res1.returncode, 0)

        with IsolatedWorkspace() as ws:
            listings = ws.read_listings()
            listings[0]["role"] = "Bartender / Hospitality Team Member"
            ws.write_listings(listings)
            res2 = ws.guardrail_check()
            self.assertNotEqual(res2.returncode, 0)

    def test_t1_f3_05_rejects_forbidden_token_inside_rendered_pdf(self) -> None:
        with IsolatedWorkspace() as ws:
            bad_html = ws.root / "bad_cover.html"
            bad_html.write_text(
                f"<!DOCTYPE html><html><body><h1>Samuel Ludwig</h1><p>I have {tok_over8()} of IT experience.</p></body></html>",
                encoding="utf-8",
            )
            target_pdf = ws.root / "resumes" / "ready_pdfs" / "Sam_Ludwig_Cover_Letter_VSBA_Tech_Advisor.pdf"
            with ChromeSession(1280, 800) as chrome:
                chrome.navigate(bad_html.as_uri())
                pdf_res = chrome.client.call("Page.printToPDF", {"printBackground": False})
                target_pdf.write_bytes(base64.b64decode(pdf_res["data"]))
            res = ws.guardrail_check()
            self.assertNotEqual(res.returncode, 0, "guardrail_check must inspect PDF text in ready_pdfs/")

    def test_t1_f3_06_build_dashboard_gates_on_guardrail_check(self) -> None:
        with IsolatedWorkspace() as ws:
            cc = ws.root / "app" / "command_center.html"
            prot = ws.root / "app" / "protected" / "index.html"
            cc.unlink(missing_ok=True)
            prot.unlink(missing_ok=True)

            tpl = ws.root / "app" / "template.html"
            tpl.write_text(tpl.read_text(encoding="utf-8") + f"\n<!-- {tok_az104()} -->\n", encoding="utf-8")

            res = ws.build_dashboard(check=False)
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse(cc.exists(), "Broken build must not emit command_center.html")
            self.assertFalse(prot.exists(), "Broken build must not emit protected/index.html")


@tier(1)
class TestTier1F4BuildAndCrypto(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ws = IsolatedWorkspace().create()
        cls.build_res = cls.ws.build_dashboard(check=True)
        cls.cc_path = cls.ws.root / "app" / "command_center.html"
        cls.prot_path = cls.ws.root / "app" / "protected" / "index.html"
        cls.state, cls.pdfs = extract_built_state(cls.cc_path)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.ws.cleanup()

    def test_t1_f4_01_build_preserves_markers_and_embeds_state_and_pdfs(self) -> None:
        self.assertEqual(self.build_res.returncode, 0)
        for key in ("today", "generated", "active", "listings", "metrics", "archived", "archive_sample", "last_run", "answer_bank", "pdfs_meta", "workflow_cmds"):
            self.assertIn(key, self.state, f"Missing S.{key}")
        self.assertEqual(len(self.pdfs), 13)

    def test_t1_f4_02_answer_bank_verified_facts_and_safe_not_held(self) -> None:
        ab = self.state["answer_bank"]
        basics = ab["basics"]
        self.assertEqual(basics["location"], "Balaclava VIC 3183")
        self.assertEqual(basics["experience_years"], "6+ years")
        self.assertIn("Australian Citizen", basics["work_rights"])

        certs = " ".join(ab["certs_held"])
        for cert in ("AZ-900", "ITIL 4 Foundation", "CSM", "ISO 27001"):
            self.assertIn(cert, certs)

        licences = " ".join(ab["licences_held"])
        self.assertIn("VIC", licences)
        self.assertIn("CPCCWHS101", licences)
        self.assertIn("ACMA Open Cabler", licences)

        timeline = json.dumps(ab["roles_timeline"])
        self.assertIn("2021", timeline)
        self.assertIn("2025", timeline)
        self.assertIn("2026", timeline)
        self.assertIn("2020", timeline)

        self.assertGreater(len(ab["not_held"]), 0)
        self.assertEqual(scan_forbidden_literals(json.dumps(ab, ensure_ascii=False)), [])

    def test_t1_f4_03_priority_and_outreach_compiled_onto_listings(self) -> None:
        by_id = {l["id"]: l for l in self.state["listings"]}
        for direct_id in ("L-tzv-sysengineer", "L-vsba-tech", "L-vicpol-prahran", "L-bayside-cleaner", "L-pmps-grounds"):
            self.assertEqual(by_id[direct_id]["priority_tier"], 1, direct_id)
            self.assertEqual(by_id[direct_id]["channel_type"], "direct", direct_id)

        seek_item = by_id["L-ahpra-cloud"]
        self.assertTrue(seek_item["pool_warning"], "SEEK search listing must carry pool_warning")

        for item in self.state["listings"]:
            self.assertTrue(item.get("quick_pitch"), item["id"])
            outreach = item.get("outreach_text") or {}
            self.assertTrue(outreach.get("subject"), item["id"])
            self.assertTrue(outreach.get("body"), item["id"])
            self.assertIn("to_hint", outreach, item["id"])
            self.assertIn("mailto_hint", outreach, item["id"])
            self.assertLess(len(outreach["body"].split()), 120, item["id"])

    def test_t1_f4_04_followup_text_compiled_for_stale_and_live_leads(self) -> None:
        active = self.state["active"]
        targets = [a for a in active if (a.get("age_days", 0) >= 7 and a.get("status") == "applied") or a.get("status") in ("screen", "technical", "final")]
        self.assertGreater(len(targets), 0)
        for row in targets:
            ft = row.get("followup_text")
            self.assertIsInstance(ft, dict, row["id"])
            self.assertTrue(ft.get("subject"), row["id"])
            self.assertTrue(ft.get("body"), row["id"])
            self.assertIn("to_hint", ft, row["id"])

    def test_t1_f4_05_pdfs_meta_and_workflow_cmds_accuracy(self) -> None:
        meta = self.state["pdfs_meta"]
        self.assertEqual(len(meta), 13)
        for fname, info in meta.items():
            disk_file = self.ws.root / "resumes" / "ready_pdfs" / fname
            self.assertTrue(disk_file.exists(), fname)
            self.assertEqual(info["filename"], fname)
            self.assertIn(info["kind"], ("resume", "cover"))
            self.assertEqual(info["bytes"], disk_file.stat().st_size)
            self.assertEqual(info["pages"], count_pdf_pages(disk_file))
            self.assertTrue(info.get("track"))

        wcmds = self.state["workflow_cmds"]
        self.assertTrue(wcmds.get("sync_rebuild_encrypt"))
        self.assertTrue(wcmds.get("redeploy"))

    def test_t1_f4_06_auto_encryption_and_sam989_decrypt(self) -> None:
        prot_text = self.prot_path.read_text(encoding="utf-8")
        self.assertNotIn("Triple Zero Victoria", prot_text)
        self.assertNotIn("/*__STATE_START__*/", prot_text)
        decrypted = decrypt_protected_html(self.prot_path, "sam989")
        self.assertEqual(decrypted, self.cc_path.read_text(encoding="utf-8"))


@tier(1)
class TestTier1F5LocalServerAPI(unittest.TestCase):
    def test_t1_f5_01_root_serves_command_center_and_health(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with LocalAppServer(ws) as srv:
                st_root, hdrs, body = srv.get_bytes("/")
                self.assertEqual(st_root, 200)
                self.assertIn("text/html", hdrs.get("content-type", ""))
                self.assertEqual(body.decode("utf-8"), (ws.root / "app" / "command_center.html").read_text(encoding="utf-8"))

                st_hp, hp = srv.get_json("/api/health")
                self.assertEqual(st_hp, 200)
                self.assertTrue(hp["ok"])
                self.assertEqual(hp["mode"], "local")
                self.assertTrue(hp.get("built_at"))

    def test_t1_f5_02_api_data_returns_full_s_contract(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with LocalAppServer(ws) as srv:
                st, data = srv.get_json("/api/data")
                self.assertEqual(st, 200)
                for key in ("active", "listings", "answer_bank", "pdfs_meta", "metrics", "archived", "last_run"):
                    self.assertIn(key, data, f"Missing {key} in /api/data")

    def test_t1_f5_03_pdfs_endpoint_serves_inline_pdf(self) -> None:
        fname = "Sam_Ludwig_Resume_VSBA_Tech_Advisor.pdf"
        with IsolatedWorkspace() as ws, LocalAppServer(ws) as srv:
            st, hdrs, body = srv.get_bytes(f"/pdfs/{fname}")
            self.assertEqual(st, 200)
            self.assertIn("application/pdf", hdrs.get("content-type", ""))
            self.assertIn("inline", hdrs.get("content-disposition", ""))
            self.assertIn(fname, hdrs.get("content-disposition", ""))
            self.assertTrue(body.startswith(b"%PDF-"))
            self.assertEqual(body, (ws.root / "resumes" / "ready_pdfs" / fname).read_bytes())

    def test_t1_f5_04_post_applications_create_and_update(self) -> None:
        with IsolatedWorkspace() as ws, LocalAppServer(ws) as srv:
            st_c, created = srv.post_json(
                "/api/applications",
                {
                    "company": "TestCo",
                    "role": "Cloud Eng",
                    "channel": "direct",
                    "resume_variant": "vsba-tech",
                    "fit_score": 5,
                    "url": "https://example.com/job/1",
                    "notes": "Submitted direct",
                },
            )
            self.assertEqual(st_c, 201, created)
            self.assertTrue(created["ok"])
            app_id = created["application"]["id"]
            self.assertEqual(created["application"]["channel"], "direct")

            st_u, updated = srv.post_json(
                "/api/applications/update",
                {"id": app_id, "status": "screen", "notes": "Phone screen booked"},
            )
            self.assertEqual(st_u, 200, updated)
            self.assertTrue(updated["ok"])
            self.assertEqual(updated["application"]["status"], "screen")
            self.assertEqual(updated["application"]["highest_stage"], "screen")
            self.assertEqual(updated["application"]["notes"], "Phone screen booked")

            on_disk = {a["id"]: a for a in ws.read_applications()}
            self.assertIn(app_id, on_disk)
            self.assertEqual(on_disk[app_id]["status"], "screen")
            self.assertEqual(on_disk[app_id]["notes"], "Phone screen booked")

    def test_t1_f5_05_post_sync_ui_reconciles_ov_overrides(self) -> None:
        with IsolatedWorkspace() as ws, LocalAppServer(ws) as srv:
            existing_id = ws.read_applications()[0]["id"]
            st, res = srv.post_json(
                "/api/sync-ui",
                {
                    "ov": {
                        "L:L-vsba-tech": {"applied_at": "2026-11-29", "steps": {"open": True}},
                        existing_id: {"note": "Synced note", "status": "final"},
                    }
                },
            )
            self.assertEqual(st, 200, res)
            self.assertTrue(res["ok"])
            self.assertGreaterEqual(res["created"], 1)
            self.assertGreaterEqual(res["updated"], 1)

            apps = ws.read_applications()
            vsba = [a for a in apps if "VSBA" in a["company"]]
            self.assertEqual(len(vsba), 1)
            self.assertEqual(vsba[0]["channel"], "direct")
            upd = next(a for a in apps if a["id"] == existing_id)
            self.assertIn("Synced note", upd["notes"])
            self.assertEqual(upd["status"], "final")

    def test_t1_f5_06_post_rebuild_and_refresh_safety(self) -> None:
        with IsolatedWorkspace() as ws, LocalAppServer(ws) as srv:
            cc = ws.root / "app" / "command_center.html"
            prot = ws.root / "app" / "protected" / "index.html"
            cc.unlink(missing_ok=True)
            prot.unlink(missing_ok=True)

            st_rb, rb = srv.post_json("/api/rebuild", {})
            self.assertEqual(st_rb, 200, rb)
            self.assertTrue(rb["ok"])
            self.assertGreater(rb["command_center_bytes"], 0)
            self.assertGreater(rb["protected_bytes"], 0)
            self.assertTrue(cc.exists())
            self.assertTrue(prot.exists())

            st_rf, rf = srv.post_json("/api/refresh", {"no_gmail": True, "no_drive": True})
            self.assertEqual(st_rf, 200, rf)
            self.assertTrue(rf["ok"])
            calls = ws.read_cli_calls()
            self.assertFalse(any(c.startswith("gdrive ") for c in calls))
            self.assertFalse(any(c.startswith("gmail ") for c in calls))


@tier(1)
class TestTier1F6CLISyncAndDeployWorkflow(unittest.TestCase):
    def test_t1_f6_01_job_cli_sync_ui_creates_new_applied_listings(self) -> None:
        with IsolatedWorkspace() as ws:
            exp = ws.root / "export.json"
            exp.write_text(
                json.dumps({"L:L-tzv-sysengineer": {"applied_at": "2026-11-29", "steps": {"open": True, "resume": True}}}),
                encoding="utf-8",
            )
            res = ws.job_cli("sync-ui", str(exp))
            self.assertEqual(res.returncode, 0, res.stderr)
            apps = ws.read_applications()
            tzv = [a for a in apps if "Triple Zero Victoria" in a["company"]]
            self.assertEqual(len(tzv), 1)
            self.assertEqual(tzv[0]["channel"], "direct")
            self.assertIn("VicGov", tzw_variant := tzv[0].get("resume_variant", ""))
            self.assertTrue(tzw_variant)

    def test_t1_f6_02_job_cli_sync_ui_updates_existing_and_archives(self) -> None:
        with IsolatedWorkspace() as ws:
            apps_before = ws.read_applications()
            target_upd = apps_before[3]["id"]
            target_arch = apps_before[4]["id"]
            arch_before_count = len(ws.read_archive())

            exp = ws.root / "export.json"
            exp.write_text(
                json.dumps(
                    {
                        target_upd: {"status": "technical", "note": "Updated via UI"},
                        target_arch: {"archived": True},
                    }
                ),
                encoding="utf-8",
            )
            res = ws.job_cli("sync-ui", str(exp))
            self.assertEqual(res.returncode, 0, res.stderr)

            apps_after = {a["id"]: a for a in ws.read_applications()}
            self.assertIn(target_upd, apps_after)
            self.assertEqual(apps_after[target_upd]["status"], "technical")
            self.assertIn("Updated via UI", apps_after[target_upd]["notes"])
            self.assertTrue(any(h.get("note") == "Updated via UI" or h.get("status") == "technical" for h in apps_after[target_upd].get("history", [])))

            self.assertNotIn(target_arch, apps_after)
            arch_after = ws.read_archive()
            self.assertEqual(len(arch_after), arch_before_count + 1)
            self.assertTrue(any(a["id"] == target_arch for a in arch_after))

    def test_t1_f6_03_refresh_no_gmail_no_drive_safety_and_enrichment(self) -> None:
        with IsolatedWorkspace() as ws:
            res = ws.refresh("--no-gmail", "--no-drive")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(ws.read_cli_calls(), [])
            apps = ws.read_applications()
            self.assertGreater(len(apps), 0)
            for row in apps:
                self.assertIn("age_days", row)
                self.assertIn("next_action", row)
                self.assertIn("priority", row)
            self.assertTrue((ws.root / "app" / "command_center.html").exists())

    def test_t1_f6_04_refresh_gmail_contract_strictly_readonly(self) -> None:
        with IsolatedWorkspace() as ws:
            sample_gmail = (
                "--- Message 1 ---\n"
                "Date: Sat, 28 Nov 2026 10:00:00 +1100\n"
                "From: Careers <careers@example.com>\n"
                "Subject: Thank you for applying to Acme Corp - Cloud Engineer\n"
            )
            ws.install_mock_gmail(sample_gmail)
            res = ws.refresh("--no-drive")
            self.assertEqual(res.returncode, 0, res.stderr)
            calls = ws.read_cli_calls()
            gmail_calls = [c for c in calls if c.startswith("gmail ")]
            self.assertGreater(len(gmail_calls), 0)
            for gc in gmail_calls:
                self.assertTrue(gc.startswith("gmail readonly read "), gc)
            self.assertFalse(any(c.startswith("gdrive ") for c in calls))

    def test_t1_f6_05_deploy_gcloud_runs_guardrail_and_stages_protected_html(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.install_mock_gcloud("e2e-jcc-proj")
            res = ws.run_shell("scripts/deploy_gcloud.sh")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(
                (ws.root / "deploy" / "index.html").read_bytes(),
                (ws.root / "app" / "protected" / "index.html").read_bytes(),
            )
            calls = ws.read_cli_calls()
            deploy_calls = [c for c in calls if c.startswith("gcloud run deploy")]
            self.assertEqual(len(deploy_calls), 1, calls)
            self.assertIn("--port 8080", deploy_calls[0])

    def test_t1_f6_06_dockerfile_and_nginx_security_headers_contract(self) -> None:
        dockerfile = (REPO_ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
        conf = (REPO_ROOT / "deploy" / "default.conf").read_text(encoding="utf-8")
        self.assertIn("EXPOSE 8080", dockerfile)
        self.assertIn("/usr/share/nginx/html/index.html", dockerfile)
        self.assertIn("listen 8080", conf)
        self.assertIn('X-Robots-Tag "noindex, nofollow"', conf)
        self.assertIn('X-Content-Type-Options "nosniff"', conf)
        self.assertIn('Referrer-Policy "no-referrer"', conf)


if __name__ == "__main__":
    unittest.main()
