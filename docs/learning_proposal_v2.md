# Learning Proposal v2 — Reusable Global Skill & Rule Updates from 4 New Research Documents

> **Status:** Proposal for user approval (ZERO files under `~/.gemini/config/` have been modified).  
> **Sources:**
> 1. `/Users/s/job-search-1/data/Resume Optimization For AI Systems.docx`
> 2. `/Users/s/job-search-1/data/AI Enhanced Job Dashboard.docx`
> 3. `/Users/s/job-search-1/data/Resume Expert Persona Creation_.docx`
> 4. `/Users/s/job-search-1/data/Hyper-Complex Alien God-Tier Programmer Agent Prompt.docx`

All repo-local upgrades in `/Users/s/job-search` (`scripts/semantic_matcher.py`, `scripts/render_resume_pdf.py --docx/--txt`, `scripts/guardrail_check.py --audit-resume`, `scripts/build_dashboard.py`, `scripts/job_cli.py match-resume`, `app/template.html`, `templates/*`, `memory/adaptation_rules.md`) are already implemented and verified. Below are the **reusable global skill/rule updates** proposed for `~/.gemini/config/` upon your approval.

---

## 1. Proposed Updates to `~/.gemini/config/skills/job-application-engine/SKILL.md`
1. **Multi-Format ATS Export (DOCX 98% / TXT Stress Test / A4 PDF):**
   - For Workday, Taleo, PageUp, JobAdder, Bullhorn, and Greenhouse portals, generate a strict single-column `.docx` (`render_resume_pdf.py --docx`, ~98% section ID / 97% reading order) alongside selectable A4 PDF (`~81%/62%`) and a `.txt` linear parser stress test (`--txt`). Never use graphical PDF tools (Canva/Figma: ~54%/41%).
2. **Deterministic Resume Audit & Strategic Gap Analysis Gate:**
   - Before delivering any tailored resume, run:
     - `python3 /Users/s/job-search/scripts/job_cli.py match-resume --jd <jd> --resume <draft.md>` (5-dimension weighted ATS rubric: 40% semantic/keyword, 25% title, 15% recency, 15% impact, 5% credentials + knockout check).
     - `python3 /Users/s/job-search/scripts/guardrail_check.py --audit-resume <draft.md>` (enforces Sam's verified guardrails, zero prompt-injection/hidden-text, zero AI slop, standard ATS headings, 7.4-second upper-left triage, passive-duty detection, quantification ratio, and Australian English).
3. **7.4-Second F-Pattern & Professor Finch 4-Phase Architecture:**
   - Optimize the top 25% (upper-left quadrant) for the 5 fixation zones (Name/Contact 2.1s, Title/Company 1.8s, Dates 1.3s, Keyword Summary 0.9s, Education/Certs 0.7s).
   - Front-load action verbs + verified metrics in the first 3–5 words of every bullet; use the Umbrella Method for multi-engagement employers; use `templates/resume_architect_prompt.md` for interactive Socratic coaching.
4. **Zero Adversarial Prompt Injection / Hidden Text:**
   - Explicitly prohibit white-on-white keywords, micro-fonts, or LLM override strings (saturation collapses ranking gains and triggers enterprise fraud/rejection flags).

## 2. Proposed Updates to `~/.gemini/config/skills/job-search-orchestrator/SKILL.md`
1. **Glass-Box Explainable Semantic Matching:**
   - Surface explainable ATS match scores (`score`, `matched` concepts, `gaps`, `docx_preferred`) on every queued listing — aligning with EU AI Act / AU Privacy Act APP 1.7–1.9 transparency standards.
2. **Australian Legal & Defensive Scraping Posture:**
   - Maintain unauthenticated public-page access only, extract factual metadata (title, pay, location, URL) rather than bulk creative copy (`IceTV v Nine Network`), respect polite pacing, and never bypass login walls or CAPTCHAs (`Criminal Code Act 1995 s.477.1`).
   - Optional future roadmap: human-in-the-loop Manifest V3 Chrome extension (Side Panel + Service Worker + Content Script) that reads active job pages and drafts tailored answers via local backend, **strictly requiring human confirmation before clicking Submit**.

## 3. Proposed Updates to `~/.gemini/config/skills/interview-prep-and-debrief/SKILL.md`
1. **Conversational AI Screening Playbook (Sapia.ai / Workday Conversational ATS):**
   - For high-volume/frontline roles using untimed text-based blind chat interviews, prepare 3–5 concise STAR text answers (120–180 words each, plain Australian English, verified metrics, zero AI buzzwords).

## 4. Proposed Updates to `~/.gemini/config/skills/prompt-upgrader/SKILL.md` (Distilled from Doc 4)
*Note: The theatrical Warhammer 40k / Tony Stark roleplay in Doc 4 was intentionally stripped out; only the empirically backed engineering methodology is proposed.*
1. **Semi-Formal Verification Gate for Coding / `system_change` Intents:**
   - Require explicit **Preconditions**, **Postconditions**, and **Invariants** (standing guardrails) before modifying non-trivial code.
   - Perform a brief **Multi-Path Design Trade-off Check** (evaluate 2–3 approaches, prune fragile hacks).
   - Enforce **Non-Vacuous Verification & Self-Healing Loop** (run real tests + edge cases; fix root causes rather than weakening tests).

---

### Approval Options
- **Approve all:** Apply sections 1–4 to `~/.gemini/config/skills/`.
- **Approve selectively:** Specify which sections/items to promote globally.
- **Decline global edits:** Keep all improvements scoped strictly to `/Users/s/job-search/`.
