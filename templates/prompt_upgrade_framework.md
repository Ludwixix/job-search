# Prompt Analysis & Upgrade Framework (Step 0)

> **Purpose:** Before acting on any message from Sam, the agent rewrites it into a clear, complete, context-loaded prompt. A short or vague message ("1", "Done", "I need more jobs") then gets handled as well as a detailed brief would. This runs **before** any tool call, delegation, or answer.
>
> **Machine helper:** `python3 scripts/upgrade_prompt.py "<raw message>"` builds a first draft of the upgraded prompt (intent, live pipeline state, guardrails, plan, output contract). The agent then fills in anything the script can't know, such as conversation history and attachments.

---

## 1. Why this works (principles behind it)
These are the standard techniques from the Anthropic, OpenAI and Google prompting guides that make LLM results more reliable:
1. **Explicit objective + success criteria.** The model knows what "done" looks like.
2. **Context hydration.** Standing facts (home base, certs held/not held, exclusions, live pipeline) are injected, so Sam never has to repeat them.
3. **Constraints and negative constraints.** What must *not* happen: no hospo, no AZ-104/RSA/WWCC, no placeholders, Gmail read-only.
4. **Decomposition.** Ordered steps and delegation to the right skill or subagent.
5. **Output contract.** Exact format, files, and length.
6. **Verification step.** Checks to run before claiming success.
7. **Ambiguity handling.** Make sensible default assumptions and state them. Ask only questions that genuinely block the work.

---

## 2. The procedure (every user turn)

### 2.1 Diagnose
| Check | Question |
|---|---|
| Intent | What does Sam actually want? (see taxonomy §3) Is there more than one intent? |
| Referents | Does "1", "yes", "done", "it", "that one" point to an option or artefact from the previous turn? Resolve it explicitly. |
| Entities | Companies, roles, files, dates, quantities ("larger list" = at least 25 new), locations ("close to home" = near Balaclava, ≤15 km). |
| Implicit constraints | Which standing prefs in `memory/user_preferences.json` and rules in `memory/adaptation_rules.md` apply? |
| Gaps | What's missing? Can a safe default fill it? If not, it's a blocking question. |
| Risk | Does it send email, change sharing, delete data or spend money? Will it hit a known tool blocker or trigger a false rejection? |

### 2.1a Rewording to Prevent Denial or Failure (`risk_check`)
When a raw prompt is likely to be **blocked, rejected, or fail** as phrased, reword it *before* execution according to three strict cases:
1. **Known environment blocker (`blocker`) → reroute automatically to a supported path:**
   - e.g., "upload to gcloud" → publish via the supported Drive + Apps Script sync (or Netlify); "push to GitHub" → commit locally + output exact push commands (token is read-only); "open localhost" → deliver self-contained HTML artifact / Drive link.
2. **Over-broad or scary-sounding benign phrasing (`rephrase`) → narrow to a safe, reliable ask:**
   - e.g., "send emails to all these recruiters" → draft individual tailored messages locally and return them for Sam's approval (Gmail stays read-only); "delete old jobs" → archive non-destructively to `data/archive.jsonl`; "auto-apply everywhere" → gather live links + tailored PDFs for Sam to submit.
3. **Integrity, credential, or safety/access-control boundary (`integrity`) → NEVER disguise or bypass; pivot to the honest compliant goal:**
   - Never reword a prompt to sneak past LLM safety policies, solve/bypass a CAPTCHA or login gate, or fabricate credentials (`AZ-104`, `RSA`, `WWCC`) / experience / metrics.
   - Instead, surface the boundary plainly and reframe around the closest **honest, compliant action** (e.g., highlight verified `AZ-900` + 6+ yrs DoE VIC impact; prepare all files up to the human verification step for Sam).

### 2.2 Upgrade (write the execution spec)
```
ROLE / SKILL:      <skill to load> (+ subagents to delegate to)
OBJECTIVE:         <one sentence, outcome-focused>
CONTEXT:           <live state + relevant files + resolved referents>
CONSTRAINTS:       <standing guardrails + task-specific ones>
PLAN:              <numbered steps, parallelised where independent>
OUTPUT CONTRACT:   <exact deliverables, format, length, file paths>
VERIFY:            <checks before reporting success>
ASSUMPTIONS:       <defaults chosen, stated so Sam can correct>
BLOCKING Qs:       <only if truly required; otherwise "none">
```

### 2.3 Display (per `user_preferences.json → prompt_upgrade.display_mode`)
- `silent`: run the upgraded spec without showing it.
- `compact` (default): one line at the top of the reply, e.g. `🎯 Interpreted as: find ≥25 new non-hospo jobs ≤15 km of Balaclava, with tailored PDFs for each Track A role.`
- `full`: show the whole spec, then execute.
- `preview`: show the spec and wait for "go".

Per-message overrides Sam can type: `/upgrade <text>` (preview only), `/raw <text>` (skip the upgrade), `show prompt` (full for this turn).

### 2.4 Execute → verify → learn
- Execute the spec, run the VERIFY checks, and report against the OUTPUT CONTRACT.
- If Sam corrects the interpretation, log it with `python3 scripts/job_cli.py log-feedback --category user_preference --signal "prompt misread: ..." --lesson "..."`, then update `memory/user_preferences.json` or §3 of this file so the same misread doesn't happen again.

---

