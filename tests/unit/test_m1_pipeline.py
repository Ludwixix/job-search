#!/usr/bin/env python3
"""Unit and integration tests for M1 (Data Hygiene, Answer Bank, Guardrails & Build Pipeline)."""
from __future__ import annotations

import base64
import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import guardrail_check, render_resume_pdf  # noqa: E402


def _extract_state(html_text: str) -> dict:
    m = re.search(r"/\*__STATE_START__\*/(.*?)/\*__STATE_END__\*/", html_text, re.S)
    if not m:
        raise AssertionError("Missing /*__STATE_START__*/.../*__STATE_END__*/ markers")
    return json.loads(m.group(1).replace("<\\/", "</"))


def _make_synthetic_pdf(text: str, use_bfrange_array: bool = False) -> bytes:
    """Build a minimal valid PDF with FlateDecode content stream and ToUnicode CMap."""
    # Map each unique character to glyph ID 0001..N
    chars = sorted(set(text))
    char_to_gid = {ch: i + 1 for i, ch in enumerate(chars)}
    hex_tokens = "".join(f"{char_to_gid[ch]:04X}" for ch in text)

    if use_bfrange_array:
        # Put all glyphs in one beginbfrange array entry
        dsts = " ".join(f"<{ord(ch):04X}>" for ch in chars)
        cmap_body = (
            "1 beginbfrange\n"
            f"<0001> <{len(chars):04X}> [{dsts}]\n"
            "endbfrange\n"
        )
    else:
        bfchars = "\n".join(f"<{gid:04X}> <{ord(ch):04X}>" for ch, gid in char_to_gid.items())
        cmap_body = f"{len(chars)} beginbfchar\n{bfchars}\nendbfchar\n"

    cmap_stream = (
        "/CIDInit /ProcSet findresource begin\n"
        "12 dict begin begincmap\n"
        "/CMapType 2 def\n"
        "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        f"{cmap_body}"
        "endcmap\nend\nend\n"
    ).encode("latin-1")
    cmap_comp = zlib.compress(cmap_stream)

    content_stream = f"BT\n/F1 12 Tf\n1 0 0 1 72 720 Tm\n<{hex_tokens}> Tj\nET\n".encode("latin-1")
    content_comp = zlib.compress(content_stream)

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type0 /ToUnicode 6 0 R >>\nendobj\n",
        (
            f"5 0 obj\n<< /Filter /FlateDecode /Length {len(content_comp)} >>\nstream\n".encode("latin-1")
            + content_comp
            + b"\nendstream\nendobj\n"
        ),
        (
            f"6 0 obj\n<< /Filter /FlateDecode /Length {len(cmap_comp)} >>\nstream\n".encode("latin-1")
            + cmap_comp
            + b"\nendstream\nendobj\n"
        ),
    ]
    return b"%PDF-1.4\n" + b"".join(objs) + b"%%EOF\n"


