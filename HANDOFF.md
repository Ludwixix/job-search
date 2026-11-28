# Job Search Migration & Session Handoff — Sam Ludwig

Generated: 2026-11-28 · Home base: **Balaclava VIC 3183**

## 1. Current Pipeline & Immediate Actions
- **Active applications:** 14 (`applied: 11`, `screen: 2`, `technical: 1`) + 300 archived in `data/archive.jsonl` (never deleted; used for conversion stats).
- **Live queue (`data/listings.json`):** 32 verified listings (29 within ~15 km of Balaclava; 17 Track A tech, 15 Track B non-hospo immediate income).
- **Ready PDFs (`resumes/ready_pdfs/`):** 13 A4 ATS PDFs (2p resumes, 1p cover letters), verified 0 `[CONFIRM]` tags.
- **Priority leads right now:**
  1. **Hawkmoon Solutions** (Telecommunications Technician — technical interview done 25 Nov): send thank-you + certifications/references to Laura (`laura@hawkmoonsolutions.com`), then run interview debrief (`interview-prep-and-debrief`).
  2. **Staff Australia** (Storeperson, Port Melbourne, \$38.80/hr — screen): complete the Toby AI screening chat from the 28 Nov invite email (fastest immediate income).
  3. **The Save Group Pty Ltd** (IT Support L1/L2 — screen): reschedule missed phone screen with Saihita via the HubSpot link in email.
  4. **Follow-ups due:** Telecommunications HFC Network Technician (Indeed), Australia Post Careers.

## 2. Standing Guardrails (`memory/user_preferences.json`)
- **Facts only:** `6+ years` experience, year-only dates (`Capgemini/DoE VIC: 2021 – Present`, `St John of God: 2025 – Present`, `Australia Post: 2026`, `Knosys: 2020 – 2021`).
- **Certs/licences held:** `AZ-900`, `ITIL 4 Foundation`, `CSM`, `ISO 27001`, Full VIC Driver's Licence (Manual & Auto) + own vehicle, White Card (`CPCCWHS101`), ACMA Open Cabler Registration.
- **NOT held (never include):** `AZ-104`, `RSA`, `WWCC`.
- **Filters:** No hospitality/RSA roles; closer to Balaclava is better (<=15 km priority); Fair Work casual floor `\$33.05/hr`; direct portals prioritized over one-click apply.
- **Resume rules:** `templates/resume_best_practices.md` + `templates/resume_tailoring_checklist.md`.

## 3. Systems Included
- **Step 0 Prompt Upgrader:** `scripts/upgrade_prompt.py` + `templates/prompt_upgrade_framework.md` + `prompt-upgrader` skill + `~/.gemini/GEMINI.md` (`risk_check()` reroutes blockers and narrows over-broad asks while preserving integrity/safety).
- **Command Center:** `app/command_center.html` (rebuilt via `python3 scripts/build_dashboard.py`, with inline PDF viewer modal + fixed `document.body` downloads) and encrypted copy `app/protected/index.html` (passphrase in `data/.jcc_passphrase`).
- **Google Drive Command Center ID:** `1HtY-JPdHRywqv4eHEXHdxtOZTxn0njI7` (refreshed daily at 7:00 AM AEDT by `scripts/daily_refresh_gas.gs`).
- **Gemini Web Instructions:** `templates/gemini_custom_instructions.md` (copy-pasteable Standard & Compact versions for Gemini Instructions / Gems).

## 4. First Message to Send on Your MacBook
Open the `~/job-search` folder in Antigravity on your MacBook and send:
> *"Read `HANDOFF.md` and `AGENTS.md`, load `prompt-upgrader` and `job-search-orchestrator`, and continue my job search from here."*

*(If you want live Gmail / Google Drive sync on your MacBook too, connect the Gmail & Google Drive plugins in Antigravity on your MacBook.)*
