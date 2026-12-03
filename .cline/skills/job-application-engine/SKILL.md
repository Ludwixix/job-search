---
name: job-application-engine
description: "End-to-end workflow for evaluating opportunities, researching companies, tailoring resumes and cover letters, and drafting outreach while tracking variants for conversion learning. Triggers on: apply for this job, tailor my resume, write a cover letter, draft outreach, is this role a fit."
---
# Job Application Engine

## Step 0
Load `prompt-upgrader` first: target company/role resolved, guardrails
injected, output contract set. Pass the **upgraded spec**, not the raw message.

## Workflow
1. **Research & fit gate (`role-scout`)**
   - Analyse the JD against `/Users/s/job-search/profile/master_profile.md`.
   - Save a dossier to `/Users/s/job-search/research/<company-slug>_<role-slug>.md`
     with a 0–100 fit score and 2–3 outreach hooks.
   - Low fit or a dealbreaker → flag before investing tailoring effort.
2. **Tailoring & ready-to-submit PDF (`application-tailor`)**
   - Read `templates/resume_best_practices.md`,
     `templates/resume_tailoring_checklist.md`, `memory/adaptation_rules.md`.
   - Strict ATS layout (single column, standard headings, contact in body, no
     icons), Australian conventions (2 A4 pages max, AU spelling, working
     rights, employer context lines), Google XYZ bullets with real
     non-fabricated metrics, zero AI buzzwords.
   - Facts: `6+ years`, year-only dates (`2021 – Present`, `2025 – Present`,
     `2026`, `2020 – 2021`), `AZ-900` only — **never** `AZ-104`, `RSA`,
     `WWCC`. Zero `[CONFIRM]` or meta text.
   - Save resume, 1-page cover letter (250–350 words) and outreach message
     (`templates/outreach_templates.md`) under
     `/Users/s/job-search/resumes/<company-slug>_<role-slug>/`.
   - Render A4 PDFs with
     `python3 /Users/s/job-search/scripts/render_resume_pdf.py ... --strip-confirm`
     into `/Users/s/job-search/resumes/ready_pdfs/`; verify <= 2 pages (resume)
     / 1 page (cover letter).
   - Tag a `--resume-variant` (e.g. `v2-cloud-m365`, `v2-it-support`).
3. **Least-resistance delivery** — direct apply link, exact PDF path, and
   copy-pasteable cover letter/outreach so Sam submits with minimal editing.
4. **Pipeline logging**
   ```bash
   python3 /Users/s/job-search/scripts/job_cli.py add ...
   ```

## Verify
- `python3 scripts/guardrail_check.py` → OK
- PDF page counts within limits; no `[CONFIRM]`, no `AZ-104`/`RSA`/`WWCC`.
- **Recruiter gate:** bespoke docs must pass
  `python3 scripts/recruiter_agent.py --listing <id>` (verdict `approved`,
  score >= 70, zero blockers) before being treated as submission-ready.
  Rejected docs are parked as `pending_approval` with blockers recorded;
  address the blockers or regenerate — never submit a rejected draft.
- **Text quality:** generated docs must contain zero US spellings
  (`scripts/text_quality.py find_us_spellings` — enforced automatically in
  `bespoke_docs.validate()`). Use `localize_australian()` for a soft-fix pass
  and `audit_bullet()` to confirm every bullet carries a quantified metric,
  front-loaded in the first ~6 words.
