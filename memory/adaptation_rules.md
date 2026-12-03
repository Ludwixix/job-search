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
- Always ground claims in `profile/master_profile.md` (synced from the Google Doc master resume) and `profile/fact_inventory.json` — never fabricate experience, metrics, dates, or certs (`8+ years`, year-only dates, AZ-900 + AZ-104; do NOT include `RSA`, `WWCC`, `MS-102`, `MD-102`, `SC-300`, `CompTIA`, `CCNA`).
- Use Google XYZ bullet framing (`Accomplished [X] as measured by [Y] by doing [Z]`), include a one-line employer context statement under each role, avoid AI buzzwords, and optimize the top third of Page 1 for a 6–30s recruiter scan.
- Run deterministic **ATS & Anti-AI-Slop** verification (`python3 scripts/guardrail_check.py --audit-resume <file>`) and **Strategic Gap Analysis** (`python3 scripts/job_cli.py match-resume --jd <jd> --resume <file>`) on every drafted resume, cover letter, or KSC — checks Sam guardrails, zero prompt-injection/hidden-text, zero AI slop, standard headings, 7.4s top-quarter triage, front-loaded quantification, and Australian English.
- Keep strict single-column ATS-safe formatting (standard headings, Umbrella Method for multi-role employers, contact info in body without icons, zero tables/text-boxes/headers/footers). Export single-column `.docx` (`render_resume_pdf.py --docx`, ~98% ATS parse accuracy) for Workday/Taleo/PageUp/JobAdder/Bullhorn/Greenhouse portals and selectable A4 PDF otherwise, plus `--txt` plain-text linear stress test (2 pages max; cover letter 1 page / 200–320 words).
- For Professor Alistair Finch 4-phase interactive resume architecture, use `/Users/s/job-search/templates/resume_architect_prompt.md`.
- Keep **strictly separated resume tracks** (`cloud-m365`, `it-support-l2-l3`, `telecoms-field`, `logistics-ops`, `casual-allrounder`) — never send a generic or mismatched track resume, and **keep Track B warehousing/casual roles off LinkedIn and the public SEEK profile** (anchor both public profiles to Track A).
- Mirror the job description's exact terminology + acronym/full-term parity for skills Sam genuinely possesses (e.g., `Microsoft Entra ID`, `Microsoft 365 (M365)`, `Intune`, `Essential 8`, `PowerShell 7`, `ACMA Open Cabler`, `White Card`). Confirm ACMA Open Cabler endorsements (Structured, Optical Fibre, Coaxial) via TITAB before claiming non-telephony cabling.
- Match **public-sector jurisdiction frameworks** strictly: Victorian Public Service (VPS Capability Framework + 7 VPS Values + STAR for Personal Qualities) vs. Federal APS (ILS 5 clusters + 1–2 page PageUp Pitch) vs. Victorian Councils/Unis/Health (STAR KSC).

## 2. Channel, Freshness & Compliance Prioritization
- **Prioritize Direct applications & warm/recruiter channels** (4.1% historical screen rate) over LinkedIn/Indeed Easy Apply (0% historical screen rate) and SEEK One-Click (1.6%).
- **<72-Hour Freshness Rule:** Prioritize job postings under 48–72 hours old (52% of recruiters give early applicants more attention) and deprioritize >14-day reposts as probable ghost/evergreen jobs (18%–22% quarterly rate).
- **Melbourne Labour-Hire 4-Hour Rule:** 80% of Australian agency placements are temporary. When applying to a Melbourne agency ad (Synergie, Chandler Macleod, Adecco, Hays, Randstad, Programmed, Robert Half), apply online so the profile enters JobAdder/Bullhorn CRM, then **phone the local Melbourne desk within 4 business hours**.
- **Avoid >100-applicant One-Click pools** unless paired with direct outreach to the recruiter or hiring manager.
- **ATS Reality Check:** Systems rarely auto-reject on secret scores; silent rejections come from mandatory **knockout questions** (work rights, licence, active tickets, availability), layout parsing corruption, and missing JD keywords. Audit autofilled fields on Workday/Taleo before submitting.
- **Oct 2026 Services Australia Work-Refusal Gate (Track B):** Never auto-submit Track B applications; Sam must explicitly confirm shift roster, Balaclava commute, and pay acceptability (`>= $33.05/hr` casual; Fair Work FT NMW `$26.44/hr`) beforehand to prevent payment suspension.
- **Scamwatch & ABN Verification Gate:** Reject any ad with WhatsApp/Telegram-only hiring, upfront/crypto/PayID fees, vague remote product-rating/task scams, money-mule forwarding, or pre-offer TFN/passport requests. Verify unfamiliar employers via ABN Lookup.
- **Australian Legal & Automation Boundaries (Late 2026):** Never bypass CAPTCHAs, store platform passwords, or auto-click Submit (violates SEEK/LinkedIn/Indeed ToS and Criminal Code Act s.477.1). From 10 Dec 2026, inspect employer privacy policies for APP 1.7–1.9 automated decision-making disclosures. Never submit unverified AI claims (FWC adverse costs risk).

## 3. Outreach, Follow-Up & PBAS Cadence
- Keep cold outreach concise (<120 words), specific to the recipient's team/work, and include a clear low-friction ask.
- **Follow-Up Cadence:** Follow up at **Business Day 3–4** on direct emails and agency desks (call or short email) and **Day 7–10** if a named contact exists; skip follow-ups on no-reply corporate portals.
- **Workforce Australia PBAS & 14-Day Strategy Audit:** Track monthly PBAS compliance via `python3 scripts/job_cli.py pbas-report` (max 100 pts + min 4 searches/mo; 5 pts/app, 25 pts/interview; up to 50% bankable excess) and run `python3 scripts/job_cli.py audit-14d` every 14 days to reallocate effort by channel and screen rate.

## 4. Interview Preparation & Execution
- Upon `Interview Booked` / `AI_Assessment` (Sapia.ai, PageUp video, Expr3ss!), generate a 1-page prep brief (3 STAR stories + technical/safety drills + ABN check + Fair Work Award floor check).
- After every interview (e.g., Hawkmoon Solutions), run a structured debrief and extract STAR stories into `profile/star_stories.md`.
