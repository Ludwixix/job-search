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
from pathlib import Path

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


def main() -> None:
    p = argparse.ArgumentParser(description="Render Markdown resume to A4 PDF")
    p.add_argument("input_md", type=Path)
    p.add_argument("output_pdf", type=Path)
    p.add_argument("--strip-confirm", action="store_true", help="Remove [CONFIRM] tags")
    args = p.parse_args()
    render_pdf(args.input_md, args.output_pdf, keep_confirm=not args.strip_confirm)
    print(f"Rendered PDF: {args.output_pdf} ({args.output_pdf.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
