# Reference review: `Ludwixix/job-dashboard`

_Date: 2026-12-04 · Source: github.com/Ludwixix/job-dashboard (branch `master`, shallow clone)_

Purpose: mine the reference monorepo for parts worth porting into this repo.
Python-only where possible; React/Vite components were read for ideas, not copied.

## What the reference is

Polyglot monorepo: Python `job_dashboard` backend, multi-provider scrapers
(SEEK, Indeed, LinkedIn, Jora, RemoteOK, APM/Apify), SQLite/WAL persistence,
APScheduler, and a Vite + React SPA with Kanban pipeline, document generator,
"psychology profiler" and settings panels. Deployed to Cloud Run.

## Ported (this repo)

| Ported idea | Where it landed | Why it matters |
|---|---|---|
| Universal Schema.org `JobPosting` extraction | `scripts/jsonld.py`, used by `fetch_ads_backfill.fetch_generic_url` | Many careers pages (Greenhouse, Lever, company sites) embed `application/ld+json`. It yields clean ad text, salary, location and closing date with no per-site selectors. |
| URL canonicalisation for de-duplication | `dedupe.clean_url` | Strips `utm_*`, `fbclid`, `ref`, `source`, fragments. Same ad with different tracking params now collapses to one card. |
| Title normalisation noise list | `dedupe.norm_title` | Drops parentheticals and "Immediate Start / Urgent / Contract / Full Time / Hybrid / Remote", so the same role from two boards matches. |
| Merge policy: longest description wins; tags union | `dedupe.absorb` | Previously we only filled *empty* fields; a short teaser could beat a full ad. |
| Retry / `Retry-After` / per-domain cooldown | `scripts/resilient_http.py`, wired into `seek_scraper`, `multi_scraper`, `verify_ads` | Honours what the server asks for, cools a whole domain after a 403/429, never retries 404/410, and never spins during the wait. |
| Canonical-URL duplicate check | `dedupe.duplicate_of` | Two sources pointing at the same ad URL merge even if company formatting differs. |

Tests: `test_jsonld.py` (5), `test_resilient_http.py` (8), 4 new cases in `test_dedupe.py`.

## Deliberately NOT ported

| Reference feature | Why not |
|---|---|
| Rotating browser profiles, aligned Client Hints, "stealth" headers to beat Cloudflare/WAF | Anti-bot evasion. Prohibited by AGENTS.md §7 and reference §7.4; it also risks the accounts the pipeline relies on. |
| Apify residential-proxy failover (Jora/SEEK fallbacks) | Paid third-party proxy hopping — same evasion problem, plus a credential and cost dependency. |
| `JoraSource` native scraping | Depends on that proxy/session stack and `bs4`. Our Jora coverage stays via sanctioned alert emails (`alert_parser.py`). |
| React/Vite SPA components (`ApplicationPipeline`, `GeneratorModal`, etc.) | Different runtime. Their *ideas* (stage bucketing by status keyword, URL-state filters, lazy modals) are already reflected in our single-file dashboard. |
| Client-side jsPDF resume rendering | Our PDFs are rendered server-side by Chrome at A4 with ATS checks; adding a second renderer would fork the source of truth. Their section-detection heuristics are already covered by our markdown → HTML pipeline and validators. |
| "AI psychology profiler", agent/autopilot panels | Not needed for the current goals; more surface than value. |

## Resume makers: reference vs ours

The reference's `docs/Resume_Optimization.md` argues for single-column parsing,
metric-led bullets, anti-fluff language, a "swappability test" cover letter, and
Boolean-friendly LinkedIn headlines.

We already enforce most of it deterministically:

- `scripts/text_quality.py::eradicate_fluff` removes "results-driven / detail-oriented / team player" phrasing.
- `bespoke_docs.SLOP_PATTERNS` rejects "I am writing to apply", "passionate about", "proven track record", "responsible for" and similar.
- `validate_classified` enforces single-column (no markdown tables), top-quarter contact + work rights, metric attribution per employer, year-only dates, AU spelling, and cover-letter length.
- `analyze_alignment` reports company/JD alignment (`company_in_cover`, ATS audit).

Net: no code taken from the reference for resumes; the gap was already closed
by earlier work. One idea worth revisiting later is their **swappability test** as
an explicit gate (cover letter must break if the company name is swapped), which
needs a careful definition before it can be automated without false rejections.

## Net effect

- Fewer duplicate cards, with the best ad text retained.
- Better ad-body coverage for non-SEEK sources (JSON-LD).
- Scrapers that back off when a site says "slow down", instead of retrying blindly.
- Nothing added that evades a block, a CAPTCHA or a login.
