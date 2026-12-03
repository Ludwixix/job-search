#!/usr/bin/env python3
"""Black-box acceptance & regression tests for M4 (Dual Sheet + Google Doc Backend Sync & Guardrails)."""
from __future__ import annotations

import io
import json
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))


def _tok_az104() -> str:
    return "AZ-" + "104"


def _tok_rsa() -> str:
    return "R" + "SA"


def _tok_wwcc() -> str:
    return "W" + "WCC"


def _tok_confirm() -> str:
    return "[CON" + "FIRM]"


def _tok_over8() -> str:
    return "over 8" + " years"


def _tok_8plus() -> str:
    return "8+ " + "years"


def _forbidden_res() -> list[tuple[str, re.Pattern[str]]]:
    return [
        ("AZ-104", re.compile(r"\b" + re.escape(_tok_az104()) + r"\b", re.I)),
        ("RSA", re.compile(r"\b" + _tok_rsa() + r"\b")),
        ("WWCC", re.compile(r"\b" + _tok_wwcc() + r"\b", re.I)),
        ("[CONFIRM]", re.compile(re.escape(_tok_confirm()), re.I)),
        ("over 8 years", re.compile(r"\bover\s+" + "8" + r"\s+years\b", re.I)),
        ("8+ years", re.compile(r"\b" + "8" + r"\+\s*years\b", re.I)),
    ]


def _seed_temp_root(troot: Path) -> None:
    """Create a minimal, realistic isolated workspace root."""
    (troot / "app").mkdir(parents=True, exist_ok=True)
    (troot / "data").mkdir(parents=True, exist_ok=True)
    (troot / "memory").mkdir(parents=True, exist_ok=True)
    (troot / "resumes" / "ready_pdfs").mkdir(parents=True, exist_ok=True)
    (troot / "scripts").mkdir(parents=True, exist_ok=True)

    (troot / "app" / "template.html").write_text(
        "<html>/*__STATE_START__*/null/*__STATE_END__*//*__PDFS__*/{}</html>",
        encoding="utf-8",
    )
    sample_state = {
        "today": "2026-12-02",
        "generated": "2026-12-02 09:00 AEDT",
        "active": [
            {
                "id": "app001",
                "listing_id": "L-vicgov-syseng",
                "company": "Dept of Education VIC",
                "role": "Systems Engineer",
                "status": "screen",
                "highest_stage": "screen",
                "channel": "direct",
                "resume_variant": "Sam_Ludwig_Resume_VicGov_System_Engineer.pdf",
                "fit_score": 5,
                "url": "https://careers.vic.gov.au/jobs/1",
                "notes": "Next: Technical interview Thu | Contact: hr@edu.vic.gov.au | 0405 993 245",
                "next_action": "Technical interview Thu",
                "follow_up_due": None,
                "followed_at": "2026-11-28",
                "created_at": "2026-11-20",
                "updated_at": "2026-11-29T10:00:00+11:00",
                "last_activity": "2026-11-29",
                "age_days": 12,
                "history": [{"status": "applied", "at": "2026-11-20", "note": "Applied"}],
            },
            {
                "id": "app002",
                "listing_id": "L-acme-ops",
                "company": "Acme Ops",
                "role": "IT Support Specialist",
                "status": "applied",
                "highest_stage": "applied",
                "channel": "recruiter",
                "resume_variant": "base",
                "fit_score": 4,
                "url": "https://example.com/jobs/2",
                "notes": "Contact: recruiter@acme.example",
                "next_action": "Follow up (applied 10d ago, no reply)",
                "follow_up_due": "2026-11-29",
                "followed_at": "",
                "created_at": "2026-11-22",
                "updated_at": "2026-11-22T09:00:00+11:00",
                "last_activity": "2026-11-22",
                "age_days": 10,
                "history": [{"status": "applied", "at": "2026-11-22", "note": "Applied"}],
            },
        ],
        "listings": [
            {
                "id": "L-direct-1",
                "track": "A",
                "near": True,
                "company": "Bayside City Council",
                "role": "Systems Administrator",
                "pay": "$105,000 + super",
                "type": "FT",
                "location": "Sandringham VIC",
                "channel_type": "direct",
                "priority_tier": 1,
                "priority_score": 1195,
                "fit": 5,
                "apply_url": "https://bayside.vic.gov.au/careers/1",
                "resume_pdf": "Sam_Ludwig_Resume_VicGov_System_Engineer.pdf",
                "cover_letter_pdf": "Sam_Ludwig_Cover_Letter_VicGov_System_Engineer.pdf",
                "posted": "2026-12-01",
                "closes": "2026-12-15",
                "first_seen": "2026-12-01",
                "last_verified": "2026-12-02",
                "notes": "Balaclava VIC 3183 commute <= 15 km",
                "gaps": "None",
                "knockout_warning": "",
            },
            {
                "id": "L-seek-2",
                "track": "B",
                "near": True,
                "company": "Vitura Logistics",
                "role": "Field Tech",
                "pay": "$36.00/hr Casual",
                "type": "Casual",
                "location": "Port Melbourne VIC",
                "channel_type": "seek_direct",
                "priority_tier": 2,
                "priority_score": 660,
                "fit": 4,
                "apply_url": "https://seek.com.au/job/999",
                "resume_pdf": "Sam_Ludwig_Resume_Field_Tech.pdf",
                "cover_letter_pdf": "",
                "posted": "2026-11-29",
                "closes": "",
                "first_seen": "2026-11-29",
                "last_verified": "2026-12-02",
                "notes": "Above casual floor >= $33.05/hr",
                "gaps": "None",
                "knockout_warning": "",
            },
        ],
        "metrics": {
            "overall": {"n": 12, "screens": 3, "rate": 25.0},
            "channels": {
                "direct": {"n": 6, "screens": 2, "rate": 33.3},
                "seek": {"n": 6, "screens": 1, "rate": 16.7},
            },
            "reasons": {"rejected": 5, "stale (no response in 30d)": 5},
        },
        "archived": 2,
        "archive_sample": [],
        "last_run": {
            "date": "2026-12-02",
            "gmail": {"new": ["Acme Ops"], "updated": ["Dept of Education VIC"], "closed": [], "rejected": []},
        },
        "answer_bank": {"basics": {"experience_years": "6+ years"}},
    }
    (troot / "app" / "command_center.html").write_text(
        "<html><script>\n"
        f"const S = /*__STATE_START__*/{json.dumps(sample_state)}/*__STATE_END__*/;\n"
        "const PDFS = /*__PDFS__*/{};\n"
        "</script></html>",
        encoding="utf-8",
    )
    (troot / "data" / "listings.json").write_text(json.dumps(sample_state["listings"], indent=2), encoding="utf-8")
    (troot / "data" / "applications.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in sample_state["active"]),
        encoding="utf-8",
    )
    archive_rows = [
        {
            "id": "arch001",
            "listing_id": "",
            "company": "Old Infrastructure Ltd",
            "role": "Cloud Admin",
            "status": "rejected",
            "highest_stage": "applied",
            "channel": "seek",
            "created_at": "2026-10-01",
            "updated_at": "2026-10-20T10:00:00+11:00",
            "archived_on": "2026-10-20",
            "archive_reason": "rejected",
        },
        {
            "id": "arch_hosp",
            "listing_id": "",
            "company": "Entrecote Hospitality Venue",
            "role": "Barista",
            "status": "rejected",
            "highest_stage": "applied",
            "channel": "seek",
            "created_at": "2026-10-01",
            "updated_at": "2026-10-20T10:00:00+11:00",
            "archived_on": "2026-10-20",
            "archive_reason": "rejected",
        },
    ]
    (troot / "data" / "archive.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in archive_rows),
        encoding="utf-8",
    )
    (troot / "data" / "last_run.json").write_text(json.dumps(sample_state["last_run"]), encoding="utf-8")


