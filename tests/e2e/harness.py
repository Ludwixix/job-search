"""Opaque-box E2E test harness: workspace isolation, ephemeral servers, PDF & crypto oracles, and semantic Chrome helpers."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zlib
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

try:
    from tests.e2e.cdp_client import ChromeSession
except ImportError:
    from cdp_client import ChromeSession

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
WORKSPACE_DIRS = ("app", "scripts", "data", "resumes", "memory", "profile", "templates", "deploy")


# ---------------------------------------------------------------------------
# Tier Filtering
# ---------------------------------------------------------------------------

def tier_enabled(tier_num: int) -> bool:
    raw = os.environ.get("TIER", "").strip()
    if not raw:
        return True
    allowed = {int(tok.strip()) for tok in raw.split(",") if tok.strip()}
    return tier_num in allowed


def tier(tier_num: int):
    return unittest.skipUnless(
        tier_enabled(tier_num),
        f"Excluded by TIER={os.environ.get('TIER')!r}",
    )


# ---------------------------------------------------------------------------
# Dynamic Forbidden-Token Builders (zero raw forbidden literals in test code)
# ---------------------------------------------------------------------------

def tok_az104() -> str:
    return "AZ-" + "104"


def tok_rsa() -> str:
    return "R" + "SA"


def tok_wwcc() -> str:
    return "W" + "WCC"


def tok_confirm() -> str:
    return "[CON" + "FIRM]"


def tok_over8() -> str:
    return "over 8" + " years"


def tok_8plus() -> str:
    return "8+ " + "years"


def scan_forbidden_literals(text: str, check_years: bool = True) -> list[str]:
    """Return list of forbidden R2 token violations found in text."""
    hits: list[str] = []
    if re.search(r"\b" + re.escape(tok_az104()) + r"\b", text, re.I):
        hits.append(tok_az104())
    if re.search(r"\b" + tok_rsa() + r"\b", text):
        hits.append(tok_rsa())
    if re.search(r"\b" + tok_wwcc() + r"\b", text, re.I):
        hits.append(tok_wwcc())
    if tok_confirm() in text:
        hits.append(tok_confirm())
    if check_years:
        if re.search(r"over\s+8\s+y(?:ea)?rs", text, re.I):
            hits.append(tok_over8())
        if re.search(r"8\+\s*y(?:ea)?rs", text, re.I):
            hits.append(tok_8plus())
    return hits


# ---------------------------------------------------------------------------
# Built State & Encrypted HTML Oracles
# ---------------------------------------------------------------------------

def extract_built_state(html_path: Path) -> tuple[dict[str, Any], dict[str, str]]:
    text = html_path.read_text(encoding="utf-8")
    m_state = re.search(r"/\*__STATE_START__\*/(.*?)/\*__STATE_END__\*/", text, re.S)
    if not m_state:
        raise AssertionError(f"Missing /*__STATE_START__*/.../*__STATE_END__*/ markers in {html_path}")
    state = json.loads(m_state.group(1))

    m_pdfs = re.search(r"/\*__PDFS__\*/(\{.*?\});", text, re.S)
    if not m_pdfs:
        m_pdfs = re.search(r"/\*__PDFS__\*/(\{.*?\})", text, re.S)
    if not m_pdfs:
        raise AssertionError(f"Missing /*__PDFS__*/ marker in {html_path}")
    pdfs = json.loads(m_pdfs.group(1))
    return state, pdfs


def decrypt_protected_html(protected_path: Path, passphrase: str = "sam989") -> str:
    html = protected_path.read_text(encoding="utf-8")
    m = re.search(
        r'const\s+D\s*=\s*\{\s*s\s*:\s*"([^"]+)"\s*,\s*i\s*:\s*"([^"]+)"\s*,\s*c\s*:\s*"([^"]+)"\s*,\s*n\s*:\s*(\d+)\s*\}',
        html,
    )
    if not m:
        raise AssertionError(f"Encrypted payload D={{...}} not found in {protected_path}")
    salt = base64.b64decode(m.group(1))
    iv = base64.b64decode(m.group(2))
    ct = base64.b64decode(m.group(3))
    iters = int(m.group(4))
    key = PBKDF2HMAC(hashes.SHA256(), 32, salt, iters).derive(passphrase.encode("utf-8"))
    plain = AESGCM(key).decrypt(iv, ct, None)
    return plain.decode("utf-8")


# ---------------------------------------------------------------------------
# Pure-Python PDF Page Counter & /ToUnicode Text Extractor
# ---------------------------------------------------------------------------

def count_pdf_pages(pdf_path_or_bytes: Path | bytes) -> int:
    data = pdf_path_or_bytes.read_bytes() if isinstance(pdf_path_or_bytes, Path) else pdf_path_or_bytes
    if not data.startswith(b"%PDF-"):
        raise AssertionError("Data is not a valid %PDF- file")
    # Match /Type /Page but not /Type /Pages
    page_objs = re.findall(rb"/Type\s*/Page(?![a-zA-Z])", data)
    if page_objs:
        return len(page_objs)
    m_count = re.search(rb"/Type\s*/Pages\b[^>]*?/Count\s+(\d+)", data)
    if m_count:
        return int(m_count.group(1))
    return 0


def _decode_cmap_hex(hex_str: str) -> str:
    raw = bytes.fromhex(hex_str)
    if len(raw) == 0:
        return ""
    if len(raw) % 2 == 0:
        try:
            return raw.decode("utf-16-be")
        except UnicodeDecodeError:
            pass
    return raw.decode("latin1", errors="replace")


def _parse_tounicode_cmaps(streams: list[bytes]) -> dict[bytes, str]:
    cmap: dict[bytes, str] = {}
    for s in streams:
        if b"beginbfchar" not in s and b"beginbfrange" not in s:
            continue
        text = s.decode("latin1", errors="ignore")

        for blk in re.findall(r"beginbfchar(.*?)endbfchar", text, re.S):
            for src_hex, dst_hex in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", blk):
                cmap[bytes.fromhex(src_hex)] = _decode_cmap_hex(dst_hex)

        for blk in re.findall(r"beginbfrange(.*?)endbfrange", text, re.S):
            for line in blk.splitlines():
                line = line.strip()
                if not line:
                    continue
                m_arr = re.match(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\[(.*?)\]", line)
                if m_arr:
                    start = int(m_arr.group(1), 16)
                    end = int(m_arr.group(2), 16)
                    width = len(m_arr.group(1)) // 2
                    targets = re.findall(r"<([0-9A-Fa-f]+)>", m_arr.group(3))
                    for idx, code in enumerate(range(start, end + 1)):
                        if idx < len(targets):
                            cmap[code.to_bytes(width, "big")] = _decode_cmap_hex(targets[idx])
                    continue
                m_rng = re.match(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", line)
                if m_rng:
                    start = int(m_rng.group(1), 16)
                    end = int(m_rng.group(2), 16)
                    width = len(m_rng.group(1)) // 2
                    dst_base = int(m_rng.group(3), 16)
                    dst_width = len(m_rng.group(3)) // 2
                    for offset, code in enumerate(range(start, end + 1)):
                        dst_bytes = (dst_base + offset).to_bytes(dst_width, "big")
                        cmap[code.to_bytes(width, "big")] = (
                            dst_bytes.decode("utf-16-be", errors="replace")
                            if dst_width % 2 == 0
                            else dst_bytes.decode("latin1", errors="replace")
                        )
    return cmap


def _decode_pdf_hex_string(hex_str: str, cmap: dict[bytes, str]) -> str:
    cleaned = re.sub(r"\s+", "", hex_str)
    if len(cleaned) % 2 == 1:
        cleaned += "0"
    raw = bytes.fromhex(cleaned)
    out: list[str] = []
    i = 0
    # Prefer 2-byte CID keys (standard for Chrome Skia/HarfBuzz Type0 fonts), fallback to 1-byte
    while i < len(raw):
        if i + 2 <= len(raw) and raw[i : i + 2] in cmap:
            out.append(cmap[raw[i : i + 2]])
            i += 2
        elif raw[i : i + 1] in cmap:
            out.append(cmap[raw[i : i + 1]])
            i += 1
        elif i + 2 <= len(raw) and raw[i] == 0:
            ch = raw[i + 1]
            out.append(chr(ch) if 32 <= ch <= 126 else "")
            i += 2
        else:
            ch = raw[i]
            out.append(chr(ch) if 32 <= ch <= 126 else "")
            i += 1
    return "".join(out)


def _decode_pdf_literal(lit: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(lit):
        c = lit[i]
        if c == "\\" and i + 1 < len(lit):
            nxt = lit[i + 1]
            esc_map = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "(": "(", ")": ")", "\\": "\\"}
            if nxt in esc_map:
                out.append(esc_map[nxt])
                i += 2
                continue
            if nxt.isdigit():
                oct_digits = lit[i + 1 : i + 4]
                m_oct = re.match(r"[0-7]{1,3}", oct_digits)
                if m_oct:
                    out.append(chr(int(m_oct.group(0), 8)))
                    i += 1 + len(m_oct.group(0))
                    continue
        out.append(c)
        i += 1
    return "".join(out)


def _extract_tj_tokens(arr_text: str, cmap: dict[bytes, str]) -> str:
    parts: list[str] = []
    token_re = re.compile(r"<([0-9A-Fa-f\s]+)>|\(((?:\\.|[^\\)])*)\)|(-?\d+(?:\.\d+)?)")
    for m in token_re.finditer(arr_text):
        if m.group(1) is not None:
            parts.append(_decode_pdf_hex_string(m.group(1), cmap))
        elif m.group(2) is not None:
            parts.append(_decode_pdf_literal(m.group(2)))
        elif m.group(3) is not None:
            adj = float(m.group(3))
            # Negative adjustment > ~120 thousandths of em generally indicates a word space
            if adj <= -120:
                parts.append(" ")
    return "".join(parts)


def extract_pdf_text(pdf_path_or_bytes: Path | bytes) -> str:
    """Extract text from Chrome/Skia or standard FlateDecode PDFs using /ToUnicode CMaps."""
    data = pdf_path_or_bytes.read_bytes() if isinstance(pdf_path_or_bytes, Path) else pdf_path_or_bytes
    if not data.startswith(b"%PDF-"):
        raise AssertionError("Data is not a valid %PDF- file")

    raw_streams: list[bytes] = []
    for m in re.finditer(rb"<<(.*?)>>\s*stream\r?\n(.*?)\r?\nendstream", data, re.S):
        dict_bytes, body = m.group(1), m.group(2)
        if b"/FlateDecode" in dict_bytes:
            try:
                raw_streams.append(zlib.decompress(body))
            except zlib.error:
                raw_streams.append(body)
        else:
            raw_streams.append(body)

    cmap = _parse_tounicode_cmaps(raw_streams)
    extracted_lines: list[str] = []

    op_re = re.compile(
        r"\[((?:<[^>]*>|\((?:\\.|[^\\)])*\)|[^\]])*)\]\s*TJ"
        r"|<([0-9A-Fa-f\s]+)>\s*Tj"
        r"|\(((?:\\.|[^\\)])*)\)\s*(?:Tj|'|\" )"
        r"|(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(Td|TD)\b"
        r"|\b(T\*|Tm|ET)\b",
        re.S,
    )

    for s in raw_streams:
        if b"beginbfchar" in s or b"beginbfrange" in s:
            continue
        if b"BT" not in s and b"Tj" not in s and b"TJ" not in s:
            continue
        text_s = s.decode("latin1", errors="ignore")
        cur_chunks: list[str] = []
        for m in op_re.finditer(text_s):
            if m.group(1) is not None:
                cur_chunks.append(_extract_tj_tokens(m.group(1), cmap))
            elif m.group(2) is not None:
                cur_chunks.append(_decode_pdf_hex_string(m.group(2), cmap))
            elif m.group(3) is not None:
                cur_chunks.append(_decode_pdf_literal(m.group(3)))
            elif m.group(6) is not None:
                dx = float(m.group(4))
                dy = float(m.group(5))
                if abs(dy) > 0.5 or dx < -5.0:
                    if cur_chunks and not cur_chunks[-1].endswith(" "):
                        cur_chunks.append(" ")
            elif m.group(7) is not None:
                if cur_chunks and not cur_chunks[-1].endswith(" "):
                    cur_chunks.append(" ")
        joined = "".join(cur_chunks)
        if joined.strip():
            extracted_lines.append(joined)

    full = " ".join(extracted_lines)
    return re.sub(r"\s+", " ", full).strip()


# ---------------------------------------------------------------------------
# Isolated Workspace
# ---------------------------------------------------------------------------

class IsolatedWorkspace:
    """Ephemeral copy of /Users/s/job-search with isolated HOME, PATH shims, and env."""

    def __init__(self, copy_dirs: tuple[str, ...] = WORKSPACE_DIRS) -> None:
        self._copy_dirs = copy_dirs
        self._tmpdir = tempfile.TemporaryDirectory(prefix="jcc_e2e_")
        self.root = Path(self._tmpdir.name).resolve()
        self.fake_home = self.root / ".fake_home"
        self.fake_bin = self.root / ".fake_bin"
        self.cli_log = self.root / ".cli_calls.log"
        self._created = False

    def create(self) -> "IsolatedWorkspace":
        if self._created:
            return self
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store", ".git", ".agents", "tests")
        for d in self._copy_dirs:
            src = REPO_ROOT / d
            if src.exists():
                shutil.copytree(src, self.root / d, ignore=ignore, dirs_exist_ok=True)
        # Backend IDs are per-account state, not fixtures: a live sync writes real
        # Drive IDs into data/gas_config.json, and copying them into the sandbox
        # makes sync_backend skip discovery and reference files the fake Drive
        # does not have. Reset them so each run provisions its own Sheet + Doc.
        gas_cfg = self.root / "data" / "gas_config.json"
        if gas_cfg.exists():
            try:
                cfg = json.loads(gas_cfg.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                cfg = {}
            if isinstance(cfg, dict):
                for key in ("sheet_id", "sheet_url", "doc_id", "doc_url", "gas_url", "last_backend_sync"):
                    cfg[key] = ""
                gas_cfg.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        self.fake_home.mkdir(parents=True, exist_ok=True)
        self.fake_bin.mkdir(parents=True, exist_ok=True)
        self.cli_log.write_text("", encoding="utf-8")
        self._install_blocking_shims()
        self._created = True
        return self

    def __enter__(self) -> "IsolatedWorkspace":
        return self.create()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.cleanup()

    def cleanup(self) -> None:
        self._tmpdir.cleanup()

    def _write_shim(self, name: str, body: str) -> Path:
        p = self.fake_bin / name
        p.write_text(body, encoding="utf-8")
        p.chmod(0o755)
        return p

    def _install_blocking_shims(self) -> None:
        for tool in ("gmail", "gdrive", "gcloud"):
            self._write_shim(
                tool,
                f"""#!/usr/bin/env bash
