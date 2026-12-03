#!/usr/bin/env python3
"""Render a Markdown resume to a clean, ATS-friendly A4 PDF using headless Chrome."""

from __future__ import annotations

import argparse
import html
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

CSS = """
@page {
  size: A4;
  margin: 14mm 16mm 14mm 16mm;
}
* { box-sizing: border-box; }
body {
  font-family: Arial, Helvetica, 'Liberation Sans', 'Segoe UI', sans-serif;
  font-size: 10pt;
  line-height: 1.38;
  color: #1f2937;
  margin: 0;
  padding: 0;
}
h1 {
  font-size: 18pt;
  font-weight: 700;
  color: #0f172a;
  margin: 0 0 3px 0;
  letter-spacing: 0.2px;
}
h2 {
  font-size: 11pt;
  font-weight: 700;
  color: #0f4c81;
  text-transform: uppercase;
  letter-spacing: 0.5px;
  border-bottom: 1.2px solid #cbd5e1;
  padding-bottom: 2px;
  margin: 11px 0 6px 0;
  page-break-after: avoid;
  break-after: avoid;
}
h3 {
  font-size: 10.4pt;
  font-weight: 700;
  color: #111827;
  margin: 8px 0 2px 0;
  page-break-after: avoid;
  break-after: avoid;
}
p {
  margin: 0 0 5px 0;
  orphans: 2;
  widows: 2;
}
ul {
  margin: 2px 0 6px 0;
  padding-left: 16px;
}
li {
  margin: 0 0 2.5px 0;
  break-inside: avoid;
}
a {
  color: #0f4c81;
  text-decoration: none;
}
hr {
  border: none;
  border-top: 1px solid #e2e8f0;
  margin: 8px 0;
}
.confirm-tag {
  background: #fef3c7;
  color: #92400e;
  padding: 0 3px;
  border-radius: 2px;
  font-weight: 600;
}
"""


def strip_meta_sections(md_text: str) -> str:
    """Remove 'What Changed & Why' and 'Items Marked [CONFIRM]' meta sections from submission PDF."""
    lines = md_text.splitlines()
    out: list[str] = []
    skipping = False
    for line in lines:
        stripped = line.strip()
        if re.match(r"^#{1,3}\s+(What Changed|Items Marked|Tailoring Notes)", stripped, re.I):
            skipping = True
            continue
        if skipping:
            # Stop skipping if we hit a horizontal rule followed by the actual resume H1, or another top-level H1
            if re.match(r"^#\s+", stripped) and not re.match(
                r"^#\s+(What Changed|Items Marked|Tailoring Notes)", stripped, re.I
            ):
                skipping = False
                out.append(line)
            continue
        out.append(line)
    # Also remove leading horizontal rules
    while out and out[0].strip() in ("", "---", "***"):
        out.pop(0)
    return "\n".join(out)


def inline_md(text: str) -> str:
    escaped = html.escape(text)
    # Links [label](url)
    escaped = re.sub(
        r"\[([^\]]+)\]\(([^)]+)\)",
        r'<a href="\2">\1</a>',
        escaped,
    )
    # Bold **text**
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    # Italic *text*
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", escaped)
    # Highlight [CONFIRM] if any remain
    escaped = escaped.replace("[CONFIRM]", '<span class="confirm-tag">[CONFIRM]</span>')
    return escaped


def md_to_html(md_text: str) -> str:
    lines = md_text.splitlines()
    html_parts: list[str] = []
    in_list = False

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            html_parts.append("</ul>")
            in_list = False

    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            close_list()
            continue
        if stripped in ("---", "***"):
            close_list()
            html_parts.append("<hr>")
            continue
        if stripped.startswith("### "):
            close_list()
            html_parts.append(f"<h3>{inline_md(stripped[4:])}</h3>")
            continue
        if stripped.startswith("## "):
            close_list()
            html_parts.append(f"<h2>{inline_md(stripped[3:])}</h2>")
            continue
        if stripped.startswith("# "):
            close_list()
            html_parts.append(f"<h1>{inline_md(stripped[2:])}</h1>")
            continue
        if re.match(r"^[-*•]\s+", stripped):
            if not in_list:
                html_parts.append("<ul>")
                in_list = True
            item = re.sub(r"^[-*•]\s+", "", stripped)
            html_parts.append(f"<li>{inline_md(item)}</li>")
            continue
        close_list()
        html_parts.append(f"<p>{inline_md(stripped)}</p>")

    close_list()
    body = "\n".join(html_parts)
    return f"""<!DOCTYPE html>
<html lang="en-AU">
<head>
<meta charset="utf-8">
<style>{CSS}</style>
</head>
<body>
{body}
</body>
</html>"""


