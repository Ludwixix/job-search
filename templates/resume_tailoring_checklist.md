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
3. **Top-Third 30-Second Scan Gate:**
   - Summary (3–4 lines) + Hard Skills snapshot + top 3–4 bullets of the first role directly answer the JD's top 3 requirements.
4. **Google XYZ & Anti-AI Gate:**
   - Bullets follow `[Action Verb] + [Outcome X] + [Real Metric/Scale Y] + [Method/Tool Z]`.
   - One-line employer context statement under each role.
   - Zero AI buzzwords (`spearheaded`, `synergised`, `leveraged`, `championed`, `results-driven`).
   - Mirror exact JD phrasing truthfully (`Microsoft Entra ID` vs `Azure AD`, `ITIL Incident Management`).
5. **ATS & Australian Format Gate:**
   - Strict single-column, standard section headings, contact info in body (no icons/emojis, no tables/sidebars, no photo/DOB, AU work rights stated, Australian spelling).
   - 2 A4 pages max (1–2 pages for Track B fast-start roles); cover letter 1 page (250–350 words).
6. **PDF Render & Verification Gate:**
   - Render via `python3 scripts/render_resume_pdf.py ... --strip-confirm`.
   - Verify page count (`<= 2` resume, `1` cover letter) and zero leaked meta/unverified flags.
7. **Variant Tagging:**
   - Log a clear `resume_variant` tag via `scripts/job_cli.py` so screen rates feed back into `memory/adaptation_rules.md`.
