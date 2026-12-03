---
name: daily-refresh
description: "Run Sam's daily job-search pipeline refresh end to end: read-only Gmail scan, status reconciliation, archival of stale applications, dashboard rebuild + encryption, and Google Sheet/Doc/Drive sync. Trigger manually with /daily-refresh or ask to refresh the job search."
---

# Daily refresh

Condensed operating sequence. The `job-refresh` skill has the full protocol; this workflow exists so the whole loop is one slash command.

1. Load the `prompt-upgrader` skill (Step 0), show the `🎯 Interpreted as:` line, then run from the repo root:

   ```bash
   cd /Users/s/job-search && python3 scripts/refresh.py
   ```

   Flags: `--no-gmail` (skip Gmail), `--no-drive` (skip Drive/Sheet/Doc push), `--dry-run` (validate + merge in memory only), `--no-rebuild` (skip dashboard).

2. Read `data/last_run.json`. `drive.ok` / `backend.ok` must be `true` when Drive is configured; a `false` with a gdrive auth error is a **credential** problem (`gdrive auth login`), not a code bug — say so plainly instead of trying to fix code.

3. Report **only what is new or changed** since the previous run, then a ranked top-5 action list (deadlines first, then highest fit, then follow-ups due).

4. Verify before claiming success:

   ```bash
   python3 scripts/guardrail_check.py            # must print OK
   python3 -m unittest tests.unit.test_m1_pipeline
   ```

## Hard rules

- **Gmail is read-only** (`gmail readonly read ...`). Never send, draft, modify or delete mail, and never widen Drive sharing.
- `app/command_center.html` and `app/protected/index.html` are **generated** — change `app/template.html` / `scripts/build_dashboard.py` and rebuild; never hand-edit.
- `data/applications.jsonl` and `data/archive.jsonl` are mutated **only** by `scripts/refresh.py` and `scripts/job_cli.py`. Archive, never delete.
- The refresh is idempotent: running it twice must not change the pipeline files.
- Never surface `localhost` links; the dashboard must work when opened from Drive.