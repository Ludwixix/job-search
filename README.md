# Adaptive Job Search & Employment System

This workspace is designed to run as an **agentic, self-improving job-search operating system** whose sole objective is securing successful employment aligned with your goals.

## Directory Structure
- `profile/master_profile.md` — Source of truth for your experience, skills, target roles, and constraints.
- `profile/star_stories.md` — Behavioral STAR story bank mapped to competencies.
- `memory/adaptation_rules.md` — Active behavioral rules that govern all agents.
- `memory/user_preferences.json` — Standing preferences/guardrails injected into every upgraded prompt.
- `memory/prompt_log.jsonl` — Log of upgraded prompts (intent, confidence) for learning.
- `memory/lessons_learned.md` — Synthesized patterns from outcomes and debriefs.
- `memory/feedback_log.jsonl` — Append-only structured log of feedback, rejections, and user corrections.
- `data/applications.jsonl` — Application pipeline database (managed via `scripts/job_cli.py`).
- `agents/subagent_specs.md` — Specialized subagent definitions and delegation matrix.
- `research/` — Company & role research dossiers with fit scores.
- `resumes/` — Tailored resumes, cover letters, and outreach notes.
- `interviews/` — Role-specific prep guides and post-interview debriefs.
- `templates/` — Best-practices playbook (`resume_best_practices.md`) plus checklists/templates for tailoring, outreach, and debriefs.
- `scripts/job_cli.py` — CLI for tracking applications, logging feedback, and computing conversion metrics.

## Step 0 — Prompt Analysis & Upgrade (every message)
Every message you send the agent is first rewritten into a structured, context-loaded spec. It covers objective, live pipeline context, your standing preferences, constraints, plan, output contract, verification checks and stated assumptions. Only then does the agent act. You'll see one `🎯 Interpreted as:` line at the top of each reply.
- Protocol: `templates/prompt_upgrade_framework.md` · skill: `prompt-upgrader` · compiler: `python3 scripts/upgrade_prompt.py "your message"` · standing prefs: `memory/user_preferences.json` · log: `memory/prompt_log.jsonl`
- Overrides: `/raw <msg>` (skip), `/upgrade <msg>` (preview only), `show prompt` (full spec this turn). Set `prompt_upgrade.display_mode` to `silent|compact|full|preview` for a permanent change.

## How the Learning & Adaptation Loop Works
1. **Before Acting:** Every agent reads `profile/master_profile.md`, `templates/resume_best_practices.md`, and `memory/adaptation_rules.md`.
2. **During Execution:** Applications are tagged with `channel` and `resume_variant` in `data/applications.jsonl`.
3. **After Outcomes / User Feedback:** Debriefs, recruiter responses, rejections, and your edits are logged via `scripts/job_cli.py log-feedback`.
4. **Periodic Synthesis:** The `learning-analyst` agent runs `scripts/job_cli.py metrics`, identifies what converts best, and updates `memory/lessons_learned.md` and `memory/adaptation_rules.md`.

## Daily workflow (v2 – recent & active only)
1. `python3 scripts/refresh.py` (or ask the agent: "refresh my job search")
   - read-only Gmail scan → new confirmations, interview invites, rejections, closed postings
   - **Active rule:** applied ≤30 d; screen/interview ≤45 d (or a live next action ≤60 d). Everything else → `data/archive.jsonl` (never deleted, still feeds learning stats)
   - recomputes follow-ups (+7 d), next actions, rebuilds `app/command_center.html` + encrypted `app/protected/index.html`, and updates Google Drive
2. Open `app/command_center.html` (or download from Drive; progress saved in browser, export/import in Insights).
3. `scripts/daily_refresh_gas.gs` runs on Google Apps Script daily at 7:00 AM AEDT to keep the Drive copy current overnight.
4. Add fresh listings to `data/listings.json` (needs `first_seen`, `last_verified`, optional `closes`); listings auto-hide when closed or unverified >14 d.
Scripts: `upgrade_prompt.py` (Step 0 prompt compiler) · `refresh.py` (pipeline) · `gmail_scan.py` (read-only scanner) · `daily_refresh_gas.gs` (7 AM cloud updater) · `build_dashboard.py` + `app/template.html` (UI) · `encrypt_page.py` (AES-256-GCM) · `render_resume_pdf.py` · `job_cli.py`.

