# Resume & Cover Letter Best Practices Playbook (Australia, 2026)

> Synthesized from ATS parser testing, Australian recruiter research (SEEK, ApplyVita, The Resume Writers AU, ATS Verification), and Google's XYZ impact framework. **Every custom resume and cover letter generated in this workspace must follow these rules.**

---

## 1. The Two-Reader Rule (ATS + 6–30 Second Human Scan)
Every application passes two gates:
1. **The Parser / ATS** (Workday, PageUp, SAP SuccessFactors, Oracle Taleo, SEEK): extracts plain text top-to-bottom, computes experience length from dates, and scores keyword alignment.
2. **The Human Recruiter** (6–30 second first scan in a 100–200+ applicant pool): checks the **top third of Page 1** for role identity, working rights, domain scale, and measurable outcomes.

---

## 2. ATS-Safe Layout & Formatting Rules (Non-Negotiable)
- **Strict single-column layout:** Never use sidebars, multi-column splits, tables, text boxes, or progress bars — plain-text extraction reads left-to-right across columns and scrambles titles/dates.
- **Contact details in body line 1 (not header/footer):** Place `Name`, `Suburb VIC`, `Phone`, `Email`, `LinkedIn`, and `Work Rights` in the main body top. Never use emojis or icon glyphs (`📞`, `📧`), which extract as boxes or break parsers.
- **Standard section headings only:** Use `Professional Summary`, `Core Skills` (or `Skills`), `Licences & Tickets` (when relevant), `Professional Experience` (or `Work Experience`), `Education & Certifications` (or `Education`). Avoid clever headings (`Career Journey`, `Toolkit`).
- **Safe sans-serif typography:** Arial, Liberation Sans, Calibri, Helvetica, or Segoe UI at **10–11pt body**, **11–13pt headings**, **18pt name**. Plain round bullets only.
- **A4 Paper & Text-Based PDF / DOCX:** Render to A4 (`210 × 297 mm`) using true selectable text (`scripts/render_resume_pdf.py` via headless Chrome `--no-pdf-header-footer`). Provide `.docx` if an application portal specifically requests Word.
- **Zero fluff / protected info:** Never include a photo, date of birth/age, marital status, hobbies (unless directly relevant), or `"References available on request"` filler when tight on space.

---

## 3. Australian Conventions
- **Length:**
  - **Track A (IT / Cloud / Systems / Engineering):** **2 A4 pages** cleanly filled (6+ years experience; never pad to 3 unless senior exec/extensive government pitch).
  - **Track B (Fast-start casual / logistics / field / retail / labour):** **1–2 A4 pages** (front-load tickets, licence, availability, and safety/reliability on Page 1).
