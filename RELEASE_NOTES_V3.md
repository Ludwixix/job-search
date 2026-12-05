# Command Center v3.0 — Adaptive Workflow Engine

**Target Date:** 2026-12-20 · **Status:** In Progress (Phase A ✅, Phase B foundation deployed)  
**Current:** v3.0-Phase-B-Foundation (follow-up automation schema + badges, 2026-12-05)

---

## 1. Analysis: Current State & Gaps

### Maturity
- **Code:** 165 functions, 29k lines, 5.7MB built artifact
- **Data:** 351 listings, 16 active applications, 214 unreviewed, 106 archived
- **Knowledge:** 13 profile sections, 7 lessons learned, 0 active adaptation rules
- **Coverage:** Queue/Today/Pipeline/Insights/Sources tabs; v2.5 KPI deck; v2.6 mobile swipe + density

### What's Working
✅ Mobile swipe triage (100dvh card, tap-to-detail, folder view)  
✅ Compact/detailed queue views with table option  
✅ Keyboard shortcuts (⌘K command palette)  
✅ Real-time Gmail sync (refresh.py + Gmail scan)  
✅ Tailored resume/cover letter generation  
✅ AES-256-GCM encrypted dashboard  
✅ Netlify auto-deploy on git push  
✅ 7+ lessons distilled from outcomes  

### What's Complete
✅ **Phase A: Smart task breakdown** — 4-step workflow (open → prepare → review → submit) with progress bars + time estimates (2026-12-05)

### What's Missing (High Impact)
❌ **Phase B: Follow-up automation** — +7d reminders are manual; no "time to follow-up" alerts  
❌ **No company research cache** — each job lookup repeats web searches; no persistent research dossiers  
❌ **No multi-channel outreach** — applies only to jobs; no cold outreach, networking, recruiter engagement  
❌ **No application strategy** — no insights on which channels/companies convert best; decisions are reactive  
❌ **No interview prep workflow** — prep exists but is hidden; no guided Q&A, story bank linking, or post-interview debrief loop  
❌ **No pipeline forecasting** — no "likely offers by date" or "expected rejection rate by channel"  
❌ **Limited accessibility** — mobile layout fixed but no ARIA enhancements, low-vision mode, or screen-reader testing  

---

## 2. V3 High-Level Goals

| Goal | Why | Impact |
|------|-----|--------|
| **Task clarity** | Currently "apply" is one opaque step; break it into substeps (open → tailor → submit) | Catch gaps early; reduce submit-and-forget |
| **Momentum automation** | Manual follow-up tracking misses windows; automate +7d → +14d → +30d | 20–30% more recruiter responses |
| **Data-driven decisions** | Lessons exist but aren't wired into routing (which channel to prioritize?) | Focus effort on highest-conversion channels |
| **Interview readiness** | Prep is a "do it yourself" buried feature; link to job, guided walkthrough | Confidence boost; better interviews |
| **Forecast visibility** | Know pipeline health: "3 screens in progress, 2 expected offers by Friday" | Reduce anxiety; plan next moves |
| **Accessibility first** | Dark mode works; ARIA, focus management, keyboard-only nav missing | Inclusive for low-vision, neurodivergent users |

---

## 3. Proposed V3 Phases

### Phase A — Task Breakdown & Sub-Steps (Week 1)

**Problem:** "Apply" is a black box. Users don't know if they've prepared enough, missed a step, or are ready to submit.

**Solution:** Decompose application into substeps with clear completion markers.

**Scope:**
- Each application gets a 4-step workflow visible in queue cards + pipeline:
  1. **Open** — view job ad, verify fit, read job description
  2. **Prepare** — generate/tailor resume + cover letter, review  
  3. **Review** — final QA (typos, company name, role name, dates match ad)
  4. **Submit** — click Apply, record timestamp, await confirmation

- UI Changes:
  - Queue cards show progress bar: `2/4 Prepare in progress` with estimated time remaining
  - Pipeline view splits each job into 4 collapsible rows (one per step)
  - Today KPI deck adds: `Stuck at X step (N jobs)` warning
  - Keyboard shortcut: `Alt+P` = jump to "Prepare" step of selected job