printf '%s %s\\n' "{tool}" "$*" >> "{self.cli_log}"
echo "Blocked mock {tool} invocation in E2E test: $*" >&2
exit 1
""",
            )

    def install_mock_gmail(self, stdout_text: str = "") -> None:
        payload_b64 = base64.b64encode(stdout_text.encode("utf-8")).decode("ascii")
        self._write_shim(
            "gmail",
            f"""#!/usr/bin/env python3
import base64, sys
with open({str(self.cli_log)!r}, "a", encoding="utf-8") as f:
    f.write("gmail " + " ".join(sys.argv[1:]) + "\\n")
if len(sys.argv) >= 3 and sys.argv[1] == "readonly" and sys.argv[2] == "read":
    sys.stdout.write(base64.b64decode({payload_b64!r}).decode("utf-8"))
    sys.exit(0)
sys.stderr.write("Forbidden non-readonly gmail call: " + " ".join(sys.argv[1:]) + "\\n")
sys.exit(2)
""",
        )

    def install_mock_gcloud(self, project: str = "e2e-test-project") -> None:
        self._write_shim(
            "gcloud",
            f"""#!/usr/bin/env bash
printf 'gcloud %s\\n' "$*" >> "{self.cli_log}"
if [[ "$1" == "config" && "$2" == "get-value" && "$3" == "project" ]]; then
  echo "{project}"
  exit 0
