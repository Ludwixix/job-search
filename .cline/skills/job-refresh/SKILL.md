---
name: job-refresh
description: "Run Sam's daily job-search refresh: read-only Gmail scan, status reconciliation, archiving stale applications, dashboard rebuild + encryption, and Google Sheet/Doc/Drive sync. Triggers on: refresh my job search, update my pipeline, run the daily refresh, sync my dashboard."
---
# Job Refresh

## Step 0
Load `prompt-upgrader` first. The upgraded spec decides scope
(full refresh vs `--no-gmail` vs `--no-drive`).

## Command
```bash
cd /Users/s/job-search && .venv/bin/python3 scripts/refresh.py
```
Always use the venv interpreter: a bare `python3` can resolve to the system
Python and fail on missing modules.
Flags: `--no-gmail` (skip Gmail), `--no-drive` (skip Drive/Sheet/Doc push),
`--dry-run` (validate + merge in memory only), `--no-rebuild` (skip dashboard).

## What it does
1. **Gmail (read-only)** — `gmail readonly read "<query>"` only. New
   confirmations, interview invites, rejections, closed postings. Never sends,
   drafts, modifies or deletes.
2. **Reconcile** — updates `data/applications.jsonl` statuses.
3. **Archive** — applied <= 30 d, screen/interview <= 45 d (or a live next
   action <= 60 d) stay active; everything else moves to
   `data/archive.jsonl` (never deleted; feeds conversion stats).
4. **Rebuild** — `scripts/build_dashboard.py` → `app/command_center.html`,
   then `scripts/encrypt_page.py` → `app/protected/index.html`.
5. **Backend sync** — `scripts/backend_sync.py` pushes the Sheet
   (`Sam_Job_Pipeline_Backend`), the Doc (`Sam_Job_Pipeline_Doc`) and the
   dashboard HTML to Drive, then verifies owner-only permissions.

## Verify
```bash
.venv/bin/python3 scripts/dev.py check   # guardrails + environment doctor
.venv/bin/python3 scripts/dev.py test    # fast unit suite
```
Check `data/last_run.json`: `drive.ok` / `backend.ok` should be `true` when
Drive is configured. If they are `false` with a gdrive auth error, that is a
**credential** problem (`gdrive auth login`), not a code bug — say so plainly.

## Gotchas
- `app/command_center.html` and `app/protected/index.html` are **generated**.
  Never hand-edit; change `app/template.html` or `scripts/build_dashboard.py`.
- The refresh is idempotent — running it twice must not change
  `applications.jsonl` or `archive.jsonl`.
- Never surface `localhost` links; the dashboard must work from a remote VM.
