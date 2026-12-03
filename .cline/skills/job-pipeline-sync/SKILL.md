---
name: job-pipeline-sync
description: "Synchronizes job search communications from Gmail and career documents from Google Drive into the local pipeline database and profile. Triggers on: sync my gmail, check my emails for job updates, pull my drive docs, reconcile my applications."
---
# Job Pipeline Sync

## Step 0
Load `prompt-upgrader` first so the sync scope (which company, which thread,
what time window) is explicit before touching Gmail or Drive.

## Safety rules
- **Read-only on external accounts by default.** Never send emails, create
  drafts, delete messages, or change Drive permissions unless Sam explicitly
  asks in this turn.
- Use only `gmail readonly ...` and `gdrive readonly ...` subcommands for reads.
- Never widen sharing on Drive file `1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7`.

## Workflow (`comms-sync`)
1. **Gmail sync**
   - Search recent recruiter outreach, application confirmations, interview
     invites and rejections.
   - Cross-reference with `python3 /Users/s/job-search/scripts/job_cli.py list`.
   - Add missing applications or update statuses (`screen`, `technical`,
     `final`, `offer`, `rejected`).
   - Log rejections/feedback with `job_cli.py log-feedback`.
2. **Drive sync**
   - Locate base resumes, portfolios or job-search spreadsheets and export
     updates into `/Users/s/job-search/resumes/` or `profile/master_profile.md`.
3. **Summary** — report pending replies, upcoming interviews and recommended
   next actions.

## Verify
- `python3 scripts/guardrail_check.py` → OK
- No new `localhost` links, no `AZ-104` / `RSA` / `WWCC` in any output.
