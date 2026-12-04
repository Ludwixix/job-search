# Command Center V2 — Release notes

**Version:** 2.0.0 · **Date:** 2026-12-04 · **Status:** deployed to Netlify + GitHub Pages

## Highlights

### 1. New design system
- Tokenised palette with **light and dark themes** (persisted in `localStorage`, defaults to
  `prefers-color-scheme`) and a one-click toggle in the header.
- Gradient accents, elevation scale, calmer surface hierarchy, tighter type.
- Job cards carry a **track-coloured rail** (cyan/violet for Track A, green/amber for Track B),
  lift on hover, and a clear selected state.
- **Segmented navigation** with an active underline indicator; buttons and badges now share
  one geometry across the whole app.
- `prefers-reduced-motion` respected; focus rings and aria labels retained.

### 2. Scrapers: correct, de-duplicated, evidence-based
- **One card per job** — `scripts/dedupe.py` merges the same role seen on SEEK, LinkedIn and
  alert emails; the most direct apply URL wins and alternates are kept in `also_seen_on`.
- **Honest pay parsing** — `scripts/pay_parse.py` handles `$33.05/hr`, `per hour`, `p/h`,
  ranges, and refuses to treat `$65,000 + super` as hourly. Only a *stated* sub-floor rate
  is dropped.
- **`scripts/verify_ads.py`** — re-checks stale listings and archives only on positive
  evidence (404/410/closed page). A 403, 429 or timeout is "unknown", never a deletion.

### 3. Application tracker
- `job_cli.py due` — applied ≥ 7 days with no follow-up logged (`--days`, `--format json`).
- `job_cli.py stale` — applied ≥ 21 days, still no response (ghost risk).
- Both are pure functions with tests, so they can drive automation later.

### 4. Prepare Application (one click, human submits)
- Every card has **⚡ Prepare**: generates/attaches the docs, lists every portal field with
  per-field copy, opens the ad, and logs the submission when you click **✓ I submitted it**.
- Track B is gated (409 on the API, local confirm on the static/Netlify build).

### 5. Engineering hygiene
- `scripts/dev.py` — `doctor`, `build`, `check`, `test`, `clean`.
- Test runs no longer modify `app/command_center.html` or `app/protected/index.html`.
- CI workflow runs byte-compilation and the fast unit suite on every push/PR.

## Upgrade notes

- No data migration: `data/listings.json` and `applications.jsonl` are unchanged in shape
  (new optional fields: `also_seen_on`).
- Theme choice is per-device (`localStorage: jcc.theme`).
- Netlify skips commits whose message contains `[skip ci]`; after an auto-scout commit,
  push any commit (or use the deploy trigger) to refresh the hosted copy.

## Verification

- Unit suite **183 passed / 23 subtests**; headless UI suite passes with zero JS errors.
- `guardrail_check` OK (forbidden-token scan, PDFs, encrypted bundle).
- Netlify bundle hash == committed `app/protected/index.html`; Pages workflow succeeded.

## Known limitations

- Portal forms are not auto-filled or auto-submitted (policy: human clicks Submit).
- `POST /api/apply/prepare` is local-server only today; the hosted build degrades to the
  answer-bank sheet.
- Hosted passphrase is still short — rotate before sharing the link more widely.
