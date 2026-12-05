# V3 fix list — site-down root cause + Phase A/B defects

**Written:** 2026-12-05 · **Against commit:** `3c936e8` · **Status:** Fix 1 is urgent, site is down

All line numbers are as of `3c936e8`. **Fix 1 deletes a line, so every reference
below it shifts up by one** — re-grep rather than trusting the number after you
ship fix 1.

---

## 0. Facts established before writing this list

Verified, not inferred:

- The built artifact has **exactly two** inline `<script>` blocks (386 bytes and
  5,853,500 bytes). `node --check` on the large one fails with
  `SyntaxError: Unexpected token '}'`.
- Deleting the single stray brace makes `node --check` pass clean over the whole
  script. **There are no other syntax errors.**
- The deployed `app/protected/index.html` **decrypts with `sam989` and matches
  `app/command_center.html` byte-for-byte** (ignoring the `generated` clock).
  Deployment is healthy; the artifact itself is what is broken. Netlify publishes
  only `app/protected/index.html` (`netlify.toml` `command`), so any template fix
  must be followed by `encrypt_page.py` or it will not reach the live site.
- `data/.jcc_passphrase` is gitignored (`.gitignore:2`) and untracked. It
  contains the passphrase and must stay that way.
- Of 355 listings in the built state, **0** carry `steps` and **0** carry
  `prep_time_est`.
- `next_action_at` and `blocked_reason` are read **0 times** in
  `app/template.html`.
- `step()` writes `e.steps[k] = true` — a boolean, not a timestamp.
- The only step keys written anywhere in the client are `open`, `resume`,
  `cover`, `outreach`. Never `prepare`, `review`, or `submit`.

---

## Fix 1 — P0: delete the stray brace (the site is down because of this)

`app/template.html:2457`

```js
2455    return chips.length ? `<div style="display:flex;gap:4px;flex-wrap:wrap">${chips.join('')}</div>` : '';
2456  }
2457  }     ← stray. Delete this line.
2458
2459  function cardQuickChips(l) {
```

Line 2456 already closes `swipeInsights()`. Line 2457 is an extra brace at the
top level of the script.

**Effect:** the entire 5.8 MB inline `<script>` fails to parse, so not one line
of it runs — no `S`, no `render()`, no event handlers. The browser paints the
static HTML shell and the page appears to have no data. This is the reported
symptom.

**Introduced in:** `8056615` *fix(swipe): implement 6-phase card density + mobile
routing refactor*. Live ever since. The two fixes applied after it —
`db0f721` (`fuCtx` scope) and `6cf30c5` (follow-up modal CSS) — were both real
bugs but neither was the cause, which is why the site never recovered.

**Do this one on its own commit, verify, and deploy before touching anything
else.**

Verification:

```
python3 scripts/dev.py build
python3 scripts/encrypt_page.py          # only if build reported "unchanged"
python3 -m pytest tests/unit -q --ignore=tests/unit/test_m3_ui.py
```

Then confirm the script parses *and* that the encrypted artifact matches — the
extraction + `node --check` + decrypt-and-compare used to find this bug is
written up in fix 2; use it here too.

---

## Fix 2 — P0: gate the build on a JS syntax check

This shipped twice undetected. The reason:

- `scripts/dev.py:253` passes `--ignore=tests/unit/test_m3_ui.py`.
- That file's 11 tests **skip anyway** (no browser available).
- So the 226 "passing" tests never execute a single line of page JS, and nothing
  in `build` or `check` parses the output.

Add to `scripts/dev.py` (both `build` and `check`), or as a unit test:

1. Read the built `app/command_center.html`.
2. Extract every inline `<script>` block (those without a `src=` attribute).
3. Write each to a temp file and run `node --check` on it.
4. Fail the build on any non-zero exit, printing node's message verbatim.

`node` is already a hard dependency — `dev.py check` reports
`PASS node — /usr/local/bin/node`.

A regex that works on this artifact:

```python
re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', html, re.S)
```

Also worth adding as a separate test: the encrypted artifact decrypts with the
local passphrase and matches `command_center.html` modulo the `generated` stamp.
`tests/unit/test_m1_pipeline.py::test_encryption_roundtrip_sam989` already does
this — **do not dismiss it as a stale snapshot when it fails.** It failing means
the encrypted page and the plain page disagree, which means the live site is
serving something other than what was built.

---

Everything below is pre-existing Phase A/B breakage that the syntax error was
masking. None of it is why the site is down. Do it after the site is back up,
one commit per fix.

---

## Fix 3 — Phase A progress bar can never exceed 1/4

`calcProgress()` (`app/template.html:2626`) counts:

```js
const stepOrder = ['open', 'prepare', 'review', 'submit'];
```

But `step()` (`:2672`) is only ever called with `open`, `resume`, `cover`,
`outreach`. `prepare`, `review` and `submit` are never written by anything.

So the bar reads **1/4 · 25%** forever, regardless of how much prep is done.

Pick one:

- **(a)** Change `stepOrder` to the keys the app actually writes
  (`open`, `resume`, `cover`, `outreach`) — smallest change, makes the bar
  truthful immediately.
- **(b)** Keep the 4-step model and add the UI that writes `prepare` / `review` /
  `submit`, wiring them to the existing Prepare / PDF-review / Applied buttons.

Do not ship half of (b).

---

## Fix 4 — Two contradictory progress bars in the same card

`stepProgressHtml(l)` was inserted alongside the pre-existing `.q-prog-row` bar:

