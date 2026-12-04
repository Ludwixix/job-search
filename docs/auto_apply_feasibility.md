# Feasibility: one-click "Auto-apply" (generate docs → upload → submit)

_Date: 2026-12-04 · Status: **Option B implemented** (`scripts/apply_prepare.py`,
`POST /api/apply/prepare`, `⚡ Prepare` on every card). Options C/D remain unbuilt._

## Short answer

**Full auto-submit is feasible only in a narrow slice, and is against the rules this
system already encodes.** What is genuinely buildable — and useful — is a
**one-click "Prepare Application"** that does everything except the final Submit:
generate the tailored resume + cover letter, store/attach them, pre-fill the
application answers, open the ad, and log the attempt. The human clicks Submit.
A browser-extension pre-fill (also human-submit) is the sensible Phase 2.

Confidence: high on the policy constraints (they are written down in this repo),
medium on per-ATS technical effort (no portal has been prototyped yet).

## What "1 click" actually requires

| Stage | Requirement | Exists today? |
|---|---|---|
| 1. Generate docs | Tailored resume + cover from the ad body | ✅ `scripts/bespoke_docs.py` (+ validator, recruiter gate, PDF render) |
| 2. Store docs | Downloadable PDFs | ✅ Netlify Blobs / Drive / local `resumes/bespoke/`; `/api/bespoke/file` |
| 3. Upload to portal | Set the form's file input with each PDF | ❌ No browser automation in this repo |
| 4. Fill the form | Name, contact, work rights, licences, availability, knockout answers | ⚠️ Data exists (`answer_bank`, `fact_inventory`); no form automation |
| 5. Submit | Click the portal's Submit / Send application | ❌ And must not be automated (see below) |

So the missing 60% is stages 3–5 — the browser side — not the document side.

## Hard constraints (already decided in this repo)

1. **Section 7 (AGENTS.md):** never submit an application without explicit approval
   in the current conversation. Auto-submit by a button press is not that approval
   for each individual application.
2. **Reference Part 7.2:** "the agent may pre-fill and stage an application, then
   **must stop before Submit** and show Sam the filled form for explicit approval.
   It never answers knockout or legal questions without Sam confirming each answer."
3. **Reference Part 7.4:** never evade bot detection, CAPTCHAs, IP limits or login
   walls; SEEK's terms prohibit robots/scrapers, and breach risk lands on Sam's
   account. Automated applications via a logged-in SEEK/LinkedIn/Indeed account sit
   squarely in that risk.
4. **Track B work-refusal gate:** `memory/adaptation_rules.md` and
   `docs/learning_proposal.md` say **never auto-submit Track B** (shift roster,
   Balaclava commute and ≥$33.05/hr must be confirmed first) — a legal/benefit risk,
   not just a preference.
5. **This repo's own prompt guardrail:** `scripts/upgrade_prompt.py` classifies
   "auto-apply" as a bulk-send/anti-spam violation and rewords it to draft-only.
6. **ATS instructions are data:** `data/job_search_reference.md` Part 7.5 — postings
   can contain text aimed at AI screeners; an auto-submitter would be an attack surface.

## Technical picture by destination

