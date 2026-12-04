# Swipe card density + folder detail — implementation plan

**Goals**

1. The swipe card must carry everything needed to reject/match without opening
   the ad. Today it is ~15% full on a tall phone.
2. Tapping the card must open details — the card says "📋 Tap for full ad" but
   nothing is bound to it.
3. Opening a job from the **💚 Matched** (or 🚫 Rejected) folder on a phone must
   show the full job card, not the stripped swipe card.
4. **Swipe mode opens only when the Swipe button is pressed.** Today it opens
   itself on every render of the queue tab. Tapping a job in the list shows the
   detailed job card instead.
5. The action bar (Reject/Undo/Details/Priority/Match) must be on screen. It is
   currently off-screen on phones — gestures are the only way to triage.

**Scope:** `app/template.html` (card renderer, card CSS, mobile routing) and
`tests/unit/test_swipe_deck.py`. No scraper, pipeline or schema change.
Never hand-edit `app/command_center.html` / `app/protected/index.html`.

---

## 0. Facts established before writing this plan

Verified against `data/listings.json` (351 listings) and the built dashboard:

- `jd_text` is **not** in the source data. `scripts/build_dashboard.py:607`
  creates it at build time from `description` via `format_jd_text()`
  (`build_dashboard.py:470`), which strips scraper nav dumps, collapses blank
  lines, truncates at 4000 chars with an explicit marker, and is run through
  `redact_forbidden_ad_text()`. **The card can render it verbatim** — cleaning
  and guardrail redaction already happened. Measured: of the 292 listings with a
  `description`, `format_jd_text` returns empty for exactly **1**, so the
  cleaner is not what is emptying the card.
- Field availability (of 351): `description` 292 · `ad_meta` 292 ·
  `semantic_match` 292 · `ad_meta.key_requirements` 211 · `work_type` 174 ·
  `level_signal` 134 · `work_arrangement` 113 · `gaps` 97 · `pool_warning` 93 ·
  `outreach_hint` 93 · `is_agency` 31 · `ad_meta.contact_email` 14.
- **59 of the 245 non-archived listings have no ad body at all.** They need an
  explicit empty state, not a blank card.
- The listing in the 10:41 screenshot (`L-duncan-portmelb`) has a 2441-char
  `description`, a non-empty `jd_text`, and `semantic_match.score: 80` in the
  committed build — yet the live card showed no summary and no 🎯 badge.
  **Before changing renderer code, confirm the live deploy is commit `9b4ba67`
  and hard-reload** (`dev.py doctor` flags template-newer-than-build drift).
  Part of the emptiness may simply be a deploy that predated the ad backfill
  (`ad_meta.fetched_at` 2026-12-04T03:32). The four bugs below are confirmed by
  code reading and are real regardless.

### Confirmed bugs

1. **P0 — the thumb bar is off-screen.** `app/template.html:825` sets
   `.swipe-card{height:100dvh}`. The card is `position:absolute; inset:0` inside
   `.swipe-stage` (`flex:1; min-height:0`), which sits *below* the top bar and
   progress bar and *above* `.swipe-acts`. An explicit `100dvh` overrides
   `bottom:0`, so the card is ~60–120px taller than its stage and pushes the
   action row past the bottom of the viewport. The 10:41 screenshot has no
   Reject/Undo/Details/Priority/Match row at all. `100dvh` belongs to the layer,
   not the card. The two peek cards (`template.html:2759-2760`) inherit the same
   class and the same bug.
2. **The summary collapses to zero height.** `.swipe-summary`
   (`template.html:842`) is `flex:1` **and** `display:-webkit-box` +
   `-webkit-line-clamp:3`. A legacy `-webkit-box` used as a flex item with
   `flex-basis:0%` and `min-height:0` collapses to zero height on WebKit — which
   is exactly what the screenshot shows (footer sitting directly under the
   pills, empty space below it). Rule: **never put `-webkit-line-clamp` on a
   flex item.**
3. **The card is capped at 320 chars** (`template.html:2669`) and 3 clamped
   lines, so even when it renders it cannot fill a tall phone by construction.
4. **"📋 Tap for full ad" is a lie.** No click/tap handler is bound to
   `#swipe-card`; only the `📋 Details` button calls `swipeDecide(0)`
   (`template.html:2767`) — and that button is currently off-screen (bug 1), so
   there is no way at all to reach the detail sheet on a phone.
