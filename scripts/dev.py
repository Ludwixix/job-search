#!/usr/bin/env python3
"""Developer entry point for the job-search repo.

One command surface for the things that are easy to get wrong:

    .venv/bin/python3 scripts/dev.py doctor    # is this environment sane?
    .venv/bin/python3 scripts/dev.py build     # dashboard HTML + encrypted bundle
    .venv/bin/python3 scripts/dev.py check     # guardrails + doctor (CI gate)
    .venv/bin/python3 scripts/dev.py test      # fast unit suite (no browser)
    .venv/bin/python3 scripts/dev.py test --ui # headless-Chrome UI tests
    .venv/bin/python3 scripts/dev.py test --all
    .venv/bin/python3 scripts/dev.py clean     # caches + stray logs

Every check prints PASS / WARN / FAIL; the process exits non-zero only on FAIL.
WARN means "works, but fix it when convenient" (e.g. Node not installed).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
RESULTS: list[tuple[str, str, str]] = []  # (state, name, detail)


def _record(state: str, name: str, detail: str = "") -> None:
    RESULTS.append((state, name, detail))
    gate = {"PASS": "PASS", "WARN": "WARN", "FAIL": "FAIL"}.get(state, state)
    print(f"{gate:4} {name}" + (f" — {detail}" if detail else ""))


def pass_(name: str, detail: str = "") -> None:
    _record("PASS", name, detail)


def warn(name: str, detail: str = "") -> None:
    _record("WARN", name, detail)


def fail(name: str, detail: str = "") -> None:
    _record("FAIL", name, detail)


def _run(cmd: list[str], *, timeout: int = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)


def _tail(text: str, lines: int = 12) -> str:
    rows = [r for r in (text or "").strip().splitlines() if r.strip()]
    return "\n".join(rows[-lines:])


# ---------------------------------------------------------------- checks


def check_python() -> None:
    ver = sys.version_info
    if ver >= (3, 11):
        pass_("python", f"{ver.major}.{ver.minor}.{ver.micro}")
    else:
        fail("python", f"{ver.major}.{ver.minor} — need 3.11+")
    in_venv = sys.prefix != sys.base_prefix
    if in_venv:
        pass_("venv", str(Path(sys.prefix).name))
    else:
        warn("venv", "not running inside .venv — use .venv/bin/python3")


def check_modules() -> None:
    for mod in ("cryptography",):
        try:
            __import__(mod)
            pass_(f"module:{mod}", "installed")
        except Exception as exc:  # noqa: BLE001
            fail(f"module:{mod}", f"missing ({exc})")


def check_node() -> None:
    node = shutil.which("node") or ("/Users/s/.codegpt/bin/node" if Path("/Users/s/.codegpt/bin/node").exists() else None)
    if node:
        pass_("node", node)
    else:
        warn("node", "not installed — only needed for the browser extension / Netlify function builds")


def check_gmail() -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import gmail_scan  # noqa: PLC0415

        binary = gmail_scan.resolve_gmail()
    except Exception as exc:  # noqa: BLE001
        warn("gmail CLI", f"could not resolve ({exc})")
        return
    if binary:
        pass_("gmail CLI", binary)
    else:
        warn("gmail CLI", "not found — Gmail scan will skip (set GCLI_BIN)")


def check_passphrase() -> None:
    p = ROOT / "data" / ".jcc_passphrase"
    if not p.exists():
        if os.environ.get("CI"):
            # Gitignored by design; CI never builds the encrypted bundle.
            warn("passphrase", "absent in CI (expected — secrets are not committed)")
        else:
            fail("passphrase", "data/.jcc_passphrase missing — encrypted bundle cannot be built")
        return
    secret = p.read_text(encoding="utf-8").strip()
    if len(secret) >= 12:
        pass_("passphrase", f"{len(secret)} chars")
    else:
        warn("passphrase", f"only {len(secret)} chars — consider a longer one for hosted use")


def check_data() -> None:
    listings = ROOT / "data" / "listings.json"
    try:
        rows = json.loads(listings.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            raise ValueError("listings.json is not a list")
        pass_("data:listings", f"{len(rows)} rows")
    except Exception as exc:  # noqa: BLE001
        fail("data:listings", str(exc))

    apps = ROOT / "data" / "applications.jsonl"
    if not apps.exists():
        warn("data:applications", "applications.jsonl missing")
        return
    bad = 0
    n = 0
    for line in apps.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        n += 1
        try:
            json.loads(line)
        except json.JSONDecodeError:
            bad += 1
    if bad:
        fail("data:applications", f"{bad}/{n} malformed lines")
    else:
        pass_("data:applications", f"{n} rows")


def check_build_fresh() -> None:
    template = ROOT / "app" / "template.html"
    built = ROOT / "app" / "command_center.html"
    sealed = ROOT / "app" / "protected" / "index.html"
    missing = [p.name for p in (built, sealed) if not p.exists() or p.stat().st_size == 0]
    if missing:
        fail("build artifacts", f"missing/empty: {', '.join(missing)} — run: dev.py build")
        return
    if template.stat().st_mtime > min(built.stat().st_mtime, sealed.stat().st_mtime) + 1:
        warn("build artifacts", "template.html is newer than the built HTML — run: dev.py build")
    else:
        pass_("build artifacts", f"{built.stat().st_size // 1024} KB / {sealed.stat().st_size // 1024} KB")


def check_git() -> None:
    if not (ROOT / ".git").exists():
        warn("git", "not a git repository")
        return
    try:
        branch = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip() or "?"
        dirty = [r for r in _run(["git", "status", "--porcelain"]).stdout.splitlines() if r.strip()]
        if dirty:
            warn("git", f"{branch}: {len(dirty)} uncommitted change(s)")
        else:
            pass_("git", f"{branch}: clean")
    except Exception as exc:  # noqa: BLE001
        warn("git", str(exc))


# ---------------------------------------------------------------- commands


def doctor(as_json: bool = False) -> int:
    del RESULTS[:]
    check_python()
    check_modules()
    check_node()
    check_gmail()
    check_passphrase()
    check_data()
    check_build_fresh()
    check_git()
    fails = [r for r in RESULTS if r[0] == "FAIL"]
    warns = [r for r in RESULTS if r[0] == "WARN"]
    if as_json:
        print(json.dumps({"ok": not fails, "fails": fails, "warns": warns,
                          "checks": [{"state": s, "name": n, "detail": d} for s, n, d in RESULTS]}, indent=2))
    else:
        print(f"\n{len(RESULTS) - len(fails) - len(warns)} pass · {len(warns)} warn · {len(fails)} fail")
    return 1 if fails else 0


def check_js_syntax(html_path: Path) -> bool:
    """Extract inline scripts and check syntax with node. Return True if all pass."""
    import re, tempfile
    if not shutil.which("node"):
        warn("js-syntax", "node not found, skipping JS syntax check")
        return True
    html = html_path.read_text(encoding="utf-8", errors="ignore")
    scripts = re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', html, re.S)
    if not scripts:
        return True
    fails = []
    for i, script in enumerate(scripts):
        with tempfile.NamedTemporaryFile(mode='w', suffix='.js', delete=False) as f:
            f.write(script)
            fname = f.name
        try:
            res = _run(["node", "--check", fname], timeout=10)
            if res.returncode != 0:
                fails.append(f"script {i}: {_tail(res.stderr, 3)}")
        finally:
            Path(fname).unlink()
    if fails:
        fail("js-syntax", " | ".join(fails))
        return False
    return True


def cmd_build(verify_only: bool = False) -> int:
    if not verify_only:
        # build_dashboard.py encrypts internally when the content actually
        # changes. Running encrypt_page again here would re-encrypt an unchanged
        # bundle (new IV) and dirty the tree on every build.
        res = _run([PY, "scripts/build_dashboard.py"])
        if res.returncode != 0:
            fail("build_dashboard", _tail(res.stderr or res.stdout, 6).replace("\n", " | "))
            return 1
        pass_("build_dashboard", _tail(res.stdout, 1) or "ok")
    sealed = ROOT / "app" / "protected" / "index.html"
    built = ROOT / "app" / "command_center.html"
    if not built.exists() or not sealed.exists():
        fail("artifacts", "build outputs missing")
        return 1
    html = sealed.read_text(encoding="utf-8", errors="ignore")
    missing = [m for m in ("AES-GCM", "PBKDF2") if m not in html]
    if missing and not verify_only:
        # First build on a fresh machine: encrypt once, then re-verify.
        res = _run([PY, "scripts/encrypt_page.py"])
        if res.returncode != 0:
            fail("encrypt_page", _tail(res.stderr or res.stdout, 6).replace("\n", " | "))
            return 1
        html = sealed.read_text(encoding="utf-8", errors="ignore")
        missing = [m for m in ("AES-GCM", "PBKDF2") if m not in html]
    if missing:
        fail("encryption markers", f"missing {', '.join(missing)}")
        return 1
    if "__STATE_START__" not in built.read_text(encoding="utf-8", errors="ignore"):
        fail("state marker", "command_center.html has no embedded state")
        return 1
    if not check_js_syntax(built):
        return 1
    pass_("artifacts verified", f"{built.stat().st_size // 1024} KB / {sealed.stat().st_size // 1024} KB")
    return 0


def cmd_check() -> int:
    gate = _run([PY, "scripts/guardrail_check.py"])
    if gate.returncode == 0:
        pass_("guardrails", _tail(gate.stdout, 1) or "ok")
    else:
        fail("guardrails", _tail(gate.stderr or gate.stdout, 8).replace("\n", " | "))
    doctor_code = doctor()
    built = ROOT / "app" / "command_center.html"
    js_ok = check_js_syntax(built) if built.exists() else True
    return 1 if (gate.returncode != 0 or doctor_code != 0 or not js_ok) else 0


def cmd_test(scope: str) -> int:
    args = [PY, "-m", "pytest", "tests/unit", "-q"]
    if scope == "fast":
        args += ["--ignore=tests/unit/test_m3_ui.py"]
    elif scope == "ui":
        args = [PY, "-m", "pytest", "tests/unit/test_m3_ui.py", "-q"]
    print("$", " ".join(args))
    return subprocess.run(args, cwd=str(ROOT)).returncode


def cmd_clean(deep: bool = False) -> int:
    removed = 0
    for cache in ROOT.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
        removed += 1
    for extra in (ROOT / ".pytest_cache", ROOT / "nohup.out"):
        if extra.is_dir():
            shutil.rmtree(extra, ignore_errors=True)
            removed += 1
        elif extra.exists():
            extra.unlink()
            removed += 1
    if deep:
        for out in (ROOT / "deploy_netlify",):
            if out.is_dir():
                shutil.rmtree(out, ignore_errors=True)
                removed += 1
    pass_("clean", f"removed {removed} item(s)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Job-search repo developer CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_doctor = sub.add_parser("doctor", help="health-check the environment")
    p_doctor.add_argument("--json", action="store_true")
    sub.add_parser("build", help="rebuild dashboard + encrypted bundle")
    sub.add_parser("check", help="guardrails + doctor")
    p_test = sub.add_parser("test", help="run unit tests")
    p_test.add_argument("--fast", dest="scope", action="store_const", const="fast", default="fast")
    p_test.add_argument("--ui", dest="scope", action="store_const", const="ui")
    p_test.add_argument("--all", dest="scope", action="store_const", const="all")
    p_clean = sub.add_parser("clean", help="remove caches and stray logs")
    p_clean.add_argument("--deep", action="store_true")
    ns = parser.parse_args(argv)

    if ns.cmd == "doctor":
        return doctor(as_json=ns.json)
    if ns.cmd == "build":
        return cmd_build()
    if ns.cmd == "check":
        return cmd_check()
    if ns.cmd == "test":
        return cmd_test(ns.scope)
    if ns.cmd == "clean":
        return cmd_clean(deep=ns.deep)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

