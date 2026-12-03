#!/usr/bin/env python3
"""Dual Google Sheet + Google Doc backend sync engine (pure Python stdlib + gdrive CLI).

Provides:
  - load_gas_config / save_gas_config (data/gas_config.json)
  - Pure-stdlib .xlsx writer (build_workbook_bytes) & parser (parse_workbook_bytes)
  - Semantic Google Doc HTML renderer (render_pipeline_doc_html)
  - Bidirectional non-destructive application merge (merge_remote_applications)
  - Optional GAS Web App HTTP client (sync_with_gas_webapp)
  - Full duplicate-safe Drive Sheet + Doc + HTML sync (sync_backend)
  - Opt-in macOS launchd plist installer/uninstaller helpers
"""
from __future__ import annotations

import argparse
import html as html_lib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from xml.sax.saxutils import escape as xml_escape
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

try:
    from scripts import guardrail_check
except ImportError:
    try:
        import guardrail_check  # type: ignore[no-redef]
    except ImportError:
        guardrail_check = None  # type: ignore[assignment]

AEDT_TZ = ZoneInfo("Australia/Melbourne")
DRIVE_HTML_ID = "1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7"
DRIVE_FOLDER_ID = "1i6ecYyyhWOa6JfLycO-_-eINUNUPrgK3"
SHEET_TITLE = "Sam_Job_Pipeline_Backend"
DOC_TITLE = "Sam_Job_Pipeline_Doc"
OWNER_EMAIL = "sam.ludwig@gmail.com"
SHEET_MIME = "application/vnd.google-apps.spreadsheet"
DOC_MIME = "application/vnd.google-apps.document"
LAUNCHD_LABEL = "com.samludwig.jobsearch.refresh"

PIPELINE_COLS = [
    "id",
    "listing_id",
    "company",
    "role",
    "status",
    "highest_stage",
    "channel",
    "resume_variant",
    "fit_score",
    "url",
    "notes",
    "next_action",
    "follow_up_due",
    "followed_at",
    "created_at",
    "updated_at",
    "last_activity",
    "close_reason",
    "closed_on",
    "archived",
]
ARCHIVE_COLS = PIPELINE_COLS + ["archived_on", "archive_reason"]
LISTINGS_COLS = [
    "id",
    "track",
    "near",
    "company",
    "role",
    "pay",
    "type",
    "location",
    "channel_type",
    "priority_tier",
    "priority_score",
    "fit",
    "apply_url",
    "resume_pdf",
    "cover_letter_pdf",
    "posted",
    "closes",
    "first_seen",
    "last_verified",
    "notes",
    "gaps",
    "knockout_warning",
]
SUMMARY_COLS = ["key", "value"]
SUMMARY_KEYS = [
    "today",
    "generated",
    "active_count",
    "archived_count",
    "listings_count",
    "screen_rate_pct",
    "all_time_n",
    "all_time_screens",
    "by_status_json",
    "last_run_date",
    "sheet_id",
    "doc_id",
    "drive_html_id",
    "sync_source",
    "updated_at",
]

DATE_COLS = {
    "created_at",
    "updated_at",
    "last_activity",
    "follow_up_due",
    "followed_at",
    "closed_on",
    "archived_on",
    "posted",
    "closes",
    "first_seen",
    "last_verified",
}
BOOL_COLS = {"archived", "near"}
NUM_COLS = {"fit_score", "priority_tier", "priority_score", "fit"}

STAGE_ORDER = {"saved": 0, "applied": 1, "screen": 2, "technical": 3, "final": 4, "offer": 5}
VALID_STATUSES = set(STAGE_ORDER) | {"rejected", "withdrawn"}
LIVE_RE = re.compile(
    r"(ACTION REQUIRED|awaiting client|interview|reschedule|offer|upcoming|next step|Call \d|technical talking points)",
    re.I,
)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE_RE = re.compile(r"(?:\+?61|0)[\d ]{8,12}\d")
XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

# Fallback R3 patterns if guardrail_check is unavailable in an isolated import context
_FALLBACK_FORBIDDEN: list[tuple[str, re.Pattern[str]]] = [
    ("AZ-104", re.compile(r"\bA[Z]-104\b", re.I)),
    ("RSA", re.compile(r"\bR[S]A\b")),
    ("WWCC", re.compile(r"\bW[W]CC\b", re.I)),
    ("[CONFIRM]", re.compile(r"\[CON[F]IRM\]", re.I)),
    ("over 8 years", re.compile(r"\bover\s+8\s+yea" + r"rs\b", re.I)),
    ("8+ years", re.compile(r"\b8\+\s*yea" + r"rs\b", re.I)),
]
_FALLBACK_HOSPITALITY_RE = re.compile(
    r"\b(hospit" + r"ality|entrec[ôo]te|barista|bart" + r"ender|waiter|waitress|"
    r"somm" + r"elier|bistro|restaurant|cafe|kitchen\s+hand|chef|cook)\b",
    re.I,
)


def now_aedt_iso() -> str:
    return datetime.now(AEDT_TZ).isoformat(timespec="seconds")


def today_aedt() -> date:
    return datetime.now(AEDT_TZ).date()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as f:
            tmp_path = f.name
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def default_gas_config() -> dict[str, Any]:
    return {
        "gas_url": "",
        "sheet_id": "",
        "sheet_url": "",
        "doc_id": "",
        "doc_url": "",
        "drive_html_id": DRIVE_HTML_ID,
        "drive_folder_id": DRIVE_FOLDER_ID,
        "sheet_title": SHEET_TITLE,
        "doc_title": DOC_TITLE,
        "last_backend_sync": "",
    }


def load_gas_config(root: Path | str) -> dict[str, Any]:
    root_path = Path(root)
    cfg = default_gas_config()
    cfg_path = root_path / "data" / "gas_config.json"
    if cfg_path.exists():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except (json.JSONDecodeError, OSError):
            pass
    for key in ("drive_html_id", "drive_folder_id", "sheet_title", "doc_title"):
        if not cfg.get(key):
            cfg[key] = default_gas_config()[key]
    return cfg


def save_gas_config(root: Path | str, cfg: dict[str, Any]) -> None:
    root_path = Path(root)
    merged = default_gas_config()
    merged.update(cfg or {})
    cfg_path = root_path / "data" / "gas_config.json"
    _atomic_write_text(cfg_path, json.dumps(merged, indent=2, ensure_ascii=False) + "\n")


def _strip_xml_ctrl(text: str) -> str:
    return XML_CTRL_RE.sub("", text)


def _col_letter(col_idx: int) -> str:
    """Convert 0-based column index to Excel column letters (0 -> A, 25 -> Z, 26 -> AA)."""
    out: list[str] = []
    n = col_idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(65 + rem))
    return "".join(reversed(out))


def _col_index_from_ref(ref: str) -> int | None:
    m = re.match(r"^([A-Za-z]+)", (ref or "").strip())
    if not m:
        return None
    letters = m.group(1).upper()
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - 64)
    return idx - 1


def _cell_xml(row_num: int, col_idx: int, value: Any, *, force_str: bool = False) -> str:
    ref = f"{_col_letter(col_idx)}{row_num}"
    if value is None:
        return ""
    if isinstance(value, bool) and not force_str:
        return f'<c r="{ref}" t="b"><v>{1 if value else 0}</v></c>'
    if isinstance(value, (int, float)) and not force_str:
        return f'<c r="{ref}"><v>{value}</v></c>'
    text = _strip_xml_ctrl(str(value))
    escaped = xml_escape(text)
    preserve = ' xml:space="preserve"' if (text.startswith(" ") or text.endswith(" ") or "\n" in text) else ""
    return f'<c r="{ref}" t="inlineStr"><is><t{preserve}>{escaped}</t></is></c>'


def _build_sheet_xml(headers: list[str], rows: list[list[Any]], *, string_cols: set[int] | None = None) -> bytes:
    string_cols = string_cols or set()
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        "<sheetData>",
    ]
    # Header row
    hdr_cells = "".join(_cell_xml(1, c_idx, h, force_str=True) for c_idx, h in enumerate(headers))
    parts.append(f'<row r="1">{hdr_cells}</row>')

    for r_idx, row_vals in enumerate(rows, start=2):
        cell_xmls: list[str] = []
        for c_idx, val in enumerate(row_vals):
            if val is None or val == "":
                continue
            cx = _cell_xml(r_idx, c_idx, val, force_str=(c_idx in string_cols))
            if cx:
                cell_xmls.append(cx)
        if cell_xmls:
            parts.append(f'<row r="{r_idx}">{"".join(cell_xmls)}</row>')

    parts.append("</sheetData></worksheet>")
    return "".join(parts).encode("utf-8")


