"""Tier 3: Cross-Feature Pairwise Combination E2E Tests (T3-01 .. T3-14)."""

from __future__ import annotations

import json
import re
import time
import unittest

try:
    from tests.e2e.cdp_client import ChromeSession
    from tests.e2e.harness import (
        IsolatedWorkspace,
        LocalAppServer,
        StaticAppServer,
        decrypt_protected_html,
        extract_built_state,
        extract_pdf_text,
        scan_forbidden_literals,
        tier,
        tok_az104,
        ui_click_card_action,
        ui_click_filter_pill,
        ui_dialog_state,
        ui_open_answer_bank,
        ui_pdf_modal_state,
        ui_pipeline_layout,
        ui_queue_cards,
        ui_switch_tab,
    )
except ImportError:
    from cdp_client import ChromeSession
    from harness import (
        IsolatedWorkspace,
        LocalAppServer,
        StaticAppServer,
        decrypt_protected_html,
        extract_built_state,
        extract_pdf_text,
        scan_forbidden_literals,
        tier,
        tok_az104,
        ui_click_card_action,
        ui_click_filter_pill,
        ui_dialog_state,
        ui_open_answer_bank,
        ui_pdf_modal_state,
        ui_pipeline_layout,
        ui_queue_cards,
        ui_switch_tab,
    )


