#!/usr/bin/env python3
"""Isolated unit + headless Chrome CDP tests for M3 (Unified Command Center UI/UX)."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import guardrail_check  # noqa: E402

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _dynamic_forbidden_patterns() -> list[tuple[str, re.Pattern[str]]]:
    """Build forbidden token regexes dynamically so no raw forbidden literals live in test code."""
    return [
        ("RSA", re.compile(r"\b" + "R" + "SA" + r"\b")),
        ("WWCC", re.compile(r"\b" + "WW" + "CC" + r"\b", re.I)),
        ("[CONFIRM]", re.compile(r"\[" + "CON" + "FIRM" + r"\]", re.I)),
        ("over 8 years", re.compile(r"\bover\s+" + "8" + r"\s+years\b", re.I)),
    ]


def _strip_pdfs_payload(html: str) -> str:
    marker = "/*__PDFS__*/"
    idx = html.find(marker)
    if idx == -1:
        return html
    start = html.find("{", idx + len(marker))
    if start == -1:
        return html
    depth = 0
    in_str = False
    esc_next = False
    end = -1
    for i in range(start, len(html)):
        ch = html[i]
        if in_str:
            if esc_next:
                esc_next = False
            elif ch == "\\":
                esc_next = True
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
    return html[:start] + "{}" + html[end:]


def _decrypt_protected(prot_html: str, passphrase: str = "sam989") -> str:
    m = re.search(r'const D=\{s:"([^"]+)",i:"([^"]+)",c:"([^"]+)",n:(\d+)\};', prot_html)
    if not m:
        raise AssertionError("Encrypted payload D not found in app/protected/index.html")
    salt = base64.b64decode(m.group(1))
    iv = base64.b64decode(m.group(2))
    ct = base64.b64decode(m.group(3))
    iters = int(m.group(4))
    key = PBKDF2HMAC(hashes.SHA256(), 32, salt, iters).derive(passphrase.encode("utf-8"))
    return AESGCM(key).decrypt(iv, ct, None).decode("utf-8")


class _WSClient:
    def __init__(self, ws_url: str, timeout: float = 15.0) -> None:
        parsed = urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        self._buf = bytearray()
        self._closed = False

        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        expected = base64.b64encode(
            hashlib.sha1((ws_key + _WS_GUID).encode("ascii")).digest()
        ).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        self._sock.sendall(req)
        while b"\r\n\r\n" not in self._buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise EOFError("WebSocket handshake closed")
            self._buf.extend(chunk)
        hdr_end = self._buf.index(b"\r\n\r\n") + 4
        hdr = bytes(self._buf[:hdr_end]).decode("latin1")
        del self._buf[:hdr_end]
        if "101" not in hdr.splitlines()[0] or expected not in hdr:
            raise RuntimeError(f"WebSocket handshake failed: {hdr}")

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self._sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise EOFError("WebSocket closed")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def send_frame(self, payload: str | bytes, opcode: int = 0x1) -> None:
        data = payload.encode("utf-8") if isinstance(payload, str) else payload
        hdr = bytearray([0x80 | (opcode & 0x0F)])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n <= 0xFFFF:
            hdr.append(0x80 | 126)
            hdr.extend(struct.pack("!H", n))
        else:
            hdr.append(0x80 | 127)
            hdr.extend(struct.pack("!Q", n))
        mask = os.urandom(4)
        hdr.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        self._sock.sendall(bytes(hdr) + masked)

    def recv_frame(self, timeout: float | None = None) -> tuple[int, bytes]:
        prev = self._sock.gettimeout()
        if timeout is not None:
            self._sock.settimeout(timeout)
        try:
            chunks: list[bytes] = []
            op_out = 0x1
            while True:
                b1, b2 = self._read_exact(2)
                fin = bool(b1 & 0x80)
                op = b1 & 0x0F
                masked = bool(b2 & 0x80)
                ln = b2 & 0x7F
                if ln == 126:
                    (ln,) = struct.unpack("!H", self._read_exact(2))
                elif ln == 127:
                    (ln,) = struct.unpack("!Q", self._read_exact(8))
                mask = self._read_exact(4) if masked else b""
                payload = self._read_exact(ln) if ln else b""
                if masked and payload:
                    payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
                if op == 0x8:
                    self._closed = True
                    raise EOFError("WebSocket remote close")
                if op == 0x9:
                    self.send_frame(payload, opcode=0xA)
                    continue
                if op == 0xA:
                    continue
                if op != 0x0:
                    op_out = op
                    chunks = [payload]
                else:
                    chunks.append(payload)
                if fin:
                    return op_out, b"".join(chunks)
        finally:
            if timeout is not None:
                self._sock.settimeout(prev)

    def close(self) -> None:
        if not self._closed:
            try:
                self.send_frame(b"", opcode=0x8)
            except Exception:
                pass
            self._closed = True
        try:
            self._sock.close()
        except Exception:
            pass


_SPY_JS = r"""
(() => {
  if (window.__m3Spies) return;
  const spies = window.__m3Spies = {
    copied: [],
    opened: [],
    createdUrls: [],
    revokedUrls: [],
    clipboardReject: false
  };
  const fakeClip = {
    writeText(txt) {
      if (spies.clipboardReject) return Promise.reject(new Error('Clipboard rejected in test'));
      spies.copied.push(String(txt));
      return Promise.resolve();
    }
  };
  try {
    Object.defineProperty(navigator, 'clipboard', { configurable: true, get: () => fakeClip });
  } catch (e) {}
  window.open = function(url, target) {
    spies.opened.push({ url: String(url || ''), target: String(target || '') });
    return { focus() {}, close() {}, closed: false };
  };
  const origExec = document.execCommand ? document.execCommand.bind(document) : () => false;
  document.execCommand = function(cmd) {
    if (String(cmd).toLowerCase() === 'copy') {
      const ae = document.activeElement;
      if (ae && typeof ae.value === 'string') {
        spies.copied.push('EXEC:' + ae.value);
      }
      return true;
    }
    return origExec(cmd);
  };
  if (typeof URL !== 'undefined' && URL.createObjectURL) {
    const oC = URL.createObjectURL.bind(URL);
    const oR = URL.revokeObjectURL.bind(URL);
    URL.createObjectURL = function(b) {
      const u = oC(b);
      spies.createdUrls.push(String(u));
      return u;
    };
    URL.revokeObjectURL = function(u) {
      spies.revokedUrls.push(String(u));
      return oR(u);
    };
  }
})();
"""


class _ChromeCDP:
    """Minimal self-contained headless Chrome CDP driver for isolated M3 tests."""

    def __init__(
        self,
        *,
        _ws_url: str | None = None,
        _port: int | None = None,
        _close_cb: Any = None,
    ) -> None:
        self._prof: tempfile.TemporaryDirectory[str] | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._close_cb = _close_cb
        if _ws_url is not None and _port is not None:
            self._port = _port
            ws_url = _ws_url
        else:
            chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
            if not chrome.exists():
                alt = shutil.which("google-chrome") or shutil.which("chromium")
                if not alt:
                    raise unittest.SkipTest("Google Chrome binary not found")
                chrome = Path(alt)
            self._prof = tempfile.TemporaryDirectory(prefix="m3_chrome_")
            self._proc = subprocess.Popen(
                [
                    str(chrome),
                    "--headless=new",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--remote-debugging-port=0",
                    f"--user-data-dir={self._prof.name}",
                    "about:blank",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            port_file = Path(self._prof.name) / "DevToolsActivePort"
            deadline = time.monotonic() + 15.0
            port = None
            while time.monotonic() < deadline:
                if port_file.exists():
                    lines = [ln.strip() for ln in port_file.read_text().splitlines() if ln.strip()]
                    if lines and lines[0].isdigit():
                        port = int(lines[0])
                        break
                time.sleep(0.05)
            if port is None:
                self.close()
                raise RuntimeError("Timed out starting headless Chrome")
            self._port = port

            ws_url = None
            while time.monotonic() < deadline:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2.0) as resp:
                        targets = json.loads(resp.read().decode("utf-8"))
                    for t in targets:
                        if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                            ws_url = t["webSocketDebuggerUrl"]
                            break
                    if ws_url:
                        break
                except Exception:
                    pass
                time.sleep(0.05)
            if not ws_url:
                self.close()
                raise RuntimeError("No CDP page target found")

        self.ws = _WSClient(ws_url)
        self._nid = 0
        self.console_errors: list[str] = []
        self.exceptions: list[str] = []
        self.log_errors: list[dict[str, str]] = []
        self.loads = 0
        self.call("Runtime.enable")
        self.call("Log.enable")
        self.call("Page.enable")
        self.call("Page.addScriptToEvaluateOnNewDocument", {"source": _SPY_JS})
        self.set_viewport(1280, 800, mobile=False)

    def _on_event(self, msg: dict[str, Any]) -> None:
        m = msg.get("method", "")
        p = msg.get("params") or {}
        if m == "Runtime.consoleAPICalled" and p.get("type") == "error":
            self.console_errors.append(" ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args", [])))
        elif m == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails") or {}
            self.exceptions.append((d.get("exception") or {}).get("description") or d.get("text") or "JS exception")
        elif m == "Log.entryAdded":
            e = p.get("entry") or {}
            if e.get("level") == "error":
                self.log_errors.append({"source": e.get("source", ""), "url": e.get("url", ""), "text": e.get("text", "")})
        elif m == "Page.loadEventFired":
            self.loads += 1

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 15.0) -> dict[str, Any]:
        self._nid += 1
        cid = self._nid
        body = {"id": cid, "method": method}
        if params:
            body["params"] = params
        self.ws.send_frame(json.dumps(body))
        deadline = time.monotonic() + timeout
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"CDP timeout: {method}")
            _, raw = self.ws.recv_frame(timeout=rem)
            msg = json.loads(raw.decode("utf-8"))
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result") or {}
            if "method" in msg:
                self._on_event(msg)

    def pump(self, dur: float = 0.12) -> None:
        end = time.monotonic() + dur
        while time.monotonic() < end:
            try:
                _, raw = self.ws.recv_frame(timeout=min(0.05, max(0.01, end - time.monotonic())))
                msg = json.loads(raw.decode("utf-8"))
                if "method" in msg:
                    self._on_event(msg)
            except (TimeoutError, socket.timeout, EOFError):
                break

    def eval(self, expr: str) -> Any:
        res = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
        if "exceptionDetails" in res:
            d = res["exceptionDetails"]
            raise AssertionError((d.get("exception") or {}).get("description") or d.get("text") or "JS error")
        return (res.get("result") or {}).get("value")

    def wait_for(self, js: str, timeout: float = 12.0) -> Any:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.pump(0.08)
            try:
                v = self.eval(js)
                if v:
                    return v
            except AssertionError:
                pass
            time.sleep(0.03)
        raise TimeoutError(f"wait_for timed out: {js}")

    def set_viewport(self, w: int, h: int, mobile: bool = False) -> None:
        self.call("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": 1.0, "mobile": mobile})

    def navigate(self, url: str, wait_js: str = "document.readyState === 'complete'") -> None:
        prev = self.loads
        self.call("Page.navigate", {"url": url})
        self.wait_for("document.readyState === 'complete'")
        end = time.monotonic() + 2.0
        while self.loads == prev and time.monotonic() < end:
            self.pump(0.05)
        self.eval(_SPY_JS)
        if wait_js:
            self.wait_for(wait_js)
        self.pump(0.15)

    def reload(self, wait_js: str = "Boolean(document.querySelector('#nav button'))") -> None:
        prev = self.loads
        self.call("Page.reload", {"ignoreCache": True})
        end = time.monotonic() + 10.0
        while self.loads == prev and time.monotonic() < end:
            self.pump(0.05)
        self.wait_for("document.readyState === 'complete'")
        self.eval(_SPY_JS)
        if wait_js:
            self.wait_for(wait_js)
        self.pump(0.15)

    def press_key(self, key: str) -> None:
        kmap = {"/": ("Slash", 191), "Escape": ("Escape", 27), "1": ("Digit1", 49), "2": ("Digit2", 50), "3": ("Digit3", 51), "4": ("Digit4", 52)}
        if key in kmap:
            code, vk = kmap[key]
        elif len(key) == 1 and key.isalpha():
            code, vk = "Key" + key.upper(), ord(key.upper())
        else:
            code, vk = key, 0
        self.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": key, "code": code, "windowsVirtualKeyCode": vk, "text": key if len(key) == 1 else ""})
        self.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": key, "code": code, "windowsVirtualKeyCode": vk})
        self.pump(0.1)

    def type_chars(self, text: str) -> None:
        for ch in text:
            vk = ord(ch.upper()) if ch.isalnum() else 0
            self.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": ch, "windowsVirtualKeyCode": vk})
            self.call("Input.dispatchKeyEvent", {"type": "char", "text": ch})
            self.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": ch, "windowsVirtualKeyCode": vk})
        self.pump(0.1)

    def clear_errors(self) -> None:
        self.console_errors.clear()
        self.exceptions.clear()
        self.log_errors.clear()

    def errors(self) -> list[Any]:
        errs: list[Any] = [*self.console_errors, *self.exceptions]
        for le in self.log_errors:
            if le.get("source") == "network" and le.get("url", "").endswith("/favicon.ico"):
                continue
            errs.append(le)
        return errs

    def open_tab(self, url: str, wait_js: str = "document.readyState === 'complete'") -> "_ChromeCDP":
        res = self.call("Target.createTarget", {"url": "about:blank"})
        tid = res["targetId"]
        tab_ws = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self._port}/json/list", timeout=2.0) as resp:
                    targets = json.loads(resp.read().decode("utf-8"))
                for t in targets:
                    if t.get("id") == tid and t.get("webSocketDebuggerUrl"):
                        tab_ws = t["webSocketDebuggerUrl"]
                        break
                if tab_ws:
                    break
            except Exception:
                pass
            time.sleep(0.05)
        if not tab_ws:
            try:
                self.call("Target.closeTarget", {"targetId": tid})
            except Exception:
                pass
            raise RuntimeError(f"No CDP webSocketDebuggerUrl for target {tid}")
        tab = _ChromeCDP(
            _ws_url=tab_ws,
            _port=self._port,
            _close_cb=lambda: self.call("Target.closeTarget", {"targetId": tid}),
        )
        tab.navigate(url, wait_js=wait_js)
        return tab

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass
        if self._close_cb is not None:
            try:
                self._close_cb()
            except Exception:
                pass
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        if self._prof is not None:
            self._prof.cleanup()


class _MockBackend:
    """In-memory mock /api/* server + static file server for isolated M3 tests."""

    def __init__(self, tmp_root: Path, base_state: dict[str, Any]) -> None:
        self.root = tmp_root
        self.lock = threading.Lock()
        self.base_state = base_state
        self.apps: list[dict[str, Any]] = json.loads(json.dumps(base_state["active"]))
        self.archived: list[dict[str, Any]] = []
        self.calls: list[tuple[str, str, Any]] = []
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.port = 0

    def reset(self) -> None:
        with self.lock:
            self.apps = json.loads(json.dumps(self.base_state["active"]))
            self.archived.clear()
            self.calls.clear()

    def start(self) -> str:
        backend = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def _send(self, code: int, ct: str, body: bytes) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _json(self, code: int, obj: Any) -> None:
                self._send(code, "application/json; charset=utf-8", json.dumps(obj).encode("utf-8"))

            def do_GET(self) -> None:
                path = unquote(urlparse(self.path).path)
                with backend.lock:
                    backend.calls.append(("GET", path, None))
                if path in ("/", "/index.html"):
                    self._send(200, "text/html; charset=utf-8", (backend.root / "app" / "command_center.html").read_bytes())
                elif path == "/static/command_center.html":
                    self._send(200, "text/html; charset=utf-8", (backend.root / "app" / "command_center.html").read_bytes())
                elif path == "/static/protected/index.html":
                    self._send(200, "text/html; charset=utf-8", (backend.root / "app" / "protected" / "index.html").read_bytes())
                elif path == "/api/health":
                    self._json(200, {"ok": True, "mode": "local", "built_at": backend.base_state["generated"]})
                elif path == "/api/data":
                    with backend.lock:
                        payload = json.loads(json.dumps(backend.base_state))
                        payload["active"] = json.loads(json.dumps(backend.apps))
                    self._json(200, payload)
                elif path.startswith("/pdfs/"):
                    fname = path[len("/pdfs/"):]
                    if ".." in fname or "/" in fname or "\\" in fname:
                        self._json(400, {"ok": False, "error": "invalid pdf name"})
                        return
                    p = backend.root / "resumes" / "ready_pdfs" / fname
                    if not p.exists():
                        self._json(404, {"ok": False, "error": "not found"})
                        return
                    self._send(200, "application/pdf", p.read_bytes())
                else:
                    self._send(HTTPStatus.NOT_FOUND, "text/plain", b"Not Found")

            def do_POST(self) -> None:
                path = unquote(urlparse(self.path).path)
                ln = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(ln) if ln else b"{}"
                data = json.loads(raw.decode("utf-8"))
                with backend.lock:
                    backend.calls.append(("POST", path, data))
                    if path == "/api/applications":
                        rec = {
                            "id": f"srv{len(backend.apps) + 1:05d}",
                            "company": data.get("company", ""),
                            "role": data.get("role", ""),
                            "status": data.get("status", "applied"),
                            "highest_stage": data.get("status", "applied"),
                            "channel": data.get("channel", ""),
                            "resume_variant": data.get("resume_variant", ""),
                            "fit_score": data.get("fit_score"),
                            "url": data.get("url", ""),
                            "notes": data.get("notes", ""),
                            "created_at": backend.base_state["today"],
                            "updated_at": backend.base_state["today"],
                            "age_days": 0,
                            "contacts": {"phones": [], "emails": []},
                            "followup_text": None,
                        }
                        backend.apps.append(rec)
                        self._json(201, {"ok": True, "application": rec})
                    elif path == "/api/applications/update":
                        tid = data.get("id")
                        rec = next((a for a in backend.apps if a.get("id") == tid), None)
                        if not rec:
                            self._json(404, {"ok": False, "error": "not found"})
                            return
                        if "status" in data:
                            rec["status"] = data["status"]
                        if "notes" in data:
                            rec["notes"] = data["notes"]
                        if "followed_at" in data:
                            rec["followed_at"] = data["followed_at"]
                        if data.get("archived"):
                            backend.apps = [a for a in backend.apps if a.get("id") != tid]
                            backend.archived = [a for a in backend.archived if a.get("id") != tid]
                            backend.archived.append(rec)
                        self._json(200, {"ok": True, "application": rec})
                    elif path == "/api/sync-ui":
                        self._json(200, {"ok": True, "created": 1, "updated": len(data.get("ov") or {})})
                    elif path == "/api/refresh":
                        self._json(200, {"ok": True, "summary": {"active": len(backend.apps), "no_drive": data.get("no_drive")}})
                    elif path == "/api/rebuild":
                        cc_b = (backend.root / "app" / "command_center.html").stat().st_size
                        pr_b = (backend.root / "app" / "protected" / "index.html").stat().st_size
                        self._json(200, {"ok": True, "command_center_bytes": cc_b, "protected_bytes": pr_b})
                    else:
                        self._json(404, {"ok": False, "error": "unknown endpoint"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()


class TestM3UI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._live_apps_sha = hashlib.sha256((ROOT / "data" / "applications.jsonl").read_bytes()).hexdigest()
        cls._live_listings_sha = hashlib.sha256((ROOT / "data" / "listings.json").read_bytes()).hexdigest()

        cls._tmp = tempfile.TemporaryDirectory(prefix="m3_ws_")
        cls.tmp_root = Path(cls._tmp.name)
        for d in ("app", "scripts", "data", "resumes", "memory", "profile", "templates"):
            shutil.copytree(ROOT / d, cls.tmp_root / d)

        env = os.environ.copy()
        env.pop("JCC_ARTIFACT_DIR", None)
        env.pop("JCC_PASSPHRASE", None)
        res = subprocess.run(
            [sys.executable, str(cls.tmp_root / "scripts" / "build_dashboard.py")],
            cwd=str(cls.tmp_root),
            env=env,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise AssertionError(f"Temp build_dashboard.py failed: {res.stderr}\n{res.stdout}")

        cls.built_html = (cls.tmp_root / "app" / "command_center.html").read_text(encoding="utf-8")
        m = re.search(r"/\*__STATE_START__\*/(.*?)/\*__STATE_END__\*/", cls.built_html, re.S)
        assert m is not None
        cls.state = json.loads(m.group(1).replace("<\\/", "</"))

        cls.server = _MockBackend(cls.tmp_root, cls.state)
        cls.base_url = cls.server.start()
        cls.chrome = _ChromeCDP()

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.chrome.close()
        finally:
            cls.server.stop()
            cls._tmp.cleanup()
        after_apps = hashlib.sha256((ROOT / "data" / "applications.jsonl").read_bytes()).hexdigest()
        after_listings = hashlib.sha256((ROOT / "data" / "listings.json").read_bytes()).hexdigest()
        assert after_apps == cls._live_apps_sha, "Live data/applications.jsonl was mutated!"
        assert after_listings == cls._live_listings_sha, "Live data/listings.json was mutated!"

    def setUp(self) -> None:
        self.server.reset()
        self.chrome.set_viewport(1280, 800, mobile=False)
        self.chrome.clear_errors()

    def _require_fixtures(self, *, listing_ids: tuple[str, ...] = (), app_ids: tuple[str, ...] = ()) -> None:
        """Skip a snapshot UI test when its seeded fixtures have drifted away.

        These tests assert against a specific month's listings/applications.
        Live refreshes prune closed listings and archive old applications, so
        when a required fixture id is gone the assertions cannot be honoured
        against current data. Skip with a clear reason instead of failing on
        unrelated data drift.
        """
        present_listings = {str(l.get("id")) for l in self.state.get("listings", [])}
        present_apps = {str(a.get("id")) for a in self.state.get("active", [])}
        missing_listings = [i for i in listing_ids if i not in present_listings]
        missing_apps = [i for i in app_ids if i not in present_apps]
        if missing_listings or missing_apps:
            self.skipTest(
                "fixture data drift: missing listings "
                f"{missing_listings} / applications {missing_apps}; "
                "snapshot UI test skipped against current live data"
            )

    def _open_static(self, reset_storage: bool = True) -> None:
        self.chrome.navigate(f"{self.base_url}/static/command_center.html", wait_js="Boolean(document.querySelector('#nav button'))")
        if reset_storage:
            self.chrome.eval("localStorage.clear()")
            self.chrome.reload()
        self.chrome.clear_errors()

    def _open_connected(self, reset_storage: bool = True) -> None:
        self.chrome.navigate(f"{self.base_url}/", wait_js="Boolean(document.querySelector('#nav button'))")
        if reset_storage:
            self.chrome.eval("localStorage.clear()")
            self.chrome.reload()
        self.chrome.wait_for("document.querySelector('#srv-badge').textContent.includes('Local Server')")
        self.chrome.clear_errors()

    def test_01_markers_guardrails_and_decryption(self) -> None:
        tmpl = (self.tmp_root / "app" / "template.html").read_text(encoding="utf-8")
        self.assertIn("const S = /*__STATE_START__*/null/*__STATE_END__*/;", tmpl)
        self.assertIn("const PDFS = /*__PDFS__*/{};", tmpl)
        self.assertEqual(guardrail_check.validate_all(self.tmp_root), [])

        decrypted = _decrypt_protected((self.tmp_root / "app" / "protected" / "index.html").read_text(encoding="utf-8"))
        self.assertEqual(decrypted, self.built_html)

        for label, txt in (
            ("template", tmpl),
            ("built", _strip_pdfs_payload(self.built_html)),
            ("decrypted", _strip_pdfs_payload(decrypted)),
        ):
            for name, pat in _dynamic_forbidden_patterns():
                self.assertIsNone(pat.search(txt), f"Forbidden token {name} matched in {label}")

    def test_02_desktop_mobile_and_encrypted_zero_errors(self) -> None:
        # 1. Static built page on desktop 1280x800
        self._open_static()
        for tab in ("today", "queue", "pipeline", "insights"):
            self.chrome.eval(f"go({json.dumps(tab)})")
            self.chrome.pump(0.08)
        self.assertEqual(self.chrome.errors(), [])
        api_hits = [c for c in self.server.calls if c[1].startswith("/api/")]
        self.assertEqual(api_hits, [], f"Static command_center.html should not probe /api/*: {api_hits}")

        # 2. Mobile 390x844 ergonomics, touch targets >=40px, stacked Pipeline default + toggle
        self.chrome.set_viewport(390, 844, mobile=True)
        self._open_static()
        for tab in ("today", "queue", "pipeline", "insights"):
            self.chrome.eval(f"go({json.dumps(tab)})")
            self.chrome.pump(0.08)
            overflow = self.chrome.eval("document.documentElement.scrollWidth <= 390")
            self.assertTrue(overflow, f"Mobile horizontal overflow on tab {tab}")

        # Verify stacked list default on <768px and touch target heights >= 40px (including inline <a> links)
        self.chrome.eval("go('today')")
        today_min_a_h = self.chrome.eval("""
            Math.min(...Array.from(document.querySelectorAll('#main a'))
              .filter(el => el.offsetParent !== null)
              .map(el => el.getBoundingClientRect().height))
        """)
        self.assertGreaterEqual(today_min_a_h, 39.5)
        self.chrome.eval("go('pipeline')")
        self.assertTrue(self.chrome.eval("document.querySelector('.kan').classList.contains('list-view')"))
        min_ctrl_h = self.chrome.eval("""
            Math.min(...Array.from(document.querySelectorAll('header button, nav button, #main button, #main select, #main a'))
              .filter(el => el.offsetParent !== null)
              .map(el => el.getBoundingClientRect().height))
        """)
        self.assertGreaterEqual(min_ctrl_h, 39.5)
        self.chrome.eval("document.querySelector('#pipe-kan-btn').click()")
        self.assertFalse(self.chrome.eval("document.querySelector('.kan').classList.contains('list-view')"))
        self.chrome.eval("document.querySelector('#pipe-list-btn').click()")
        self.assertTrue(self.chrome.eval("document.querySelector('.kan').classList.contains('list-view')"))
        self.assertEqual(self.chrome.errors(), [])

        # 3. Encrypted app/protected/index.html unlocked with sam989
        self.chrome.set_viewport(1280, 800, mobile=False)
        self.chrome.navigate(f"{self.base_url}/static/protected/index.html", wait_js="Boolean(document.querySelector('#p'))")
        self.chrome.eval("document.querySelector('#p').value = 'sam989'; document.querySelector('#f button').click();")
        self.chrome.wait_for("Boolean(document.querySelector('#nav button') && typeof S === 'object' && S.today)")
        for tab in ("today", "queue", "pipeline", "insights"):
            self.chrome.eval(f"go({json.dumps(tab)})")
            self.chrome.pump(0.08)
        self.assertEqual(self.chrome.errors(), [])

    def test_03_direct_first_queue_filters_search_and_pool_warnings(self) -> None:
        self._require_fixtures(listing_ids=("L-tzv-sysengineer", "L-vsba-tech"))
        self._open_static()
        # Today "Next to apply" has channel badges
        today_badges = self.chrome.eval("document.querySelectorAll('[data-listing-id] .badge').length")
        self.assertGreater(today_badges, 0)

        self.chrome.eval("go('queue')")
        # Cards render inside per-category <details> groups, so DOM order is not
        # ranking order. Assert invariants on the ranked queue rather than
        # hard-coded snapshot counts (live data drifts as ads close).
        ranked = self.chrome.eval("qList().slice(0, 5).map(l => Boolean(isDirectCh(l)))")
        self.assertEqual(ranked, [True, True, True, True, True])
        ranked_ids = self.chrome.eval("qList().slice(0, 20).map(l => l.id)")
        self.assertIn("L-tzv-sysengineer", ranked_ids)
        self.assertIn("L-vsba-tech", ranked_ids)

        # SEEK / high-pool warnings render on aggregator ads.
        seek_warns = self.chrome.eval("document.querySelectorAll('.poolwarn').length")
        self.assertGreaterEqual(seek_warns, 1)
        self.assertIn("Pair with Direct Outreach", self.chrome.eval("document.querySelector('.poolwarn').textContent"))

        # Filter pills narrow the queue and every rendered card obeys the filter.
        def _filter(fkey: str) -> tuple[int, int]:
            self.chrome.eval(f"document.querySelector('[data-qf=\"{fkey}\"]').click()")
            return (
                int(self.chrome.eval("qList().length")),
                int(self.chrome.eval("document.querySelectorAll('.q').length")),
            )

        direct_n, direct_rendered = _filter("direct")
        self.assertGreater(direct_n, 0)
        self.assertEqual(direct_rendered, direct_n)
        self.assertTrue(self.chrome.eval("qList().every(l => Boolean(isDirectCh(l)))"))

        near_n, near_rendered = _filter("near")
        self.assertGreater(near_n, 0)
        self.assertEqual(near_rendered, near_n)
        self.assertTrue(self.chrome.eval("qList().every(l => Boolean(l.near))"))

        a_n, a_rendered = _filter("A")
        self.assertGreater(a_n, 0)
        self.assertEqual(a_rendered, a_n)
        self.assertTrue(self.chrome.eval("qList().every(l => l.track === 'A')"))

        b_n, b_rendered = _filter("B")
        self.assertGreater(b_n, 0)
        self.assertEqual(b_rendered, b_n)
        self.assertTrue(self.chrome.eval("qList().every(l => l.track === 'B')"))

        _filter("all")

        # '/' focuses #search, typing retains focus & filters the queue.
        # Use a token from the current top-ranked listing so the assertion does
        # not depend on one snapshot keyword still existing in live data.
        token = self.chrome.eval(
            "(() => { const l = qList()[0] || {};"
            " const m = String(l.company || '').match(/[A-Za-z]{3,}/);"
            " return m ? m[0] : 'SEEK'; })()"
        )
        self.assertTrue(token)
        self.chrome.press_key("/")
        self.assertEqual(self.chrome.eval("document.activeElement.id"), "search")
        self.chrome.type_chars(token)
        self.assertEqual(self.chrome.eval("document.activeElement.id"), "search")
        self.assertGreaterEqual(int(self.chrome.eval("qList().length")), 1)
        self.assertTrue(self.chrome.eval(
            "qList().every(l => [l.company, l.role, l.notes, l.jd_text, l.gaps,"
            " l.location, l.pay, l.outreach_target].join(' ').toLowerCase()"
            f".includes({json.dumps(token.lower())}))"
        ))
        self.chrome.press_key("Escape")
        self.assertNotEqual(self.chrome.eval("document.activeElement.id"), "search")
        self.assertEqual(self.chrome.errors(), [])

    def test_04_answer_bank_drawer_quick_chips_and_knockout_guard(self) -> None:
        self._require_fixtures(listing_ids=("L-pmps-grounds", "L-vsba-tech"))
        self._open_static()
        self.chrome.eval("document.querySelector('#ab-btn').click()")
        self.assertTrue(self.chrome.eval("document.querySelector('#ab-drawer').classList.contains('on')"))
        ab_text = self.chrome.eval("document.querySelector('#ab-drawer').textContent")
        for expected in ("Balaclava VIC 3183", "8+ years", "AZ-900", "CPCCWHS101", "Knockout Guard"):
            self.assertIn(expected, ab_text)
        for name, pat in _dynamic_forbidden_patterns():
            self.assertIsNone(pat.search(ab_text), f"Forbidden {name} in Answer Bank DOM")

        # Typing in #ab-filter preserves focus
        self.assertEqual(self.chrome.eval("document.activeElement.id"), "ab-filter")
        self.chrome.type_chars("Balaclava")
        self.assertEqual(self.chrome.eval("document.activeElement.id"), "ab-filter")

        # Test clipboard spy + execCommand fallback
        self.chrome.eval("window.__m3Spies.clipboardReject = true; window.__m3Spies.copied = [];")
        self.chrome.eval("document.querySelector('#ab-body [data-ab-copy]').click()")
        self.chrome.pump(0.1)
        copied = self.chrome.eval("window.__m3Spies.copied")
        self.assertTrue(any("EXEC:" in c for c in copied), f"Expected execCommand fallback copy: {copied}")

        # Keyboard shortcuts (1-4, /, j) are ignored while #ab-drawer is open (focus on a chip button)
        self.chrome.eval("document.querySelector('#ab-body [data-ab-copy]').focus()")
        self.chrome.press_key("2")
        self.chrome.press_key("/")
        self.assertEqual(self.chrome.eval("tab"), "today")
        self.assertNotEqual(self.chrome.eval("document.activeElement.id"), "search")
        self.assertTrue(self.chrome.eval("document.querySelector('#ab-drawer').classList.contains('on')"))

        self.chrome.press_key("Escape")
        self.assertFalse(self.chrome.eval("document.querySelector('#ab-drawer').classList.contains('on')"))

        # Per-card Knockout Guard on L-pmps-grounds & quick chips copy
        self.chrome.eval("go('queue')")
        ko_text = self.chrome.eval("document.querySelector('[data-listing-id=\"L-pmps-grounds\"] .kobox').textContent")
        self.assertIn("Knockout Guard", ko_text)
        for name, pat in _dynamic_forbidden_patterns():
            self.assertIsNone(pat.search(ko_text), f"Forbidden {name} in listing kobox")

        self.chrome.eval("window.__m3Spies.clipboardReject = false; window.__m3Spies.copied = [];")
        self.chrome.eval("document.querySelector('[data-listing-id=\"L-vsba-tech\"] .chip').click()")
        self.chrome.pump(0.1)
        self.assertIn("Australian Citizen", self.chrome.eval("window.__m3Spies.copied[0] || ''"))
        self.assertEqual(self.chrome.errors(), [])

    def test_05_cover_note_pitch_fallback_and_outreach_modal(self) -> None:
        self._require_fixtures(listing_ids=("L-vsba-tech", "L-chandler", "L-ahpra-cloud"))
        self._open_static()
        self.chrome.eval("go('queue')")

        # L-vsba-tech has cover_md
        self.chrome.eval("window.__m3Spies.copied = [];")
        self.chrome.eval("document.querySelector('[data-listing-id=\"L-vsba-tech\"] [data-action=\"copy-cover\"]').click()")
        self.chrome.pump(0.1)
        self.assertGreater(len(self.chrome.eval("window.__m3Spies.copied[0] || ''")), 200)

        # L-chandler lacks cover_md -> Step 3 renders Copy Pitch fallback
        btn_txt = self.chrome.eval("document.querySelector('[data-listing-id=\"L-chandler\"] [data-action=\"copy-cover\"]').textContent")
        self.assertIn("Copy Pitch", btn_txt)
        self.chrome.eval("window.__m3Spies.copied = [];")
        self.chrome.eval("document.querySelector('[data-listing-id=\"L-chandler\"] [data-action=\"copy-cover\"]').click()")
        self.chrome.pump(0.1)
        self.assertIn("Chandler Services", self.chrome.eval("window.__m3Spies.copied[0] || ''"))

        # Outreach modal with email to_hint (L-vsba-tech)
        self.chrome.eval("document.querySelector('[data-listing-id=\"L-vsba-tech\"] [data-action=\"outreach\"]').click()")
        self.assertTrue(self.chrome.eval("document.querySelector('#outreachmodal').classList.contains('on')"))
        mailto_vsba = self.chrome.eval("document.querySelector('#om-mailto').getAttribute('href')")
        self.assertTrue(mailto_vsba.startswith("mailto:Reshmy.SuvarnaPrabha@education.vic.gov.au?subject="))

        # Key '2' must NOT switch tabs while modal is open
        self.chrome.press_key("1")
        self.assertEqual(self.chrome.eval("tab"), "queue")
        self.chrome.press_key("Escape")
        self.assertFalse(self.chrome.eval("document.querySelector('#outreachmodal').classList.contains('on')"))

        # Outreach modal with non-email to_hint (L-ahpra-cloud) -> mailto:?subject=...
        self.chrome.eval("document.querySelector('[data-listing-id=\"L-ahpra-cloud\"] [data-action=\"outreach\"]').click()")
        mailto_ahpra = self.chrome.eval("document.querySelector('#om-mailto').getAttribute('href')")
        self.assertTrue(mailto_ahpra.startswith("mailto:?subject="), f"Unexpected mailto for non-email hint: {mailto_ahpra}")
        # EMAIL_ONLY_RE rejects query/fragment/path/colon/comma/semicolon suffixes
        for bad_to in (
            "foo@bar.com?subject=x",
            "foo@bar.com&bcc=x",
            "foo@bar.com#frag",
            "foo@bar.com/path",
            "foo@bar.com\\x",
            "mailto:foo@bar.com",
            "foo@bar.com,bad",
            "foo@bar.com;bad",
        ):
            self.chrome.eval(f"document.querySelector('#om-to').value = {json.dumps(bad_to)}; refreshMailto();")
            bad_href = self.chrome.eval("document.querySelector('#om-mailto').getAttribute('href')")
            self.assertTrue(bad_href.startswith("mailto:?subject="), f"Expected rejected recipient for {bad_to}, got {bad_href}")
        self.chrome.press_key("Escape")

        # Today Follow-Up Composer for d103721a (Hawkmoon) and g05680496 (>=7d due)
        self.chrome.eval("go('today')")
        self.chrome.eval("document.querySelector('[data-app-id=\"d103721a\"] button').click()")
        self.assertTrue(self.chrome.eval("document.querySelector('#outreachmodal').classList.contains('on')"))
        self.assertIn("Hawkmoon", self.chrome.eval("document.querySelector('#om-title').textContent"))
        self.chrome.press_key("Escape")
        self.assertEqual(self.chrome.errors(), [])

    def test_06_pdf_modal_all_13_pdfs_and_blob_revoke(self) -> None:
        self._open_static()
        self.chrome.eval("window.__m3Spies.createdUrls = []; window.__m3Spies.revokedUrls = [];")
        self.chrome.eval("document.querySelector('#pdfs-btn').click()")
        self.assertTrue(self.chrome.eval("document.querySelector('#pdfmodal').classList.contains('on')"))
        self.assertEqual(self.chrome.eval("document.querySelectorAll('#pdfpicker option').length"), 13)
        self.assertTrue(self.chrome.eval("document.querySelector('#pdfframe').getAttribute('src').startsWith('blob:')"))
        self.assertTrue(self.chrome.eval("document.querySelector('#pdfnew').getAttribute('href').startsWith('blob:')"))
        self.assertTrue(self.chrome.eval("document.querySelector('#pdfdata').getAttribute('href').startsWith('data:application/pdf;base64,')"))

        # Switch PDF in picker -> revokes previous blob URL
        self.chrome.eval("""(() => {
            const p = document.querySelector('#pdfpicker');
            p.value = p.options[p.options.length - 1].value;
            p.dispatchEvent(new Event('change'));
        })()""")
        self.chrome.pump(0.1)
        self.assertGreaterEqual(self.chrome.eval("window.__m3Spies.revokedUrls.length"), 1)

        # Close modal via Escape -> revokes current blob URL synchronously
        before_rev = self.chrome.eval("window.__m3Spies.revokedUrls.length")
        self.chrome.press_key("Escape")
        self.assertFalse(self.chrome.eval("document.querySelector('#pdfmodal').classList.contains('on')"))
        after_rev = self.chrome.eval("window.__m3Spies.revokedUrls.length")
        self.assertGreater(after_rev, before_rev)
        self.assertEqual(self.chrome.eval("document.querySelector('#pdfframe').getAttribute('src')"), "about:blank")
        self.assertEqual(self.chrome.errors(), [])

    def test_07_dual_mode_server_api_apply_notes_nudges_and_workflow(self) -> None:
        self._require_fixtures(listing_ids=("L-ahpra-cloud", "L-vsba-tech"))
        self.chrome.navigate(f"{self.base_url}/", wait_js="Boolean(document.querySelector('#nav button'))")
        self.chrome.eval("localStorage.clear()")
        self.chrome.reload()
        self.chrome.wait_for("document.querySelector('#srv-badge').textContent.includes('Local Server')")

        # Submit direct & seek_search listings -> preserve exact channel_type
        self.chrome.eval("go('queue')")
        self.chrome.eval("document.querySelector('[data-listing-id=\"L-vsba-tech\"] .btn.ok').click()")
        self.chrome.wait_for("Boolean(ov['L:L-vsba-tech'] && ov['L:L-vsba-tech'].server_id && ov['L:L-vsba-tech'].dirty === false)")
        self.assertIsNone(self.chrome.eval("ov['L:L-vsba-tech'].status ?? null"))
        self.chrome.eval("document.querySelector('[data-listing-id=\"L-ahpra-cloud\"] .btn.ok').click()")
        self.chrome.wait_for("Boolean(ov['L:L-ahpra-cloud'] && ov['L:L-ahpra-cloud'].server_id && ov['L:L-ahpra-cloud'].dirty === false)")
        self.assertIsNone(self.chrome.eval("ov['L:L-ahpra-cloud'].status ?? null"))

        posts = [c[2] for c in self.server.calls if c[0] == "POST" and c[1] == "/api/applications"]
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0]["channel"], "direct")
        self.assertEqual(posts[1]["channel"], "seek_search")

        # Reload -> zero duplicates in Pipeline
        self.chrome.reload()
        self.chrome.wait_for("document.querySelector('#srv-badge').textContent.includes('Local Server')")
        self.chrome.eval("go('pipeline')")
        vsba_cards = self.chrome.eval("Array.from(document.querySelectorAll('.k b')).filter(b => b.textContent.includes('VSBA')).length")
        self.assertEqual(vsba_cards, 1)

        # Focus-preserving inline note edit + server persistence across reload
        self.chrome.eval("tgl('d103721a')")
        self.assertEqual(self.chrome.eval("document.activeElement.id"), "n-d103721a")
        self.chrome.type_chars(" [M3-NOTE]")
        self.assertEqual(self.chrome.eval("document.activeElement.id"), "n-d103721a")
        self.chrome.eval("flushNote('d103721a', document.getElementById('n-d103721a').value)")
        self.chrome.wait_for("Boolean(ov['d103721a'] && ov['d103721a'].dirty === false)")
        self.chrome.reload()
        self.chrome.wait_for("document.querySelector('#srv-badge').textContent.includes('Local Server')")
        self.chrome.eval("go('pipeline')")
        self.assertIn("[M3-NOTE]", self.chrome.eval("document.getElementById('np-d103721a').textContent"))

        # Immediate action leads + >=7d Mark Followed nudge
        self.chrome.eval("go('today')")
        today_txt = self.chrome.eval("document.querySelector('#main').textContent")
        for lead in ("Hawkmoon", "Staff Australia", "Save Group", "ANGRYchair"):
            self.assertIn(lead, today_txt)
        self.assertIsNotNone(self.chrome.eval("document.querySelector('[data-app-id=\"g05680496\"]')"))
        self.chrome.eval("markFollowed('g05680496')")
        self.chrome.wait_for("!document.querySelector('[data-app-id=\"g05680496\"]') && Boolean(ov['g05680496'] && ov['g05680496'].dirty === false)")
        upd_calls = [c[2] for c in self.server.calls if c[0] == "POST" and c[1] == "/api/applications/update" and c[2].get("id") == "g05680496"]
        self.assertTrue(any("followed_at" in u for u in upd_calls))

        # Rejected -> archive in connected mode sets archived: true, decrements active counts, and persists across reload
        self.chrome.eval("go('pipeline')")
        before_active = self.chrome.eval("allActive().length")
        self.chrome.eval("""(() => {
            const selEl = document.querySelector('[data-app-id="dc47f66b"] select');
            selEl.value = 'rejected';
            selEl.dispatchEvent(new Event('change'));
        })()""")
        self.chrome.wait_for("Boolean(ov['dc47f66b'] && ov['dc47f66b'].dirty === false) && !S.active.some(a => a.id === 'dc47f66b')")
        self.assertEqual(self.chrome.eval("allActive().length"), before_active - 1)
        self.assertEqual(self.chrome.eval("document.querySelectorAll('.col .k').length"), before_active - 1)
        self.assertIn(str(before_active - 1), self.chrome.eval("document.querySelector('#nav').textContent"))
        rej_calls = [c[2] for c in self.server.calls if c[0] == "POST" and c[1] == "/api/applications/update" and c[2].get("id") == "dc47f66b"]
        self.assertTrue(any(u.get("status") == "rejected" and u.get("archived") is True for u in rej_calls), f"Missing rejected+archived update: {rej_calls}")
        self.chrome.reload()
        self.chrome.wait_for("document.querySelector('#srv-badge').textContent.includes('Local Server')")
        self.assertEqual(self.chrome.eval("allActive().length"), before_active - 1)

        # Connected Mode: Queue-submitted listing (L-vsba-tech -> srvId) marked Rejected -> archive must NOT resurrect as phantom
        self.chrome.eval("go('pipeline')")
        vsba_srv_id = self.chrome.eval("ov['L:L-vsba-tech'] && ov['L:L-vsba-tech'].server_id")
        self.assertTrue(bool(vsba_srv_id), f"Missing server_id for L-vsba-tech: {vsba_srv_id}")
        before_vsba_rej = self.chrome.eval("allActive().length")
        self.chrome.eval(f"""(() => {{
            const selEl = document.querySelector('[data-app-id="{vsba_srv_id}"] select');
            selEl.value = 'rejected';
            selEl.dispatchEvent(new Event('change'));
        }})()""")
        self.chrome.wait_for(
            f"Boolean(ov['{vsba_srv_id}'] && ov['{vsba_srv_id}'].dirty === false) "
            f"&& Boolean(ov['L:L-vsba-tech'] && ov['L:L-vsba-tech'].archived === true && ov['L:L-vsba-tech'].dirty === false) "
            f"&& !S.active.some(a => a.id === '{vsba_srv_id}')"
        )
        self.assertEqual(self.chrome.eval("allActive().length"), before_vsba_rej - 1)
        self.chrome.eval("go('today')")
        self.assertEqual(self.chrome.eval("document.querySelector('.grid.g3 .card div:nth-child(2)').textContent"), str(before_vsba_rej - 1))
        self.chrome.eval("go('pipeline')")
        self.assertEqual(self.chrome.eval("allActive().length"), before_vsba_rej - 1)
        self.assertEqual(self.chrome.eval("document.querySelectorAll('.col .k').length"), before_vsba_rej - 1)
        self.assertIsNone(self.chrome.eval("document.querySelector('[data-app-id=\"L:L-vsba-tech\"]')"))
        self.chrome.reload()
        self.chrome.wait_for("document.querySelector('#srv-badge').textContent.includes('Local Server')")
        self.chrome.eval("go('pipeline')")
        self.assertEqual(self.chrome.eval("allActive().length"), before_vsba_rej - 1)
        self.assertEqual(self.chrome.eval("document.querySelectorAll('.col .k').length"), before_vsba_rej - 1)
        self.assertIsNone(self.chrome.eval("document.querySelector('[data-app-id=\"L:L-vsba-tech\"]')"))

        # Move L-ahpra-cloud through screen -> final, verify Interview column + sync/rebuild persistence (BUG-2)
        ahpra_srv_id = self.chrome.eval("ov['L:L-ahpra-cloud'] && ov['L:L-ahpra-cloud'].server_id")
        self.assertTrue(bool(ahpra_srv_id), f"Missing server_id for L-ahpra-cloud: {ahpra_srv_id}")
        has_final_opt = self.chrome.eval(
            f"Array.from(document.querySelector('[data-app-id=\"{ahpra_srv_id}\"] select').options).some(o => o.value === 'final')"
        )
        self.assertTrue(has_final_opt, "Pipeline select missing 'final' option")
        self.chrome.eval(f"""(() => {{
            const selEl = document.querySelector('[data-app-id="{ahpra_srv_id}"] select');
            selEl.value = 'screen';
            selEl.dispatchEvent(new Event('change'));
        }})()""")
        self.chrome.wait_for(f"Boolean(ov['{ahpra_srv_id}'] && ov['{ahpra_srv_id}'].dirty === false)")
        self.chrome.eval(f"""(() => {{
            const selEl = document.querySelector('[data-app-id="{ahpra_srv_id}"] select');
            selEl.value = 'final';
            selEl.dispatchEvent(new Event('change'));
        }})()""")
        self.chrome.wait_for(f"Boolean(ov['{ahpra_srv_id}'] && ov['{ahpra_srv_id}'].dirty === false)")
        in_interview_col = self.chrome.eval(
            f"document.querySelector('[data-app-id=\"{ahpra_srv_id}\"]').closest('.col').querySelector('h4').textContent.includes('Interview')"
        )
        self.assertTrue(in_interview_col)

        # Insights Workflow Panel buttons + Git Push CLI
        self.chrome.eval("go('insights')")
        self.assertIn("origin main", self.chrome.eval("document.querySelector('#wf-cmd-git').textContent"))
        self.chrome.eval("document.querySelector('#wf-sync-btn').click()")
        self.chrome.wait_for("!srv.busy && !document.querySelector('#wf-refresh-btn').disabled && srv.lastMsg.includes('Synced:')")
        self.chrome.eval("document.querySelector('#wf-refresh-btn').click()")
        self.chrome.wait_for("!srv.busy && !document.querySelector('#wf-rebuild-btn').disabled && srv.lastMsg.includes('Refreshed:')")
        self.chrome.eval("document.querySelector('#wf-rebuild-btn').click()")
        self.chrome.wait_for("!srv.busy && Boolean(window.__jccRebuilt) && srv.lastMsg.includes('Rebuilt')")
        post_paths = [c[1] for c in self.server.calls if c[0] == "POST"]
        self.assertIn("/api/sync-ui", post_paths)
        self.assertIn("/api/refresh", post_paths)
        self.assertIn("/api/rebuild", post_paths)

        # Reload after sync + rebuild: L-ahpra-cloud must stay 'final' (never reverted to 'applied')
        self.chrome.reload()
        self.chrome.wait_for("document.querySelector('#srv-badge').textContent.includes('Local Server')")
        self.chrome.eval("go('pipeline')")
        persisted_status = self.chrome.eval(
            f"(S.active.find(a => a.id === '{ahpra_srv_id}') || {{}}).status"
        )
        self.assertEqual(persisted_status, "final")
        self.assertTrue(
            self.chrome.eval(
                f"document.querySelector('[data-app-id=\"{ahpra_srv_id}\"]').closest('.col').querySelector('h4').textContent.includes('Interview')"
            )
        )
        self.assertEqual(self.chrome.errors(), [])

    def test_08_static_mode_fallback_workflow_panel_and_keyboard_safety(self) -> None:
        # Uses the "AHPRA" search fixture (L-ahpra-cloud) plus app d103721a.
        self._require_fixtures(listing_ids=("L-ahpra-cloud",), app_ids=("d103721a",))
        self._open_static()
        self.chrome.eval("go('insights')")
        wf_txt = self.chrome.eval("document.querySelector('#workflow-panel').textContent")
        self.assertIn("Static / Offline Mode", wf_txt)
        self.assertIn("job_cli.py sync-ui", wf_txt)
        self.assertIn("deploy_gcloud.sh", wf_txt)
        self.assertIn("origin main", self.chrome.eval("document.querySelector('#wf-cmd-git').textContent"))

        # importData(f) rejects null / array JSON without overwriting ov, accepts valid object
        self.chrome.eval("ov = { keep: { status: 'screen' } }; save();")
        for bad_json in ("null", "[]", '"str"', "123"):
            self.chrome.eval(f"importData(new File([{json.dumps(bad_json)}], 'bad.json', {{type:'application/json'}}))")
            self.chrome.pump(0.1)
            self.assertEqual(self.chrome.eval("ov.keep && ov.keep.status"), "screen", f"ov overwritten by {bad_json}")
        self.chrome.eval("""importData(new File(['{"g05680496":"corrupt-str","restored":{"status":"offer"}}'], 'ok.json', {type:'application/json'}))""")
        self.chrome.wait_for("Boolean(ov.restored && ov.restored.status === 'offer')")
        self.assertIsNone(self.chrome.eval("ov.g05680496 ?? null"))
        # Startup localStorage sanitization + runtime o(id) guard against corrupt primitive entries
        self.chrome.eval("localStorage.setItem('jcc.v2', JSON.stringify({ g05680496: 'corrupt-str', keep: { status: 'screen' } }));")
        self.chrome.reload()
        self.assertIsNone(self.chrome.eval("ov.g05680496 ?? null"))
        self.assertEqual(self.chrome.eval("ov.keep && ov.keep.status"), "screen")
        self.chrome.eval("ov.g05680496 = 'corrupt-str'; onNoteInput('g05680496', 'recovered-note');")
        self.assertEqual(self.chrome.eval("ov.g05680496 && ov.g05680496.note"), "recovered-note")
        self.chrome.eval("localStorage.clear(); ov = {}; save(); render();")

        # Static Rejected -> archive updates allActive(), Today KPI, Pipeline badge, and visible column cards
        self.chrome.eval("go('pipeline')")
        before_static = self.chrome.eval("allActive().length")
        self.chrome.eval("""(() => {
            const selEl = document.querySelector('[data-app-id="d103721a"] select');
            selEl.value = 'rejected';
            selEl.dispatchEvent(new Event('change'));
        })()""")
        self.chrome.pump(0.1)
        self.assertEqual(self.chrome.eval("allActive().length"), before_static - 1)
        self.assertEqual(self.chrome.eval("document.querySelectorAll('.col .k').length"), before_static - 1)
        self.assertEqual(self.chrome.eval("ov['d103721a'].status"), "rejected")
        self.assertTrue(self.chrome.eval("ov['d103721a'].archived === true"))
        self.chrome.eval("go('today')")
        self.assertEqual(self.chrome.eval("document.querySelector('.grid.g3 .card div:nth-child(2)').textContent"), str(before_static - 1))

        # Keyboard shortcuts while typing inside #search must NOT switch tabs
        self.chrome.eval("go('queue')")
        self.chrome.eval("document.querySelector('#search').focus()")
        self.chrome.type_chars("1")
        self.assertEqual(self.chrome.eval("tab"), "queue")
        self.chrome.eval("document.querySelector('#search').value = ''; document.querySelector('#search').dispatchEvent(new Event('input')); document.querySelector('#search').blur();")

        # Regression: press 'j' twice -> filter #search down to 1 item -> k/j navigate cleanly with active .q.sel
        self.chrome.press_key("j")
        self.chrome.press_key("j")
        self.assertEqual(self.chrome.eval("sel"), 2)
        self.chrome.eval("document.querySelector('#search').focus()")
        self.chrome.type_chars("AHPRA")
        self.chrome.eval("document.querySelector('#search').blur()")
        self.assertEqual(self.chrome.eval("document.querySelectorAll('.q').length"), 1)
        self.assertEqual(self.chrome.eval("sel"), 0)
        self.assertIsNotNone(self.chrome.eval("document.querySelector('.q.sel')"))
        self.chrome.press_key("k")
        self.assertEqual(self.chrome.eval("sel"), 0)
        self.assertIsNotNone(self.chrome.eval("document.querySelector('.q.sel')"))
        self.chrome.press_key("j")
        self.assertEqual(self.chrome.eval("sel"), 0)
        self.assertIsNotNone(self.chrome.eval("document.querySelector('.q.sel')"))
        # Force sel out of bounds and verify 'k' recovers cleanly
        self.chrome.eval("sel = 5;")
        self.chrome.press_key("k")
        self.assertEqual(self.chrome.eval("sel"), 0)
        self.assertIsNotNone(self.chrome.eval("document.querySelector('.q.sel')"))

        # Clear search, verify 'j' advances selection and '1' switches tab
        self.chrome.eval("document.querySelector('#search').value = ''; document.querySelector('#search').dispatchEvent(new Event('input'));")
        self.chrome.press_key("j")
        self.assertEqual(self.chrome.eval("sel"), 1)
        self.chrome.press_key("1")
        self.assertEqual(self.chrome.eval("tab"), "today")
        self.assertEqual(self.chrome.errors(), [])

    def test_09_note_timer_race_archive_stage_follow_and_sync_rebuild(self) -> None:
        self._require_fixtures(
            listing_ids=("L-ahpra-cloud",),
            app_ids=("d103721a", "dc47f66b", "g05680496"),
        )
        self._open_connected()

        # 1. Submit L-ahpra-cloud -> Pipeline -> input note -> immediately select 'archive' (no blur)
        self.chrome.eval("submitted('L-ahpra-cloud')")
        self.chrome.wait_for("Boolean(ov['L:L-ahpra-cloud'] && ov['L:L-ahpra-cloud'].server_id)")
        ahpra_id = self.chrome.eval("ov['L:L-ahpra-cloud'].server_id")
        self.chrome.eval("go('pipeline')")
        self.chrome.eval(f"tgl('{ahpra_id}')")
        self.chrome.eval(f"""(() => {{
            const ta = document.querySelector('#n-{ahpra_id}');
            ta.value = 'Timer race note 800ms';
            ta.dispatchEvent(new Event('input'));
            const selEl = document.querySelector('[data-app-id="{ahpra_id}"] select');
            selEl.value = 'archive';
            selEl.dispatchEvent(new Event('change'));
        }})()""")
        self.chrome.pump(0.9)
        self.assertEqual(self.chrome.errors(), [])
        self.assertNotIn("server sync failed", self.chrome.eval("document.querySelector('#toast').textContent || ''"))
        self.assertEqual(self.chrome.eval("noteTimers.size"), 0)
        arch1 = next((a for a in self.server.archived if a.get("id") == ahpra_id), None)
        self.assertIsNotNone(arch1)
        self.assertEqual(arch1["notes"], "Timer race note 800ms")
        upd_calls_1 = [c for c in self.server.calls if c[0] == "POST" and c[1] == "/api/applications/update" and c[2].get("id") == ahpra_id]
        self.assertEqual(len(upd_calls_1), 1)

        # 2. Repeat with 'rejected' on dc47f66b
        self.chrome.eval(f"""(() => {{
            const ta = document.querySelector('#n-dc47f66b');
            ta.value = 'Rejected timer race note';
            ta.dispatchEvent(new Event('input'));
            const selEl = document.querySelector('[data-app-id="dc47f66b"] select');
            selEl.value = 'rejected';
            selEl.dispatchEvent(new Event('change'));
        }})()""")
        self.chrome.pump(0.9)
        self.assertEqual(self.chrome.errors(), [])
        arch2 = next((a for a in self.server.archived if a.get("id") == "dc47f66b"), None)
        self.assertIsNotNone(arch2)
        self.assertEqual(arch2["status"], "rejected")
        self.assertEqual(arch2["notes"], "Rejected timer race note")

        # 3. Stage race on d103721a: input note -> immediately change stage to 'screen'
        self.chrome.eval("""(() => {
            const ta = document.querySelector('#n-d103721a');
            ta.value = 'Stage race note';
            ta.dispatchEvent(new Event('input'));
            const selEl = document.querySelector('[data-app-id="d103721a"] select');
            selEl.value = 'screen';
            selEl.dispatchEvent(new Event('change'));
        })()""")
        self.chrome.pump(0.9)
        self.chrome.eval("refreshFromServerData().then(() => render())")
        self.chrome.pump(0.2)
        srv_d10 = next(a for a in self.server.apps if a.get("id") == "d103721a")
        self.assertEqual(srv_d10["status"], "screen")
        self.assertEqual(srv_d10["notes"], "Stage race note")
        self.assertEqual(self.chrome.eval("S.active.find(a => a.id === 'd103721a').notes"), "Stage race note")
        self.assertEqual(self.chrome.eval("S.active.find(a => a.id === 'd103721a').status"), "screen")

        # 4. Follow race on g05680496: input note -> immediately markFollowed
        self.chrome.eval("""(() => {
            const ta = document.querySelector('#n-g05680496');
            ta.value = 'Follow race note';
            ta.dispatchEvent(new Event('input'));
            markFollowed('g05680496');
        })()""")
        self.chrome.pump(0.9)
        self.assertEqual(self.chrome.errors(), [])
        srv_g05 = next(a for a in self.server.apps if a.get("id") == "g05680496")
        self.assertTrue(bool(srv_g05.get("followed_at")))
        self.assertEqual(srv_g05["notes"], "Follow race note")

        # 5. Sync race on d103721a: input note replacing previous -> immediately click #wf-sync-btn
        calls_before_sync = len(self.server.calls)
        self.chrome.eval("""(() => {
            const ta = document.querySelector('#n-d103721a');
            ta.value = 'Exact sync note';
            ta.dispatchEvent(new Event('input'));
            go('insights');
            document.querySelector('#wf-sync-btn').click();
        })()""")
        self.chrome.wait_for("!srv.busy && srv.lastMsg.includes('Synced:')")
        self.chrome.pump(0.9)
        self.assertEqual(self.chrome.errors(), [])
        self.assertEqual(self.chrome.eval("noteTimers.size"), 0)
        srv_d10_after = next(a for a in self.server.apps if a.get("id") == "d103721a")
        self.assertEqual(srv_d10_after["notes"], "Exact sync note")
        post_seq = [c[1] for c in self.server.calls[calls_before_sync:] if c[0] == "POST"]
        self.assertIn("/api/applications/update", post_seq)
        self.assertIn("/api/sync-ui", post_seq)
        self.assertLess(post_seq.index("/api/applications/update"), post_seq.index("/api/sync-ui"))

        # 6. Same-tick flushNote (textarea onchange) followed immediately by select change ('archive')
        self.chrome.eval("go('pipeline')")
        self.chrome.eval("""(() => {
            const ta = document.querySelector('#n-g05680496');
            ta.value = 'Same tick flush archive note';
            ta.dispatchEvent(new Event('change'));
            const selEl = document.querySelector('[data-app-id="g05680496"] select');
            selEl.value = 'archive';
            selEl.dispatchEvent(new Event('change'));
        })()""")
        self.chrome.pump(0.9)
        self.assertEqual(self.chrome.errors(), [])
        arch_g05 = next((a for a in self.server.archived if a.get("id") == "g05680496"), None)
        self.assertIsNotNone(arch_g05)
        self.assertEqual(arch_g05["notes"], "Same tick flush archive note")

    def test_10_multi_tab_local_storage_sync_and_contended_actions(self) -> None:
        self._require_fixtures(
            listing_ids=("L-vsba-tech",),
            app_ids=("d103721a", "dc47f66b"),
        )
        self._open_connected()
        tab2 = self.chrome.open_tab(
            self.base_url + "/",
            wait_js="Boolean(document.querySelector('#srv-badge')) && srv.checked",
        )
        try:
            tab2.wait_for("document.querySelector('#srv-badge').textContent.includes('Local Server')")

            # 1. Tab 1 submits L-vsba-tech -> Tab 2 removes it from queue() via storage event + refresh without reload
            self.chrome.eval("submitted('L-vsba-tech')")
            self.chrome.wait_for("Boolean(ov['L:L-vsba-tech'] && ov['L:L-vsba-tech'].server_id)")
            tab2.wait_for("!queue().some(l => l.id === 'L-vsba-tech')")
            tab2.pump(0.25)

            # 2. Tab 2 edits note on d103721a -> localStorage['jcc.v2'] still preserves L:L-vsba-tech (no clobber)
            tab2.eval("go('pipeline')")
            tab2.eval("onNoteInput('d103721a', 'Tab2 note'); flushNote('d103721a', 'Tab2 note');")
            tab2.wait_for("Boolean(ov['d103721a'] && ov['d103721a'].dirty === false)")
            stored_keys = tab2.eval("Object.keys(JSON.parse(localStorage.getItem('jcc.v2') || '{}'))")
            self.assertIn("L:L-vsba-tech", stored_keys)
            self.assertIn("d103721a", stored_keys)

            # 3. Tab 1 archives dc47f66b -> Tab 2 removes dc47f66b from allActive() cleanly
            self.chrome.eval("go('pipeline')")
            self.chrome.eval("setStatus('dc47f66b', 'archive')")
            self.chrome.wait_for("!allActive().some(a => a.id === 'dc47f66b')")
            tab2.wait_for("!allActive().some(a => a.id === 'dc47f66b')")
            tab2.pump(0.25)

            self.assertEqual(self.chrome.errors(), [])
            self.assertEqual(tab2.errors(), [])
        finally:
            tab2.close()

    def test_11_static_linked_queue_stub_stage_progression_mirrors_server_id(self) -> None:
        self._open_static()
        # Simulate static/encrypted view where L:L-vsba-tech has server_id absent from static S.active
        self.chrome.eval("""
            importData(new File([JSON.stringify({
                'L:L-vsba-tech': {
                    applied_at: '2026-11-30',
                    channel: 'direct',
                    company: 'VSBA (Dept of Education VIC)',
                    role: 'Technology Advisor – Systems Support (VPSG4)',
                    server_id: '3a984ce8',
                    status: 'applied'
                }
            })], 'export.json', {type: 'application/json'}));
        """)
        self.chrome.wait_for("Boolean(ov['L:L-vsba-tech'] && ov['L:L-vsba-tech'].server_id === '3a984ce8')")
        self.chrome.eval("go('pipeline')")
        self.chrome.wait_for("Boolean(document.querySelector('[data-app-id=\"L:L-vsba-tech\"]'))")

        # Edit note and immediately advance stage to 'screen' on the L:L-vsba-tech card
        self.chrome.eval("""(() => {
            onNoteInput('L:L-vsba-tech', 'Updated static screen note');
            const selEl = document.querySelector('[data-app-id="L:L-vsba-tech"] select');
            selEl.value = 'screen';
            selEl.dispatchEvent(new Event('change'));
        })()""")
        self.chrome.pump(0.1)

        self.assertEqual(self.chrome.eval("ov['L:L-vsba-tech'] && ov['L:L-vsba-tech'].status"), "screen")
        self.assertTrue(self.chrome.eval("Boolean(ov['L:L-vsba-tech'] && ov['L:L-vsba-tech'].dirty)"))
        self.assertEqual(self.chrome.eval("ov['3a984ce8'] && ov['3a984ce8'].status"), "screen")
        self.assertTrue(self.chrome.eval("Boolean(ov['3a984ce8'] && ov['3a984ce8'].dirty)"))
        self.assertEqual(self.chrome.eval("ov['3a984ce8'] && ov['3a984ce8'].note"), "Updated static screen note")
        self.assertTrue(
            self.chrome.eval(
                "document.querySelector('[data-app-id=\"L:L-vsba-tech\"]').closest('.col').querySelector('h4').textContent.includes('Screening')"
            )
        )

        # Advance further to 'final' -> mirrored onto 3a984ce8 and moves to Interview column
        self.chrome.eval("""(() => {
            const selEl = document.querySelector('[data-app-id="L:L-vsba-tech"] select');
            selEl.value = 'final';
            selEl.dispatchEvent(new Event('change'));
        })()""")
        self.chrome.pump(0.1)
        self.assertEqual(self.chrome.eval("ov['3a984ce8'] && ov['3a984ce8'].status"), "final")
        self.assertTrue(
            self.chrome.eval(
                "document.querySelector('[data-app-id=\"L:L-vsba-tech\"]').closest('.col').querySelector('h4').textContent.includes('Interview')"
            )
        )
        self.assertEqual(self.chrome.errors(), [])


if __name__ == "__main__":
    unittest.main()