def _normalize_row_for_sheet(row: dict[str, Any], cols: list[str], *, default_archived: bool) -> list[Any]:
    out: list[Any] = []
    for col in cols:
        val = row.get(col)
        if col == "archived":
            if val is None or val == "":
                val = default_archived
            elif isinstance(val, str):
                val = val.strip().lower() in ("true", "1", "yes")
            else:
                val = bool(val)
        elif col == "near":
            if isinstance(val, str):
                val = val.strip().lower() in ("true", "1", "yes")
            elif val is not None:
                val = bool(val)
        elif col in NUM_COLS:
            if val is None or val == "":
                val = None
            elif not isinstance(val, bool):
                try:
                    num = float(val)
                    val = int(num) if num.is_integer() else num
                except (TypeError, ValueError):
                    val = str(val)
        elif col == "notes" and isinstance(val, list):
            val = " | ".join(str(x) for x in val)
        elif val is not None and not isinstance(val, str):
            val = json.dumps(val, ensure_ascii=False) if isinstance(val, (dict, list)) else str(val)
        out.append(val)
    return out


def build_workbook_bytes(
    active: list[dict[str, Any]],
    archive: list[dict[str, Any]],
    listings: list[dict[str, Any]],
    summary: dict[str, Any],
    cfg: dict[str, Any] | None = None,
) -> bytes:
    """Build a pure-stdlib 4-tab .xlsx workbook (Pipeline, Archive, Listings, Summary)."""
    cfg = cfg or {}
    pipeline_rows = [
        _normalize_row_for_sheet(r, PIPELINE_COLS, default_archived=False)
        for r in active
    ]
    archive_rows = [
        _normalize_row_for_sheet(r, ARCHIVE_COLS, default_archived=True)
        for r in archive
    ]
    sorted_listings = sorted(
        listings,
        key=lambda l: (-int(l.get("priority_score") or 0), str(l.get("id") or "")),
    )
    listing_rows = [
        _normalize_row_for_sheet(l, LISTINGS_COLS, default_archived=False)
        for l in sorted_listings
    ]

    summary_map: dict[str, Any] = dict(summary or {})
    summary_map.setdefault("sheet_id", cfg.get("sheet_id", ""))
    summary_map.setdefault("doc_id", cfg.get("doc_id", ""))
    summary_map.setdefault("drive_html_id", cfg.get("drive_html_id", DRIVE_HTML_ID))
    summary_map.setdefault("updated_at", now_aedt_iso())

    seen_sum_keys: set[str] = set()
    summary_rows: list[list[Any]] = []
    for k in SUMMARY_KEYS:
        seen_sum_keys.add(k)
        v = summary_map.get(k, "")
        if isinstance(v, (dict, list)):
            v = json.dumps(v, ensure_ascii=False)
        summary_rows.append([k, "" if v is None else str(v)])
    for k, v in summary_map.items():
        if k not in seen_sum_keys:
            if isinstance(v, (dict, list)):
                v = json.dumps(v, ensure_ascii=False)
            summary_rows.append([str(k), "" if v is None else str(v)])

    p_str_cols = {i for i, c in enumerate(PIPELINE_COLS) if c not in NUM_COLS and c not in BOOL_COLS}
    a_str_cols = {i for i, c in enumerate(ARCHIVE_COLS) if c not in NUM_COLS and c not in BOOL_COLS}
    l_str_cols = {i for i, c in enumerate(LISTINGS_COLS) if c not in NUM_COLS and c not in BOOL_COLS}

    analytics_cols = ["metric", "count", "share_pct", "classification"]
    total_all = len(active) + len(archive)
    pct = lambda n: f"{round(100.0 * n / total_all, 1)}%" if total_all else "0.0%"
    interviews_n = sum(1 for r in (active + archive) if STAGE_ORDER.get(str(r.get("highest_stage") or r.get("status") or ""), 0) >= 2)
    active_screen_n = sum(1 for r in active if STAGE_ORDER.get(str(r.get("status") or ""), 0) >= 2)
    action_req_n = sum(1 for r in active if r.get("sub_status") == "Action Required" or "ACTION REQUIRED" in str(r.get("notes") or "").upper())
    viewed_n = sum(1 for r in active if r.get("sub_status") == "Viewed by Employer")
    applied_n = sum(1 for r in active if r.get("status") == "applied")
    rejected_n = sum(1 for r in archive if r.get("status") == "rejected" or r.get("archive_reason") == "rejected")
    closed_n = sum(1 for r in archive if "closed" in str(r.get("archive_reason") or "").lower())
    analytics_rows: list[list[Any]] = [
        ["Total Lifetime Applications", total_all, "100.0%", "All Submissions"],
        ["Active Pipeline", len(active), pct(len(active)), "Under Active Consideration"],
        ["Interviews & Assessments (All-Time)", interviews_n, pct(interviews_n), "Progression / Screen Rate"],
        ["Active Interviews / Screens", active_screen_n, pct(active_screen_n), "High-Priority Milestones"],
        ["Action Required", action_req_n, pct(action_req_n), "Pending Candidate Action"],
        ["Viewed by Employer", viewed_n, pct(viewed_n), "Profile Inspected"],
        ["Active Applied (Awaiting Reply)", applied_n, pct(applied_n), "Acknowledged Submissions"],
        ["Prepared Packages Ready", sum(1 for l in sorted_listings if l.get("resume_pdf")), "-", "Ready-to-Apply Direct Ads"],
        ["Closed / Expired (Archived)", closed_n, pct(closed_n), "Historical Archive"],
        ["Rejected (Archived)", rejected_n, pct(rejected_n), "Historical Archive"],
    ]

    packages_cols = [
        "date_verified", "company", "role", "track", "pay",
        "apply_url", "resume_pdf", "cover_letter_pdf", "closes", "notes",
    ]
    packages_rows: list[list[Any]] = [
        [
            str(l.get("last_verified") or l.get("first_seen") or ""),
            str(l.get("company") or ""),
            str(l.get("role") or ""),
            f"Track {l.get('track', '')}".strip(),
            str(l.get("pay") or ""),
            str(l.get("apply_url") or ""),
            str(l.get("resume_pdf") or ""),
            str(l.get("cover_letter_pdf") or ""),
            str(l.get("closes") or ""),
            str(l.get("notes") or "")[:240],
        ]
        for l in sorted_listings
        if l.get("resume_pdf")
    ]

    sheet_specs = [
        ("Pipeline", PIPELINE_COLS, pipeline_rows, p_str_cols),
        ("Archive", ARCHIVE_COLS, archive_rows, a_str_cols),
        ("Listings", LISTINGS_COLS, listing_rows, l_str_cols),
        ("Summary", SUMMARY_COLS, summary_rows, {0, 1}),
        ("Analytics", analytics_cols, analytics_rows, {0, 2, 3}),
        ("Prepared_Packages", packages_cols, packages_rows, set(range(len(packages_cols)))),
    ]

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        + "".join(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for i in range(1, len(sheet_specs) + 1)
        )
        + "</Types>"
    )

    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        "<sheets>"
        + "".join(
            f'<sheet name="{xml_escape(name)}" sheetId="{i}" r:id="rId{i}"/>'
            for i, (name, _, _, _) in enumerate(sheet_specs, start=1)
        )
        + "</sheets></workbook>"
    )

    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Id="rId{i}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{i}.xml"/>'
            for i in range(1, len(sheet_specs) + 1)
        )
        + f'<Relationship Id="rId{len(sheet_specs) + 1}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        "</Relationships>"
    )

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs>'
        "</styleSheet>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types.encode("utf-8"))
        zf.writestr("_rels/.rels", root_rels.encode("utf-8"))
        zf.writestr("xl/workbook.xml", workbook_xml.encode("utf-8"))
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels.encode("utf-8"))
        zf.writestr("xl/styles.xml", styles_xml.encode("utf-8"))
        for i, (_, headers, rows, str_cols) in enumerate(sheet_specs, start=1):
            zf.writestr(
                f"xl/worksheets/sheet{i}.xml",
                _build_sheet_xml(headers, rows, string_cols=str_cols),
            )
    return buf.getvalue()


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _extract_rich_text(elem: ET.Element) -> str:
    """Extract text from <si> or <is>, supporting plain <t> and rich-text <r><t> runs (ignoring <rPh>)."""
    chunks: list[str] = []
    for child in elem:
        lname = _local_tag(child.tag)
        if lname == "t":
            chunks.append(child.text or "")
        elif lname == "r":
            for sub in child:
                if _local_tag(sub.tag) == "t":
                    chunks.append(sub.text or "")
    return "".join(chunks)