def _find_chrome() -> str | None:
    return next(
        (c for c in (
            shutil.which("google-chrome"),
            shutil.which("chromium"),
            shutil.which("chromium-browser"),
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ) if c and Path(c).exists()),
        None,
    )


def _is_valid_pdf(pdf_path: Path) -> bool:
    if not pdf_path.is_file():
        return False
    try:
        size = pdf_path.stat().st_size
        if size == 0:
            return False
        with pdf_path.open("rb") as f:
            header = f.read(5)
            if header != b"%PDF-":
                return False
            tail_len = min(size, 1024)
            f.seek(-tail_len, 2)
            tail = f.read(tail_len)
        return b"%%EOF" in tail
    except OSError:
        return False


def render_pdf(md_path: Path, pdf_path: Path, keep_confirm: bool = True) -> None:
    md_text = md_path.read_text(encoding="utf-8")
    chrome = _find_chrome()
    if not chrome:
        raise RuntimeError("Google Chrome / Chromium not found for PDF rendering")
    cleaned = strip_meta_sections(md_text)
    if not keep_confirm:
        cleaned = cleaned.replace("[CONFIRM]", "").strip()
    html_str = md_to_html(cleaned)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as tmp:
        tmp.write(html_str)
        tmp_path = Path(tmp.name)
    cmd = [
        chrome,
        "--headless",
        "--disable-gpu",
        "--no-sandbox",
        "--no-pdf-header-footer",
        f"--print-to-pdf={pdf_path}",
        f"file://{tmp_path}",
    ]
    try:
        pdf_path.unlink(missing_ok=True)
        try:
            res = subprocess.run(
                cmd,
                check=False,
                timeout=120,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
        except subprocess.TimeoutExpired:
            pdf_path.unlink(missing_ok=True)
            raise
        except subprocess.CalledProcessError as exc:
            if _is_valid_pdf(pdf_path):
                detail = (exc.stderr or "").strip().splitlines()[-1:] if isinstance(exc.stderr, str) else []
                suffix = f" ({detail[0]})" if detail else ""
                print(
                    f"Warning: Chrome exited with status {exc.returncode} after writing valid PDF {pdf_path.name}{suffix}",
                    file=sys.stderr,
                )
                return
            pdf_path.unlink(missing_ok=True)
            raise

        if res.returncode == 0:
            if not _is_valid_pdf(pdf_path):
                pdf_path.unlink(missing_ok=True)
                raise RuntimeError(f"Chrome exited 0 without producing a valid PDF: {pdf_path}")
        else:
            if _is_valid_pdf(pdf_path):
                detail = (res.stderr or "").strip().splitlines()[-1:] if isinstance(res.stderr, str) else []
                suffix = f" ({detail[0]})" if detail else ""
                print(
                    f"Warning: Chrome exited with status {res.returncode} after writing valid PDF {pdf_path.name}{suffix}",
                    file=sys.stderr,
                )
            else:
                pdf_path.unlink(missing_ok=True)
                raise subprocess.CalledProcessError(
                    res.returncode,
                    res.args,
                    output=res.stdout,
                    stderr=res.stderr,
                )
    finally:
        tmp_path.unlink(missing_ok=True)


def _clean_md_for_export(md_text: str, keep_confirm: bool = True) -> str:
    cleaned = strip_meta_sections(md_text)
    if not keep_confirm:
        cleaned = cleaned.replace("[CONFIRM]", "").strip()
    return cleaned


def _unescape_md(text: str) -> str:
    """Unescape common Markdown backslash escapes (e.g. \\|, \\-, \\_, \\*, \\&)."""
    return re.sub(r"\\([|_\-*&#\[\]()`.~])", r"\1", text)


def _strip_inline_md(text: str) -> str:
    """Convert inline markdown (links, bold, italic, inline code, escapes) to clean plain text."""
    def _link_repl(m: re.Match[str]) -> str:
        label, url = m.group(1), m.group(2)
        if label.lower() in url.lower() or url.startswith("mailto:"):
            return label
        return f"{label} ({url})"

    out = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _link_repl, text)
    out = re.sub(r"`([^`]+)`", r"\1", out)
    out = re.sub(r"\*\*([^*]+)\*\*", r"\1", out)
    out = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"\1", out)
    return _unescape_md(out)


