"""Tier 5: Dual Google Sheet + Google Doc Backend, + Add Application & Remote-VM Integrity E2E Tests."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import parse_qs, urlparse

try:
    from tests.e2e.cdp_client import ChromeSession
    from tests.e2e.harness import (
        IsolatedWorkspace,
        LocalAppServer,
        StaticAppServer,
        decrypt_protected_html,
        extract_built_state,
        scan_forbidden_literals,
        tier,
        ui_switch_tab,
    )
except ImportError:
    from cdp_client import ChromeSession
    from harness import (
        IsolatedWorkspace,
        LocalAppServer,
        StaticAppServer,
        decrypt_protected_html,
        extract_built_state,
        scan_forbidden_literals,
        tier,
        ui_switch_tab,
    )

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))


class _MockGasWebAppServer:
    """In-process mock Google Apps Script Web App HTTP server with CORS support."""

    def __init__(self, initial_active: list[dict[str, Any]], listings: list[dict[str, Any]]) -> None:
        self.lock = threading.Lock()
        self.active: list[dict[str, Any]] = json.loads(json.dumps(initial_active))
        self.archived: list[dict[str, Any]] = []
        self.listings: list[dict[str, Any]] = json.loads(json.dumps(listings))
        self.calls: list[tuple[str, str, Any]] = []
        self.sheet_url = "https://docs.google.com/spreadsheets/d/mock_sheet_001/edit"
        self.doc_url = "https://docs.google.com/document/d/mock_doc_001/edit"
        self.fail_with_html_auth = False
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.port = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/exec"

    def start(self) -> "_MockGasWebAppServer":
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                return

            def _cors_headers(self) -> None:
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")

            def _send_json(self, code: int, obj: Any) -> None:
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self._cors_headers()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)

            def _send_html_auth(self) -> None:
                raw = b"<!DOCTYPE html><html><title>Sign in - Google Accounts</title><body>Auth required</body></html>"
                self.send_response(200)
                self._cors_headers()
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_OPTIONS(self) -> None:
                self.send_response(204)
                self._cors_headers()
                self.end_headers()

            def do_GET(self) -> None:
                qs = parse_qs(urlparse(self.path).query)
                action = (qs.get("action") or ["data"])[0]
                with parent.lock:
                    parent.calls.append(("GET", action, None))
                    if parent.fail_with_html_auth:
                        self._send_html_auth()
                        return
                    if action == "health":
                        self._send_json(
                            200,
                            {
                                "ok": True,
                                "mode": "gas",
                                "sheet_id": "mock_sheet_001",
                                "sheet_url": parent.sheet_url,
                                "doc_id": "mock_doc_001",
                                "doc_url": parent.doc_url,
                                "today": "2026-12-02",
                            },
                        )
                        return
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "today": "2026-12-02",
                            "sheet_url": parent.sheet_url,
                            "doc_url": parent.doc_url,
                            "active": json.loads(json.dumps(parent.active)),
                            "listings": json.loads(json.dumps(parent.listings)),
                        },
                    )

            def do_POST(self) -> None:
                ln = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(ln) if ln else b"{}"
                data = json.loads(raw.decode("utf-8"))
                action = data.get("action", "update")
                with parent.lock:
                    parent.calls.append(("POST", action, data))
                    if parent.fail_with_html_auth:
                        self._send_html_auth()
                        return
                    if action == "refresh":
                        self._send_json(
                            200,
                            {
                                "ok": True,
                                "summary": {"active": len(parent.active)},
                                "sheet_url": parent.sheet_url,
                                "doc_url": parent.doc_url,
                            },
                        )
                        return
                    if action == "sync_ui":
                        ov = data.get("ov") or {}
                        created = 0
                        updated = 0
                        for k, entry in ov.items():
                            if not isinstance(entry, dict):
                                continue
                            if k.startswith("M:") and entry.get("company") and entry.get("role"):
                                existing = next((a for a in parent.active if a.get("id") == k), None)
                                if not existing:
                                    parent.active.append(
                                        {
                                            "id": k,
                                            "listing_id": "",
                                            "company": entry["company"],
                                            "role": entry["role"],
                                            "status": entry.get("status", "applied"),
                                            "highest_stage": entry.get("status", "applied"),
                                            "channel": entry.get("channel", "direct"),
                                            "url": entry.get("url", ""),
                                            "notes": entry.get("note") or entry.get("notes") or "",
                                            "created_at": entry.get("applied_at", "2026-12-02"),
                                            "age_days": 0,
                                        }
                                    )
                                    created += 1
                                else:
                                    updated += 1
                            elif entry.get("dirty"):
                                updated += 1
                        self._send_json(
                            200,
                            {
                                "ok": True,
                                "created": created,
                                "updated": updated,
                                "archived": 0,
                                "sheet_url": parent.sheet_url,
                                "doc_url": parent.doc_url,
                            },
                        )
                        return
                    if action == "apply":
                        rec = {
                            "id": f"gas_{len(parent.active) + 1:04d}",
                            "listing_id": data.get("listing_id", ""),
                            "company": data.get("company", ""),
                            "role": data.get("role", ""),
                            "status": data.get("status", "applied"),
                            "highest_stage": data.get("status", "applied"),
                            "channel": data.get("channel", "direct"),
                            "url": data.get("url", ""),
                            "notes": data.get("notes", ""),
                            "created_at": "2026-12-02",
                            "age_days": 0,
                        }
                        parent.active.append(rec)
                        self._send_json(
                            201,
                            {
                                "ok": True,
                                "application": rec,
                                "sheet_url": parent.sheet_url,
                                "doc_url": parent.doc_url,
                            },
                        )
                        return
                    self._send_json(
                        200,
                        {"ok": True, "sheet_url": parent.sheet_url, "doc_url": parent.doc_url},
                    )

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    def stop(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.thread is not None:
            self.thread.join(timeout=5)
            self.thread = None

    def __enter__(self) -> "_MockGasWebAppServer":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()


def _install_stateful_fake_gdrive(ws: IsolatedWorkspace) -> Path:
    """Install a stateful fake `gdrive` CLI shim in ws.fake_bin backed by a local store file."""
    store_path = ws.root / ".fake_drive_store.json"
    blobs_dir = ws.root / ".fake_drive_blobs"
    blobs_dir.mkdir(parents=True, exist_ok=True)
    initial_html = ws.root / "app" / "command_center.html"
    html_blob = blobs_dir / "1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7.bin"
    html_blob.write_bytes(initial_html.read_bytes() if initial_html.exists() else b"<html></html>")

    initial_store = {
        "seq": 100,
        "files": {
            "1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7": {
                "id": "1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7",
                "name": "Sam_Job_Command_Center.html",
                "mimeType": "text/html",
                "parents": ["1i6ecYyyhWOa6JfLycO-_-eINUNUPrgK3"],
                "trashed": False,
                "modifiedTime": "2026-12-02T00:00:00Z",
                "permissions": [{"type": "user", "role": "owner", "emailAddress": "sam.ludwig@gmail.com"}],
                "blob": str(html_blob),
            }
        },
    }
    store_path.write_text(json.dumps(initial_store, indent=2), encoding="utf-8")

    shim_code = f"""#!/usr/bin/env python3