- Data Changes:
  - Add `steps: { open: ts, prepare: ts, review: ts, submit: ts }` to each application record
  - Add `prep_time_est: <minutes>` based on channel (direct = 25 min, seek = 15 min)
  - Add `blocked_reason` if a job is stuck (e.g., "resume gen failed", "awaiting cover letter review")

- Tests:
  - Each step transition saves timestamp
  - Progress bar math correct (can skip steps or go backward without data loss)
  - Keyboard nav jumps to substep correctly

---

### Phase B — Follow-Up Automation & Alerts (Week 2)

**Problem:** Jobs hit +7d, +14d, +30d windows but users don't notice; some get abandoned.

**Solution:** Scheduled follow-up prompts with one-click action buttons.

**Scope:**
- Add `next_action_at` timestamp to each application (computed from `steps.submit`)
- Thresholds:
  - **+7d:** "Time to follow up? (recruiter usually reviews by now)" → opens Compose modal with template
  - **+14d:** "Still radio silence? Check your spam, or take it as a soft no"
  - **+30d:** "30 days no news = de facto rejection; archive and move on"

- UI Changes:
  - Queue sort by `next_action_at` (default sort when tab opens)
  - "Follow-ups due" count on Today KPI deck (links to filtered queue)
  - 🔔 badge on jobs needing action
  - One-click "Compose Follow-Up" button in queue; pre-fills company name, role, your name, timestamp

- Data Changes:
  - Add `followed_up_at: []` array to track each follow-up (timestamp, channel: email|linkedin|call)
  - Add `follow_up_template_used` to log which canned response was sent

- Automation:
  - `refresh.py` checks for `next_action_at < now`, marks them with 🔔, re-renders
  - Optional: Netlify function that sends a Slack/email reminder at 7:00 AM if jobs need follow-up

- Tests:
  - Follow-up threshold logic correct (no spurious alerts before +7d)
  - One-click modal pre-fill works for all channels
  - Timestamp logging accurate

---

### Phase C — Application Strategy Insights (Week 3)

**Problem:** Lessons learned exist but aren't visible in real-time decision-making. Users don't know "direct channels convert 3x better than SEEK" until they read the report.

**Solution:** Wire lessons into the queue view as inline decision hints.

**Scope:**
- Read `memory/lessons_learned.md` at render time
- For each job, compute a **strategy score** based on:
  - Channel (direct = +20%, SEEK = +5%, LinkedIn = +10%, ...)
  - Company size (500+ employees = +10%, startup = +5%, ...)
  - Role seniority (matches your level = +10%, stretch = +5%, below = -10%, ...)
  - Fit score (80%+ = +10%, 50–79% = +5%, <50% = -20%)
  - Days since posted (0–3d = +20%, 4–7d = +10%, 8+ d = -5%)

- UI Changes:
  - Queue cards show 1–5 🎯 dots (strategy fit)
  - Hover tooltip: "High-fit opportunity — apply this week for best screen rate"
  - Sort button: "⭐ Strategy" ranks by opportunity score
  - Today KPI: "Top 3 this week" (highest strategy + not yet applied)

- Data Changes:
  - Cache strategy score in queue render (re-compute only on refresh)
  - Log the reason for each score (for transparency)

- Tests:
  - Strategy math correct for all channel/company/role combos
  - Tooltip displays reasoning
  - Sort order stable over session

---

### Phase D — Interview Prep Workflow (Week 4)

**Problem:** Interview prep exists but is buried; users don't see it until they're told "you have an interview". By then it's too late to prepare.

**Solution:** Link interview prep to job status transitions and make it a discoverable tab.

**Scope:**
- New **Interview tab** (between Pipeline and Insights) that shows:
  - Jobs in "Screening" or "Interview" status (from applications.jsonl)
  - For each: role, company, interview date/time (if known), type (phone/video/on-site)
  - Linked prep guide (auto-generated from job description + company research)
  - STAR story bank (from profile/star_stories.md) cross-indexed to likely questions

