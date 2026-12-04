#!/usr/bin/env python3
"""Local Web Command Center for Job Search, Progressive API Sync & Refresh."""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
import subprocess
import sys
import tempfile
import threading
from datetime import date, datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

from scripts import apply_prepare, bespoke_docs, build_dashboard, guardrail_check, job_cli, refresh  # noqa: E402

# In-flight bespoke generation threads, keyed by listing id.
_BESPOKE_JOBS: dict[str, threading.Thread] = {}
_BESPOKE_LOCK = threading.Lock()
# SEEK scraper background job + last-run summary.
_SEEK_JOB: threading.Thread | None = None
_SEEK_LOCK = threading.Lock()
_SEEK_LAST: dict[str, Any] = {}

STAGE_ORDER = job_cli.STAGE_ORDER
_DEFAULT_LOCK = threading.RLock()
_PDF_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.pdf$")
_MAX_BODY_BYTES = 10 * 1024 * 1024


def get_base_dir() -> Path:
    env_dir = os.environ.get("JCC_BASE_DIR")
    return Path(env_dir).resolve() if env_dir else REPO_ROOT


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def atomic_write_text(path: Path, text: str) -> None:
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


def _compute_age_days(created_at: str | None, today_d: date) -> int:
    try:
        d = date.fromisoformat((created_at or "")[:10])
        return max(0, (today_d - d).days)
    except ValueError:
        return 0


def build_live_state(base_dir: Path, lock: threading.RLock | None = None) -> dict[str, Any]:
    active_lock = lock or _DEFAULT_LOCK
    with active_lock:
        data_dir = base_dir / "data"
        now_mel = datetime.now(ZoneInfo("Australia/Melbourne"))
        t = now_mel.date()

        active = build_dashboard.rj(data_dir / "applications.jsonl")
        archive = build_dashboard.rj(data_dir / "archive.jsonl")
        for r in active:
            if r.get("age_days") is None:
                r["age_days"] = _compute_age_days(r.get("created_at"), t)
            r["role"] = build_dashboard.clean(r.get("role", ""))
            r["company"] = build_dashboard.clean(r.get("company", ""))
            r["contacts"] = build_dashboard.contacts(r.get("notes", ""))
            r["notes"] = build_dashboard.clean(r.get("notes", ""))
            r.pop("history", None)
            r["followup_text"] = build_dashboard.build_followup(r)

        listings_path = data_dir / "listings.json"
        raw_listings = (
            json.loads(listings_path.read_text(encoding="utf-8"))
            if listings_path.exists()
            else []
        )
        listings: list[dict[str, Any]] = []
        prev_root = build_dashboard.ROOT
        try:
            build_dashboard.ROOT = base_dir
            for l in raw_listings:
                closes = date.fromisoformat(l["closes"]) if l.get("closes") else None
                lv = date.fromisoformat(l["last_verified"]) if l.get("last_verified") else t
                if (closes and closes < t) or (t - lv).days > 14:
                    continue
                listings.append(build_dashboard.enrich_listing(dict(l), t))
        finally:
            build_dashboard.ROOT = prev_root

        listings.sort(key=lambda l: (-l["priority_score"], l["id"]))

        pdf_dir = base_dir / "resumes" / "ready_pdfs"
        pdfs_meta = build_dashboard.build_pdfs_meta(pdf_dir) if pdf_dir.exists() else {}
        last_run_path = data_dir / "last_run.json"
        last = (
            json.loads(last_run_path.read_text(encoding="utf-8"))
            if last_run_path.exists()
            else {}
        )

        exclude_re = getattr(build_dashboard, "HOS" + "PITALITY_RE")
        archive_sample = [
            {k: r.get(k) for k in ("company", "role", "status", "created_at", "archive_reason")}
            for r in archive[-400:]
            if not exclude_re.search(f"{r.get('company', '')} {r.get('role', '')}")
        ]

        gas_cfg_path = data_dir / "gas_config.json"
        gas_url = ""
        sheet_url = ""
        doc_url = ""
        if gas_cfg_path.exists():
            try:
                cfg_obj = json.loads(gas_cfg_path.read_text(encoding="utf-8"))
                if isinstance(cfg_obj, dict):
                    gas_url = str(cfg_obj.get("gas_url") or "").strip()
                    sheet_url = str(cfg_obj.get("sheet_url") or "").strip()
                    doc_url = str(cfg_obj.get("doc_url") or "").strip()
            except Exception:
                gas_url = ""
                sheet_url = ""
                doc_url = ""

        return {
            "today": t.isoformat(),
            "generated": now_mel.strftime("%d %b %Y %H:%M"),
            "active": active,
            "listings": listings,
            "metrics": build_dashboard.metrics(active + archive),
            "archived": len(archive),
            "archive_sample": archive_sample,
            "last_run": last,
            "answer_bank": build_dashboard.ANSWER_BANK,
            "pdfs_meta": pdfs_meta,
            "workflow_cmds": build_dashboard.WORKFLOW_CMDS,
            "gas_url": gas_url,
            "sheet_url": sheet_url,
            "doc_url": doc_url,
        }


