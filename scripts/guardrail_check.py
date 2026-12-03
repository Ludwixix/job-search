#!/usr/bin/env python3
"""Deterministic R2 guardrail validator for the Job Command Center.

Validates:
  - app/template.html
  - app/command_center.html (including embedded S JSON and required markers, while stripping PDFS base64 payloads)
  - data/listings.json
  - data/applications.jsonl
  - resumes/ready_pdfs/*.pdf (via pure-stdlib zlib + per-font ToUnicode CMap extraction)

CLI:
    python3 scripts/guardrail_check.py [--root /path/to/repo]
Exit codes:
    0 if all checks pass, 1 if any violations are found.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import zlib
from pathlib import Path
from typing import Any

# Forbidden literal patterns across UI, templates, listings, applications, and ready PDFs.
FORBIDDEN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("AZ-104", re.compile(r"\bAZ-104\b", re.I)),
    ("RSA", re.compile(r"\bRSA\b")),
    ("WWCC", re.compile(r"\bWWCC\b", re.I)),
    ("[CONFIRM]", re.compile(r"\[CONFIRM\]", re.I)),
    ("over 8 years", re.compile(r"\bover\s+8\s+years\b", re.I)),
    ("8+ years", re.compile(r"\b8\+\s*years\b", re.I)),
]

HOSPITALITY_RE = re.compile(
    r"\b(hospitality|entrec[ôo]te|barista|bartender|waiter|waitress|"
    r"sommelier|bistro|restaurant|cafe|kitchen\s+hand|chef|cook)\b",
    re.I,
)

CASUAL_WORD_RE = re.compile(r"\bcasual\b", re.I)
HOURLY_RATE_RE = re.compile(
    r"\$(\d+(?:\.\d+)?)(?:\s*[–\-to]+\s*\$?(\d+(?:\.\d+)?))?\s*"
    r"(?:/\s*(?:hr|hour)|per\s+(?:hr|hour)|hourly)",
    re.I,
)
CASUAL_FLOOR = 33.05

LOCALHOST_URL_RE = re.compile(
    r"(?:https?://(?:localhost|127\.0\.0\.1)|\blocalhost:\d+|\b127\.0\.0\.1:\d+)",
    re.I,
)

GMAIL_MUTATION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("gmail mutate", re.compile(r"\bgmail\s+mutate\b|['\"]gmail['\"]\s*,\s*['\"]mutate['\"]", re.I)),
    ("sendEmail", re.compile(r"\bsendEmail\s*\(")),
    ("createDraft", re.compile(r"\bcreateDraft\s*\(")),
    ("moveToTrash", re.compile(r"\bmove(?:Thread|Message)?s?ToTrash\s*\(")),
    ("deleteMessage", re.compile(r"\bdeleteMessage\s*\(")),
    ("trashMessage", re.compile(r"\btrashMessage\s*\(")),
    ("label mutation", re.compile(r"\b(?:add|remove|create|delete)Label\w*\s*\(")),
    ("gmail archive", re.compile(r"\b(?:GmailApp|Gmail\.Users(?:\.\w+)*)\.move(?:Threads|Messages)?ToArchive\s*\(")),
]

_SECRET_CFG_KEYS = {
    "passphrase",
    "password",
    "secret",
    "token",
    "oauth",
    "refresh_token",
    "access_token",
    "private_key",
    "api_key",
    "jcc_passphrase",
}

# Anti-AI-Slop patterns (from 2026 AU recruitment research: 49-62% hiring managers
# reject suspected unpersonalized AI text containing stock LLM openers/buzzwords).
AI_SLOP_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("stock opener: writing to express", re.compile(r"\bi\s+am\s+writing\s+to\s+express\s+my\b", re.I)),
    ("stock opener: fast-paced digital landscape", re.compile(r"\bin\s+today'?s\s+fast[- ]paced\b", re.I)),
    ("buzzword: synergistic/synergised", re.compile(r"\bsynerg(?:istic|is(?:e|ed|es|ing)|iz(?:e|ed|es|ing))\b", re.I)),
    ("buzzword: results-driven professional", re.compile(r"\bresults[- ]driven\s+professional\b", re.I)),
    ("buzzword: proven track record of excellence", re.compile(r"\bproven\s+track\s+record\s+of\s+excellence\b", re.I)),
    ("buzzword: dynamic self-starter", re.compile(r"\bdynamic\s+self[- ]starter\b", re.I)),
    ("buzzword: hit the ground running", re.compile(r"\bhit\s+the\s+ground\s+running\b", re.I)),
    ("buzzword: spearheaded", re.compile(r"\bspearheaded\b", re.I)),
    ("buzzword: leveraged", re.compile(r"\bleveraged\b", re.I)),
    ("buzzword: championed", re.compile(r"\bchampioned\b", re.I)),
    ("buzzword: passionate about driving", re.compile(r"\bpassionate\s+about\s+driving\b", re.I)),
    ("formulaic contrast: not only ... but also", re.compile(r"\bnot\s+only\s+did\s+i\b.{1,120}\bbut\s+i\s+also\b", re.I | re.S)),
]


def scan_ai_slop(text: str) -> list[str]:
    """Return list of Anti-AI-Slop phrase/pattern hits found in draft text."""
    if not text:
        return []
    hits: list[str] = []
    for label, rx in AI_SLOP_PATTERNS:
        m = rx.search(text)
        if m:
            hits.append(f"{label} ('{m.group(0).strip()}')")
    return hits


def _decode_utf16_hex(hex_str: str) -> str:
    cleaned = re.sub(r"\s+", "", hex_str)
    if not cleaned:
        return ""
    if len(cleaned) % 2 == 1:
        cleaned = "0" + cleaned
    raw = bytes.fromhex(cleaned)
    if len(raw) >= 2 and len(raw) % 2 == 0:
        try:
            return raw.decode("utf-16-be")
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1", errors="replace")


def _parse_tounicode_cmap(cmap_bytes: bytes) -> tuple[dict[str, str], int]:
    """Parse a ToUnicode CMap stream into ({hex_code_upper: unicode_str}, code_hex_len)."""
    text = cmap_bytes.decode("latin-1", errors="replace")
    mapping: dict[str, str] = {}
    code_hex_len = 4

    for block in re.finditer(r"beginbfchar(.*?)endbfchar", text, re.S):
        for pair in re.finditer(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block.group(1)):
            src = pair.group(1).upper()
            code_hex_len = max(2, len(src))
            mapping[src] = _decode_utf16_hex(pair.group(2))

    for block in re.finditer(r"beginbfrange(.*?)endbfrange", text, re.S):
        body = block.group(1)
        # Array form: <srcLo> <srcHi> [<dst1> <dst2> ...]
        for m in re.finditer(
            r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\[([^\]]+)\]", body, re.S
        ):
            src_lo_hex = m.group(1).upper()
            src_hi_hex = m.group(2).upper()
            width = len(src_lo_hex)
            code_hex_len = max(2, width)
            lo = int(src_lo_hex, 16)
            hi = int(src_hi_hex, 16)
            dsts = re.findall(r"<([0-9A-Fa-f]+)>", m.group(3))
            for idx, dst_hex in enumerate(dsts):
                code = lo + idx
                if code > hi:
                    break
                mapping[f"{code:0{width}X}"] = _decode_utf16_hex(dst_hex)

        # Scalar form: <srcLo> <srcHi> <dstStart>
        body_no_arr = re.sub(
            r"<[0-9A-Fa-f]+>\s*<[0-9A-Fa-f]+>\s*\[[^\]]+\]", "", body, flags=re.S
        )
        for m in re.finditer(
            r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", body_no_arr
        ):
            src_lo_hex = m.group(1).upper()
            src_hi_hex = m.group(2).upper()
            dst_hex = m.group(3).upper()
            width = len(src_lo_hex)
            code_hex_len = max(2, width)
            lo = int(src_lo_hex, 16)
            hi = int(src_hi_hex, 16)
            dst_start = int(dst_hex, 16)
            dst_width = len(dst_hex)
            for offset in range(hi - lo + 1):
                cur_src = f"{lo + offset:0{width}X}"
                cur_dst = f"{dst_start + offset:0{dst_width}X}"
                mapping[cur_src] = _decode_utf16_hex(cur_dst)

    return mapping, code_hex_len


def _decompress_obj_stream(obj_body: bytes) -> bytes | None:
    m = re.search(rb"stream\r?\n(.*?)\r?\n?endstream", obj_body, re.S)
    if not m:
        return None
    raw = m.group(1)
    header = obj_body[: m.start()]
    if b"/FlateDecode" in header:
        try:
            return zlib.decompress(raw)
        except zlib.error:
            return None
    return raw


def _decode_pdf_literal(s: str) -> str:
    out: list[str] = []
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n:
            nxt = s[i + 1]
            if nxt in "()\\":
                out.append(nxt)
                i += 2
            elif nxt == "n":
                out.append("\n")
                i += 2
            elif nxt == "r":
                out.append("\r")
                i += 2
            elif nxt == "t":
                out.append("\t")
                i += 2
            elif nxt in "01234567":
                oct_digits = s[i + 1 : i + 4]
                m = re.match(r"[0-7]{1,3}", oct_digits)
                if m:
                    out.append(chr(int(m.group(0), 8)))
                    i += 1 + len(m.group(0))
                else:
                    out.append(nxt)
                    i += 2
            else:
                out.append(nxt)
                i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _decode_hex_with_cmap(hex_str: str, cmap: dict[str, str], code_hex_len: int) -> str:
    cleaned = re.sub(r"\s+", "", hex_str).upper()
    if not cleaned:
        return ""
    if cmap:
        step = code_hex_len if len(cleaned) % code_hex_len == 0 else (4 if len(cleaned) % 4 == 0 else 2)
        parts: list[str] = []
        for i in range(0, len(cleaned) - step + 1, step):
            code = cleaned[i : i + step]
            if code in cmap:
                parts.append(cmap[code])
        if parts:
            return "".join(parts)
    # Fallback ASCII/Latin-1 if no cmap match
    if len(cleaned) % 2 == 1:
        cleaned = "0" + cleaned
    try:
        raw = bytes.fromhex(cleaned)
        return "".join(chr(b) if 32 <= b < 127 else "" for b in raw)
    except ValueError:
        return ""


def _tokenize_content_text(
    stream_bytes: bytes,
    font_cmaps: dict[str, tuple[dict[str, str], int]],
    fallback_cmap: tuple[dict[str, str], int],
) -> str:
    text = stream_bytes.decode("latin-1", errors="replace")
    # Match font switches (/F1 size Tf), hex strings (<...>), literal strings ((...)),
    # positioning operators (dx dy Td/TD), or line/block breaks (Tm, T*, ET).
    token_re = re.compile(
        r"(/F[\w.-]+)\s+([\d.]+)\s+Tf"
        r"|<([0-9A-Fa-f\s]+)>"
        r"|\(((?:\\.|[^\\()])*)\)"
        r"|([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s+T[dD]"
        r"|\b(Tm|T\*|ET)\b"
    )
    active_cmap, active_len = fallback_cmap
    chunks: list[str] = []
    for m in token_re.finditer(text):
        font_name, _fsize, hex_tok, lit_tok, td_dx, td_dy, blk_op = (
            m.group(1),
            m.group(2),
            m.group(3),
            m.group(4),
            m.group(5),
            m.group(6),
            m.group(7),
        )
        if font_name:
            fname = font_name[1:]
            if fname in font_cmaps:
                active_cmap, active_len = font_cmaps[fname]
        elif hex_tok is not None:
            decoded = _decode_hex_with_cmap(hex_tok, active_cmap, active_len)
            if decoded:
                chunks.append(decoded)
        elif lit_tok is not None:
            decoded = _decode_pdf_literal(lit_tok)
            if decoded:
                chunks.append(decoded)
        elif td_dy is not None:
            # Only insert whitespace on vertical movement (line break); inline glyphs rely on space glyphs
            if abs(float(td_dy)) > 0.5 and chunks and not chunks[-1].endswith((" ", "\n")):
                chunks.append(" ")
        elif blk_op is not None:
            if chunks and not chunks[-1].endswith((" ", "\n")):
                chunks.append("\n" if blk_op == "ET" else " ")
    return re.sub(r"[ \t]+", " ", "".join(chunks)).strip()


def extract_pdf_text(pdf_bytes: bytes) -> str:
    """Extract text from PDF bytes using pure-stdlib zlib + per-font ToUnicode CMap decoding."""
    objs: dict[int, bytes] = {}
    for m in re.finditer(rb"(\d+)\s+\d+\s+obj\b(.*?)\bendobj", pdf_bytes, re.S):
        objs[int(m.group(1))] = m.group(2)

    # 1. Parse all ToUnicode CMap streams
    cmaps_by_obj: dict[int, tuple[dict[str, str], int]] = {}
    merged_cmap: dict[str, str] = {}
    merged_len = 4
    for obj_num, body in objs.items():
        if b"beginbfchar" in body or b"beginbfrange" in body:
            stream = _decompress_obj_stream(body) or body
        else:
            stream = _decompress_obj_stream(body)
        if stream and (b"beginbfchar" in stream or b"beginbfrange" in stream):
            cmap, clen = _parse_tounicode_cmap(stream)
            if cmap:
                cmaps_by_obj[obj_num] = (cmap, clen)
                merged_cmap.update(cmap)
                merged_len = clen

    # 2. Map font object -> ToUnicode CMap
    font_obj_to_cmap: dict[int, tuple[dict[str, str], int]] = {}
    for obj_num, body in objs.items():
        tu_m = re.search(rb"/ToUnicode\s+(\d+)\s+\d+\s+R", body)
        if tu_m:
            tu_ref = int(tu_m.group(1))
            if tu_ref in cmaps_by_obj:
                font_obj_to_cmap[obj_num] = cmaps_by_obj[tu_ref]
        # Also handle DescendantFonts (Type0 -> CIDFont -> ToUnicode if on Type0)
        df_m = re.search(rb"/DescendantFonts\s*\[\s*(\d+)\s+\d+\s+R", body)
        if df_m and obj_num in font_obj_to_cmap:
            font_obj_to_cmap[int(df_m.group(1))] = font_obj_to_cmap[obj_num]

    # 3. Map page / resource /Font dictionaries -> {font_alias: cmap}
    def _extract_font_dict(res_bytes: bytes) -> dict[str, tuple[dict[str, str], int]]:
        fmap: dict[str, tuple[dict[str, str], int]] = {}
        # Inline /Font << /F1 5 0 R ... >>
        fm = re.search(rb"/Font\s*<<(.*?)>>", res_bytes, re.S)
        if fm:
            for ref in re.finditer(rb"/(F[\w.-]+)\s+(\d+)\s+\d+\s+R", fm.group(1)):
                fobj = int(ref.group(2))
                if fobj in font_obj_to_cmap:
                    fmap[ref.group(1).decode("latin-1")] = font_obj_to_cmap[fobj]
        # Indirect /Font 12 0 R
        fm_ref = re.search(rb"/Font\s+(\d+)\s+\d+\s+R", res_bytes)
        if fm_ref:
            fdict_bytes = objs.get(int(fm_ref.group(1)), b"")
            for ref in re.finditer(rb"/(F[\w.-]+)\s+(\d+)\s+\d+\s+R", fdict_bytes):
                fobj = int(ref.group(2))
                if fobj in font_obj_to_cmap:
                    fmap[ref.group(1).decode("latin-1")] = font_obj_to_cmap[fobj]
        return fmap

    # Map content stream object numbers to their owning page/xobject font maps
    content_to_fonts: dict[int, dict[str, tuple[dict[str, str], int]]] = {}
    for obj_num, body in objs.items():
        if b"/Type /Page" in body or b"/Type/Page" in body or b"/Subtype /Form" in body:
            if b"/Type /Pages" in body or b"/Type/Pages" in body:
                continue
            res_bytes = body
            res_ref = re.search(rb"/Resources\s+(\d+)\s+\d+\s+R", body)
            if res_ref:
                res_bytes = objs.get(int(res_ref.group(1)), body)
            fmap = _extract_font_dict(res_bytes)
            if b"/Subtype /Form" in body:
                content_to_fonts[obj_num] = fmap
            cm_single = re.search(rb"/Contents\s+(\d+)\s+\d+\s+R", body)
            if cm_single:
                content_to_fonts[int(cm_single.group(1))] = fmap
            cm_arr = re.search(rb"/Contents\s*\[(.*?)\]", body, re.S)
            if cm_arr:
                for ref in re.finditer(rb"(\d+)\s+\d+\s+R", cm_arr.group(1)):
                    content_to_fonts[int(ref.group(1))] = fmap

    # Fallback: global alias map if any content stream was unlinked
    global_alias_cmaps: dict[str, tuple[dict[str, str], int]] = {}
    for fmap in content_to_fonts.values():
        global_alias_cmaps.update(fmap)

    extracted_parts: list[str] = []
    for obj_num, body in objs.items():
        stream = _decompress_obj_stream(body)
        if not stream:
            continue
        if b"beginbfchar" in stream or b"beginbfrange" in stream:
            continue
        if b"Tj" in stream or b"TJ" in stream or b"BT" in stream:
            fmap = content_to_fonts.get(obj_num) or global_alias_cmaps
            part = _tokenize_content_text(stream, fmap, (merged_cmap, merged_len))
            if part:
                extracted_parts.append(part)

    return "\n".join(extracted_parts)


def _scan_forbidden(text: str, source: str, violations: list[str]) -> None:
    for label, pattern in FORBIDDEN_PATTERNS:
        m = pattern.search(text)
        if m:
            violations.append(f"{source}: forbidden token {label!r} matched ({m.group(0)!r})")


def _scan_hospitality(text: str, source: str, violations: list[str]) -> None:
    m = HOSPITALITY_RE.search(text)
    if m:
        violations.append(f"{source}: hospitality keyword matched ({m.group(0)!r})")


def _scan_localhost_urls(text: str, source: str, violations: list[str]) -> None:
    m = LOCALHOST_URL_RE.search(text)
    if m:
        violations.append(f"{source}: localhost URL matched ({m.group(0)!r})")


def _strip_comments_for_static_scan(text: str, *, is_js: bool) -> str:
    cleaned = re.sub(r"/\*.*?\*/", "", text, flags=re.S) if is_js else text
    comment_prefix = "//" if is_js else "#"
    lines = [
        ln for ln in cleaned.splitlines()
        if not ln.lstrip().startswith(comment_prefix)
    ]
    return "\n".join(lines)


def _scan_gmail_readonly(script_path: Path, rel_label: str, violations: list[str]) -> None:
    raw = script_path.read_text(encoding="utf-8")
    code = _strip_comments_for_static_scan(raw, is_js=script_path.suffix == ".gs")
    for label, pattern in GMAIL_MUTATION_PATTERNS:
        m = pattern.search(code)
        if m:
            violations.append(f"{rel_label}: disallowed Gmail mutation {label!r} ({m.group(0)!r})")


def _get_passphrase(root_path: Path) -> str:
    pw = os.environ.get("JCC_PASSPHRASE", "").strip()
    if pw:
        return pw
    pw_file = root_path / "data" / ".jcc_passphrase"
    if pw_file.exists():
        return pw_file.read_text(encoding="utf-8").strip()
    return ""


def _decrypt_protected_html(prot_path: Path, passphrase: str) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    prot_html = prot_path.read_text(encoding="utf-8")
    m = re.search(r'const D=\{s:"([^"]+)",i:"([^"]+)",c:"([^"]+)",n:(\d+)\};', prot_html)
    if not m:
        raise ValueError("Encrypted payload D not found")
    salt = base64.b64decode(m.group(1))
    iv = base64.b64decode(m.group(2))
    ct = base64.b64decode(m.group(3))
    iters = int(m.group(4))
    key = PBKDF2HMAC(hashes.SHA256(), 32, salt, iters).derive(passphrase.encode("utf-8"))
    return AESGCM(key).decrypt(iv, ct, None).decode("utf-8")


def _validate_gas_config(cfg_path: Path, root_path: Path, violations: list[str]) -> None:
    raw = cfg_path.read_text(encoding="utf-8")
    try:
        cfg = json.loads(raw)
    except json.JSONDecodeError as exc:
        violations.append(f"data/gas_config.json: invalid JSON ({exc})")
        return
    if not isinstance(cfg, dict):
        violations.append("data/gas_config.json: must be a JSON object")
        return
    for k in cfg:
        kl = str(k).strip().lower()
        if kl in _SECRET_CFG_KEYS or any(tok in kl for tok in ("secret", "passphrase", "password", "token")):
            violations.append(f"data/gas_config.json: disallowed secret key {k!r}")
    pw = _get_passphrase(root_path)
    if len(pw) >= 6 and pw in raw:
        violations.append("data/gas_config.json: passphrase leaked in config")
    _scan_forbidden(raw, "data/gas_config.json", violations)
    _scan_localhost_urls(raw, "data/gas_config.json", violations)


def _is_broad_search_url(url: str) -> bool:
    u = str(url or "").strip().lower()
    if not u:
        return False
    if "seek.com" in u and not re.search(r"seek\.com(?:\.au)?/job/\d+", u):
        return True
    if "/jobs/search" in u:
        return True
    if re.search(r"careers\.vic\.gov\.au/jobs(?:$|[/?#])", u):
        return True
    if re.search(r"ethicaljobs\.com\.au/jobs(?:$|[/?#])", u):
        return True
    if re.search(r"jora\.com/j(?:$|[/?#])", u):
        return True
    if re.search(r"apsjobs\.gov\.au/s/job-search", u):
        return True
    if re.search(r"linkedin\.com/jobs/search", u):
        return True
    if re.search(r"indeed\.com(?:\.au)?/jobs\?", u):
        return True
    if re.search(r"adzuna\.com\.au/search", u):
        return True
    return False


def _scan_casual_pay(record: dict[str, Any], source: str, violations: list[str]) -> None:
    context_text = " ".join(
        str(record.get(k, "") or "") for k in ("type", "pay", "role", "notes")
    )
    if not CASUAL_WORD_RE.search(context_text):
        return
    pay_text = " ".join(str(record.get(k, "") or "") for k in ("pay", "notes"))
    for m in HOURLY_RATE_RE.finditer(pay_text):
        for g in (m.group(1), m.group(2)):
            if g is None:
                continue
            val = float(g)
            if val < CASUAL_FLOOR:
                violations.append(
                    f"{source}: casual hourly rate ${val:.2f}/hr is below Fair Work floor ${CASUAL_FLOOR:.2f}/hr"
                )


def _strip_pdfs_base64(html: str) -> str:
    """Replace base64 values inside /*__PDFS__*/{...} with empty strings so random base64 never causes false positives."""
    marker = "/*__PDFS__*/"
    idx = html.find(marker)
    if idx == -1:
        return html
    start = html.find("{", idx + len(marker))
    if start == -1:
        return html
    # Find matching closing brace for the JSON object
    depth = 0
    in_str = False
    escape = False
    end = -1
    for i in range(start, len(html)):
        ch = html[i]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
    if end == -1:
        return html
    try:
        pdfs_obj = json.loads(html[start:end])
        stripped_keys = json.dumps({k: "" for k in pdfs_obj})
        return html[:start] + stripped_keys + html[end:]
    except json.JSONDecodeError:
        return html


def validate_all(root: Path | str, html_text: str | None = None) -> list[str]:
    """Validate all R2 guardrails across templates, built HTML, listings, applications, and ready PDFs."""
    root_path = Path(root)
    violations: list[str] = []

    # 1. app/template.html
    tmpl_path = root_path / "app" / "template.html"
    if tmpl_path.exists():
        tmpl_text = tmpl_path.read_text(encoding="utf-8")
        _scan_forbidden(tmpl_text, "app/template.html", violations)
        _scan_localhost_urls(tmpl_text, "app/template.html", violations)
    else:
        violations.append("app/template.html: missing file")

    # 2. app/command_center.html (or passed html_text)
    cc_path = root_path / "app" / "command_center.html"
    built_html = html_text if html_text is not None else (
        cc_path.read_text(encoding="utf-8") if cc_path.exists() else None
    )
    if built_html is None:
        violations.append("app/command_center.html: missing file")
    else:
        for marker in ("/*__STATE_START__*/", "/*__STATE_END__*/", "/*__PDFS__*/"):
            if marker not in built_html:
                violations.append(f"app/command_center.html: missing required marker {marker}")

        stripped_html = _strip_pdfs_base64(built_html)
        _scan_forbidden(stripped_html, "app/command_center.html", violations)
        _scan_localhost_urls(stripped_html, "app/command_center.html", violations)

        sm = re.search(r"/\*__STATE_START__\*/(.*?)/\*__STATE_END__\*/", built_html, re.S)
        if not sm:
            violations.append("app/command_center.html: unable to locate embedded state JSON")
        else:
            raw_state = sm.group(1).strip().replace("<\\/", "</")
            try:
                state = json.loads(raw_state)
            except json.JSONDecodeError as exc:
                violations.append(f"app/command_center.html: invalid embedded state JSON ({exc})")
                state = None
            if isinstance(state, dict):
                ab = state.get("answer_bank")
                if ab is not None:
                    ab_json = json.dumps(ab, ensure_ascii=False)
                    _scan_forbidden(ab_json, "S.answer_bank", violations)
                    _scan_hospitality(ab_json, "S.answer_bank", violations)
                for idx, item in enumerate(state.get("listings") or []):
                    lid = item.get("id", f"index-{idx}")
                    item_text = json.dumps(item, ensure_ascii=False)
                    _scan_forbidden(item_text, f"S.listings[{lid}]", violations)
                    _scan_hospitality(
                        " ".join(str(item.get(k, "") or "") for k in ("company", "role", "notes", "gaps")),
                        f"S.listings[{lid}]",
                        violations,
                    )
                    _scan_casual_pay(item, f"S.listings[{lid}]", violations)
                    if _is_broad_search_url(str(item.get("apply_url") or "")):
                        violations.append(f"S.listings[{lid}]: broad search URL disallowed ({item.get('apply_url')})")
                for idx, item in enumerate(state.get("active") or []):
                    aid = item.get("id", f"index-{idx}")
                    item_text = json.dumps(item, ensure_ascii=False)
                    _scan_forbidden(item_text, f"S.active[{aid}]", violations)
                    _scan_hospitality(
                        " ".join(str(item.get(k, "") or "") for k in ("company", "role")),
                        f"S.active[{aid}]",
                        violations,
                    )
                    _scan_casual_pay(item, f"S.active[{aid}]", violations)
                for idx, item in enumerate(state.get("archive_sample") or []):
                    _scan_hospitality(
                        " ".join(str(item.get(k, "") or "") for k in ("company", "role")),
                        f"S.archive_sample[{idx}]",
                        violations,
                    )

    # 3. data/listings.json
    listings_path = root_path / "data" / "listings.json"
    if listings_path.exists():
        try:
            listings_data = json.loads(listings_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            violations.append(f"data/listings.json: invalid JSON ({exc})")
            listings_data = []
        for idx, item in enumerate(listings_data):
            lid = item.get("id", f"index-{idx}")
            _scan_forbidden(json.dumps(item, ensure_ascii=False), f"data/listings.json[{lid}]", violations)
            _scan_hospitality(
                " ".join(str(item.get(k, "") or "") for k in ("company", "role", "notes", "gaps")),
                f"data/listings.json[{lid}]",
                violations,
            )
            if _is_broad_search_url(str(item.get("apply_url") or "")):
                violations.append(f"data/listings.json[{lid}]: broad search URL disallowed ({item.get('apply_url')})")
            _scan_casual_pay(item, f"data/listings.json[{lid}]", violations)
    else:
        violations.append("data/listings.json: missing file")

    # 4. data/applications.jsonl
    apps_path = root_path / "data" / "applications.jsonl"
    if apps_path.exists():
        for line_no, raw in enumerate(apps_path.read_text(encoding="utf-8").splitlines(), 1):
            if not raw.strip():
                continue
            try:
                item = json.loads(raw)
            except json.JSONDecodeError as exc:
                violations.append(f"data/applications.jsonl:{line_no}: invalid JSON ({exc})")
                continue
            aid = item.get("id", f"line-{line_no}")
            _scan_forbidden(raw, f"data/applications.jsonl[{aid}]", violations)
            _scan_hospitality(
                " ".join(str(item.get(k, "") or "") for k in ("company", "role")),
                f"data/applications.jsonl[{aid}]",
                violations,
            )
            _scan_casual_pay(item, f"data/applications.jsonl[{aid}]", violations)
    else:
        violations.append("data/applications.jsonl: missing file")

    # 5. resumes/ready_pdfs/*.pdf
    pdf_dir = root_path / "resumes" / "ready_pdfs"
    if pdf_dir.exists():
        for pdf_path in sorted(pdf_dir.glob("*.pdf")):
            extracted = extract_pdf_text(pdf_path.read_bytes())
            if not extracted.strip():
                violations.append(f"resumes/ready_pdfs/{pdf_path.name}: failed to extract any text")
                continue
            _scan_forbidden(extracted, f"resumes/ready_pdfs/{pdf_path.name}", violations)
            _scan_hospitality(extracted, f"resumes/ready_pdfs/{pdf_path.name}", violations)
    else:
        violations.append("resumes/ready_pdfs: missing directory")

    # 6. Decrypted app/protected/index.html (when built on disk & passphrase available)
    prot_path = root_path / "app" / "protected" / "index.html"
    pw_str = _get_passphrase(root_path)
    if html_text is None and prot_path.exists() and len(pw_str.encode("utf-8")) >= 6:
        try:
            decrypted = _decrypt_protected_html(prot_path, pw_str)
            stripped_prot = _strip_pdfs_base64(decrypted)
            _scan_forbidden(stripped_prot, "app/protected/index.html", violations)
            _scan_localhost_urls(stripped_prot, "app/protected/index.html", violations)
        except Exception as exc:
            violations.append(f"app/protected/index.html: decryption check failed ({exc})")

    # 7. Strictly read-only Gmail static check across pipeline & GAS scripts (conditional on file existence)
    for rel_script in (
        "scripts/gmail_scan.py",
        "scripts/job_scout.py",
        "scripts/refresh.py",
        "scripts/backend_sync.py",
        "scripts/daily_refresh_gas.gs",
    ):
        sp = root_path / rel_script
        if sp.exists():
            _scan_gmail_readonly(sp, rel_script, violations)

    # 8. data/gas_config.json schema & secret hygiene (conditional on existence)
    gas_cfg_path = root_path / "data" / "gas_config.json"
    if gas_cfg_path.exists():
        _validate_gas_config(gas_cfg_path, root_path, violations)

    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description="Deterministic R2 guardrail validator")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Repository root directory",
    )
    parser.add_argument(
        "--check-slop",
        type=Path,
        default=None,
        help="Optional text/markdown file to audit against Anti-AI-Slop patterns",
    )
    args = parser.parse_args()
    if args.check_slop is not None:
        if not args.check_slop.exists():
            print(f"FAIL: file not found: {args.check_slop}", file=sys.stderr)
            return 1
        hits = scan_ai_slop(args.check_slop.read_text(encoding="utf-8", errors="replace"))
        if hits:
            print(f"FAIL: {len(hits)} Anti-AI-Slop hit(s) in {args.check_slop}:", file=sys.stderr)
            for h in hits:
                print(f"  - {h}", file=sys.stderr)
            return 1
        print(f"OK: Anti-AI-Slop check passed ({args.check_slop})")
        return 0
    violations = validate_all(args.root)
    if violations:
        print(f"FAIL: {len(violations)} guardrail violation(s) detected:", file=sys.stderr)
        for v in violations:
            print(f"  - {v}", file=sys.stderr)
        return 1
    pdf_count = len(list((args.root / "resumes" / "ready_pdfs").glob("*.pdf")))
    print(f"OK: all R2 guardrails passed ({pdf_count} PDFs, listings, applications, templates, built HTML)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
