# Resume & Cover Letter Best Practices Playbook (Australia, 2026)

> Synthesized from ATS parser testing, Australian recruiter research (SEEK, ApplyVita, The Resume Writers AU, ATS Verification), and Google's XYZ impact framework. **Every custom resume and cover letter generated in this workspace must follow these rules. For the evidence base and the distilled, non-negotiable rules extracted from the four reference guides in `data/`, see `templates/resume_craft_knowledge.md` — it is the authoritative companion to this playbook.**

---

## 1. The Two-Reader Rule (ATS + 7.4-Second Human F-Pattern Triage)
Every application passes two gates:
1. **The Parser / ATS** (Workday, PageUp, Greenhouse, JobAdder, LiveHire, Taleo, SEEK): extracts plain text top-to-bottom into structured JSON/XML fields and ranks candidates via Boolean + semantic vector matching (SBERT / cosine similarity). *Note: 92% of recruiters confirm ATS platforms do not auto-reject on formatting; silent rejections come from binary **knockout questions**, text-layer scrambling, or missing JD keywords.*
2. **The Human Recruiter (7.4-Second Initial Triage):** Eye-tracking studies show ~80% of attention hits the **top 25% (upper-left quadrant)** in an **F-shaped scan** across five fixation zones:

| Cognitive Fixation Zone | Avg. Time | Recruiter Assessment Purpose |
|---|---:|---|
| Name & Contact Info | 2.1s | Orientation, Balaclava/Melbourne location & AU work rights |
| Current Job Title & Company | 1.8s | Immediate role relevance & brand trust (mirror target title truthfully) |
| Dates of Employment | 1.3s | Tenure, progression, gap check (consistent year-only format) |
| Keyword-Dense Summary | 0.9s | Contextual bridge between verified background & target JD |
| Education / Credentials | 0.7s | Mandatory cert/ticket verification |

- **Front-load every bullet:** Put the strong action verb and quantified metric in the **first 3–5 words** so the left-margin vertical scan catches impact immediately. Only after passing the 7.4s triage does the recruiter do a 45–90s detailed read.

---

## 2. ATS-Safe Layout, File Format Efficacy & Formatting Rules (Non-Negotiable)
- **File Format Parsing Accuracy (2026 Benchmarks):**
  - **Single-Column `.docx`:** **98%** section ID / **97%** reading order — **default for Workday, Taleo, PageUp, JobAdder, Bullhorn, Greenhouse** whenever Word is accepted.
  - **Plain Text (`.txt`):** **92%** / **95%** — use as an ATS linear-reading stress test.
  - **Text-Based A4 PDF:** **81%** / **62%** — strong default when PDF is requested or portal is unknown (render via `scripts/render_resume_pdf.py --docx <out.docx> --txt <out.txt>`).
  - **Graphical PDF (Canva / Figma / Illustrator):** **54%** / **41%** — **strictly forbidden** (causes vector-path blank text and horizontal text-layer scrambling).
- **Strict single-column layout:** Never use sidebars, multi-column splits, tables, text boxes, or progress bars — plain-text extraction reads left-to-right across columns and scrambles titles/dates.
- **Umbrella Method for multi-role tenure:** When listing multiple engagements or consecutive roles at one employer (e.g., Capgemini / DoE VIC), list the overarching employer + total dates once, then individual titles/engagements beneath using heading/font hierarchy (never tables).
- **Contact details in body line 1 (not header/footer):** Place `Name`, `Balaclava VIC 3183`, `Phone`, `Email`, `LinkedIn` (Digital Hub link), and `Work Rights` in the main body top. Never use emojis or icon glyphs (`📞`, `📧`), which extract as boxes or break parsers.
- **Standard section headings only:** Use `Professional Summary`, `Core Skills` (or `Skills`), `Licences & Tickets` (when relevant), `Professional Experience` (or `Work Experience`), `Education & Certifications` (or `Education`). Avoid clever headings (`Career Journey`, `Where I've Made an Impact`).
- **Safe sans-serif typography:** Arial, Liberation Sans, Calibri, Helvetica, or Segoe UI at **10–11pt body**, **11–13pt headings**, **18pt name**. Plain round bullets only; standard ASCII characters (avoid accents like `résumé` that parse as `r?sum?`).
- **Zero fluff / protected info / zero prompt injection:** Never include a photo, DOB, marital status, hidden white text, micro-fonts, or adversarial LLM prompt injections (saturation collapses any rank gain and triggers enterprise fraud/rejection flags).