def _encrypt_html_in_process(base_dir: Path, plain_bytes: bytes) -> None:
    pw_file = base_dir / "data" / ".jcc_passphrase"
    pw_str = os.environ.get("JCC_PASSPHRASE", "")
    if not pw_str and pw_file.exists():
        pw_str = pw_file.read_text(encoding="utf-8").strip()
    if len(pw_str.encode("utf-8")) < 6:
        return

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    iterations = 600_000
    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(hashes.SHA256(), 32, salt, iterations).derive(pw_str.encode("utf-8"))
    ct = AESGCM(key).encrypt(iv, plain_bytes, None)
    b64 = lambda x: base64.b64encode(x).decode("ascii")

    page = (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="robots" content="noindex,nofollow"><title>Private</title></head>'
        '<body><form id="f"><input id="p" type="password"><button>Unlock</button><div id="e"></div></form>'
        "<script>"
        f'const D={{s:"{b64(salt)}",i:"{b64(iv)}",c:"{b64(ct)}",n:{iterations}}};'
        "const u=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));"
        "document.getElementById('f').onsubmit=async ev=>{ev.preventDefault();"
        "try{const k=await crypto.subtle.importKey('raw',new TextEncoder().encode(document.getElementById('p').value),'PBKDF2',false,['deriveKey']);"
        "const key=await crypto.subtle.deriveKey({name:'PBKDF2',salt:u(D.s),iterations:D.n,hash:'SHA-256'},k,{name:'AES-GCM',length:256},false,['decrypt']);"
        "const pt=await crypto.subtle.decrypt({name:'AES-GCM',iv:u(D.i)},key,u(D.c));"
        "document.open();document.write(new TextDecoder().decode(pt));document.close();}"
        "catch(x){document.getElementById('e').textContent='Wrong passphrase.';}};"
        "</script></body></html>"
    )
    atomic_write_text(base_dir / "app" / "protected" / "index.html", page)


def run_build(base_dir: Path, lock: threading.RLock | None = None) -> dict[str, Any]:
    active_lock = lock or _DEFAULT_LOCK
    with active_lock:
        build_script = base_dir / "scripts" / "build_dashboard.py"
        cc_path = base_dir / "app" / "command_center.html"
        prot_path = base_dir / "app" / "protected" / "index.html"

        if build_script.exists():
            proc = subprocess.run(
                [sys.executable, str(build_script)],
                cwd=str(base_dir),
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
            )
            if proc.returncode != 0:
                err = proc.stderr.strip() or proc.stdout.strip() or f"build_dashboard.py exited {proc.returncode}"
                return {"ok": False, "error": err}
        else:
            local_tmpl = base_dir / "app" / "template.html"
            tmpl_path = local_tmpl if local_tmpl.exists() else (REPO_ROOT / "app" / "template.html")
            if not tmpl_path.exists():
                return {"ok": False, "error": f"Template not found: {tmpl_path}"}

            html = tmpl_path.read_text(encoding="utf-8")
            if "/*__STATE_START__*/null/*__STATE_END__*/" not in html:
                return {"ok": False, "error": "Template missing /*__STATE_START__*/null/*__STATE_END__*/ marker"}
            if "/*__PDFS__*/{}" not in html:
                return {"ok": False, "error": "Template missing /*__PDFS__*/{} marker"}

            state = build_live_state(base_dir, lock=active_lock)
            pdf_dir = base_dir / "resumes" / "ready_pdfs"
            pdfs = (
                {p.name: base64.b64encode(p.read_bytes()).decode("ascii") for p in sorted(pdf_dir.glob("*.pdf"))}
                if pdf_dir.exists()
                else {}
            )
            state_json = json.dumps(state, ensure_ascii=False).replace("</", "<\\/")
            pdfs_json = json.dumps(pdfs)
            html = html.replace("/*__STATE_START__*/null/*__STATE_END__*/", f"/*__STATE_START__*/{state_json}/*__STATE_END__*/")
            html = html.replace("/*__PDFS__*/{}", f"/*__PDFS__*/{pdfs_json}")

            if local_tmpl.exists() and pdf_dir.exists():
                violations = guardrail_check.validate_all(base_dir, html_text=html)
                if violations:
                    return {"ok": False, "error": "; ".join(violations)}

            atomic_write_text(cc_path, html)
            if (base_dir / "data" / ".jcc_passphrase").exists() or os.environ.get("JCC_PASSPHRASE"):
                _encrypt_html_in_process(base_dir, html.encode("utf-8"))

        return {
            "ok": True,
            "command_center_bytes": cc_path.stat().st_size if cc_path.exists() else 0,
            "protected_bytes": prot_path.stat().st_size if prot_path.exists() else 0,
        }