def _build_custom_edge_xlsx() -> bytes:
    """Build a synthetic .xlsx exercising sparse refs, rich-text <r><t>, inlineStr, and serial dates."""
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    r_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        '<Override PartName="/xl/worksheets/sheet10.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet20.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet30.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet40.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    workbook_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<workbook xmlns="{ns}" xmlns:r="{r_ns}">'
        '<sheets>'
        '<sheet name="Pipeline" sheetId="1" r:id="rIdPipe"/>'
        '<sheet name="Archive" sheetId="2" r:id="rIdArch"/>'
        '<sheet name="Listings" sheetId="3" r:id="rIdList"/>'
        '<sheet name="Summary" sheetId="4" r:id="rIdSum"/>'
        '</sheets>'
        '</workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rIdPipe" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet10.xml"/>'
        '<Relationship Id="rIdArch" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="/xl/worksheets/sheet20.xml"/>'
        '<Relationship Id="rIdList" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet30.xml"/>'
        '<Relationship Id="rIdSum" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet40.xml"/>'
        '<Relationship Id="rIdSS" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
        '</Relationships>'
    )
    # Index 0: plain <t>; Index 1: rich-text <r><t>; Index 2: plain header "id" ...
    shared_strings = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<sst xmlns="{ns}" count="2" uniqueCount="2">'
        '<si><t>edge-001</t></si>'
        '<si><r><t>Rich </t></r><r><rPr><b/></rPr><t>Company</t></r></si>'
        '</sst>'
    )

    pipeline_cols = [
        "id", "listing_id", "company", "role", "status", "highest_stage", "channel",
        "resume_variant", "fit_score", "url", "notes", "next_action", "follow_up_due",
        "followed_at", "created_at", "updated_at", "last_activity", "close_reason",
        "closed_on", "archived",
    ]

    def col_letter(idx: int) -> str:
        s = ""
        n = idx + 1
        while n > 0:
            n, r = divmod(n - 1, 26)
            s = chr(65 + r) + s
        return s

    hdr_cells = "".join(
        f'<c r="{col_letter(i)}1" t="inlineStr"><is><t>{c}</t></is></c>'
        for i, c in enumerate(pipeline_cols)
    )
    # Row 2 deliberately sparse:
    # A2 = sharedString[0] ("edge-001")
    # B2 omitted! (listing_id empty)
    # C2 = sharedString[1] ("Rich Company" via rich-text <r><t>)
    # D2 = inlineStr ("Platform Engineer")
    # E2 = inlineStr ("screen")
    # O2 = numeric Excel serial date 46358 -> 2026-12-02 (1899-12-30 + 46358 days)
    # T2 = boolean 0 (archived=False)
    pipe_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<worksheet xmlns="{ns}"><sheetData>'
        f'<row r="1">{hdr_cells}</row>'
        '<row r="2">'
        '<c r="A2" t="s"><v>0</v></c>'
        '<c r="C2" t="s"><v>1</v></c>'
        '<c r="D2" t="inlineStr"><is><t>Platform Engineer</t></is></c>'
        '<c r="E2" t="inlineStr"><is><t>screen</t></is></c>'
        '<c r="O2"><v>46358</v></c>'
        '<c r="T2" t="b"><v>0</v></c>'
        '</row>'
        '</sheetData></worksheet>'
    )

    arch_cols = pipeline_cols + ["archived_on", "archive_reason"]
    arch_hdr = "".join(
        f'<c r="{col_letter(i)}1" t="inlineStr"><is><t>{c}</t></is></c>'
        for i, c in enumerate(arch_cols)
    )
    arch_xml = f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{ns}"><sheetData><row r="1">{arch_hdr}</row></sheetData></worksheet>'

    list_cols = [
        "id", "track", "near", "company", "role", "pay", "type", "location",
        "channel_type", "priority_tier", "priority_score", "fit", "apply_url",
        "resume_pdf", "cover_letter_pdf", "posted", "closes", "first_seen",
        "last_verified", "notes", "gaps", "knockout_warning",
    ]
    list_hdr = "".join(
        f'<c r="{col_letter(i)}1" t="inlineStr"><is><t>{c}</t></is></c>'
        for i, c in enumerate(list_cols)
    )
    list_xml = f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{ns}"><sheetData><row r="1">{list_hdr}</row></sheetData></worksheet>'

    sum_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{ns}"><sheetData>'
        '<row r="1"><c r="A1" t="inlineStr"><is><t>key</t></is></c><c r="B1" t="inlineStr"><is><t>value</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>active_count</t></is></c><c r="B2" t="inlineStr"><is><t>1</t></is></c></row>'
        '</sheetData></worksheet>'
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/sharedStrings.xml", shared_strings)
        zf.writestr("xl/worksheets/sheet10.xml", pipe_xml)
        zf.writestr("xl/worksheets/sheet20.xml", arch_xml)
        zf.writestr("xl/worksheets/sheet30.xml", list_xml)
        zf.writestr("xl/worksheets/sheet40.xml", sum_xml)
    return buf.getvalue()