- UI Changes:
  - Interview tab shows a **"Interview Countdown"** grid:
    - Company · Role · Interview Date · Status (Prep / Ready / Complete) · Action buttons
  - Clicking a job opens a **prep sheet** with:
    - Company background (from research or cached from web)
    - Role-specific questions (parsed from job ad or canned list)
    - 3 STAR stories pre-selected by the system (story bank lookup)
    - Timer: "Practice 15 min" button, "Record yourself", "Review feedback"
  - Post-interview: "Debrief" button opens a form (questions asked, your answers, next steps, thanks note draft)

- Data Changes:
  - Add `interview: { date, time, type, notes, prep_complete, debrief_complete }` to application record
  - Cache company research (name, industry, size, glassdoor score, news snippet) in a `research/` dir
  - Add `debrief: { asked, answered, notes, next_steps, followup_sent_at }` to track post-interview

- Automation:
  - When status → "Screening", auto-create interview prep stub in db
  - When interview date is 7 days away, send 🔔 reminder: "Prep this weekend"
  - After interview date passes, prompt debrief entry

- Tests:
  - Interview state transitions correctly
  - Prep sheet renders with all linked stories
  - Debrief captures correctly and links to follow-up timer

---

### Phase E — Pipeline Forecasting & Health Dashboard (Week 5)

**Problem:** No visibility into "when will offers come?" Users feel stuck waiting passively.

**Solution:** Dashboard showing likely outcomes, timeline, and pipeline health metrics.

**Scope:**
- New **Forecast** mini-view (on Today or as a card in Pipeline):
  - **Likely outcomes by date:**
    ```
    This week: 1 screen → estimated offer 2 weeks
    Next week: 2 interviews → estimated offer 3–4 weeks
    Total: 15% chance of an offer by end of month (based on historical rates)
    ```
  - **Pipeline health metrics:**
    - Conversion funnel: 100 seen → 16 applied → 2 screens → ? offers
    - Channel breakdown: Direct 40% conversion, SEEK 8%, LinkedIn 12%
    - Time-to-screen average (from lessons learned)
    - "Risk zone": jobs with no activity in 21+ days

- UI Changes:
  - Today KPI adds: `📊 Forecast` → opens modal
  - Forecast modal shows: timeline chart (x=weeks, y=cumulative offers), funnel chart, health bars
  - Any job in "risk zone" gets a 🚨 badge in queue

- Data Changes:
  - Compute from `applications.jsonl`: conversion rates per channel, time-to-screen by company size
  - Store forecast assumptions in `memory/forecast_model.json` (for transparency)

- Tests:
  - Forecast math correct (no division by zero, edge cases)
  - Chart renders at different viewport sizes
  - Risk zone detection accurate

---

### Phase F — Accessibility & Low-Vision Support (Week 5, concurrent)

**Problem:** Dark mode works, but ARIA labels, keyboard navigation, and high-contrast mode are missing.

**Solution:** Audit and fix accessibility gaps.

**Scope:**
- **ARIA fixes:**
  - Queue cards: `role="article"`, each step has `aria-label="Prepare step (2 of 4 complete)"`
  - Buttons: all have `aria-label` (e.g., `aria-label="Apply to Duncan Solutions"`)
  - Modals: `role="dialog"`, `aria-modal="true"`, trap focus
  - Status indicators: use `aria-live="polite"` for real-time updates
  - Charts (forecast, funnel): provide text alternatives

- **Keyboard navigation:**
  - Tab order: left rail → main content → modal (if open) → back to rail
  - Queue cards navigable with arrow keys; Enter to expand
  - All buttons reachable without mouse
  - Escape closes modals and returns to previous focus

- **High-contrast mode:**
  - New theme: `--high-contrast` CSS variables
  - Dark backgrounds + white text with 7:1 contrast ratio
  - Borders instead of shadows to separate elements
  - Toggle in Settings

- **Screen reader testing:**
  - Test with NVDA / JAWS / macOS VoiceOver
  - Headless chrome in CI to catch regressions

- Tests:
  - axe-core audit passes on all tabs
  - Keyboard nav works end-to-end
  - High-contrast mode readable

---

### Phase G — Mobile Enhancement & Offline Mode (Week 6)

