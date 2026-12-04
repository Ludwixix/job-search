---
name: env-doctor
description: "Diagnose and repair Sam's job-search development environment: venv/interpreter problems, missing modules, Node/Gmail CLI, build-vs-template drift, generated-file mistakes, wedged terminals, leftover headless Chrome or stray processes. Use when a command fails oddly, a module is missing, the dashboard looks stale, builds behave inconsistently, or the shell stops reporting output."
---
# Environment Doctor

## Step 0
Load `prompt-upgrader` first. Then diagnose before changing anything: this skill
is for *environment* faults, not application logic.

## 1. Run the health check
```bash
cd /Users/s/job-search
.venv/bin/python3 scripts/dev.py doctor          # human-readable
.venv/bin/python3 scripts/dev.py doctor --json   # machine-readable
```
Read the **FAIL** lines first, then WARN. Exit code is non-zero only on FAIL.
Known acceptable WARNs on this machine: `node` (not installed), `passphrase`
(short), `git` (uncommitted work in progress).

## 2. Map the fault

| Symptom | Likely cause | Fix |
|---|---|---|
| `ModuleNotFoundError` for `cryptography`/`pytest` | wrong interpreter (system `python3`) | re-run with `.venv/bin/python3` |
| `python3` behaves differently between shells | venv not activated / lost | use the absolute venv path |
| Dashboard lacks recent edits | template newer than built HTML | `.venv/bin/python3 scripts/dev.py build` |
| `app/protected/index.html` unreadable/odd | encrypt step skipped or failed | `dev.py build`, check `AES-GCM`/`PBKDF2` markers |
| `init_sys_streams: Bad file descriptor` | detached child inherited dead stdin | re-run with `</dev/null` |
| UI test hangs at `Page.navigate` | leftover headless Chrome / parallel run | `pkill -f "Chrome for Testing"`, re-run once |
| Gmail scan silently does nothing | CLI not on PATH | `GCLI_BIN=/Users/s/.gemini/antigravity/bin/gmail` |
| Commands seem to not run, no output | shell integration wedged | detached run + log file (below) |
| `data/*.jsonl` looks hand-edited | manual edit (forbidden) | restore from git; regenerate via `refresh.py` |

## 3. Detached execution (wedged terminal)
```bash
nohup sh -c 'cd /Users/s/job-search && .venv/bin/python3 scripts/dev.py check > /tmp/check.log 2>&1 </dev/null' &
cat /tmp/check.log
```
The `</dev/null` is required. Never assume a detached command failed just because
the terminal showed no completion — check the log file.

## 4. Repair, then prove it
```bash
.venv/bin/python3 scripts/dev.py build
.venv/bin/python3 scripts/dev.py check
.venv/bin/python3 scripts/dev.py test
```
Report what was actually broken, the fix, and the verification output. If a fix
required a workaround, record it in `memory/lessons_learned.md`.

## 5. Cleanup
```bash
pkill -f "Chrome for Testing" 2>/dev/null; pkill -f "chrome-headless-shell" 2>/dev/null
.venv/bin/python3 scripts/dev.py clean
```
Leave no background jobs, stray browsers, or `nohup.out` behind.
