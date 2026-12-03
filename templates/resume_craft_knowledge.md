# Resume & Cover Letter Craft — Distilled Knowledge Base

> **Source:** Synthesised from the four reference documents added to `data/` on 2026-12-03:
> `Resume Optimization For AI Systems.docx`, `Resume Expert Persona Creation_.docx`,
> `AI Enhanced Job Dashboard.docx`, `Hyper-Complex Alien God-Tier Programmer Agent Prompt.docx`.
> This file is the durable, machine-usable distillation. Every resume/cover-letter
> generator and every manual rewrite in this workspace must conform to it.
> `templates/resume_best_practices.md` remains the operational playbook; this file
> supplies the evidence base and the non-negotiable rules extracted from the guides.

---

## 1. The Two-Reader Model (unchanged, now evidence-backed)

- **ATS parser** extracts linear text into JSON/XML fields (employments, educations, answers). A poor parse does not "reject" — it makes the candidate **invisible** in recruiter Boolean/semantic searches.
- **92% of recruiters** confirm their ATS does **not** auto-reject on formatting. Silent rejections come from **knockout questions** (work rights, licence, availability, certs) and **missing keywords**, not aesthetics.
- **Human triage = 7.4 seconds**, F-shaped scan, ~80% of attention in the **top 25% (upper-left quadrant)**. Five fixation zones in order: Name/Contact (2.1s) → Current Title & Company (1.8s) → Dates (1.3s) → Keyword Summary (0.9s) → Education/Creds (0.7s).
- Only after passing triage does the recruiter do a 45–90s read, then a side-by-side JD comparison.

## 2. Format & Parsing Integrity (non-negotiable)

| Format                      | Section ID | Reading order |
| --------------------------- | ---------: | ------------: |
| Single-column `.docx`       |        98% |           97% |
| Plain `.txt`                |        92% |           95% |
| Text-based PDF              |        81% |           62% |
| Graphical PDF (Canva/Figma) |        54% |           41% |

- **Default `.docx`** for Workday / Taleo / PageUp / JobAdder / Bullhorn / Greenhouse; selectable A4 PDF otherwise; always produce a `.txt` linear stress test.
- **Strict single column.** No tables, text boxes, sidebars, columns, progress bars, icons, photos, DOB, marital status, street address.
- **Contact in body line 1**, never header/footer (parsers drop headers/footers).
- **Standard headings only:** `Professional Summary`, `Skills`/`Key Skills`, `Professional Experience`/`Work Experience`, `Education & Certifications`. Creative headings ("My Career Journey", "Where I've Made an Impact") cannot map to the schema.
- **Umbrella method** for multi-role employers: company + total dates once, titles beneath via font hierarchy.
- **Safe fonts:** Arial, Calibri, Helvetica, Georgia, Times New Roman, 10–12pt body. ASCII only — `résumé` parses as `r?sum?`.

## 3. Keyword & Semantic Retrieval

- Candidates miss **~52% of JD keywords** on average. Extract the JD into (i) Mandatory Credentials, (ii) Core Operational Nouns, (iii) Action Verbs, (iv) Scope Signals.
- **Truthfulness gate first** — drop anything not in `profile/master_profile.md` / `fact_inventory.json`; frame verified near-equivalents honestly.
- **Top-third placement:** top 5–8 exact-match phrases in the Summary + Skills snapshot + first 3–4 bullets of the most recent role.
- **Contextual integration:** every keyword lives inside an action-and-outcome bullet, never a bare list.
- **Acronym + full-term parity once** (`Microsoft 365 (M365)`, `Australian Communications and Media Authority (ACMA)`).
- **AU English + localisation:** `organisation`, `analyse`, `optimise`, `licences`, `centre`.
- Modern ATS use **SBERT cosine similarity** (semantic), not just Boolean — mirror the JD's _meaning_, not only its strings.

## 4. Achievement Language (STAR + Quantification)

- Every bullet = **Action verb + quantified Result**, front-loaded in the **first 3–5 words** (the eye rarely passes the left margin on the vertical scan).
- **STAR/CAR:** Situation+Task compressed into a clause; weight the **Action** and **Result**.
- **Quantify in four currencies:** Money, Time, Scale/Volume, Percentage. Use only **verified** numbers (Anti-Metric-Mirage). If a number is unknown, quantify what IS known (users, sites, tickets, endpoints) or state the outcome qualitatively.
- **Banned:** `Responsible for`, `Duties included`, `Assisted with`, `Helped with`, `Worked on`, `Tasked with`; buzzwords `spearheaded`, `leveraged`, `synergised`, `championed`, `passionate about driving`, `dynamic self-starter`, `results-driven`, `hit the ground running`.
- **Tense:** present for `Present` roles, past for ended roles; never mix within a bullet.
- **Dates:** year-only, consistent (`2021 – Present`, `2025 – Present`, `2026`, `2020 – 2021`).