class TestM1Pipeline(unittest.TestCase):
    _ARTIFACTS = (
        ROOT / "app" / "command_center.html",
        ROOT / "app" / "protected" / "index.html",
    )

    @classmethod
    def setUpClass(cls) -> None:
        # The build writes both generated artifacts in place. Snapshot them so a
        # test run never leaves the working tree dirty (timestamp-only churn).
        cls._artifacts_snapshot = {p: p.read_bytes() for p in cls._ARTIFACTS if p.exists()}
        res = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "build_dashboard.py")],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise AssertionError(f"build_dashboard.py failed: {res.stderr}\n{res.stdout}")
        cls.build_result = res
        cls.html = (ROOT / "app" / "command_center.html").read_text(encoding="utf-8")
        cls.state = _extract_state(cls.html)

    @classmethod
    def tearDownClass(cls) -> None:
        for path, blob in getattr(cls, "_artifacts_snapshot", {}).items():
            try:
                if path.read_bytes() != blob:
                    path.write_bytes(blob)
            except OSError:
                pass

    def test_build_and_markers(self) -> None:
        self.assertEqual(self.build_result.returncode, 0)
        for marker in ("/*__STATE_START__*/", "/*__STATE_END__*/", "/*__PDFS__*/"):
            self.assertIn(marker, self.html)
        pdfs_m = re.search(r"/\*__PDFS__\*/(\{.*?\});\s*\n", self.html, re.S)
        self.assertIsNotNone(pdfs_m, "Missing /*__PDFS__*/{...} JS payload")
        pdfs = json.loads(pdfs_m.group(1))
        self.assertEqual(len(pdfs), 13)

    def test_backward_compat_and_answer_bank(self) -> None:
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
            self.assertIn(key, self.state)

        ab = self.state["answer_bank"]
        for subkey in (
            "basics",
            "roles_timeline",
            "certs_held",
            "licences_held",
            "not_held",
            "pay_expectations",
            "star_proofs",
        ):
            self.assertIn(subkey, ab)

        self.assertEqual(ab["basics"]["location"], "Balaclava VIC 3183")
        self.assertEqual(ab["basics"]["experience_years"], "8+ years")
        self.assertEqual(len(ab["roles_timeline"]), 4)
        for role in ab["roles_timeline"]:
            self.assertRegex(role["years"], r"^\d{4}(?:\s*-\s*(?:\d{4}|Present))?$")
        self.assertEqual(ab["certs_held"], ["AZ-900", "AZ-104", "ITIL 4 Foundation", "CSM", "ISO 27001"])
        self.assertEqual(len(ab["licences_held"]), 3)
        self.assertIn("$33.05/hr", ab["pay_expectations"]["casual_floor"])
        self.assertGreaterEqual(len(ab["star_proofs"]), 5)

        ab_serialized = json.dumps(ab, ensure_ascii=False)
        for forbidden in ("RSA", "WWCC", "[CONFIRM]", "over 8 years"):
            self.assertNotIn(forbidden, ab_serialized)
        self.assertNotIn("hospitality", ab_serialized.lower())

        wf = self.state["workflow_cmds"]
        self.assertIn("sync_rebuild_encrypt", wf)
        self.assertIn("redeploy", wf)
        self.assertIn("git_push", wf)
        self.assertIn("origin main", wf["git_push"])

    def test_listings_hygiene_and_enrichment(self) -> None:
        listings = self.state["listings"]
        raw_listings = json.loads((ROOT / "data" / "listings.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(listings), 20)
        self.assertLessEqual(len(listings), len(raw_listings))
        by_id = {l["id"]: l for l in listings}

        # R2 violation fixes - scan Sam's OWN fields only (the description is
        # third-party ad text and may legitimately state knockout criteria
        # like "must hold WWCC", same rule as guardrail_check.py).
        def _own_fields(item: dict) -> str:
            keys = [
                "company", "role", "title", "notes", "pay", "type",
                "location", "apply_url", "apply_label", "channel_type", "gaps",
            ]
            subset = {k: item.get(k) for k in keys}
            return json.dumps(subset, ensure_ascii=False)

        # Invariant for ALL active listings: no forbidden token in own fields.
        for l in listings:
            self.assertNotIn("WWCC", _own_fields(l), f"{l['id']} has WWCC in own fields")

        # Specific historical fixture checks - only run when the listing is
        # still present (data refreshes prune closed/stale listings).
        if "L-pmps-grounds" in by_id:
            self.assertIn("knockout_warning", by_id["L-pmps-grounds"])
        if "L-hkroofing-elwood" in by_id:
            self.assertEqual(by_id["L-hkroofing-elwood"]["type"], "FT")
            self.assertIn("(FT)", by_id["L-hkroofing-elwood"]["pay"])
            self.assertNotIn("casual", by_id["L-hkroofing-elwood"]["gaps"].lower())

        # Enrichment & outreach word limit
        for l in listings:
            self.assertIn(l["channel_type"], ("direct", "warm", "recruiter", "seek_direct", "seek_search"))
            self.assertIn(l["priority_tier"], (1, 2, 3))
            self.assertIsInstance(l["priority_score"], int)
            self.assertIn("pool_warning", l)
            self.assertTrue(l["outreach_target"])
            self.assertTrue(l["outreach_hint"])
            self.assertTrue(l["quick_pitch"])
            ot = l["outreach_text"]
            for f in ("subject", "body", "to_hint", "mailto_hint"):
                self.assertIn(f, ot)
            self.assertLess(len(ot["body"].split()), 120, f"{l['id']} outreach body >= 120 words")

        # Sorting: all Tier 1 before Tier 3, non-increasing priority_score
        scores = [l["priority_score"] for l in listings]
        self.assertEqual(scores, sorted(scores, reverse=True))
        tiers = [l["priority_tier"] for l in listings]
        self.assertEqual(tiers, sorted(tiers))

    def test_archive_filtering_and_followups(self) -> None:
        archive_lines = [l for l in (ROOT / "data" / "archive.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        archive_rows = [json.loads(l) for l in archive_lines]
        # Archive count is data-driven (live refresh adds rows); never hardcode it.
        self.assertGreaterEqual(len(archive_lines), 300)
        self.assertEqual(self.state["archived"], len(archive_lines))
        sample_companies = [r.get("company", "") for r in self.state["archive_sample"]]
        self.assertFalse(any("Entrec" in c or "Hospitality" in c for c in sample_companies))
        # Sample = newest 400 archive rows minus excluded hospitality roles.
        expected_sample = [
            r for r in archive_rows[-400:]
            if not re.search(r"hospitality|entrec|\bbar\b|\bcafe\b|restaurant|kitchen|barista|wait(er|ress)", f"{r.get('company', '')} {r.get('role', '')}", re.I)
        ]
        self.assertEqual(len(self.state["archive_sample"]), len(expected_sample))

        for app in self.state["active"]:
            if app.get("age_days", 0) >= 7 or app.get("status") in ("screen", "technical", "final", "offer"):
                ft = app.get("followup_text")
                self.assertIsNotNone(ft, f"Missing followup_text for {app['id']}")
                self.assertTrue(ft["subject"])
                self.assertTrue(ft["body"])
                self.assertLess(len(ft["body"].split()), 120)

    def test_pdfs_meta_and_page_counts(self) -> None:
        meta = self.state["pdfs_meta"]
        self.assertEqual(len(meta), 13)
        cover_count = 0
        resume_count = 0
        for fname, info in meta.items():
            self.assertEqual(info["filename"], fname)
            self.assertGreater(info["bytes"], 1000)
            self.assertTrue(info["track"])
            if info["kind"] == "cover":
                self.assertEqual(info["pages"], 1, f"{fname} should be 1 page")
                cover_count += 1
            else:
                self.assertEqual(info["kind"], "resume")
                self.assertEqual(info["pages"], 2, f"{fname} should be 2 pages")
                resume_count += 1
        self.assertEqual(cover_count, 5)
        self.assertEqual(resume_count, 8)

        # Verify updated cover letters via ToUnicode CMap extraction
        for cname in (
            "Sam_Ludwig_Cover_Letter_AHPRA_Cloud_Infra.pdf",
            "Sam_Ludwig_Cover_Letter_ServiceStream_Digital_Support.pdf",
            "Sam_Ludwig_Cover_Letter_VicGov_System_Engineer.pdf",
        ):
            txt = guardrail_check.extract_pdf_text((ROOT / "resumes" / "ready_pdfs" / cname).read_bytes())
            # These are static, previously-rendered PDFs; accept either the older
            # 6+ or the current 8+ claim (the source markdown is not re-rendered here).
            self.assertRegex(txt, r"\b(?:6|8)\+ years")
            self.assertNotIn("over 8 years", txt.lower())
        vic_txt = guardrail_check.extract_pdf_text(
            (ROOT / "resumes" / "ready_pdfs" / "Sam_Ludwig_Cover_Letter_VicGov_System_Engineer.pdf").read_bytes()
        )
        self.assertIn("Victoria's 24x7", vic_txt)
        self.assertNotIn("\\|", vic_txt)

    def test_guardrail_check_positive_and_negative(self) -> None:
        # Live repo must pass cleanly
        self.assertEqual(guardrail_check.validate_all(ROOT), [])
        cli = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "guardrail_check.py")],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(cli.returncode, 0, cli.stderr)

        # Isolated temp directory tests for negative & edge cases (never mutates live files)
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            (troot / "app").mkdir()
            (troot / "data").mkdir()
            (troot / "resumes" / "ready_pdfs").mkdir(parents=True)

            clean_state = {
                "listings": [
                    {"id": "L-ok", "company": "Habitat", "role": "Retail", "type": "FT", "pay": "Award", "notes": "non-hospo"},
                    {"id": "L-floor", "company": "Vitura", "role": "Warehouse", "type": "Casual", "pay": "Above Award (>= $33.05/hr)", "notes": ""},
                ],
                "active": [{"id": "A-ok", "company": "1 Hotel Melbourne", "role": "Maintenance"}],
                "archive_sample": [{"company": "1 Hotel Melbourne", "role": "Maintenance"}],
                "answer_bank": {"basics": {"experience_years": "8+ years"}},
            }
            # Base64 string deliberately containing "RSA" as random base64 noise must NOT false-positive
            b64_noise = base64.b64encode(b"RSA_WWCC_CONFIRM").decode()
            clean_html = (
                "<html><script>\n"
                f"const S = /*__STATE_START__*/{json.dumps(clean_state)}/*__STATE_END__*/;\n"
                f"const PDFS = /*__PDFS__*/{json.dumps({'a.pdf': b64_noise})};\n"
                "</script></html>"
            )
            (troot / "app" / "template.html").write_text("<html>/*__STATE_START__*/null/*__STATE_END__*//*__PDFS__*/{}conversation</html>")
            (troot / "app" / "command_center.html").write_text(clean_html)
            (troot / "data" / "listings.json").write_text(json.dumps(clean_state["listings"]))
            (troot / "data" / "applications.jsonl").write_text(json.dumps(clean_state["active"][0]) + "\n")
            (troot / "resumes" / "ready_pdfs" / "clean.pdf").write_bytes(_make_synthetic_pdf("Sam Ludwig 6+ years"))
            self.assertEqual(guardrail_check.validate_all(troot), [])

            # Inject forbidden tokens & violations
            bad_listings = [
                {"id": "L-1", "company": "Bar", "role": "Bartender", "type": "Casual", "pay": "$30.00/hr", "notes": "Need RSA and WWCC [CONFIRM] over 8 years"}
            ]
            (troot / "data" / "listings.json").write_text(json.dumps(bad_listings))
            (troot / "resumes" / "ready_pdfs" / "bad_bfchar.pdf").write_bytes(_make_synthetic_pdf("Has WWCC", use_bfrange_array=False))
            (troot / "resumes" / "ready_pdfs" / "bad_bfrange_arr.pdf").write_bytes(_make_synthetic_pdf("Needs WWCC", use_bfrange_array=True))
            bad_html = clean_html.replace("/*__PDFS__*/", "/*NO_PDF_MARKER*/")
            violations = guardrail_check.validate_all(troot, html_text=bad_html)
            joined = "\n".join(violations)
            for expected in ("RSA", "WWCC", "[CONFIRM]", "over 8 years", "hospitality", "$30.00/hr", "/*__PDFS__*/", "bad_bfchar.pdf", "bad_bfrange_arr.pdf"):
                self.assertIn(expected, joined)

    def test_encryption_roundtrip_sam989(self) -> None:
        # Both artifacts are read from the same setUpClass snapshot: the suite
        # rebuilds them in place from machine-local state (data/bespoke_docs.json
        # is gitignored), so reading one from disk and one from the snapshot can
        # mix two different builds. The invariant is that the encrypted page
        # decrypts to the sibling page it was built with.
        prot = type(self)._artifacts_snapshot[ROOT / "app" / "protected" / "index.html"].decode("utf-8")
        m = re.search(r'const D=\{s:"([^"]+)",i:"([^"]+)",c:"([^"]+)",n:(\d+)\};', prot)
        self.assertIsNotNone(m, "Encrypted payload D not found in app/protected/index.html")
        salt = base64.b64decode(m.group(1))
        iv = base64.b64decode(m.group(2))
        ct = base64.b64decode(m.group(3))
        iters = int(m.group(4))
        self.assertEqual(iters, 600_000)

        key = PBKDF2HMAC(hashes.SHA256(), 32, salt, iters).derive(b"sam989")
        pt = AESGCM(key).decrypt(iv, ct, None)

        # The build stamps the wall clock into "generated", and an earlier test in
        # this module re-runs build_dashboard.py, which legitimately rewrites the
        # page once the UTC date rolls over (CI at 13:14Z is already the next day
        # in AEDT). Compare everything except that one stamp so the roundtrip check
        # does not fail purely because the suite ran on a new day.
        def _strip_clock(doc: bytes) -> bytes:
            return re.sub(rb'"generated": "[^"]*"', b'"generated": "<clock>"', doc)

        # Compare against the page as committed, not the page setUpClass just
        # rebuilt: the build also embeds gitignored local state
        # (data/bespoke_docs.json), so a clean checkout legitimately produces a
        # different page. The invariant under test is "the committed ciphertext
        # decrypts to the committed page", which is what protects the artifact.
        committed_page = type(self)._artifacts_snapshot.get(ROOT / "app" / "command_center.html")
        self.assertIsNotNone(committed_page, "command_center.html missing at test start")
        self.assertEqual(_strip_clock(pt), _strip_clock(committed_page))

        wrong_key = PBKDF2HMAC(hashes.SHA256(), 32, salt, iters).derive(b"wrong-pass")
        with self.assertRaises(InvalidTag):
            AESGCM(wrong_key).decrypt(iv, ct, None)

    def test_render_resume_pdf_chrome_exit2_with_valid_pdf_succeeds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            in_md = troot / "resume.md"
            out_pdf = troot / "out.pdf"
            in_md.write_text("# Sam Ludwig\n6+ years systems engineering.\n", encoding="utf-8")

            def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
                out_pdf.write_bytes(_make_synthetic_pdf("Sam Ludwig 6+ years"))
                return subprocess.CompletedProcess(cmd, 2, "", "Teardown watchdog expired\n")

            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            with (
                mock.patch.object(render_resume_pdf, "_find_chrome", return_value="/fake/chrome"),
                mock.patch.object(render_resume_pdf.subprocess, "run", side_effect=fake_run),
                contextlib.redirect_stdout(stdout_buf),
                contextlib.redirect_stderr(stderr_buf),
            ):
                render_resume_pdf.render_pdf(in_md, out_pdf, keep_confirm=False)

            self.assertTrue(out_pdf.exists())
            self.assertTrue(render_resume_pdf._is_valid_pdf(out_pdf))
            self.assertEqual(stdout_buf.getvalue(), "")
            self.assertIn("Warning: Chrome exited with status 2", stderr_buf.getvalue())
            self.assertIn("Teardown watchdog expired", stderr_buf.getvalue())

    def test_render_resume_pdf_chrome_exit2_with_invalid_or_timeout_fails(self) -> None:
        cases = [
            ("missing", None, False),
            ("empty", b"", False),
            ("bad_header", b"<html>not a pdf</html>%%EOF", False),
            ("missing_eof", b"%PDF-1.4\ntruncated", False),
            ("stale_preexisting", None, True),
        ]
        for label, payload, pre_seed in cases:
            with self.subTest(case=label):
                with tempfile.TemporaryDirectory() as tmp:
                    troot = Path(tmp)
                    in_md = troot / "resume.md"
                    out_pdf = troot / "out.pdf"
                    in_md.write_text("# Sam Ludwig\n6+ years.\n", encoding="utf-8")
                    if pre_seed:
                        out_pdf.write_bytes(_make_synthetic_pdf("stale pdf"))

                    def fake_run(
                        cmd: list[str],
                        _payload: bytes | None = payload,
                        **kwargs: object,
                    ) -> subprocess.CompletedProcess[str]:
                        if _payload is not None:
                            out_pdf.write_bytes(_payload)
                        return subprocess.CompletedProcess(cmd, 2, "", "Chrome failed\n")

                    with (
                        mock.patch.object(render_resume_pdf, "_find_chrome", return_value="/fake/chrome"),
                        mock.patch.object(render_resume_pdf.subprocess, "run", side_effect=fake_run),
                    ):
                        with self.assertRaises(subprocess.CalledProcessError):
                            render_resume_pdf.render_pdf(in_md, out_pdf, keep_confirm=False)
                    self.assertFalse(out_pdf.exists(), f"{label} left invalid/stale output PDF behind")

        with self.subTest(case="timeout"):
            with tempfile.TemporaryDirectory() as tmp:
                troot = Path(tmp)
                in_md = troot / "resume.md"
                out_pdf = troot / "out.pdf"
                in_md.write_text("# Sam Ludwig\n6+ years.\n", encoding="utf-8")

                def fake_timeout(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
                    out_pdf.write_bytes(_make_synthetic_pdf("partial"))
                    raise subprocess.TimeoutExpired(cmd, 120)

                with (
                    mock.patch.object(render_resume_pdf, "_find_chrome", return_value="/fake/chrome"),
                    mock.patch.object(render_resume_pdf.subprocess, "run", side_effect=fake_timeout),
                ):
                    with self.assertRaises(subprocess.TimeoutExpired):
                        render_resume_pdf.render_pdf(in_md, out_pdf, keep_confirm=False)
                self.assertFalse(out_pdf.exists())


if __name__ == "__main__":
    unittest.main()