def _excel_serial_to_iso(num: float) -> str:
    """Convert Excel 1900-system serial date number to ISO date or datetime string."""
    epoch = datetime(1899, 12, 30)
    days = int(num)
    frac = num - days
    dt = epoch + timedelta(days=days, seconds=round(frac * 86400))
    if abs(frac) < 1e-6:
        return dt.date().isoformat()
    return dt.isoformat(timespec="seconds")


def _parse_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    strings: list[str] = []
    for si in root:
        if _local_tag(si.tag) == "si":
            strings.append(_extract_rich_text(si))
    return strings


def _parse_sheet_rows(
    sheet_xml: bytes,
    shared_strings: list[str],
) -> list[dict[str, Any]]:
    root = ET.fromstring(sheet_xml)
    sheet_data = None
    for el in root:
        if _local_tag(el.tag) == "sheetData":
            sheet_data = el
            break
    if sheet_data is None:
        return []

    raw_rows: list[dict[int, Any]] = []
    max_col = -1
    for row_el in sheet_data:
        if _local_tag(row_el.tag) != "row":
            continue
        row_map: dict[int, Any] = {}
        seq_col = 0
        for c_el in row_el:
            if _local_tag(c_el.tag) != "c":
                continue
            ref = c_el.attrib.get("r", "")
            col_idx = _col_index_from_ref(ref)
            if col_idx is None:
                col_idx = seq_col
            seq_col = col_idx + 1
            max_col = max(max_col, col_idx)

            ctype = c_el.attrib.get("t", "")
            val_el = None
            is_el = None
            for child in c_el:
                lname = _local_tag(child.tag)
                if lname == "v":
                    val_el = child
                elif lname == "is":
                    is_el = child

            val: Any = ""
            if ctype == "s":
                if val_el is not None and val_el.text is not None:
                    idx = int(val_el.text.strip())
                    val = shared_strings[idx] if 0 <= idx < len(shared_strings) else ""
            elif ctype == "inlineStr":
                if is_el is not None:
                    val = _extract_rich_text(is_el)
                elif val_el is not None and val_el.text is not None:
                    val = val_el.text
            elif ctype == "str":
                val = val_el.text if (val_el is not None and val_el.text is not None) else ""
            elif ctype == "b":
                raw_b = (val_el.text or "").strip().lower() if val_el is not None else ""
                val = raw_b in ("1", "true")
            elif ctype == "e":
                val = ""
            else:
                if val_el is not None and val_el.text is not None and val_el.text.strip() != "":
                    raw_num = val_el.text.strip()
                    try:
                        fval = float(raw_num)
                        val = int(fval) if fval.is_integer() and "." not in raw_num else fval
                    except ValueError:
                        val = raw_num
                else:
                    val = ""

            row_map[col_idx] = val
        raw_rows.append(row_map)

    if not raw_rows:
        return []

    hdr_map = raw_rows[0]
    headers: dict[int, str] = {}
    for c_idx, hval in hdr_map.items():
        h = str(hval).strip()
        if h:
            headers[c_idx] = h

    if not headers:
        return []

    records: list[dict[str, Any]] = []
    for row_map in raw_rows[1:]:
        rec: dict[str, Any] = {}
        has_content = False
        for c_idx, col_name in headers.items():
            val = row_map.get(c_idx, "")
            if col_name in DATE_COLS and isinstance(val, (int, float)) and not isinstance(val, bool):
                if 20000 <= float(val) <= 90000:
                    val = _excel_serial_to_iso(float(val))
                else:
                    val = str(val)
            elif col_name in BOOL_COLS:
                if isinstance(val, bool):
                    pass
                elif isinstance(val, (int, float)):
                    val = bool(val)
                else:
                    sval = str(val).strip().lower()
                    if sval in ("true", "1", "yes"):
                        val = True
                    elif sval in ("false", "0", "no", ""):
                        val = False
            elif col_name in NUM_COLS:
                if val == "" or val is None:
                    val = None
                elif isinstance(val, (int, float)) and not isinstance(val, bool):
                    fval = float(val)
                    val = int(fval) if fval.is_integer() else fval
                else:
                    try:
                        fval = float(str(val).strip())
                        val = int(fval) if fval.is_integer() else fval
                    except ValueError:
                        val = None
            else:
                if val is None:
                    val = ""
                elif not isinstance(val, str):
                    val = str(val)

            if val not in ("", None, False):
                has_content = True
            rec[col_name] = val

        if has_content:
            records.append(rec)
    return records


def parse_workbook_bytes(xlsx_bytes: bytes) -> dict[str, list[dict[str, Any]]]:
    """Parse an .xlsx workbook into {sheet_name: [row_dict, ...]} using pure stdlib."""
    out: dict[str, list[dict[str, Any]]] = {}
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
        shared_strings = _parse_shared_strings(zf)

        rels_map: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in zf.namelist():
            rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            for rel in rels_root:
                if _local_tag(rel.tag) != "Relationship":
                    continue
                rid = rel.attrib.get("Id", "")
                target = rel.attrib.get("Target", "").lstrip("/")
                if target and not target.startswith("xl/"):
                    target = f"xl/{target}"
                if rid and target:
                    rels_map[rid] = target

        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        sheets_el = None
        for child in wb_root:
            if _local_tag(child.tag) == "sheets":
                sheets_el = child
                break

        if sheets_el is not None:
            for idx, sh in enumerate(sheets_el, start=1):
                if _local_tag(sh.tag) != "sheet":
                    continue
                name = sh.attrib.get("name", f"Sheet{idx}")
                rid = ""
                for attr_k, attr_v in sh.attrib.items():
                    if _local_tag(attr_k) == "id":
                        rid = attr_v
                        break
                target = rels_map.get(rid) or f"xl/worksheets/sheet{idx}.xml"
                if target in zf.namelist():
                    out[name] = _parse_sheet_rows(zf.read(target), shared_strings)
                else:
                    out[name] = []

    return out


def _is_hospitality_text(text: str) -> bool:
    if guardrail_check is not None:
        return bool(guardrail_check.HOSPITALITY_RE.search(text))
    return bool(_FALLBACK_HOSPITALITY_RE.search(text))


def _validate_r3_text_and_rows(
    *,
    doc_html: str | None = None,
    active: list[dict[str, Any]] | None = None,
    listings: list[dict[str, Any]] | None = None,
) -> list[str]:
    violations: list[str] = []
    patterns = guardrail_check.FORBIDDEN_PATTERNS if guardrail_check is not None else _FALLBACK_FORBIDDEN

    def scan_forb(txt: str, src: str) -> None:
        for label, pat in patterns:
            m = pat.search(txt)
            if m:
                violations.append(f"{src}: forbidden token {label!r} matched ({m.group(0)!r})")

    if doc_html is not None:
        plain = re.sub(r"<[^>]+>", " ", html_lib.unescape(doc_html))
        scan_forb(plain, "Sam_Job_Pipeline_Doc")
        if _is_hospitality_text(plain):
            violations.append("Sam_Job_Pipeline_Doc: excluded hospitality keyword detected")

    for r in active or []:
        rid = r.get("id", "unknown")
        scan_forb(json.dumps(r, ensure_ascii=False), f"Pipeline[{rid}]")
        if _is_hospitality_text(f"{r.get('company', '')} {r.get('role', '')}"):
            violations.append(f"Pipeline[{rid}]: excluded hospitality keyword detected")
        if guardrail_check is not None:
            guardrail_check._scan_casual_pay(r, f"Pipeline[{rid}]", violations)

    for l in listings or []:
        lid = l.get("id", "unknown")
        scan_forb(json.dumps(l, ensure_ascii=False), f"Listings[{lid}]")
        if _is_hospitality_text(
            " ".join(str(l.get(k, "") or "") for k in ("company", "role", "notes", "gaps"))
        ):
            violations.append(f"Listings[{lid}]: excluded hospitality keyword detected")
        if guardrail_check is not None:
            guardrail_check._scan_casual_pay(l, f"Listings[{lid}]", violations)

    return violations


