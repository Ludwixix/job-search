"""Tier 4: Real-World End-to-End Application Scenarios (T4-01 .. T4-07)."""

from __future__ import annotations

import json
import time
import unittest
from urllib.parse import unquote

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
        tok_over8,
        ui_click_card_action,
        ui_click_filter_pill,
        ui_dialog_state,
        ui_fill_dialog_field,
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
        tok_over8,
        ui_click_card_action,
        ui_click_filter_pill,
        ui_dialog_state,
        ui_fill_dialog_field,
        ui_open_answer_bank,
        ui_pdf_modal_state,
        ui_pipeline_layout,
        ui_queue_cards,
        ui_switch_tab,
    )


@tier(4)
class TestTier4Scenarios(unittest.TestCase):
    def test_t4_01_direct_vicgov_vsba_application_end_to_end(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with LocalAppServer(ws) as srv, ChromeSession(1280, 800) as chrome:
                chrome.grant_clipboard_permissions(srv.base_url)
                chrome.navigate(
                    f"{srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                ui_switch_tab(chrome, "Apply queue")
                ui_click_filter_pill(chrome, "Direct Portals")
                cards = ui_queue_cards(chrome)
                self.assertTrue(any("VSBA" in c["title"] for c in cards))

                # Open Answer Bank and copy verified facts
                ui_open_answer_bank(chrome)
                chrome.eval(
                    """(() => {
                        for (const want of ['Balaclava VIC 3183', 'Australian Citizen', '6+ years', 'AZ-900']) {
                            const b = [...document.querySelectorAll('#ab-drawer button.chip, [data-ab-copy], [data-copy-chip], button')].find(x => x.textContent.includes(want));
                            if (b) b.click();
                        }
                    })()"""
                )
                chrome.client.pump(0.12)
                copied_ab = " | ".join(chrome.get_spies()["copied"])
                self.assertIn("Balaclava VIC 3183", copied_ab)

                # Preview resume PDF and close
                ui_click_card_action(chrome, "L-vsba-tech", "preview-resume", "View PDF")
                st_res = ui_pdf_modal_state(chrome)
                self.assertTrue(st_res["visible"])
                self.assertEqual(st_res["name"], "Sam_Ludwig_Resume_VSBA_Tech_Advisor.pdf")
                chrome.eval("closePdf()")

                # Copy cover letter & open portal
                ui_click_card_action(chrome, "L-vsba-tech", "copy-cover", "Copy Cover")
                ui_click_card_action(chrome, "L-vsba-tech", "open-job", "Open")
                self.assertTrue(any("careers.vic.gov.au" in o["url"] for o in chrome.get_spies()["opened"]))

                # Submit
                ui_click_card_action(chrome, "L-vsba-tech", "mark-applied", "I submitted it")
                chrome.wait_for("Boolean(ov['L:L-vsba-tech'] && ov['L:L-vsba-tech'].server_id)", timeout=5.0)

                # Pipeline note
                ui_switch_tab(chrome, "Pipeline")
                chrome.eval(
                    """(() => {
                        const card = [...document.querySelectorAll('.k, [data-app-id]')].find(el => el.textContent.includes('VSBA'));
                        const tog = [...card.querySelectorAll('a, button')].find(el => /note/i.test(el.textContent));
                        if (tog) tog.click();
                        const ta = card.querySelector('textarea, input[type="text"]');
                        ta.value = 'Applied via Careers Vic portal';
                        ta.dispatchEvent(new Event('change', {bubbles: true}));
                    })()"""
                )
                chrome.client.pump(0.35)

                # Rebuild via Workflow Panel
                ui_switch_tab(chrome, "Insights")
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
                self.assertEqual(vsba["status"], "applied")
                self.assertIn("Applied via Careers Vic portal", vsba["notes"])

                # Decrypt and verify in Chrome
                chrome.navigate(f"{srv.base_url}/protected/index.html")
                chrome.unlock_protected("sam989", expect_success=True)
                ui_switch_tab(chrome, "Pipeline")
                self.assertIn("VSBA", chrome.eval("document.querySelector('#main').textContent"))
                self.assertEqual(scan_forbidden_literals(chrome.eval("document.documentElement.innerHTML")), [])
                self.assertEqual(chrome.page_errors(), [])

    def test_t4_02_seek_high_pool_paired_with_direct_outreach_ahpra(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with LocalAppServer(ws) as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                ui_switch_tab(chrome, "Apply queue")
                chrome.fill("#search", "AHPRA")
                cards = ui_queue_cards(chrome)
                self.assertEqual(len(cards), 1)
                self.assertIn("Pair with Direct Outreach", cards[0]["text"])

                ui_click_card_action(chrome, "L-ahpra-cloud", "open-outreach", "Outreach")
                dlg = ui_dialog_state(chrome)
                self.assertTrue(dlg["open"])
                self.assertLess(len((dlg["body"] or "").split()), 120)

                ui_fill_dialog_field(chrome, "subject", "AHPRA Cloud Infra - Sam Ludwig")
                ui_fill_dialog_field(chrome, "body", "Hi Hiring Team, 6+ years Azure/M365 & Essential 8 governance.")
                chrome.clear_requests()
                chrome.clear_spies()
                chrome.eval(
                    """(() => {
                        const dlg = [...document.querySelectorAll('[role="dialog"]')].find(el => el.id !== 'pdfmodal' && getComputedStyle(el).display !== 'none');
                        [...dlg.querySelectorAll('button')].find(b => /copy/i.test(b.textContent)).click();
                    })()"""
                )
                chrome.client.pump(0.1)
                self.assertIn("8+ years", chrome.get_spies()["copied"][-1])
                href = ui_dialog_state(chrome)["mailtoHref"] or ""
                self.assertIn("AHPRA Cloud Infra", unquote(href))
                self.assertEqual(chrome.client.requests, [])
                chrome.press_key("Escape")

                ui_click_card_action(chrome, "L-ahpra-cloud", "preview-resume", "View PDF")
                self.assertEqual(ui_pdf_modal_state(chrome)["name"], "Sam_Ludwig_Resume_AHPRA_Cloud_Infra.pdf")
                chrome.eval("closePdf()")

                ui_click_card_action(chrome, "L-ahpra-cloud", "mark-applied", "I submitted it")
                chrome.wait_for("Boolean(ov['L:L-ahpra-cloud'] && ov['L:L-ahpra-cloud'].server_id)", timeout=5.0)

                deadline = time.monotonic() + 2.5
                ahpra = None
                while time.monotonic() < deadline:
                    ahpra = next((a for a in ws.read_applications() if "AHPRA" in a["company"]), None)
                    if ahpra:
                        break
                    chrome.client.pump(0.1)
                self.assertIsNotNone(ahpra)
                self.assertEqual(ahpra["channel"], "seek_search")
                self.assertEqual(chrome.page_errors(), [])

    def test_t4_03_live_lead_and_stale_followup_workflow(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with LocalAppServer(ws) as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                today_txt = chrome.eval("document.body.innerText")
                self.assertIn("Hawkmoon Solutions", today_txt)
                self.assertIn("Telecommunications HFC Network Technician", today_txt)

                # Open follow-up composer on g05680496, copy, close, mark Done
                chrome.eval(
                    """(() => {
                        const row = [...document.querySelectorAll('#main .item, #main [data-app-id]')].find(el => el.textContent.includes('Telecommunications HFC'));
                        [...row.querySelectorAll('button')].find(b => /follow.?up|draft/i.test(b.textContent)).click();
                    })()"""
                )
                chrome.client.pump(0.1)
                self.assertTrue(ui_dialog_state(chrome)["open"])
                chrome.eval(
                    """(() => {
                        const dlg = [...document.querySelectorAll('[role="dialog"]')].find(el => el.id !== 'pdfmodal' && getComputedStyle(el).display !== 'none');
                        [...dlg.querySelectorAll('button')].find(b => /copy/i.test(b.textContent)).click();
                        [...dlg.querySelectorAll('button')].find(b => /close|cancel|✕/i.test(b.textContent)).click();
                    })()"""
                )
                chrome.eval(
                    """(() => {
                        const row = [...document.querySelectorAll('#main .item, #main [data-app-id]')].find(el => el.textContent.includes('Telecommunications HFC'));
                        [...row.querySelectorAll('button')].find(b => /done/i.test(b.textContent)).click();
                    })()"""
                )
                chrome.client.pump(0.25)

                # Pipeline inline note + advance Hawkmoon to offer
                ui_switch_tab(chrome, "Pipeline")
                focused = chrome.eval(
                    """(() => {
                        const card = document.querySelector('[data-app-id="d103721a"]') || [...document.querySelectorAll('.k, [data-app-id]')].find(el => el.textContent.includes('Hawkmoon'));
                        const tog = [...card.querySelectorAll('a, button')].find(el => /note/i.test(el.textContent));
                        if (tog) tog.click();
                        const ta = card.querySelector('textarea, input[type="text"]');
                        ta.value = '';
                        ta.focus();
                        ta.dataset.e2eHawk = '1';
                        return document.activeElement === ta;
                    })()"""
                )
                self.assertTrue(focused)
                chrome.type_text_slowly("Sent follow-up + references to Laura")
                self.assertTrue(chrome.eval("document.activeElement && document.activeElement.dataset.e2eHawk === '1'"))
                chrome.eval("(() => { const ae = document.activeElement; if (ae) { ae.blur(); ae.dispatchEvent(new Event('change', {bubbles:true})); } })()")
                chrome.client.pump(0.25)

                chrome.eval(
                    """(() => {
                        const card = document.querySelector('[data-app-id="d103721a"]') || [...document.querySelectorAll('.k, [data-app-id]')].find(el => el.textContent.includes('Hawkmoon'));
                        const sel = card.querySelector('select');
                        sel.value = 'offer';
                        sel.dispatchEvent(new Event('change', {bubbles: true}));
                    })()"""
                )
                deadline = time.monotonic() + 2.5
                hawk = {}
                while time.monotonic() < deadline:
                    chrome.client.pump(0.15)
                    hawk = next(a for a in ws.read_applications() if a["id"] == "d103721a")
                    if hawk["status"] == "offer" and "Sent follow-up + references to Laura" in hawk["notes"]:
                        break
                chrome.reload(wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))")

                due_txt = chrome.eval(
                    """(() => {
                        const h2 = [...document.querySelectorAll('#main h2')].find(h => /follow-ups due/i.test(h.textContent));
                        return h2 && h2.nextElementSibling ? h2.nextElementSibling.textContent : '';
                    })()"""
                )
                self.assertNotIn("Telecommunications HFC", due_txt)
                self.assertEqual(hawk["status"], "offer")
                self.assertIn("Sent follow-up + references to Laura", hawk["notes"])
                self.assertEqual(chrome.page_errors(), [])

    def test_t4_04_offline_encrypted_mobile_triage_export_cli_sync_rebuild(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(390, 844, mobile=True, scale=2.0) as chrome:
                chrome.navigate(f"{srv.base_url}/protected/index.html")
                self.assertEqual(chrome.unlock_protected("badpass", expect_success=False), "Wrong passphrase.")
                self.assertEqual(chrome.unlock_protected("sam989", expect_success=True), "unlocked")
                self.assertTrue(chrome.check_no_horizontal_overflow())
                self.assertEqual(chrome.page_errors(), [])

                ui_switch_tab(chrome, "Apply queue")
                ui_click_filter_pill(chrome, "Near Balaclava")
                ui_click_card_action(chrome, "L-bayside-cleaner", "preview-resume", "View PDF")
                mob_pdf = ui_pdf_modal_state(chrome)
                self.assertTrue(mob_pdf["visible"])
                self.assertLessEqual(mob_pdf["boxRect"]["right"], 390.5)
                chrome.eval("closePdf()")

                ui_click_card_action(chrome, "L-bayside-cleaner", "mark-applied", "I submitted it")
                ui_switch_tab(chrome, "Pipeline")
                lay = ui_pipeline_layout(chrome)
                self.assertGreaterEqual(len({c["y"] for c in lay["columns"]}), 3)
                chrome.eval(
                    """(() => {
                        const card = [...document.querySelectorAll('.k, [data-app-id]')].find(el => el.textContent.includes('Bayside City Council'));
                        const tog = [...card.querySelectorAll('a, button')].find(el => /note/i.test(el.textContent));
                        if (tog) tog.click();
                        const ta = card.querySelector('textarea, input[type="text"]');
                        ta.value = 'Applied from encrypted mobile';
                        ta.dispatchEvent(new Event('change', {bubbles: true}));
                    })()"""
                )
                ov_json = chrome.eval("localStorage.getItem('jcc.v2')")
                self.assertEqual(chrome.page_errors(), [])

            exp = ws.root / "mobile_export.json"
            exp.write_text(ov_json, encoding="utf-8")
            self.assertEqual(ws.job_cli("sync-ui", str(exp)).returncode, 0)
            self.assertEqual(ws.build_dashboard(check=True).returncode, 0)
            bayside = next(a for a in ws.read_applications() if "Bayside City Council" in a["company"])
            self.assertEqual(bayside["channel"], "direct")
            self.assertIn("Applied from encrypted mobile", bayside["notes"])
            state, _ = extract_built_state(ws.root / "app" / "command_center.html")
            self.assertTrue(any("Bayside City Council" in a["company"] for a in state["active"]))

    def test_t4_05_full_refresh_guardrail_build_encrypt_redeploy_preflight(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.install_mock_gcloud("e2e-prod-proj")
            self.assertEqual(ws.refresh("--no-gmail", "--no-drive").returncode, 0)
            self.assertEqual(ws.guardrail_check().returncode, 0)
            self.assertEqual(ws.build_dashboard(check=True).returncode, 0)
            self.assertEqual(ws.run_shell("scripts/deploy_gcloud.sh").returncode, 0)

            calls = ws.read_cli_calls()
            self.assertFalse(any(c.startswith("gmail ") or c.startswith("gdrive ") for c in calls))
            self.assertTrue(any(c.startswith("gcloud run deploy") and "--port 8080" in c for c in calls))
            self.assertEqual(
                (ws.root / "deploy" / "index.html").read_bytes(),
                (ws.root / "app" / "protected" / "index.html").read_bytes(),
            )
            plain = decrypt_protected_html(ws.root / "deploy" / "index.html", "sam989")
            self.assertEqual(plain, (ws.root / "app" / "command_center.html").read_text(encoding="utf-8"))

    def test_t4_06_guardrail_rejection_and_recovery_scenario(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            ws.install_mock_gcloud("e2e-proj")
            clean_listings = ws.read_listings()
            cc_clean = (ws.root / "app" / "command_center.html").read_bytes()

            poisoned = json.loads(json.dumps(clean_listings))
            poisoned[0]["notes"] += f" {tok_az104()} {tok_over8()}"
            poisoned[0]["type"] = "Casual"
            poisoned[0]["pay"] = "$28.00/hr"
            ws.write_listings(poisoned)

            self.assertNotEqual(ws.guardrail_check().returncode, 0)
            self.assertNotEqual(ws.build_dashboard(check=False).returncode, 0)
            self.assertEqual((ws.root / "app" / "command_center.html").read_bytes(), cc_clean)
            with LocalAppServer(ws) as srv:
                st, rb = srv.post_json("/api/rebuild", {})
                self.assertIn(st, (400, 422, 500))
                self.assertFalse(rb.get("ok", True))
            self.assertNotEqual(ws.run_shell("scripts/deploy_gcloud.sh").returncode, 0)

            # Recover clean data and verify full pipeline + Chrome render
            ws.write_listings(clean_listings)
            self.assertEqual(ws.guardrail_check().returncode, 0)
            self.assertEqual(ws.build_dashboard(check=True).returncode, 0)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(f"{srv.base_url}/command_center.html", wait_js="Boolean(document.querySelector('#nav button'))")
                self.assertEqual(chrome.page_errors(), [])

    def test_t4_07_track_b_fast_income_and_missing_cover_md_workflow(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with LocalAppServer(ws) as srv, ChromeSession(390, 844, mobile=True, scale=2.0) as chrome:
                chrome.grant_clipboard_permissions(srv.base_url)
                chrome.navigate(
                    f"{srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                ui_switch_tab(chrome, "Apply queue")
                ui_click_filter_pill(chrome, "Track B")
                cards = ui_queue_cards(chrome)
                titles = [c["title"] for c in cards]
                bayside_idx = next(i for i, t in enumerate(titles) if "Bayside City Council" in t)
                chandler_idx = next(i for i, t in enumerate(titles) if "Chandler Services" in t)
                self.assertLess(bayside_idx, chandler_idx)
                self.assertIn("33.05", chrome.eval("document.body.innerText"))

                ui_click_card_action(chrome, "L-bayside-cleaner", "copy-cover", "Copy Pitch")
                copied = chrome.get_spies()["copied"]
                self.assertTrue(copied and "Bayside City Council" in copied[-1], copied)

                ui_click_card_action(chrome, "L-bayside-cleaner", "preview-resume", "View PDF")
                self.assertEqual(ui_pdf_modal_state(chrome)["name"], "Sam_Ludwig_Resume_Casual_AllRounder.pdf")
                chrome.eval("closePdf()")

                ui_click_card_action(chrome, "L-bayside-cleaner", "mark-applied", "I submitted it")
                chrome.wait_for("Boolean(ov['L:L-bayside-cleaner'] && ov['L:L-bayside-cleaner'].server_id)", timeout=5.0)
                ui_switch_tab(chrome, "Pipeline")
                lay = ui_pipeline_layout(chrome)
                self.assertLessEqual(lay["scrollWidth"], 390)
                self.assertGreaterEqual(len({c["y"] for c in lay["columns"]}), 3)

                deadline = time.monotonic() + 2.5
                bayside = None
                while time.monotonic() < deadline:
                    bayside = next((a for a in ws.read_applications() if "Bayside City Council" in a["company"]), None)
                    if bayside:
                        break
                    chrome.client.pump(0.1)
                self.assertIsNotNone(bayside)
                self.assertEqual(bayside["channel"], "direct")
                self.assertEqual(chrome.page_errors(), [])


if __name__ == "__main__":
    unittest.main()
