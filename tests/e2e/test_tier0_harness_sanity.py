"""Tier 0: E2E Harness & Isolation Sanity Self-Tests (must pass 100% on any codebase state)."""

from __future__ import annotations

import json
import os
import unittest

from cryptography.exceptions import InvalidTag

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
    )


@tier(0)
class TestTier0HarnessSanity(unittest.TestCase):
    def test_t0_01_isolated_workspace_strips_env_and_blocks_external_clis(self) -> None:
        with IsolatedWorkspace() as ws:
            art_dir = ws.root / "external_art"
            art_dir.mkdir()
            env = ws.subprocess_env({"JCC_ARTIFACT_DIR": None})
            self.assertNotIn("JCC_ARTIFACT_DIR", env)
            self.assertNotIn("JCC_PASSPHRASE", env)
            self.assertEqual(env["HOME"], str(ws.fake_home))
            self.assertTrue(env["PATH"].startswith(str(ws.fake_bin)))

            # Verify mock gmail / gdrive / gcloud block and log calls
            res = ws.refresh("--no-drive")
            self.assertEqual(res.returncode, 0)
            calls = ws.read_cli_calls()
            self.assertTrue(any(c.startswith("gmail ") for c in calls), calls)
            self.assertFalse(any(c.startswith("gdrive ") for c in calls), calls)

            # Mutate isolated copy only
            ws.job_cli("add", "--company", "Tier0IsolationCo", "--role", "Test Role", "--status", "applied", check=True)
            apps = ws.read_applications()
            self.assertTrue(any(a["company"] == "Tier0IsolationCo" for a in apps))

            live_apps = [
                json.loads(ln)
                for ln in (REPO_ROOT / "data" / "applications.jsonl").read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            self.assertFalse(any(a["company"] == "Tier0IsolationCo" for a in live_apps))

    def test_t0_02_local_app_server_ephemeral_port_and_isolation(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.job_cli("add", "--company", "EphemeralServerCo", "--role", "Cloud QA", "--status", "applied", check=True)
            with LocalAppServer(ws) as srv:
                self.assertNotEqual(srv.port, 8765)
                status, _, body = srv.get_bytes("/")
                self.assertEqual(status, 200)
                self.assertIn(b"<html", body.lower())

                st, data = srv.get_json("/api/data")
                self.assertEqual(st, 200)
                self.assertIsInstance(data, dict)
                apps = data.get("applications") or data.get("active") or []
                self.assertTrue(any(a.get("company") == "EphemeralServerCo" for a in apps))

    def test_t0_03_static_app_server_favicon_and_api_404(self) -> None:
        with IsolatedWorkspace() as ws:
            with StaticAppServer(ws.root / "app") as srv:
                st_fav, _, _ = srv.get_bytes("/favicon.ico")
                self.assertEqual(st_fav, 204)
                st_api, _, _ = srv.get_bytes("/api/health")
                self.assertEqual(st_api, 404)
                st_html, _, html = srv.get_bytes("/command_center.html")
                self.assertEqual(st_html, 200)
                self.assertIn(b"/*__STATE_START__*/", html)

    def test_t0_04_pure_python_pdf_extraction_all_13_ready_pdfs(self) -> None:
        pdf_dir = REPO_ROOT / "resumes" / "ready_pdfs"
        pdfs = sorted(pdf_dir.glob("*.pdf"))
        self.assertEqual(len(pdfs), 13, [p.name for p in pdfs])
        for pdf in pdfs:
            pages = count_pdf_pages(pdf)
            text = extract_pdf_text(pdf)
            self.assertGreater(len(text), 200, f"Too little text extracted from {pdf.name}")
            self.assertIn("Ludwig", text, f"Missing surname in extracted text of {pdf.name}")
            if "Cover_Letter" in pdf.name:
                self.assertEqual(pages, 1, f"{pdf.name} expected 1 page, got {pages}")
            else:
                self.assertIn(pages, (1, 2), f"{pdf.name} expected 1-2 pages, got {pages}")

    def test_t0_05_crypto_oracle_and_state_markers(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            cc_path = ws.root / "app" / "command_center.html"
            prot_path = ws.root / "app" / "protected" / "index.html"
            state, pdfs = extract_built_state(cc_path)
            self.assertIn("active", state)
            self.assertIn("listings", state)
            self.assertEqual(len(pdfs), 13)

            decrypted = decrypt_protected_html(prot_path, "sam989")
            self.assertEqual(decrypted, cc_path.read_text(encoding="utf-8"))
            with self.assertRaises(InvalidTag):
                decrypt_protected_html(prot_path, "wrong-passphrase")

    def test_t0_06_chrome_cdp_large_frames_viewports_unlock_and_error_capture(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                # 1. Static command_center.html over HTTP + >64KB frames
                chrome.navigate(
                    f"{srv.base_url}/command_center.html",
                    wait_js="Boolean(document.querySelector('#nav button') && typeof S === 'object')",
                )
                state_json_len = chrome.eval("JSON.stringify(S).length")
                self.assertGreater(state_json_len, 65535)
                echoed_len = chrome.eval('("x".repeat(70000)).length')
                self.assertEqual(echoed_len, 70000)
                self.assertTrue(chrome.check_no_horizontal_overflow())
                self.assertEqual(chrome.page_errors(ignore_favicon=True), [])

                # 2. Mobile 390x844 viewport emulation
                chrome.set_viewport(390, 844, mobile=True, scale=2.0)
                inner_w = chrome.eval("window.innerWidth")
                self.assertEqual(inner_w, 390)

                # 3. Spies bootstrapped on document
                chrome.eval("navigator.clipboard.writeText('hello-spy'); window.open('https://example.com', '_blank');")
                chrome.client.pump(0.05)
                spies = chrome.get_spies()
                self.assertEqual(spies["copied"], ["hello-spy"])
                self.assertEqual(spies["opened"][0]["url"], "https://example.com")

                # 4. Protected page wrong passphrase + sam989 unlock over HTTP
                chrome.set_viewport(1280, 800, mobile=False, scale=1.0)
                chrome.clear_errors()
                chrome.navigate(f"{srv.base_url}/protected/index.html")
                err_txt = chrome.unlock_protected("wrongpass123", expect_success=False)
                self.assertEqual(err_txt, "Wrong passphrase.")
                status = chrome.unlock_protected("sam989", expect_success=True)
                self.assertEqual(status, "unlocked")
                self.assertEqual(chrome.page_errors(ignore_favicon=True), [])

                # 5. Protected page sam989 unlock over file://
                chrome.clear_errors()
                chrome.navigate((ws.root / "app" / "protected" / "index.html").as_uri())
                self.assertEqual(chrome.unlock_protected("sam989", expect_success=True), "unlocked")
                self.assertEqual(chrome.page_errors(ignore_favicon=True), [])

                # 6. Synthetic error capture (console.error + uncaught exception)
                chrome.clear_errors()
                chrome.eval("console.error('synthetic-console-err'); setTimeout(() => { throw new Error('synthetic-uncaught'); }, 10);")
                chrome.client.pump(0.25)
                errs = chrome.page_errors(ignore_favicon=True)
                joined = " ".join(e.get("text", "") for e in errs)
                self.assertIn("synthetic-console-err", joined)
                self.assertIn("synthetic-uncaught", joined)


if __name__ == "__main__":
    unittest.main()
