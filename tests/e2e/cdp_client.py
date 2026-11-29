"""Pure Python 3.13.5 stdlib Chrome DevTools Protocol (CDP) client & session manager."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


class CDPError(RuntimeError):
    """Base error for CDP and WebSocket failures."""


class CDPProtocolError(CDPError):
    """Raised when CDP returns a protocol error response."""


class JSEvalError(CDPError):
    """Raised when Runtime.evaluate throws an uncaught JS exception."""


_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocketClient:
    """Minimal RFC 6455 WebSocket client implemented solely with Python stdlib."""

    def __init__(self, ws_url: str, timeout: float = 15.0) -> None:
        parsed = urlparse(ws_url)
        if parsed.scheme not in ("ws", "wss"):
            raise ValueError(f"Unsupported WebSocket URL: {ws_url}")
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "wss" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query

        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        self._buf = bytearray()
        self._closed = False

        raw_key = os.urandom(16)
        ws_key = base64.b64encode(raw_key).decode("ascii")
        expected_accept = base64.b64encode(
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
                raise EOFError("Connection closed during WebSocket handshake")
            self._buf.extend(chunk)

        hdr_end = self._buf.index(b"\r\n\r\n") + 4
        hdr_bytes = bytes(self._buf[:hdr_end])
        del self._buf[:hdr_end]

        hdr_lines = hdr_bytes.decode("latin1").split("\r\n")
        if not hdr_lines or "101" not in hdr_lines[0]:
            raise CDPError(f"WebSocket handshake failed: {hdr_lines[0] if hdr_lines else ''}")
        headers = {}
        for line in hdr_lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        if headers.get("sec-websocket-accept") != expected_accept:
            raise CDPError("Invalid Sec-WebSocket-Accept header")

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self._sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise EOFError("WebSocket connection closed unexpectedly")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def send_frame(self, payload: str | bytes, opcode: int = 0x1) -> None:
        if self._closed:
            raise CDPError("WebSocket is closed")
        data = payload.encode("utf-8") if isinstance(payload, str) else payload
        length = len(data)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length <= 0xFFFF:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        self._sock.sendall(bytes(header) + masked)

    def _recv_raw_frame(self) -> tuple[bool, int, bytes]:
        b1, b2 = self._read_exact(2)
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            (length,) = struct.unpack("!H", self._read_exact(2))
        elif length == 127:
            (length,) = struct.unpack("!Q", self._read_exact(8))
        mask = self._read_exact(4) if masked else b""
        payload = self._read_exact(length) if length else b""
        if masked and payload:
            payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        return fin, opcode, payload

    def recv_frame(self, timeout: float | None = None) -> tuple[int, bytes]:
        prev_timeout = self._sock.gettimeout()
        if timeout is not None:
            self._sock.settimeout(timeout)
        try:
            chunks: list[bytes] = []
            msg_opcode: int | None = None
            while True:
                fin, opcode, payload = self._recv_raw_frame()
                if opcode == 0x8:  # Close
                    self._closed = True
                    raise EOFError("WebSocket closed by remote")
                if opcode == 0x9:  # Ping -> Pong
                    self.send_frame(payload, opcode=0xA)
                    continue
                if opcode == 0xA:  # Pong
                    continue
                if opcode != 0x0:
                    msg_opcode = opcode
                    chunks = [payload]
                else:
                    chunks.append(payload)
                if fin:
                    return (msg_opcode or 0x1), b"".join(chunks)
        finally:
            if timeout is not None:
                self._sock.settimeout(prev_timeout)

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


class CDPClient:
    """Synchronous JSON-RPC wrapper over WebSocketClient with CDP event capture."""

    def __init__(self, ws_url: str, timeout: float = 15.0) -> None:
        self.ws = WebSocketClient(ws_url, timeout=timeout)
        self._next_id = 0
        self.console_errors: list[dict[str, Any]] = []
        self.console_messages: list[dict[str, Any]] = []
        self.exceptions: list[dict[str, Any]] = []
        self.log_errors: list[dict[str, Any]] = []
        self.requests: list[dict[str, Any]] = []
        self.load_count = 0

    def _on_event(self, msg: dict[str, Any]) -> None:
        method = msg.get("method", "")
        params = msg.get("params") or {}
        if method == "Runtime.consoleAPICalled":
            ctype = params.get("type", "")
            args = [
                a.get("value", a.get("description", ""))
                for a in params.get("args", [])
            ]
            entry = {"source": "console", "level": ctype, "args": args, "text": " ".join(str(x) for x in args)}
            self.console_messages.append(entry)
            if ctype == "error":
                self.console_errors.append(entry)
        elif method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails") or {}
            exc = details.get("exception") or {}
            text = exc.get("description") or details.get("text") or "Uncaught JS exception"
            self.exceptions.append({"source": "exception", "level": "error", "text": text, "details": details})
        elif method == "Log.entryAdded":
            entry = params.get("entry") or {}
            if entry.get("level") == "error":
                self.log_errors.append(
                    {
                        "source": entry.get("source", "log"),
                        "level": "error",
                        "url": entry.get("url", ""),
                        "text": entry.get("text", ""),
                    }
                )
        elif method == "Page.loadEventFired":
            self.load_count += 1
        elif method == "Network.requestWillBeSent":
            req = params.get("request") or {}
            self.requests.append(
                {
                    "url": req.get("url", ""),
                    "method": req.get("method", "GET"),
                    "postData": req.get("postData"),
                    "type": params.get("type", ""),
                }
            )

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 15.0) -> dict[str, Any]:
        self._next_id += 1
        cmd_id = self._next_id
        payload = {"id": cmd_id, "method": method}
        if params:
            payload["params"] = params
        self.ws.send_frame(json.dumps(payload))

        deadline = time.monotonic() + timeout
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"CDP call timed out: {method}")
            _, raw = self.ws.recv_frame(timeout=rem)
            msg = json.loads(raw.decode("utf-8"))
            if "id" in msg and msg["id"] == cmd_id:
                if "error" in msg:
                    raise CDPProtocolError(f"{method}: {msg['error']}")
                return msg.get("result") or {}
            if "method" in msg:
                self._on_event(msg)

    def pump(self, duration: float = 0.15) -> None:
        deadline = time.monotonic() + duration
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            try:
                _, raw = self.ws.recv_frame(timeout=min(0.05, rem))
                msg = json.loads(raw.decode("utf-8"))
                if "method" in msg:
                    self._on_event(msg)
            except (TimeoutError, socket.timeout):
                break
            except EOFError:
                break

    def eval(self, expression: str, await_promise: bool = False, timeout: float = 15.0) -> Any:
        res = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": await_promise,
            },
            timeout=timeout,
        )
        if "exceptionDetails" in res:
            details = res["exceptionDetails"]
            exc = details.get("exception") or {}
            raise JSEvalError(exc.get("description") or details.get("text") or "JS evaluation error")
        return (res.get("result") or {}).get("value")

    def wait_for(self, predicate_js: str, timeout: float = 10.0, poll: float = 0.1) -> Any:
        deadline = time.monotonic() + timeout
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            self.pump(poll)
            try:
                val = self.eval(predicate_js, await_promise=False, timeout=max(2.0, min(5.0, timeout)))
                if val:
                    return val
            except (JSEvalError, CDPProtocolError) as exc:
                last_err = exc
            time.sleep(0.03)
        raise TimeoutError(f"wait_for timed out for predicate: {predicate_js!r} (last_err={last_err})")

    def page_errors(self, ignore_favicon: bool = True) -> list[dict[str, Any]]:
        errs: list[dict[str, Any]] = []
        errs.extend(self.console_errors)
        errs.extend(self.exceptions)
        for le in self.log_errors:
            if ignore_favicon and le.get("source") == "network" and le.get("url", "").endswith("/favicon.ico"):
                continue
            errs.append(le)
        return errs

    def clear_errors(self) -> None:
        self.console_errors.clear()
        self.console_messages.clear()
        self.exceptions.clear()
        self.log_errors.clear()

    def clear_requests(self) -> None:
        self.requests.clear()

    def close(self) -> None:
        self.ws.close()


_SPY_BOOTSTRAP_JS = r"""
(() => {
  if (window.__jccSpiesInstalled) return;
  window.__jccSpiesInstalled = true;
  window.__jccSpies = {
    copied: [],
    opened: [],
    createdUrls: [],
    revokedUrls: [],
    clipboardReject: false
  };
  const spies = window.__jccSpies;

  const fakeClip = {
    writeText(text) {
      if (spies.clipboardReject) {
        return Promise.reject(new Error('Clipboard permission denied (test)'));
      }
      spies.copied.push(String(text));
      return Promise.resolve();
    }
  };
  try {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      get: () => fakeClip
    });
  } catch (e) {
    try {
      if (navigator.clipboard) {
        navigator.clipboard.writeText = fakeClip.writeText.bind(fakeClip);
      }
    } catch (_) {}
  }

  window.open = function(url, target, features) {
    spies.opened.push({url: String(url || ''), target: String(target || ''), features: String(features || '')});
    return { focus() {}, close() {}, closed: false };
  };

  if (typeof URL !== 'undefined' && URL.createObjectURL) {
    const origCreate = URL.createObjectURL.bind(URL);
    const origRevoke = URL.revokeObjectURL ? URL.revokeObjectURL.bind(URL) : () => {};
    URL.createObjectURL = function(obj) {
      const u = origCreate(obj);
      spies.createdUrls.push(String(u));
      return u;
    };
    URL.revokeObjectURL = function(u) {
      spies.revokedUrls.push(String(u));
      return origRevoke(u);
    };
  }
})();
"""


def find_chrome_binary() -> str:
    candidates = [
        os.environ.get("CHROME_BIN", ""),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        shutil.which("google-chrome") or "",
        shutil.which("chromium") or "",
        shutil.which("chromium-browser") or "",
    ]
    for cand in candidates:
        if cand and Path(cand).exists():
            return cand
    raise FileNotFoundError("Google Chrome / Chromium binary not found")


class ChromeSession:
    """Headless Chrome lifecycle + high-level semantic browser helpers via CDP."""

    def __init__(self, width: int = 1280, height: int = 800, mobile: bool = False, scale: float = 1.0) -> None:
        self._chrome_bin = find_chrome_binary()
        self._profile_tmp = tempfile.TemporaryDirectory(prefix="jcc_chrome_")
        self._profile_dir = Path(self._profile_tmp.name).resolve()
        self._proc: subprocess.Popen[bytes] | None = None
        self.cdp: CDPClient | None = None
        self._cdp_port: int | None = None
        self._browser_ws_path: str = ""
        self._init_viewport = (width, height, mobile, scale)

    def start(self) -> "ChromeSession":
        cmd = [
            self._chrome_bin,
            "--headless=new",
            "--no-first-run",
            "--no-default-browser-check",
            "--remote-debugging-port=0",
            f"--user-data-dir={self._profile_dir}",
            "about:blank",
        ]
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            port_file = self._profile_dir / "DevToolsActivePort"
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                if self._proc.poll() is not None:
                    raise RuntimeError(f"Chrome exited early with code {self._proc.returncode}")
                if port_file.exists():
                    lines = [ln.strip() for ln in port_file.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
                    if len(lines) >= 2 and lines[0].isdigit():
                        self._cdp_port = int(lines[0])
                        self._browser_ws_path = lines[1]
                        break
                time.sleep(0.05)

            if self._cdp_port is None:
                raise TimeoutError("Timed out waiting for Chrome DevToolsActivePort")

            ws_url = self._discover_page_ws(self._cdp_port)
            self.cdp = CDPClient(ws_url, timeout=15.0)
            self.cdp.call("Runtime.enable")
            self.cdp.call("Log.enable")
            self.cdp.call("Page.enable")
            self.cdp.call("Network.enable")
            self.cdp.call("Page.addScriptToEvaluateOnNewDocument", {"source": _SPY_BOOTSTRAP_JS})
            w, h, mob, sc = self._init_viewport
            self.set_viewport(w, h, mobile=mob, scale=sc)
            return self
        except BaseException:
            self.close()
            raise

    def _discover_page_ws(self, port: int) -> str:
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2.0) as resp:
                    targets = json.loads(resp.read().decode("utf-8"))
                for t in targets:
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        return t["webSocketDebuggerUrl"]
            except Exception:
                pass
            time.sleep(0.05)
        raise TimeoutError("Timed out discovering CDP page target")

    def __enter__(self) -> "ChromeSession":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        if self.cdp is not None:
            try:
                self.cdp.close()
            except Exception:
                pass
            self.cdp = None
        if self._proc is not None:
            if self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait(timeout=5)
            self._proc = None
        try:
            self._profile_tmp.cleanup()
        except Exception:
            shutil.rmtree(self._profile_dir, ignore_errors=True)

    @property
    def client(self) -> CDPClient:
        assert self.cdp is not None, "ChromeSession not started"
        return self.cdp

    def set_viewport(self, width: int, height: int, mobile: bool = False, scale: float = 1.0) -> None:
        self.client.call(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": width,
                "height": height,
                "deviceScaleFactor": scale,
                "mobile": mobile,
            },
        )

    def grant_clipboard_permissions(self, origin: str | None = None) -> None:
        params: dict[str, Any] = {"permissions": ["clipboardReadWrite", "clipboardSanitizedWrite"]}
        if origin:
            params["origin"] = origin
        try:
            self.client.call("Browser.grantPermissions", params)
            return
        except CDPProtocolError:
            pass
        if self._cdp_port and self._browser_ws_path:
            bclient = CDPClient(f"ws://127.0.0.1:{self._cdp_port}{self._browser_ws_path}", timeout=5.0)
            try:
                bclient.call("Browser.grantPermissions", params)
            except Exception:
                pass
            finally:
                bclient.close()

    def ensure_spies(self) -> None:
        self.client.eval(_SPY_BOOTSTRAP_JS)

    def clear_spies(self) -> None:
        self.ensure_spies()
        self.client.eval(
            "window.__jccSpies.copied = [];"
            "window.__jccSpies.opened = [];"
            "window.__jccSpies.createdUrls = [];"
            "window.__jccSpies.revokedUrls = [];"
            "window.__jccSpies.clipboardReject = false;"
        )

    def get_spies(self) -> dict[str, Any]:
        self.ensure_spies()
        return self.client.eval("JSON.parse(JSON.stringify(window.__jccSpies))")

    def navigate(self, url: str, wait_js: str | None = None, timeout: float = 15.0) -> None:
        before_loads = self.client.load_count
        self.client.call("Page.navigate", {"url": url}, timeout=timeout)
        self.client.wait_for(
            "document.readyState === 'complete'",
            timeout=timeout,
        )
        # Ensure load settled
        deadline = time.monotonic() + 2.0
        while self.client.load_count == before_loads and time.monotonic() < deadline:
            self.client.pump(0.05)
        self.ensure_spies()
        if wait_js:
            self.client.wait_for(wait_js, timeout=timeout)
        self.client.pump(0.15)

    def reload(self, wait_js: str | None = None, timeout: float = 15.0) -> None:
        before_loads = self.client.load_count
        self.client.call("Page.reload", {"ignoreCache": True}, timeout=timeout)
        deadline = time.monotonic() + timeout
        while self.client.load_count == before_loads and time.monotonic() < deadline:
            self.client.pump(0.05)
        self.client.wait_for("document.readyState === 'complete'", timeout=timeout)
        self.ensure_spies()
        if wait_js:
            self.client.wait_for(wait_js, timeout=timeout)
        self.client.pump(0.15)

    def unlock_protected(self, passphrase: str = "sam989", timeout: float = 15.0, expect_success: bool = True) -> str:
        self.client.wait_for("Boolean(document.querySelector('#p') && document.querySelector('#f'))", timeout=timeout)
        self.client.eval(
            f"""(() => {{
                const p = document.querySelector('#p');
                p.value = {json.dumps(passphrase)};
                const f = document.querySelector('#f');
                const btn = f.querySelector('button');
                if (btn) btn.click();
                else f.dispatchEvent(new Event('submit', {{cancelable: true}}));
            }})()"""
        )
        if expect_success:
            self.client.wait_for(
                "Boolean(document.querySelector('#nav button') && typeof S === 'object' && S && S.today)",
                timeout=timeout,
            )
            self.client.pump(0.15)
            self.ensure_spies()
            return "unlocked"
        self.client.wait_for(
            "(() => { const e = document.querySelector('#e'); return e && e.textContent && e.textContent !== 'Unlocking…' ? e.textContent : false; })()",
            timeout=timeout,
        )
        return str(self.client.eval("document.querySelector('#e').textContent"))

    def eval(self, expression: str, await_promise: bool = False, timeout: float = 15.0) -> Any:
        return self.client.eval(expression, await_promise=await_promise, timeout=timeout)

    def wait_for(self, predicate_js: str, timeout: float = 10.0) -> Any:
        return self.client.wait_for(predicate_js, timeout=timeout)

    def click(self, selector: str) -> None:
        ok = self.eval(
            f"(() => {{ const el = document.querySelector({json.dumps(selector)}); if (!el) return false; el.click(); return true; }})()"
        )
        if not ok:
            raise AssertionError(f"Element not found for click: {selector}")
        self.client.pump(0.1)

    def fill(self, selector: str, value: str) -> None:
        ok = self.eval(
            f"""(() => {{
                const el = document.querySelector({json.dumps(selector)});
                if (!el) return false;
                el.focus();
                el.value = {json.dumps(value)};
                el.dispatchEvent(new Event('input', {{bubbles: true}}));
                el.dispatchEvent(new Event('change', {{bubbles: true}}));
                return true;
            }})()"""
        )
        if not ok:
            raise AssertionError(f"Element not found for fill: {selector}")
        self.client.pump(0.08)

    def select(self, selector: str, value: str) -> None:
        ok = self.eval(
            f"""(() => {{
                const el = document.querySelector({json.dumps(selector)});
                if (!el) return false;
                el.value = {json.dumps(value)};
                el.dispatchEvent(new Event('change', {{bubbles: true}}));
                return true;
            }})()"""
        )
        if not ok:
            raise AssertionError(f"Element not found for select: {selector}")
        self.client.pump(0.1)

    def press_key(self, key: str, code: str | None = None) -> None:
        key_code_map = {
            "/": ("Slash", 191),
            "Escape": ("Escape", 27),
            "1": ("Digit1", 49),
            "2": ("Digit2", 50),
            "3": ("Digit3", 51),
            "4": ("Digit4", 52),
        }
        if code is None:
            if key in key_code_map:
                code, vk = key_code_map[key]
            elif len(key) == 1 and key.isalpha():
                code = "Key" + key.upper()
                vk = ord(key.upper())
            else:
                code, vk = key, 0
        else:
            vk = ord(key.upper()) if len(key) == 1 else 0

        self.client.call(
            "Input.dispatchKeyEvent",
            {
                "type": "keyDown",
                "key": key,
                "code": code,
                "windowsVirtualKeyCode": vk,
                "nativeVirtualKeyCode": vk,
                "text": key if len(key) == 1 else "",
            },
        )
        self.client.call(
            "Input.dispatchKeyEvent",
            {
                "type": "keyUp",
                "key": key,
                "code": code,
                "windowsVirtualKeyCode": vk,
                "nativeVirtualKeyCode": vk,
            },
        )
        self.client.pump(0.1)

    def type_text_slowly(self, text: str) -> None:
        """Send individual key events into the currently focused element to verify focus retention."""
        for ch in text:
            vk = ord(ch.upper()) if ch.isalnum() else 0
            self.client.call("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": ch, "windowsVirtualKeyCode": vk})
            self.client.call("Input.dispatchKeyEvent", {"type": "char", "text": ch})
            self.client.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": ch, "windowsVirtualKeyCode": vk})
        self.client.pump(0.1)

    def check_no_horizontal_overflow(self) -> bool:
        return bool(self.eval("document.documentElement.scrollWidth <= window.innerWidth"))

    def clear_storage(self) -> None:
        self.eval("try { localStorage.clear(); } catch (e) {}")

    def page_errors(self, ignore_favicon: bool = True) -> list[dict[str, Any]]:
        return self.client.page_errors(ignore_favicon=ignore_favicon)

    def clear_errors(self) -> None:
        self.client.clear_errors()

    def clear_requests(self) -> None:
        self.client.clear_requests()