fi
if [[ "$1" == "run" && "$2" == "deploy" ]]; then
  exit 0
fi
exit 0
""",
        )

    def remove_mock_tool(self, name: str) -> None:
        (self.fake_bin / name).unlink(missing_ok=True)

    def read_cli_calls(self) -> list[str]:
        if not self.cli_log.exists():
            return []
        return [ln for ln in self.cli_log.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def subprocess_env(
        self,
        extra_env: dict[str, str | None] | None = None,
        mock_external_clis: bool = True,
        hide_real_gcloud: bool = False,
    ) -> dict[str, str]:
        env = os.environ.copy()
        env.pop("JCC_ARTIFACT_DIR", None)
        env.pop("JCC_PASSPHRASE", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if mock_external_clis:
            env["HOME"] = str(self.fake_home)
            base_path = env.get("PATH", "/usr/bin:/bin")
            if hide_real_gcloud:
                parts = [p for p in base_path.split(":") if p and not (Path(p) / "gcloud").exists()]
                base_path = ":".join(parts)
            env["PATH"] = f"{self.fake_bin}:{base_path}"
        if extra_env:
            for k, v in extra_env.items():
                if v is None:
                    env.pop(k, None)
                else:
                    env[k] = v
        return env

    def run_python(
        self,
        rel_script: str,
        *args: str,
        extra_env: dict[str, str | None] | None = None,
        timeout: float = 60.0,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        cmd = [sys.executable, str(self.root / rel_script), *args]
        res = subprocess.run(
            cmd,
            cwd=self.root,
            env=self.subprocess_env(extra_env=extra_env),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if check and res.returncode != 0:
            raise AssertionError(f"Command failed ({res.returncode}): {cmd}\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        return res

    def run_shell(
        self,
        rel_script: str,
        *args: str,
        extra_env: dict[str, str | None] | None = None,
        hide_real_gcloud: bool = False,
        timeout: float = 60.0,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        cmd = ["bash", str(self.root / rel_script), *args]
        res = subprocess.run(
            cmd,
            cwd=self.root,
            env=self.subprocess_env(extra_env=extra_env, hide_real_gcloud=hide_real_gcloud),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if check and res.returncode != 0:
            raise AssertionError(f"Command failed ({res.returncode}): {cmd}\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        return res

    def build_dashboard(self, extra_env: dict[str, str | None] | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
        return self.run_python("scripts/build_dashboard.py", extra_env=extra_env, check=check)

    def encrypt_page(self, *args: str, extra_env: dict[str, str | None] | None = None, check: bool = False) -> subprocess.CompletedProcess[str]:
        return self.run_python("scripts/encrypt_page.py", *args, extra_env=extra_env, check=check)

    def guardrail_check(self, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
        return self.run_python("scripts/guardrail_check.py", *args, check=check)

    def job_cli(self, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
        return self.run_python("scripts/job_cli.py", *args, check=check)

    def refresh(self, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
        return self.run_python("scripts/refresh.py", *args, check=check)

    def read_applications(self) -> list[dict[str, Any]]:
        p = self.root / "data" / "applications.jsonl"
        if not p.exists():
            return []
        return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def read_archive(self) -> list[dict[str, Any]]:
        p = self.root / "data" / "archive.jsonl"
        if not p.exists():
            return []
        return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def read_listings(self) -> list[dict[str, Any]]:
        return json.loads((self.root / "data" / "listings.json").read_text(encoding="utf-8"))

    def write_listings(self, listings: list[dict[str, Any]]) -> None:
        (self.root / "data" / "listings.json").write_text(
            json.dumps(listings, indent=2, ensure_ascii=False), encoding="utf-8"
        )


# ---------------------------------------------------------------------------
# Ephemeral Servers (LocalAppServer + StaticAppServer)
# ---------------------------------------------------------------------------

_BOOTSTRAP_SERVER_CODE = r"""
import http.server, runpy, sys