def _compute_metrics_fallback(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def rate(sub: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(sub)
        s = sum(1 for r in sub if STAGE_ORDER.get(str(r.get("highest_stage") or "applied"), 1) >= 2)
        return {"n": n, "screens": s, "rate": round(100 * s / n, 1) if n else 0.0}

    ch: dict[str, list[dict[str, Any]]] = {}
    reasons: dict[str, int] = {}
    for r in rows:
        ch.setdefault(str(r.get("channel") or "other"), []).append(r)
        if r.get("archive_reason"):
            rsn = str(r["archive_reason"])
            reasons[rsn] = reasons.get(rsn, 0) + 1
    return {
        "overall": rate(rows),
        "channels": {k: rate(v) for k, v in sorted(ch.items(), key=lambda kv: -len(kv[1])) if len(v) >= 3},
        "reasons": reasons,
    }


def _extract_contacts(notes: str) -> str:
    phones = sorted(set(PHONE_RE.findall(notes or "")))
    emails = sorted(set(EMAIL_RE.findall(notes or "")))
    parts = emails + phones
    return ", ".join(parts) if parts else "—"


def render_pipeline_doc_html(state_or_data: dict[str, Any], cfg: dict[str, Any] | None = None) -> str:
    """Render deterministic semantic HTML for Sam_Job_Pipeline_Doc (7 sections, R3-clean)."""
    cfg = cfg or {}
    esc = html_lib.escape

    active: list[dict[str, Any]] = list(state_or_data.get("active") or [])
    raw_archive: list[dict[str, Any]] = list(
        state_or_data.get("archive") if state_or_data.get("archive") is not None else (state_or_data.get("archive_sample") or [])
    )
    listings: list[dict[str, Any]] = sorted(
        list(state_or_data.get("listings") or []),
        key=lambda l: (-int(l.get("priority_score") or 0), str(l.get("id") or "")),
    )

    clean_archive = [
        r for r in raw_archive
        if not _is_hospitality_text(
            f"{r.get('company', '')} {r.get('role', '')} {r.get('archive_reason', '')}"
        )
    ]

    archived_total = state_or_data.get("archived")
    if archived_total is None:
        archived_total = len(raw_archive)

    metrics = state_or_data.get("metrics") or _compute_metrics_fallback(active + raw_archive)
    overall = metrics.get("overall") or {"n": 0, "screens": 0, "rate": 0}
    channels = metrics.get("channels") or {}
    reasons = metrics.get("reasons") or {}

    last_run = state_or_data.get("last_run") or {}
    gmail_log = last_run.get("gmail") or {}

    today_str = str(state_or_data.get("today") or today_aedt().isoformat())
    last_synced = str(cfg.get("last_backend_sync") or state_or_data.get("generated") or now_aedt_iso())
    sheet_id = str(cfg.get("sheet_id") or "")
    sheet_url = str(cfg.get("sheet_url") or "")
    drive_html_id = str(cfg.get("drive_html_id") or DRIVE_HTML_ID)

    # Status counts
    status_order = ["applied", "screen", "technical", "final", "offer"]
    by_status = {s: sum(1 for r in active if r.get("status") == s) for s in status_order}

    # Section 3: Immediate Action Leads & Interviews
    immediate_leads = [
        r for r in active
        if r.get("status") in ("screen", "technical", "final", "offer")
        or bool(re.search(r"Next:\s*", str(r.get("notes") or ""), re.I))
    ]

    # Section 4: Follow-ups Due (applied >= 7d without followed_at)
    followups_due: list[dict[str, Any]] = []
    for r in active:
        if r.get("status") == "applied" and not r.get("followed_at"):
            age = r.get("age_days")
            if age is None:
                age = _compute_age_days(str(r.get("created_at") or ""))
            if int(age) >= 7:
                followups_due.append(r)

    parts: list[str] = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        "<title>Sam Ludwig — Job Search Pipeline &amp; Tracker</title>",
        "<style>",
        "body{font-family:Arial,Helvetica,sans-serif;font-size:11pt;color:#1a1f2b;line-height:1.45;max-width:960px;margin:24px auto;padding:0 16px}",
        "h1{font-size:18pt;margin-bottom:4px;color:#0f172a}",
        "h2{font-size:13pt;margin-top:22px;margin-bottom:8px;border-bottom:1px solid #cbd5e1;padding-bottom:4px;color:#1e293b}",
        "p,li{margin:4px 0}",
        "table{border-collapse:collapse;width:100%;margin:8px 0 14px;font-size:9.5pt}",
        "th,td{border:1px solid #cbd5e1;padding:6px 8px;text-align:left;vertical-align:top}",
        "th{background:#f1f5f9;font-weight:bold}",
        ".meta{color:#475569;font-size:10pt}",
        "</style>",
        "</head>",
        "<body>",
        # 1. Header
        "<h1>Sam Ludwig — Job Search Pipeline &amp; Tracker</h1>",
        '<p class="meta">Home Base: Balaclava VIC 3183 (Near &lt;= 15 km, No Excluded Roles, Casual Floor &gt;= $33.05/hr)</p>',
        (
            f'<p class="meta"><strong>Today:</strong> {esc(today_str)} | '
            f'<strong>Last Synced:</strong> {esc(last_synced)} | '
            f'<strong>Active:</strong> {len(active)} | '
            f'<strong>Archived:</strong> {int(archived_total)} | '
            f'<strong>Listings:</strong> {len(listings)}</p>'
        ),
        (
            f'<p class="meta"><strong>Sheet ID:</strong> {esc(sheet_id or "(pending)")}'
            + (f' (<a href="{esc(sheet_url)}">Open Sheet</a>)' if sheet_url else "")
            + f' | <strong>Dashboard ID:</strong> {esc(drive_html_id)}</p>'
        ),
        # 2. Pipeline Summary & Metrics
        "<h2>Pipeline Summary &amp; Metrics</h2>",
        "<ul>",
        (
            "<li><strong>Status Counts:</strong> "
            + ", ".join(f"{esc(s)}: {by_status[s]}" for s in status_order)
            + "</li>"
        ),
        (
            f"<li><strong>All-Time Screen Rate:</strong> {overall.get('screens', 0)} / {overall.get('n', 0)} "
            f"= {overall.get('rate', 0)}%</li>"
        ),
    ]
    if channels:
        ch_txt = ", ".join(
            f"{esc(str(k))}: {v.get('screens', 0)}/{v.get('n', 0)} ({v.get('rate', 0)}%)"
            for k, v in channels.items()
        )
        parts.append(f"<li><strong>Channel Rates:</strong> {ch_txt}</li>")
    parts.append(
        "<li><strong>Last Gmail Scan:</strong> "
        f"new={len(gmail_log.get('new') or [])}, "
        f"updated={len(gmail_log.get('updated') or [])}, "
        f"closed={len(gmail_log.get('closed') or [])}, "
        f"rejected={len(gmail_log.get('rejected') or [])}</li>"
    )
    parts.append("</ul>")

    # 3. Immediate Action Leads & Interviews
    parts.append("<h2>Immediate Action Leads &amp; Interviews</h2>")
    if not immediate_leads:
        parts.append("<p>No immediate interview or action leads right now.</p>")
    else:
        parts.append(
            "<table><thead><tr>"
            "<th>ID</th><th>Company</th><th>Role</th><th>Status</th><th>Next Action</th><th>URL</th><th>Notes</th>"
            "</tr></thead><tbody>"
        )
        for r in immediate_leads:
            url_val = str(r.get("url") or "")
            url_cell = f'<a href="{esc(url_val)}">{esc(url_val)}</a>' if url_val else "—"
            parts.append(
                "<tr>"
                f"<td>[{esc(str(r.get('id') or ''))}]</td>"
                f"<td>{esc(str(r.get('company') or ''))}</td>"
                f"<td>{esc(str(r.get('role') or ''))}</td>"
                f"<td>{esc(str(r.get('status') or ''))}</td>"
                f"<td>{esc(str(r.get('next_action') or ''))}</td>"
                f"<td>{url_cell}</td>"
                f"<td>{esc(str(r.get('notes') or ''))}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    # 4. Follow-ups Due
    parts.append("<h2>Follow-ups Due</h2>")
    if not followups_due:
        parts.append("<p>No applications currently overdue for follow-up (&gt;= 7d).</p>")
    else:
        parts.append(
            "<table><thead><tr>"
            "<th>ID</th><th>Company</th><th>Role</th><th>Age (days)</th><th>Follow-up Due</th><th>Contacts</th>"
            "</tr></thead><tbody>"
        )
        for r in followups_due:
            age_val = r.get("age_days") if r.get("age_days") is not None else _compute_age_days(str(r.get("created_at") or ""))
            parts.append(
                "<tr>"
                f"<td>[{esc(str(r.get('id') or ''))}]</td>"
                f"<td>{esc(str(r.get('company') or ''))}</td>"
                f"<td>{esc(str(r.get('role') or ''))}</td>"
                f"<td>{esc(str(age_val))}</td>"
                f"<td>{esc(str(r.get('follow_up_due') or ''))}</td>"
                f"<td>{esc(_extract_contacts(str(r.get('notes') or '')))}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    # 5. Active Applications
    parts.append("<h2>Active Applications</h2>")
    if not active:
        parts.append("<p>No active applications.</p>")
    else:
        parts.append(
            "<table><thead><tr>"
            "<th>ID</th><th>Company</th><th>Role</th><th>Status</th><th>Channel</th>"
            "<th>Age</th><th>Follow-up Due</th><th>Notes</th><th>URL</th>"
            "</tr></thead><tbody>"
        )
        for r in active:
            age_val = r.get("age_days") if r.get("age_days") is not None else _compute_age_days(str(r.get("created_at") or ""))
            url_val = str(r.get("url") or "")
            url_cell = f'<a href="{esc(url_val)}">{esc(url_val)}</a>' if url_val else "—"
            parts.append(
                "<tr>"
                f"<td>{esc(str(r.get('id') or ''))}</td>"
                f"<td>{esc(str(r.get('company') or ''))}</td>"
                f"<td>{esc(str(r.get('role') or ''))}</td>"
                f"<td>{esc(str(r.get('status') or ''))}</td>"
                f"<td>{esc(str(r.get('channel') or ''))}</td>"
                f"<td>{esc(str(age_val))}d</td>"
                f"<td>{esc(str(r.get('follow_up_due') or '—'))}</td>"
                f"<td>{esc(str(r.get('notes') or ''))}</td>"
                f"<td>{url_cell}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    # 6. Priority Apply Queue
    parts.append("<h2>Priority Apply Queue</h2>")
    if not listings:
        parts.append("<p>No active listings in apply queue.</p>")
    else:
        parts.append(
            "<table><thead><tr>"
            "<th>ID</th><th>Track</th><th>Near</th><th>Channel</th><th>Company</th>"
            "<th>Role</th><th>Pay</th><th>Location</th><th>Apply URL</th><th>Resume PDF</th>"
            "</tr></thead><tbody>"
        )
        for l in listings:
            aurl = str(l.get("apply_url") or "")
            aurl_cell = f'<a href="{esc(aurl)}">{esc(aurl)}</a>' if aurl else "—"
            parts.append(
                "<tr>"
                f"<td>[{esc(str(l.get('id') or ''))}]</td>"
                f"<td>{esc(str(l.get('track') or ''))}</td>"
                f"<td>{esc('Yes' if l.get('near') else 'No')}</td>"
                f"<td>{esc(str(l.get('channel_type') or ''))}</td>"
                f"<td>{esc(str(l.get('company') or ''))}</td>"
                f"<td>{esc(str(l.get('role') or ''))}</td>"
                f"<td>{esc(str(l.get('pay') or ''))}</td>"
                f"<td>{esc(str(l.get('location') or ''))}</td>"
                f"<td>{aurl_cell}</td>"
                f"<td>{esc(str(l.get('resume_pdf') or ''))}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    # 6b. Prepared Application Packages
    pkg_listings = [l for l in listings if l.get("resume_pdf")]
    parts.append("<h2>Prepared Application Packages</h2>")
    if pkg_listings:
        parts.append(
            "<table><thead><tr>"
            "<th>Company</th><th>Role</th><th>Track</th><th>Pay</th><th>Resume PDF</th><th>Direct Ad</th>"
            "</tr></thead><tbody>"
        )
        for l in pkg_listings[:20]:
            u = str(l.get("apply_url") or "")
            link_html = f'<a href="{html_lib.escape(u)}">Open Ad</a>' if u else ""
            parts.append(
                "<tr>"
                f"<td>{html_lib.escape(str(l.get('company') or ''))}</td>"
                f"<td>{html_lib.escape(str(l.get('role') or ''))}</td>"
                f"<td>Track {html_lib.escape(str(l.get('track') or ''))}</td>"
                f"<td>{html_lib.escape(str(l.get('pay') or ''))}</td>"
                f"<td>{html_lib.escape(str(l.get('resume_pdf') or ''))}</td>"
                f"<td>{link_html}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")
    else:
        parts.append("<p>No prepared application packages.</p>")

    # 7. Archive Summary
    parts.append("<h2>Archive Summary</h2>")
    parts.append(f"<p><strong>Total Archived:</strong> {int(archived_total)}</p>")
    if reasons:
        clean_reasons = {
            k: v for k, v in reasons.items() if not _is_hospitality_text(str(k))
        }
        if clean_reasons:
            parts.append(
                "<p><strong>By Reason:</strong> "
                + ", ".join(f"{esc(str(k))}: {v}" for k, v in sorted(clean_reasons.items()))
                + "</p>"
            )
    recent_arch = clean_archive[-20:][::-1]
    if recent_arch:
        parts.append(
            "<table><thead><tr>"
            "<th>Company</th><th>Role</th><th>Status</th><th>Created</th><th>Archive Reason</th>"
            "</tr></thead><tbody>"
        )
        for r in recent_arch:
            parts.append(
                "<tr>"
                f"<td>{esc(str(r.get('company') or ''))}</td>"
                f"<td>{esc(str(r.get('role') or ''))}</td>"
                f"<td>{esc(str(r.get('status') or ''))}</td>"
                f"<td>{esc(str(r.get('created_at') or ''))}</td>"
                f"<td>{esc(str(r.get('archive_reason') or ''))}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    parts.extend(["</body>", "</html>"])
    return "\n".join(parts) + "\n"


def _norm_cr(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _compute_age_days(created_at: str | None) -> int:
    try:
        d = date.fromisoformat((created_at or "")[:10])
        return max(0, (today_aedt() - d).days)
    except ValueError:
        return 0


def _parse_iso_epoch(val: Any) -> float:
    if not val:
        return 0.0
    s = str(val).strip()
    if not s:
        return 0.0
    try:
        if len(s) == 10 and re.match(r"^\d{4}-\d{2}-\d{2}$", s):
            dt = datetime.fromisoformat(s + "T00:00:00").replace(tzinfo=AEDT_TZ)
            return dt.timestamp()
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=AEDT_TZ)
        return dt.timestamp()
    except ValueError:
        return 0.0


def _row_ts(row: dict[str, Any]) -> float:
    return max(
        _parse_iso_epoch(row.get("updated_at")),
        _parse_iso_epoch(row.get("archived_on")),
        _parse_iso_epoch(row.get("created_at")),
    )


def _match_record(
    records: list[dict[str, Any]],
    candidate: dict[str, Any],
) -> dict[str, Any] | None:
    cid = str(candidate.get("id") or "").strip()
    clid = str(candidate.get("listing_id") or "").strip()
    if cid:
        for r in records:
            if str(r.get("id") or "").strip() == cid:
                return r
    if clid:
        for r in records:
            if str(r.get("listing_id") or "").strip() == clid:
                return r
    cco = _norm_cr(candidate.get("company"))
    cro = _norm_cr(candidate.get("role"))
    if (
        cco
        and cro
        and cco not in ("(indeed)", "indeed", "seek applications")
        and cro != "(see email)"
    ):
        for r in records:
            if (_norm_cr(r.get("company")), _norm_cr(r.get("role"))) == (cco, cro):
                return r
    return None


def _merge_notes(loc: dict[str, Any], rem: dict[str, Any]) -> bool:
    rnote = str(rem.get("notes") or "").strip()
    if not rnote:
        return False
    lnote = str(loc.get("notes") or "").strip()
    if not lnote:
        loc["notes"] = rnote
        return True
    if rnote not in lnote:
        loc["notes"] = f"{lnote} | {rnote}"
        return True
    return False


def _advance_highest_stage(loc: dict[str, Any], *statuses: Any) -> bool:
    changed = False
    cur = str(loc.get("highest_stage") or "saved")
    cur_rank = STAGE_ORDER.get(cur, 0)
    for st in statuses:
        st_s = str(st or "").strip()
        if st_s in STAGE_ORDER and STAGE_ORDER[st_s] > cur_rank:
            loc["highest_stage"] = st_s
            cur_rank = STAGE_ORDER[st_s]
            changed = True
    return changed


def _merge_matched_fields(
    loc: dict[str, Any],
    rem: dict[str, Any],
    *,
    rem_newer: bool,
    ts_iso: str,
    note_tag: str,
) -> bool:
    changed = False
    loc.setdefault("history", [])
    if not isinstance(loc["history"], list):
        loc["history"] = []

    if _merge_notes(loc, rem):
        changed = True

    if _advance_highest_stage(loc, loc.get("status"), rem.get("highest_stage"), rem.get("status")):
        changed = True

    if rem_newer:
        scalar_fields = (
            "status",
            "followed_at",
            "close_reason",
            "closed_on",
            "listing_id",
            "url",
            "channel",
            "resume_variant",
            "last_activity",
            "next_action",
            "follow_up_due",
        )
        for field in scalar_fields:
            rval = rem.get(field)
            if rval not in (None, "") and rval != loc.get(field):
                loc[field] = rval
                changed = True
        if rem.get("fit_score") not in (None, "") and rem.get("fit_score") != loc.get("fit_score"):
            loc["fit_score"] = rem["fit_score"]
            changed = True
        if rem.get("updated_at"):
            loc["updated_at"] = str(rem["updated_at"])
    else:
        # Non-destructive fill of empty fields when local is newer/equal
        for field in ("followed_at", "listing_id", "url", "close_reason", "closed_on"):
            if not loc.get(field) and rem.get(field) not in (None, ""):
                loc[field] = rem[field]
                changed = True

    _advance_highest_stage(loc, loc.get("status"))
    if changed:
        loc["history"].append(
            {
                "status": str(loc.get("status") or "applied"),
                "at": ts_iso,
                "note": note_tag,
            }
        )
        if not rem_newer or not loc.get("updated_at"):
            loc["updated_at"] = ts_iso
    return changed


def _init_remote_row(rem: dict[str, Any], *, is_archived: bool, ts_iso: str) -> dict[str, Any]:
    rec = dict(rem)
    rec["id"] = str(rec.get("id") or f"s{uuid.uuid4().hex[:7]}").strip()
    status = str(rec.get("status") or ("rejected" if is_archived else "applied")).strip()
    if status not in VALID_STATUSES:
        status = "applied"
    rec["status"] = status
    hs = str(rec.get("highest_stage") or "").strip()
    if hs not in STAGE_ORDER:
        hs = status if status in STAGE_ORDER else "applied"
    elif status in STAGE_ORDER and STAGE_ORDER[status] > STAGE_ORDER[hs]:
        hs = status
    rec["highest_stage"] = hs
    created_at = str(rec.get("created_at") or today_aedt().isoformat()).strip()
    rec["created_at"] = created_at
    rec["updated_at"] = str(rec.get("updated_at") or ts_iso).strip()
    rec["age_days"] = _compute_age_days(created_at)
    if not isinstance(rec.get("history"), list) or not rec["history"]:
        rec["history"] = [
            {"status": status, "at": rec["updated_at"], "note": "Synced from Google Sheet"}
        ]
    if is_archived:
        rec["archived"] = True
        rec["archived_on"] = str(rec.get("archived_on") or today_aedt().isoformat())
        rec["archive_reason"] = str(
            rec.get("archive_reason") or ("rejected" if status == "rejected" else "synced from archive")
        )
    else:
        rec["archived"] = False
    return rec


def merge_remote_applications(
    local_active: list[dict[str, Any]],
    local_archive: list[dict[str, Any]],
    remote_pipeline: list[dict[str, Any]],
    remote_archive: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    """Merge remote Pipeline + Archive rows into local active + archive without data loss or resurrection."""
    active = [dict(r) for r in local_active]
    archive = [dict(r) for r in local_archive]
    stats = {"created": 0, "updated": 0, "archived": 0, "restored": 0, "skipped_stale": 0}
    ts_iso = now_aedt_iso()

    # Process remote_archive first, then remote_pipeline
    tagged_remote = [
        *[(r, True) for r in (remote_archive or []) if isinstance(r, dict)],
        *[(r, False) for r in (remote_pipeline or []) if isinstance(r, dict)],
    ]

    for rem, from_archive_tab in tagged_remote:
        rem_status = str(rem.get("status") or "").strip()
        rem_is_arch = (
            from_archive_tab
            or bool(rem.get("archived"))
            or rem_status in ("rejected", "withdrawn")
            or bool(rem.get("archived_on"))
        )
        rem_ts = _row_ts(rem)

        arch_match = _match_record(archive, rem)
        act_match = _match_record(active, rem) if arch_match is None else None

        if arch_match is not None:
            loc_ts = _row_ts(arch_match)
            # Explicit remote restore check: strictly newer updated_at AND explicitly active
            explicit_restore = (
                not from_archive_tab
                and rem.get("archived") is False
                and rem_status in STAGE_ORDER
                and _parse_iso_epoch(rem.get("updated_at")) > loc_ts
            )
            if explicit_restore:
                _merge_matched_fields(
                    arch_match,
                    rem,
                    rem_newer=True,
                    ts_iso=ts_iso,
                    note_tag="Restored from Google Sheet Pipeline",
                )
                arch_match.pop("archived_on", None)
                arch_match.pop("archive_reason", None)
                arch_match["archived"] = False
                arch_match["age_days"] = _compute_age_days(str(arch_match.get("created_at") or ""))
                archive = [r for r in archive if r is not arch_match]
                active.append(arch_match)
                stats["restored"] += 1
            elif not rem_is_arch:
                # Stale remote Pipeline row must NOT resurrect locally archived application
                if _merge_notes(arch_match, rem):
                    arch_match.setdefault("history", []).append(
                        {
                            "status": str(arch_match.get("status") or "applied"),
                            "at": ts_iso,
                            "note": "Merged note from Google Sheet (kept archived)",
                        }
                    )
                    stats["updated"] += 1
                stats["skipped_stale"] += 1
            else:
                if _merge_matched_fields(
                    arch_match,
                    rem,
                    rem_newer=(rem_ts > loc_ts),
                    ts_iso=ts_iso,
                    note_tag="Merged archive update from Google Sheet",
                ):
                    stats["updated"] += 1
            continue

        if act_match is not None:
            loc_ts = _row_ts(act_match)
            if rem_is_arch:
                if loc_ts > rem_ts:
                    if _merge_notes(act_match, rem):
                        act_match.setdefault("history", []).append(
                            {
                                "status": str(act_match.get("status") or "applied"),
                                "at": ts_iso,
                                "note": "Merged note from Google Sheet (kept local active)",
                            }
                        )
                        stats["updated"] += 1
                    stats["skipped_stale"] += 1
                else:
                    _merge_matched_fields(
                        act_match,
                        rem,
                        rem_newer=True,
                        ts_iso=ts_iso,
                        note_tag="Archived via Google Sheet sync",
                    )
                    act_match["archived"] = True
                    act_match["archived_on"] = str(rem.get("archived_on") or today_aedt().isoformat())
                    act_match["archive_reason"] = str(
                        rem.get("archive_reason")
                        or ("rejected" if act_match.get("status") == "rejected" else "archived in Google Sheet")
                    )
                    active = [r for r in active if r is not act_match]
                    archive = [r for r in archive if r.get("id") != act_match.get("id")]
                    archive.append(act_match)
                    stats["archived"] += 1
            else:
                if _merge_matched_fields(
                    act_match,
                    rem,
                    rem_newer=(rem_ts > loc_ts),
                    ts_iso=ts_iso,
                    note_tag="Merged update from Google Sheet",
                ):
                    stats["updated"] += 1
                act_match["age_days"] = _compute_age_days(str(act_match.get("created_at") or ""))
            continue

        # Remote-only record
        new_rec = _init_remote_row(rem, is_archived=rem_is_arch, ts_iso=ts_iso)
        if rem_is_arch:
            archive = [r for r in archive if r.get("id") != new_rec["id"]]
            archive.append(new_rec)
            stats["archived"] += 1
            stats["created"] += 1
        else:
            active.append(new_rec)
            stats["created"] += 1

    return active, archive, stats


def sync_with_gas_webapp(
    gas_url: str,
    *,
    action: str = "data",
    payload: dict[str, Any] | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    url = (gas_url or "").strip()
    if not url:
        return {"ok": False, "skipped": True, "reason": "gas_url not configured"}
    if not url.startswith(("https://", "http://")):
        return {"ok": False, "error": "Invalid gas_url scheme"}

    try:
        if action in ("health", "data") and payload is None:
            sep = "&" if "?" in url else "?"
            req = Request(f"{url}{sep}action={action}", method="GET")
        else:
            body = json.dumps({"action": action, **(payload or {})}).encode("utf-8")
            req = Request(
                url,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
        return {"ok": False, "error": "Unexpected non-object response from GAS Web App"}
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


def _run_gdrive(args: list[str], *, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["gdrive", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=True,
    )


def _gdrive_info(file_id: str) -> dict[str, Any] | None:
    try:
        res = _run_gdrive(["readonly", "info", file_id, "--json"], timeout=60)
        data = json.loads(res.stdout)
        return data if isinstance(data, dict) else None
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
        return None


def _discover_drive_file(title: str, expected_mime: str, folder_id: str) -> str:
    """Duplicate-safe Drive discovery by exact title + non-trashed + mimeType + parent folder."""
    try:
        res = _run_gdrive(["readonly", "search", "--name-exact", title, "--json"], timeout=60)
        items = json.loads(res.stdout)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
        return ""
    if not isinstance(items, list):
        return ""

    matches: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("trashed"):
            continue
        if item.get("mimeType") != expected_mime:
            continue
        fid = str(item.get("id") or "").strip()
        if not fid:
            continue
        if "parents" in item:
            parents = item.get("parents") or []
        else:
            info = _gdrive_info(fid)
            parents = (info or {}).get("parents") or []
        if folder_id and folder_id not in parents:
            continue
        matches.append(item)

    if not matches:
        return ""
    matches.sort(key=lambda x: str(x.get("modifiedTime") or ""), reverse=True)
    return str(matches[0].get("id") or "").strip()


def _verify_owner_only_permissions(file_ids: list[str]) -> tuple[bool, str]:
    for fid in file_ids:
        if not fid:
            continue
        try:
            res = _run_gdrive(["readonly", "permissions", fid, "--json"], timeout=60)
            perms = json.loads(res.stdout)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError, OSError) as exc:
            return False, f"Failed checking permissions for {fid}: {exc}"
        if not isinstance(perms, list) or not perms:
            return False, f"Empty or invalid permissions list for {fid}"
        for p in perms:
            if not isinstance(p, dict):
                return False, f"Invalid permission entry on {fid}"
            email = str(p.get("emailAddress") or "").strip().lower()
            role = str(p.get("role") or "").strip().lower()
            ptype = str(p.get("type") or "").strip().lower()
            if email != OWNER_EMAIL or role != "owner" or ptype != "user":
                return False, (
                    f"Unexpected permission on {fid}: email={email!r}, role={role!r}, type={ptype!r}"
                )
    return True, ""


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    _atomic_write_text(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def _build_summary_dict(
    active: list[dict[str, Any]],
    archive: list[dict[str, Any]],
    listings: list[dict[str, Any]],
    last_run: dict[str, Any],
    cfg: dict[str, Any],
    *,
    sync_source: str = "backend_sync",
) -> dict[str, Any]:
    all_rows = active + archive
    all_n = len(all_rows)
    all_screens = sum(1 for r in all_rows if STAGE_ORDER.get(str(r.get("highest_stage") or "applied"), 1) >= 2)
    screen_rate = round(100.0 * all_screens / all_n, 1) if all_n else 0.0
    by_status = {
        s: sum(1 for r in active if r.get("status") == s)
        for s in ("saved", "applied", "screen", "technical", "final", "offer")
        if any(r.get("status") == s for r in active)
    }
    ts_iso = now_aedt_iso()
    return {
        "today": today_aedt().isoformat(),
        "generated": datetime.now(AEDT_TZ).strftime("%d %b %Y %H:%M"),
        "active_count": str(len(active)),
        "archived_count": str(len(archive)),
        "listings_count": str(len(listings)),
        "screen_rate_pct": str(screen_rate),
        "all_time_n": str(all_n),
        "all_time_screens": str(all_screens),
        "by_status_json": json.dumps(by_status, ensure_ascii=False),
        "last_run_date": str(last_run.get("date") or ""),
        "sheet_id": str(cfg.get("sheet_id") or ""),
        "doc_id": str(cfg.get("doc_id") or ""),
        "drive_html_id": str(cfg.get("drive_html_id") or DRIVE_HTML_ID),
        "sync_source": sync_source,
        "updated_at": ts_iso,
    }


def _upload_or_update_drive_workspace_file(
    *,
    existing_id: str,
    local_path: Path,
    title: str,
    target_mime: str,
    folder_id: str,
) -> str:
    if not existing_id:
        res = _run_gdrive(
            [
                "mutate",
                "upload",
                str(local_path),
                "--mime-type",
                target_mime,
                "--parent",
                folder_id,
                "--json",
            ],
            timeout=120,
        )
        uploaded = json.loads(res.stdout)
        fid = str(uploaded.get("id") or "").strip()
        if not fid:
            raise RuntimeError(f"gdrive mutate upload returned no id for {title}")
        if str(uploaded.get("name") or "") != title:
            _run_gdrive(["mutate", "rename", fid, title], timeout=60)
        return fid

    _run_gdrive(["mutate", "update", existing_id, str(local_path)], timeout=120)
    info = _gdrive_info(existing_id)
    if info and info.get("mimeType") and info.get("mimeType") != target_mime:
        raise RuntimeError(
            f"Drive file {existing_id} mimeType drifted to {info.get('mimeType')!r}, expected {target_mime!r}"
        )
    return existing_id


def sync_backend(
    root: Path | str,
    *,
    pull_remote: bool = True,
    push_drive: bool = True,
    push_html: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Pull/merge remote Sheet (+ optional GAS), validate R3, and push Sheet + Doc + HTML to Drive."""
    root_path = Path(root).resolve()
    data_dir = root_path / "data"
    apps_path = data_dir / "applications.jsonl"
    arch_path = data_dir / "archive.jsonl"
    listings_path = data_dir / "listings.json"
    last_run_path = data_dir / "last_run.json"

    cfg = load_gas_config(root_path)
    has_gdrive = bool(shutil.which("gdrive"))
    merged_stats = {"created": 0, "updated": 0, "archived": 0, "restored": 0, "skipped_stale": 0}

    result: dict[str, Any] = {
        "ok": True,
        "sheet_id": str(cfg.get("sheet_id") or ""),
        "sheet_url": str(cfg.get("sheet_url") or ""),
        "doc_id": str(cfg.get("doc_id") or ""),
        "doc_url": str(cfg.get("doc_url") or ""),
        "drive_html_id": str(cfg.get("drive_html_id") or DRIVE_HTML_ID),
        "permissions_ok": False,
        "merged": merged_stats,
        "error": "",
    }

    folder_id = str(cfg.get("drive_folder_id") or DRIVE_FOLDER_ID)
    sheet_title = str(cfg.get("sheet_title") or SHEET_TITLE)
    doc_title = str(cfg.get("doc_title") or DOC_TITLE)
    drive_html_id = str(cfg.get("drive_html_id") or DRIVE_HTML_ID)

    # Step 2: Duplicate-safe Drive discovery when IDs are missing
    if has_gdrive:
        if not cfg.get("sheet_id"):
            found_sheet = _discover_drive_file(sheet_title, SHEET_MIME, folder_id)
            if found_sheet:
                cfg["sheet_id"] = found_sheet
                cfg["sheet_url"] = f"https://docs.google.com/spreadsheets/d/{found_sheet}/edit"
        if not cfg.get("doc_id"):
            found_doc = _discover_drive_file(doc_title, DOC_MIME, folder_id)
            if found_doc:
                cfg["doc_id"] = found_doc
                cfg["doc_url"] = f"https://docs.google.com/document/d/{found_doc}/edit"

    active = _read_jsonl(apps_path)
    archive = _read_jsonl(arch_path)
    listings: list[dict[str, Any]] = []
    if listings_path.exists():
        try:
            raw_listings = json.loads(listings_path.read_text(encoding="utf-8"))
            if isinstance(raw_listings, list):
                listings = raw_listings
        except (json.JSONDecodeError, OSError):
            listings = []

    last_run: dict[str, Any] = {}
    if last_run_path.exists():
        try:
            raw_lr = json.loads(last_run_path.read_text(encoding="utf-8"))
            if isinstance(raw_lr, dict):
                last_run = raw_lr
        except (json.JSONDecodeError, OSError):
            last_run = {}

    # Step 3: Pull remote Sheet & optional GAS Web App data and merge
    if pull_remote:
        if cfg.get("sheet_id") and has_gdrive:
            try:
                with tempfile.TemporaryDirectory() as tmpdir:
                    exp_path = Path(tmpdir) / "remote_sheet.xlsx"
                    _run_gdrive(
                        ["readonly", "export", str(cfg["sheet_id"]), str(exp_path), "--format", "xlsx"],
                        timeout=120,
                    )
                    wb = parse_workbook_bytes(exp_path.read_bytes())
                rem_pipeline = wb.get("Pipeline") or []
                rem_archive = wb.get("Archive") or []
                active, archive, m_stats = merge_remote_applications(
                    active, archive, rem_pipeline, rem_archive
                )
                for k, v in m_stats.items():
                    merged_stats[k] = merged_stats.get(k, 0) + v
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, zipfile.BadZipFile, OSError, ET.ParseError) as exc:
                result["ok"] = False
                result["error"] = f"Remote Sheet pull failed: {exc}"
                result["sheet_id"] = str(cfg.get("sheet_id") or "")
                result["sheet_url"] = str(cfg.get("sheet_url") or "")
                result["doc_id"] = str(cfg.get("doc_id") or "")
                result["doc_url"] = str(cfg.get("doc_url") or "")
                return result

        if cfg.get("gas_url"):
            gas_resp = sync_with_gas_webapp(str(cfg["gas_url"]), action="data")
            if gas_resp.get("ok") and isinstance(gas_resp.get("active"), list):
                active, archive, g_stats = merge_remote_applications(
                    active, archive, gas_resp["active"], []
                )
                for k, v in g_stats.items():
                    merged_stats[k] = merged_stats.get(k, 0) + v

        if not dry_run and any(
            merged_stats.get(k, 0) > 0 for k in ("created", "updated", "archived", "restored")
        ):
            _write_jsonl(apps_path, active)
            _write_jsonl(arch_path, archive)

    # Step 4: Build 4-tab .xlsx and Doc HTML + pre-upload R3 guardrail validation
    summary = _build_summary_dict(active, archive, listings, last_run, cfg)
    state_for_doc = {
        "today": today_aedt().isoformat(),
        "generated": summary["generated"],
        "active": active,
        "archive": archive,
        "archived": len(archive),
        "listings": listings,
        "metrics": _compute_metrics_fallback(active + archive),
        "last_run": last_run,
    }
    doc_html = render_pipeline_doc_html(state_for_doc, cfg)
    xlsx_bytes = build_workbook_bytes(active, archive, listings, summary, cfg)

    r3_violations = _validate_r3_text_and_rows(
        doc_html=doc_html,
        active=active,
        listings=listings,
    )
    if r3_violations:
        result["ok"] = False
        result["error"] = f"R3 guardrail violation: {'; '.join(r3_violations[:5])}"
        return result

    # Step 5: Push to Drive
    if push_drive and not dry_run:
        if not has_gdrive:
            result["ok"] = False
            result["error"] = "gdrive CLI not found"
            return result

        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_xlsx = Path(tmpdir) / f"{sheet_title}.xlsx"
                tmp_doc = Path(tmpdir) / f"{doc_title}.html"
                tmp_xlsx.write_bytes(xlsx_bytes)
                tmp_doc.write_text(doc_html, encoding="utf-8")

                sheet_id = _upload_or_update_drive_workspace_file(
                    existing_id=str(cfg.get("sheet_id") or ""),
                    local_path=tmp_xlsx,
                    title=sheet_title,
                    target_mime=SHEET_MIME,
                    folder_id=folder_id,
                )
                cfg["sheet_id"] = sheet_id
                cfg["sheet_url"] = f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit"

                doc_id = _upload_or_update_drive_workspace_file(
                    existing_id=str(cfg.get("doc_id") or ""),
                    local_path=tmp_doc,
                    title=doc_title,
                    target_mime=DOC_MIME,
                    folder_id=folder_id,
                )
                cfg["doc_id"] = doc_id
                cfg["doc_url"] = f"https://docs.google.com/document/d/{doc_id}/edit"

            if push_html:
                cc_file = root_path / "app" / "command_center.html"
                if cc_file.exists():
                    _run_gdrive(
                        ["mutate", "update", drive_html_id, str(cc_file), "--mime-type", "text/html"],
                        timeout=120,
                    )

            perms_ok, perms_err = _verify_owner_only_permissions(
                [drive_html_id, str(cfg["sheet_id"]), str(cfg["doc_id"])]
            )
            result["permissions_ok"] = perms_ok
            if not perms_ok:
                result["ok"] = False
                result["error"] = perms_err
            # Only stamp a completed sync when the push fully succeeded AND the
            # owner-only permissions invariant was verified. A failed or unverified
            # permissions check must never be recorded as a clean sync.
            if result["ok"]:
                cfg["last_backend_sync"] = now_aedt_iso()
            save_gas_config(root_path, cfg)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, json.JSONDecodeError, RuntimeError, OSError) as exc:
            result["ok"] = False
            result["error"] = str(exc)

    result["sheet_id"] = str(cfg.get("sheet_id") or "")
    result["sheet_url"] = str(cfg.get("sheet_url") or "")
    result["doc_id"] = str(cfg.get("doc_id") or "")
    result["doc_url"] = str(cfg.get("doc_url") or "")
    result["drive_html_id"] = drive_html_id
    return result


def install_launchd(root: Path | str = ROOT) -> dict[str, Any]:
    root_path = Path(root).resolve()
    src = root_path / "deploy" / "launchd" / f"{LAUNCHD_LABEL}.plist"
    if not src.exists():
        raise FileNotFoundError(f"Launchd plist template not found: {src}")
    dest_dir = Path.home() / "Library" / "LaunchAgents"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{LAUNCHD_LABEL}.plist"
    shutil.copy2(src, dest)
    subprocess.run(["launchctl", "unload", str(dest)], capture_output=True, text=True, check=False)
    subprocess.run(["launchctl", "load", str(dest)], capture_output=True, text=True, check=True)
    return {"ok": True, "installed": str(dest)}


def uninstall_launchd() -> dict[str, Any]:
    dest = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
    if dest.exists():
        subprocess.run(["launchctl", "unload", str(dest)], capture_output=True, text=True, check=False)
        dest.unlink()
        return {"ok": True, "removed": str(dest)}
    return {"ok": True, "removed": None, "reason": "not installed"}


def main() -> int:
    ap = argparse.ArgumentParser(description="Dual Google Sheet + Google Doc backend sync")
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--sync", action="store_true", help="Run Sheet + Doc + HTML sync")
    ap.add_argument("--dry-run", action="store_true", help="Validate & merge in-memory without writing Drive")
    ap.add_argument("--no-pull", action="store_true", help="Skip pulling remote Sheet before pushing")
    ap.add_argument("--no-push", action="store_true", help="Skip pushing Sheet/Doc to Drive")
    ap.add_argument("--no-html", action="store_true", help="Skip pushing command_center.html to Drive")
    ap.add_argument("--install-launchd", action="store_true", help="Install daily launchd job into ~/Library/LaunchAgents")
    ap.add_argument("--uninstall-launchd", action="store_true", help="Uninstall daily launchd job")
    args = ap.parse_args()

    if args.install_launchd:
        print(json.dumps(install_launchd(args.root), indent=2))
        return 0
    if args.uninstall_launchd:
        print(json.dumps(uninstall_launchd(), indent=2))
        return 0

    res = sync_backend(
        args.root,
        pull_remote=not args.no_pull,
        push_drive=not args.no_push,
        push_html=not args.no_html,
        dry_run=args.dry_run,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
