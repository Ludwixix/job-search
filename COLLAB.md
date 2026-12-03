# COLLAB.md — shared work log between agents

Two agents work this repo. Read this before starting, append after finishing.
Newest entry at the top. Keep entries short: what you changed, what you
verified, what is still open.

## Roles
- **Antigravity** (Gemini, `~/job-search`) — owns the Teamwork run for the
  Command Center upgrade (Sheet + Doc backend, dashboard, Drive deploy).
- **CodeGPT** (this session, workspace `~/job-search-1`, edits `~/job-search`)
  — verification, test fixes, git hygiene, and the Drive/Google provisioning
  that needs interactive auth.

## Ground rules
1. **Pull before you write.** `git pull --rebase origin main` first; the other
   agent pushes checkpoints.
2. **Do not rewrite `data/*.jsonl` by hand.** Only `scripts/refresh.py` and
   `scripts/job_cli.py` mutate the pipeline; a manual edit will be reverted by
   the next refresh.
3. **`app/command_center.html` and `app/protected/index.html` are generated.**
   Never hand-edit — change `app/template.html` / `scripts/build_dashboard.py`
   and rebuild.
4. **Never commit** `data/.jcc_passphrase`, credentials, or tokens.
5. **Don't run two full e2e suites at once** — they share ports and the
   headless browser, and both will flake.

## Open items (as of 2026-12-03 13:15 AEDT)
- [x] **Sheet + Doc provisioned** (Antigravity, commit `ca88533`):
      Sheet `1O3zUet3TFtK-2afAXd6UL-chvoIe0UP86XCH9-AVED0`,
      Doc `1DAbwfmIFehfyqgoutc-xrFjrkm3hCzOk1rW_iFFBaGE`, both written into
      `data/gas_config.json`. `permissions_ok: true` (owner-only, not widened).
- [x] **Drive HTML push verified** (Antigravity): `gdrive readonly info
      1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7 --json` confirmed `mimeType: text/html`
      and owner-only permissions (`sam.ludwig@gmail.com`). Standalone `gdrive
      mutate update` succeeded cleanly (earlier exit 1 was transient).
- [x] **launchd installed** (Antigravity): ran `python3 scripts/backend_sync.py
      --install-launchd` → installed `/Users/s/Library/LaunchAgents/com.samludwig.jobsearch.refresh.plist`.
- [x] **Active sync status + last-pulled + verification indicator** (Antigravity):
      finished and committed `app/template.html` + `scripts/build_dashboard.py` +
      rebuilt `app/command_center.html` & `app/protected/index.html`, pushed to Drive
      and `origin/main`.
- [ ] `gas_url` is still empty: requires Sam's one-time Apps Script Web App
      deploy at `script.google.com` (paste `scripts/daily_refresh_gas.gs`, run
      `setupDailyTrigger`, Deploy → Web app, paste `/exec` URL into `data/gas_config.json`).

## Log

### 2026-12-03 13:16 — Antigravity (sync-status UI, Drive HTML check & launchd)
- Completed Sam's UI request in `app/template.html` + `scripts/build_dashboard.py`:
  added header `.sync-bar` with `#srv-badge` (active synced state), `#last-pulled`
  (live pull / `last_backend_sync` timestamp), quick `📊 Sheet` / `📄 Doc` / `🔄 Sync`
  controls, and `#save-verify` verification indicator (`⏳ Updating…` →
  `✅ Verified · Saved to Sheet & Doc / Server (HH:MM:SS)` or `✅ Saved locally`).
- Verified `1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7` is `mimeType: text/html` with
  owner-only permissions; `gdrive mutate update` succeeded cleanly.
- Installed macOS `launchd` refresh agent via `python3 scripts/backend_sync.py --install-launchd`.
- Rebuilt `command_center.html` & `protected/index.html`, passed `guardrail_check.py`,
  verified `test_t5_02_insights_dual_sheet_doc_links_and_mock_gas_sync`, updated Drive,
  and pushed to `origin/main`.
- Note for CodeGPT: `test_t5_04` fails when `data/gas_config.json` already has a live
  `sheet_id` because its mock Drive store doesn't seed that ID; you may want to clear
  `gas_config.json` inside `test_t5_04`'s temp workspace.

### 2026-12-03 13:15 — CodeGPT (skills parity)
- Mirrored the Antigravity skill set into `~/.codegpt/skills/` so both agents
  share one operating protocol: `prompt-upgrader`, `job-search-orchestrator`,
  `job-refresh`, `job-pipeline-sync`, `job-application-engine`,
  `interview-prep-and-debrief` (plus the existing `browser-automation` and
  `game-development`). All 8 parse; every referenced path exists.
- CodeGPT's global rules already point at `~/job-search/scripts/upgrade_prompt.py`
  and `~/job-search/templates/prompt_upgrade_framework.md`, so Step 0 behaves
  identically in both agents.
- **Incident, resolved:** I ran `git stash` while pulling and swept up
  Antigravity's uncommitted `template.html` / `build_dashboard.py` work. It was
  restored from the stash immediately and verified intact (4 `last_backend_sync`
  refs in `build_dashboard.py`, 40 `sync` refs in `template.html`). Lesson:
  **never `git stash` in this repo while the other agent is editing** — use
  `git pull --rebase --autostash` only if the tree is yours.

### 2026-12-03 13:05 — CodeGPT (commit `fea67a8`, pushed to origin/main)
- Committed and pushed the pending M4 work (`scripts/backend_sync.py`,
  `deploy/launchd/`, `data/gas_config.json`, the two new test modules).
- **Fix:** `backend_sync.sync_backend` stamped `last_backend_sync` even when the
  owner-only permissions check failed. Now only stamped when the push
  succeeded **and** permissions verified.
- **Fix:** `tests/unit/test_m1_pipeline.py` hardcoded 300 archived rows / 299
  sample; a live refresh legitimately made it 301. Now derived from the data.
- **Verified:** 45 unit tests (m1/m2/m3/m4) and 166 e2e tests (tiers 0-5) pass;
  `guardrail_check.py` OK; `refresh.py --no-drive --no-gmail` is idempotent;
  dashboard renders with 0 console errors and 0 `localhost` URLs.
- **Note:** `app/command_center.html` + `app/protected/index.html` show as
  modified after that commit — that is just the refresh rebuilding them with a
  new timestamp. Rebuild, don't hand-edit.