- **Language:** Australian English (`organise`, `optimise`, `standardised`, `licences`, `centre`), direct and plain tone — avoid US hyperbole.
- **Work Rights Line:** Always state explicitly near contact info: `Australian Citizen (Full, Unrestricted Work Rights)`.
- **One-Line Employer Context Statement:** Under each role/client, include a brief context line (scale, industry, user count) so unfamiliar Australian employers immediately grasp scope (e.g., *Australia's largest K–12 educational Microsoft 365 tenancy — 660,000+ active users*).
- **Government (APS / State Gov / VicGov) Roles:** Keep the resume focused on career history/impact; put capability pitches or selection criteria in a **separate Statement of Claims / Pitch** document using STAR (60–70% Action, first person `"I"`) within strict word limits:
  - **Victorian Public Service (VPS — `careers.vic.gov.au`):** Align to the VPS Capability Framework + **7 Victorian Public Sector Values** (*Responsiveness, Integrity, Impartiality, Accountability, Respect, Leadership, Human Rights*). Explicitly answer *Personal Qualities* criteria with real STAR examples, not adjectives.
  - **Victorian Councils, Universities, Education & Public Health:** Expect PageUp portals and structured written STAR KSC responses (typically 250–400 words per criterion).
  - **Federal APS (`APSJobs`):** Align to the **Integrated Leadership System (ILS)** five clusters (*Shapes Strategic Thinking, Achieves Results, Cultivates Productive Working Relationships, Exemplifies Personal Drive and Integrity, Communicates with Influence*) in a 1–2 page PageUp Pitch. Never mix APS ILS language into a Victorian VPS application.
- **ACMA Open Cabler Note:** Basic Open Registration covers telephony only since July 2012. Verify active Structured, Optical Fibre, and Coaxial endorsements via TITAB before claiming non-telephony cabling compliance.

---

## 3B. Repeatable 5-Step Keyword & Semantic Placement Method
Unedited master resumes miss ~65% of JD keywords on average. Execute this loop on every Track A application (and streamlined for Track B):
1. **Extract & Classify:** Split the JD into (i) Mandatory Credentials, (ii) Core Operational Nouns, (iii) Action Verbs, (iv) Scope Signals.
2. **Truthfulness Gate:** Cross-check 100% against `profile/master_profile.md` & `profile/star_stories.md`. Drop unheld skills; frame verified near-equivalents honestly.
3. **Top-Third Placement:** Embed the top 5–8 exact-match phrases in the Professional Summary and Hard Skills snapshot.
4. **Contextual Bullet Integration:** Place every prioritized technical keyword inside an action-and-outcome XYZ bullet (never dump isolated keywords).
5. **Acronym & Full-Term Parity:** Include both full term and acronym once naturally (e.g., `Microsoft 365 (M365)`, `Australian Communications and Media Authority (ACMA)`).

---

## 4. Writing High-Impact Content

### A. Professional Summary (3–4 Lines Max)
Structure: `[Exact Target Title + Years of Experience] + [Core Platforms / Domain Scale] + [2–3 JD Priorities] + [Standout Proof Anchor]`.
- Never write `"Seeking a new challenge"` or generic soft-skill adjectives (`hardworking`, `motivated team player`).

### B. Hard Skills Snapshot (Directly Below Summary)
- List **hard skills only** (platforms, tools, protocols, certifications, licences) grouped cleanly by category using pipe (`|`) or middle-dot (`·`) separators.
- Mirror the job ad's exact terminology where truthful (e.g., if the ad says `Microsoft Entra ID` instead of `Azure AD`, use `Microsoft Entra ID`; if it says `ITIL Incident Management`, match it).
- Soft skills belong **inside experience bullets** proven through action, not in a skills list.

### C. Experience Bullets — Google XYZ Formula + Anti-AI Rules
Write each achievement bullet using Google's XYZ structure:
> **Accomplished `[X]` (outcome/result) as measured by `[Y]` (real metric/scale), by doing `[Z]` (technical/operational mechanism).**

Rules for every bullet:
1. **Lead with outcomes, not duties:** Replace `"Managed M365 tickets"` with `"Resolved 40+ concurrent L2/L3 M365 & Entra ID escalations at >90% SLA compliance across a 660,000-user tenancy by building PowerShell diagnostic scripts."`
2. **Real numbers only (Anti-Metric-Mirage):** Use only verified numbers from `master_profile.md` or operational reality. Never invent round percentages (`"improved efficiency by 25%"`) just to look quantitative.
3. **Cut AI buzzwords:** Never use `spearheaded`, `synergised`, `leveraged`, `championed`, `passionate about driving`, `dynamic fast-paced environment`, `results-driven`. Use plain, strong verbs (`Engineered`, `Automated`, `Delivered`, `Reduced`, `Deployed`, `Maintained`, `Resolved`).
4. **Order by relevance to the JD:** Put the 3–4 bullets that answer the posting's top requirements first under the most recent role so the **top third of Page 1** sells the match immediately.
5. **Tense consistency:** Present tense for ongoing duties in `Present` roles; past tense for completed projects and all ended roles. Never mix tenses within one bullet.
6. **Dates consistency:** Use Sam's confirmed year-only format consistently (`2021 – Present`, `2025 – Present`, `2026`, `2020 – 2021`).

---

## 5. Cover Letter Standard (Australia)
- **Length:** Strictly **1 page, 250–350 words** (3–4 short paragraphs + optional 3-bullet proof summary).
- **Structure:**
  1. **Hook:** Exact role + reference number + immediate relevance & AU work rights.
  2. **Fit Bridge (2–3 specific proof points):** Map Sam's real outcomes directly to the role's top problems.
  3. **Employer Hook:** One sentence referencing what the company/agency does (from `research/` dossier).
  4. **Close:** Direct availability & interview invitation.
- Match Sam's voice from `resumes/sample_cover_letter.md`: direct, structured, quantified, plain Australian English.

---

## 6. Sam-Specific Verified Guardrails (Always Enforce)
- **Experience duration:** State `6+ years` (listed history spans `2020 – Present`; never write `8+ years` unless earlier roles are confirmed).
- **Dates:** Year-only (`Capgemini / DoE VIC: 2021 – Present`, `St John of God: 2025 – Present`, `Australia Post: 2026`, `Knosys: 2020 – 2021`).
- **Verified Tickets & Certs:** Full VIC Driver's Licence (Manual & Auto) + Own Vehicle, White Card (`CPCCWHS101`), ACMA Open Cabler Registration, `AZ-900`, `ITIL 4 Foundation`, `CSM`, `ISO 27001 Training`.
- **Do NOT include:** `AZ-104`, `RSA`, `WWCC` (user confirmed not held).
- **Clean output:** Zero `[CONFIRM]` tags and zero `What Changed` meta text inside submission files or PDFs.