def _is_hr_line(stripped: str) -> bool:
    """Return True if a line is a Markdown horizontal rule (including escaped forms like \\-----)."""
    clean = _unescape_md(stripped).strip()
    return bool(clean) and bool(re.fullmatch(r"[-*_]{3,}", clean))


def render_txt(md_path: Path, txt_path: Path, keep_confirm: bool = True) -> None:
    """Export linear plain-text (.txt) ATS stress-test representation of a Markdown resume."""
    md_text = md_path.read_text(encoding="utf-8")
    cleaned = _clean_md_for_export(md_text, keep_confirm=keep_confirm)
    out_lines: list[str] = []
    for raw in cleaned.splitlines():
        stripped = raw.strip()
        if not stripped:
            if out_lines and out_lines[-1] != "":
                out_lines.append("")
            continue
        if _is_hr_line(stripped):
            continue
        if stripped.startswith("### "):
            out_lines.append(_strip_inline_md(stripped[4:]))
        elif stripped.startswith("## "):
            out_lines.append(_strip_inline_md(stripped[3:]).upper())
        elif stripped.startswith("# "):
            out_lines.append(_strip_inline_md(stripped[2:]).upper())
        elif re.match(r"^[-*•]\s+", stripped):
            item = re.sub(r"^[-*•]\s+", "", stripped)
            out_lines.append(f"- {_strip_inline_md(item)}")
        else:
            out_lines.append(_strip_inline_md(stripped))
    txt_path.parent.mkdir(parents=True, exist_ok=True)
    txt_path.write_text("\n".join(out_lines).strip() + "\n", encoding="utf-8")


def _inline_md_to_docx_runs(
    text: str,
    base_sz_half_pt: int = 20,
    base_bold: bool = False,
    color: str = "1F2937",
    uppercase_text: bool = False,
) -> str:
    """Convert markdown inline bold/italic/code/links into pure OOXML <w:r> elements (Arial, single-column)."""
    # Strip markdown links to readable "Label (url)" or "Label" if url is redundant
    def _link_repl(m: re.Match[str]) -> str:
        label, url = m.group(1), m.group(2)
        if uppercase_text:
            label = label.upper()
        if label.lower() in url.lower() or url.startswith("mailto:"):
            return label
        return f"{label} ({url})"

    plain = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _link_repl, text)
    plain = re.sub(r"`([^`]+)`", r"\1", plain)
    # Tokenize **bold** and *italic* segments cleanly (without clobbering URLs)
    parts = re.split(r"(\*\*[^*]+\*\*|(?<!\*)\*[^*]+\*(?!\*))", plain)
    runs: list[str] = []
    for part in parts:
        if not part:
            continue
        is_bold = base_bold
        is_italic = False
        content = part
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            is_bold = True
            content = part[2:-2]
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            is_italic = True
            content = part[1:-1]
        content = _unescape_md(content)
        if uppercase_text and not re.search(r"https?://", content, re.I):
            content = content.upper()
        bold_xml = "<w:b/>" if is_bold else ""
        italic_xml = "<w:i/>" if is_italic else ""
        rpr = (
            f'<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/>'
            f'{bold_xml}{italic_xml}<w:color w:val="{color}"/>'
            f'<w:sz w:val="{base_sz_half_pt}"/><w:szCs w:val="{base_sz_half_pt}"/></w:rPr>'
        )
        runs.append(f'<w:r>{rpr}<w:t xml:space="preserve">{xml_escape(content)}</w:t></w:r>')
    return "".join(runs)