---

## 3. Australian Conventions
- **Length:**
  - **Track A (IT / Cloud / Systems / Engineering):** **2 A4 pages** cleanly filled (8+ years experience; never pad to 3 unless senior exec/extensive government pitch).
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
3. **Cut AI buzzwords & passive duties:** Never use `spearheaded`, `synergised`, `leveraged`, `championed`, `passionate about driving`, `dynamic fast-paced environment`, `results-driven`, or passive openers (`Responsible for`, `Duties included`, `Assisted with`). Use plain, high-impact **Non-Slop Action Verbs**:
   - *Technical & Delivery:* `Engineered`, `Architected`, `Automated`, `Deployed`, `Configured`, `Migrated`, `Integrated`, `Built`, `Upgraded`
   - *Diagnostics & Reliability:* `Diagnosed`, `Resolved`, `Audited`, `Investigated`, `Remediated`, `Reconciled`, `Stabilised`, `Verified`
   - *Efficiency & Operations:* `Streamlined`, `Standardised`, `Consolidated`, `Reduced`, `Delivered`, `Coordinated`, `Maintained`, `Tracked`
4. **Order by relevance to the JD:** Put the 3–4 bullets that answer the posting's top requirements first under the most recent role so the **top third of Page 1** sells the match immediately.
5. **Tense consistency:** Present tense for ongoing duties in `Present` roles; past tense for completed projects and all ended roles. Never mix tenses within one bullet.
6. **Dates consistency:** Use Sam's confirmed year-only format consistently (`2021 – Present`, `2025 – Present`, `2026`, `2020 – 2021`).
7. **Conversational AI Screening (Sapia.ai / Workday Conversational ATS):** High-volume/frontline employers increasingly replace initial resume triage with untimed, text-based blind chat interviews. Answer with concrete, concise STAR examples (120–180 words per answer), real metrics, and plain Australian English — no AI buzzwords.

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
- **Experience duration:** State `8+ years` (IT) + 2 years field.
- **Dates:** Year-only (`Empired/Capgemini DoE VIC: 2021 – 2026`, `St John of God: 2025 – 2026`, `Australia Post: 2026`, `Knosys: 2020 – 2021`, `Engage Squared: 2018 – 2020`, `NBN HFC: 2016 – 2017`, `PolaAir HVAC: 2016 – 2018`).
- **Verified Tickets & Certs:** Full VIC Driver's Licence (Manual & Auto) + Own Vehicle, White Card (`CPCCWHS101`), ACMA Open Cabler Registration, `AZ-900`, `AZ-104`, `ITIL 4 Foundation`, `CSM`, `ISO 27001 Training`.
- **Do NOT include:** `RSA`, `WWCC`, `MS-102`, `MD-102`, `SC-300`, `CompTIA`, `CCNA` (not held).
- **Links:** LinkedIn `linkedin.com/in/sam-ludwig`, GitHub `github.com/Ludwixix`.
- **Clean output:** Zero `[CONFIRM]` tags and zero `What Changed` meta text inside submission files or PDFs.

## Application Craft Playbook (from `resumeCV.md`)
- **Zero Process Leakage:** Never write `"tailored for this role"`, `"customised for this position"`, `"role match"`, `"ATS-friendly"`, or `"highly motivated"` inside any submitted CV or cover letter (enforced deterministically by `guardrail_check.py --check-slop` & `bespoke_docs.py`).
- **Strategic Pillar Skill Grouping (Track A):** Group core skills into clear architectural pillars (e.g., *Modern Workplace & Identity*, *Endpoint Management*, *Automation & Scripting*, *Security & Governance*).
- **4-Part Cover Letter Architecture (250–400 words, 1 A4 page):**
  1. *Sharp opening:* State the role and immediately connect Sam's top 2–3 verified skills to the employer's stated pain point.
  2. *Proof story 1:* Compact STAR/XYZ achievement with real scope/impact (not a CV repeat).
  3. *Proof story 2 + working-style fit:* Connect technical competence + reliability under pressure to the employer's outcome.
  4. *Clean close:* Confident, concise sign-off (`Kind regards, Sam Ludwig`).
- **Pre-Submission Hard Gate:** Verify parseable PDF/DOCX, clean filename (`Sam_Ludwig_Resume_<Company>_<Role>.pdf`), matching facts between CV and cover letter, zero process/meta language, and verified direct application URL.