import json, shutil, sys
from pathlib import Path

STORE = Path({str(store_path)!r})
BLOBS = Path({str(blobs_dir)!r})
LOG = Path({str(ws.cli_log)!r})

with LOG.open("a", encoding="utf-8") as lf:
    lf.write("gdrive " + " ".join(sys.argv[1:]) + "\\n")

store = json.loads(STORE.read_text(encoding="utf-8"))
files = store["files"]
args = sys.argv[1:]

def save():
    STORE.write_text(json.dumps(store, indent=2), encoding="utf-8")

def flag_val(name, default=""):
    if name in args:
        idx = args.index(name)
        if idx + 1 < len(args):
            return args[idx + 1]
    return default

if args[:2] == ["readonly", "search"]:
    exact = flag_val("--name-exact")
    hits = [
        {{k: v for k, v in rec.items() if k not in ("blob", "permissions")}}
        for rec in files.values()
        if not rec.get("trashed") and (not exact or rec.get("name") == exact)
    ]
    print(json.dumps(hits))
    sys.exit(0)

if args[:2] == ["readonly", "info"]:
    fid = args[2]
    rec = files.get(fid)
    if not rec:
        print("Not found", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({{k: v for k, v in rec.items() if k not in ("blob", "permissions")}}))
    sys.exit(0)

if args[:2] == ["readonly", "permissions"]:
    fid = args[2]
    rec = files.get(fid)
    if not rec:
        print("Not found", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(rec["permissions"]))
    sys.exit(0)

if args[:2] == ["readonly", "export"]:
    fid = args[2]
    out_p = Path(args[3])
    rec = files.get(fid)
    if not rec:
        print("Not found", file=sys.stderr)
        sys.exit(1)
    out_p.write_bytes(Path(rec["blob"]).read_bytes())
    print(json.dumps({{"ok": True, "path": str(out_p)}}))
    sys.exit(0)

