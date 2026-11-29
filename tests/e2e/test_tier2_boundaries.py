"""Tier 2: Boundary & Corner Cases across F1-F12 (63 Tests)."""

from __future__ import annotations

import http.client
import hashlib
import json
import re
import unittest
from datetime import datetime, timedelta
from urllib.parse import unquote
from zoneinfo import ZoneInfo

try:
    from tests.e2e.cdp_client import ChromeSession
    from tests.e2e.harness import (
        REPO_ROOT,
        IsolatedWorkspace,
        LocalAppServer,
        StaticAppServer,
        count_pdf_pages,
        decrypt_protected_html,
        extract_built_state,
        extract_pdf_text,
        tier,
        tok_8plus,
        tok_az104,
        tok_confirm,
        tok_over8,
        tok_rsa,
        tok_wwcc,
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
        REPO_ROOT,
        IsolatedWorkspace,
        LocalAppServer,
        StaticAppServer,
        count_pdf_pages,
        decrypt_protected_html,
        extract_built_state,
        extract_pdf_text,
        tier,
        tok_8plus,
        tok_az104,
        tok_confirm,
        tok_over8,
        tok_rsa,
        tok_wwcc,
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


def _melb_today():
    return datetime.now(ZoneInfo("Australia/Melbourne")).date()


def _sha256(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _SharedStaticBoundaryMixin:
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


@tier(2)
class TestTier2F1PDFBoundaries(unittest.TestCase):
    def test_t2_f1_01_render_pdf_with_and_without_strip_confirm(self) -> None:
        with IsolatedWorkspace() as ws:
            md = ws.root / "conf.md"
            md.write_text(f"# Samuel Ludwig\n\nTarget role {tok_confirm()} item.\n", encoding="utf-8")
            keep_pdf = ws.root / "keep.pdf"
            strip_pdf = ws.root / "strip.pdf"
            ws.run_python("scripts/render_resume_pdf.py", str(md), str(keep_pdf), check=True)
            ws.run_python("scripts/render_resume_pdf.py", str(md), str(strip_pdf), "--strip-confirm", check=True)
            self.assertIn(tok_confirm(), extract_pdf_text(keep_pdf))
            self.assertNotIn(tok_confirm(), extract_pdf_text(strip_pdf))

    def test_t2_f1_02_strip_meta_sections_omits_what_changed_and_tailoring_notes(self) -> None:
        with IsolatedWorkspace() as ws:
            md = ws.root / "meta.md"
            md.write_text(
                "# What Changed & Why\n- Internal draft\n\n## Tailoring Notes\n- Hidden note\n\n---\n\n# Samuel Ludwig\n\nBody text here.\n",
                encoding="utf-8",
            )
            out_pdf = ws.root / "meta.pdf"
            ws.run_python("scripts/render_resume_pdf.py", str(md), str(out_pdf), check=True)
            txt = extract_pdf_text(out_pdf)
            self.assertTrue(txt.startswith("Samuel Ludwig"), txt[:80])
            self.assertNotIn("What Changed", txt)
            self.assertNotIn("Tailoring Notes", txt)

    def test_t2_f1_03_exact_1p_cover_and_2p_resume_boundaries(self) -> None:
        pdf_dir = REPO_ROOT / "resumes" / "ready_pdfs"
        for p in sorted(pdf_dir.glob("Sam_Ludwig_Cover_Letter_*.pdf")):
            self.assertEqual(count_pdf_pages(p), 1, p.name)
        for p in sorted(pdf_dir.glob("Sam_Ludwig_Resume_*.pdf")):
            self.assertLessEqual(count_pdf_pages(p), 2, p.name)

    def test_t2_f1_04_special_chars_and_au_spelling_preserved_in_pdf(self) -> None:
        vic_txt = extract_pdf_text(REPO_ROOT / "resumes" / "ready_pdfs" / "Sam_Ludwig_Cover_Letter_VicGov_System_Engineer.pdf")
        ahp_txt = extract_pdf_text(REPO_ROOT / "resumes" / "ready_pdfs" / "Sam_Ludwig_Cover_Letter_AHPRA_Cloud_Infra.pdf")
        self.assertIn("Victoria's", vic_txt)
        self.assertIn("–", vic_txt)
        self.assertIn(">90%", vic_txt)
        self.assertRegex(vic_txt + " " + ahp_txt, re.compile(r"\b(organise|optimise|licences|specialise|licence)\b", re.I))

    def test_t2_f1_05_missing_input_md_exits_nonzero_without_0byte_pdf(self) -> None:
        with IsolatedWorkspace() as ws:
            out_pdf = ws.root / "missing.pdf"
            res = ws.run_python("scripts/render_resume_pdf.py", str(ws.root / "no_such.md"), str(out_pdf))
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse(out_pdf.exists())


@tier(2)
class TestTier2F2ListingsAndArchiveBoundaries(unittest.TestCase):
    def test_t2_f2_01_expired_yesterday_vs_closes_today_boundary(self) -> None:
        with IsolatedWorkspace() as ws:
            t = _melb_today()
            listings = ws.read_listings()[:2]
            listings[0]["id"] = "L-closes-yesterday"
            listings[0]["closes"] = (t - timedelta(days=1)).isoformat()
            listings[0]["last_verified"] = t.isoformat()
            listings[1]["id"] = "L-closes-today"
            listings[1]["closes"] = t.isoformat()
            listings[1]["last_verified"] = t.isoformat()
            ws.write_listings(listings)
            ws.build_dashboard(check=True)
            state, _ = extract_built_state(ws.root / "app" / "command_center.html")
            ids = {l["id"] for l in state["listings"]}
            self.assertNotIn("L-closes-yesterday", ids)
            self.assertIn("L-closes-today", ids)

    def test_t2_f2_02_stale_15d_vs_14d_last_verified_boundary(self) -> None:
        with IsolatedWorkspace() as ws:
            t = _melb_today()
            listings = ws.read_listings()[:2]
            listings[0]["id"] = "L-stale-15d"
            listings[0]["closes"] = None
            listings[0]["last_verified"] = (t - timedelta(days=15)).isoformat()
            listings[1]["id"] = "L-fresh-14d"
            listings[1]["closes"] = None
            listings[1]["last_verified"] = (t - timedelta(days=14)).isoformat()
            ws.write_listings(listings)
            ws.build_dashboard(check=True)
            state, _ = extract_built_state(ws.root / "app" / "command_center.html")
            ids = {l["id"] for l in state["listings"]}
            self.assertNotIn("L-stale-15d", ids)
            self.assertIn("L-fresh-14d", ids)

    def test_t2_f2_03_plain_confirm_allowed_vs_bracketed_confirm_rejected(self) -> None:
        with IsolatedWorkspace() as ws:
            listings = ws.read_listings()
            listings[0]["gaps"] = "Confirm salary expectations at screen"
            ws.write_listings(listings)
            ws.build_dashboard(check=True)
            self.assertEqual(ws.guardrail_check().returncode, 0)

            listings[0]["gaps"] = f"{tok_confirm()} salary rate"
            ws.write_listings(listings)
            self.assertNotEqual(ws.guardrail_check().returncode, 0)

    def test_t2_f2_04_casual_pay_33_05_passes_vs_33_04_fails(self) -> None:
        with IsolatedWorkspace() as ws:
            listings = ws.read_listings()[:1]
            listings[0]["type"] = "Casual"
            listings[0]["pay"] = "$33.05/hr"
            listings[0]["gaps"] = "Meets Fair Work minimum"
            ws.write_listings(listings)
            ws.build_dashboard(check=True)
            self.assertEqual(ws.guardrail_check().returncode, 0)

            listings[0]["pay"] = "$33.04/hr"
            listings[0]["gaps"] = "Immediate start"
            ws.write_listings(listings)
            self.assertNotEqual(ws.guardrail_check().returncode, 0)

    def test_t2_f2_05_empty_or_hospitality_only_archive_builds_cleanly(self) -> None:
        with IsolatedWorkspace() as ws:
            arch = ws.root / "data" / "archive.jsonl"
            arch.write_text(
                json.dumps({"id": "h1", "company": "Entrecôte / Hospitality Ops", "role": "Bartender", "status": "rejected", "created_at": "2026-10-01", "archive_reason": "rejected"}) + "\n",
                encoding="utf-8",
            )
            ws.build_dashboard(check=True)
            state, _ = extract_built_state(ws.root / "app" / "command_center.html")
            self.assertEqual(state["archive_sample"], [])

            arch.write_text("", encoding="utf-8")
            ws.build_dashboard(check=True)
            state2, _ = extract_built_state(ws.root / "app" / "command_center.html")
            self.assertEqual(state2["archive_sample"], [])


@tier(2)
class TestTier2F3GuardrailBoundaries(unittest.TestCase):
    def test_t2_f3_01_word_boundary_rsa_allows_universal_and_rehearsal(self) -> None:
        with IsolatedWorkspace() as ws:
            listings = ws.read_listings()[:1]
            listings[0]["notes"] = "Universal cloud support and rehearsal testing."
            ws.write_listings(listings)
            ws.build_dashboard(check=True)
            self.assertEqual(ws.guardrail_check().returncode, 0)

            listings[0]["notes"] = f"{tok_rsa()} certificate required."
            ws.write_listings(listings)
            self.assertNotEqual(ws.guardrail_check().returncode, 0)

    def test_t2_f3_02_case_insensitive_over8_years_variants_rejected(self) -> None:
        for variant in ("Over 8 " + "Years", "8+ " + "YEARS", tok_8plus()):
            with self.subTest(variant=variant), IsolatedWorkspace() as ws:
                listings = ws.read_listings()[:1]
                listings[0]["notes"] = f"{listings[0].get('notes', '')} Experience: {variant}."
                ws.write_listings(listings)
                self.assertNotEqual(ws.guardrail_check().returncode, 0)

            with self.subTest(cover_variant=variant), IsolatedWorkspace() as ws:
                md = ws.root / "resumes" / "vsba_tech_advisor" / "cover_letter.md"
                md.write_text(md.read_text(encoding="utf-8") + f"\nExperience: {variant}.\n", encoding="utf-8")
                self.assertNotEqual(ws.build_dashboard(check=False).returncode, 0)

    def test_t2_f3_03_forbidden_token_in_template_js_comment_rejected(self) -> None:
        with IsolatedWorkspace() as ws:
            tpl = ws.root / "app" / "template.html"
            tpl.write_text(tpl.read_text(encoding="utf-8") + f"\n<script>// never emit {tok_az104()}</script>\n", encoding="utf-8")
            self.assertNotEqual(ws.guardrail_check().returncode, 0)

    def test_t2_f3_04_missing_built_html_or_malformed_json_rejected(self) -> None:
        with IsolatedWorkspace() as ws:
            (ws.root / "app" / "command_center.html").unlink(missing_ok=True)
            self.assertNotEqual(ws.guardrail_check().returncode, 0)

        with IsolatedWorkspace() as ws:
            (ws.root / "data" / "listings.json").write_text("{bad json", encoding="utf-8")
            self.assertNotEqual(ws.guardrail_check().returncode, 0)

    def test_t2_f3_05_xss_script_closing_tag_escaped_and_not_executed(self) -> None:
        with IsolatedWorkspace() as ws:
            listings = ws.read_listings()
            listings[0]["notes"] = '</script><script>window.__xssFired=true;</script>'
            ws.write_listings(listings)
            ws.build_dashboard(check=True)
            cc_text = (ws.root / "app" / "command_center.html").read_text(encoding="utf-8")
            self.assertIn("<\\/script>", cc_text)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(f"{srv.base_url}/command_center.html", wait_js="Boolean(typeof S === 'object')")
                self.assertFalse(bool(chrome.eval("Boolean(window.__xssFired)")))

    def test_t2_f3_06_hospitality_keyword_variations_rejected(self) -> None:
        for role in ("Barista", "Bartender", "Kitchen Hand", "Hospitality Manager"):
            with self.subTest(role=role), IsolatedWorkspace() as ws:
                listings = ws.read_listings()[:1]
                listings[0]["role"] = role
                ws.write_listings(listings)
                self.assertNotEqual(ws.guardrail_check().returncode, 0)


@tier(2)
class TestTier2F4BuildAndCryptoBoundaries(unittest.TestCase):
    def test_t2_f4_01_encrypt_page_rejects_short_passphrase(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            res = ws.encrypt_page("12345")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("at least 6 characters", res.stderr + res.stdout)

    def test_t2_f4_02_wrong_passphrase_fails_in_browser(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(f"{srv.base_url}/protected/index.html")
                msg = chrome.unlock_protected("wrongpass123", expect_success=False)
                self.assertEqual(msg, "Wrong passphrase.")
                self.assertFalse(bool(chrome.eval("typeof S === 'object'")))

    def test_t2_f4_03_jcc_passphrase_env_fallback_without_file(self) -> None:
        with IsolatedWorkspace() as ws:
            (ws.root / "data" / ".jcc_passphrase").unlink(missing_ok=True)
            prot = ws.root / "app" / "protected" / "index.html"
            prot.unlink(missing_ok=True)
            ws.build_dashboard(extra_env={"JCC_PASSPHRASE": "sam989"}, check=True)
            self.assertTrue(prot.exists())
            plain = decrypt_protected_html(prot, "sam989")
            self.assertEqual(plain, (ws.root / "app" / "command_center.html").read_text(encoding="utf-8"))

    def test_t2_f4_04_missing_passphrase_builds_command_center_cleanly(self) -> None:
        with IsolatedWorkspace() as ws:
            (ws.root / "data" / ".jcc_passphrase").unlink(missing_ok=True)
            res = ws.build_dashboard(check=True)
            self.assertEqual(res.returncode, 0)
            self.assertTrue((ws.root / "app" / "command_center.html").exists())

    def test_t2_f4_05_all_outreach_bodies_strictly_under_120_words(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            state, _ = extract_built_state(ws.root / "app" / "command_center.html")
            for l in state["listings"]:
                words = l["outreach_text"]["body"].split()
                self.assertGreaterEqual(len(words), 1, l["id"])
                self.assertLess(len(words), 120, l["id"])

    def test_t2_f4_06_missing_last_run_json_succeeds_and_renders(self) -> None:
        with IsolatedWorkspace() as ws:
            (ws.root / "data" / "last_run.json").unlink(missing_ok=True)
            ws.build_dashboard(check=True)
            state, _ = extract_built_state(ws.root / "app" / "command_center.html")
            self.assertEqual(state["last_run"], {})
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(f"{srv.base_url}/command_center.html", wait_js="Boolean(document.querySelector('#nav button'))")
                ui_switch_tab(chrome, "Insights")
                self.assertEqual(chrome.page_errors(), [])


@tier(2)
class TestTier2F5ServerAPIBoundaries(unittest.TestCase):
    def _raw_get(self, port: int, path: str) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            return resp.status, resp.read()
        finally:
            conn.close()

    def test_t2_f5_01_path_traversal_attempts_on_pdfs_blocked(self) -> None:
        with IsolatedWorkspace() as ws, LocalAppServer(ws) as srv:
            assert srv.port is not None
            for bad in (
                "/pdfs/../data/applications.jsonl",
                "/pdfs/%2e%2e%2fdata%2f.jcc_passphrase",
                "/pdfs/../../data/applications.jsonl",
                "/pdfs/../../data/.jcc_passphrase",
                "/pdfs/%2e%2e%2f%2e%2e%2fdata%2f.jcc_passphrase",
                "/pdfs/a\\b.pdf",
                "/pdfs/sub/file.pdf",
            ):
                status, body = self._raw_get(srv.port, bad)
                self.assertIn(status, (400, 403, 404), f"{bad} returned {status}")
                self.assertNotIn(b"sam989", body)
                self.assertNotIn(b"Hawkmoon", body)

    def test_t2_f5_02_nonexistent_pdf_returns_404(self) -> None:
        with IsolatedWorkspace() as ws, LocalAppServer(ws) as srv:
            st, _, _ = srv.get_bytes("/pdfs/does_not_exist.pdf")
            self.assertEqual(st, 404)

    def test_t2_f5_03_malformed_json_body_returns_400_without_corrupting_data(self) -> None:
        with IsolatedWorkspace() as ws, LocalAppServer(ws) as srv:
            before = (ws.root / "data" / "applications.jsonl").read_bytes()
            for ep in ("/api/applications", "/api/applications/update", "/api/sync-ui"):
                st, _, _ = srv.request("POST", ep, body="{bad json", headers={"Content-Type": "application/json"})
                self.assertEqual(st, 400, f"{ep} should return 400 on malformed JSON")
            self.assertEqual((ws.root / "data" / "applications.jsonl").read_bytes(), before)

    def test_t2_f5_04_missing_fields_400_and_unknown_id_404(self) -> None:
        with IsolatedWorkspace() as ws, LocalAppServer(ws) as srv:
            st_c, _ = srv.post_json("/api/applications", {"company": "", "role": ""})
            self.assertEqual(st_c, 400)
            st_u, body_u = srv.post_json("/api/applications/update", {"id": "nope999", "status": "screen"})
            self.assertEqual(st_u, 404)
            self.assertFalse(body_u.get("ok", True))

    def test_t2_f5_05_api_rebuild_fails_cleanly_on_guardrail_violation(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            cc_before = (ws.root / "app" / "command_center.html").read_bytes()
            listings = ws.read_listings()
            listings[0]["notes"] += f" {tok_wwcc()}"
            ws.write_listings(listings)
            with LocalAppServer(ws) as srv:
                st, body = srv.post_json("/api/rebuild", {})
                self.assertIn(st, (400, 422, 500))
                self.assertIsInstance(body, dict)
                self.assertFalse(body.get("ok", True))
                self.assertEqual((ws.root / "app" / "command_center.html").read_bytes(), cc_before)

    def test_t2_f5_06_root_auto_rebuilds_if_command_center_missing(self) -> None:
        with IsolatedWorkspace() as ws:
            cc = ws.root / "app" / "command_center.html"
            cc.unlink(missing_ok=True)
            with LocalAppServer(ws) as srv:
                st, _, body = srv.get_bytes("/")
                self.assertEqual(st, 200)
                self.assertIn(b"/*__STATE_START__*/", body)
                self.assertTrue(cc.exists())


@tier(2)
class TestTier2F6CLISyncAndDeployBoundaries(unittest.TestCase):
    def test_t2_f6_01_job_cli_sync_ui_idempotent_on_repeated_import(self) -> None:
        with IsolatedWorkspace() as ws:
            exp = ws.root / "exp.json"
            exp.write_text(json.dumps({"L:L-vsba-tech": {"applied_at": "2026-11-29"}}), encoding="utf-8")
            self.assertEqual(ws.job_cli("sync-ui", str(exp)).returncode, 0)
            count1 = len(ws.read_applications())
            res2 = ws.job_cli("sync-ui", str(exp))
            self.assertEqual(res2.returncode, 0)
            self.assertEqual(len(ws.read_applications()), count1)

    def test_t2_f6_02_job_cli_sync_ui_malformed_or_missing_file_fails_safely(self) -> None:
        with IsolatedWorkspace() as ws:
            before = (ws.root / "data" / "applications.jsonl").read_bytes()
            self.assertNotEqual(ws.job_cli("sync-ui", str(ws.root / "no.json")).returncode, 0)
            bad = ws.root / "bad.json"
            bad.write_text("{invalid", encoding="utf-8")
            self.assertNotEqual(ws.job_cli("sync-ui", str(bad)).returncode, 0)
            self.assertEqual((ws.root / "data" / "applications.jsonl").read_bytes(), before)

    def test_t2_f6_03_job_cli_sync_ui_unknown_listing_and_empty_json_safe(self) -> None:
        with IsolatedWorkspace() as ws:
            exp = ws.root / "edge.json"
            exp.write_text(json.dumps({"L:L-unknown-id": {"applied_at": "2026-11-29"}}), encoding="utf-8")
            self.assertEqual(ws.job_cli("sync-ui", str(exp)).returncode, 0)
            empty = ws.root / "empty.json"
            empty.write_text("{}", encoding="utf-8")
            self.assertEqual(ws.job_cli("sync-ui", str(empty)).returncode, 0)

    def test_t2_f6_04_refresh_dry_run_writes_zero_files(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            tracked = [
                ws.root / "data" / "applications.jsonl",
                ws.root / "data" / "archive.jsonl",
                ws.root / "data" / "last_run.json",
                ws.root / "app" / "command_center.html",
            ]
            before = {p: _sha256(p) for p in tracked}
            res = ws.refresh("--no-gmail", "--no-drive", "--dry-run")
            self.assertEqual(res.returncode, 0)
            json.loads(res.stdout)
            for p, h in before.items():
                self.assertEqual(_sha256(p), h, f"--dry-run modified {p.name}")

    def test_t2_f6_05_deploy_gcloud_aborts_on_guardrail_or_missing_gcloud(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.install_mock_gcloud("e2e-proj")
            listings = ws.read_listings()
            listings[0]["notes"] += f" {tok_az104()}"
            ws.write_listings(listings)
            res = ws.run_shell("scripts/deploy_gcloud.sh")
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse(any(c.startswith("gcloud run deploy") for c in ws.read_cli_calls()))

        with IsolatedWorkspace() as ws:
            ws.remove_mock_tool("gcloud")
            res = ws.run_shell("scripts/deploy_gcloud.sh", hide_real_gcloud=True)
            self.assertNotEqual(res.returncode, 0)


@tier(2)
class TestTier2F7QueueBoundaries(_SharedStaticBoundaryMixin, unittest.TestCase):
    def test_t2_f7_01_empty_search_query_renders_empty_state(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.fill("#search", "zzz_no_match_999")
        self.assertEqual(ui_queue_cards(self.chrome), [])
        self.assertIn("No jobs match", self.chrome.eval("document.querySelector('#main').textContent"))
        self.assertEqual(self.chrome.page_errors(), [])

    def test_t2_f7_02_filter_pill_with_zero_matches_renders_cleanly(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.eval(
            "S.listings.filter(l => l.track === 'B').forEach(l => { ov['L:' + l.id] = {applied_at: S.today, steps: {}}; }); save(); render();"
        )
        ui_click_filter_pill(self.chrome, "Track B")
        self.assertEqual(ui_queue_cards(self.chrome), [])
        self.assertIn("(0)", self.chrome.eval("document.querySelector('#main').textContent"))
        ui_click_filter_pill(self.chrome, "All")
        self.assertGreater(len(ui_queue_cards(self.chrome)), 0)

    def test_t2_f7_03_all_listings_applied_empty_queue_and_today_clear(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.eval(
            "S.listings.forEach(l => { ov['L:' + l.id] = {applied_at: S.today, steps: {}}; }); save(); render();"
        )
        self.assertEqual(ui_queue_cards(self.chrome), [])
        ui_switch_tab(self.chrome, "Today")
        self.assertIn("Queue clear", self.chrome.eval("document.querySelector('#main').textContent"))

    def test_t2_f7_04_tie_breaking_deterministic_order(self) -> None:
        self.open_clean("Apply queue")
        cards1 = [c["title"] for c in ui_queue_cards(self.chrome)]
        self.chrome.reload(wait_js="Boolean(document.querySelector('#nav button'))")
        ui_switch_tab(self.chrome, "Apply queue")
        cards2 = [c["title"] for c in ui_queue_cards(self.chrome)]
        self.assertEqual(cards1, cards2)

    def test_t2_f7_05_search_matches_location_and_role_case_insensitively(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.fill("#search", "prahran")
        self.assertTrue(any("Victoria Police" in c["title"] for c in ui_queue_cards(self.chrome)))
        self.chrome.fill("#search", "vpsg4")
        self.assertTrue(any("VSBA" in c["title"] for c in ui_queue_cards(self.chrome)))


@tier(2)
class TestTier2F8AnswerBankBoundaries(_SharedStaticBoundaryMixin, unittest.TestCase):
    def test_t2_f8_01_clipboard_rejection_does_not_throw_pageerror(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.eval("window.__jccSpies.clipboardReject = true;")
        ui_click_card_action(self.chrome, "L-vsba-tech", "copy-cover", "Copy Cover")
        self.chrome.client.pump(0.15)
        self.assertEqual(self.chrome.page_errors(), [])

    def test_t2_f8_02_empty_star_proofs_handled_safely(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.eval("if (S.answer_bank) { S.answer_bank.star_proofs = []; render(); }")
        self.chrome.client.pump(0.1)
        self.assertEqual(self.chrome.page_errors(), [])

    def test_t2_f8_03_knockout_guard_flags_casual_pay_threshold(self) -> None:
        self.open_clean("Apply queue")
        text = self.chrome.eval("document.body.innerText")
        self.assertIn("33.05", text)

    def test_t2_f8_04_per_card_quick_fill_respects_track_context(self) -> None:
        self.open_clean("Apply queue")
        cards = ui_queue_cards(self.chrome)
        vsba = next(c for c in cards if "VSBA" in c["title"])
        chandler = next(c for c in cards if "Chandler Services" in c["title"])

        for chip_lbl in ("Track A Pay", "Verified Certs", "STAR:"):
            self.assertIn(chip_lbl, vsba["text"], f"Missing Track A chip {chip_lbl!r} on VSBA card")
        for tb_only in ("White Card", "Casual Floor", "VIC Licence + Car", "Track B Pay"):
            self.assertNotIn(tb_only, vsba["text"], f"Track B chip {tb_only!r} leaked onto Track A VSBA card")

        for chip_lbl in ("Track B Pay", "VIC Licence + Car", "White Card", "Casual Floor"):
            self.assertIn(chip_lbl, chandler["text"], f"Missing Track B chip {chip_lbl!r} on Chandler card")
        for ta_only in ("Track A Pay", "Verified Certs"):
            self.assertNotIn(ta_only, chandler["text"], f"Track A chip {ta_only!r} leaked onto Track B Chandler card")

        self.chrome.clear_spies()
        clicked_a = self.chrome.eval(
            """(() => {
                const card = document.querySelector('#main [data-listing-id="L-vsba-tech"]');
                const btn = card && [...card.querySelectorAll('.chips button.chip')].find(b => b.textContent.includes('Track A Pay'));
                if (!btn) return false;
                btn.click();
                return true;
            })()"""
        )
        self.assertTrue(clicked_a, "Track A Pay chip button not found on VSBA card")
        self.chrome.client.pump(0.1)
        copied_a = self.chrome.get_spies()["copied"]
        self.assertTrue(copied_a and "$90,000" in copied_a[-1] and "$33.05/hr" not in copied_a[-1], copied_a)

        self.chrome.clear_spies()
        clicked_b = self.chrome.eval(
            """(() => {
                const card = document.querySelector('#main [data-listing-id="L-chandler"]');
                const btn = card && [...card.querySelectorAll('.chips button.chip')].find(b => b.textContent.includes('Track B Pay'));
                if (!btn) return false;
                btn.click();
                return true;
            })()"""
        )
        self.assertTrue(clicked_b, "Track B Pay chip button not found on Chandler card")
        self.chrome.client.pump(0.1)
        copied_b = self.chrome.get_spies()["copied"]
        self.assertTrue(copied_b and "$33.05/hr" in copied_b[-1] and "$90,000" not in copied_b[-1], copied_b)
        self.assertEqual(self.chrome.page_errors(), [])

    def test_t2_f8_05_copy_chips_contain_zero_confirm_or_insert_placeholders(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.clear_spies()
        ui_open_answer_bank(self.chrome)
        self.chrome.eval(
            """(() => {
                [...document.querySelectorAll('#ab-drawer button.chip, [data-ab-copy], [data-copy-chip]')].forEach(b => b.click());
            })()"""
        )
        self.chrome.client.pump(0.15)
        copied = self.chrome.get_spies()["copied"]
        self.assertGreater(len(copied), 0)
        for item in copied:
            self.assertNotIn(tok_confirm(), item)
            self.assertNotIn("[INSERT", item)


@tier(2)
class TestTier2F9ComposerBoundaries(_SharedStaticBoundaryMixin, unittest.TestCase):
    def test_t2_f9_01_listing_without_cover_md_omits_cover_pdf_but_keeps_pitch(self) -> None:
        self.open_clean("Apply queue")
        cards = ui_queue_cards(self.chrome)
        duncan = next(c for c in cards if "Duncan Solutions" in c["title"])
        self.assertNotIn("Cover Letter PDF", duncan["text"])
        ui_click_card_action(self.chrome, "L-duncan-portmelb", "copy-cover", "Copy Pitch")
        copied = self.chrome.get_spies()["copied"]
        self.assertTrue(copied and "Duncan" in copied[-1], copied)

    def test_t2_f9_02_outreach_modal_escapes_special_chars_in_mailto(self) -> None:
        self.open_clean("Apply queue")
        ui_click_card_action(self.chrome, "L-ahpra-cloud", "open-outreach", "Outreach")
        ui_fill_dialog_field(self.chrome, "subject", 'Role & Ops? "Urgent"')
        ui_fill_dialog_field(self.chrome, "body", "Line 1 & 2\nLine 3")
        dlg = ui_dialog_state(self.chrome)
        href = dlg["mailtoHref"] or ""
        self.assertTrue(href.startswith("mailto:"))
        self.assertNotIn('"', href)
        self.assertIn("Role & Ops?", unquote(href))
        self.assertIn("Line 1 & 2", unquote(href))

    def test_t2_f9_03_escape_or_close_closes_outreach_modal_cleanly(self) -> None:
        self.open_clean("Apply queue")
        ui_click_card_action(self.chrome, "L-vsba-tech", "open-outreach", "Outreach")
        self.assertTrue(ui_dialog_state(self.chrome)["open"])
        self.chrome.press_key("Escape")
        self.chrome.client.pump(0.1)
        self.assertFalse(ui_dialog_state(self.chrome)["open"])

    def test_t2_f9_04_c_shortcut_on_listing_without_cover_md_safe(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.fill("#search", "Bayside City Council")
        self.chrome.eval("document.querySelector('#search').blur()")
        self.chrome.press_key("c")
        self.assertEqual(self.chrome.page_errors(), [])

    def test_t2_f9_05_outreach_composer_with_empty_to_hint(self) -> None:
        self.open_clean("Apply queue")
        ui_click_card_action(self.chrome, "L-chandler", "open-outreach", "Outreach")
        dlg = ui_dialog_state(self.chrome)
        self.assertTrue(dlg["open"])
        self.assertTrue((dlg["subject"] or "").strip())
        self.assertTrue((dlg["body"] or "").strip())
        self.assertTrue((dlg["mailtoHref"] or "").startswith("mailto:"))


@tier(2)
class TestTier2F10PDFModalBoundaries(_SharedStaticBoundaryMixin, unittest.TestCase):
    def test_t2_f10_01_missing_pdf_key_shows_toast_without_pageerror(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.eval("delete PDFS['Sam_Ludwig_Resume_VicGov_System_Engineer.pdf'];")
        ui_click_card_action(self.chrome, "L-tzv-sysengineer", "preview-resume", "View PDF")
        toast = self.chrome.eval("document.querySelector('#toast').textContent")
        self.assertIn("Missing PDF", toast)
        self.assertFalse(ui_pdf_modal_state(self.chrome)["visible"])
        self.assertEqual(self.chrome.page_errors(), [])

    def test_t2_f10_02_backdrop_click_closes_pdfmodal_and_revokes_blob(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.clear_spies()
        ui_click_card_action(self.chrome, "L-vsba-tech", "preview-resume", "View PDF")
        created = self.chrome.get_spies()["createdUrls"]
        self.chrome.eval("document.querySelector('#pdfmodal').click()")
        self.chrome.client.pump(0.1)
        st = ui_pdf_modal_state(self.chrome)
        self.assertFalse(st["visible"])
        self.assertIn(st["frameData"], ("", "about:blank"))
        self.assertTrue(any(u in self.chrome.get_spies()["revokedUrls"] for u in created))

    def test_t2_f10_03_rapidly_opening_3_pdfs_shows_no_stale_title(self) -> None:
        self.open_clean("Apply queue")
        for lid, expected_pdf in (
            ("L-tzv-sysengineer", "Sam_Ludwig_Resume_VicGov_System_Engineer.pdf"),
            ("L-vsba-tech", "Sam_Ludwig_Resume_VSBA_Tech_Advisor.pdf"),
            ("L-ahpra-cloud", "Sam_Ludwig_Resume_AHPRA_Cloud_Infra.pdf"),
        ):
            ui_click_card_action(self.chrome, lid, "preview-resume", "View PDF")
            self.assertEqual(ui_pdf_modal_state(self.chrome)["name"], expected_pdf)
            self.chrome.eval("closePdf()")

    def test_t2_f10_04_mobile_390_pdf_modal_fits_viewport_and_touch_friendly(self) -> None:
        self.open_clean("Apply queue", width=390, height=844, mobile=True)
        ui_click_card_action(self.chrome, "L-vsba-tech", "preview-resume", "View PDF")
        st = ui_pdf_modal_state(self.chrome)
        self.assertTrue(st["visible"])
        self.assertLessEqual(st["boxRect"]["right"], 390.5)
        self.assertLessEqual(st["boxRect"]["bottom"], 844.5)
        btn_heights = self.chrome.eval(
            "[...document.querySelectorAll('#pdfbar button, #pdfbar a')].map(el => Math.round(el.getBoundingClientRect().height))"
        )
        self.assertTrue(all(h >= 40 for h in btn_heights), btn_heights)

    def test_t2_f10_05_framed_iframe_mode_displays_hint_and_valid_urls(self) -> None:
        self.open_clean("Today")
        host = self.ws.root / "app" / "_t2_iframe.html"
        host.write_text(
            '<!DOCTYPE html><html><body><iframe id="f" src="/command_center.html" style="width:1000px;height:700px"></iframe></body></html>',
            encoding="utf-8",
        )
        self.chrome.navigate(f"{self.srv.base_url}/_t2_iframe.html")
        self.chrome.wait_for(
            "Boolean(document.querySelector('#f').contentDocument && document.querySelector('#f').contentDocument.querySelector('#nav button'))"
        )
        self.chrome.eval(
            """(() => {
                const d = document.querySelector('#f').contentDocument;
                [...d.querySelectorAll('#nav button')].find(b => /queue/i.test(b.textContent)).click();
                [...d.querySelectorAll('#main button')].find(b => /resume pdf/i.test(b.textContent)).click();
            })()"""
        )
        self.chrome.client.pump(0.1)
        res = self.chrome.eval(
            """(() => {
                const d = document.querySelector('#f').contentDocument;
                return {
                    hint: getComputedStyle(d.querySelector('#pdfhint')).display !== 'none',
                    dl: d.querySelector('#pdfdl').getAttribute('href'),
                    nw: d.querySelector('#pdfnew').getAttribute('href'),
                };
            })()"""
        )
        self.assertTrue(res["hint"])
        self.assertTrue(res["dl"].startswith(("blob:", "data:", "/pdfs/")))
        self.assertTrue(res["nw"].startswith(("blob:", "data:", "/pdfs/")))


@tier(2)
class TestTier2F11TrackingBoundaries(unittest.TestCase):
    def test_t2_f11_01_exact_followup_age_boundary_6d_vs_7d(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(f"{srv.base_url}/command_center.html", wait_js="Boolean(typeof S === 'object')")
                chrome.eval(
                    """(() => {
                        S.active = [
                            { id: 'age6', company: 'AgeSixCo', role: 'Eng 6d', status: 'applied', age_days: 6, notes: '', contacts: {phones:[], emails:[]} },
                            { id: 'age7', company: 'AgeSevenCo', role: 'Eng 7d', status: 'applied', age_days: 7, notes: '', contacts: {phones:[], emails:[]} }
                        ];
                        render();
                    })()"""
                )
                due_txt = chrome.eval(
                    """(() => {
                        const h2 = [...document.querySelectorAll('#main h2')].find(h => /follow-ups due/i.test(h.textContent));
                        return h2 && h2.nextElementSibling ? h2.nextElementSibling.textContent : '';
                    })()"""
                )
                self.assertNotIn("AgeSixCo", due_txt)
                self.assertIn("AgeSevenCo", due_txt)

    def test_t2_f11_02_corrupt_localstorage_falls_back_with_zero_errors(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(f"{srv.base_url}/command_center.html", wait_js="Boolean(typeof S === 'object')")
                chrome.eval("localStorage.setItem('jcc.v2', '{corrupt');")
                chrome.clear_errors()
                chrome.reload(wait_js="Boolean(document.querySelector('#nav button') && typeof S === 'object')")
                self.assertEqual(chrome.page_errors(), [])

    def test_t2_f11_03_invalid_import_json_shows_error_toast_without_wiping_ov(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            bad_file = ws.root / "bad_import.json"
            bad_file.write_text("{not-json", encoding="utf-8")
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(f"{srv.base_url}/command_center.html", wait_js="Boolean(typeof S === 'object')")
                chrome.eval("localStorage.setItem('jcc.v2', JSON.stringify({'keep': {'note': 'safe'}}));")
                chrome.reload(wait_js="Boolean(typeof S === 'object')")
                ui_switch_tab(chrome, "Insights")
                chrome.clear_errors()

                doc = chrome.client.call("DOM.getDocument", {"depth": -1})
                inp = chrome.client.call("DOM.querySelector", {"nodeId": doc["root"]["nodeId"], "selector": '#main input[type="file"]'})
                chrome.client.call("DOM.setFileInputFiles", {"nodeId": inp["nodeId"], "files": [str(bad_file)]})
                chrome.client.pump(0.25)
                self.assertIn("safe", chrome.eval("localStorage.getItem('jcc.v2') || ''"))
                self.assertEqual(chrome.page_errors(), [])

    def test_t2_f11_04_server_stops_mid_session_falls_back_to_localstorage(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            srv = LocalAppServer(ws).start()
            with ChromeSession(1280, 800) as chrome:
                chrome.navigate(f"{srv.base_url}/", wait_js="Boolean(document.querySelector('#nav button'))")
                srv.stop()
                ui_switch_tab(chrome, "Apply queue")
                ui_click_card_action(chrome, "L-chandler", "mark-applied", "I submitted it")
                chrome.client.pump(0.2)
                self.assertIn("L:L-chandler", chrome.eval("localStorage.getItem('jcc.v2') || ''"))

    def test_t2_f11_05_moving_app_to_rejected_or_archive_removes_from_pipeline(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(f"{srv.base_url}/command_center.html", wait_js="Boolean(document.querySelector('#nav button'))")
                ui_switch_tab(chrome, "Pipeline")
                before = chrome.eval("document.querySelectorAll('#main .k, #main [data-app-id]').length")
                chrome.eval(
                    """(() => {
                        const sel = document.querySelector('#main select');
                        sel.value = 'archive';
                        sel.dispatchEvent(new Event('change', {bubbles: true}));
                    })()"""
                )
                chrome.client.pump(0.1)
                after = chrome.eval("document.querySelectorAll('#main .k, #main [data-app-id]').length")
                self.assertEqual(after, before - 1)


@tier(2)
class TestTier2F12ErgonomicsBoundaries(_SharedStaticBoundaryMixin, unittest.TestCase):
    def test_t2_f12_01_shortcuts_suppressed_inside_inputs(self) -> None:
        self.open_clean("Apply queue")
        self.chrome.eval("document.querySelector('#search').focus()")
        self.chrome.type_text_slowly("1234jkorca/")
        self.assertIn("queue", ui_active_tab_text(self.chrome).lower())
        self.assertEqual(self.chrome.eval("document.querySelector('#search').value"), "1234jkorca/")

    def test_t2_f12_02_escape_inside_search_blurs_focus(self) -> None:
        self.open_clean("Today")
        self.chrome.press_key("/")
        self.assertEqual(self.chrome.eval("document.activeElement.id"), "search")
        self.chrome.press_key("Escape")
        self.assertNotEqual(self.chrome.eval("document.activeElement ? document.activeElement.id : ''"), "search")
        self.chrome.press_key("2")
        self.assertIn("queue", ui_active_tab_text(self.chrome).lower())

    def test_t2_f12_03_j_k_boundary_clamping_at_first_and_last_card(self) -> None:
        self.open_clean("Apply queue")
        total = len(ui_queue_cards(self.chrome))
        self.chrome.press_key("k")
        self.assertTrue(self.chrome.eval("Boolean(document.querySelector('#q0.sel, [data-selected=\"true\"][data-idx=\"0\"]'))"))
        for _ in range(total + 5):
            self.chrome.press_key("j")
        self.assertTrue(
            self.chrome.eval(f"Boolean(document.querySelector('#q{total - 1}.sel, [data-selected=\"true\"][data-idx=\"{total - 1}\"]'))")
        )
        self.assertEqual(self.chrome.page_errors(), [])

    def test_t2_f12_04_responsive_breakpoint_767_vs_768_on_pipeline(self) -> None:
        self.open_clean("Pipeline", width=390, height=844, mobile=True)
        lay390 = ui_pipeline_layout(self.chrome)
        self.assertLessEqual(lay390["scrollWidth"], 390)

        self.chrome.set_viewport(767, 844, mobile=True, scale=1.0)
        self.chrome.reload(wait_js="Boolean(document.querySelector('#nav button'))")
        ui_switch_tab(self.chrome, "Pipeline")
        lay767 = ui_pipeline_layout(self.chrome)
        self.assertLessEqual(lay767["scrollWidth"], 767)
        self.assertGreaterEqual(len({c["y"] for c in lay767["columns"]}), 3)

        self.chrome.set_viewport(768, 844, mobile=False, scale=1.0)
        self.chrome.reload(wait_js="Boolean(document.querySelector('#nav button'))")
        ui_switch_tab(self.chrome, "Pipeline")
        lay768 = ui_pipeline_layout(self.chrome)
        self.assertLessEqual(lay768["scrollWidth"], 768)
        self.assertGreaterEqual(len({c["x"] for c in lay768["columns"]}), 2)

        self.chrome.set_viewport(1280, 800, mobile=False, scale=1.0)
        self.chrome.reload(wait_js="Boolean(document.querySelector('#nav button'))")
        ui_switch_tab(self.chrome, "Pipeline")
        lay1280 = ui_pipeline_layout(self.chrome)
        self.assertEqual(len({c["x"] for c in lay1280["columns"]}), 4)

    def test_t2_f12_05_long_unbroken_string_does_not_overflow_mobile_390(self) -> None:
        self.open_clean("Apply queue", width=390, height=844, mobile=True)
        long_url = "https://example.com/" + ("a" * 120)
        self.chrome.eval(f"S.listings[0].notes = {json.dumps(long_url)}; render();")
        self.chrome.client.pump(0.1)
        self.assertTrue(self.chrome.check_no_horizontal_overflow(), "Long unbroken string caused horizontal overflow at 390px")


if __name__ == "__main__":
    unittest.main()
