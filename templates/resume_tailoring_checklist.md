# Resume & Cover Letter Tailoring Checklist

Run this gate before delivering any tailored resume or cover letter:

1. **Read Context & Playbook First:**
   - `/Users/s/job-search/profile/master_profile.md`
   - `/Users/s/job-search/templates/resume_best_practices.md`
   - `/Users/s/job-search/memory/adaptation_rules.md`
   - Role dossier in `/Users/s/job-search/research/` (if present).
2. **Truthfulness & Sam Guardrails Gate:**
   - Every role, tool, metric, cert, and licence traces directly to `master_profile.md` or `star_stories.md`.
   - Year-only dates (`2021 – Present`, `2025 – Present`, `2026`, `2020 – 2021`), `6+ years` experience, `AZ-900` only (NO `AZ-104`, `RSA`, or `WWCC`).
   - Zero `[CONFIRM]` tags or meta notes inside submission documents.
3. **Top-Third 30-Second Scan & 5-Step Keyword Gate:**
   - Extract JD terms into (i) Mandatory Credentials, (ii) Core Operational Nouns, (iii) Action Verbs, (iv) Scope Signals; verify 100% against `master_profile.md`.
   - Embed top 5–8 exact-match phrases in Summary (3–4 lines) + Hard Skills snapshot + top 3–4 bullets of the first role, using acronym + full-term parity once naturally (`Microsoft 365 (M365)`, `Australian Communications and Media Authority (ACMA)`).
4. **Google XYZ, 7.4s F-Pattern & Deterministic Audit Gate:**
   - Run Strategic Gap Analysis first: `python3 scripts/job_cli.py match-resume --jd <jd_file> --resume <draft.md> --ats <platform> --track <A|B>` (5-dimension weighted rubric: 40% semantic, 25% title, 15% recency, 15% impact, 5% credentials + knockout check).
   - Front-load `[Action Verb] + [Outcome X] + [Real Metric/Scale Y] + [Method/Tool Z]` in the first 3–5 words of every bullet; zero passive openers (`Responsible for`, `Assisted with`).
   - One-line employer context statement under each role; use Umbrella Method for multi-engagement employers.
   - Run `python3 scripts/guardrail_check.py --audit-resume <draft.md>` — enforces Sam's verified guardrails, zero prompt-injection/hidden-text, zero AI slop, standard ATS section headings, top-25% triage checks (contact, AU work rights, zero emojis), quantification ratio, and Australian English spelling.
   - Mirror exact JD phrasing truthfully (`Microsoft Entra ID` vs `Azure AD`, `ITIL Incident Management`).
5. **ATS, Jurisdiction & Australian Format Gate:**
   - Strict single-column, standard section headings, contact info in body (no icons/emojis, no tables/sidebars, no photo/DOB/street address, AU work rights stated, Australian spelling).
   - Default single-column `.docx` (98% parse accuracy) for Workday/Taleo/PageUp/JobAdder/Bullhorn/Greenhouse portals when Word is accepted; selectable A4 PDF via `render_resume_pdf.py` otherwise (2 pages max Track A, 1–2 pages Track B; cover letter 1 page / 200–320 words).
   - Public-sector check: VIC State = VPS Capability Framework + 7 VPS Values + STAR for Personal Qualities; Federal APS = ILS 5 clusters + PageUp Pitch; Councils/Unis = STAR KSC.
   - Track B check (Oct 2026 Services Australia rule): strip senior engineering jargon AND confirm shift/commute/pay acceptability before submitting.
6. **Multi-Format Render & Verification Gate:**
   - Render via `python3 scripts/render_resume_pdf.py <draft.md> <out.pdf> --docx <out.docx> --txt <out.txt> --strip-confirm`.
   - Inspect `.txt` linear stress test, verify PDF page count (`<= 2` resume, `1` cover letter), and confirm zero leaked meta/unverified flags.
7. **Variant Tagging:**
   - Log a clear `resume_variant` tag via `scripts/job_cli.py` so screen rates feed back into `memory/adaptation_rules.md`.