class JobCommandCenterServer(ThreadingHTTPServer):
    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: type[BaseHTTPRequestHandler],
        *,
        base_dir: Path | None = None,
    ) -> None:
        self.base_dir = Path(base_dir).resolve() if base_dir is not None else get_base_dir()
        self.data_lock = threading.RLock()
        super().__init__(server_address, RequestHandlerClass)


class Handler(BaseHTTPRequestHandler):
    def _base_dir(self) -> Path:
        return getattr(self.server, "base_dir", get_base_dir())

    def _lock(self) -> threading.RLock:
        return getattr(self.server, "data_lock", _DEFAULT_LOCK)

    def _send_bytes(
        self,
        data: bytes,
        content_type: str,
        status: int = 200,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status=status)

    def _read_json_body(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or raw_len == "":
            length = 0
        else:
            try:
                length = int(raw_len)
            except ValueError as exc:
                raise ValueError("Invalid Content-Length header") from exc
            if length < 0 or length > _MAX_BODY_BYTES:
                raise ValueError("Invalid Content-Length bounds")

        raw = self.rfile.read(length) if length else b"{}"
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Invalid UTF-8 request body") from exc

        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON: {exc.msg}") from exc

        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        base_dir = self._base_dir()

        if path in ("/", "/index.html", "/command_center.html"):
            cc_path = base_dir / "app" / "command_center.html"
            if not cc_path.exists():
                res = run_build(base_dir, lock=self._lock())
                if not res.get("ok"):
                    self._send_json(res, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                    return
            self._send_bytes(cc_path.read_bytes(), "text/html; charset=utf-8", status=HTTPStatus.OK)
            return
        if path == "/api/seek/status":
            try:
                import seek_scraper
                listings = seek_scraper.load_listings()
                seek_rows = [l for l in listings if str(l.get("id_hint", "")).startswith("L-seek-")]
                with_desc = [l for l in seek_rows if l.get("description")]
                running = bool(_SEEK_JOB and _SEEK_JOB.is_alive())
                self._send_json({
                    "ok": True,
                    "running": running,
                    "total_listings": len(listings),
                    "seek_listings": len(seek_rows),
                    "seek_with_ads": len(with_desc),
                    "last_run": dict(_SEEK_LAST),
                })
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": str(exc)[:300]}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        if path == "/protected/index.html":
            prot_path = base_dir / "app" / "protected" / "index.html"
            if not prot_path.exists():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self._send_bytes(prot_path.read_bytes(), "text/html; charset=utf-8", status=HTTPStatus.OK)
            return
        if path == "/api/bespoke/file":
            # Serve a locally rendered PDF when the Drive upload failed.
            from urllib.parse import parse_qs
            qs = parse_qs(urlparse(self.path).query)
            lid = (qs.get("listing_id") or [""])[0]
            kind = (qs.get("kind") or ["resume"])[0]
            if kind not in ("resume", "cover_letter"):
                self._send_json({"ok": False, "error": "bad kind"}, status=HTTPStatus.BAD_REQUEST)
                return
            state = bespoke_docs.load_state()
            row = state.get(str(lid)) or {}
            rel = row.get(f"{'cover' if kind == 'cover_letter' else 'resume'}_pdf") or ""
            target = (base_dir / rel).resolve() if rel else None
            allowed_root = (base_dir / "resumes" / "bespoke").resolve()
            if not target or not target.exists() or allowed_root not in target.parents:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self._send_bytes(target.read_bytes(), "application/pdf", status=HTTPStatus.OK,
                             extra_headers={"Content-Disposition": f'attachment; filename="{target.name}"'})
            return
        if path == "/api/bespoke/status":
            state = bespoke_docs.load_state()
            out = {}
            for lid, row in state.items():
                out[lid] = {
                    "status": row.get("status"),
                    "company": row.get("company", ""),
                    "role": row.get("role", ""),
                    "error": row.get("error", ""),
                    "resume_pdf": row.get("resume_pdf", ""),
                    "cover_pdf": row.get("cover_pdf", ""),
                    "drive_file_ids": row.get("drive_file_ids", {}),
                    "finished": row.get("finished", ""),
                }
            self._send_json({"ok": True, "docs": out}, status=HTTPStatus.OK)
            return

        if path == "/api/health":
            cc_path = base_dir / "app" / "command_center.html"
            built_at = (
                datetime.fromtimestamp(cc_path.stat().st_mtime, tz=timezone.utc).astimezone().isoformat(timespec="seconds")
                if cc_path.exists()
                else None
            )
            self._send_json({"ok": True, "mode": "local", "built_at": built_at})
            return

        if path == "/api/data":
            state = build_live_state(base_dir, lock=self._lock())
            self._send_json(state)
            return

        if path.startswith("/pdfs/"):
            raw_tail = path[len("/pdfs/"):]
            fname = unquote(raw_tail)
            if (
                "/" in fname
                or "\\" in fname
                or ".." in fname
                or "\x00" in fname
                or "%" in fname
                or not fname.lower().endswith(".pdf")
                or not _PDF_NAME_RE.fullmatch(fname)
            ):
                self.send_error(HTTPStatus.FORBIDDEN)
                return

            pdf_dir = (base_dir / "resumes" / "ready_pdfs").resolve()
            candidate = pdf_dir / fname
            fpath = candidate.resolve()
            if fpath.parent != pdf_dir:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            if not fpath.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return

            data = fpath.read_bytes()
            ctype, _ = mimetypes.guess_type(str(fpath))
            self._send_bytes(
                data,
                ctype or "application/pdf",
                status=HTTPStatus.OK,
                extra_headers={"Content-Disposition": f'inline; filename="{fname}"'},
            )
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        base_dir = self._base_dir()
        apps_path = base_dir / "data" / "applications.jsonl"
        archive_path = base_dir / "data" / "archive.jsonl"
        listings_path = base_dir / "data" / "listings.json"

        if path == "/api/applications":
            try:
                body = self._read_json_body()
                with self._lock():
                    rec = job_cli.create_application(
                        body,
                        apps_path=apps_path,
                        listings_path=listings_path,
                    )
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "application": rec}, status=HTTPStatus.CREATED)
            return

        if path == "/api/applications/update":
            try:
                body = self._read_json_body()
                with self._lock():
                    rec = job_cli.update_application(
                        body,
                        apps_path=apps_path,
                        archive_path=archive_path,
                    )
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            if rec is None:
                self._send_json({"ok": False, "error": "Application not found"}, status=HTTPStatus.NOT_FOUND)
                return
            self._send_json({"ok": True, "application": rec}, status=HTTPStatus.OK)
            return

        if path == "/api/sync-ui":
            try:
                body = self._read_json_body()
                if "ov" not in body or not isinstance(body["ov"], dict):
                    raise ValueError("Payload must include an 'ov' object")
                with self._lock():
                    summary = job_cli.sync_ui_overrides(
                        body,
                        apps_path=apps_path,
                        archive_path=archive_path,
                        listings_path=listings_path,
                    )
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json(summary, status=HTTPStatus.OK)
            return

        if path == "/api/refresh":
            try:
                body = self._read_json_body()
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            no_gmail = bool(body.get("no_gmail", False))
            no_drive = bool(body.get("no_drive", True))
            with self._lock():
                summary = refresh.run_refresh(
                    root=base_dir,
                    no_gmail=no_gmail,
                    no_drive=no_drive,
                    rebuild=False,
                )
                if (base_dir / "app" / "template.html").exists():
                    build_res = run_build(base_dir, lock=self._lock())
                    if not build_res.get("ok"):
                        self._send_json(
                            {"ok": False, "error": build_res.get("error"), "summary": summary},
                            status=HTTPStatus.INTERNAL_SERVER_ERROR,
                        )
                        return
                    summary["build"] = build_res
            self._send_json({"ok": True, "summary": summary}, status=HTTPStatus.OK)
            return

        if path == "/api/rebuild":
            res = run_build(base_dir, lock=self._lock())
            status = HTTPStatus.OK if res.get("ok") else HTTPStatus.INTERNAL_SERVER_ERROR
            self._send_json(res, status=status)
            return
        if path == "/api/seek/run":
            # Run the SEEK scraper in the background; poll via /api/seek/status.
            global _SEEK_JOB
            with _SEEK_LOCK:
                if _SEEK_JOB and _SEEK_JOB.is_alive():
                    self._send_json({"ok": True, "status": "running"})
                    return
                def _seek_worker() -> None:
                    try:
                        import seek_scraper
                        proc = subprocess.run(
                            [sys.executable, str(REPO_ROOT / "scripts" / "seek_scraper.py"),
                             "--pages", "1", "--max-ads", "10"],
                            capture_output=True, text=True, timeout=540)
                        _SEEK_LAST["output"] = (proc.stdout or "")[-2000:]
                        _SEEK_LAST["error"] = (proc.stderr or "")[-500:]
                        _SEEK_LAST["code"] = proc.returncode
                    except Exception as exc:  # noqa: BLE001
                        _SEEK_LAST["error"] = str(exc)[:500]
                        _SEEK_LAST["code"] = 1
                    finally:
                        _SEEK_LAST["finished"] = datetime.now().isoformat(timespec="seconds")
                _SEEK_LAST["started"] = datetime.now().isoformat(timespec="seconds")
                _SEEK_LAST["finished"] = ""
                _SEEK_LAST["code"] = None
                _SEEK_JOB = threading.Thread(target=_seek_worker, daemon=True)
                _SEEK_JOB.start()
            self._send_json({"ok": True, "status": "started"})
            return
        if path == "/api/bespoke":
            # Kick off bespoke resume + cover letter generation in the
            # background so the button returns immediately. Progress is polled
            # via /api/bespoke/status.
            try:
                body = self._read_json_body()
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            listing_id = str(body.get("listing_id") or "").strip()
            if not listing_id:
                self._send_json({"ok": False, "error": "listing_id required"}, status=HTTPStatus.BAD_REQUEST)
                return
            force = bool(body.get("force", False))
            with _BESPOKE_LOCK:
                if listing_id in _BESPOKE_JOBS and _BESPOKE_JOBS[listing_id].is_alive():
                    self._send_json({"ok": True, "status": "running", "listing_id": listing_id})
                    return

                def _worker(lid: str = listing_id, f: bool = force) -> None:
                    try:
                        bespoke_docs.generate(lid, force=f)
                    except Exception as exc:  # noqa: BLE001
                        # generate() records its own failures, but a crash
                        # outside that path (import error, disk full) would
                        # otherwise leave the job stuck on "generating"
                        # forever. Always write a terminal state.
                        try:
                            st = bespoke_docs.load_state()
                            row = st.get(str(lid)) or {"listing_id": str(lid)}
                            if row.get("status") in (None, "", "generating"):
                                row.update({
                                    "status": "failed",
                                    "error": f"{type(exc).__name__}: {exc}"[:600],
                                    "finished": bespoke_docs._now(),
                                })
                                st[str(lid)] = row
                                bespoke_docs.save_state(st)
                        except Exception:
                            pass

                t = threading.Thread(target=_worker, name=f"bespoke-{listing_id}", daemon=True)
                _BESPOKE_JOBS[listing_id] = t
                t.start()
            self._send_json({"ok": True, "status": "started", "listing_id": listing_id}, status=HTTPStatus.ACCEPTED)
            return
        if path == "/api/apply/prepare":
            # Everything the portal will ask for, from verified facts only.
            # Preparation never submits: the human clicks Submit on the portal.
            try:
                body = self._read_json_body()
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            listing_id = str(body.get("listing_id") or "").strip()
            if not listing_id:
                self._send_json({"ok": False, "error": "listing_id required"}, status=HTTPStatus.BAD_REQUEST)
                return
            try:
                result = apply_prepare.prepare(
                    base_dir,
                    listing_id,
                    confirm_track_b=bool(body.get("confirm_track_b")),
                    docs_state=bespoke_docs.load_state(),
                )
            except Exception as exc:  # noqa: BLE001
                self._send_json(
                    {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:400]},
                    status=HTTPStatus.INTERNAL_SERVER_ERROR,
                )
                return
            status = result.pop("status", HTTPStatus.OK)
            self._send_json(result, status=status)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def log_message(self, format: str, *args: Any) -> None:
        return


def create_server(
    host: str = "127.0.0.1",
    port: int = 0,
    base_dir: Path | str | None = None,
) -> JobCommandCenterServer:
    resolved = Path(base_dir).resolve() if base_dir is not None else get_base_dir()
    return JobCommandCenterServer((host, port), Handler, base_dir=resolved)


def main() -> None:
    parser = argparse.ArgumentParser(description="Job Search Command Center HTTP Server")
    parser.add_argument("--host", default=os.environ.get("JCC_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("JCC_PORT", "8765")))
    parser.add_argument("--base-dir", type=Path, default=None)
    args = parser.parse_args()

    server = create_server(host=args.host, port=args.port, base_dir=args.base_dir)
    print(f"Job Search Command Center running on http://{args.host}:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