**Problem:** Mobile swipe works for triage; browsing queue and preparing jobs is still clunky. Needs offline support.

**Solution:** Offline-first architecture with sync-on-reconnect.

**Scope:**
- **Service Worker:**
  - Cache `app/command_center.html` + all CSS/JS at install
  - Offline mode: read from cache, queue actions in `localStorage`
  - On reconnect: batch-sync queued actions to server

- **Offline UI:**
  - 🔌 indicator when offline (bottom right)
  - Queue cards still tappable; changes saved locally
  - "No network" banner if a sync fails

- **Enhancements:**
  - Swipe deck: add "✊ Shortlist" (move to Shortlisted folder) alongside Reject/Match
  - Queue card: swipe-to-actions on mobile (swipe left for More, right for Prepare)
  - Tab bar: highlight current tab with `--acc` color

- Tests:
  - Offline mode works (dev tools simulate offline)
  - Sync reconciliation handles merge conflicts (local took priority)
  - Performance: instant load from cache

---

## 4. Implementation Roadmap for Haiku

### For each phase:

```
1. Research & Design (2 hours)
   - Inspect current code/data schema
   - Sketch UI changes (ASCII or wireframe)
   - List test cases
   - Identify breaking changes (if any)

2. Implementation (4–8 hours)
   - Code the feature (template + script changes)
   - Add tests (unit + UI)
   - Update docs + comments

3. Verification (1 hour)
   - Run build + tests
   - Manual testing on mobile + desktop
   - git commit + push

4. Deployment (15 min)
   - Netlify auto-deploys on push
   - smoke test on live URL
   - Update RELEASE_NOTES_V3.md
```

### Suggested order (for Haiku):

1. **Phase A (Phase B + C minor)** — Task substeps + follow-up automations (highest ROI, simplest)
2. **Phase C** — Strategy insights (easy, high visibility)
3. **Phase E (minus forecast)** — Pipeline health metrics (data wiring, quick win)
4. **Phase D** — Interview prep workflow (medium complexity, high impact)
5. **Phase E (forecast)** — Forecasting (most complex, can be iterated later)
6. **Phase F** — Accessibility (low complexity, essential)
7. **Phase G** — Offline mode (optional, nice-to-have)

---

## 5. File Structure Changes

### New files
- `memory/forecast_model.json` — forecast assumptions (conversion rates, time-to-screen)
- `memory/strategy_model.json` — strategy scoring config (channel weights, company size buckets)
- `research/<company>.json` — cached company research (auto-fetched on first lookup)
- `netlify/functions/follow_up_reminder.mts` — scheduled follow-up alerts

### Modified files
- `app/template.html` — add Interview tab, task substeps UI, strategy hints, accessibility fixes
- `scripts/build_dashboard.py` — compute strategy scores, interview prep stubs at build time
- `scripts/refresh.py` — cache company research, check follow-up windows, mark 🚨 risk zones
- `tests/unit/test_*.py` — new tests for all new features

---

## 6. Data Schema Changes

### `applications.jsonl` record (new fields)
```json
{
  "id": "app-123",
  "listing_id": "L-company-role",
  "applied_at": "2026-12-05T10:30:00Z",
  "steps": {
    "open": "2026-12-05T10:00:00Z",
    "prepare": "2026-12-05T10:15:00Z",
    "review": "2026-12-05T10:25:00Z",
    "submit": "2026-12-05T10:30:00Z"
  },
  "prep_time_est": 25,
  "blocked_reason": null,
  "next_action_at": "2026-12-12T07:00:00Z",
  "followed_up_at": ["2026-12-12T14:30:00Z"],
  "follow_up_template_used": "Soft Follow-Up v1",
  "interview": {
    "date": "2026-12-15",
    "time": "14:00",
    "type": "phone",
    "prep_complete": true,
    "debrief_complete": false
  },
  "debrief": {
    "asked": ["Tell me about a time...", "Why do you want..."],
    "answered": ["Story about X", "Excited about growth"],
    "notes": "Good vibe, asked about remote",
    "next_steps": "Wait for offer or rejection",
    "followup_sent_at": null
  }
}
```

---