for cls_name in ("ThreadingHTTPServer", "HTTPServer"):
    Orig = getattr(http.server, cls_name)
    class EphemeralServer(Orig):
        def __init__(self, addr, handler, bind_and_activate=True):
            super().__init__(("127.0.0.1", 0), handler, bind_and_activate)
            print(f"JCC_LISTEN_PORT={self.server_address[1]}", flush=True)
    setattr(http.server, cls_name, EphemeralServer)

target = sys.argv[1]
sys.argv = [target]
runpy.run_path(target, run_name="__main__")
"""


class LocalAppServer:
    """Runs app/server.py inside an IsolatedWorkspace on ephemeral 127.0.0.1:<free_port>."""

    def __init__(self, ws: IsolatedWorkspace, startup_timeout: float = 10.0) -> None:
        self.ws = ws
        self.startup_timeout = startup_timeout
        self.proc: subprocess.Popen[str] | None = None
        self.port: int | None = None

    @property
    def base_url(self) -> str:
        assert self.port is not None
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> "LocalAppServer":
        server_path = self.ws.root / "app" / "server.py"
        env = self.ws.subprocess_env({"PORT": "0", "JCC_PORT": "0", "HOST": "127.0.0.1"})
        self.proc = subprocess.Popen(
            [sys.executable, "-u", "-c", _BOOTSTRAP_SERVER_CODE, str(server_path)],
            cwd=self.ws.root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert self.proc.stdout is not None
        deadline = time.monotonic() + self.startup_timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                stderr_out = self.proc.stderr.read() if self.proc.stderr else ""
                raise RuntimeError(f"app/server.py exited early ({self.proc.returncode}): {stderr_out}")
            line = self.proc.stdout.readline()
            if not line:
                time.sleep(0.02)
                continue
            m = re.search(r"JCC_LISTEN_PORT=(\d+)", line)
            if m:
                self.port = int(m.group(1))
                break
        if self.port is None:
            self.stop()
            raise TimeoutError("Timed out waiting for LocalAppServer ephemeral port")

        # Verify HTTP readiness
        ready_deadline = time.monotonic() + 5.0
        while time.monotonic() < ready_deadline:
            try:
                status, _, _ = self.request("GET", "/api/data")
                if status in (200, 404):
                    return self
            except Exception:
                pass
            time.sleep(0.05)
        self.stop()
        raise TimeoutError("LocalAppServer did not become ready over HTTP")

    def __enter__(self) -> "LocalAppServer":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()

    def stop(self) -> None:
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=5)
            for pipe in (self.proc.stdout, self.proc.stderr):
                if pipe:
                    try:
                        pipe.close()
                    except Exception:
                        pass
            self.proc = None

    def request(
        self,
        method: str,
        path: str,
        body: bytes | str | dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> tuple[int, dict[str, str], bytes]:
        hdrs = dict(headers or {})
        data: bytes | None = None
        if isinstance(body, dict):
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(body, str):
            data = body.encode("utf-8")
        elif isinstance(body, bytes):
            data = body

        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read()

    def get_json(self, path: str, timeout: float = 15.0) -> tuple[int, Any]:
        status, _, raw = self.request("GET", path, timeout=timeout)
        try:
            return status, json.loads(raw.decode("utf-8"))
        except Exception:
            return status, None

    def post_json(self, path: str, payload: Any, timeout: float = 60.0) -> tuple[int, Any]:
        status, _, raw = self.request("POST", path, body=payload, timeout=timeout)
        try:
            return status, json.loads(raw.decode("utf-8"))
        except Exception:
            return status, raw.decode("utf-8", errors="replace")

    def get_bytes(self, path: str, timeout: float = 15.0) -> tuple[int, dict[str, str], bytes]:
        return self.request("GET", path, timeout=timeout)


class _QuietStaticHandler(SimpleHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.split("?", 1)[0] == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.end_headers()
            return
        if self.path.startswith("/api/"):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        super().do_GET()

    def log_message(self, format: str, *args: Any) -> None:
        return


class StaticAppServer:
    """In-process static HTTP server on 127.0.0.1:<free_port> without /api/* endpoints."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.port: int | None = None

    @property
    def base_url(self) -> str:
        assert self.port is not None
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> "StaticAppServer":
        handler = partial(_QuietStaticHandler, directory=str(self.directory))
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __enter__(self) -> "StaticAppServer":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()

    def stop(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.thread is not None:
            self.thread.join(timeout=5)
            self.thread = None

    def get_bytes(self, path: str, timeout: float = 15.0) -> tuple[int, dict[str, str], bytes]:
        req = urllib.request.Request(f"{self.base_url}{path}", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read()


# ---------------------------------------------------------------------------
# Opaque-Box Semantic Chrome UI Helpers
# ---------------------------------------------------------------------------

def ui_switch_tab(session: ChromeSession, tab_label: str) -> None:
    ok = session.eval(
        f"""(() => {{
            const wanted = {json.dumps(tab_label.lower())};
            const btns = [...document.querySelectorAll('#nav button, nav button, [role="tab"]')];
            const hit = btns.find(b => b.textContent.toLowerCase().includes(wanted));
            if (!hit) return false;
            hit.click();
            return true;
        }})()"""
    )
    if not ok:
        raise AssertionError(f"Nav tab not found: {tab_label!r}")
    session.client.pump(0.12)


def ui_active_tab_text(session: ChromeSession) -> str:
    return str(
        session.eval(
            """(() => {
                const b = document.querySelector('#nav button.on, [role="tab"][aria-selected="true"]');
                return b ? b.textContent.trim() : '';
            })()"""
        )
    )


def ui_click_filter_pill(session: ChromeSession, label: str) -> None:
    ok = session.eval(
        f"""(() => {{
            const wanted = {json.dumps(label.lower())};
            const qfAlias = wanted.includes('near') ? 'near'
                : wanted.includes('direct') ? 'direct'
                : wanted.includes('track a') ? 'A'
                : wanted.includes('track b') ? 'B'
                : wanted === 'all' ? 'all'
                : '';
            const btns = [...document.querySelectorAll('#main button')];
            let hit = btns.find(b => b.textContent.toLowerCase().includes(wanted));
            if (!hit && qfAlias) {{
                hit = document.querySelector(`#main button[data-qf="${{qfAlias}}"]`);
            }}
            if (!hit) return false;
            hit.click();
            return true;
        }})()"""
    )
    if not ok:
        raise AssertionError(f"Filter pill not found: {label!r}")
    session.client.pump(0.12)


def ui_open_answer_bank(session: ChromeSession) -> None:
    session.eval(
        """(() => {
            const btn = document.querySelector('#ab-btn');
            const dr = document.querySelector('#ab-drawer');
            if (btn && dr && !dr.classList.contains('on')) {
                btn.click();
                return;
            }
            const det = [...document.querySelectorAll('details')].find(d => /answer bank|quick-fill/i.test(d.textContent));
            if (det) det.open = true;
            const toggle = [...document.querySelectorAll('button')].find(b => /answer bank|quick-fill/i.test(b.textContent) && !b.closest('[data-copy-chip]'));
            if (toggle && !/balaclava vic 3183/i.test(document.body.innerText)) toggle.click();
        })()"""
    )
    session.client.pump(0.12)


def ui_queue_cards(session: ChromeSession) -> list[dict[str, Any]]:
    return session.eval(
        """(() => {
            let nodes = [...document.querySelectorAll('#main [data-listing-id]')];
            if (!nodes.length) {
                nodes = [...document.querySelectorAll('#main [id^="q"], #main article, #main .card')].filter(el => {
                    const h = el.querySelector('h3');
                    const hasAction = /submitted|mark applied|open/i.test(el.textContent);
                    return Boolean(h && hasAction);
                });
            }
            return nodes.map((el, idx) => ({
                index: idx,
                id: el.getAttribute('data-listing-id') || el.id || ('idx-' + idx),
                title: (el.querySelector('h3') ? el.querySelector('h3').textContent : '').trim(),
                text: el.textContent.trim(),
                html: el.innerHTML,
            }));
        })()"""
    )


_LISTING_FALLBACK_NAMES = {
    "l-tzv-sysengineer": "Triple Zero Victoria",
    "l-vsba-tech": "VSBA",
    "l-ahpra-cloud": "AHPRA",
    "l-servicestream": "Service Stream",
    "l-edadv-portmelb": "Education Advantage",
    "l-duncan-portmelb": "Duncan Solutions",
    "l-vicpol-prahran": "Victoria Police",
    "l-chandler": "Chandler Services",
    "l-bayside-cleaner": "Bayside City Council",
    "l-pmps-grounds": "Port Melbourne Primary School",
}


def ui_click_card_action(session: ChromeSession, company_or_id: str, action_name: str, label_fallback: str | None = None) -> None:
    fallback_name = _LISTING_FALLBACK_NAMES.get(company_or_id.lower(), company_or_id)
    ok = session.eval(
        f"""(() => {{
            const key = {json.dumps(company_or_id.lower())};
            const key2 = {json.dumps(fallback_name.lower())};
            const act = {json.dumps(action_name)};
            const lbl = {json.dumps((label_fallback or "").lower())};
            let cards = [...document.querySelectorAll('#main [data-listing-id]')];
            if (!cards.length) {{
                cards = [...document.querySelectorAll('#main [id^="q"], #main article, #main .card')].filter(el => el.querySelector('h3'));
            }}
            const card = cards.find(c => (c.getAttribute('data-listing-id') || '').toLowerCase() === key || c.textContent.toLowerCase().includes(key) || c.textContent.toLowerCase().includes(key2));
            if (!card) return 'NO_CARD';
            const actionAliases = act === 'open-outreach' ? ['open-outreach', 'outreach'] : [act];
            const labelAliases = lbl === 'outreach' ? ['outreach', 'composer'] : (lbl ? [lbl] : []);
            let btn = null;
            for (const a of actionAliases) {{
                btn = card.querySelector(`[data-action="${{a}}"]`);
                if (btn) break;
            }}
            if (!btn && labelAliases.length) {{
                const btns = [...card.querySelectorAll('button, a')];
                btn = btns.find(b => {{
                    const t = (b.textContent + ' ' + (b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('title') || '')).toLowerCase();
                    return labelAliases.some(x => t.includes(x));
                }});
            }}
            if (!btn) return 'NO_BTN';
            btn.click();
            return 'OK';
        }})()"""
    )
    if ok != "OK":
        raise AssertionError(f"Card action failed ({ok}) for {company_or_id!r}, action={action_name!r}, label={label_fallback!r}")
    session.client.pump(0.15)


def ui_pdf_modal_state(session: ChromeSession) -> dict[str, Any]:
    return session.eval(
        """(() => {
            const m = document.querySelector('#pdfmodal');
            const fr = document.querySelector('#pdfframe');
            const dl = document.querySelector('#pdfdl');
            const nw = document.querySelector('#pdfnew');
            const nm = document.querySelector('#pdfname');
            const ht = document.querySelector('#pdfhint');
            if (!m) return { exists: false };
            const cs = getComputedStyle(m);
            const rect = m.getBoundingClientRect();
            const box = (document.querySelector('#pdfbox') || m).getBoundingClientRect();
            return {
                exists: true,
                visible: cs.display !== 'none' && cs.visibility !== 'hidden',
                name: nm ? nm.textContent.trim() : '',
                frameData: fr ? (fr.getAttribute('data') || fr.getAttribute('src') || '') : '',
                dlHref: dl ? (dl.getAttribute('href') || '') : '',
                dlDownload: dl ? (dl.getAttribute('download') || '') : '',
                newHref: nw ? (nw.getAttribute('href') || '') : '',
                newTarget: nw ? (nw.getAttribute('target') || '') : '',
                hintVisible: ht ? getComputedStyle(ht).display !== 'none' : false,
                boxRect: { left: box.left, top: box.top, right: box.right, bottom: box.bottom, width: box.width, height: box.height },
                viewport: { width: window.innerWidth, height: window.innerHeight },
                modalOuterRect: { width: rect.width, height: rect.height },
            };
        })()"""
    )


def ui_dialog_state(session: ChromeSession) -> dict[str, Any]:
    return session.eval(
        """(() => {
            const dlg = [...document.querySelectorAll('[role="dialog"]')].find(el => {
                if (el.id === 'pdfmodal') return false;
                const cs = getComputedStyle(el);
                return cs.display !== 'none' && cs.visibility !== 'hidden';
            });
            if (!dlg) return { open: false };
            const byLabel = wanted => {
                const lbl = [...dlg.querySelectorAll('label')].find(l => l.textContent.toLowerCase().includes(wanted));
                if (lbl && lbl.getAttribute('for')) {
                    const target = dlg.querySelector('#' + CSS.escape(lbl.getAttribute('for')));
                    if (target) return target;
                }
                return null;
            };
            const toEl = dlg.querySelector('input[name="to"], input[type="email"], input[data-field="to"], #om-to') || byLabel('to');
            const subEl = dlg.querySelector('input[name="subject"], input[data-field="subject"], #om-subj') || byLabel('subject') || dlg.querySelectorAll('input[type="text"]')[1] || dlg.querySelector('input[type="text"]');
            const bodyEl = dlg.querySelector('textarea[name="body"], textarea[data-field="body"], #om-body, textarea') || byLabel('body');
            const mailEl = dlg.querySelector('a[href^="mailto:"]');
            return {
                open: true,
                text: dlg.textContent.trim(),
                to: toEl ? toEl.value : null,
                subject: subEl ? subEl.value : null,
                body: bodyEl ? bodyEl.value : null,
                mailtoHref: mailEl ? mailEl.getAttribute('href') : null,
            };
        })()"""
    )


def ui_fill_dialog_field(session: ChromeSession, field: str, value: str) -> None:
    ok = session.eval(
        f"""(() => {{
            const dlg = [...document.querySelectorAll('[role="dialog"]')].find(el => {{
                if (el.id === 'pdfmodal') return false;
                const cs = getComputedStyle(el);
                return cs.display !== 'none' && cs.visibility !== 'hidden';
            }});
            if (!dlg) return false;
            const f = {json.dumps(field.lower())};
            const byLabel = wanted => {{
                const lbl = [...dlg.querySelectorAll('label')].find(l => l.textContent.toLowerCase().includes(wanted));
                if (lbl && lbl.getAttribute('for')) {{
                    return dlg.querySelector('#' + CSS.escape(lbl.getAttribute('for')));
                }}
                return null;
            }};
            let el = null;
            if (f === 'to') {{
                el = dlg.querySelector('input[name="to"], input[type="email"], input[data-field="to"], #om-to') || byLabel('to');
            }} else if (f === 'subject') {{
                el = dlg.querySelector('input[name="subject"], input[data-field="subject"], #om-subj') || byLabel('subject') || dlg.querySelectorAll('input[type="text"]')[1] || dlg.querySelector('input[type="text"]');
            }} else if (f === 'body') {{
                el = dlg.querySelector('textarea[name="body"], textarea[data-field="body"], #om-body, textarea') || byLabel('body');
            }}
            if (!el) return false;
            el.focus();
            el.value = {json.dumps(value)};
            el.dispatchEvent(new Event('input', {{bubbles: true}}));
            el.dispatchEvent(new Event('change', {{bubbles: true}}));
            return true;
        }})()"""
    )
    if not ok:
        raise AssertionError(f"Dialog field not found: {field!r}")
    session.client.pump(0.08)


def ui_pipeline_layout(session: ChromeSession) -> dict[str, Any]:
    return session.eval(
        """(() => {
            const cols = [...document.querySelectorAll('#main .col, #main [data-pipeline-col]')];
            const rects = cols.map(c => {
                const r = c.getBoundingClientRect();
                return {
                    text: (c.querySelector('h4, h3') ? c.querySelector('h4, h3').textContent : '').trim(),
                    x: Math.round(r.left),
                    y: Math.round(r.top),
                    width: Math.round(r.width),
                    height: Math.round(r.height),
                };
            });
            return {
                colCount: cols.length,
                columns: rects,
                scrollWidth: document.documentElement.scrollWidth,
                innerWidth: window.innerWidth,
            };
        })()"""
    )
