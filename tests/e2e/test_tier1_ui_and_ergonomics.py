"""Tier 1 (F7-F12): Command Center UI, Answer Bank, Composer, PDF Modal, Dual-Mode Sync & Ergonomics E2E Tests."""

from __future__ import annotations

import json
import re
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
        scan_forbidden_literals,
        tier,
        ui_active_tab_text,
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
        scan_forbidden_literals,
        tier,
        ui_active_tab_text,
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


class _SharedStaticUIMixin:
    """Shared read-only static HTTP Command Center + ChromeSession fixture for fast UI tests."""

    ws: IsolatedWorkspace
    srv: StaticAppServer
    chrome: ChromeSession

    @classmethod
    def setUpClass(cls) -> None:
        cls.ws = IsolatedWorkspace().create()
        cls.ws.build_dashboard(check=True)
        cls.srv = StaticAppServer(cls.ws.root / "app").start()
        cls.chrome = ChromeSession(1280, 800).start()
        cls.chrome.grant_clipboard_permissions(cls.srv.base_url)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.chrome.close()
        finally:
            try:
                cls.srv.stop()
            finally:
                cls.ws.cleanup()

    def open_clean(self, tab: str = "Today", width: int = 1280, height: int = 800, mobile: bool = False) -> None:
        self.chrome.set_viewport(width, height, mobile=mobile, scale=2.0 if mobile else 1.0)
        self.chrome.clear_errors()
        self.chrome.clear_requests()
        self.chrome.navigate(
            f"{self.srv.base_url}/command_center.html",
            wait_js="Boolean(document.querySelector('#nav button') && typeof S === 'object')",
        )
        self.chrome.clear_storage()
        self.chrome.reload(wait_js="Boolean(document.querySelector('#nav button') && typeof S === 'object')")
        self.chrome.clear_spies()
        self.chrome.clear_errors()
        if tab.lower() != "today":
            ui_switch_tab(self.chrome, tab)

    def tearDown(self) -> None:
        if hasattr(self, "chrome") and self.chrome.cdp is not None:
            self.assertEqual(self.chrome.page_errors(), [])


@tier(1)
class TestTier1F7QueueAndFiltering(_SharedStaticUIMixin, unittest.TestCase):
    def test_t1_f7_01_direct_warm_portals_ranked_above_seek_search(self) -> None:
        self.open_clean("Apply queue")
        cards = ui_queue_cards(self.chrome)
        self.assertGreaterEqual(len(cards), 10)
        titles = [c["title"] for c in cards]

        direct_names = ["Triple Zero Victoria", "VSBA", "Victoria Police", "Bayside City Council", "Port Melbourne Primary School"]
        seek_names = ["AHPRA", "Service Stream", "SICE"]
        direct_idxs = [next(i for i, t in enumerate(titles) if name in t) for name in direct_names]
        seek_idxs = [next(i for i, t in enumerate(titles) if name in t) for name in seek_names]
        self.assertLess(max(direct_idxs), min(seek_idxs), f"Direct {direct_idxs} should precede SEEK {seek_idxs}: {titles}")

    def test_t1_f7_02_queue_filter_pills_present_and_functional(self) -> None:
        self.open_clean("Apply queue")
        full_count = len(ui_queue_cards(self.chrome))

        ui_click_filter_pill(self.chrome, "Direct Portals")
        direct_cards = ui_queue_cards(self.chrome)
        self.assertGreater(len(direct_cards), 0)
        self.assertLess(len(direct_cards), full_count)
        for c in direct_cards:
            self.assertNotIn("Pair with Direct Outreach", c["text"])

        ui_click_filter_pill(self.chrome, "Near Balaclava")
        near_cards = ui_queue_cards(self.chrome)
        self.assertGreater(len(near_cards), 0)
        self.assertLess(len(near_cards), full_count)

        ui_click_filter_pill(self.chrome, "Track B")
        tb_cards = ui_queue_cards(self.chrome)
        self.assertGreater(len(tb_cards), 0)
        self.assertTrue(all("Track B" in c["text"] for c in tb_cards))

        ui_click_filter_pill(self.chrome, "Track A")
        ta_cards = ui_queue_cards(self.chrome)
        self.assertGreater(len(ta_cards), 0)
        self.assertTrue(all("Track A" in c["text"] for c in ta_cards))

        ui_click_filter_pill(self.chrome, "All")
        self.assertEqual(len(ui_queue_cards(self.chrome)), full_count)

    def test_t1_f7_03_pool_warning_badge_on_seek_search_only(self) -> None:
        self.open_clean("Apply queue")
        cards = ui_queue_cards(self.chrome)
        ahpra = next(c for c in cards if "AHPRA" in c["title"])
        vsba = next(c for c in cards if "VSBA" in c["title"])
        self.assertIn("Pair with Direct Outreach", ahpra["text"])
        self.assertRegex(vsba["text"], r"\bDirect\b", vsba["text"])
        self.assertNotIn("Pair with Direct Outreach", vsba["text"])

    def test_t1_f7_04_proximity_and_track_badges_accurate(self) -> None:
        self.open_clean("Apply queue")
        cards = ui_queue_cards(self.chrome)
        vsba = next(c for c in cards if "VSBA" in c["title"])
        tzv = next(c for c in cards if "Triple Zero Victoria" in c["title"])
        chandler = next(c for c in cards if "Chandler Services" in c["title"])

        self.assertIn("Track A", vsba["text"])
        self.assertIn("Close to home", vsba["text"])
        self.assertIn("Track A", tzv["text"])
        self.assertNotIn("Close to home", tzv["text"])
        self.assertIn("Track B", chandler["text"])
        self.assertIn("Close to home", chandler["text"])

    def test_t1_f7_05_search_box_filters_queue_live(self) -> None:
        self.open_clean("Apply queue")
        full_count = len(ui_queue_cards(self.chrome))
        self.chrome.fill("#search", "VSBA")
        filtered = ui_queue_cards(self.chrome)
        self.assertEqual(len(filtered), 1)
        self.assertIn("VSBA", filtered[0]["title"])
        self.chrome.fill("#search", "")
        self.assertEqual(len(ui_queue_cards(self.chrome)), full_count)

    def test_t1_f7_06_today_tab_surfaces_direct_first_and_navigates(self) -> None:
        self.open_clean("Today")
        next_titles = self.chrome.eval(
            """(() => {
                const h2 = [...document.querySelectorAll('#main h2')].find(h => /next to apply/i.test(h.textContent));
                if (!h2 || !h2.nextElementSibling) return [];
                return [...h2.nextElementSibling.querySelectorAll('.item')].map(el => el.textContent.trim());
            })()"""
        )
        self.assertGreater(len(next_titles), 0)
        # First items should include direct priority portals before SEEK search items
        first_five = " | ".join(next_titles[:5])
        self.assertTrue(
            any(x in first_five for x in ("Triple Zero Victoria", "VSBA", "Victoria Police", "Bayside City Council")),
            first_five,
        )
        self.chrome.eval(
            """(() => {
                const h2 = [...document.querySelectorAll('#main h2')].find(h => /next to apply/i.test(h.textContent));
                const btn = h2.nextElementSibling.querySelector('button');
                if (btn) btn.click();
            })()"""
        )
        self.chrome.client.pump(0.1)
        self.assertIn("apply queue", ui_active_tab_text(self.chrome).lower())
        self.assertEqual(self.chrome.page_errors(), [])