## 7. UI Wireframes (ASCII)

### Today Tab (updated)
```
┌─────────────────────────────────────────────────────────┐
│ KPI Deck                                                │
├──────────┬──────────┬──────────┬──────────┬──────────────┤
│ 📧 To    │ 🔥 Hot  │ 🔔 Due   │ 👻 Risk  │ 📄 Docs      │
│ apply: 8 │ screen: 2│ follow:3 │ zone: 1  │ ready: 5     │
└──────────┴──────────┴──────────┴──────────┴──────────────┘
│ 📊 Forecast          │ 🎯 Strategy     │
│ 2 weeks likely       │ Next 3 this week│
└──────────────────────┴─────────────────┘
```

### Queue Card (with substeps)
```
┌──────────────────────────────────────────────┐
│ Duncan Solutions – Field Technician  [🏛 Direct] │
├──────────────────────────────────────────────┤
│ 2/4 Prepare in progress (est. 15 min)         │
│ ▰▰░░                                           │
├──────────────────────────────────────────────┤
│ 🎯 High-fit opportunity (direct channel)      │
│ 💰 $36.67–$38/hr + travel · 📍 10 min        │
│ ⭐ 4/5 · 📄 Resume ready · 🗓 Posted 3d ago  │
├──────────────────────────────────────────────┤
│ Actions: [⚡ Prepare] [📋 Details] [💚 Match] │
└──────────────────────────────────────────────┘
```

### Interview Tab
```
┌─────────────────────────────────────────────────────┐
│ Interview Countdown                              │
├─────┬──────────┬──────┬──────────┬──────────┬──────┤
│ Co. │ Role     │ Date │ Time     │ Status   │ ➜    │
├─────┼──────────┼──────┼──────────┼──────────┼──────┤
│ ABC │ Manager  │ Dec  │ 14:00    │ 🟡 Prep  │ [Go] │
│     │          │ 15   │          │          │      │
│ XYZ │ Engineer │ Dec  │ 11:00    │ ✅ Ready │ [Go] │
│     │          │ 18   │          │          │      │
└─────┴──────────┴──────┴──────────┴──────────┴──────┘
```

---

## 8. Success Metrics

| Metric | Target | How |
|--------|--------|-----|
| **Follow-up rate** | ↑ from 20% → 50% | Follow-up 🔔 sent; click rate tracked |
| **Screen rate** | ↑ from 12% → 18% | Subset to high-strategy jobs only |
| **Interview → offer** | ↑ from 5% → 15% | Prep completion correlated with outcome |
| **Accessibility** | axe-core AAA | Audit all tabs; WCAG 2.1 AAA compliance |
| **Performance** | <2s load, <100ms interaction | LCP <2s, TTI <100ms, CLS <0.1 on 4G |
| **Churn (incomplete apps)** | ↓ from 40% → 15% | Substep progress visible; motivates completion |

---

## 9. Risk Mitigation

| Risk | Impact | Mitigation |
|------|--------|------------|
| Data schema changes break old records | High | Backfill migration script; test on archived set first |
| Forecast model is inaccurate | Medium | Show assumptions, allow manual override, retrain weekly |
| Interview prep is too simplistic | Medium | Start with canned list, let user customize stories |
| Offline mode causes sync conflicts | Medium | Last-write-wins policy; log all merges for review |
| Accessibility audit finds 50+ issues | Low | Prioritize by impact (critical > major > minor); backlog minor |

---

## 10. Next: Haiku's Turn

**Haiku, please:**

1. **For each phase (A–G):**
   - Inspect the codebase (template, scripts, tests)
   - Design the feature with ASCII sketches + data flow
   - Create a phased implementation plan (files to touch, functions to add, tests to write)
   - Propose code changes (don't implement yet; Opus will code once you've planned)

2. **Priority:** Start with Phase A (task substeps) — highest ROI, lowest risk.

3. **Report format:** One .md file per phase under `docs/v3_phase_*.md` with:
   - Current state analysis
   - Proposed changes (UI, data, functions)
   - File list + line numbers
   - Test plan
   - Implementation steps (for Opus to code)

**Start with Phase A. Ready?**