- compact card: `:4139` (new) and `:4157` (existing)
- detailed card: `:4220` (new) and `:4221` (existing)

The existing bar uses the real step keys, the new one uses the Phase A keys, so
they display different numbers for the same job, stacked.

Remove one. If fix 3(a) is taken, `stepProgressHtml` becomes redundant with
`.q-prog-row` — delete `stepProgressHtml` and its two callsites, keeping only
the time estimate if that is worth preserving.

---

## Fix 5 — The 🔔 follow-up badge can never render

`daysSinceSubmit()` (`:2646`) returns `null` unless `steps.submit` is set:

```js
if (!steps.submit) return null;
```

Nothing in the client writes `steps.submit`. `submitted()` (`:3220`) sets
`applied_at`, `status`, `channel`, `company`, `role`, `resume_variant`, `url`,
`dirty`, `updated_at` — and no `steps` key.

So `followUpBadgeHtml()` always returns `''`, and the entire Phase B modal,
templates and logging are unreachable from the UI.

Second, independent defect in the same path: `step()` stores `true`, not a
timestamp. If `submit` ever were written via `step()`, then
`new Date(true)` → `new Date(1)` → 1 ms after the epoch → ~20,790 days, so
`days >= 30` is always true and **every badge renders permanently red/urgent**.

Fix both:

1. Make `step()` store an ISO timestamp (`new Date().toISOString()`) instead of
   `true`. `calcProgress()` only tests truthiness, so it keeps working — but
   check every other `steps[...]` reader before changing this.
2. Have `submitted()` record `steps.submit` with that timestamp.
3. Prefer reading `applied_at` in `daysSinceSubmit()` as a fallback — it already
   exists on every applied record and already carries a real date.

---

## Fix 6 — Build-time Phase A/B fields are dead data

`scripts/build_dashboard.py:667-700` iterates `active` — i.e. the records from
`data/applications.jsonl` — and initialises:

`steps`, `prep_time_est`, `blocked_reason`, `next_action_at`, `followed_up_at`,
`follow_up_history`, `follow_up_windows`

But the queue card renderers read these off **listing** objects:

- `stepProgressHtml(l)` reads `l.prep_time_est` (`:2633`)
- `daysSinceSubmit(l)` reads `l.steps` (`:2648`)

Listings never receive these fields — confirmed, 0 of 355. So
`l.prep_time_est || 20` always falls through and every card shows a hardcoded
"est. 20 min". The 25-vs-15 channel logic in the build has no effect on anything.

`next_action_at` and `blocked_reason` are never read anywhere in the template at
all.

Decide which object owns these fields:

- If the **listing** owns them, move the initialisation into the listing loop in
  `build_dashboard.py` so the renderers find them; or
- if the **application** owns them, have the renderers look the application up by
  `'L:' + l.id` instead of reading the listing.

Then either consume `next_action_at` and `blocked_reason` in the UI, or delete
them from the build. Do not leave fields that are written and never read.

---

## Fix 7 — Render-time mutation of persisted state

`getSteps()` (`:2621`) calls `o('L:' + l.id)`. `o()` (`:1291`) **creates** the
record as a side effect:

```js
const o = id => {
  if (!ov[id] || typeof ov[id] !== 'object' || Array.isArray(ov[id])) ov[id] = { steps: {} };
  return ov[id];
};
```

`stepProgressHtml()` runs for every card on every render, so merely opening the
Queue tab fabricates an `ov['L:<id>']` record for all 355 listings. Those records
then persist to localStorage on the next `save()`.

This matters because several code paths treat "has an `ov` record" as meaningful
state:

- `isHidden` (`:1440`)
- `catOf` (`:1444`)
- the `allActive()` filters (`:1318`, `:1329`)

Fix: read-only helpers must never call `o()`. Use `ov['L:' + l.id] || {}` in
`getSteps()`. Audit for any other read path that reaches `o()`.

Consider also adding a one-off cleanup that drops `ov` entries whose only content
is an empty `steps` object, so existing users shed the junk that has already been
written.

---

## Fix 8 — `submitFollowUp()` can silently discard the write

`:2735`

```js
const a = ov['L:' + fuCtx.listingId] || {};
...
a.follow_up_history.push(...)
a.followed_up_at.push(...)
save();
```

When no override record exists, `a` is a fresh detached object. The pushes land
on it, `save()` writes `ov` without them, and the follow-up vanishes with no
error.

Use `o('L:' + fuCtx.listingId)`, which is what `submitted()` correctly does at
`:3224`.

The same `|| {}` read-then-mutate shape appears at `:2647`, `:2662` and `:2697` —
those are read-only so they are fine as-is, but do not copy the pattern into a
writer.

---

## Order of work

1. **Fix 1** alone → build → encrypt → verify decrypt matches → push → confirm
   live site loads with data. Nothing else goes in this commit.
2. **Fix 2** → the guard that stops this recurring.
3. Then 3 + 4 together (they are the same surface), then 5, 6, 7, 8 — one commit
   each.

## Verification for every commit

```
python3 scripts/dev.py build
python3 scripts/dev.py check
python3 scripts/dev.py test
```

Plus, until fix 2 lands, manually: extract the inline scripts from
`app/command_center.html` and `node --check` each one. A green test suite does
**not** currently mean the page runs.

After any template change, confirm `app/protected/index.html` was regenerated —
`dev.py build` skips the re-encrypt when it decides the page is "unchanged", so
check the artifact timestamp or run `scripts/encrypt_page.py` explicitly.
