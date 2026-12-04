#!/usr/bin/env python3
"""Unit and integration tests for M2 (Unified Local Server, CLI Sync & Workflow Pipeline)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from app import server as jcc_server  # noqa: E402
from scripts import gmail_scan, job_cli, refresh  # noqa: E402


def _seed_temp_root(troot: Path, *, with_command_center: bool = False) -> None:
    """Populate an isolated temp root without touching live /Users/s/job-search/data/."""
    (troot / "app").mkdir(parents=True, exist_ok=True)
    (troot / "data").mkdir(parents=True, exist_ok=True)
    (troot / "memory").mkdir(parents=True, exist_ok=True)
    (troot / "resumes" / "ready_pdfs").mkdir(parents=True, exist_ok=True)
    (troot / "resumes" / "vicgov_system_engineer").mkdir(parents=True, exist_ok=True)

    shutil.copy2(ROOT / "app" / "template.html", troot / "app" / "template.html")
    if with_command_center and (ROOT / "app" / "command_center.html").exists():
        shutil.copy2(ROOT / "app" / "command_center.html", troot / "app" / "command_center.html")

    # Copy sample PDFs and cover letter used by listings
    for pdf in sorted((ROOT / "resumes" / "ready_pdfs").glob("*.pdf"))[:3]:
        shutil.copy2(pdf, troot / "resumes" / "ready_pdfs" / pdf.name)
    for extra in (
        "Sam_Ludwig_Resume_VicGov_System_Engineer.pdf",
        "Sam_Ludwig_Cover_Letter_VicGov_System_Engineer.pdf",
    ):
        src = ROOT / "resumes" / "ready_pdfs" / extra
        if src.exists():
            shutil.copy2(src, troot / "resumes" / "ready_pdfs" / extra)
    shutil.copy2(
        ROOT / "resumes" / "vicgov_system_engineer" / "cover_letter.md",
        troot / "resumes" / "vicgov_system_engineer" / "cover_letter.md",
    )

    listings = json.loads((ROOT / "data" / "listings.json").read_text(encoding="utf-8"))[:6]
    (troot / "data" / "listings.json").write_text(json.dumps(listings, indent=2), encoding="utf-8")

    sample_apps = [
        {
            "id": "app001",
            "company": "Acme Infrastructure",
            "role": "Systems Engineer",
            "status": "applied",
            "highest_stage": "applied",
            "channel": "direct",
            "resume_variant": "Sam_Ludwig_Resume_VicGov_System_Engineer.pdf",
            "fit_score": 5,
            "url": "https://example.com/jobs/1",
            "notes": "Next: Follow up | Contact: hiring@acme.example",
            "created_at": "2026-11-18",
            "updated_at": "2026-11-18T10:00:00+11:00",
            "age_days": 11,
            "history": [{"status": "applied", "at": "2026-11-18T10:00:00+11:00", "note": "Applied"}],
        },
        {
            "id": "app002",
            "company": "Beta Cloud",
            "role": "Cloud Support",
            "status": "screen",
            "highest_stage": "screen",
            "channel": "recruiter",
            "resume_variant": "base",
            "fit_score": 4,
            "url": "https://example.com/jobs/2",
            "notes": "Interview scheduled",
            "created_at": "2026-11-24",
            "updated_at": "2026-11-26T10:00:00+11:00",
            "age_days": 5,
            "history": [{"status": "screen", "at": "2026-11-26T10:00:00+11:00", "note": "Phone screen"}],
        },
    ]
    job_cli.atomic_write_jsonl(troot / "data" / "applications.jsonl", sample_apps)

    sample_archive = [
        {
            "id": "arch001",
            "company": "Old Co",
            "role": "IT Support",
            "status": "rejected",
            "highest_stage": "applied",
            "channel": "seek",
            "created_at": "2026-10-01",
            "archived_on": "2026-10-20",
            "archive_reason": "rejected",
        },
        {
            "id": "arch_hosp",
            "company": "Entrecote Hospitality Venue",
            "role": "Barista",
            "status": "rejected",
            "highest_stage": "applied",
            "channel": "seek",
            "created_at": "2026-10-01",
            "archived_on": "2026-10-20",
            "archive_reason": "rejected",
        },
    ]
    job_cli.atomic_write_jsonl(troot / "data" / "archive.jsonl", sample_archive)
    (troot / "data" / "last_run.json").write_text(
        json.dumps(
            {
                "date": "2026-11-28",
                "active": 2,
                "archived_now": 0,
                "archive_total": 2,
                "gmail": {"new": ["Seeded Corp"], "rejected": [], "closed": [], "updated": []},
                "by_status": {"applied": 1, "screen": 1},
            }
        ),
        encoding="utf-8",
    )


def _http_request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    json_body: object | None = None,
    raw_body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    data = raw_body
    req_headers = dict(headers or {})
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = Request(f"{base_url}{path}", data=data, headers=req_headers, method=method)
    try:
        with urlopen(req, timeout=15) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except HTTPError as err:
        return err.code, dict(err.headers), err.read()


class _RunningServer:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.srv = jcc_server.create_server(host="127.0.0.1", port=0, base_dir=base_dir)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)

    def __enter__(self) -> str:
        self.thread.start()
        host, port = self.srv.server_address[:2]
        return f"http://{host}:{port}"

    def __exit__(self, exc_type, exc, tb) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=3)


class TestM2ServerAndCLI(unittest.TestCase):
    def test_server_root_health_and_api_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            _seed_temp_root(troot, with_command_center=False)
            with _RunningServer(troot) as base_url:
                # Initially command_center.html does not exist -> GET / auto-builds once
                self.assertFalse((troot / "app" / "command_center.html").exists())
                status, hdrs, body = _http_request(base_url, "/")
                self.assertEqual(status, 200)
                self.assertIn("text/html", hdrs.get("Content-Type", ""))
                self.assertEqual(hdrs.get("Cache-Control"), "no-store")
                self.assertTrue((troot / "app" / "command_center.html").exists())
                html_text = body.decode("utf-8")
                self.assertIn("/*__STATE_START__*/", html_text)
                self.assertNotIn("get_quick_apply_cards", html_text)

                # GET /index.html serves the exact same built command_center.html
                st_idx, _, body_idx = _http_request(base_url, "/index.html")
                self.assertEqual(st_idx, 200)
                self.assertEqual(body_idx, body)

                # GET /api/health
                st_h, hdr_h, body_h = _http_request(base_url, "/api/health")
                self.assertEqual(st_h, 200)
                self.assertEqual(hdr_h.get("Cache-Control"), "no-store")
                health = json.loads(body_h.decode("utf-8"))
                self.assertTrue(health["ok"])
                self.assertEqual(health["mode"], "local")
                self.assertIsNotNone(health["built_at"])

                # GET /api/data matches full S schema
                st_d, _, body_d = _http_request(base_url, "/api/data")
                self.assertEqual(st_d, 200)
                state = json.loads(body_d.decode("utf-8"))
                for key in (
                    "today",
                    "generated",
                    "active",
                    "listings",
                    "metrics",
                    "archived",
                    "archive_sample",
                    "last_run",
                    "answer_bank",
                    "pdfs_meta",
                    "workflow_cmds",
                ):
                    self.assertIn(key, state)

                self.assertIn("overall", state["metrics"])
                self.assertIn("channels", state["metrics"])
                self.assertIn("reasons", state["metrics"])
                scores = [l["priority_score"] for l in state["listings"]]
                self.assertEqual(scores, sorted(scores, reverse=True))
                self.assertEqual(state["archived"], 2)
                self.assertEqual(len(state["archive_sample"]), 1)
                for app in state["active"]:
                    self.assertIsInstance(app["age_days"], int)
                    self.assertIn("followup_text", app)

    def test_server_pdfs_and_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            _seed_temp_root(troot, with_command_center=True)
            outside_file = troot / "secret.pdf"
            outside_file.write_bytes(b"%PDF-1.4\nsecret")
            symlink_escape = troot / "resumes" / "ready_pdfs" / "escape.pdf"
            symlink_escape.symlink_to(outside_file)

            with _RunningServer(troot) as base_url:
                pdf_name = "Sam_Ludwig_Resume_VicGov_System_Engineer.pdf"
                st, hdrs, body = _http_request(base_url, f"/pdfs/{pdf_name}")
                self.assertEqual(st, 200)
                self.assertEqual(hdrs.get("Content-Type"), "application/pdf")
                self.assertEqual(hdrs.get("Content-Disposition"), f'inline; filename="{pdf_name}"')
                self.assertEqual(body, (troot / "resumes" / "ready_pdfs" / pdf_name).read_bytes())

                st_404, _, _ = _http_request(base_url, "/pdfs/Does_Not_Exist.pdf")
                self.assertEqual(st_404, 404)

                for bad_path in (
                    "/pdfs/../data/applications.jsonl",
                    "/pdfs/%2e%2e/data/applications.jsonl",
                    "/pdfs/%252e%252e/data/applications.jsonl",
                    "/pdfs/sub%5cfile.pdf",
                    "/pdfs/bad%00.pdf",
                    "/pdfs/not_a_pdf.txt",
                    "/pdfs/escape.pdf",
                ):
                    st_bad, _, _ = _http_request(base_url, bad_path)
                    self.assertEqual(st_bad, 403, f"Expected 403 for {bad_path}, got {st_bad}")

    def test_server_applications_create_update_and_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            _seed_temp_root(troot, with_command_center=True)
            with _RunningServer(troot) as base_url:
                # 1. Create from listing_id (backfills from listings.json)
                st_c1, _, b_c1 = _http_request(
                    base_url,
                    "/api/applications",
                    method="POST",
                    json_body={"listing_id": "L:L-tzv-sysengineer", "notes": "Submitted online"},
                )
                self.assertEqual(st_c1, 201)
                created1 = json.loads(b_c1.decode("utf-8"))["application"]
                self.assertEqual(created1["company"], "Triple Zero Victoria")
                self.assertEqual(created1["listing_id"], "L-tzv-sysengineer")
                self.assertEqual(created1["channel"], "direct")
                # age_days is derived from the AU calendar date; a UTC runner can be
                # a day behind AEDT, so accept either without losing the invariant.
                self.assertIn(created1["age_days"], (0, 1))

                # 2. Manual create
                st_c2, _, b_c2 = _http_request(
                    base_url,
                    "/api/applications",
                    method="POST",
                    json_body={"company": "Manual Co", "role": "Platform Eng", "status": "applied"},
                )
                self.assertEqual(st_c2, 201)
                app_id = json.loads(b_c2.decode("utf-8"))["application"]["id"]

                # 3. Validation errors -> 400
                for bad_payload in (
                    {"company": "", "role": "Dev"},
                    {"company": "X", "role": "Y", "status": "bogus"},
                ):
                    st_bad, _, _ = _http_request(base_url, "/api/applications", method="POST", json_body=bad_payload)
                    self.assertEqual(st_bad, 400)
                st_malformed, _, _ = _http_request(
                    base_url,
                    "/api/applications",
                    method="POST",
                    raw_body=b"{not-json",
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(st_malformed, 400)
                st_list_json, _, _ = _http_request(
                    base_url,
                    "/api/applications",
                    method="POST",
                    raw_body=b"[1, 2, 3]",
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(st_list_json, 400)

                # 4. Update status monotonically + followed_at + notes
                st_u1, _, b_u1 = _http_request(
                    base_url,
                    "/api/applications/update",
                    method="POST",
                    json_body={"id": app_id, "status": "screen", "notes": "Recruiter called", "followed_at": "2026-11-29"},
                )
                self.assertEqual(st_u1, 200)
                u1 = json.loads(b_u1.decode("utf-8"))["application"]
                self.assertEqual(u1["highest_stage"], "screen")
                self.assertEqual(u1["followed_at"], "2026-11-29")

                # Downgrade status keeps highest_stage == "screen"
                st_u2, _, b_u2 = _http_request(
                    base_url,
                    "/api/applications/update",
                    method="POST",
                    json_body={"id": app_id, "status": "applied"},
                )
                self.assertEqual(st_u2, 200)
                self.assertEqual(json.loads(b_u2.decode("utf-8"))["application"]["highest_stage"], "screen")

                # 5. Archive move to archive.jsonl
                st_arch, _, _ = _http_request(
                    base_url,
                    "/api/applications/update",
                    method="POST",
                    json_body={"id": app_id, "archived": True},
                )
                self.assertEqual(st_arch, 200)
                active_ids = {r["id"] for r in job_cli.read_jsonl(troot / "data" / "applications.jsonl")}
                arch_ids = {r["id"] for r in job_cli.read_jsonl(troot / "data" / "archive.jsonl")}
                self.assertNotIn(app_id, active_ids)
                self.assertIn(app_id, arch_ids)

                # 6. Unknown ID -> 404
                st_404, _, _ = _http_request(
                    base_url,
                    "/api/applications/update",
                    method="POST",
                    json_body={"id": "missing-id", "status": "screen"},
                )
                self.assertEqual(st_404, 404)

    def test_sync_ui_shared_merge_api_and_cli_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
            r_api, r_cli = Path(tmp1), Path(tmp2)
            _seed_temp_root(r_api, with_command_center=True)
            _seed_temp_root(r_cli, with_command_center=True)

            listings = json.loads((r_api / "data" / "listings.json").read_text(encoding="utf-8"))
            seek_listing = next((l for l in listings if str(l.get("channel_type", "")).startswith("seek")), listings[0])
            first_lid = listings[0]["id"]
            second_lid = seek_listing["id"] if seek_listing["id"] != first_lid else listings[1]["id"]

            raw_ov = {
                # steps-only must NOT create an application
                f"L:{second_lid}": {"steps": {"open": True, "resume": True}},
                # applied_at MUST create an application
                f"L:{first_lid}": {
                    "steps": {"open": True},
                    "applied_at": "2026-11-29",
                    "note": "Submitted via portal",
                },
                # Existing app001: append note preserving Next:/Contact:, advance status, mark followed
                "app001": {"status": "screen", "note": "Called recruiter", "followed": 1},
                # Existing app002: archive cleanly
                "app002": {"archived": True},
            }

            # API mode (requires {"ov": ...})
            with _RunningServer(r_api) as base_url:
                st_bad, _, _ = _http_request(base_url, "/api/sync-ui", method="POST", json_body=raw_ov)
                self.assertEqual(st_bad, 400)

                st_ok, _, body_ok = _http_request(
                    base_url, "/api/sync-ui", method="POST", json_body={"ov": raw_ov}
                )
                self.assertEqual(st_ok, 200)
                res_api = json.loads(body_ok.decode("utf-8"))
                self.assertEqual(res_api["created"], 1)
                self.assertEqual(res_api["updated"], 2)
                self.assertEqual(res_api["archived"], 1)

                # Replay must be idempotent (0/0)
                st_rep, _, body_rep = _http_request(
                    base_url, "/api/sync-ui", method="POST", json_body={"ov": raw_ov}
                )
                self.assertEqual(st_rep, 200)
                res_rep = json.loads(body_rep.decode("utf-8"))
                self.assertEqual(res_rep["created"], 0)
                self.assertEqual(res_rep["updated"], 0)

            # CLI mode (accepts raw export.json directly)
            export_path = r_cli / "export.json"
            export_path.write_text(json.dumps(raw_ov), encoding="utf-8")
            cli_proc = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "job_cli.py"), "sync-ui", str(export_path), "--root", str(r_cli)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cli_proc.returncode, 0, cli_proc.stderr)
            res_cli = json.loads(cli_proc.stdout)
            self.assertEqual(res_cli, res_api)

            # Replay CLI is also idempotent
            cli_rep = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "job_cli.py"), "sync-ui", str(export_path), "--root", str(r_cli)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cli_rep.returncode, 0, cli_rep.stderr)
            self.assertEqual(json.loads(cli_rep.stdout)["created"], 0)
            self.assertEqual(json.loads(cli_rep.stdout)["updated"], 0)

            # Verify parity of resulting records
            api_apps = {r["id"]: r for r in job_cli.read_jsonl(r_api / "data" / "applications.jsonl")}
            cli_apps = {r["id"]: r for r in job_cli.read_jsonl(r_cli / "data" / "applications.jsonl")}
            self.assertEqual(set(api_apps.keys()), set(cli_apps.keys()))
            self.assertNotIn(f"L:{second_lid}", api_apps)
            self.assertIn(f"L:{first_lid}", api_apps)
            self.assertIn("Next: Follow up | Contact: hiring@acme.example", api_apps["app001"]["notes"])
            self.assertIn("Called recruiter", api_apps["app001"]["notes"])
            self.assertEqual(api_apps["app001"]["status"], "screen")
            self.assertTrue(api_apps["app001"].get("followed_at"))

            api_arch = {r["id"]: r for r in job_cli.read_jsonl(r_api / "data" / "archive.jsonl")}
            self.assertIn("app002", api_arch)

    def test_job_cli_existing_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            _seed_temp_root(troot)
            cli = [sys.executable, str(ROOT / "scripts" / "job_cli.py")]

            r_add = subprocess.run(
                cli + ["add", "--company", "CliTest Co", "--role", "Support Eng", "--root", str(troot)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_add.returncode, 0, r_add.stderr)
            self.assertIn("CliTest Co", r_add.stdout)

            r_list = subprocess.run(
                cli + ["list", "--root", str(troot)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_list.returncode, 0, r_list.stderr)
            self.assertIn("CliTest Co", r_list.stdout)

            r_upd = subprocess.run(
                cli + ["update", "--company", "CliTest Co", "--status", "screen", "--notes", "Passed HR", "--root", str(troot)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_upd.returncode, 0, r_upd.stderr)

            r_fb = subprocess.run(
                cli + ["log-feedback", "--category", "outreach", "--company", "CliTest Co", "--signal", "positive", "--lesson", "Direct reply worked", "--root", str(troot)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_fb.returncode, 0, r_fb.stderr)
            self.assertTrue((troot / "memory" / "feedback_log.jsonl").exists())

            r_met = subprocess.run(
                cli + ["metrics", "--root", str(troot)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_met.returncode, 0, r_met.stderr)
            self.assertIn("Pipeline Metrics", r_met.stdout)

    def test_refresh_missing_cli_mocked_gmail_and_api_refresh_rebuild(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            _seed_temp_root(troot, with_command_center=True)
            # Add a stale (>30d) app to verify archival
            apps = job_cli.read_jsonl(troot / "data" / "applications.jsonl")
            apps.append(
                {
                    "id": "stale01",
                    "company": "Ancient Corp",
                    "role": "IT Ops",
                    "status": "applied",
                    "highest_stage": "applied",
                    "channel": "seek",
                    "notes": "",
                    "created_at": "2026-09-01",
                    "updated_at": "2026-09-01T10:00:00+10:00",
                    "history": [],
                }
            )
            job_cli.atomic_write_jsonl(troot / "data" / "applications.jsonl", apps)

            # 1. Missing gmail & gdrive CLIs degrade gracefully and preserve prior last_run.json["gmail"]
            with mock.patch("shutil.which", return_value=None), mock.patch.object(
                gmail_scan, "run", side_effect=FileNotFoundError("gmail not found")
            ):
                summary = refresh.run_refresh(root=troot, no_gmail=False, no_drive=False, rebuild=False)
            self.assertFalse(summary["gmail_status"]["ok"])
            self.assertEqual(summary["gmail"], {"new": ["Seeded Corp"], "rejected": [], "closed": [], "updated": []})
            self.assertFalse(summary["drive"]["ok"])
            self.assertEqual(summary["drive"]["file_id"], refresh.DRIVE_FILE_ID)
            arch_ids = {r["id"] for r in job_cli.read_jsonl(troot / "data" / "archive.jsonl")}
            self.assertIn("stale01", arch_ids)

            # 2. Mocked gmail_scan.run exercises real scan/parse/extract logic
            def fake_gmail_run(query: str, n: int = 40) -> str:
                if "thank you for applying" in query:
                    return (
                        "\n--- Message 1 ---\n"
                        "Date: Thu, 28 Nov 2026 10:00:00 +1100\n"
                        "From: Talent Team <jobs@newco.com.au>\n"
                        "Subject: Thank you for applying to NewCo - Systems Engineer\n"
                    )
                if "interview" in query:
                    return (
                        "\n--- Message 1 ---\n"
                        "Date: Fri, 29 Nov 2026 09:00:00 +1100\n"
                        "From: Acme Infrastructure <hr@acme.example>\n"
                        "Subject: Interview invitation: Systems Engineer at Acme Infrastructure\n"
                    )
                return ""

            with mock.patch.object(gmail_scan, "run", side_effect=fake_gmail_run) as mocked_run:
                summary2 = refresh.run_refresh(root=troot, no_gmail=False, no_drive=True, rebuild=False)
            self.assertTrue(summary2["gmail_status"]["ok"])
            self.assertEqual(mocked_run.call_count, len(gmail_scan.QUERIES))
            self.assertTrue(any("NewCo" in x for x in summary2["gmail"]["new"]))
            self.assertTrue(any("Acme" in x for x in summary2["gmail"]["updated"]))

            # 3. HTTP POST /api/refresh & POST /api/rebuild
            with _RunningServer(troot) as base_url, mock.patch.object(
                gmail_scan, "run", side_effect=FileNotFoundError("gmail missing")
            ):
                st_ref, _, b_ref = _http_request(
                    base_url, "/api/refresh", method="POST", json_body={"no_gmail": False, "no_drive": True}
                )
                self.assertEqual(st_ref, 200)
                ref_data = json.loads(b_ref.decode("utf-8"))
                self.assertTrue(ref_data["ok"])
                self.assertIn("summary", ref_data)

                st_reb, _, b_reb = _http_request(base_url, "/api/rebuild", method="POST", json_body={})
                self.assertEqual(st_reb, 200)
                reb_data = json.loads(b_reb.decode("utf-8"))
                self.assertTrue(reb_data["ok"])
                self.assertGreater(reb_data["command_center_bytes"], 0)

    def test_deploy_gcloud_preflight_blocks_on_guardrail_and_dry_run(self) -> None:
        syntax = subprocess.run(
            ["bash", "-n", str(ROOT / "scripts" / "deploy_gcloud.sh")],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        dry = subprocess.run(
            ["bash", str(ROOT / "scripts" / "deploy_gcloud.sh"), "--dry-run"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(dry.returncode, 0, dry.stderr + dry.stdout)
        self.assertIn("Dry-run preflight passed", dry.stdout)

        # Negative test: failing guardrail_check.py MUST abort before cp or gcloud run deploy
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            (troot / "scripts").mkdir()
            (troot / "app" / "protected").mkdir(parents=True)
            (troot / "deploy").mkdir()
            (troot / "bin").mkdir()

            shutil.copy2(ROOT / "scripts" / "deploy_gcloud.sh", troot / "scripts" / "deploy_gcloud.sh")
            (troot / "scripts" / "build_dashboard.py").write_text("print('ok')\n", encoding="utf-8")
            (troot / "scripts" / "guardrail_check.py").write_text(
                "import sys\nprint('FAIL: guardrail violation', file=sys.stderr)\nsys.exit(1)\n",
                encoding="utf-8",
            )
            (troot / "app" / "protected" / "index.html").write_text("PBKDF2 AES-GCM", encoding="utf-8")
            marker = troot / "gcloud_was_called"
            fake_gcloud = troot / "bin" / "gcloud"
            fake_gcloud.write_text(
                f"#!/usr/bin/env bash\ntouch '{marker}'\necho fake-project\n",
                encoding="utf-8",
            )
            fake_gcloud.chmod(0o755)

            env = dict(os.environ)
            env["PATH"] = f"{troot / 'bin'}:{env.get('PATH', '')}"
            env["GCP_PROJECT"] = "test-project"
            res = subprocess.run(
                ["bash", str(troot / "scripts" / "deploy_gcloud.sh")],
                cwd=str(troot),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse((troot / "deploy" / "index.html").exists())
            self.assertFalse(marker.exists())

    def test_forbidden_literals_absent_in_m2_server_and_index(self) -> None:
        forbidden_re = re.compile(
            r"(\bRSA\b|\bWWCC\b|\[CONFIRM\]|over 8 years|hospitality|bartender|sommelier)",
            re.I,
        )
        for rel in ("app/index.html", "app/server.py"):
            content = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIsNone(forbidden_re.search(content), f"Forbidden token found in {rel}")

        idx = (ROOT / "app" / "index.html").read_text(encoding="utf-8")
        self.assertIn("./command_center.html", idx)
        self.assertNotIn("/api/", idx)

    def test_sync_ui_does_not_revert_status_via_linked_queue_stub(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            _seed_temp_root(troot, with_command_center=True)
            listings = json.loads((troot / "data" / "listings.json").read_text(encoding="utf-8"))
            lid = listings[0]["id"]
            other_lid = listings[1]["id"]

            with _RunningServer(troot) as base_url:
                # 1. Submit queue item -> creates server UUID record, then advance to screen
                st_c, _, b_c = _http_request(
                    base_url,
                    "/api/applications",
                    method="POST",
                    json_body={"listing_id": lid, "status": "applied"},
                )
                self.assertEqual(st_c, 201)
                srv_id = json.loads(b_c.decode("utf-8"))["application"]["id"]

                st_u, _, _ = _http_request(
                    base_url,
                    "/api/applications/update",
                    method="POST",
                    json_body={"id": srv_id, "status": "screen"},
                )
                self.assertEqual(st_u, 200)

                # 2. Stale L:<lid> stub with status='applied' and server_id=srv_id must NOT revert screen -> applied
                st_s1, _, b_s1 = _http_request(
                    base_url,
                    "/api/sync-ui",
                    method="POST",
                    json_body={
                        "ov": {
                            f"L:{lid}": {
                                "applied_at": "2026-11-29",
                                "status": "applied",
                                "server_id": srv_id,
                            }
                        }
                    },
                )
                self.assertEqual(st_s1, 200)
                self.assertEqual(json.loads(b_s1.decode("utf-8"))["updated"], 0)
                apps = {r["id"]: r for r in job_cli.read_jsonl(troot / "data" / "applications.jsonl")}
                self.assertEqual(apps[srv_id]["status"], "screen")

                # 3. UUID key before L: key in payload -> stays at technical with zero bogus 'applied' history entry
                st_s2, _, _ = _http_request(
                    base_url,
                    "/api/sync-ui",
                    method="POST",
                    json_body={
                        "ov": {
                            srv_id: {"status": "technical"},
                            f"L:{lid}": {
                                "applied_at": "2026-11-29",
                                "status": "applied",
                                "server_id": srv_id,
                            },
                        }
                    },
                )
                self.assertEqual(st_s2, 200)
                apps2 = {r["id"]: r for r in job_cli.read_jsonl(troot / "data" / "applications.jsonl")}
                self.assertEqual(apps2[srv_id]["status"], "technical")
                synced_statuses = [h["status"] for h in apps2[srv_id]["history"] if h.get("note") == "Synced status from UI"]
                self.assertEqual(synced_statuses, ["technical"])

                # 4. Missing listing from listings.json still matches by server_id (no duplicate created)
                (troot / "data" / "listings.json").write_text("[]", encoding="utf-8")
                st_s3, _, b_s3 = _http_request(
                    base_url,
                    "/api/sync-ui",
                    method="POST",
                    json_body={
                        "ov": {
                            f"L:{lid}": {
                                "applied_at": "2026-11-29",
                                "status": "applied",
                                "server_id": srv_id,
                                "company": listings[0]["company"],
                                "role": listings[0]["role"],
                            }
                        }
                    },
                )
                self.assertEqual(st_s3, 200)
                res_s3 = json.loads(b_s3.decode("utf-8"))
                self.assertEqual(res_s3["created"], 0)
                self.assertEqual(res_s3["updated"], 0)

            # 5. Pure static-mode export (no server_id) creates id == 'L:...' and updates cleanly
            (troot / "data" / "listings.json").write_text(json.dumps(listings, indent=2), encoding="utf-8")
            res_stat1 = job_cli.sync_ui_overrides(
                {"ov": {f"L:{other_lid}": {"applied_at": "2026-11-29", "status": "screen", "note": "Static screen"}}},
                apps_path=troot / "data" / "applications.jsonl",
                archive_path=troot / "data" / "archive.jsonl",
                listings_path=troot / "data" / "listings.json",
            )
            self.assertEqual(res_stat1["created"], 1)
            res_stat2 = job_cli.sync_ui_overrides(
                {"ov": {f"L:{other_lid}": {"applied_at": "2026-11-29", "status": "offer"}}},
                apps_path=troot / "data" / "applications.jsonl",
                archive_path=troot / "data" / "archive.jsonl",
                listings_path=troot / "data" / "listings.json",
            )
            self.assertEqual(res_stat2["updated"], 1)
            apps_final = {r["id"]: r for r in job_cli.read_jsonl(troot / "data" / "applications.jsonl")}
            self.assertEqual(apps_final[f"L:{other_lid}"]["status"], "offer")

    def test_sync_ui_dual_key_archive_preserves_uuid_note_followed_and_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            _seed_temp_root(troot, with_command_center=True)
            listings = json.loads((troot / "data" / "listings.json").read_text(encoding="utf-8"))
            lid_a = listings[0]["id"]
            lid_b = listings[1]["id"]
            lid_c = listings[2]["id"]
            lid_d = listings[3]["id"]
            apps_p = troot / "data" / "applications.jsonl"
            arch_p = troot / "data" / "archive.jsonl"
            list_p = troot / "data" / "listings.json"

            with _RunningServer(troot) as base_url:
                # Create 4 queue-linked applications on the server
                srvs: dict[str, str] = {}
                for lid in (lid_a, lid_b, lid_c, lid_d):
                    st_c, _, b_c = _http_request(
                        base_url,
                        "/api/applications",
                        method="POST",
                        json_body={"listing_id": lid, "status": "applied"},
                    )
                    self.assertEqual(st_c, 201)
                    srvs[lid] = json.loads(b_c.decode("utf-8"))["application"]["id"]

                # Case A: L:<lid_a> (inserted before uuid_a) + uuid_a both archived/rejected with note & followed_at
                st_a, _, b_a = _http_request(
                    base_url,
                    "/api/sync-ui",
                    method="POST",
                    json_body={
                        "ov": {
                            f"L:{lid_a}": {
                                "applied_at": "2026-11-29",
                                "server_id": srvs[lid_a],
                                "archived": True,
                                "status": "rejected",
                            },
                            srvs[lid_a]: {
                                "status": "rejected",
                                "archived": True,
                                "note": "Offline rejection feedback A",
                                "followed_at": "2026-11-29",
                            },
                        }
                    },
                )
                self.assertEqual(st_a, 200)
                self.assertEqual(
                    json.loads(b_a.decode("utf-8")),
                    {"ok": True, "created": 0, "updated": 1, "archived": 1},
                )
                arch_a = {r["id"]: r for r in job_cli.read_jsonl(arch_p)}
                self.assertEqual(arch_a[srvs[lid_a]]["status"], "rejected")
                self.assertIn("Offline rejection feedback A", arch_a[srvs[lid_a]]["notes"])
                self.assertEqual(arch_a[srvs[lid_a]]["followed_at"], "2026-11-29")
                self.assertEqual(arch_a[srvs[lid_a]]["archive_reason"], "rejected")

                # Idempotent replay of Case A -> 0/0/0
                st_a2, _, b_a2 = _http_request(
                    base_url,
                    "/api/sync-ui",
                    method="POST",
                    json_body={
                        "ov": {
                            f"L:{lid_a}": {
                                "applied_at": "2026-11-29",
                                "server_id": srvs[lid_a],
                                "archived": True,
                                "status": "rejected",
                            },
                            srvs[lid_a]: {
                                "status": "rejected",
                                "archived": True,
                                "note": "Offline rejection feedback A",
                                "followed_at": "2026-11-29",
                            },
                        }
                    },
                )
                self.assertEqual(st_a2, 200)
                self.assertEqual(
                    json.loads(b_a2.decode("utf-8")),
                    {"ok": True, "created": 0, "updated": 0, "archived": 0},
                )

                # Case B: L:<lid_b> (archived=True, no rejected) before uuid_b (status='screen', archived=True, note, followed_at)
                st_b, _, b_b = _http_request(
                    base_url,
                    "/api/sync-ui",
                    method="POST",
                    json_body={
                        "ov": {
                            f"L:{lid_b}": {
                                "applied_at": "2026-11-29",
                                "server_id": srvs[lid_b],
                                "archived": True,
                            },
                            srvs[lid_b]: {
                                "status": "screen",
                                "archived": True,
                                "note": "Screen stage note B",
                                "followed_at": "2026-11-29",
                            },
                        }
                    },
                )
                self.assertEqual(st_b, 200)
                self.assertEqual(json.loads(b_b.decode("utf-8")), {"ok": True, "created": 0, "updated": 1, "archived": 1})
                arch_b = {r["id"]: r for r in job_cli.read_jsonl(arch_p)}
                self.assertEqual(arch_b[srvs[lid_b]]["status"], "screen")
                self.assertEqual(arch_b[srvs[lid_b]]["highest_stage"], "screen")
                self.assertIn("Screen stage note B", arch_b[srvs[lid_b]]["notes"])
                self.assertEqual(arch_b[srvs[lid_b]]["followed_at"], "2026-11-29")
                self.assertEqual(arch_b[srvs[lid_b]]["archive_reason"], "archived in UI")

                # Case C: uuid_c (archived=True) before L:<lid_c> (note, followed_at)
                st_c2, _, b_c2 = _http_request(
                    base_url,
                    "/api/sync-ui",
                    method="POST",
                    json_body={
                        "ov": {
                            srvs[lid_c]: {"archived": True},
                            f"L:{lid_c}": {
                                "applied_at": "2026-11-29",
                                "server_id": srvs[lid_c],
                                "note": "Stub note C",
                                "followed_at": "2026-11-29",
                            },
                        }
                    },
                )
                self.assertEqual(st_c2, 200)
                self.assertEqual(json.loads(b_c2.decode("utf-8")), {"ok": True, "created": 0, "updated": 1, "archived": 1})
                arch_c = {r["id"]: r for r in job_cli.read_jsonl(arch_p)}
                self.assertIn("Stub note C", arch_c[srvs[lid_c]]["notes"])
                self.assertEqual(arch_c[srvs[lid_c]]["followed_at"], "2026-11-29")

                # Case D: BUG-2 holds (L:<lid_d> 'applied' before uuid_d 'technical') + late note merge into archive.jsonl
                st_d, _, b_d = _http_request(
                    base_url,
                    "/api/sync-ui",
                    method="POST",
                    json_body={
                        "ov": {
                            f"L:{lid_d}": {
                                "applied_at": "2026-11-29",
                                "status": "applied",
                                "server_id": srvs[lid_d],
                            },
                            srvs[lid_d]: {"status": "technical"},
                        }
                    },
                )
                self.assertEqual(st_d, 200)
                apps_d = {r["id"]: r for r in job_cli.read_jsonl(apps_p)}
                self.assertEqual(apps_d[srvs[lid_d]]["status"], "technical")
                self.assertTrue(bool(apps_d[srvs[lid_d]]["channel"]))
                synced_d = [h["status"] for h in apps_d[srvs[lid_d]]["history"] if h.get("note") == "Synced status from UI"]
                self.assertEqual(synced_d, ["technical"])

                # Merge missing note onto already-archived record in archive.jsonl + verify replay idempotency
                res_late = job_cli.sync_ui_overrides(
                    {"ov": {srvs[lid_c]: {"note": "Late archived note C"}}},
                    apps_path=apps_p,
                    archive_path=arch_p,
                    listings_path=list_p,
                )
                self.assertEqual(res_late, {"ok": True, "created": 0, "updated": 1, "archived": 0})
                arch_c2 = {r["id"]: r for r in job_cli.read_jsonl(arch_p)}
                self.assertIn("Late archived note C", arch_c2[srvs[lid_c]]["notes"])
                res_late_replay = job_cli.sync_ui_overrides(
                    {"ov": {srvs[lid_c]: {"note": "Late archived note C"}}},
                    apps_path=apps_p,
                    archive_path=arch_p,
                    listings_path=list_p,
                )
                self.assertEqual(res_late_replay, {"ok": True, "created": 0, "updated": 0, "archived": 0})

    def test_server_update_metadata_on_already_archived_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            _seed_temp_root(troot, with_command_center=True)
            with _RunningServer(troot) as base_url:
                st_c, _, b_c = _http_request(
                    base_url,
                    "/api/applications",
                    method="POST",
                    json_body={"company": "ArchiveCo", "role": "Platform Eng", "channel": "direct"},
                )
                self.assertEqual(st_c, 201)
                app_id = json.loads(b_c.decode("utf-8"))["application"]["id"]

                # Archive the application
                st_arch, _, _ = _http_request(
                    base_url,
                    "/api/applications/update",
                    method="POST",
                    json_body={"id": app_id, "archived": True},
                )
                self.assertEqual(st_arch, 200)

                # Update metadata on the already-archived record -> 200 OK
                st_meta, _, b_meta = _http_request(
                    base_url,
                    "/api/applications/update",
                    method="POST",
                    json_body={"id": app_id, "notes": "Late note", "followed_at": "2026-11-29"},
                )
                self.assertEqual(st_meta, 200)
                meta_rec = json.loads(b_meta.decode("utf-8"))["application"]
                self.assertEqual(meta_rec["notes"], "Late note")
                self.assertEqual(meta_rec["followed_at"], "2026-11-29")

                apps_ids = {r["id"] for r in job_cli.read_jsonl(troot / "data" / "applications.jsonl")}
                arch_map = {r["id"]: r for r in job_cli.read_jsonl(troot / "data" / "archive.jsonl")}
                self.assertNotIn(app_id, apps_ids)
                self.assertEqual(arch_map[app_id]["notes"], "Late note")
                self.assertEqual(arch_map[app_id]["followed_at"], "2026-11-29")

                # Conflicting status edit on archived record & unknown ID both return 404
                st_conflict, _, _ = _http_request(
                    base_url,
                    "/api/applications/update",
                    method="POST",
                    json_body={"id": app_id, "status": "offer"},
                )
                self.assertEqual(st_conflict, 404)

                st_missing, _, _ = _http_request(
                    base_url,
                    "/api/applications/update",
                    method="POST",
                    json_body={"id": "missing-id", "notes": "Nope"},
                )
                self.assertEqual(st_missing, 404)

    def test_sync_ui_linked_queue_stub_forward_stage_and_backward_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            _seed_temp_root(troot, with_command_center=True)
            listings = json.loads((troot / "data" / "listings.json").read_text(encoding="utf-8"))
            lid1 = listings[0]["id"]
            lid2 = listings[1]["id"]
            apps_p = troot / "data" / "applications.jsonl"

            with _RunningServer(troot) as base_url:
                st_c1, _, b_c1 = _http_request(
                    base_url,
                    "/api/applications",
                    method="POST",
                    json_body={"listing_id": lid1, "status": "applied"},
                )
                self.assertEqual(st_c1, 201)
                srv_id1 = json.loads(b_c1.decode("utf-8"))["application"]["id"]

                # Forward stage update ('screen') on L:<lid1> with server_id when srv_id1 not in ov
                st_f1, _, b_f1 = _http_request(
                    base_url,
                    "/api/sync-ui",
                    method="POST",
                    json_body={
                        "ov": {
                            f"L:{lid1}": {
                                "applied_at": "2026-11-30",
                                "server_id": srv_id1,
                                "status": "screen",
                                "dirty": True,
                            }
                        }
                    },
                )
                self.assertEqual(st_f1, 200)
                self.assertEqual(
                    json.loads(b_f1.decode("utf-8")),
                    {"ok": True, "created": 0, "updated": 1, "archived": 0},
                )
                apps1 = {r["id"]: r for r in job_cli.read_jsonl(apps_p)}
                self.assertEqual(apps1[srv_id1]["status"], "screen")
                self.assertEqual(apps1[srv_id1]["highest_stage"], "screen")

                # Idempotent replay -> 0/0/0
                st_rep, _, b_rep = _http_request(
                    base_url,
                    "/api/sync-ui",
                    method="POST",
                    json_body={
                        "ov": {
                            f"L:{lid1}": {
                                "applied_at": "2026-11-30",
                                "server_id": srv_id1,
                                "status": "screen",
                                "dirty": True,
                            }
                        }
                    },
                )
                self.assertEqual(st_rep, 200)
                self.assertEqual(
                    json.loads(b_rep.decode("utf-8")),
                    {"ok": True, "created": 0, "updated": 0, "archived": 0},
                )

                # Further forward stage updates ('final' -> 'offer') via L:<lid1>
                for next_stage in ("final", "offer"):
                    st_nx, _, b_nx = _http_request(
                        base_url,
                        "/api/sync-ui",
                        method="POST",
                        json_body={
                            "ov": {
                                f"L:{lid1}": {
                                    "applied_at": "2026-11-30",
                                    "server_id": srv_id1,
                                    "status": next_stage,
                                    "dirty": True,
                                }
                            }
                        },
                    )
                    self.assertEqual(st_nx, 200)
                    self.assertEqual(json.loads(b_nx.decode("utf-8"))["updated"], 1)
                apps1_after = {r["id"]: r for r in job_cli.read_jsonl(apps_p)}
                self.assertEqual(apps1_after[srv_id1]["status"], "offer")
                self.assertEqual(apps1_after[srv_id1]["highest_stage"], "offer")

                # BUG-2 backward-stage protection: stale 'applied' or 'screen' L:<lid2> must NOT revert 'technical'
                st_c2, _, b_c2 = _http_request(
                    base_url,
                    "/api/applications",
                    method="POST",
                    json_body={"listing_id": lid2, "status": "applied"},
                )
                self.assertEqual(st_c2, 201)
                srv_id2 = json.loads(b_c2.decode("utf-8"))["application"]["id"]
                st_u2, _, _ = _http_request(
                    base_url,
                    "/api/applications/update",
                    method="POST",
                    json_body={"id": srv_id2, "status": "technical"},
                )
                self.assertEqual(st_u2, 200)

                for stale_stage in ("applied", "screen"):
                    st_b, _, b_b = _http_request(
                        base_url,
                        "/api/sync-ui",
                        method="POST",
                        json_body={
                            "ov": {
                                f"L:{lid2}": {
                                    "applied_at": "2026-11-30",
                                    "server_id": srv_id2,
                                    "status": stale_stage,
                                    "dirty": True,
                                }
                            }
                        },
                    )
                    self.assertEqual(st_b, 200)
                    self.assertEqual(json.loads(b_b.decode("utf-8"))["updated"], 0)
                    apps2 = {r["id"]: r for r in job_cli.read_jsonl(apps_p)}
                    self.assertEqual(apps2[srv_id2]["status"], "technical")

                # Non-archived 'rejected' via L:<lid2> updates cleanly when srv_id2 not in ov
                st_rej, _, b_rej = _http_request(
                    base_url,
                    "/api/sync-ui",
                    method="POST",
                    json_body={
                        "ov": {
                            f"L:{lid2}": {
                                "applied_at": "2026-11-30",
                                "server_id": srv_id2,
                                "status": "rejected",
                                "dirty": True,
                            }
                        }
                    },
                )
                self.assertEqual(st_rej, 200)
                self.assertEqual(json.loads(b_rej.decode("utf-8"))["updated"], 1)
                apps2_rej = {r["id"]: r for r in job_cli.read_jsonl(apps_p)}
                self.assertEqual(apps2_rej[srv_id2]["status"], "rejected")


if __name__ == "__main__":
    unittest.main()