@tier(1)
class TestTier1F8AnswerBankAndKnockoutGuard(_SharedStaticUIMixin, unittest.TestCase):
    def _ensure_answer_bank_visible(self) -> str:
        self.open_clean("Apply queue")
        # Expand Answer Bank drawer/panel if collapsed
        self.chrome.eval(
            """(() => {
                const det = [...document.querySelectorAll('details')].find(d => /answer bank|quick-fill/i.test(d.textContent));
                if (det) det.open = true;
                const toggle = [...document.querySelectorAll('button')].find(b => /answer bank|quick-fill/i.test(b.textContent) && !b.closest('[data-copy-chip]'));
                if (toggle && !/balaclava vic 3183/i.test(document.body.innerText)) toggle.click();
            })()"""
        )
        self.chrome.client.pump(0.1)
        return str(self.chrome.eval("document.body.innerText"))

    def test_t1_f8_01_quick_fill_answer_bank_visible_with_verified_facts(self) -> None:
        text = self._ensure_answer_bank_visible()
        for fact in (
            "Balaclava VIC 3183",
            "Australian Citizen",
            "6+ years",
            "AZ-900",
            "ITIL 4 Foundation",
            "CSM",
            "ISO 27001",
            "Full VIC",
            "CPCCWHS101",
            "ACMA Open Cabler",
            "$33.05/hr",
        ):
            self.assertIn(fact, text, f"Missing Answer Bank verified fact: {fact}")

    def test_t1_f8_02_one_click_copy_chips_copy_verified_basics(self) -> None:
        self._ensure_answer_bank_visible()
        for snippet in ("Balaclava VIC 3183", "Australian Citizen", "6+ years"):
            self.chrome.clear_spies()
            clicked = self.chrome.eval(
                f"""(() => {{
                    const want = {json.dumps(snippet.lower())};
                    const btns = [...document.querySelectorAll('[data-copy-chip], button')];
                    const hit = btns.find(b => (b.textContent + ' ' + (b.getAttribute('data-copy-chip') || '') + ' ' + (b.getAttribute('aria-label') || '')).toLowerCase().includes(want));
                    if (!hit) return false;
                    hit.click();
                    return true;
                }})()"""
            )
            self.assertTrue(clicked, f"Copy chip not found for {snippet}")
            self.chrome.client.pump(0.1)
            copied = self.chrome.get_spies()["copied"]
            self.assertTrue(any(snippet in c for c in copied), f"Expected {snippet!r} in copied={copied}")

    def test_t1_f8_03_verified_certs_licences_and_star_proof_chips_copy(self) -> None:
        self._ensure_answer_bank_visible()
        self.chrome.clear_spies()
        ok_cert = self.chrome.eval(
            """(() => {
                const btns = [...document.querySelectorAll('[data-copy-chip], button')];
                const hit = btns.find(b => /az-900|cert/i.test(b.textContent + ' ' + (b.getAttribute('data-copy-chip') || '')));
                if (!hit) return false;
                hit.click();
                return true;
            })()"""
        )
        self.assertTrue(ok_cert, "Cert copy chip not found")
        ok_star = self.chrome.eval(
            r"""(() => {
                const btns = [...document.querySelectorAll('[data-copy-chip], button')];
                const hit = btns.find(b => /660,000|99\.9%|15\+|35%|star|proof/i.test(b.textContent + ' ' + (b.getAttribute('data-copy-chip') || '')));
                if (!hit) return false;
                hit.click();
                return true;
            })()"""
        )
        self.assertTrue(ok_star, "STAR proof copy chip not found")
        self.chrome.client.pump(0.1)
        copied_all = " ".join(self.chrome.get_spies()["copied"])
        self.assertEqual(scan_forbidden_literals(copied_all), [])
        self.assertRegex(copied_all, r"(AZ-900|ITIL 4|660,000|99\.9%|15\+|35%)")

    def test_t1_f8_04_year_only_timeline_exposed_in_answer_bank(self) -> None:
        text = self._ensure_answer_bank_visible()
        for yr_snippet in ("2021", "2025", "2026", "2020"):
            self.assertIn(yr_snippet, text)
        self.assertNotRegex(text, re.compile(r"(Capgemini|St John of God|Knosys)[^\n]*(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+20\d\d", re.I))

    def test_t1_f8_05_knockout_guard_flags_unheld_requirements(self) -> None:
        self.open_clean("Apply queue")
        ui_open_answer_bank(self.chrome)
        drawer_state = self.chrome.eval(
            """(() => {
                const dr = document.querySelector('#ab-drawer');
                const body = document.querySelector('#ab-drawer #ab-body');
                return {
                    open: Boolean(dr && !dr.hidden && getComputedStyle(dr).display !== 'none'),
                    bodyText: body ? body.innerText : '',
                };
            })()"""
        )
        self.assertTrue(drawer_state["open"], "#ab-drawer did not open")
        body_text = drawer_state["bodyText"]
        self.assertRegex(body_text, re.compile(r"knockout guard|not held|do not claim", re.I))
        self.assertRegex(body_text, re.compile(r"working with children", re.I))
        self.assertRegex(body_text, re.compile(r"azure administrator", re.I))

    def test_t1_f8_06_zero_forbidden_literal_tokens_across_all_tabs(self) -> None:
        self.open_clean("Today")
        for tab_name in ("Today", "Apply queue", "Pipeline", "Insights"):
            ui_switch_tab(self.chrome, tab_name)
            html = self.chrome.eval("document.documentElement.innerHTML")
            body = self.chrome.eval("document.body.innerText")
            self.assertEqual(scan_forbidden_literals(html), [], f"Forbidden literal in HTML on {tab_name}")
            self.assertEqual(scan_forbidden_literals(body), [], f"Forbidden literal in text on {tab_name}")


