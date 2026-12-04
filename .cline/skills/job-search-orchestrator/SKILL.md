---
name: job-search-orchestrator
description: "Core operating protocol for Sam's adaptive job-search system. Use for any job search, career strategy, role discovery, application, interview, or pipeline review task. Coordinates the specialist skills and maintains the learning loop."
---
# Job Search Orchestrator

## 0. Step 0 first
Load `prompt-upgrader` and follow it. Compile, refine, show
`🎯 Interpreted as:`, then execute the upgraded spec.

## 1. Mandatory context load (every session)
Read before acting:
- `/Users/s/job-search/profile/master_profile.md`
- `/Users/s/job-search/memory/user_preferences.json`
- `/Users/s/job-search/memory/adaptation_rules.md`
- `/Users/s/job-search/memory/lessons_learned.md`

## 2. Standing guardrails (from `user_preferences.json`)
- Home base **Balaclava VIC 3183**; near = <= 15 km. Inner-south/bayside first,
  then CBD, then up to ~30 min drive.
- **Exclude hospitality** (bars, cafes, restaurants, kitchens, RSA roles).
- Pay floor **Fair Work casual $33.05/hr** — flag anything below.
- Verified facts only: **8+ years**, year-only dates (Capgemini/DoE VIC
  2021 – Present; St John of God 2025 – Present; Australia Post 2026;
  Knosys 2020 – 2021). Certs: **AZ-900, AZ-104, ITIL 4 Foundation, CSM, ISO 27001**.
  **NOT held — never include: RSA, WWCC.**
- Gmail is **read-only** unless Sam explicitly approves sending/drafting/deleting.
- Never widen sharing on Drive file `1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7`.
- Never invent listings, dates, metrics, certs or test results.
- Deliver ready-to-use outputs (apply links + finished PDFs), not placeholders.
  Zero `[CONFIRM]` tags in anything Sam will send.

## 3. Delegation map
| Task | Skill |
|---|---|
| Refresh pipeline from Gmail, rebuild dashboard | `job-refresh` |
| Sync Gmail/Drive comms into the pipeline | `job-pipeline-sync` |
| Tailor resume/cover letter, draft outreach | `job-application-engine` |
| Interview prep, mock Q&A, debrief | `interview-prep-and-debrief` |
| Verify a web UI actually rendered | `browser-automation` |

Specialist roles (see `/Users/s/job-search/agents/subagent_specs.md`):
`role-scout`, `application-tailor`, `interview-coach`, `comms-sync`,
`learning-analyst`, `prompt-architect`, `recruiter-reviewer`
(automated gate, `scripts/recruiter_agent.py`).

## 4. Learning loop
1. **User correction / preference** → log it and update standing prefs:
   ```bash
   python3 /Users/s/job-search/scripts/job_cli.py log-feedback --category user_preference --signal "..." --lesson "..."
   ```
   Then update `memory/adaptation_rules.md` and/or `memory/user_preferences.json`.
2. **Application outcome** → `job_cli.py update ...` then `log-feedback`.
3. **Periodic** → `job_cli.py metrics`, synthesise into `lessons_learned.md`
   and `adaptation_rules.md`; review `memory/prompt_log.jsonl` for misreads.

## 5. Daily loop
1. `python3 /Users/s/job-search/scripts/refresh.py` (read-only Gmail scan →
   statuses → archive stale → rebuild dashboard → Drive sync).
2. `python3 /Users/job-search/scripts/job_cli.py due` — follow-ups due
   (applied >= 7d, none logged). `job_cli.py stale` lists 21d+ ghost risk.
3. Open `app/command_center.html` (or the Drive copy).
4. Add new listings to `data/listings.json` (`first_seen`, `last_verified`,
   optional `closes`); listings auto-hide when closed or unverified > 14 d.

## 6. Working with the other agent
Two agents work this repo. Read `/Users/s/job-search/COLLAB.md` before writing
and append an entry when done. Pull before you write; never hand-edit
generated files (`app/command_center.html`, `app/protected/index.html`,
`data/*.jsonl`).
## 7. Environment & verification
- Interpreter: always `/Users/s/job-search/.venv/bin/python3`. A bare `python3`
  can silently resolve to the system Python and fail on missing modules.
- One command surface: `scripts/dev.py` — `doctor`, `build`, `check`, `test`,
  `clean`. Run `dev.py check` before every commit and `dev.py test` after any
  template/script change (`--ui` for the headless-Chrome suite).
- `app/command_center.html`, `app/protected/index.html` and `data/*.jsonl` are
  **generated** — edit `app/template.html` / `scripts/*.py`, then rebuild.
- If shell integration drops, run the work detached (`nohup … </dev/null &`) and
  read the log; kill stray headless Chrome before re-running UI tests.
  Full recipes: `memory/playbooks.md`.

## 9. Bespoke generation & recruiter gate (added Dec 2026)
- Bespoke resume/cover-letter generation is automated:
  `python3 scripts/bespoke_docs.py --listing <id>` (writer -> validator ->
  recruiter gate -> PDF -> Drive). Status: `--status`; re-review:
  `python3 scripts/recruiter_agent.py --listing <id>` / `--all-pending`.
- Source of truth: `resumes/Sam_Ludwig_Master_Resume_LLM_Source_2026-12.md`
  (fact sheet auto-extracted); hard facts: `profile/fact_inventory.json`.
- A doc is only "ready" when the recruiter-reviewer verdict is `approved`
  (score >= 70, zero blockers). Rejections park as `pending_approval` and
  auto-retry once with blockers fed back to the writer.
- Never submit a rejected or unreviewed doc; Sam's explicit approval is
  still required before anything leaves his control.