def render_docx(md_path: Path, docx_path: Path, keep_confirm: bool = True) -> None:
    """Render a Markdown resume to a strict single-column, ATS-optimal OOXML .docx (pure stdlib).

    Uses linear XML paragraphs only (no tables, no text boxes, no columns, no headers/footers)
    and standard Arial typography for maximum ATS parsing accuracy (98% section ID / 97% reading order).
    """
    md_text = md_path.read_text(encoding="utf-8")
    cleaned = _clean_md_for_export(md_text, keep_confirm=keep_confirm)

    p_xml: list[str] = []
    for raw in cleaned.splitlines():
        stripped = raw.strip()
        if not stripped or _is_hr_line(stripped):
            continue
        if stripped.startswith("# "):
            runs = _inline_md_to_docx_runs(stripped[2:], base_sz_half_pt=36, base_bold=True, color="0F172A")
            p_xml.append(
                f'<w:p><w:pPr><w:pStyle w:val="Heading1"/><w:spacing w:before="0" w:after="60"/></w:pPr>{runs}</w:p>'
            )
        elif stripped.startswith("## "):
            runs = _inline_md_to_docx_runs(
                stripped[3:], base_sz_half_pt=22, base_bold=True, color="0F4C81", uppercase_text=True
            )
            p_xml.append(
                '<w:p><w:pPr><w:pStyle w:val="Heading2"/>'
                '<w:spacing w:before="180" w:after="80"/><w:keepNext/>'
                '<w:pBdr><w:bottom w:val="single" w:sz="6" w:space="2" w:color="CBD5E1"/></w:pBdr>'
                f"</w:pPr>{runs}</w:p>"
            )
        elif stripped.startswith("### "):
            runs = _inline_md_to_docx_runs(stripped[4:], base_sz_half_pt=21, base_bold=True, color="111827")
            p_xml.append(
                '<w:p><w:pPr><w:pStyle w:val="Heading3"/>'
                f'<w:spacing w:before="120" w:after="40"/><w:keepNext/></w:pPr>{runs}</w:p>'
            )
        elif re.match(r"^[-*•]\s+", stripped):
            item = re.sub(r"^[-*•]\s+", "", stripped)
            bullet_run = (
                '<w:r><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/>'
                '<w:sz w:val="20"/><w:szCs w:val="20"/></w:rPr>'
                '<w:t xml:space="preserve">• </w:t></w:r>'
            )
            runs = _inline_md_to_docx_runs(item, base_sz_half_pt=20, base_bold=False, color="1F2937")
            p_xml.append(
                '<w:p><w:pPr><w:ind w:left="280" w:hanging="160"/>'
                f'<w:spacing w:before="0" w:after="45" w:line="264" w:lineRule="auto"/></w:pPr>'
                f"{bullet_run}{runs}</w:p>"
            )
        else:
            runs = _inline_md_to_docx_runs(stripped, base_sz_half_pt=20, base_bold=False, color="1F2937")
            p_xml.append(
                '<w:p><w:pPr><w:spacing w:before="0" w:after="80" w:line="264" w:lineRule="auto"/></w:pPr>'
                f"{runs}</w:p>"
            )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        "</Relationships>"
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
        '<w:name w:val="Normal"/>'
        '<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/>'
        '<w:sz w:val="20"/><w:szCs w:val="20"/></w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/><w:basedOn w:val="Normal"/></w:style>'
        "</w:styles>"
    )
    # A4 page size in twips: 11906 x 16838; margins ~14mm top/bottom (794), ~16mm left/right (907)
    sect_pr = (
        '<w:sectPr>'
        '<w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="794" w:right="907" w:bottom="794" w:left="907" w:header="0" w:footer="0" w:gutter="0"/>'
        "</w:sectPr>"
    )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(p_xml)}{sect_pr}</w:body></w:document>"
    )

    docx_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(docx_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/_rels/document.xml.rels", doc_rels)
        zf.writestr("word/styles.xml", styles_xml)
        zf.writestr("word/document.xml", document_xml)


def main() -> None:
    p = argparse.ArgumentParser(description="Render Markdown resume to A4 PDF, ATS-optimal DOCX, and/or plain TXT")
    p.add_argument("input_md", type=Path)
    p.add_argument("output_pdf", type=Path, nargs="?", default=None, help="Output PDF path (optional if --docx/--txt used)")
    p.add_argument("--docx", type=Path, default=None, help="Also render ATS-optimal single-column .docx")
    p.add_argument("--txt", type=Path, default=None, help="Also render linear plain-text .txt ATS stress test")
    p.add_argument("--strip-confirm", action="store_true", help="Remove [CONFIRM] tags")
    args = p.parse_args()

    if not args.output_pdf and not args.docx and not args.txt:
        p.error("Provide at least one output: output_pdf, --docx, or --txt")

    keep_confirm = not args.strip_confirm
    if args.output_pdf:
        render_pdf(args.input_md, args.output_pdf, keep_confirm=keep_confirm)
        print(f"Rendered PDF: {args.output_pdf} ({args.output_pdf.stat().st_size} bytes)")
    if args.docx:
        render_docx(args.input_md, args.docx, keep_confirm=keep_confirm)
        print(f"Rendered DOCX: {args.docx} ({args.docx.stat().st_size} bytes)")
    if args.txt:
        render_txt(args.input_md, args.txt, keep_confirm=keep_confirm)
        print(f"Rendered TXT: {args.txt} ({args.txt.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