| Destination | Login needed | CAPTCHA / bot checks | Form complexity | Realistic auto-submit |
|---|---|---|---|---|
| SEEK hosted apply | Yes (Sam's account) | Often | Screening questions | ❌ No — ToS + account risk |
| LinkedIn Easy Apply | Yes | Yes | Simple | ❌ No — explicit ToS ban on automation |
| Indeed | Yes | Yes | Simple | ❌ No |
| Workday | Account creation | Sometimes | Multi-step, Shadow DOM, assessments | ❌ Not safely; also "do not reverse-engineer internal endpoints" |
| PageUp / Taleo / SuccessFactors | Account | Sometimes | Long, knockout-heavy, KSC uploads | ❌ No |
| Greenhouse / Lever (public form) | Usually no | Usually no | Medium, custom questions | ⚠️ Possible *with* human confirmation |
| Agency CRM (JobAdder / Bullhorn) | No (web form) | Usually no | Short | ⚠️ Possible *with* human confirmation |

Only the last two rows are even candidates for automation, and both still require a
human on the final click under the rules above.

## Options

**A. Full auto-submit (rejected).** Highest risk: ToS breach, account loss, wrong
answers submitted under Sam's name, Track B benefit risk, and an unreviewable paper
trail. Not proposing this.

**B. One-click "Prepare Application" (recommended).** Reuses everything that exists:
one button per listing that (1) runs bespoke generation if not already done,
(2) waits for the PDFs, (3) produces an **Application Sheet** (every field value the
portal will ask for, plus the two file links), (4) opens the ad in a new tab and
copies the sheet, (5) marks the prep steps. Sam pastes/uploads and clicks Submit.
Feasible in ~1–2 days; no new dependencies; no policy change.

**C. MV3 browser extension (Phase 2).** Side panel on the actual job page; content
script pre-fills fields *in the page*, highlights anything it will not answer
(knockouts, declarations, salary), scrolls to Submit and stops. Same rule, better
ergonomics. Requires Node/build tooling (not installed on this machine) and
per-portal selectors. ~1–2 weeks for 2–3 portals, ongoing maintenance.

**D. Opt-in semi-automation for no-login forms (Phase 3).** Playwright runner on
Sam's machine, per-ATS adapters with golden tests, hard stop before Submit, CAPTCHA
handoff (pause + notify), per-application confirmation, full audit log. Only for
Greenhouse/Lever/agency forms. ~3–6 weeks plus upkeep; fragile by nature.

## Recommendation

Build **B now**, **C next**, and treat **D** as an explicit, separately-approved
experiment limited to no-login portals. Keep "Submit" human in all phases.

## Proposed MVP (Option B)

- `POST /api/apply/prepare {listing_id}` → ensures docs (calls the existing bespoke
  path), returns `{resume_url, cover_url, sheet}`.
- `sheet` = `{role, company, ad_url, first_name, last_name, email, phone, suburb,
  work_rights, licences[], availability, salary_expectation_track, referees,
  answers[]}` sourced from `profile/fact_inventory.json` + `answer_bank`
  (nothing invented; missing values surface as blanks, never guesses).
- UI: a **⚡ Prepare Application** button on each card → progress → panel with
  "⬇ Resume", "⬇ Cover", "📋 Copy all fields", "🔗 Open Ad", "✓ Mark as submitted".
- Guardrails: refuse for Track B without the work-refusal confirmation modal;
  refuse when `knockout_warning` is set until reviewed; log every prepare attempt.

## Implemented (2026-12-04)

- `scripts/apply_prepare.py` builds the sheet from `profile/fact_inventory.json`
  + `memory/user_preferences.json`. Unknown values are returned **blank with a
  warning**, never guessed; `certifications_never_claim` is never emitted.
- `POST /api/apply/prepare {listing_id, confirm_track_b?}` in `app/server.py`
  returns `{ok, sheet}`; Track B returns **409** until confirmed.
- UI: **⚡ Prepare** on every queue card (compact + detailed) opens a panel with
  every field (one-click copy each), ⬇ Resume / ⬇ Cover when docs exist,
  ✨ Generate docs, 🔗 Open Ad, and **✓ I submitted it**. Works offline from the
  embedded answer bank; the server adds the full verified fact set.
- Tests: `tests/unit/test_apply_prepare.py` (facts only, blanks, never-claim,
  Track B gate, bespoke PDFs), `tests/unit/test_apply_prepare_api.py` (HTTP 200 /
  409 / 400), static wiring in `tests/unit/test_job_cards.py`.

**What it still cannot do:** fill or submit the portal form. That is Options C/D.


## Open questions for Sam

1. Is the goal **less typing**, or **applying while away from the laptop**? (Determines
   B vs C/D.)
2. Which portals matter most in the next 30 days? (Adapter order.)
3. Should the extension be allowed to run on a logged-in SEEK session, given the
   account-loss risk, or should SEEK stay manual?