## 5. Format Selection (diagnostic, before writing)

- **Reverse-chronological** — default for steady, linear careers (Sam's Track A/B).
- **Functional/skills-first** — only for significant gaps or no experience; recruiters view it with suspicion and ATS parse it poorly. **Avoid.**
- **Combination/hybrid** — for career pivots: strong Summary + Skills snapshot, then concise reverse-chronological history. Use for Track B pivots (tech → logistics/field) where transferable skills must lead.

## 6. Length

- **Track A (IT/Cloud/Systems):** 2 A4 pages max, cleanly filled.
- **Track B (casual/logistics/field/retail):** 1–2 pages, front-load tickets, licence, availability, WHS on page 1.
- One page is the norm for <10–15 years experience; never pad to 3.

## 7. Cover Letter Standard

- **1 page, 250–350 words**, 3–4 short paragraphs.
- **4-part architecture:** (1) Hook on the employer's operational reality / the role's core problem — never "I am writing to"; (2) Proof story 1 (quantified, maps to the biggest requirement); (3) Proof story 2 + one calm sentence on any gap; (4) Close — availability, work rights, licence.
- **Argue fit; the resume proves it.** Do not restate the resume bullet-for-bullet.
- **Banned openers/closers:** "I am writing to", "I am excited", "I am confident in my ability", "I am particularly drawn to", "I look forward to", "Thank you for considering", "I would welcome the opportunity", "as advertised".
- **No structural labels** ("Paragraph 1", "Hook:") may reach the recruiter.

## 8. Adversarial & Integrity Rules

- **Never** use prompt injection, hidden/white text, micro-fonts, or keyword stuffing — saturation collapses any gain and triggers fraud/rejection flags.
- **Never** fabricate metrics, dates, employers, certs or qualifications. Unverified percentages are rejected by the generator's validator.

## 9. Australian Public-Sector Frameworks

- **VPS (careers.vic.gov.au):** VPS Capability Framework + 7 VPS Values (Responsiveness, Integrity, Impartiality, Accountability, Respect, Leadership, Human Rights); STAR for Personal Qualities.
- **Federal APS:** ILS 5 clusters (Shapes Strategic Thinking, Achieves Results, Cultivates Productive Working Relationships, Exemplifies Personal Drive and Integrity, Communicates with Influence) in a 1–2 page PageUp Pitch. Never mix APS ILS into a VPS application.
- **Councils / Unis / Health:** PageUp + STAR KSC (250–400 words per criterion).

## 10. Sam-Specific Verified Guardrails (always enforce)

- **Experience:** `8+ years` IT + 2 years field.
- **Dates:** year-only — Empired/Capgemini DoE VIC `2021 – 2026`; St John of God `2025 – 2026`; Australia Post `2026`; Knosys `2020 – 2021`; Engage Squared `2018 – 2020`; NBN HFC `2016 – 2017`; PolaAir HVAC `2016 – 2018`.
- **Certs held:** AZ-900, AZ-104, ITIL 4 Foundation, CSM, ISO 27001 Compliance Training.
- **Licences held:** Full VIC Driver's Licence (Manual & Auto) + own vehicle, White Card (CPCCWHS101), ACMA Open Cabler Registration.
- **NOT held — never include:** RSA, WWCC, Working with Children, MS-102, MD-102, SC-300, CompTIA, Cisco CCNA.
- **Links:** LinkedIn `linkedin.com/in/sam-ludwig`, GitHub `github.com/Ludwixix`.
- **Verified metrics only:** 660,000+ users, 1,000+ site collections, 99.9% uptime, 95% SLA resolution (Knosys), >90% SLA (40+ escalations), 87% faster cloud data compilation, 25% faster deployment cycles, 20% less manual patching, 15% fewer recurring incidents, 100+ clinical endpoints migrated, 5+ intranets, 20% M365 adoption uplift, 200+ high-risk site collections audited, 30+ runbooks, 100+ hours/month saved, 20% walk-up queue deflection, 35% faster deployments.
- **Gap:** May 2026 – Present → "Career Transition & Technical Consolidation" (Track A) / "Availability & Transition Period" (Track B). Never conceal, never invent work in it.
- **Zero** `[CONFIRM]` tags or meta/"What Changed" text in anything Sam will send.

## 11. Pre-Submission Hard Gate

1. Parseable PDF/DOCX/TXT; clean filename `Sam_Ludwig_Resume_<Company>_<Role>.pdf`.
2. `python3 scripts/guardrail_check.py --audit-resume <file>` → **PASS**.
3. PDF page count: resume ≤ 2, cover letter = 1.
4. Facts match between CV and cover letter; zero process/meta language; verified direct apply URL.