@tier(3)
class TestTier3Combinations(unittest.TestCase):
    def test_t3_01_queue_filter_apply_status_sync_rebuild_and_decrypt(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with LocalAppServer(ws) as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                ui_switch_tab(chrome, "Apply queue")
                ui_click_filter_pill(chrome, "Direct Portals")
                ui_click_card_action(chrome, "L-vsba-tech", "copy-cover", "Copy Cover")
                ui_click_card_action(chrome, "L-vsba-tech", "mark-applied", "I submitted it")
                chrome.wait_for("Boolean(ov['L:L-vsba-tech'] && ov['L:L-vsba-tech'].server_id)", timeout=5.0)

                ui_switch_tab(chrome, "Pipeline")
                chrome.eval(
                    """(() => {
                        const card = [...document.querySelectorAll('.k, [data-app-id]')].find(el => el.textContent.includes('VSBA'));
                        const tog = [...card.querySelectorAll('a, button')].find(el => /note/i.test(el.textContent));
                        if (tog) tog.click();
                        const ta = card.querySelector('textarea, input[type="text"]');
                        ta.value = 'T3-01 VSBA note';
                        ta.dispatchEvent(new Event('change', {bubbles: true}));
                        const sel = card.querySelector('select');
                        sel.value = 'screen';
                        sel.dispatchEvent(new Event('change', {bubbles: true}));
                    })()"""
                )
                deadline = time.monotonic() + 5.0
                vsba_pre = None
                while time.monotonic() < deadline:
                    chrome.client.pump(0.1)
                    vsba_pre = next((a for a in ws.read_applications() if "VSBA" in a["company"]), None)
                    if vsba_pre and vsba_pre.get("status") == "screen" and "T3-01 VSBA note" in (vsba_pre.get("notes") or ""):
                        break
                self.assertIsNotNone(vsba_pre)
                self.assertEqual(vsba_pre["status"], "screen")
                self.assertIn("T3-01 VSBA note", vsba_pre["notes"])

                ui_switch_tab(chrome, "Insights")
                chrome.eval(
                    """(() => {
                        const syncBtn = document.querySelector('#wf-sync-btn') || [...document.querySelectorAll('#main button')].find(b => /sync local/i.test(b.textContent));
                        if (syncBtn) syncBtn.click();
                    })()"""
                )
                chrome.wait_for("Boolean(!document.querySelector('#wf-sync-btn') || !document.querySelector('#wf-sync-btn').disabled)", timeout=10.0)
                chrome.eval("window.__jccRebuilt = false;")
                chrome.eval(
                    """(() => {
                        const rb = document.querySelector('#wf-rebuild-btn') || [...document.querySelectorAll('#main button')].find(b => /rebuild/i.test(b.textContent));
                        if (rb) rb.click();
                    })()"""
                )
                chrome.wait_for("Boolean(window.__jccRebuilt)", timeout=15.0)

                apps = ws.read_applications()
                vsba = next(a for a in apps if "VSBA" in a["company"])
                self.assertEqual(vsba["channel"], "direct")
                self.assertEqual(vsba["status"], "screen")
                self.assertIn("T3-01 VSBA note", vsba["notes"])

                # Decrypt regenerated protected/index.html and render in Chrome
                plain = decrypt_protected_html(ws.root / "app" / "protected" / "index.html", "sam989")
                self.assertIn("VSBA", plain)
                chrome.clear_errors()
                chrome.navigate((ws.root / "app" / "protected" / "index.html").as_uri())
                chrome.unlock_protected("sam989", expect_success=True)
                ui_switch_tab(chrome, "Pipeline")
                screen_text = chrome.eval("document.querySelector('#main').textContent")
                self.assertIn("VSBA", screen_text)
                self.assertEqual(chrome.page_errors(), [])

    def test_t3_02_encrypted_mode_full_triage(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(f"{srv.base_url}/protected/index.html")
                chrome.unlock_protected("sam989", expect_success=True)
                ui_switch_tab(chrome, "Apply queue")
                ui_open_answer_bank(chrome)
                body_txt = chrome.eval("document.body.innerText")
                self.assertIn("Balaclava VIC 3183", body_txt)
                self.assertIn("AZ-900", body_txt)
                self.assertRegex(body_txt, re.compile(r"working with children", re.I))

                ui_click_card_action(chrome, "L-vsba-tech", "open-outreach", "Outreach")
                dlg = ui_dialog_state(chrome)
                self.assertTrue(dlg["open"])
                self.assertTrue((dlg["mailtoHref"] or "").startswith("mailto:"))
                chrome.press_key("Escape")

                ui_click_card_action(chrome, "L-vsba-tech", "preview-resume", "View PDF")
                self.assertTrue(ui_pdf_modal_state(chrome)["visible"])
                chrome.eval("closePdf()")
                self.assertFalse(ui_pdf_modal_state(chrome)["visible"])
                self.assertEqual(chrome.page_errors(), [])

    def test_t3_03_clean_content_guardrail_build_encrypt_pipeline(self) -> None:
        with IsolatedWorkspace() as ws:
            self.assertEqual(ws.build_dashboard(check=True).returncode, 0)
            self.assertEqual(ws.guardrail_check().returncode, 0)
            cc_path = ws.root / "app" / "command_center.html"
            prot_path = ws.root / "app" / "protected" / "index.html"
            state, pdfs = extract_built_state(cc_path)
            self.assertEqual(len(pdfs), 13)
            for fname in pdfs:
                txt = extract_pdf_text(ws.root / "resumes" / "ready_pdfs" / fname)
                self.assertEqual(scan_forbidden_literals(txt), [], fname)
            self.assertNotIn("Entrecôte", json.dumps(state["archive_sample"], ensure_ascii=False))
            self.assertEqual(decrypt_protected_html(prot_path, "sam989"), cc_path.read_text(encoding="utf-8"))

    def test_t3_04_guardrail_blocks_both_api_rebuild_and_deploy_gcloud(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            ws.install_mock_gcloud("e2e-proj")
            cc_before = (ws.root / "app" / "command_center.html").read_bytes()
            deploy_idx = ws.root / "deploy" / "index.html"
            deploy_idx.write_bytes(b"clean-sentinel")

            listings = ws.read_listings()
            listings[0]["notes"] += f" {tok_az104()}"
            ws.write_listings(listings)

            with LocalAppServer(ws) as srv:
                st, rb = srv.post_json("/api/rebuild", {})
                self.assertIn(st, (400, 422, 500))
                self.assertFalse(rb.get("ok", True))

            res_dep = ws.run_shell("scripts/deploy_gcloud.sh")
            self.assertNotEqual(res_dep.returncode, 0)
            self.assertEqual((ws.root / "app" / "command_center.html").read_bytes(), cc_before)
            self.assertEqual(deploy_idx.read_bytes(), b"clean-sentinel")

    def test_t3_05_static_file_export_to_cli_sync_refresh_and_server_api(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with ChromeSession(1280, 800) as chrome:
                chrome.navigate((ws.root / "app" / "command_center.html").as_uri(), wait_js="Boolean(typeof S === 'object')")
                chrome.clear_storage()
                chrome.reload(wait_js="Boolean(typeof S === 'object')")
                ui_switch_tab(chrome, "Apply queue")
                ui_click_card_action(chrome, "L-vicpol-prahran", "mark-applied", "I submitted it")
                chrome.eval("ov['L:L-vicpol-prahran'].note = 'Static export note'; save();")
                ov_json = chrome.eval("localStorage.getItem('jcc.v2')")

            exp_file = ws.root / "export_static.json"
            exp_file.write_text(ov_json, encoding="utf-8")
            self.assertEqual(ws.job_cli("sync-ui", str(exp_file)).returncode, 0)
            self.assertEqual(ws.refresh("--no-gmail", "--no-drive").returncode, 0)

            with LocalAppServer(ws) as srv:
                st, data = srv.get_json("/api/data")
                self.assertEqual(st, 200)
                vicpol = next((a for a in data["active"] if "Victoria Police" in a["company"]), None)
                self.assertIsNotNone(vicpol)
                self.assertEqual(vicpol["channel"], "direct")
                self.assertIn("Static export note", vicpol["notes"])
                self.assertIn("age_days", vicpol)
                self.assertIn("next_action", vicpol)

    def test_t3_06_channel_preservation_updates_insights_metrics(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with LocalAppServer(ws) as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                ui_switch_tab(chrome, "Apply queue")
                ui_click_card_action(chrome, "L-tzv-sysengineer", "mark-applied", "I submitted it")
                chrome.wait_for("Boolean(ov['L:L-tzv-sysengineer'] && ov['L:L-tzv-sysengineer'].server_id)", timeout=5.0)
                ui_click_card_action(chrome, "L-ahpra-cloud", "mark-applied", "I submitted it")
                chrome.wait_for("Boolean(ov['L:L-ahpra-cloud'] && ov['L:L-ahpra-cloud'].server_id)", timeout=5.0)

                deadline = time.monotonic() + 2.5
                tzv = ahpra = None
                while time.monotonic() < deadline:
                    apps = ws.read_applications()
                    tzv = next((a for a in apps if "Triple Zero" in a["company"]), None)
                    ahpra = next((a for a in apps if "AHPRA" in a["company"]), None)
                    if tzv and ahpra:
                        break
                    chrome.client.pump(0.1)
                self.assertIsNotNone(tzv)
                self.assertIsNotNone(ahpra)
                self.assertEqual(tzv["channel"], "direct")
                self.assertEqual(ahpra["channel"], "seek_search")

                ui_switch_tab(chrome, "Insights")
                self.assertEqual(chrome.page_errors(), [])

    def test_t3_07_server_pdfs_and_ui_modal_desktop_and_mobile(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            fname = "Sam_Ludwig_Resume_VSBA_Tech_Advisor.pdf"
            with LocalAppServer(ws) as srv, ChromeSession(1280, 800) as chrome:
                st, hdrs, pdf_bytes = srv.get_bytes(f"/pdfs/{fname}")
                self.assertEqual(st, 200)
                self.assertIn("application/pdf", hdrs.get("content-type", ""))
                self.assertEqual(pdf_bytes, (ws.root / "resumes" / "ready_pdfs" / fname).read_bytes())

                chrome.navigate(
                    f"{srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                ui_switch_tab(chrome, "Apply queue")
                ui_click_card_action(chrome, "L-vsba-tech", "preview-resume", "View PDF")
                self.assertTrue(ui_pdf_modal_state(chrome)["visible"])
                chrome.eval("closePdf()")

                chrome.set_viewport(390, 844, mobile=True, scale=2.0)
                ui_click_card_action(chrome, "L-vsba-tech", "preview-resume", "View PDF")
                mob_st = ui_pdf_modal_state(chrome)
                self.assertTrue(mob_st["visible"])
                self.assertLessEqual(mob_st["boxRect"]["right"], 390.5)
                chrome.eval("closePdf()")
                self.assertEqual(chrome.page_errors(), [])

    def test_t3_08_pool_warning_and_knockout_guard_together(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(f"{srv.base_url}/command_center.html", wait_js="Boolean(document.querySelector('#nav button'))")
                ui_switch_tab(chrome, "Apply queue")
                ui_click_filter_pill(chrome, "Track A")
                cards = ui_queue_cards(chrome)
                ahpra = next(c for c in cards if "AHPRA" in c["title"])
                edadv = next(c for c in cards if "Education Advantage" in c["title"])
                self.assertIn("Pair with Direct Outreach", ahpra["text"])
                self.assertRegex(edadv["text"], re.compile(r"working with children", re.I))
                self.assertEqual(scan_forbidden_literals(edadv["text"]), [])

    def test_t3_09_followup_nudge_composer_to_mark_done(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with LocalAppServer(ws) as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                clicked = chrome.eval(
                    """(() => {
                        const row = [...document.querySelectorAll('#main .item, #main [data-app-id]')].find(el => el.textContent.includes('Telecommunications HFC'));
                        const btn = row && [...row.querySelectorAll('button')].find(b => /follow.?up|draft/i.test(b.textContent));
                        if (!btn) return false;
                        btn.click();
                        return true;
                    })()"""
                )
                self.assertTrue(clicked)
                dlg = ui_dialog_state(chrome)
                self.assertTrue(dlg["open"])
                self.assertTrue((dlg["mailtoHref"] or "").startswith("mailto:"))
                chrome.eval(
                    """(() => {
                        const dlg = [...document.querySelectorAll('[role="dialog"]')].find(el => el.id !== 'pdfmodal' && getComputedStyle(el).display !== 'none');
                        const copyBtn = [...dlg.querySelectorAll('button')].find(b => /copy/i.test(b.textContent));
                        if (copyBtn) copyBtn.click();
                        const closeBtn = [...dlg.querySelectorAll('button')].find(b => /close|cancel|✕/i.test(b.textContent));
                        if (closeBtn) closeBtn.click();
                    })()"""
                )
                chrome.client.pump(0.1)
                self.assertGreater(len(chrome.get_spies()["copied"]), 0)

                chrome.eval(
                    """(() => {
                        const row = [...document.querySelectorAll('#main .item, #main [data-app-id]')].find(el => el.textContent.includes('Telecommunications HFC'));
                        const btn = [...row.querySelectorAll('button')].find(b => /done/i.test(b.textContent));
                        if (btn) btn.click();
                    })()"""
                )
                deadline = time.monotonic() + 5.0
                persisted = False
                while time.monotonic() < deadline:
                    chrome.client.pump(0.1)
                    row = next((a for a in ws.read_applications() if a["id"] == "g05680496"), None)
                    if row and row.get("followed_at"):
                        persisted = True
                        break
                self.assertTrue(persisted, "followed_at did not persist before reload")
                chrome.reload(
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                due_txt = chrome.eval(
                    """(() => {
                        const h2 = [...document.querySelectorAll('#main h2')].find(h => /follow-ups due/i.test(h.textContent));
                        return h2 && h2.nextElementSibling ? h2.nextElementSibling.textContent : '';
                    })()"""
                )
                self.assertNotIn("Telecommunications HFC", due_txt)
                self.assertEqual(chrome.page_errors(), [])

    def test_t3_10_keyboard_driven_queue_workflow(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(f"{srv.base_url}/command_center.html", wait_js="Boolean(document.querySelector('#nav button'))")
                chrome.press_key("2")
                chrome.press_key("/")
                chrome.type_text_slowly("VSBA")
                chrome.press_key("Escape")
                self.assertEqual(len(ui_queue_cards(chrome)), 1)
                chrome.press_key("r")
                chrome.press_key("c")
                chrome.press_key("a")
                self.assertGreater(len(chrome.get_spies()["createdUrls"]), 0)
                self.assertGreater(len(chrome.get_spies()["copied"]), 0)
                self.assertEqual(ui_queue_cards(chrome), [])

    def test_t3_11_mobile_encrypted_unlock_and_stacked_pipeline_edit(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(390, 844, mobile=True, scale=2.0) as chrome:
                chrome.navigate(f"{srv.base_url}/protected/index.html")
                chrome.unlock_protected("sam989", expect_success=True)
                self.assertTrue(chrome.check_no_horizontal_overflow())
                ui_switch_tab(chrome, "Pipeline")
                lay = ui_pipeline_layout(chrome)
                self.assertLessEqual(lay["scrollWidth"], 390)
                self.assertGreaterEqual(len({c["y"] for c in lay["columns"]}), 3)

                chrome.eval(
                    """(() => {
                        const card = document.querySelector('#main .k, #main [data-app-id]');
                        const tog = [...card.querySelectorAll('a, button')].find(el => /note/i.test(el.textContent));
                        if (tog) tog.click();
                        const ta = card.querySelector('textarea, input[type="text"]');
                        ta.value = 'Mobile note saved';
                        ta.dispatchEvent(new Event('change', {bubbles: true}));
                        const sel = card.querySelector('select');
                        sel.value = 'offer';
                        sel.dispatchEvent(new Event('change', {bubbles: true}));
                    })()"""
                )
                chrome.client.pump(0.15)
                self.assertIn("Mobile note saved", chrome.eval("localStorage.getItem('jcc.v2') || ''"))
                self.assertEqual(chrome.page_errors(), [])

    def test_t3_12_cover_text_cover_pdf_and_resume_pdf_consistency(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            state, _ = extract_built_state(ws.root / "app" / "command_center.html")
            ss = next(l for l in state["listings"] if l["id"] == "L-servicestream")
            self.assertIn("8+ years", ss["cover_text"])
            self.assertNotIn("over 8 " + "years", ss["cover_text"].lower())

            cov_pdf_txt = extract_pdf_text(ws.root / "resumes" / "ready_pdfs" / ss["cover_letter_pdf"])
            res_pdf_txt = extract_pdf_text(ws.root / "resumes" / "ready_pdfs" / ss["resume_pdf"])
            self.assertIn("8+ years", cov_pdf_txt)
            self.assertIn("Service Stream", cov_pdf_txt)
            self.assertNotIn("over 8 " + "years", cov_pdf_txt.lower())
            self.assertIn("Ludwig", res_pdf_txt)
            self.assertEqual(scan_forbidden_literals(cov_pdf_txt + " " + res_pdf_txt), [])

    def test_t3_13_track_ab_filtering_proximity_sorting_mobile_view(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(390, 844, mobile=True, scale=2.0) as chrome:
                chrome.navigate(f"{srv.base_url}/command_center.html", wait_js="Boolean(document.querySelector('#nav button'))")
                ui_switch_tab(chrome, "Apply queue")
                ui_click_filter_pill(chrome, "Track B")
                cards = ui_queue_cards(chrome)
                titles = [c["title"] for c in cards]
                bayside_idx = next(i for i, t in enumerate(titles) if "Bayside City Council" in t)
                chandler_idx = next(i for i, t in enumerate(titles) if "Chandler Services" in t)
                self.assertLess(bayside_idx, chandler_idx)
                self.assertTrue(chrome.check_no_horizontal_overflow())

                ui_click_filter_pill(chrome, "Near Balaclava")
                self.assertTrue(chrome.check_no_horizontal_overflow())
                ui_click_filter_pill(chrome, "All")
                self.assertTrue(chrome.check_no_horizontal_overflow())

    def test_t3_14_server_rebuild_and_deploy_gcloud_staging_parity(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.install_mock_gcloud("e2e-proj")
            with LocalAppServer(ws) as srv:
                st, rb = srv.post_json("/api/rebuild", {})
                self.assertEqual(st, 200, rb)
                self.assertTrue(rb["ok"])
            res = ws.run_shell("scripts/deploy_gcloud.sh")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(
                (ws.root / "deploy" / "index.html").read_bytes(),
                (ws.root / "app" / "protected" / "index.html").read_bytes(),
            )
            plain = decrypt_protected_html(ws.root / "deploy" / "index.html", "sam989")
            self.assertEqual(plain, (ws.root / "app" / "command_center.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