5. **The whole queue tab is hijacked by the deck on a phone.**
   `render()` (`template.html:4961`) routes the *entire* queue tab to
   `viewQueueMobile()` whenever `mobileDeck` is true, and
   `viewQueueMobile()` (`template.html:3798-3815`) renders a stats splash and
   force-opens the deck via `setTimeout(() => openSwipeDeck(), 50)` — on every
   render, so closing the deck drops you on the splash and the next render
   re-opens it. Its three counters are plain `<div>`s, not buttons. Net effect:
   on mobile every queue folder — including Matched — *is* the swipe deck, the
   rich card from `viewQueue()` is never rendered, and there is no list to tap a
   job in.

---

## Phase 0 — Put the thumb bar back on screen (P0, do first)

`app/template.html:825`: drop `height:100dvh` from `.swipe-card` and let
`inset:0` size it to the stage. Keep `overflow:hidden`, the flex column and
`touch-action:pan-y`.

Verify on a phone-width viewport: all five action buttons and the card's bottom
edge are visible above the home indicator. Ship this on its own — it restores
button triage, which is currently broken.

---

## Phase 1 — Tap the card to open details

Make the promise in the footer true. Do it inside `bindSwipeDrag`'s `finish()`
(`template.html:2813-2822`) rather than adding a separate `click` listener —
that way a drag can never also fire a tap:

- In `finish()`, when `swipeDrag.locked === null` (never passed the 10px
  axis-lock threshold) and the press lasted < 350ms, call `swipeDecide(0)` and
  return.
- `pointerdown` already ignores `a,button,select,input` targets
  (`template.html:2793`), so controls inside the card keep working.
- Once Phase 2 adds a scroll container, a scroll gesture locks to `'y'` and is
  therefore not a tap — no extra guard needed.
- Keep the footer text accurate; after this it is correct.

---

## Phase 2 — Scrollable body, fixed chrome

Restructure `_swipeCardHtmlGen` (`template.html:2640`) into three regions inside
the existing flex column:

| Region | Class | Sizing |
|---|---|---|
| Company/role, badges, pills (always visible) | `.swipe-head`, `.swipe-pills` | `flex:0 0 auto` |
| Everything else (new) | `.swipe-body` | `flex:1; min-height:0; overflow-y:auto` |
| Footer hint | `.swipe-footer` | `flex:0 0 auto` |

New CSS:

```
.swipe-body{flex:1;min-height:0;overflow-y:auto;overscroll-behavior:contain;
  -webkit-overflow-scrolling:touch;display:flex;flex-direction:column;gap:8px}
```

- Delete `display:-webkit-box` / `-webkit-line-clamp` / `-webkit-box-orient`
  from `.swipe-summary` (bug 2) and the `.slice(0, 320)` at line 2669 (bug 3).
  Render the whole `jd_text`.
- `overscroll-behavior:contain` stops scroll chaining into `.swipe-layer`.

**Gesture interplay — no handler change required.** `bindSwipeDrag`
(`template.html:2798-2812`) axis-locks after 10px and returns early unless the
lock is `'x'`; a native scroll fires `pointercancel` → `finish()` → `unpaint()`.
Verify: scrolling the body never translates the card, and a horizontal swipe
started inside the body still decides.

---

## Phase 3 — Content: what fills the body, in order

All from fields that already exist. Render a block only when its field is
present; never emit an empty heading.

1. **Insight strip** — `swipeInsights(l)`, see Phase 4.
2. **Why it matches** — reuse `jobMatchWhyHtml(l)` (`template.html:2369`):
   `semantic_match.matched` / `.gaps`.
3. **Key requirements** — raise from `.slice(0,3)` to all of
   `ad_meta.key_requirements`, and drop the 50-char truncation now that the body
   scrolls. **Filter the header artifact**: real records carry entries like
   `"Key requirements needed to apply:"` and `"The successful candidate will
   have the following experience, skills and attributes:"` as element 0 — drop
   entries ending in `:`.
4. **Full ad text.** `jdBlockHtml(l)` (`template.html:2315`) already renders the
   whole `jd_text` with meta pills, word count and copy buttons — but inside a
   collapsed `<details>` with a 260px scroll cap, which is wrong for the swipe
   card. Render the ad text **expanded inline** in `.swipe-body` (the body is
   already the scroll container after Phase 2); reuse `jdBlockHtml`'s copy
   buttons if useful. *Optional polish:* parse `jd_text` into headed sections
   instead of one blob.
   Real ads use short heading lines (`SKILLS & EXPERIENCE`, `WHAT YOU'LL GET`,
   `About the Role`, `About You`, `What We Can Offer You`, `How to Apply`,
   `Other Relevant Information`). Heuristic: a line < 60 chars that does not end
   in `.` and is all-caps or title-case starts a section; following lines are
   its content; lines starting with `-` become list items; no heading match →
   plain paragraphs. Put this in `jdSectionsHtml(l)` beside the other `job*Html`
   renderers (`template.html:2343-2392`) so the queue cards can reuse it.
   De-prioritise or collapse `How to Apply` and EEO boilerplate.