if args[:2] == ["mutate", "upload"]:
    src = Path(args[2])
    mt = flag_val("--mime-type", "application/octet-stream")
    parent = flag_val("--parent", "1i6ecYyyhWOa6JfLycO-_-eINUNUPrgK3")
    store["seq"] += 1
    fid = f"fake_id_{{store['seq']}}"
    blob = BLOBS / f"{{fid}}.bin"
    blob.write_bytes(src.read_bytes())
    rec = {{
        "id": fid,
        "name": src.name,
        "mimeType": mt,
        "parents": [parent],
        "trashed": False,
        "modifiedTime": "2026-12-02T10:00:00Z",
        "permissions": [{{"type": "user", "role": "owner", "emailAddress": "sam.ludwig@gmail.com"}}],
        "blob": str(blob),
    }}
    files[fid] = rec
    save()
    print(json.dumps({{k: v for k, v in rec.items() if k not in ("blob", "permissions")}}))
    sys.exit(0)

if args[:2] == ["mutate", "rename"]:
    fid, new_name = args[2], args[3]
    if fid not in files:
        sys.exit(1)
    files[fid]["name"] = new_name
    save()
    print(json.dumps({{"id": fid, "name": new_name}}))
    sys.exit(0)

if args[:2] == ["mutate", "update"]:
    fid, src = args[2], Path(args[3])
    if fid not in files:
        sys.exit(1)
    Path(files[fid]["blob"]).write_bytes(src.read_bytes())
    files[fid]["modifiedTime"] = "2026-12-02T12:00:00Z"
    save()
    print(json.dumps({{"id": fid, "name": files[fid]["name"], "mimeType": files[fid]["mimeType"]}}))
    sys.exit(0)

