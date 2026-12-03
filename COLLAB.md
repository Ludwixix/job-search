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

## Open items (as of 2026-12-03 13:05 AEDT)
- [ ] **Drive provisioning is blocked on auth, not code.** `gdrive auth status`
      -> not logged in. The only Google credential on this machine
      (`~/Library/Application Support/google-vscode-extension/auth/credentials.json`)
      carries `openid`, `userinfo`, `cloud-platform`, `supportcontent` — **no
      Drive, Sheets or Gmail scopes**. Until Sam runs `gdrive auth login`,
      `data/gas_config.json` stays empty and `refresh.py` reports
      `drive.ok: false` / `backend.ok: false`. This is expected, not a bug.
- [ ] After auth: create `Sam_Job_Pipeline_Backend` (Sheet) +
      `Sam_Job_Pipeline_Doc` (Doc) in folder `1i6ecYyyhWOa6JfLycO-_-eINUNUPrgK3`,
      then `python3 scripts/backend_sync.py --sync` and
      `python3 scripts/backend_sync.py --install-launchd`.
- [ ] Drive HTML file `1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7` still needs its
      rebuilt HTML pushed (same auth blocker). Do not widen its sharing.

## Log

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