5. **Facts strip** — reuse `jobExtraFactsHtml(l)` (`template.html:2381`): level
   signal, work arrangement, contact email, posted date, ATS platform,
   relevance score.
6. **Risks** — `knockout_warning` (existing `.swipe-warning`), `pool_warning`,
   `gaps`, `is_agency` / `ad_meta.agency_signal`, `archived_reason`.
7. **Application intel** — `semantic_match.file_hint`, `.resume_format`,
   `.docx_preferred`, `ats_platform`, `outreach_hint`.
8. **Empty state** (the 59 listings with no ad body): show one muted line —
   `No ad text captured — open the ad to read it` — plus whatever of 1/2/5/6
   exists. Never leave the body blank.

Section headings should stay subordinate to the card title: `font-size:11px`,
`color:var(--mut)`, uppercase, `letter-spacing:.04em`.

---

## Phase 4 — `swipeInsights(l)`: derived, never generated

Add `function swipeInsights(l)` returning a chip row. **Hard constraint from
`AGENTS.md` §7: every chip must be a reformatting of an existing field. No LLM
text, no estimates, no invented company facts.** Omit a chip when its field is
absent.

- `channel_type === 'direct'` → `🏛️ Direct employer — better screen rate`
- `pool_warning` → `📈 High applicant pool` (full warning in `title`)
- `is_agency` or `ad_meta.agency_signal` → `🤝 Agency-posted`
- `closes` within 5 days → `⏳ Closes in Nd` (bad), else `⏳ Closes <date>`
- `posted` → `🆕 Posted Nd ago` (reuse an existing date helper; don't add one)
- `semantic_match.breakdown` → strongest component, e.g.
  `🎯 80% — strongest: title alignment`
- `semantic_match.knockout_count > 0` → `🚫 N knockout(s)`
- `semantic_match.docx_preferred` → `📄 Send DOCX` (`file_hint` in `title`)
- `ad_meta.work_arrangement` → `🏠 hybrid` / `🏢 on site`
- `priority_tier === 1` → `⭐ Tier 1`

**Out of scope:** an LLM-written company/role blurb. That needs a new pipeline
field with provenance and a fabrication guard — do not add it here.

---

## Phase 5 — The queue is a list again; the deck opens only on demand

This is bug 5. It is independent of the card work and is the phase that fixes
goals 3 and 4.

**Delete the mobile deck route, don't just gate it.** The queue view already
works on a phone: the `@media(max-width:768px)` block at
`template.html:470-474` stacks `.q-compact-main` / `.q-compact-side` and widens
the action buttons, and the compact card already renders `jobSummaryHtml`,
`jobKeyReqHtml`, `jobMatchWhyHtml`, `jdBlockHtml`, knockout and pool warnings,
pay/type/location/fit pills, prep progress and the five action buttons
(`template.html:3918-3970`). There is nothing to replace it with.

1. **`render()` (`template.html:4961-4965`)** — remove the
   `tab === 'queue' && mobileDeck` branch entirely. Every tab, every width,
   renders through the normal view map. All three folders (Queue / Matched /
   Rejected) then work on mobile via the existing folder bar
   (`template.html:3840-3843`).
2. **Delete `viewQueueMobile()` (`template.html:3798-3815`)** — it becomes dead
   code. Its `setTimeout(() => openSwipeDeck(), 50)` is the auto-open the user
   is asking to remove; nothing else in it is worth keeping (the counters it
   showed are already in the folder bar labels). No test references it —
   verified with `grep -rn "viewQueueMobile\|mobileDeck" tests/`.
3. **The only ways into the deck** are then the two existing explicit controls:
   the toolbar `👆 Swipe` button (`aria-label="Open swipe view"`) and the
   phone-only `.swipe-fab` (`template.html:2705-2714`, shown under
   `@media (max-width:820px)`). Both call `openSwipeDeck()` directly. Leave them
   as they are.
4. **`mobileDeck` (`template.html:1383-1384`)** — after step 1 its only consumer
   is gone. Either delete the variable and its `matchMedia` listener, or keep it
   solely for step 5. Do not leave an unused listener that calls `render()`.
5. **Tapping a job shows the detailed card.** `selectQueueCard(i, ev)`
   (`template.html:3503-3508`) only sets `sel = i` and re-renders — it
   highlights but never expands. In `card(l, i)` (`template.html:3901`), render
   the **detailed** branch for the selected card even when `qCompact` is on:
   gate the `if (qCompact)` branch on `i !== sel`. One tap then expands that row
   into the full card (ATS platform, match % with its glass-box tooltip, DOCX
   advice, freshness, apply link, ABN check, closes date, resume file, outreach
   target, `jobExtraFactsHtml`), and tapping another row collapses it again.
   This reuses existing state and the existing `.sel` styling — no new flag.
   Note `selectQueueCard` returns early when `sel === i`, so a second tap on the
   same card currently does nothing; make it toggle back to compact if you want
   collapse-on-retap.
6. **Make the Matched folder reachable from the deck.** After a right swipe the
   toast is the only pointer to it. Add a `💚 Matched (N)` button to the deck's
   done-state (`template.html:2738-2745`) that closes the deck and sets
   `qFolder = 'matched'`, so finishing a deck leads somewhere useful.

---

## Phase 6 — Keep the deck fast

- `swipeCardHtml(l)` memoises by `l.id` (`template.html:2674-2685`), so section
  parsing runs once per card. Keep the 50-entry cap.
- The N+2 peek cards (`template.html:2759-2760`) are `opacity:.5` and
  `aria-hidden` — they must not pay for section parsing. Add a `lite` parameter:
  `swipeCardHtml(l, true)` renders head + pills only, with memo key
  `id + ':lite'`. Pass `true` for both peeks.

---

## Verification

From the repo root (no `.venv` in this environment; system `python3` has
`cryptography`):

```
python3 scripts/dev.py build
python3 scripts/dev.py check
python3 scripts/dev.py test
```

`build` regenerates `app/command_center.html` and the encrypted
`app/protected/index.html`.
`test_swipe_deck.py::test_built_dashboard_contains_the_deck` is the drift guard
that fails if the template changed without a build.

### Tests to add/update in `tests/unit/test_swipe_deck.py`

- `height:100dvh` is gone from `.swipe-card`; `.swipe-body` exists with
  `overflow-y:auto` + `overscroll-behavior`.
- `-webkit-line-clamp` no longer appears on `.swipe-summary`.
- A tap path exists: `finish()` calls `swipeDecide(0)` when no axis lock was
  taken.
- `function swipeInsights` and `function jdSectionsHtml` are defined and called
  from `_swipeCardHtmlGen`; `jd_text` is rendered without `.slice(0, 320)`.
- Requirement header artifacts are filtered.
- Peek cards request the lite variant.
- **No auto-open:** `viewQueueMobile` and the `tab === 'queue' && mobileDeck`
  branch are gone, and `openSwipeDeck()` is reachable only from the two explicit
  controls. Assert `setTimeout(() => openSwipeDeck` appears nowhere in the
  template, and that the FAB + `aria-label="Open swipe view"` button survive.
- Selected queue cards render the detailed branch (`i !== sel` gate on
  `if (qCompact)`).

`tests/unit/test_job_cards.py` asserts `jobExtraFactsHtml(l)` appears ≥2 times —
adding a deck call keeps that green.

### Manual checks on a phone-width viewport

1. All five action buttons are visible; the card's bottom edge sits above them.
2. Tapping the card opens the details sheet; tapping a button inside the card
   does not.
3. A long ad fills the body and scrolls; one of the 59 ad-less listings shows
   the empty-state line, not a blank card.
4. Vertical scroll never translates the card; a horizontal swipe started inside
   the body still rejects/matches.
5. Opening the Queue tab on a phone shows a **list**, not the deck. The deck
   appears only after pressing `👆 Swipe`, and closing it returns to the list
   and stays there.
6. Tapping a job in the list expands it to the detailed card (ad text, match
   tooltip, apply link, actions); tapping another collapses it.
7. `💚 Matched` shows those jobs as normal cards with ad text and actions.
8. Advancing the deck is still instant.

---

## Order of work

Phase 0 and Phase 5 first — they are the two "the app is unusable on a phone"
fixes (no action buttons; no job list) and both are small and self-contained.
Then Phase 1 → Phase 2 → verify gestures → Phase 3 → Phase 4 → Phase 6 → tests →
`build` / `check` / `test`.

Commit per phase; every phase is independently shippable.