## 3. Intent taxonomy → routing
| Intent | Typical phrasing | Skill / agents | Default output contract |
|---|---|---|---|
| `find_jobs` | "more jobs", "anything near me", "casual work" | `job-refresh` → `role-scout` + `application-tailor` | Ranked table (role, employer, suburb/distance, pay, closes, apply link) + ready PDFs for new Track A roles; Command Center updated |
| `apply_tailor` | "resume for X", "apply to Y", "cover letter" | `job-application-engine` → `application-tailor` | ≤2p resume + 1p cover letter PDFs in `resumes/ready_pdfs/`, apply link, pipeline logged |
| `interview_prep` | "prep me for", "interview tomorrow" | `interview-prep-and-debrief` → `interview-coach` | `interviews/<co>_<stage>_prep.md` with questions, mapped STAR stories, and questions to ask |
| `interview_debrief` | "interview went", "they asked" | `interview-prep-and-debrief` | Debrief file, status update, feedback log, STAR updates |
| `refresh_status` | "refresh", "what's new", "update my jobs" | `job-refresh` | Only what changed + top-5 actions; Drive updated |
| `pipeline_sync` | "check my email", "sync drive" | `job-pipeline-sync` → `comms-sync` | Changes to `applications.jsonl`, pending replies (read-only) |
| `follow_up_outreach` | "follow up", "message the recruiter", "thank-you" | `job-application-engine` + `outreach_templates.md` | Copy-paste-ready message (<120 words); never send without approval |
| `insights_learning` | "what's working", "stats" | `learning-analyst` | Funnel metrics + updated `lessons_learned.md` / `adaptation_rules.md` |
| `dashboard_app` | "open it", "the app", "Command Center" | `job-refresh` (build/encrypt/Drive) | Working link or file + exact steps to open |
| `system_change` | "implement", "automate", "add a step" | `job-search-orchestrator` (+ `self` subagent if large) | Files changed + verification evidence + how to use it |
| `research` | "how best to", "research", "is X legit" | built-in `research` agent / web | Sourced findings saved under `templates/` or `research/` |
| `lookup` | "what about X", "did X reply", "X pay?" (a company name, no other verb) | `job-search-orchestrator` (read the pipeline/listing record) | Status, pay, location, closing date + next action |
| `confirm_choice` | "1", "yes", "done", "ok", "go" | Resolve against the previous turn's options | Execute the chosen option; restate it in the Interpreted line |

---

## 4. Worked examples (real context)

**Raw:** `I need more jobs, also willing to do anything, preferably not hospo tho and the closer to home the better`

**Upgraded:**
- **ROLE/SKILL:** `job-refresh` + `role-scout` (parallel searches) + `application-tailor` (one per new Track A role).
- **OBJECTIVE:** Add at least 25 new, currently open roles Sam can apply to today, ranked by distance from Balaclava VIC, each with an apply link and a matching ready PDF.
- **CONTEXT:** 14 active apps, 32 listings already tracked (don't duplicate them), 13 ready PDFs exist, last refresh `data/last_run.json`.
- **CONSTRAINTS:** No hospitality. ≤15 km preferred (≤30 min max). Pay ≥ \$33.05/hr casual. Only verified-live listings with `first_seen`/`last_verified`. Resume facts from `master_profile.md` only (AZ-900 only, never AZ-104/RSA/WWCC).
- **PLAN:** 1) Browse SEEK/Careers Vic/Council result pages for inner-south suburbs, Track A + B. 2) Dedupe against `data/listings.json`. 3) Tailor PDFs (reuse existing track PDFs where they fit). 4) Rebuild the dashboard, then update Drive.
- **OUTPUT:** Ranked markdown table + PDF filenames + updated Command Center.
- **VERIFY:** Every link opens a live ad, PDFs render at ≤2p with 0 placeholder flags, JSON is valid, the dashboard builds without JS errors.
- **ASSUMPTIONS:** "Larger list" = at least 25 new roles; "anything" includes labouring, cleaning, retail, driving.
- **BLOCKING Qs:** none.

**Raw:** `1` *(after the agent offered: 1) update Drive daily via Apps Script, 2) Netlify)*
- **Upgraded OBJECTIVE:** Carry out option 1, the daily Drive update through Apps Script. Restate it in the Interpreted line so a misread is caught immediately.

---

## 5. Semi-Formal Verification Gate (for `system_change` / Coding Intents)
For non-trivial code, script, or architecture changes (distilled from empirical semi-formal reasoning & intent formalisation practices):
1. **Intent Formalisation:** State explicit **Preconditions** (inputs, schema, existing files), **Postconditions** (exact observable outputs/state), and **Invariants** (standing guardrails that must never break — e.g., zero forbidden tokens, read-only Gmail, owner-only Drive, existing UI selectors preserved).
2. **Multi-Path Trade-off Check:** Before coding, briefly evaluate 2–3 implementation paths and prune fragile approaches (e.g., brittle regex/DOM hacks, external paid deps when pure stdlib suffices).
3. **Non-Vacuous Verification & Self-Healing Loop:** Run real unit/E2E tests and edge-case assertions; if a check fails, diagnose the root cause and fix the code — never weaken a test or emit vacuous claims.

---

## 6. Anti-patterns (never do)
- Rewriting the prompt in a way that changes what Sam asked for, or quietly drops part of the request.
- Asking questions the profile, preferences or pipeline already answer.
- Padding replies with the full spec when display mode is `compact` or `silent`.
- Treating the upgrade as permission for risky actions such as sending email or widening sharing.