@tier(1)
class TestTier1F9CoverNoteAndOutreachComposer(_SharedStaticUIMixin, unittest.TestCase):
    def test_t1_f9_01_one_click_cover_letter_copy_with_cover_md(self) -> None:
        self.open_clean("Apply queue")
        ui_click_card_action(self.chrome, "L-vsba-tech", "copy-cover", "Copy Cover")
        copied = self.chrome.get_spies()["copied"]
        self.assertGreater(len(copied), 0)
        self.assertIn("Department of Education", copied[-1])
        self.assertIn("6+ years", copied[-1])

    def test_t1_f9_02_one_click_pitch_copy_without_cover_md(self) -> None:
        self.open_clean("Apply queue")
        ui_click_card_action(self.chrome, "L-vicpol-prahran", "copy-cover", "Copy Pitch")
        copied = self.chrome.get_spies()["copied"]
        self.assertGreater(len(copied), 0)
        self.assertTrue(len(copied[-1].strip()) > 20)
        self.assertIn("Victoria Police", copied[-1])

    def test_t1_f9_03_editable_outreach_modal_opens_with_prefilled_fields(self) -> None:
        self.open_clean("Apply queue")
        ui_click_card_action(self.chrome, "L-ahpra-cloud", "open-outreach", "Outreach")
        dlg = ui_dialog_state(self.chrome)
        self.assertTrue(dlg["open"], "Outreach modal did not open")
        self.assertIsNotNone(dlg["subject"])
        self.assertTrue(dlg["subject"].strip())
        self.assertIsNotNone(dlg["body"])
        self.assertLess(len(dlg["body"].split()), 120)

        ui_fill_dialog_field(self.chrome, "subject", "Custom Subject Line")
        ui_fill_dialog_field(self.chrome, "body", "Short custom outreach message.")
        dlg2 = ui_dialog_state(self.chrome)
        self.assertEqual(dlg2["subject"], "Custom Subject Line")
        self.assertEqual(dlg2["body"], "Short custom outreach message.")

    def test_t1_f9_04_outreach_modal_copy_and_mailto_without_autosend(self) -> None:
        self.open_clean("Apply queue")
        ui_click_card_action(self.chrome, "L-vsba-tech", "open-outreach", "Outreach")
        ui_fill_dialog_field(self.chrome, "subject", "VSBA Direct Follow")
        ui_fill_dialog_field(self.chrome, "body", "Hello Reshmy, 6+ years DoE VIC background.")
        self.chrome.clear_requests()
        self.chrome.clear_spies()

        clicked = self.chrome.eval(
            """(() => {
                const dlg = [...document.querySelectorAll('[role="dialog"]')].find(el => el.id !== 'pdfmodal' && getComputedStyle(el).display !== 'none');
                const btn = [...dlg.querySelectorAll('button')].find(b => /copy/i.test(b.textContent));
                if (!btn) return false;
                btn.click();
                return true;
            })()"""
        )
        self.assertTrue(clicked)
        self.chrome.client.pump(0.1)
        copied = self.chrome.get_spies()["copied"]
        self.assertTrue(any("Hello Reshmy" in c for c in copied), copied)

        dlg = ui_dialog_state(self.chrome)
        href = dlg["mailtoHref"] or ""
        self.assertTrue(href.startswith("mailto:"), href)
        decoded = unquote(href)
        self.assertIn("VSBA Direct Follow", decoded)
        self.assertIn("Hello Reshmy", decoded)
        self.assertEqual(self.chrome.client.requests, [], "Outreach modal must never auto-send network requests")

    def test_t1_f9_05_followup_composer_on_stale_and_live_lead(self) -> None:
        self.open_clean("Today")
        clicked = self.chrome.eval(
            """(() => {
                const row = [...document.querySelectorAll('#main .item, #main [data-app-id]')].find(el => /Telecommunications HFC|g05680496|Hawkmoon/i.test(el.textContent));
                if (!row) return false;
                const btn = [...row.querySelectorAll('button')].find(b => /follow.?up|draft|outreach/i.test(b.textContent));
                if (!btn) return false;
                btn.click();
                return true;
            })()"""
        )
        self.assertTrue(clicked, "Follow-up composer button missing on Today row")
        dlg = ui_dialog_state(self.chrome)
        self.assertTrue(dlg["open"])
        self.assertTrue((dlg["body"] or "").strip())
        self.assertTrue((dlg["mailtoHref"] or "").startswith("mailto:"))
        # Close modal without marking done
        self.chrome.eval(
            """(() => {
                const dlg = [...document.querySelectorAll('[role="dialog"]')].find(el => el.id !== 'pdfmodal' && getComputedStyle(el).display !== 'none');
                const btn = [...dlg.querySelectorAll('button')].find(b => /close|cancel|✕/i.test(b.textContent));
                if (btn) btn.click();
            })()"""
        )
        self.chrome.client.pump(0.1)
        self.assertFalse(ui_dialog_state(self.chrome)["open"])

    def test_t1_f9_06_zero_portal_captcha_bypass_or_autosubmit(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.clear_requests()
        ui_click_card_action(self.chrome, "L-tzv-sysengineer", "open-job", "Open")
        opened = self.chrome.get_spies()["opened"]
        self.assertEqual(len(opened), 1)
        self.assertIn("careers.vic.gov.au", opened[0]["url"])
        self.assertEqual(self.chrome.client.requests, [])
        # Opening external portal must NOT auto-mark applied_at
        ov_raw = self.chrome.eval("localStorage.getItem('jcc.v2') || '{}'")
        ov = json.loads(ov_raw)
        self.assertFalse((ov.get("L:L-tzv-sysengineer") or {}).get("applied_at"))


@tier(1)
class TestTier1F10MobileSafePDFPreview(_SharedStaticUIMixin, unittest.TestCase):
    def test_t1_f10_01_preview_resume_pdf_opens_modal_with_valid_payload(self) -> None:
        self.open_clean("Apply queue")
        ui_click_card_action(self.chrome, "L-tzv-sysengineer", "preview-resume", "View PDF")
        st = ui_pdf_modal_state(self.chrome)
        self.assertTrue(st["exists"] and st["visible"])
        self.assertEqual(st["name"], "Sam_Ludwig_Resume_VicGov_System_Engineer.pdf")
        self.assertTrue(st["frameData"].startswith(("data:application/pdf", "blob:", "/pdfs/")), st["frameData"][:40])
        self.assertTrue(st["dlDownload"])
        self.assertEqual(st["newTarget"], "_blank")
        self.assertEqual(self.chrome.page_errors(), [])

    def test_t1_f10_02_all_5_cover_letter_pdfs_resolvable(self) -> None:
        self.open_clean("Apply queue")
        covers = self.chrome.eval(
            "Object.entries(PDFS).filter(([k]) => k.startsWith('Sam_Ludwig_Cover_Letter_')).map(([k, v]) => [k, v.slice(0, 12)])"
        )
        self.assertEqual(len(covers), 5)
        for name, prefix in covers:
            self.assertTrue(prefix.startswith("JVBERi0"), name)

    def test_t1_f10_03_all_13_ready_pdfs_accessible_and_match_meta(self) -> None:
        self.open_clean("Apply queue")
        keys = sorted(self.chrome.eval("Object.keys(PDFS)"))
        meta_keys = sorted(self.chrome.eval("Object.keys(S.pdfs_meta || {})"))
        self.assertEqual(len(keys), 13)
        self.assertEqual(keys, meta_keys)

    def test_t1_f10_04_close_pdf_cleans_modal_and_revokes_blob_url(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.clear_spies()
        ui_click_card_action(self.chrome, "L-vsba-tech", "preview-resume", "View PDF")
        st_open = ui_pdf_modal_state(self.chrome)
        self.assertTrue(st_open["visible"])
        created = self.chrome.get_spies()["createdUrls"]
        self.assertGreater(len(created), 0)

        self.chrome.eval("closePdf()")
        self.chrome.client.pump(0.1)
        st_closed = ui_pdf_modal_state(self.chrome)
        self.assertFalse(st_closed["visible"])
        self.assertIn(st_closed["frameData"], ("", "about:blank"))
        revoked = self.chrome.get_spies()["revokedUrls"]
        self.assertTrue(any(u in revoked for u in created), f"created={created}, revoked={revoked}")

    def test_t1_f10_05_framed_iframe_mode_triggers_modal_and_hint(self) -> None:
        self.open_clean("Today")
        # Wrap command_center.html in an iframe host via a temporary page on the same StaticAppServer
        host_html = self.ws.root / "app" / "_iframe_host.html"
        host_html.write_text(
            '<!DOCTYPE html><html><body><iframe id="f" src="/command_center.html" style="width:1200px;height:750px"></iframe></body></html>',
            encoding="utf-8",
        )
        self.chrome.navigate(f"{self.srv.base_url}/_iframe_host.html")
        self.chrome.wait_for(
            "Boolean(document.querySelector('#f').contentDocument && document.querySelector('#f').contentDocument.querySelector('#nav button'))"
        )
        self.chrome.eval(
            """(() => {
                const w = document.querySelector('#f').contentWindow;
                const d = w.document;
                const qBtn = [...d.querySelectorAll('#nav button')].find(b => /queue/i.test(b.textContent));
                qBtn.click();
                const dlBtn = [...d.querySelectorAll('#main button')].find(b => /resume pdf/i.test(b.textContent));
                dlBtn.click();
            })()"""
        )
        self.chrome.client.pump(0.15)
        framed_state = self.chrome.eval(
            """(() => {
                const d = document.querySelector('#f').contentDocument;
                const m = d.querySelector('#pdfmodal');
                const ht = d.querySelector('#pdfhint');
                return {
                    visible: getComputedStyle(m).display !== 'none',
                    hintVisible: getComputedStyle(ht).display !== 'none',
                    dlHref: d.querySelector('#pdfdl').getAttribute('href'),
                    newHref: d.querySelector('#pdfnew').getAttribute('href'),
                };
            })()"""
        )
        self.assertTrue(framed_state["visible"])
        self.assertTrue(framed_state["hintVisible"])
        self.assertNotEqual(framed_state["dlHref"], "#")
        self.assertNotEqual(framed_state["newHref"], "#")

    def test_t1_f10_06_encrypted_mode_pdf_preview(self) -> None:
        self.chrome.clear_errors()
        self.chrome.navigate(f"{self.srv.base_url}/protected/index.html")
        self.chrome.unlock_protected("sam989", expect_success=True)
        ui_switch_tab(self.chrome, "Apply queue")
        ui_click_card_action(self.chrome, "L-vsba-tech", "preview-resume", "View PDF")
        st = ui_pdf_modal_state(self.chrome)
        self.assertTrue(st["visible"])
        self.assertTrue(st["frameData"])
        self.assertEqual(self.chrome.page_errors(), [])


@tier(1)
class TestTier1F11TrackingNudgesAndDualModeSync(unittest.TestCase):
    def test_t1_f11_01_queue_apply_preserves_channel_and_persists_to_server(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with LocalAppServer(ws) as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                ui_switch_tab(chrome, "Apply queue")
                ui_click_card_action(chrome, "L-vsba-tech", "mark-applied", "I submitted it")
                chrome.wait_for("Boolean(ov['L:L-vsba-tech'] && ov['L:L-vsba-tech'].server_id)", timeout=5.0)
                ui_click_card_action(chrome, "L-ahpra-cloud", "mark-applied", "I submitted it")
                chrome.wait_for("Boolean(ov['L:L-ahpra-cloud'] && ov['L:L-ahpra-cloud'].server_id)", timeout=5.0)

                deadline = time.monotonic() + 2.5
                vsba = ahpra = None
                while time.monotonic() < deadline:
                    apps = ws.read_applications()
                    vsba = next((a for a in apps if "VSBA" in a["company"]), None)
                    ahpra = next((a for a in apps if "AHPRA" in a["company"]), None)
                    if vsba and ahpra:
                        break
                    chrome.client.pump(0.1)
                self.assertIsNotNone(vsba)
                self.assertIsNotNone(ahpra)
                self.assertEqual(vsba["channel"], "direct")
                self.assertEqual(ahpra["channel"], "seek_search")
                self.assertEqual(chrome.page_errors(), [])

    def test_t1_f11_02_inline_status_and_note_preserve_focus_and_persist(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with LocalAppServer(ws) as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                ui_switch_tab(chrome, "Pipeline")

                # Focus inline note textarea/input for Hawkmoon (d103721a)
                focused = chrome.eval(
                    """(() => {
                        const card = document.querySelector('[data-app-id="d103721a"]') || [...document.querySelectorAll('.k, [data-app-id]')].find(el => el.textContent.includes('Hawkmoon'));
                        if (!card) return false;
                        const tog = [...card.querySelectorAll('a, button')].find(el => /note/i.test(el.textContent));
                        if (tog) tog.click();
                        const ta = card.querySelector('textarea, input[type="text"]');
                        if (!ta) return false;
                        ta.value = '';
                        ta.focus();
                        ta.dataset.e2eMarker = 'hawk-note';
                        return document.activeElement === ta;
                    })()"""
                )
                self.assertTrue(focused)
                chrome.type_text_slowly("Called Laura")
                still_focused = chrome.eval("document.activeElement && document.activeElement.dataset.e2eMarker === 'hawk-note'")
                self.assertTrue(still_focused, "Inline note typing stole focus!")
                chrome.eval("(() => { const ae = document.activeElement; if (ae) { ae.blur(); ae.dispatchEvent(new Event('change', {bubbles:true})); } })()")
                chrome.client.pump(0.25)

                # Update status to offer
                chrome.eval(
                    """(() => {
                        const card = document.querySelector('[data-app-id="d103721a"]') || [...document.querySelectorAll('.k, [data-app-id]')].find(el => el.textContent.includes('Hawkmoon'));
                        const sel = card.querySelector('select');
                        sel.value = 'offer';
                        sel.dispatchEvent(new Event('change', {bubbles: true}));
                    })()"""
                )
                deadline = time.monotonic() + 2.5
                apps = {}
                while time.monotonic() < deadline:
                    chrome.client.pump(0.15)
                    apps = {a["id"]: a for a in ws.read_applications()}
                    if apps["d103721a"]["status"] == "offer" and "Called Laura" in apps["d103721a"]["notes"]:
                        break
                self.assertEqual(apps["d103721a"]["status"], "offer")
                self.assertIn("Called Laura", apps["d103721a"]["notes"])

                # Reload and verify persistence
                chrome.reload(wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))")
                ui_switch_tab(chrome, "Pipeline")
                body = chrome.eval("document.body.innerText")
                self.assertIn("Called Laura", body)
                self.assertEqual(chrome.page_errors(), [])

    def test_t1_f11_03_live_leads_and_followup_nudges_dismissible(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with LocalAppServer(ws) as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                text_before = chrome.eval("document.body.innerText")
                self.assertIn("Hawkmoon Solutions", text_before)
                self.assertIn("Telecommunications HFC Network Technician", text_before)

                done_clicked = chrome.eval(
                    """(() => {
                        const h2 = [...document.querySelectorAll('#main h2')].find(h => /follow-ups due/i.test(h.textContent));
                        if (!h2 || !h2.nextElementSibling) return false;
                        const row = [...h2.nextElementSibling.querySelectorAll('.item, [data-app-id]')].find(el => el.textContent.includes('Telecommunications HFC'));
                        if (!row) return false;
                        const btn = [...row.querySelectorAll('button')].find(b => /done/i.test(b.textContent));
                        if (!btn) return false;
                        btn.click();
                        return true;
                    })()"""
                )
                self.assertTrue(done_clicked)
                chrome.wait_for(
                    """(() => {
                        const h2 = [...document.querySelectorAll('#main h2')].find(h => /follow-ups due/i.test(h.textContent));
                        const txt = h2 && h2.nextElementSibling ? h2.nextElementSibling.textContent : '';
                        return !txt.includes('Telecommunications HFC Network Technician');
                    })()""",
                    timeout=5.0,
                )
                deadline = time.monotonic() + 5.0
                persisted = False
                while time.monotonic() < deadline:
                    chrome.client.pump(0.1)
                    row = next((a for a in ws.read_applications() if a["id"] == "g05680496"), None)
                    if row and row.get("followed_at"):
                        persisted = True
                        break
                self.assertTrue(persisted, "followed_at did not persist to applications.jsonl")

                chrome.reload(
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                due_text_after = chrome.eval(
                    """(() => {
                        const h2 = [...document.querySelectorAll('#main h2')].find(h => /follow-ups due/i.test(h.textContent));
                        return h2 && h2.nextElementSibling ? h2.nextElementSibling.textContent : '';
                    })()"""
                )
                self.assertNotIn("Telecommunications HFC Network Technician", due_text_after)
                self.assertEqual(chrome.page_errors(), [])

    def test_t1_f11_04_workflow_panel_live_sync_and_rebuild_in_server_mode(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            cc_path = ws.root / "app" / "command_center.html"
            prot_path = ws.root / "app" / "protected" / "index.html"
            with LocalAppServer(ws) as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                    timeout=5.0,
                )
                ui_switch_tab(chrome, "Insights")

                # Click Sync and wait for completion (!disabled) before Rebuild
                sync_ok = chrome.eval(
                    """(() => {
                        const btn = document.querySelector('#wf-sync-btn') || [...document.querySelectorAll('#main button')].find(b => /sync/i.test(b.textContent) && !/rebuild/i.test(b.textContent));
                        if (!btn) return false;
                        btn.click();
                        return true;
                    })()"""
                )
                self.assertTrue(sync_ok, "Live Sync button missing in Server Mode Workflow Panel")
                chrome.wait_for(
                    "Boolean(document.querySelector('#wf-sync-btn') && !document.querySelector('#wf-sync-btn').disabled)",
                    timeout=10.0,
                )

                cc_mtime_before = cc_path.stat().st_mtime_ns
                prot_mtime_before = prot_path.stat().st_mtime_ns
                chrome.eval("window.__jccRebuilt = false;")

                rebuild_ok = chrome.eval(
                    """(() => {
                        const btn = document.querySelector('#wf-rebuild-btn') || [...document.querySelectorAll('#main button')].find(b => /rebuild/i.test(b.textContent));
                        if (!btn) return false;
                        btn.click();
                        return true;
                    })()"""
                )
                self.assertTrue(rebuild_ok, "Live Rebuild button missing in Server Mode Workflow Panel")
                chrome.wait_for("Boolean(window.__jccRebuilt)", timeout=15.0)
                chrome.wait_for(
                    "Boolean(document.querySelector('#wf-rebuild-btn') && !document.querySelector('#wf-rebuild-btn').disabled)",
                    timeout=5.0,
                )

                reqs = [r["url"] for r in chrome.client.requests]
                self.assertTrue(any("/api/health" in u for u in reqs), reqs)
                self.assertTrue(any("/api/sync-ui" in u for u in reqs), reqs)
                self.assertTrue(any("/api/rebuild" in u for u in reqs), reqs)
                self.assertTrue(cc_path.exists())
                self.assertTrue(prot_path.exists())
                self.assertGreater(cc_path.stat().st_mtime_ns, cc_mtime_before)
                self.assertGreater(prot_path.stat().st_mtime_ns, prot_mtime_before)
                self.assertEqual(decrypt_protected_html(prot_path, "sam989"), cc_path.read_text(encoding="utf-8"))
                self.assertEqual(chrome.page_errors(), [])

    def test_t1_f11_05_static_mode_degrades_cleanly_with_export_import(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    (ws.root / "app" / "command_center.html").as_uri(),
                    wait_js="Boolean(document.querySelector('#nav button') && typeof S === 'object')",
                )
                chrome.clear_storage()
                chrome.reload(wait_js="Boolean(document.querySelector('#nav button') && typeof S === 'object')")
                ui_switch_tab(chrome, "Apply queue")
                ui_click_card_action(chrome, "L-chandler", "mark-applied", "I submitted it")
                ui_switch_tab(chrome, "Insights")
                text = chrome.eval("document.querySelector('#main').textContent")
                self.assertIn("sync-ui", text)
                self.assertIn("Export", text)

                exported = chrome.eval("localStorage.getItem('jcc.v2')")
                self.assertIn("L:L-chandler", exported)
                chrome.clear_storage()
                chrome.reload(wait_js="Boolean(document.querySelector('#nav button') && typeof S === 'object')")
                self.assertNotIn("L:L-chandler", chrome.eval("localStorage.getItem('jcc.v2') || '{}'"))

                # Import JSON via file input
                tmp_json = ws.root / "ui_export.json"
                tmp_json.write_text(exported, encoding="utf-8")
                chrome.eval("window.__impDone = false;")
                ui_switch_tab(chrome, "Insights")
                node = chrome.client.call("DOM.getDocument", {"depth": -1})
                inp_node = chrome.client.call(
                    "DOM.querySelector",
                    {"nodeId": node["root"]["nodeId"], "selector": '#main input[type="file"]'},
                )
                self.assertGreater(inp_node["nodeId"], 0)
                chrome.client.call(
                    "DOM.setFileInputFiles",
                    {"nodeId": inp_node["nodeId"], "files": [str(tmp_json)]},
                )
                chrome.wait_for("Boolean((localStorage.getItem('jcc.v2') || '').includes('L:L-chandler'))")
                self.assertEqual(chrome.page_errors(), [])

    def test_t1_f11_06_undo_applied_from_queue_restores_listing(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{srv.base_url}/command_center.html",
                    wait_js="Boolean(document.querySelector('#nav button') && typeof S === 'object')",
                )
                ui_switch_tab(chrome, "Apply queue")
                initial_count = len(ui_queue_cards(chrome))
                ui_click_card_action(chrome, "L-chandler", "mark-applied", "I submitted it")
                self.assertEqual(len(ui_queue_cards(chrome)), initial_count - 1)

                clicked_undo = chrome.eval(
                    """(() => {
                        const btn = [...document.querySelectorAll('#main button')].find(b => /^undo$/i.test(b.textContent.trim()));
                        if (!btn) return false;
                        btn.click();
                        return true;
                    })()"""
                )
                self.assertTrue(clicked_undo)
                chrome.client.pump(0.1)
                self.assertEqual(len(ui_queue_cards(chrome)), initial_count)
                self.assertEqual(chrome.page_errors(), [])


@tier(1)
class TestTier1F12DesktopAndMobileErgonomics(_SharedStaticUIMixin, unittest.TestCase):
    def test_t1_f12_01_zero_console_or_page_errors_on_built_and_decrypted_pages(self) -> None:
        self.open_clean("Today")
        for t in ("Today", "Apply queue", "Pipeline", "Insights"):
            ui_switch_tab(self.chrome, t)
            self.assertEqual(self.chrome.page_errors(), [], f"Errors on built {t}")

        self.chrome.clear_errors()
        self.chrome.navigate(f"{self.srv.base_url}/protected/index.html")
        self.chrome.unlock_protected("sam989", expect_success=True)
        for t in ("Today", "Apply queue", "Pipeline", "Insights"):
            ui_switch_tab(self.chrome, t)
            self.assertEqual(self.chrome.page_errors(), [], f"Errors on decrypted {t}")

    def test_t1_f12_02_desktop_4_column_pipeline_and_no_overflow(self) -> None:
        self.open_clean("Pipeline", width=1280, height=800, mobile=False)
        lay = ui_pipeline_layout(self.chrome)
        self.assertEqual(lay["colCount"], 4)
        self.assertLessEqual(lay["scrollWidth"], lay["innerWidth"])
        xs = {c["x"] for c in lay["columns"]}
        self.assertEqual(len(xs), 4, f"Expected 4 distinct horizontal columns: {lay['columns']}")

    def test_t1_f12_03_mobile_390_stacked_pipeline_and_no_overflow(self) -> None:
        self.open_clean("Today", width=390, height=844, mobile=True)
        for t in ("Today", "Apply queue", "Pipeline", "Insights"):
            ui_switch_tab(self.chrome, t)
            self.assertTrue(self.chrome.check_no_horizontal_overflow(), f"Horizontal overflow on mobile {t}")
        ui_switch_tab(self.chrome, "Pipeline")
        lay = ui_pipeline_layout(self.chrome)
        self.assertLessEqual(lay["scrollWidth"], 390)
        # Stacked on <768px means columns share x (~same left edge) and stack vertically (distinct y)
        ys = {c["y"] for c in lay["columns"]}
        self.assertGreaterEqual(len(ys), 3, f"Expected stacked mobile pipeline columns: {lay['columns']}")

    def test_t1_f12_04_touch_targets_at_least_40px_on_mobile(self) -> None:
        self.open_clean("Apply queue", width=390, height=844, mobile=True)
        small_targets = self.chrome.eval(
            """(() => {
                const els = [...document.querySelectorAll('#nav button, #main button, #main a.btn')].filter(el => {
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                });
                return els.filter(el => el.getBoundingClientRect().height < 40).map(el => ({
                    text: el.textContent.trim().slice(0, 30),
                    h: Math.round(el.getBoundingClientRect().height),
                    w: Math.round(el.getBoundingClientRect().width),
                }));
            })()"""
        )
        self.assertEqual(small_targets, [], f"Touch targets <40px found on mobile: {small_targets}")

    def test_t1_f12_05_keyboard_shortcuts_1_to_4_and_slash(self) -> None:
        self.open_clean("Today")
        self.chrome.press_key("2")
        self.assertIn("queue", ui_active_tab_text(self.chrome).lower())
        self.chrome.press_key("3")
        self.assertIn("pipeline", ui_active_tab_text(self.chrome).lower())
        self.chrome.press_key("4")
        self.assertIn("insights", ui_active_tab_text(self.chrome).lower())
        self.chrome.press_key("1")
        self.assertIn("today", ui_active_tab_text(self.chrome).lower())
        self.chrome.press_key("/")
        self.assertEqual(self.chrome.eval("document.activeElement ? document.activeElement.id : ''"), "search")

    def test_t1_f12_06_queue_keyboard_shortcuts_j_k_o_r_c_a(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.clear_spies()
        self.chrome.press_key("j")
        sel_after_j = self.chrome.eval("Boolean(document.querySelector('#q1.sel, [data-selected=\"true\"][data-idx=\"1\"]'))")
        self.assertTrue(sel_after_j)
        self.chrome.press_key("k")
        sel_after_k = self.chrome.eval("Boolean(document.querySelector('#q0.sel, [data-selected=\"true\"][data-idx=\"0\"]'))")
        self.assertTrue(sel_after_k)

        first_title = ui_queue_cards(self.chrome)[0]["title"]
        self.chrome.press_key("o")
        self.assertGreater(len(self.chrome.get_spies()["opened"]), 0)
        self.chrome.press_key("r")
        self.assertGreater(len(self.chrome.get_spies()["createdUrls"]), 0)
        self.chrome.press_key("c")
        self.assertGreater(len(self.chrome.get_spies()["copied"]), 0)
        self.chrome.press_key("a")
        remaining_titles = [c["title"] for c in ui_queue_cards(self.chrome)]
        self.assertNotIn(first_title, remaining_titles)


if __name__ == "__main__":
    unittest.main()