print("Unsupported fake gdrive args: " + " ".join(args), file=sys.stderr)
sys.exit(2)
"""
    ws._write_shim("gdrive", shim_code)
    return store_path


def _open_add_app_modal(chrome: ChromeSession) -> None:
    """Click the + Add Application button in Pipeline and wait for modal inputs."""
    clicked = chrome.eval(
        """(() => {
            const btns = [...document.querySelectorAll('#main button')];
            const hit = btns.find(b => /add application/i.test(b.textContent || ''));
            if (!hit) return false;
            hit.click();
            return true;
        })()"""
    )
    if not clicked:
        raise AssertionError("+ Add Application button not found in Pipeline tab")
    chrome.wait_for(
        """(() => {
            const inputs = [...document.querySelectorAll('input, textarea, select')].filter(el => {
                if (el.closest('#main') || el.closest('header')) return false;
                return el.offsetParent !== null;
            });
            return inputs.length >= 2;
        })()"""
    )
    chrome.client.pump(0.1)


def _fill_and_submit_add_app_modal(
    chrome: ChromeSession,
    *,
    company: str,
    role: str,
    status: str = "applied",
    channel: str = "direct",
    url: str = "",
    notes: str = "",
) -> None:
    """Semantically locate and fill Add Application modal fields and submit."""
    ok = chrome.eval(
        f"""(() => {{
            const vals = {{
                company: {json.dumps(company)},
                role: {json.dumps(role)},
                status: {json.dumps(status)},
                channel: {json.dumps(channel)},
                url: {json.dumps(url)},
                notes: {json.dumps(notes)}
            }};
            // Find the visible modal container outside #main and header
            const candidates = [...document.querySelectorAll('.modal.on, [role="dialog"], dialog[open], .modal')]
                .filter(m => {{
                    const cs = getComputedStyle(m);
                    return cs.display !== 'none' && cs.visibility !== 'hidden' && m.getAttribute('aria-hidden') !== 'true' && m.querySelector('input');
                }});
            const modal = candidates[candidates.length - 1];
            if (!modal) return 'no-modal';

            const fieldKey = (el) => {{
                const lbl = el.id ? modal.querySelector(`label[for="${{el.id}}"]`) : el.closest('label');
                const hint = [
                    el.id || '', el.name || '', el.getAttribute('placeholder') || '',
                    el.getAttribute('aria-label') || '', lbl ? lbl.textContent : '',
                    el.previousElementSibling ? el.previousElementSibling.textContent : ''
                ].join(' ').toLowerCase();
                if (hint.includes('company')) return 'company';
                if (hint.includes('role') || hint.includes('title') || hint.includes('position')) return 'role';
                if (hint.includes('status') || hint.includes('stage')) return 'status';
                if (hint.includes('channel') || hint.includes('source')) return 'channel';
                if (hint.includes('url') || hint.includes('link')) return 'url';
                if (hint.includes('note')) return 'notes';
                return '';
            }};

            for (const el of modal.querySelectorAll('input, textarea, select')) {{
                const k = fieldKey(el);
                if (!k || vals[k] === undefined) continue;
                el.value = vals[k];
                el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                el.dispatchEvent(new Event('change', {{ bubbles: true }}));
            }}

            const submitBtn = [...modal.querySelectorAll('button')].find(b =>
                b.type === 'submit' || /save|add|submit|create/i.test(b.textContent || '')
            );
            if (!submitBtn) return 'no-submit';
            submitBtn.click();
            return 'ok';
        }})()"""
    )
    if ok != "ok":
        raise AssertionError(f"Failed to fill/submit Add Application modal: {ok}")
    chrome.client.pump(0.2)


@tier(5)
class TestTier5DualBackend(unittest.TestCase):
    def test_t5_01_rebuilt_and_encrypted_zero_errors_and_zero_localhost_links(self) -> None:
        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)
            cc_html = (ws.root / "app" / "command_center.html").read_text(encoding="utf-8")
            prot_html = decrypt_protected_html(ws.root / "app" / "protected" / "index.html")
            self.assertEqual(scan_forbidden_literals(cc_html.split("/*__PDFS__*/")[0]), [])
            self.assertEqual(scan_forbidden_literals(prot_html.split("/*__PDFS__*/")[0]), [])

            with StaticAppServer(ws.root / "app") as srv, ChromeSession(1280, 800) as chrome:
                for label, path in (
                    ("command_center", "/command_center.html"),
                    ("protected", "/protected/index.html"),
                ):
                    chrome.clear_errors()
                    chrome.navigate(f"{srv.base_url}{path}")
                    if label == "protected":
                        chrome.unlock_protected("sam989")
                    else:
                        chrome.wait_for("Boolean(document.querySelector('#nav button') && typeof S === 'object')")

                    for tab_name in ("Today", "Apply queue", "Pipeline", "Insights"):
                        ui_switch_tab(chrome, tab_name)
                        bad_links = chrome.eval(
                            """(() => {
                                const anchors = [...document.querySelectorAll('a[href]')];
                                return anchors
                                  .map(a => a.getAttribute('href') || '')
                                  .filter(h => /https?:\\/\\/(?:localhost|127\\.0\\.0\\.1)|\\blocalhost:\\d+/i.test(h));
                            })()"""
                        )
                        self.assertEqual(bad_links, [], f"Localhost links found on {label}/{tab_name}: {bad_links}")

                        bad_text = chrome.eval(
                            """(() => {
                                const m = document.querySelector('#main');
                                return m ? (m.innerHTML.match(/https?:\\/\\/(?:localhost|127\\.0\\.0\\.1)[^"'\\s<]*/gi) || []) : [];
                            })()"""
                        )
                        self.assertEqual(bad_text, [], f"Localhost URLs in #main on {label}/{tab_name}: {bad_text}")

                    self.assertEqual(chrome.page_errors(), [], f"Page/console errors on {label}")

    def test_t5_02_insights_dual_sheet_doc_links_and_mock_gas_sync(self) -> None:
        with IsolatedWorkspace() as ws:
            # Configure gas_config.json with Sheet & Doc URLs (gas_url empty) so build + LocalAppServer surface them
            (ws.root / "data" / "gas_config.json").write_text(
                json.dumps(
                    {
                        "gas_url": "",
                        "sheet_id": "local_sheet_123",
                        "sheet_url": "https://docs.google.com/spreadsheets/d/local_sheet_123/edit",
                        "doc_id": "local_doc_123",
                        "doc_url": "https://docs.google.com/document/d/local_doc_123/edit",
                        "drive_html_id": "1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7",
                        "drive_folder_id": "1i6ecYyyhWOa6JfLycO-_-eINUNUPrgK3",
                        "sheet_title": "Sam_Job_Pipeline_Backend",
                        "doc_title": "Sam_Job_Pipeline_Doc",
                        "last_backend_sync": "2026-12-02T09:00:00+11:00",
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            ws.build_dashboard(check=True)
            state, _ = extract_built_state(ws.root / "app" / "command_center.html")
            self.assertEqual(state.get("sheet_url"), "https://docs.google.com/spreadsheets/d/local_sheet_123/edit")
            self.assertEqual(state.get("doc_url"), "https://docs.google.com/document/d/local_doc_123/edit")

            # 1. Local Server mode: Insights displays both Sheet & Doc links from /api/data
            with LocalAppServer(ws) as local_srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{local_srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                )
                ui_switch_tab(chrome, "Insights")
                links = chrome.eval(
                    """(() => [...document.querySelectorAll('#main a[href]')].map(a => ({
                        text: a.textContent.trim(),
                        href: a.getAttribute('href')
                    })))()"""
                )
                hrefs = {x["href"] for x in links}
                self.assertIn("https://docs.google.com/spreadsheets/d/local_sheet_123/edit", hrefs)
                self.assertIn("https://docs.google.com/document/d/local_doc_123/edit", hrefs)
                self.assertEqual(chrome.page_errors(), [])

            # 2. Static + Mock GAS HTTP endpoint mode
            with (
                StaticAppServer(ws.root / "app") as static_srv,
                _MockGasWebAppServer(state["active"], state["listings"]) as mock_gas,
                ChromeSession(1280, 800) as chrome,
            ):
                chrome.navigate(
                    f"{static_srv.base_url}/command_center.html",
                    wait_js="Boolean(document.querySelector('#nav button') && typeof S === 'object')",
                )
                chrome.clear_storage()
                chrome.reload(wait_js="Boolean(document.querySelector('#nav button'))")
                ui_switch_tab(chrome, "Insights")

                chrome.fill("#gas-url-inp", mock_gas.url)
                chrome.eval(
                    """(() => {
                        const btn = [...document.querySelectorAll('#main button')].find(b => /save/i.test(b.textContent));
                        btn.click();
                    })()"""
                )
                chrome.wait_for("document.querySelector('#srv-badge').textContent.includes('Google Sheet')")

                links = chrome.eval(
                    """(() => [...document.querySelectorAll('#main a[href]')].map(a => ({
                        text: a.textContent.trim(),
                        href: a.getAttribute('href')
                    })))()"""
                )
                self.assertTrue(
                    any(x["href"] == mock_gas.sheet_url and "Sheet" in x["text"] for x in links),
                    f"Missing Open Google Sheet link: {links}",
                )
                self.assertTrue(
                    any(x["href"] == mock_gas.doc_url and "Doc" in x["text"] for x in links),
                    f"Missing Open Synced Google Doc link: {links}",
                )

                # Verify Sync Local Changes and Sync Gmail & Sheet both work cleanly against mock GAS
                btn_texts = chrome.eval("[...document.querySelectorAll('#main button')].map(b => b.textContent.trim())")
                self.assertTrue(any("Sync Local Changes" in t for t in btn_texts), btn_texts)
                self.assertTrue(any("Sync Gmail & Sheet" in t for t in btn_texts), btn_texts)

                # Create a dirty local override and click Sync Local Changes
                chrome.eval(
                    """(() => {
                        ov['M:dirty01'] = { company: 'Dirty GAS Co', role: 'Ops', status: 'applied', applied_at: S.today, dirty: true };
                        save();
                        const b = [...document.querySelectorAll('#main button')].find(x => x.textContent.includes('Sync Local Changes'));
                        b.click();
                    })()"""
                )
                chrome.wait_for("!srv.busy && ov['M:dirty01'] && ov['M:dirty01'].dirty === false")
                self.assertTrue(any(c[0] == "POST" and c[1] == "sync_ui" for c in mock_gas.calls))

                # Click Sync Gmail & Sheet
                chrome.eval(
                    """(() => {
                        const b = [...document.querySelectorAll('#main button')].find(x => x.textContent.includes('Sync Gmail & Sheet'));
                        b.click();
                    })()"""
                )
                chrome.wait_for("!srv.busy")
                self.assertTrue(any(c[0] == "POST" and c[1] == "refresh" for c in mock_gas.calls))

                # Negative: HTTP 200 HTML Google Sign-In response MUST fail loudly, not silently succeed
                mock_gas.fail_with_html_auth = True
                chrome.eval(
                    """(() => {
                        ov['M:dirty02'] = { company: 'Fail Co', role: 'SRE', status: 'applied', applied_at: S.today, dirty: true };
                        save();
                        const b = [...document.querySelectorAll('#main button')].find(x => x.textContent.includes('Sync Local Changes'));
                        b.click();
                    })()"""
                )
                chrome.wait_for("!srv.busy")
                toast_txt = str(chrome.eval("document.querySelector('#toast')?.textContent || ''"))
                self.assertRegex(toast_txt.lower(), r"fail|error|http|json|auth|html")
                still_dirty = chrome.eval("Boolean(ov['M:dirty02'] && ov['M:dirty02'].dirty)")
                self.assertTrue(still_dirty, "dirty flag must NOT clear when GAS returns HTTP 200 HTML auth error")
                self.assertEqual(chrome.page_errors(), [])

    def test_t5_05_sync_status_and_verify_indicator(self) -> None:
        """The dashboard must show sync state and confirm each write.

        Covers Sam's request: "it should actively indicate its synced status and
        when it last pulled new data, also when updating a verification indicator
        should be shown as completed when I change something".
        """
        with IsolatedWorkspace() as ws:
            (ws.root / "data" / "gas_config.json").write_text(
                json.dumps(
                    {
                        "gas_url": "",
                        "sheet_id": "local_sheet_123",
                        "sheet_url": "https://docs.google.com/spreadsheets/d/local_sheet_123/edit",
                        "doc_id": "local_doc_123",
                        "doc_url": "https://docs.google.com/document/d/local_doc_123/edit",
                        "drive_html_id": "1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7",
                        "drive_folder_id": "1i6ecYyyhWOa6JfLycO-_-eINUNUPrgK3",
                        "sheet_title": "Sam_Job_Pipeline_Backend",
                        "doc_title": "Sam_Job_Pipeline_Doc",
                        "last_backend_sync": "2026-12-02T09:00:00+11:00",
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            ws.build_dashboard(check=True)
            with StaticAppServer(ws.root / "app") as static_srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{static_srv.base_url}/command_center.html",
                    wait_js="Boolean(document.querySelector('#nav button') && typeof S === 'object')",
                )
                chrome.clear_storage()
                chrome.reload(wait_js="Boolean(document.querySelector('#nav button'))")

                # 1. Sync status is visible: badge reflects the linked backend, and
                #    the last-pull stamp comes from last_backend_sync (not a blank).
                badge = str(chrome.eval("document.querySelector('#srv-badge').textContent"))
                self.assertIn("Sheet", badge, badge)
                self.assertIn("Doc", badge, badge)
                pulled = str(chrome.eval("document.querySelector('#last-pulled').textContent"))
                self.assertIn("Last synced", pulled, pulled)
                self.assertNotIn("—", pulled, f"last-pulled must show a real timestamp: {pulled}")

                # 2. Verify indicator is hidden until something happens.
                self.assertEqual(
                    chrome.eval("getComputedStyle(document.querySelector('#save-verify')).display"),
                    "none",
                )

                # 3. A write shows a completed verification indicator.
                ui_switch_tab(chrome, "Pipeline")
                _open_add_app_modal(chrome)
                _fill_and_submit_add_app_modal(
                    chrome,
                    company="Verify Indicator Co",
                    role="Cloud Engineer",
                    status="applied",
                    channel="direct",
                    url="https://example.com/verify",
                    notes="Checks the verify badge",
                )
                chrome.wait_for("document.querySelector('#save-verify').style.display !== 'none'")
                verify_txt = str(chrome.eval("document.querySelector('#save-verify').textContent"))
                self.assertIn("✅", verify_txt, verify_txt)
                self.assertRegex(verify_txt, r"Verified|Saved locally", verify_txt)
                # A completed write must not leave the indicator in a saving state.
                self.assertNotIn("⏳", verify_txt, verify_txt)
                self.assertEqual(chrome.page_errors(), [])

    def test_t5_03_add_application_modal_static_connected_mobile_and_reconcile(self) -> None:
        from scripts import job_cli

        with IsolatedWorkspace() as ws:
            ws.build_dashboard(check=True)

            # 1. Static mode: + Add Application stores M:*, persists across reload, mobile 390x844 ergonomics, reconciles via job_cli
            with StaticAppServer(ws.root / "app") as static_srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{static_srv.base_url}/command_center.html",
                    wait_js="Boolean(document.querySelector('#nav button') && typeof S === 'object')",
                )
                chrome.clear_storage()
                chrome.reload(wait_js="Boolean(document.querySelector('#nav button'))")
                ui_switch_tab(chrome, "Pipeline")

                initial_counts = chrome.eval(
                    "({dom: document.querySelectorAll('.col .k').length, active: allActive().length})"
                )
                self.assertEqual(initial_counts["dom"], initial_counts["active"])

                _open_add_app_modal(chrome)
                _fill_and_submit_add_app_modal(
                    chrome,
                    company="Static Manual Cloud",
                    role="Systems Specialist",
                    status="screen",
                    channel="direct",
                    url="https://example.com/static-manual",
                    notes="Submitted directly via modal",
                )
                chrome.wait_for("document.body.textContent.includes('Static Manual Cloud')")

                after_counts = chrome.eval(
                    "({dom: document.querySelectorAll('.col .k').length, active: allActive().length})"
                )
                self.assertEqual(after_counts["dom"], initial_counts["dom"] + 1)
                self.assertEqual(after_counts["dom"], after_counts["active"])

                # Reload persists M:* entry
                chrome.reload(wait_js="Boolean(document.querySelector('#nav button'))")
                ui_switch_tab(chrome, "Pipeline")
                reloaded_counts = chrome.eval(
                    "({dom: document.querySelectorAll('.col .k').length, active: allActive().length})"
                )
                self.assertEqual(reloaded_counts["dom"], initial_counts["dom"] + 1)
                self.assertEqual(reloaded_counts["dom"], reloaded_counts["active"])
                self.assertTrue(chrome.eval("document.body.textContent.includes('Static Manual Cloud')"))

                ov_snapshot = chrome.eval("JSON.parse(JSON.stringify(ov))")
                self.assertTrue(any(k.startswith("M:") for k in ov_snapshot), f"Expected M:* key in ov: {list(ov_snapshot)}")

                # Mobile 390x844 overflow & >= 40px touch target heights on Pipeline + open modal
                chrome.set_viewport(390, 844, mobile=True, scale=2.0)
                chrome.client.pump(0.15)
                self.assertTrue(chrome.check_no_horizontal_overflow(), "Pipeline mobile overflow")
                min_pipe_h = chrome.eval(
                    """Math.min(...Array.from(document.querySelectorAll('#main button, #main select, #main a'))
                        .filter(el => el.offsetParent !== null)
                        .map(el => el.getBoundingClientRect().height))"""
                )
                self.assertGreaterEqual(min_pipe_h, 39.5)

                _open_add_app_modal(chrome)
                self.assertTrue(chrome.check_no_horizontal_overflow(), "Add Application modal mobile overflow")
                min_modal_h = chrome.eval(
                    """Math.min(...Array.from(document.querySelectorAll('[role="dialog"][aria-hidden="false"] button, [role="dialog"][aria-hidden="false"] input, [role="dialog"][aria-hidden="false"] select, .modal.on button, .modal.on input, .modal.on select, dialog[open] button, dialog[open] input, dialog[open] select'))
                        .filter(el => el.offsetParent !== null)
                        .map(el => el.getBoundingClientRect().height))"""
                )
                self.assertGreaterEqual(min_modal_h, 39.5)
                self.assertEqual(chrome.page_errors(), [])

            # Reconcile static M:* export cleanly via job_cli.sync_ui_overrides()
            res_cli = job_cli.sync_ui_overrides(
                {"ov": ov_snapshot},
                apps_path=ws.root / "data" / "applications.jsonl",
                archive_path=ws.root / "data" / "archive.jsonl",
                listings_path=ws.root / "data" / "listings.json",
            )
            self.assertEqual(res_cli["created"], 1)
            apps_after_cli = ws.read_applications()
            self.assertEqual(
                len([a for a in apps_after_cli if a.get("company") == "Static Manual Cloud"]),
                1,
            )

            # 2. Connected Local Server mode: + Add Application posts to /api/applications and updates applications.jsonl
            with LocalAppServer(ws) as local_srv, ChromeSession(1280, 800) as chrome:
                chrome.navigate(
                    f"{local_srv.base_url}/",
                    wait_js="Boolean(document.querySelector('#srv-badge') && document.querySelector('#srv-badge').textContent.includes('Local Server'))",
                )
                ui_switch_tab(chrome, "Pipeline")
                before_n = chrome.eval("document.querySelectorAll('.col .k').length")
                _open_add_app_modal(chrome)
                _fill_and_submit_add_app_modal(
                    chrome,
                    company="Connected Local Co",
                    role="Cloud Engineer",
                    status="applied",
                    channel="direct",
                    url="https://example.com/connected",
                    notes="Added while connected",
                )
                chrome.wait_for("document.body.textContent.includes('Connected Local Co')")
                after_n = chrome.eval(
                    "({dom: document.querySelectorAll('.col .k').length, active: allActive().length})"
                )
                self.assertEqual(after_n["dom"], before_n + 1)
                self.assertEqual(after_n["dom"], after_n["active"])
                self.assertTrue(any(a.get("company") == "Connected Local Co" for a in ws.read_applications()))

                # Also verify POST /api/sync-ui idempotency with static M:* snapshot
                st_sync, sync_res = local_srv.post_json("/api/sync-ui", {"ov": ov_snapshot})
                self.assertEqual(st_sync, 200)
                self.assertEqual(sync_res.get("created"), 0)
                self.assertEqual(chrome.page_errors(), [])

    def test_t5_04_repeatable_dual_sheet_and_doc_sync_roundtrip_and_perm_guard(self) -> None:
        from scripts import backend_sync

        with IsolatedWorkspace() as ws:
            store_path = _install_stateful_fake_gdrive(ws)
            ws.build_dashboard(check=True)

            # 1. Initial refresh -> creates Sheet + Doc in fake Drive store, updates HTML & gas_config.json
            res1 = ws.refresh("--no-gmail", check=True)
            self.assertEqual(res1.returncode, 0)

            cfg1 = json.loads((ws.root / "data" / "gas_config.json").read_text(encoding="utf-8"))
            self.assertTrue(cfg1["sheet_id"])
            self.assertTrue(cfg1["doc_id"])
            self.assertIn(cfg1["sheet_id"], cfg1["sheet_url"])
            self.assertIn(cfg1["doc_id"], cfg1["doc_url"])

            store = json.loads(store_path.read_text(encoding="utf-8"))
            self.assertEqual(store["files"][cfg1["sheet_id"]]["name"], "Sam_Job_Pipeline_Backend")
            self.assertEqual(store["files"][cfg1["doc_id"]]["name"], "Sam_Job_Pipeline_Doc")

            # 2. Mutate pipeline via job_cli: add new app, advance one to screen, archive one
            ws.job_cli(
                "add",
                "--company",
                "RoundTrip Corp",
                "--role",
                "Infrastructure Lead",
                "--status",
                "applied",
                "--channel",
                "direct",
                "--notes",
                "Submitted portal application",
                "--root",
                str(ws.root),
                check=True,
            )
            apps_now = ws.read_applications()
            target_update = apps_now[0]
            target_archive = apps_now[1]
            ws.job_cli(
                "update",
                "--id",
                target_update["id"],
                "--status",
                "screen",
                "--notes",
                "Next: Technical interview booked",
                "--root",
                str(ws.root),
                check=True,
            )
            ws.job_cli(
                "update",
                "--id",
                target_archive["id"],
                "--status",
                "rejected",
                "--notes",
                "Role filled",
                "--root",
                str(ws.root),
                check=True,
            )

            # 3. Second refresh -> updates same Sheet ID, Doc ID, and HTML ID in-place without data loss
            res2 = ws.refresh("--no-gmail", check=True)
            self.assertEqual(res2.returncode, 0)

            cfg2 = json.loads((ws.root / "data" / "gas_config.json").read_text(encoding="utf-8"))
            self.assertEqual(cfg2["sheet_id"], cfg1["sheet_id"])
            self.assertEqual(cfg2["doc_id"], cfg1["doc_id"])

            store2 = json.loads(store_path.read_text(encoding="utf-8"))
            # Exactly 3 files in fake Drive store (HTML, Sheet, Doc — zero duplicates)
            self.assertEqual(len(store2["files"]), 3)

            # Parse persisted Sheet .xlsx bytes
            sheet_bytes = Path(store2["files"][cfg2["sheet_id"]]["blob"]).read_bytes()
            parsed = backend_sync.parse_workbook_bytes(sheet_bytes)
            local_active = ws.read_applications()
            local_archive = ws.read_archive()
            local_listings = ws.read_listings()

            self.assertEqual(len(parsed["Pipeline"]), len(local_active))
            self.assertEqual(len(parsed["Archive"]), len(local_archive))
            self.assertEqual(len(parsed["Listings"]), len(local_listings))

            pipe_companies = {r["company"] for r in parsed["Pipeline"]}
            self.assertIn("RoundTrip Corp", pipe_companies)
            self.assertNotIn(target_archive["id"], {r["id"] for r in parsed["Pipeline"]})
            self.assertIn(target_archive["id"], {r["id"] for r in parsed["Archive"]})
            # All 300+ historical archive rows preserved
            self.assertGreaterEqual(len(parsed["Archive"]), 300)

            upd_sheet_row = next(r for r in parsed["Pipeline"] if r["id"] == target_update["id"])
            self.assertEqual(upd_sheet_row["status"], "screen")
            self.assertIn("Technical interview booked", upd_sheet_row["notes"])

            # Verify persisted Google Doc HTML reflects exact Sheet state and R3 hygiene
            doc_html = Path(store2["files"][cfg2["doc_id"]]["blob"]).read_text(encoding="utf-8")
            doc_text = re.sub(r"<[^>]+>", " ", doc_html)
            self.assertIn("RoundTrip Corp", doc_text)
            self.assertIn(target_update["company"], doc_text)
            self.assertIn("Technical interview booked", doc_text)
            self.assertEqual(scan_forbidden_literals(doc_text), [])
            self.assertNotRegex(doc_text, re.compile(r"\b(hospitality|barista|bartender|sommelier)\b", re.I))

            # Verify updated Drive HTML embeds live sheet_url and doc_url
            drive_html = Path(store2["files"]["1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7"]["blob"]).read_text(encoding="utf-8")
            m_state = re.search(r"/\*__STATE_START__\*/(.*?)/\*__STATE_END__\*/", drive_html, re.S)
            self.assertIsNotNone(m_state)
            embedded_s = json.loads(m_state.group(1).replace("<\\/", "</"))
            self.assertEqual(embedded_s.get("sheet_url"), cfg2["sheet_url"])
            self.assertEqual(embedded_s.get("doc_url"), cfg2["doc_url"])

            # 4. Negative: Widened permissions on Drive file MUST cause sync_backend to fail
            store2["files"][cfg2["sheet_id"]]["permissions"].append({"type": "anyone", "role": "reader"})
            store_path.write_text(json.dumps(store2, indent=2), encoding="utf-8")
            with mock.patch.dict(os.environ, {"PATH": ws.subprocess_env()["PATH"]}):
                perm_res = backend_sync.sync_backend(ws.root, pull_remote=False, push_drive=True, push_html=True)
            self.assertFalse(perm_res["permissions_ok"])
            self.assertFalse(perm_res["ok"])


if __name__ == "__main__":
    unittest.main()
