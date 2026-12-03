# Learning Proposal — Reusable Skill & Rule Updates from 2026 Melbourne Recruitment Research

> **Status:** Proposal for user approval (no files under `~/.gemini/config/` have been modified).  
> **Source:** `/Users/s/job-search-1/data/research.md` (cross-checked against Sam's verified profile guardrails).

---

## 1. Proposed Updates to `~/.gemini/config/skills/job-application-engine/SKILL.md`
1. **5-Step Deterministic Keyword & Semantic Loop:** Extract JD terms into Mandatory Credentials / Core Operational Nouns / Action Verbs / Scope Signals -> verify 100% against `profile/master_profile.md` -> place top 5–8 exact phrases in top third -> integrate inside XYZ bullets -> include acronym + full-term parity once naturally.
2. **Deterministic Anti-AI-Slop Gate:** Run `python3 /Users/s/job-search/scripts/guardrail_check.py --check-slop <draft>` before delivering any tailored resume, cover letter, or KSC (49%–62% of hiring managers reject suspected unpersonalized AI text).
3. **Jurisdiction-Specific Public-Sector KSC Rule:** Explicitly enforce Victorian Public Service (VPS Capability Framework + 7 VPS Values + STAR for Personal Qualities) vs. Federal APS (ILS 5 clusters + PageUp 1–2p Pitch) vs. Victorian Councils/Universities/Health (PageUp STAR KSC). Never mix APS ILS phrasing into VPS applications.
4. **ATS & Format Precision:** Default to `.docx` when legacy portals (Workday, Taleo, agencies) accept Word, or selectable A4 PDF otherwise; always check knockout questions first and audit autofilled ATS fields before submission.
5. **Oct 2026 Track B Work-Refusal Human Gate:** Never auto-submit Track B applications; explicitly prompt Sam to confirm shift roster, Balaclava commute, and pay acceptability (`>= $33.05/hr` casual; `$26.44/hr` FT NMW) before submitting to avoid Services Australia payment suspensions.
6. **ACMA Open Cabler Endorsement Check:** Verify active Structured / Optical Fibre / Coaxial endorsements via TITAB before claiming non-telephony cabling compliance.

## 2. Proposed Updates to `~/.gemini/config/skills/job-search-orchestrator/SKILL.md`
1. **<72-Hour Freshness & Ghost-Job Prioritization:** Rank `<72h` postings above aging ads (52% recruiter early-applicant preference) and deprioritize `>=14d` reposts as probable ghost/evergreen jobs (18%–22% quarterly rate).
2. **Melbourne Labour-Hire 4-Hour Rule:** When queuing any Melbourne agency ad (Synergie, Chandler Macleod, Adecco, Hays, Randstad, Programmed, Robert Half), pair online CRM submission with a human phone follow-up task within **4 business hours**.
3. **Day 3–4 Direct/Agency Follow-Up Cadence:** Trigger follow-ups at Business Day 3–4 for direct/agency applications (Day 7–10 for named contacts; skip no-reply corporate portals).
4. **Scamwatch & ABN Verification Gate + Australian Legal Boundaries:**
   - Block WhatsApp/Telegram-only offers, upfront/crypto/PayID fees, vague remote product-rating tasks, money-mule forwarding, and pre-offer TFN/passport requests; provide 1-click ABN Lookup links.
   - Never log into user accounts autonomously, store platform passwords, bypass CAPTCHAs, or auto-click Submit (SEEK/LinkedIn/Indeed ToS + Criminal Code Act s.477.1).
   - From 10 Dec 2026, inspect employer privacy policies for Privacy Act APP 1.7–1.9 automated decision-making disclosures, and enforce zero unverified AI claims (FWC adverse costs risk).
5. **Workforce Australia PBAS & 14-Day Strategy Audit Loop:** Incorporate `python3 scripts/job_cli.py pbas-report` (monthly mutual-obligation log) and `python3 scripts/job_cli.py audit-14d` (bi-weekly channel/conversion reallocation) into periodic pipeline reviews.
6. **Public Profile Track Separation:** Keep Track B warehousing/casual roles strictly off LinkedIn and the public SEEK profile (anchor both to Track A).

## 3. Proposed Updates to `~/.gemini/config/skills/interview-prep-and-debrief/SKILL.md`
1. **Automated 1-Page Pre-Interview & AI-Assessment Brief:** On `Interview Booked` or `AI_Assessment` (`Sapia.ai`, `PageUp` video, `Expr3ss!`), generate a 1-page brief with 3 STAR stories, technical/safety drills, high-risk verbal scripts (Track A cloud+field stack, Track B hands-on/overqualification framing, salary flexibility), ABN check, and Fair Work Award floor verification (`$26.44/hr` FT / `$33.05/hr` casual; reject PAYG-rate ABN contracting without super/leave/tool margin).
2. **24-Hour Post-Interview Thank-You Note:** Draft a concise (<120 words) thank-you note referencing one specific operational topic discussed in the interview.

---

### Approval Options
- **Approve all:** Apply sections 1–3 to the three global skills in `~/.gemini/config/skills/`.
- **Approve selectively:** Specify which sections/items to promote globally (all repo-local improvements in `/Users/s/job-search` are already live).
- **Decline global edits:** Keep these rules scoped strictly to `/Users/s/job-search/memory/adaptation_rules.md` and `/Users/s/job-search/templates/`.
