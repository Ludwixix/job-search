# V2 Audit — Command Center

_Date: 2026-12-04 · Scope: pipeline, scrapers, tracker, UI, delivery, security_

## 1. Snapshot

| Area | State at audit |
|---|---|
| Listings | 326 tracked · 13 ready PDFs · enrichment guarantees all required fields |
| Applications | 16 active · 3 ghost-risk (48–50d) · 0 overdue follow-ups |
| Delivery | Netlify (Blobs + functions) and GitHub Pages, both AES-GCM encrypted |
| Tests | 183 unit tests + 23 subtests, headless-Chrome UI suite |
| Tooling | `scripts/dev.py` (doctor/build/check/test/clean), CI on push/PR |

## 2. Findings and disposition

| # | Severity | Finding | Disposition |
|---|---|---|---|
| 1 | **High** | `test_m1_pipeline` rebuilt `app/command_center.html` **and** `protected/index.html` in the repo, leaving the tree dirty on every test run | **Fixed** — artifacts snapshotted and restored in `tearDownClass`; verified hash-identical after a run |
| 2 | **High** | Only SEEK/multi sources archived on evidence; alert-sourced rows aged out blind, so live ads disappeared and dead ads lingered | **Fixed** — `scripts/verify_ads.py` (404/410/closed markers → archive; 200 → bump `last_verified`; 403/429/timeout → untouched) |
| 3 | **High** | Duplicate jobs across SEEK/LinkedIn/alerts created separate cards with fragments of the ad | **Fixed** — `scripts/dedupe.py` absorbs duplicates, keeps the most direct URL, records `also_seen_on` |
| 4 | **High** | Pay-floor regexes differed per scraper and mis-read annual salaries as hourly | **Fixed** — `scripts/pay_parse.py`; unknown/annual pay is never dropped |
| 5 | **Medium** | No tracker surface for "due" or "ghost risk" outside the dashboard | **Fixed** — `job_cli.py due` / `stale` (+ pure helpers) |
| 6 | **Medium** | UI had a single hard-coded dark palette, no theme support, weak depth hierarchy | **Fixed** — V2 design layer: tokens, light/dark theme (persisted + `prefers-color-scheme`), track rails, segmented nav, unified buttons/badges, reduced-motion support |
| 7 | **Medium** | Bot commits carry `[skip ci]`, so Netlify silently skipped deploys after auto-scout refreshes | **Mitigated** — deploy-trigger commit; documented in the release notes |
| 8 | **Medium** | Hosted passphrase is 6 characters | **Open** — `dev.py doctor` warns; needs Sam's call to rotate before wider sharing |
| 9 | **Low** | `POST /api/apply/prepare` exists only on the local Python server | **Open** — deployed UI falls back to the answer-bank sheet with a local Track B confirm |
| 10 | **Low** | Bundle is 5.5 MB HTML / 7.4 MB encrypted (embedded PDFs) | **Open** — acceptable for a private dashboard; candidate for lazy PDF loading |
| 11 | **Low** | No automated accessibility audit (axe/Lighthouse) in CI | **Open** — manual checks only (focus rings, reduced motion, aria labels) |
| 12 | **Low** | Follow-up cadence is a single 7-day rule; no per-channel SLA | **Open** — `due --days` is configurable today |

## 3. What V2 delivers

- **Design system:** tokenised palette (dark + light), gradient accents, elevation scale,
  track-coloured rails on job cards, segmented navigation with an active indicator,
  unified control geometry, calmer surfaces, and a theme toggle that remembers the choice.
- **Pipeline correctness:** one card per job, honest pay parsing, evidence-based archiving.
- **Tracker:** `due` and `stale` commands with JSON output for automation.
- **Engineering hygiene:** a test run no longer dirties generated artifacts; CI covers the
  fast suite; `dev.py doctor` catches environment drift before it wastes a session.

## 4. Residual risks

1. **Automated application submission remains out of scope** by policy — the pipeline
   prepares everything and stops before Submit (see `docs/auto_apply_feasibility.md`).
2. **Scraper fragility is inherent**: markup and bot policy change without notice. All
   fetch paths fail soft, and archiving requires positive evidence.
3. **Search coverage depends on quotas**: SEEK/LinkedIn rate limits cap daily volume;
   alert emails and manual links remain the sanctioned fallback.

## 5. Verification performed

- Unit suite, guardrails, `dev.py doctor`, headless UI load (zero JS errors)
- Artefact hash comparison before/after the M1 suite (unchanged)
- Netlify and Pages bundles fetched and hash-compared against the built file
- Live `job_cli.py due` / `stale` output reviewed against real pipeline data