class TestM4BackendSync(unittest.TestCase):
    def test_workbook_roundtrip_tabs_headers_and_sanitization(self) -> None:
        from scripts import backend_sync

        active = [
            {
                "id": "00123",
                "listing_id": "L-vicgov-syseng",
                "company": "Dept of Education VIC",
                "role": "Systems Engineer",
                "status": "screen",
                "highest_stage": "screen",
                "channel": "direct",
                "resume_variant": "Sam_Ludwig_Resume_VicGov_System_Engineer.pdf",
                "fit_score": 5,
                "url": "https://careers.vic.gov.au/1",
                "notes": "Call 0405993245\x00\x07\x0b\x1f | Next: Prep",
                "next_action": "Prep interview",
                "follow_up_due": "2026-12-09",
                "followed_at": "2026-12-02",
                "created_at": "2026-11-25",
                "updated_at": "2026-12-02T09:30:00+11:00",
                "last_activity": "2026-12-02",
                "close_reason": "",
                "closed_on": "",
                "archived": False,
            }
        ]
        archive = [
            {
                "id": "arch001",
                "listing_id": "L-old",
                "company": "Old Co",
                "role": "Support",
                "status": "rejected",
                "highest_stage": "applied",
                "channel": "seek",
                "resume_variant": "base",
                "fit_score": 3,
                "url": "",
                "notes": "0405 993 245",
                "next_action": "",
                "follow_up_due": "",
                "followed_at": "",
                "created_at": "2026-10-01",
                "updated_at": "2026-10-20",
                "last_activity": "2026-10-20",
                "close_reason": "",
                "closed_on": "",
                "archived": True,
                "archived_on": "2026-10-20",
                "archive_reason": "rejected",
            }
        ]
        listings = [
            {
                "id": "L-vicgov-syseng",
                "track": "A",
                "near": True,
                "company": "Dept of Education VIC",
                "role": "Systems Engineer",
                "pay": "$110k",
                "type": "FT",
                "location": "Melbourne CBD",
                "channel_type": "direct",
                "priority_tier": 1,
                "priority_score": 1190,
                "fit": 5,
                "apply_url": "https://careers.vic.gov.au/1",
                "resume_pdf": "Sam_Ludwig_Resume_VicGov_System_Engineer.pdf",
                "cover_letter_pdf": "Sam_Ludwig_Cover_Letter_VicGov_System_Engineer.pdf",
                "posted": "2026-11-20",
                "closes": "2026-12-20",
                "first_seen": "2026-11-20",
                "last_verified": "2026-12-02",
                "notes": "Direct portal",
                "gaps": "None",
                "knockout_warning": "",
            }
        ]
        summary = {"today": "2026-12-02", "active_count": 1, "archived_count": 1, "listings_count": 1}
        cfg = {"sheet_id": "sheet123", "doc_id": "doc123", "drive_html_id": "1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7"}

        xlsx_bytes = backend_sync.build_workbook_bytes(active, archive, listings, summary, cfg)
        self.assertIsInstance(xlsx_bytes, bytes)
        self.assertGreater(len(xlsx_bytes), 500)

        with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            sheet_names = [el.attrib.get("name") for el in wb_root.iter() if el.tag.endswith("}sheet")]
            self.assertEqual(sheet_names, ["Pipeline", "Archive", "Listings", "Summary", "Analytics", "Prepared_Packages"])
            # Ensure every XML inside the workbook parses cleanly (control chars stripped)
            for name in zf.namelist():
                if name.endswith(".xml") or name.endswith(".rels"):
                    ET.fromstring(zf.read(name))

        parsed = backend_sync.parse_workbook_bytes(xlsx_bytes)
        self.assertEqual(set(parsed.keys()), {"Pipeline", "Archive", "Listings", "Summary", "Analytics", "Prepared_Packages"})
        self.assertEqual(len(parsed["Pipeline"]), 1)
        self.assertEqual(len(parsed["Archive"]), 1)
        self.assertEqual(len(parsed["Listings"]), 1)
        self.assertGreaterEqual(len(parsed["Summary"]), 4)

        p_row = parsed["Pipeline"][0]
        self.assertEqual(
            list(p_row.keys()),
            [
                "id", "listing_id", "company", "role", "status", "highest_stage", "channel",
                "resume_variant", "fit_score", "url", "notes", "next_action", "follow_up_due",
                "followed_at", "created_at", "updated_at", "last_activity", "close_reason",
                "closed_on", "archived",
            ],
        )
        self.assertEqual(p_row["id"], "00123")
        self.assertEqual(p_row["listing_id"], "L-vicgov-syseng")
        self.assertEqual(p_row["created_at"], "2026-11-25")
        self.assertEqual(p_row["follow_up_due"], "2026-12-09")
        self.assertIn("0405993245", str(p_row["notes"]))
        self.assertNotIn("\x00", str(p_row["notes"]))
        self.assertNotIn("\x07", str(p_row["notes"]))
        self.assertFalse(p_row["archived"])

        a_row = parsed["Archive"][0]
        self.assertEqual(len(a_row.keys()), 22)
        self.assertIn("archived_on", a_row)
        self.assertIn("archive_reason", a_row)
        self.assertEqual(a_row["archived_on"], "2026-10-20")
        self.assertTrue(a_row["archived"])

        l_row = parsed["Listings"][0]
        self.assertEqual(len(l_row.keys()), 22)
        self.assertEqual(l_row["id"], "L-vicgov-syseng")

        s_keys = {r["key"]: r["value"] for r in parsed["Summary"]}
        self.assertEqual(s_keys.get("today"), "2026-12-02")

    def test_parse_workbook_sparse_richtext_inlinestr_and_serial_dates(self) -> None:
        from scripts import backend_sync

        raw_xlsx = _build_custom_edge_xlsx()
        parsed = backend_sync.parse_workbook_bytes(raw_xlsx)
        self.assertEqual(len(parsed["Pipeline"]), 1)
        row = parsed["Pipeline"][0]
        self.assertEqual(row["id"], "edge-001")
        self.assertEqual(row.get("listing_id", ""), "")
        self.assertEqual(row["company"], "Rich Company")
        self.assertEqual(row["role"], "Platform Engineer")
        self.assertEqual(row["status"], "screen")
        # Excel serial 46358 -> 2026-12-02
        self.assertEqual(row["created_at"], "2026-12-02")
        self.assertFalse(bool(row.get("archived")))

    def test_merge_remote_applications_precedence_tombstones_and_history(self) -> None:
        from scripts import backend_sync

        local_active = [
            {
                "id": "a1",
                "listing_id": "L-1",
                "company": "Alpha Cloud",
                "role": "SysEng",
                "status": "technical",
                "highest_stage": "technical",
                "notes": "Next: Panel interview | Contact: a@alpha.example",
                "updated_at": "2026-11-28T10:00:00+11:00",
                "created_at": "2026-11-15",
                "history": [{"status": "applied", "at": "2026-11-15", "note": "Init"}],
            },
            {
                "id": "L:L-2",
                "listing_id": "L-2",
                "company": "Beta Infra",
                "role": "Support Lead",
                "status": "applied",
                "highest_stage": "applied",
                "notes": "Applied via portal",
                "updated_at": "2026-11-20T10:00:00+11:00",
                "created_at": "2026-11-20",
                "history": [{"status": "applied", "at": "2026-11-20", "note": "Local"}],
            },
            {
                "id": "a_to_arch",
                "listing_id": "L-3",
                "company": "Gamma Tech",
                "role": "Admin",
                "status": "applied",
                "highest_stage": "applied",
                "notes": "",
                "updated_at": "2026-11-20T10:00:00+11:00",
                "created_at": "2026-11-20",
                "history": [{"status": "applied", "at": "2026-11-20", "note": "Local"}],
            },
            {
                "id": "a_pair_match",
                "listing_id": "",
                "company": "Delta Systems",
                "role": "Cloud Engineer",
                "status": "applied",
                "highest_stage": "applied",
                "notes": "Local note",
                "updated_at": "2026-11-25T10:00:00+11:00",
                "created_at": "2026-11-25",
                "history": [],
            },
        ]
        local_archive = [
            {
                "id": "arch_tomb",
                "listing_id": "L-tomb",
                "company": "Tombstone Corp",
                "role": "Helpdesk",
                "status": "rejected",
                "highest_stage": "applied",
                "notes": "Rejected locally",
                "updated_at": "2026-11-28T10:00:00+11:00",
                "archived_on": "2026-11-28",
                "archive_reason": "rejected",
                "created_at": "2026-11-01",
                "history": [{"status": "rejected", "at": "2026-11-28", "note": "Rejected"}],
            },
            {
                "id": "arch_reopen",
                "listing_id": "L-reopen",
                "company": "Reopen Corp",
                "role": "SRE",
                "status": "rejected",
                "highest_stage": "applied",
                "notes": "Old rejection",
                "updated_at": "2026-11-20T10:00:00+11:00",
                "archived_on": "2026-11-20",
                "archive_reason": "rejected",
                "created_at": "2026-11-01",
                "history": [{"status": "rejected", "at": "2026-11-20", "note": "Closed"}],
            },
        ]

        remote_pipeline = [
            # Newer remote note + lower remote status -> must NOT downgrade highest_stage, must preserve Next/Contact & append note
            {
                "id": "a1",
                "listing_id": "L-1",
                "company": "Alpha Cloud",
                "role": "SysEng",
                "status": "applied",
                "highest_stage": "applied",
                "notes": "Confirmed panel time 2pm",
                "updated_at": "2026-12-01T10:00:00+11:00",
                "archived": False,
            },
            # Matched by listing_id despite different id -> advances to screen
            {
                "id": "gas_uuid_999",
                "listing_id": "L-2",
                "company": "Beta Infra",
                "role": "Support Lead",
                "status": "screen",
                "highest_stage": "screen",
                "notes": "Recruiter booked phone screen",
                "updated_at": "2026-12-01T12:00:00+11:00",
                "archived": False,
            },
            # Matched by normalized (company, role) -> merges without duplicate
            {
                "id": "gas_pair_777",
                "listing_id": "",
                "company": "  delta   systems  ",
                "role": "  cloud  engineer ",
                "status": "screen",
                "highest_stage": "screen",
                "notes": "Remote interview invite",
                "updated_at": "2026-12-01T15:00:00+11:00",
                "archived": False,
            },
            # Stale remote row for locally archived tomb -> MUST NOT resurrect
            {
                "id": "arch_tomb",
                "listing_id": "L-tomb",
                "company": "Tombstone Corp",
                "role": "Helpdesk",
                "status": "applied",
                "highest_stage": "applied",
                "notes": "Stale sheet row",
                "updated_at": "2026-11-25T10:00:00+11:00",
                "archived": False,
            },
            # Strictly newer explicit active transition for locally archived row -> restores to active
            {
                "id": "arch_reopen",
                "listing_id": "L-reopen",
                "company": "Reopen Corp",
                "role": "SRE",
                "status": "screen",
                "highest_stage": "screen",
                "notes": "Recruiter reopened req",
                "updated_at": "2026-12-02T08:00:00+11:00",
                "archived": False,
            },
            # Brand-new remote-created row -> gets initialized history + age_days
            {
                "id": "gas_new_1",
                "listing_id": "",
                "company": "Remote Only Co",
                "role": "Platform Specialist",
                "status": "applied",
                "highest_stage": "applied",
                "channel": "direct",
                "notes": "Created in GAS",
                "created_at": "2026-12-01",
                "updated_at": "2026-12-01T09:00:00+11:00",
                "archived": False,
            },
        ]
        remote_archive = [
            {
                "id": "a_to_arch",
                "listing_id": "L-3",
                "company": "Gamma Tech",
                "role": "Admin",
                "status": "rejected",
                "highest_stage": "applied",
                "notes": "Position filled",
                "updated_at": "2026-12-01T11:00:00+11:00",
                "archived_on": "2026-12-01",
                "archive_reason": "rejected",
                "archived": True,
            }
        ]

        merged_active, merged_archive, stats = backend_sync.merge_remote_applications(
            local_active, local_archive, remote_pipeline, remote_archive
        )
        act_by_id = {r["id"]: r for r in merged_active}
        arch_by_id = {r["id"]: r for r in merged_archive}

        # No resurrection of stale tombstone
        self.assertNotIn("arch_tomb", act_by_id)
        self.assertIn("arch_tomb", arch_by_id)

        # Strictly newer explicit reopen moves back to active
        self.assertIn("arch_reopen", act_by_id)
        self.assertNotIn("arch_reopen", arch_by_id)
        self.assertEqual(act_by_id["arch_reopen"]["highest_stage"], "screen")
        self.assertGreaterEqual(len(act_by_id["arch_reopen"].get("history", [])), 2)

        # Remote archive moves local active -> archive
        self.assertNotIn("a_to_arch", act_by_id)
        self.assertIn("a_to_arch", arch_by_id)

        # Monotonic highest_stage + non-destructive note merge + preserved history
        a1 = act_by_id["a1"]
        self.assertEqual(a1["highest_stage"], "technical")
        self.assertIn("Next: Panel interview", a1["notes"])
        self.assertIn("Confirmed panel time 2pm", a1["notes"])
        self.assertGreaterEqual(len(a1["history"]), 1)

        # listing_id match updated without duplication
        l2_matches = [r for r in merged_active if r.get("listing_id") == "L-2"]
        self.assertEqual(len(l2_matches), 1)
        self.assertEqual(l2_matches[0]["status"], "screen")
        self.assertGreaterEqual(len(l2_matches[0]["history"]), 2)

        # (company, role) normalized match updated without duplication
        delta_matches = [r for r in merged_active if "delta" in r.get("company", "").lower()]
        self.assertEqual(len(delta_matches), 1)
        self.assertEqual(delta_matches[0]["status"], "screen")

        # Remote-created row initialized with history + age_days
        self.assertIn("gas_new_1", act_by_id)
        new_row = act_by_id["gas_new_1"]
        self.assertIsInstance(new_row.get("history"), list)
        self.assertGreaterEqual(len(new_row["history"]), 1)
        self.assertIsInstance(new_row.get("age_days"), int)
        self.assertIsInstance(stats, dict)

    def test_render_pipeline_doc_html_sections_and_r3_safety(self) -> None:
        from scripts import backend_sync

        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            _seed_temp_root(troot)
            state = json.loads(
                re.search(
                    r"/\*__STATE_START__\*/(.*?)/\*__STATE_END__\*/",
                    (troot / "app" / "command_center.html").read_text(encoding="utf-8"),
                    re.S,
                ).group(1)
            )
            state["archive"] = [
                json.loads(ln)
                for ln in (troot / "data" / "archive.jsonl").read_text(encoding="utf-8").splitlines()
                if ln.strip()
            ]
            cfg = {
                "sheet_id": "sheet-xyz",
                "doc_id": "doc-xyz",
                "drive_html_id": "1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7",
                "last_backend_sync": "2026-12-02T09:00:00+11:00",
            }
            doc_html = backend_sync.render_pipeline_doc_html(state, cfg)
            plain_text = re.sub(r"<[^>]+>", " ", doc_html)

            # 1. Header
            self.assertIn("Sam Ludwig", plain_text)
            self.assertIn("Balaclava VIC 3183", plain_text)
            self.assertIn("$33.05/hr", plain_text)
            self.assertIn("sheet-xyz", plain_text)
            self.assertIn("1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7", plain_text)

            # 2. Pipeline Summary & Metrics
            self.assertIn("25.0%", plain_text)
            self.assertIn("screen", plain_text.lower())

            # 3. Immediate Action Leads & Interviews
            self.assertIn("Dept of Education VIC", plain_text)
            self.assertIn("Technical interview Thu", plain_text)

            # 4. Follow-ups Due
            self.assertIn("Acme Ops", plain_text)
            self.assertIn("recruiter@acme.example", plain_text)

            # 5. Active Applications + 6. Priority Apply Queue
            self.assertIn("Bayside City Council", plain_text)
            self.assertIn("Sam_Ludwig_Resume_VicGov_System_Engineer.pdf", plain_text)
            self.assertIn("Vitura Logistics", plain_text)

            # 7. Archive Summary (hospitality excluded!)
            self.assertIn("Old Infrastructure Ltd", plain_text)
            self.assertNotIn("Entrecote", plain_text)
            self.assertNotIn("Barista", plain_text)
            self.assertNotIn("hospitality", plain_text.lower())

            # Zero forbidden R3 tokens
            for label, pat in _forbidden_res():
                self.assertIsNone(pat.search(plain_text), f"Forbidden token {label} in Doc HTML")

    def test_sync_backend_duplicate_safe_discovery_rename_update_perms_and_gas_http(self) -> None:
        from scripts import backend_sync

        # Start a local mock GAS HTTP endpoint
        gas_requests: list[str] = []

        class GasHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                gas_requests.append(self.path)
                qs = parse_qs(urlparse(self.path).query)
                action = (qs.get("action") or ["data"])[0]
                if action == "health":
                    body = {"ok": True, "mode": "gas", "sheet_id": "s1", "doc_id": "d1"}
                else:
                    body = {
                        "ok": True,
                        "active": [
                            {
                                "id": "gas-added-1",
                                "listing_id": "",
                                "company": "GAS WebApp Co",
                                "role": "Cloud Support",
                                "status": "applied",
                                "highest_stage": "applied",
                                "channel": "direct",
                                "notes": "Synced from GAS",
                                "created_at": "2026-12-02",
                                "updated_at": "2026-12-02T11:00:00+11:00",
                            }
                        ],
                    }
                raw = json.dumps(body).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), GasHandler)
        gas_url = f"http://127.0.0.1:{httpd.server_address[1]}/exec"
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()

        try:
            # Verify sync_with_gas_webapp directly
            gas_data = backend_sync.sync_with_gas_webapp(gas_url, action="data")
            self.assertTrue(gas_data.get("ok"))
            self.assertEqual(gas_data["active"][0]["company"], "GAS WebApp Co")

            with tempfile.TemporaryDirectory() as tmp:
                troot = Path(tmp)
                _seed_temp_root(troot)
                backend_sync.save_gas_config(
                    troot,
                    {
                        "gas_url": gas_url,
                        "sheet_id": "",
                        "sheet_url": "",
                        "doc_id": "",
                        "doc_url": "",
                        "drive_html_id": "1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7",
                        "drive_folder_id": "1i6ecYyyhWOa6JfLycO-_-eINUNUPrgK3",
                        "sheet_title": "Sam_Job_Pipeline_Backend",
                        "doc_title": "Sam_Job_Pipeline_Doc",
                        "last_backend_sync": "",
                    },
                )

                # Case A: Initial create when search returns empty -> upload + rename without extension
                gdrive_calls: list[list[str]] = []
                perm_mode = {"widen": False}

                def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
                    gdrive_calls.append(list(cmd))
                    if cmd[:3] == ["gdrive", "readonly", "search"]:
                        return subprocess.CompletedProcess(cmd, 0, "[]", "")
                    if cmd[:3] == ["gdrive", "mutate", "upload"]:
                        mt = cmd[cmd.index("--mime-type") + 1] if "--mime-type" in cmd else ""
                        if "spreadsheet" in mt:
                            return subprocess.CompletedProcess(
                                cmd, 0, json.dumps({"id": "sheet_new_01", "name": "Sam_Job_Pipeline_Backend.xlsx"}), ""
                            )
                        return subprocess.CompletedProcess(
                            cmd, 0, json.dumps({"id": "doc_new_01", "name": "Sam_Job_Pipeline_Doc.html"}), ""
                        )
                    if cmd[:3] == ["gdrive", "mutate", "rename"]:
                        return subprocess.CompletedProcess(cmd, 0, "{}", "")
                    if cmd[:3] == ["gdrive", "mutate", "update"]:
                        return subprocess.CompletedProcess(cmd, 0, json.dumps({"id": cmd[3]}), "")
                    if cmd[:3] == ["gdrive", "readonly", "info"]:
                        fid = cmd[3]
                        mt = (
                            "application/vnd.google-apps.spreadsheet"
                            if "sheet" in fid
                            else "application/vnd.google-apps.document"
                            if "doc" in fid
                            else "text/html"
                        )
                        return subprocess.CompletedProcess(cmd, 0, json.dumps({"id": fid, "mimeType": mt}), "")
                    if cmd[:3] == ["gdrive", "readonly", "permissions"]:
                        if perm_mode["widen"]:
                            perms = [
                                {"type": "user", "role": "owner", "emailAddress": "sam.ludwig@gmail.com"},
                                {"type": "anyone", "role": "reader"},
                            ]
                        else:
                            perms = [{"type": "user", "role": "owner", "emailAddress": "sam.ludwig@gmail.com"}]
                        return subprocess.CompletedProcess(cmd, 0, json.dumps(perms), "")
                    return subprocess.CompletedProcess(cmd, 0, "{}", "")

                with (
                    mock.patch("shutil.which", return_value="/fake/gdrive"),
                    mock.patch.object(backend_sync.subprocess, "run", side_effect=fake_run),
                ):
                    res1 = backend_sync.sync_backend(troot, pull_remote=True, push_drive=True, push_html=True)

                self.assertTrue(res1["ok"], res1)
                self.assertTrue(res1["permissions_ok"])
                self.assertEqual(res1["sheet_id"], "sheet_new_01")
                self.assertEqual(res1["doc_id"], "doc_new_01")
                # Rename stripped extensions
                renames = [c for c in gdrive_calls if c[:3] == ["gdrive", "mutate", "rename"]]
                self.assertIn(["gdrive", "mutate", "rename", "sheet_new_01", "Sam_Job_Pipeline_Backend"], renames)
                self.assertIn(["gdrive", "mutate", "rename", "doc_new_01", "Sam_Job_Pipeline_Doc"], renames)
                # HTML updated in-place
                html_updates = [
                    c for c in gdrive_calls if c[:4] == ["gdrive", "mutate", "update", "1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7"]
                ]
                self.assertEqual(len(html_updates), 1)

                # Atomic gas_config.json saved
                saved_cfg = backend_sync.load_gas_config(troot)
                self.assertEqual(saved_cfg["sheet_id"], "sheet_new_01")
                self.assertEqual(saved_cfg["doc_id"], "doc_new_01")
                self.assertIn("sheet_new_01", saved_cfg["sheet_url"])
                self.assertIn("doc_new_01", saved_cfg["doc_url"])
                self.assertTrue(saved_cfg["last_backend_sync"])

                # GAS WebApp row merged into local applications.jsonl
                local_apps = [
                    json.loads(ln)
                    for ln in (troot / "data" / "applications.jsonl").read_text(encoding="utf-8").splitlines()
                    if ln.strip()
                ]
                self.assertTrue(any(a["company"] == "GAS WebApp Co" for a in local_apps))

                # Case B: Duplicate-safe search filtering (empty IDs, noisy search hits)
                gdrive_calls.clear()
                saved_cfg["sheet_id"] = ""
                saved_cfg["doc_id"] = ""
                backend_sync.save_gas_config(troot, saved_cfg)

                def fake_run_search(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
                    gdrive_calls.append(list(cmd))
                    if cmd[:3] == ["gdrive", "readonly", "search"]:
                        title = cmd[cmd.index("--name-exact") + 1]
                        if title == "Sam_Job_Pipeline_Backend":
                            hits = [
                                {
                                    "id": "trashed_sheet",
                                    "name": title,
                                    "trashed": True,
                                    "mimeType": "application/vnd.google-apps.spreadsheet",
                                    "parents": ["1i6ecYyyhWOa6JfLycO-_-eINUNUPrgK3"],
                                },
                                {
                                    "id": "wrong_mime",
                                    "name": title,
                                    "trashed": False,
                                    "mimeType": "text/html",
                                    "parents": ["1i6ecYyyhWOa6JfLycO-_-eINUNUPrgK3"],
                                },
                                {
                                    "id": "wrong_parent",
                                    "name": title,
                                    "trashed": False,
                                    "mimeType": "application/vnd.google-apps.spreadsheet",
                                    "parents": ["other_folder"],
                                },
                                {
                                    "id": "sheet_valid_99",
                                    "name": title,
                                    "trashed": False,
                                    "mimeType": "application/vnd.google-apps.spreadsheet",
                                    "parents": ["1i6ecYyyhWOa6JfLycO-_-eINUNUPrgK3"],
                                    "modifiedTime": "2026-12-02T08:00:00Z",
                                },
                            ]
                            return subprocess.CompletedProcess(cmd, 0, json.dumps(hits), "")
                        hits = [
                            {
                                "id": "doc_valid_99",
                                "name": title,
                                "trashed": False,
                                "mimeType": "application/vnd.google-apps.document",
                                "parents": ["1i6ecYyyhWOa6JfLycO-_-eINUNUPrgK3"],
                                "modifiedTime": "2026-12-02T08:00:00Z",
                            }
                        ]
                        return subprocess.CompletedProcess(cmd, 0, json.dumps(hits), "")
                    if cmd[:3] == ["gdrive", "readonly", "export"]:
                        out_path = Path(cmd[4])
                        out_path.write_bytes(
                            backend_sync.build_workbook_bytes([], [], [], {"today": "2026-12-02"}, {})
                        )
                        return subprocess.CompletedProcess(cmd, 0, "", "")
                    return fake_run(cmd, **kwargs)

                with (
                    mock.patch("shutil.which", return_value="/fake/gdrive"),
                    mock.patch.object(backend_sync.subprocess, "run", side_effect=fake_run_search),
                ):
                    res2 = backend_sync.sync_backend(troot, pull_remote=True, push_drive=True, push_html=True)

                self.assertTrue(res2["ok"], res2)
                self.assertEqual(res2["sheet_id"], "sheet_valid_99")
                self.assertEqual(res2["doc_id"], "doc_valid_99")
                # Must update in-place, never upload duplicate
                uploads = [c for c in gdrive_calls if c[:3] == ["gdrive", "mutate", "upload"]]
                self.assertEqual(uploads, [])
                updates = [c[3] for c in gdrive_calls if c[:3] == ["gdrive", "mutate", "update"]]
                self.assertIn("sheet_valid_99", updates)
                self.assertIn("doc_valid_99", updates)

                # Case C: Permissions widening MUST fail loudly
                perm_mode["widen"] = True
                with (
                    mock.patch("shutil.which", return_value="/fake/gdrive"),
                    mock.patch.object(backend_sync.subprocess, "run", side_effect=fake_run_search),
                ):
                    res3 = backend_sync.sync_backend(troot, pull_remote=False, push_drive=True, push_html=True)
                self.assertFalse(res3["permissions_ok"])
                self.assertFalse(res3["ok"])
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_job_cli_sync_ui_overrides_static_manual_m_keys_idempotent(self) -> None:
        from scripts import job_cli

        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            _seed_temp_root(troot)
            apps_p = troot / "data" / "applications.jsonl"
            arch_p = troot / "data" / "archive.jsonl"
            list_p = troot / "data" / "listings.json"

            ov1 = {
                "M:man001": {
                    "company": "Manual Cloud Pty",
                    "role": "Infrastructure Engineer",
                    "status": "applied",
                    "channel": "direct",
                    "url": "https://manual.example/jobs/1",
                    "note": "Submitted directly on careers page",
                    "applied_at": "2026-12-01",
                }
            }
            res1 = job_cli.sync_ui_overrides({"ov": ov1}, apps_path=apps_p, archive_path=arch_p, listings_path=list_p)
            self.assertEqual(res1["created"], 1)

            # Replay must be idempotent (0 duplicates)
            res_rep = job_cli.sync_ui_overrides({"ov": ov1}, apps_path=apps_p, archive_path=arch_p, listings_path=list_p)
            self.assertEqual(res_rep["created"], 0)
            self.assertEqual(res_rep["updated"], 0)

            apps = job_cli.read_jsonl(apps_p)
            man_rows = [a for a in apps if a.get("company") == "Manual Cloud Pty"]
            self.assertEqual(len(man_rows), 1)
            self.assertEqual(man_rows[0]["status"], "applied")

            # Subsequent status + note update updates the same record
            ov2 = {
                "M:man001": {
                    "company": "Manual Cloud Pty",
                    "role": "Infrastructure Engineer",
                    "status": "screen",
                    "note": "Phone screen booked",
                    "applied_at": "2026-12-01",
                }
            }
            res2 = job_cli.sync_ui_overrides({"ov": ov2}, apps_path=apps_p, archive_path=arch_p, listings_path=list_p)
            self.assertEqual(res2["created"], 0)
            self.assertEqual(res2["updated"], 1)
            apps2 = [a for a in job_cli.read_jsonl(apps_p) if a.get("company") == "Manual Cloud Pty"]
            self.assertEqual(len(apps2), 1)
            self.assertEqual(apps2[0]["status"], "screen")
            self.assertIn("Phone screen booked", apps2[0]["notes"])

            # Subsequent archive moves the record to archive.jsonl without duplicating
            ov3 = {"M:man001": {"archived": True, "status": "rejected"}}
            res3 = job_cli.sync_ui_overrides({"ov": ov3}, apps_path=apps_p, archive_path=arch_p, listings_path=list_p)
            self.assertEqual(res3["archived"], 1)
            self.assertEqual([a for a in job_cli.read_jsonl(apps_p) if a.get("company") == "Manual Cloud Pty"], [])
            arch_rows = [a for a in job_cli.read_jsonl(arch_p) if a.get("company") == "Manual Cloud Pty"]
            self.assertEqual(len(arch_rows), 1)

    def test_daily_refresh_gas_contracts_and_readonly_gmail(self) -> None:
        gs_path = ROOT / "scripts" / "daily_refresh_gas.gs"
        self.assertTrue(gs_path.exists())
        gs = gs_path.read_text(encoding="utf-8")

        self.assertIn("listing_id", gs)
        self.assertRegex(gs, r"action\s*===\s*['\"]sync_ui['\"]")
        self.assertIn("LockService.getScriptLock", gs)
        # Ensure both doPost and dailyRefresh acquire a script lock
        dopost_m = re.search(r"function\s+doPost\s*\([^)]*\)\s*\{(.*?)\n\}", gs, re.S)
        daily_m = re.search(r"function\s+dailyRefresh\s*\([^)]*\)\s*\{(.*?)\n\}", gs, re.S)
        self.assertIsNotNone(dopost_m)
        self.assertIsNotNone(daily_m)
        self.assertIn("LockService", dopost_m.group(1))
        self.assertIn("LockService", daily_m.group(1))

        for tab_name in ("Pipeline", "Archive", "Listings", "Summary"):
            self.assertIn(tab_name, gs)
        self.assertIn("Sam_Job_Pipeline_Backend", gs)
        self.assertIn("Sam_Job_Pipeline_Doc", gs)
        self.assertIn("DocumentApp", gs)
        self.assertIn("HOSPITALITY_RE", gs)

        # Strictly read-only Gmail enforcement
        for forbidden_gmail in (
            "sendEmail",
            "sendDraft",
            "createDraft",
            "moveToTrash",
            "deleteMessage",
            "deleteThread",
            "markRead",
            "markUnread",
            "addLabel",
            "removeLabel",
            "createLabel",
            "moveToArchive",
            "moveToInbox",
        ):
            self.assertNotIn(forbidden_gmail, gs, f"Forbidden Gmail mutation {forbidden_gmail} in daily_refresh_gas.gs")

    def test_launchd_plist_valid_and_does_not_touch_home(self) -> None:
        plist_path = ROOT / "deploy" / "launchd" / "com.samludwig.jobsearch.refresh.plist"
        self.assertTrue(plist_path.exists(), f"Missing {plist_path}")

        lint = subprocess.run(["plutil", "-lint", str(plist_path)], capture_output=True, text=True, check=False)
        self.assertEqual(lint.returncode, 0, lint.stderr + lint.stdout)

        data = plistlib.loads(plist_path.read_bytes())
        self.assertEqual(data.get("WorkingDirectory"), "/Users/s/job-search")
        prog_args = data.get("ProgramArguments") or []
        self.assertIn("/usr/local/bin/python3", prog_args)
        self.assertTrue(any("refresh.py" in str(x) for x in prog_args))
        env_vars = data.get("EnvironmentVariables") or {}
        self.assertIn("PATH", env_vars)
        self.assertTrue(env_vars["PATH"])
        cal = data.get("StartCalendarInterval") or {}
        self.assertIn("Hour", cal)
        self.assertIn("Minute", cal)

    def test_guardrail_check_localhost_readonly_gmail_gas_config_and_minimal_root(self) -> None:
        from scripts import guardrail_check

        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            _seed_temp_root(troot)
            # Minimal root without scripts/ or data/gas_config.json MUST pass cleanly
            self.assertEqual(guardrail_check.validate_all(troot), [])

            # JS location.hostname === '127.0.0.1' guard must NOT false-positive
            (troot / "app" / "template.html").write_text(
                "<html><script>const isLocal = location.hostname === '127.0.0.1' || location.hostname === 'localhost';</script>"
                "/*__STATE_START__*/null/*__STATE_END__*//*__PDFS__*/{}</html>",
                encoding="utf-8",
            )
            self.assertEqual(guardrail_check.validate_all(troot), [])

            # Reject actual http://localhost:8080 / http://127.0.0.1 URLs
            bad_url_html = (
                "<html><a href='http://localhost:8080/api'>bad</a>"
                "/*__STATE_START__*/null/*__STATE_END__*//*__PDFS__*/{}</html>"
            )
            v_url = guardrail_check.validate_all(troot, html_text=bad_url_html)
            self.assertTrue(any("localhost" in v.lower() for v in v_url), v_url)

            # Reject non-readonly Gmail calls in scripts/
            (troot / "scripts" / "gmail_scan.py").write_text(
                "import subprocess\nsubprocess.run(['gmail', 'mutate', 'send', '--to', 'x@y.com'])\n",
                encoding="utf-8",
            )
            v_gmail = guardrail_check.validate_all(troot)
            self.assertTrue(any("gmail" in v.lower() or "read-only" in v.lower() or "mutate" in v.lower() for v in v_gmail), v_gmail)
            (troot / "scripts" / "gmail_scan.py").unlink()

            # Validate data/gas_config.json (valid passes; invalid JSON or secret key fails)
            (troot / "data" / "gas_config.json").write_text(
                json.dumps({"gas_url": "", "sheet_id": "s1", "doc_id": "d1"}),
                encoding="utf-8",
            )
            self.assertEqual(guardrail_check.validate_all(troot), [])

            (troot / "data" / "gas_config.json").write_text("{bad json", encoding="utf-8")
            v_cfg_bad = guardrail_check.validate_all(troot)
            self.assertTrue(len(v_cfg_bad) > 0, "Invalid gas_config.json should fail guardrail_check")

            (troot / "data" / "gas_config.json").write_text(
                json.dumps({"gas_url": "", "passphrase": "secret"}),
                encoding="utf-8",
            )
            v_cfg_sec = guardrail_check.validate_all(troot)
            self.assertTrue(len(v_cfg_sec) > 0, "Secret in gas_config.json should fail guardrail_check")


if __name__ == "__main__":
    unittest.main()
