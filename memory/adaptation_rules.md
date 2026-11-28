# Adaptation Rules

> **Purpose:** Active, evolving rules that govern how all job-search agents behave. Every time the user gives feedback, a strategy succeeds, or an application/interview reveals a pattern, update this file.

## 0. Prompt Analysis & Upgrade (Step 0, every message)
- Before any action, upgrade Sam's raw message with the `prompt-upgrader` skill / `scripts/upgrade_prompt.py` per `templates/prompt_upgrade_framework.md`: resolve terse replies, inject `memory/user_preferences.json` + live pipeline, then set objective, plan, output contract and verify checks.
- Show `🎯 Interpreted as: ...` at the top of the reply (display mode `compact`, changeable in `user_preferences.json`). `/raw` skips the upgrade, `/upgrade` previews it, `show prompt` shows the full spec.
- When a prompt is likely to fail or be denied as phrased (`risk_check`), reword blockers to supported paths (`gcloud` → Drive/Netlify, `localhost` → `.html`/Drive, `git push` → local commit + manual push), narrow over-broad asks (bulk email → draft locally for approval; delete → archive), and pivot integrity/safety/access-control conflicts to the closest honest, compliant action (never disguise policy/CAPTCHA bypasses or fabricate credentials).
- Never change what Sam asked for. State assumptions instead of asking, unless a question is genuinely blocking.
- Misreads get logged (`log-feedback --category user_preference --signal "prompt misread: ..."`) and fixed at the source (preferences file or intent rules).

## 1. Resume & Application Tailoring
- Always follow `/Users/s/job-search/templates/resume_best_practices.md` and `/Users/s/job-search/templates/resume_tailoring_checklist.md`.
- Always ground claims in `profile/master_profile.md` and `profile/star_stories.md` — never fabricate experience, metrics, dates, or certs (`6+ years`, year-only dates, `AZ-900` only; do NOT include `AZ-104`, `RSA`, or `WWCC`).
- Use Google XYZ bullet framing (`Accomplished [X] as measured by [Y] by doing [Z]`), include a one-line employer context statement under each role, avoid AI buzzwords, and optimize the top third of Page 1 for a 6–30s recruiter scan.
- Keep strict single-column ATS-safe formatting (standard headings, contact info in body without icons, A4 selectable-text PDF, 2 pages max; cover letter 1 page / 250–350 words).
- Keep **separate resume tracks** (`cloud-m365`, `it-support-l2-l3`, `telecoms-field`, `logistics-ops`, `casual-allrounder`) — never send a generic or mismatched track resume.
- Mirror the job description's exact terminology for skills Sam genuinely possesses (e.g., Entra ID, Intune, Essential 8, PowerShell 7, ACMA Open Cabler, White Card).

## 2. Channel & Prioritization
- **Prioritize Direct applications & warm/recruiter channels** (4.1% historical screen rate) over LinkedIn/Indeed Easy Apply (0% historical screen rate) and SEEK One-Click (1.6%).
- **Avoid >100-applicant One-Click pools** unless paired with direct outreach to the recruiter or hiring manager.
- **Check salary/clearance knockout questions** before applying to prevent automatic ATS rejections.

## 3. Outreach & Networking
- Keep cold outreach concise (<120 words), specific to the recipient's team/work, and include a clear low-friction ask.

## 4. Interview Preparation & Execution
- After every interview (e.g., Hawkmoon Solutions), run a structured debrief and extract STAR stories into `profile/star_stories.md`.
