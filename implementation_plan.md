# Implementation Plan

## [Overview]
Modernise the entire Job Command Center end-to-end — a typed, framework-driven front-end with a real build step, a unified and dependency-upgraded scraping/ingestion pipeline, persisted suitability metadata, a FastAPI backend, and a single canonical resume/cover generator — while preserving every current distribution mode (offline `file://`, local Python server, Netlify Blobs, Google Drive/GAS static copy) and the guardrail system.

This repo is a mature, pure-stdlib Python + single-file-HTML system (14k LOC Python, a 3,619-line inline `app/template.html`). The modernisation is a **strangler-fig migration**, not a rewrite-in-place: each phase must ship a working, guardrail-clean `app/command_center.html`. The single most important invariant is that the built dashboard stays a **self-contained, portable HTML file** (inline JS/CSS + injected `S` state JSON + base64 `PDFS`), because it is opened offline, pushed to Google Drive, served by a GAS web app, and deployed to Netlify. Modern tooling is therefore required to *compile down* to that single file (`vite-plugin-singlefile`), not to introduce a server-rendered or multi-asset app.

Context that drives the plan:
- **Split-brain ingestion**: only `scripts/job_scout.py` classifies/scores candidates. `seek_scraper.py`, `multi_scraper.py`, `alert_parser.py`, `adzuna_scraper.py` append raw rows. Audit of `data/listings.json`: **213/289 listings have `track: null`**, only 76 have `fit`, 46 `relevance_score`, 0 persist `semantic_match`.
- **Suitability ignores the JD**: `semantic_matcher.score_listing_semantic()` scores a small metadata blob, not the stored `description`, though 277/289 listings have a 400+ char ad body + `ad_meta`.
- **Metadata gaps**: only 4/289 have a parsed `closes` date (`ad_meta.closes_text` is never promoted to ISO), so closing-soon urgency is largely dead.
- **Two divergent resume engines**: Python `scripts/bespoke_docs.py` (rich validation + recruiter loop) vs TS `netlify/functions/bespoke-worker-background.mts` (different prompts/limits).
- **Resume engine failing in production (sample from `GET /api/bespoke/status`, Netlify path)**: (a) **stuck `generating`** jobs with no terminal state — e.g. starts `03:05:55` and `01:08:22` (hours old); the Netlify background worker has no stale-recovery and a timed-out/killed function never writes a terminal record (the Python engine *does* recover via `STALE_JOB_SECONDS`); (b) **recruiter reviewer false positives** driving `pending_approval` at 58/100: flagging genuinely-held **ACMA/White Card** as "fabrication", flagging the **ad-derived headline title** (which the writer prompt *requires*) as an invented job title, calling plain `linkedin.com/in/sam-ludwig | github.com/Ludwixix` "raw markdown links", and reading the **year-only end date "2021–2026"** as employment through Dec 2026 vs the May 2026 gap start; (c) **genuine defects**: an invented "Confined Space" skill, a single-employer 660k metric aggregated across the whole career, and AI slop ("resonates deeply with me"); (d) **over-generation for Track B** casual roles (mail sorter, pick-packer). This makes resume-creation correctness the highest-urgency part of the work.
- **Single-file UI with ad-hoc globals** (`ov`, `S`, `tab`, `sel`, `qf`…), no component model, no type safety, no state isolation.
- **Targeted email job ads don't become real job cards**: Sam receives a high volume of targeted job ads by email (LinkedIn/SEEK/Indeed/Jora/Adzuna/recruiter/company alerts). `alert_parser.py` and `job_scout.fetch_gmail_alert_candidates()` already read Gmail (read-only), but parsed email rows bypass ingestion. Audit: **68 email-alert listings exist and 0 have `track`, 0 have `fit`** (58 have a description). They therefore render as partial cards and vanish from Track A/B filters. `source` is empty on 243/289 rows, and `gmail_scan.py`/`job_scout` call bare `gmail` even though the CLI lives at `~/.gemini/antigravity/bin/gmail`. This capability must be promoted to a first-class, classified, deduplicated source.

Hard constraints (must hold in every phase):
1. `app/command_center.html` remains ONE file containing the `/*__STATE_START__*/…/*__STATE_END__*/` and `/*__PDFS__*/{…}` markers; `scripts/build_dashboard.py` and `scripts/guardrail_check.py` keep working unchanged in contract.
2. `guardrail_check.validate_all()` returns `[]`; forbidden-token redaction (`build_dashboard.redact_forbidden_ad_text`) is retained; `data/listings.json` keeps original ad text (redaction only applies to the embedded/served copy).
3. AGENTS.md Section 7 safety: read-only Gmail, no CAPTCHA/bot-detection evasion, respect robots.txt, no secrets/tokens in data or output.
4. Secrets stay out of the repo (`data/.openrouter_key`, `data/.adzuna_key`, `data/.jcc_passphrase`).
5. All four serving modes keep working: `file://` open, `python app/server.py`, Netlify functions, Drive/GAS static.

## [Types]
Introduce a single data contract authored once in Python (Pydantic v2) and exported to TypeScript (JSON Schema → `json-schema-to-typescript`). Persisted JSON gains `"schema_version"`.

Python (`scripts/models.py`, Pydantic v2):
- `ChannelType = Literal["direct","warm","recruiter","seek_direct","seek_search","linkedin_alert","seek_alert","indeed_alert"]`
- `Track = Literal["A","B"]`, `Status = Literal["saved","applied","screen","technical","final","offer","rejected","withdrawn"]`, `Stage = Literal["applied","screen","technical","final","offer"]`
- `SuitabilityBreakdown`: `keyword_semantic_40`, `title_alignment_25`, `experience_recency_15`, `achievement_quality_15`, `credentials_5` (all `float`).
- `SemanticMatch`: `score:int, cosine:float, breakdown:SuitabilityBreakdown, matched:list[str], gaps:list[str], knockout_count:int, docx_preferred:bool, file_hint:str, resume_format:str`.
- `AdMeta`: `pay, closes_text, closes (ISO), contact_email, work_type, work_arrangement, key_requirements:list[str], level_signal, agency_signal` (str|None except the list), `ad_chars:int, fetched_at:str`.
- `Listing` (replaces the free dict): `id, schema_version:int, track:Track|None, source:str|None, company, role, pay, type, location, apply_url, apply_label, channel_type:ChannelType, priority_tier:int, near:bool, posted:str|None, closes:str|None, closes_in:int|None, first_seen, last_verified, fit:int|None, relevance_score:int|None, semantic_match:SemanticMatch|None, ats_platform:str|None, is_agency:bool, knockout_warning:str|None, pool_warning:str|None, resume_pdf:str|None, cover_letter_pdf:str|None, resume_variant:str|None, description:str|None, jd_text:str|None, jd_word_count:int|None, ad_meta:AdMeta|None, notes:str|None, gaps:str|None, status:str, outreach_target:str|None, outreach_hint:str|None`.
- `HistoryEvent{status, at, note}`, `Application` (current `job_cli` shape + `listing_id, recruiter_verdict, recruiter_score, generated_model, track, followed_at, history:list[HistoryEvent]`).
- `BespokeDoc`: `listing_id, company, role, status:Literal["generating","validated","ready","failed","pending_approval"], recruiter_verdict, recruiter_score, recruiter_blockers:list[str], recruiter_warnings:list[str], resume_pdf, cover_pdf, drive_file_ids:dict, alignment, error, started, finished`. Add draft fields so a `pending_approval`/`failed` doc is inspectable + approvable: `draft_resume_md:str|None, draft_cover_md:str|None, draft_resume_pdf:str|None, draft_cover_pdf:str|None, reviewer_meta:{model,attempts,false_positives:list[str]}|None`.
- `RecruiterReview`: `verdict:Literal["approved","rejected","skipped"], score:int, blockers:list[str], warnings:list[str], fix_instructions:str`, plus `reviewer_meta`. Used by both engines so the gate has one contract.
- `PipelineState`: `today, generated, active:list[Application], listings:list[Listing], metrics, pbas, strategy_audit, archived:int, archive_sample, last_run, answer_bank, pdfs_meta, workflow_cmds, gas_url, sheet_url, doc_url, last_backend_sync, bespoke_docs:dict[str,BespokeDoc]`.
- `Candidate` (scraper output, pre-Listing).
- `EmailAlert`: `uid:str` (Gmail message id), `sender_name:str`, `sender_email:str`, `subject:str`, `received:str` (ISO date), `source:EmailSource`, `links:list[EmailJobLink]`.
- `EmailJobLink`: `apply_url:str`, `company:str|None`, `role:str|None`, `location:str|None`, `pay:str|None`.
- `EmailSource = Literal["linkedin_alert","seek_alert","indeed_alert","jora_alert","adzuna_alert","ats_alert","recruiter_direct","company_alert","generic"]`.
- `EmailCursor`: `last_received:str|None`, `seen_uids:list[str]` (bounded ring, e.g. last 5000), `updated:str` — persisted to `data/gmail_ads_cursor.json` for incremental, idempotent runs.
- `Candidate` gains optional `email_uid:str|None`, `email_source:EmailSource|None`, `email_date:str|None`, `source:str|None` (always set so the UI/insights can segment).

TypeScript (`app/src/types.generated.ts`, generated + committed): `Listing, Application, AdMeta, SemanticMatch, SuitabilityBreakdown, BespokeDoc, PipelineState, ChannelType, Track, Status, Stage, AnswerBank`. UI-only: `QueueFilters{qf,qCat,qType,qMinFit,qOnlyNew,qOnlyClosing,qShowHidden,qSort,qGroup,qCompact}`, `Toast`, `Overrides` (typed `ov` map).

Config types: `pyproject.toml` (`[project]`, `[dependency-groups]`, `[tool.ruff]`, `[tool.mypy]`, `[tool.pytest.ini_options]`), `tsconfig.json` (strict), `vite.config.ts`, `package.json` scripts, `data/*.json|jsonl` `"_schema_version": N`.

## [Files]

### New files (Python / data / config)
- `pyproject.toml` — PEP 621 project: deps (httpx, tenacity, selectolax, python-dateutil, pydantic, fastapi, uvicorn, weasyprint, pypdf), dev group (pytest, pytest-asyncio, respx, freezegun, ruff, mypy); ruff/mypy/pytest config. Replaces the absent `requirements.txt`.
- `uv.lock` (or `requirements.txt` via `pip-compile`) — locked deps.
- `scripts/models.py` — Pydantic v2 models (data contract above) + `export_json_schema()` + JSONL/JSON loaders `load_listings/save_listings`, `load_applications/save_applications` with `schema_version` stamping + validation.
- `scripts/migrate_schema.py` — idempotent one-shot migrator: backfill `schema_version`, derive `track/fit/relevance_score` for null-track rows, parse `closes` from `ad_meta.closes_text`, (re)compute + persist `semantic_match`; `--dry-run`.
- `scripts/scoring.py` — extracted from `job_scout.py`: `classify_and_score_candidate()` + guardrail regexes (breaks the circular import blocking reuse). New `score_suitability(listing, master_resume_text)`.
- `scripts/ingest.py` — the single funnel: `normalize_candidate(raw, source)`, `enrich_listing_full(listing, *, fetch_ad=True)`, `merge_candidates(existing, candidates) -> MergeResult`. Every writer calls this.
- `scripts/closes_parse.py` — `parse_closes(text) -> str|None` (dateutil, AU formats, "closes in N days").
- `scripts/robots.py` — `allowed(url, user_agent) -> bool` via `urllib.robotparser`, cached per host; all fetchers consult it.
- `scripts/scrapers/__init__.py` — adapter registry.
- `scripts/scrapers/base.py` — `SourceAdapter` protocol + shared `httpx.AsyncClient` factory, per-host `AsyncLimiter`, `tenacity` retry policy.
- `scripts/scrapers/{seek,careers_vic,council,ethicaljobs,jora,ats,adzuna,linkedin_alert,gmail_alert}.py` — each `async def fetch(self, client) -> list[Candidate]` via `selectolax` or public JSON APIs (SEEK v5, Greenhouse/Lever/Ashby, Adzuna official API using `data/.adzuna_key`).
- `scripts/api/__init__.py`, `scripts/api/app.py` — FastAPI app: typed routers for `/api/data`, `/api/applications[/update]`, `/api/sync-ui`, `/api/refresh`, `/api/rebuild`, `/api/bespoke*`, `/api/seek/*`, `/api/health`; Pydantic request models; `BackgroundTasks` for bespoke; OpenAPI at `/api/docs`.
- `scripts/api/service.py` — service layer over `job_cli`, `refresh`, `bespoke_docs`, `build_dashboard`, shared by FastAPI and legacy `server.py`.
- `app/src/types.generated.ts` — TS types from JSON Schema (committed; `npm run gen:types`).
- `app/src/main.tsx`, `app/src/App.tsx` — Preact root + shell.
- `app/src/components/` — `Today.tsx, ApplyQueue.tsx, JobCard.tsx, JobDetailDrawer.tsx, Pipeline.tsx, Insights.tsx, AnswerBankDrawer.tsx, OutreachComposer.tsx, AddApplicationModal.tsx, PdfModal.tsx, KeyboardShortcuts.tsx, Toast.tsx, Top3BestFit.tsx, SuitabilityBadge.tsx, CommandPalette.tsx, KpiRow.tsx, Funnel.tsx, Chart.tsx`.
- `app/src/state/store.ts` — `@preact/signals` store (`state`, `overrides`, `filters`, `tab`, `sel`, `actions`), persistence to `localStorage['jcc.v2']` + server sync with parity to current `ov` semantics incl. `L:`/`M:` queue stubs.
- `app/src/lib/{api,format,score,clipboard,storage,guards}.ts` — fetch wrappers, currency/date formatting, client mirror of suitability, clipboard, export sanitizer.
- `app/src/styles/{tokens.css,base.css}` + co-located `*.module.css` (existing Obsidian Glass tokens preserved; bundled by Vite/PostCSS/autoprefixer).
- `app/src/index.html` — Vite entry carrying the state/PDFS marker placeholder; actual injection stays in Python.
- `vite.config.ts` — Preact preset + `vite-plugin-singlefile` (one inlined HTML), `outDir=app/dist`, `target=es2020`.
- `tsconfig.json`, `postcss.config.cjs`.
- `app/dist/` (gitignored) — Vite single-file output consumed by `build_dashboard.py`.
- `vitest.config.ts`, `playwright.config.ts`, `tests/e2e2/` — Playwright suite replacing the custom CDP harness over time.
- `.github/workflows/ci.yml` — ruff, mypy, pytest, `npm ci`, vitest, `npm run build`, `guardrail_check.py` on PR/push.

### New files (Netlify)
- `netlify/functions/_generator.mts` — single shared generator contract (prompt + validation thresholds) used by `bespoke-worker-background.mts`; thin fallback proxies to the home server when `HOME_SERVER_URL` is set so the Python engine stays authoritative.

### New files (Email job-ad ingestion)
- `scripts/gmail_client.py` — resolve the `gmail` CLI robustly (`GCLI_BIN` → `~/.gemini/antigravity/bin/gmail` → PATH), `read_messages(query, max_msgs) -> str` (read-only `gmail readonly read`), plus `iter_messages()`/header parsing helpers. Single source for every Gmail read (used by `gmail_scan.py`, `alert_parser.py`, `job_scout`, and new `email_ads.py`). Never calls any mutating verb (guardrail-locked; `guardrail_check` already statically forbids Gmail mutations).
- `scripts/email_ads.py` — orchestrator: `scan(cursor, *, days=7, max_msgs=80) -> list[Candidate]`; per-sender parser registry; generic job-link extractor fallback; dedupe; feeds `ingest`. Public library API `run_email_ads(root, *, dry_run=False) -> dict` + `--status`.
- `scripts/scrapers/email_alerts/__init__.py` — registry mapping sender domain → parser.
- `scripts/scrapers/email_alerts/base.py` — `EmailAlertAdapter` (parse one message → `list[EmailJobLink]`), shared HTML cleaning (selectolax), and the generic extractor (`seek.com.au/job/<id>`, `linkedin.com/jobs/view/<id>`, `indeed/viewjob?jk=`, `jora.com/job`, `greenhouse.io`, `lever.co`, `ashbyhq.com`, `workday`, careers.vic.gov.au, ethicaljobs, adzuna).
- `scripts/scrapers/email_alerts/linkedin.py`, `seek.py`, `indeed.py`, `jora.py`, `adzuna.py`, `ats.py`, `recruiter.py`, `company.py` — concrete parsers (HTML + plaintext variants); each returns normalized `EmailJobLink`s.
- `scripts/closes_parse.py` reused for "applications close …" found in email bodies.
- `data/gmail_ads_cursor.json` (git-ignored) — the incremental cursor.

### New files (Resume engine — correctness + consolidation)
- `scripts/bespoke/__init__.py`, `scripts/bespoke/prompts.py` — canonical `WRITER_SYSTEM`, `RECRUITER_SYSTEM`, word/page budgets and validation thresholds. Single source of truth; exported to `scripts/bespoke/prompts.json` so the TS worker consumes identical rules (kills Python↔TS divergence).
- `scripts/bespoke/validators.py` — deterministic gate extracted from `bespoke_docs.py`: forbidden tokens, metric-ownership attribution, employment-gap checks, year-only date rule, AI-slop list (adds `resonate`, `aligns (precisely|perfectly)`, `realm`, `passionate`, `deeply`), a markdown-link detector that distinguishes real `[text](url)` from plain `linkedin.com/in/… | github.com/…`, and a **targeted-headline allowlist** (the ad title used as a headline is allowed and is *not* a fabricated held title).
- `scripts/bespoke/reviewer.py` — builds the reviewer prompt with the authoritative cert/licence block (AZ-900, AZ-104, ITIL 4, CSM, ISO 27001, ACMA Open Cabler, White Card, full VIC licence + vehicle) and explicit "these are HELD — never flag"; rules clarifying targeted headline titles, plain URLs, and year-only end dates; parses the verdict into `RecruiterReview` and records `reviewer_meta.false_positives`.
- `scripts/bespoke/state.py` — `self_heal_stale_jobs(state, max_age_s=STALE_JOB_SECONDS) -> list[str]`; `save_draft(listing_id, docs, pdfs)`; `approve(listing_id)`.
- `netlify/functions/_bespoke.mts` — shared Blobs helpers: typed `BespokeDoc`, `sweepStaleDocs(store, maxAgeMs)` (flips `generating` older than the budget to `failed`), `storeDraft`.
- `app/src/components/BespokeDrawer.tsx` — for `pending_approval`/`failed`: show blockers + warnings, preview the **draft** resume/cover PDFs, and offer **Approve & download** or **Regenerate** (so a rejection is reviewable, not a dead end).

### Existing files to modify
- `scripts/job_scout.py` — delegate `classify_and_score_candidate` to `scoring.py`; route insertion through `ingest.enrich_listing_full`; replace regex fetchers with `scripts/scrapers/*` adapters; gate fetches on `robots.allowed`.
- `scripts/seek_scraper.py`, `scripts/multi_scraper.py`, `scripts/alert_parser.py`, `scripts/adzuna_scraper.py` — after building candidates call `ingest.enrich_listing_full` (or become adapters). This fixes the 213 null-track rows.
- `scripts/semantic_matcher.py` — `score_listing_semantic(listing, profile_text, *, master_resume_text=None)` scores the real `description`/`jd_text`; `strategic_gap_analysis` gains `jd_is_full_body:bool`.
- `scripts/fetch_ads_backfill.py` — `httpx` + `selectolax`; have `extract_ad_meta` also emit `closes` (ISO) via `closes_parse`; consult `robots`.
- `scripts/build_dashboard.py` — prefer Vite-built `app/dist/index.html` as template when present (fallback `app/template.html`); keep markers, redaction, encryption; compute `semantic_match` defensively if stale.
- `scripts/guardrail_check.py` — unchanged contract; add scan of `app/src/**` for forbidden literals so framework source can never introduce a leak.
- `scripts/refresh.py` — call unified ingestion + idempotent `migrate_schema`; keep CLI flags stable.
- `scripts/job_cli.py` — validate via `models.Application`; keep functions/CLI behavior identical.
- `scripts/bespoke_docs.py` — single canonical generator; PDF via WeasyPrint with Chrome fallback; keep DOCX/TXT exporters.
- `scripts/render_resume_pdf.py` — add `render_pdf_weasy(md_path,pdf_path)`; keep `render_pdf` (Chrome), `render_docx`, `render_txt`.
- `app/server.py` — thin launcher that mounts `scripts/api/app.py` via uvicorn (`--legacy` keeps the stdlib server). Endpoints preserved.
- `netlify.toml` — build `npm ci && npm run build && python scripts/build_dashboard.py && mkdir -p deploy_netlify && cp app/protected/index.html deploy_netlify/index.html` (Node + Python in Netlify build image); keep `[functions]`; set `PYTHON_VERSION`.
- `netlify/functions/bespoke-worker-background.mts` — proxy to home server when configured; else `_generator.mts` parity prompts; document divergence removal.
- `netlify/functions/api.mts`, `_shared.mts` — typed Blobs access + shared loaders; carry new fields.
- `package.json` — scripts `dev, build, preview, gen:types, test, test:e2e, lint, format`.
- `app/template.html` — retained as legacy fallback during migration; deleted only at full parity.
- `AGENTS.md`, `README.md`, `COLLAB.md`, `HANDOFF.md` — document the new build/dev workflow, dependency policy; Step-0 hooks untouched.

- `scripts/gmail_scan.py` — replace bare `gmail` calls with `gmail_client.read_messages`; behaviour unchanged (tracking scan stays read-only, header-only).
- `scripts/alert_parser.py` — keep as a thin compatibility shim over `email_ads` (or delegate), so any existing callers still work; merge routes through `ingest`.
- `scripts/job_scout.py::fetch_gmail_alert_candidates()` — delegate to `email_ads.scan()`; the scout's `--scout --no-gmail` semantics preserved.
- `scripts/refresh.py::run_refresh(...)` — add email-ad ingestion to the refresh (respecting a `--no-email` flag), record `email` status (`ok/skipped/count`) alongside `gmail` in `last_run.json`.
- Frontend — `app/src/components/` gains `EmailAds.tsx` (or an "📧 Email Ads" filter chip + source badge on `JobCard`), `EmailSourceBadge.tsx`; `ApplyQueue`/`Today` surface email-sourced cards identically (with a distinct badge and an "Email ads" toggle); store gains `filters.source` handling. Legacy `template.html` gets the same badge/filter during the strangler window.

### Files to delete / move (final phase, after parity)
- Move inline JS/CSS out of `app/template.html` into `app/src/**` (strangler); delete `app/template.html` once `build_dashboard.py` prefers `app/dist` and tests pass.
- Delete `tests/e2e/cdp_client.py` + `tests/e2e/harness.py` after Playwright parity (keep until then).
- Retire pure-regex fetchers in `job_scout.py` once adapters pass golden-output tests.

### Configuration updates
- `.gitignore` — add `app/dist/`, `node_modules/`, `.vite/`, `playwright-report/`, `test-results/` (commit `uv.lock` + `package-lock.json`).
- `.github/workflows/ci.yml` new (above).

## [Functions]

### New functions
- `scripts/models.py`
  - `export_json_schema(path: Path) -> None`
  - `load_listings(path=LISTINGS_FILE, *, validate=True) -> list[Listing]`
  - `save_listings(rows: list[Listing], path=LISTINGS_FILE) -> None` (atomic, sorts stable, stamps `schema_version`)
  - `load_applications(path=APPS_FILE, *, validate=True) -> list[Application]`, `save_applications(rows, path)`.
- `scripts/scoring.py`
  - `classify_and_score_candidate(cand: dict) -> tuple[bool, Track, int, int]` (moved verbatim from `job_scout.py`, imported there).
  - `score_suitability(listing: dict, master_resume_text: str) -> SemanticMatch`
  - `compute_priority_score(listing: dict) -> int` (moved from `build_dashboard.py`, single source; dashboard imports it).
- `scripts/ingest.py`
  - `normalize_candidate(raw: dict, source: str) -> Candidate`
  - `enrich_listing_full(listing: dict, *, root=ROOT, fetch_ad: bool=True) -> dict` — runs classify→score→ad-fetch→`extract_ad_meta`→`parse_closes`→`pick_pdfs`→`semantic_match`; idempotent (skips already-enriched unless `force`).
  - `merge_candidates(existing: list[dict], candidates: list[Candidate], *, root=ROOT) -> MergeResult` (`added/updated/pruned/archived`).
  - `backfill_all(root=ROOT, *, force=False, limit=0) -> dict` — enrichment pass for existing rows.
- `scripts/closes_parse.py` — `parse_closes(text: str, *, ref: date|None=None) -> str|None`.
- `scripts/robots.py` — `allowed(url: str, user_agent: str=USER_AGENT) -> bool`, `clear_cache()`.
- `scripts/scrapers/base.py`
  - `class SourceAdapter(Protocol): name: str; async def fetch(self, client: httpx.AsyncClient) -> list[Candidate]`
  - `build_client() -> httpx.AsyncClient` (timeouts, HTTP/2, UA, retries), `limited_get(client, url, **_ )`.
- `scripts/scrapers/*` — `async def fetch(self, client) -> list[Candidate]` per adapter; module-level `ADAPTER = SeekAdapter()`.
- `scripts/semantic_matcher.py`
  - `score_listing_semantic(listing: dict, profile_text: str, *, master_resume_text: str|None=None) -> dict` (modified signature; now uses full JD).
  - `strategic_gap_analysis(..., jd_is_full_body: bool=False) -> dict` (new kwarg).
- `scripts/api/app.py` — `create_app(base_dir: Path|None=None) -> FastAPI`; endpoint handlers (typed) `get_data, post_application, update_application, sync_ui, refresh, rebuild, bespoke_start, bespoke_status, bespoke_file, seek_run, seek_status, health`.
- `scripts/api/service.py` — `live_state(base_dir)`, `create_app_record(payload)`, `update_app_record(payload)`, `sync_overrides(payload)`, `run_refresh(...)`, `run_bespoke(...)`, `bespoke_state()`, `bespoke_pdf_path(lid, kind)`.
- `scripts/render_resume_pdf.py` — `render_pdf_weasy(md_path: Path, pdf_path: Path, keep_confirm: bool=True) -> None`.
- `scripts/migrate_schema.py` — `migrate(root=ROOT, *, dry_run=False) -> dict`.
- Frontend (`app/src/lib`): `api.fetchState()`, `api.post(path, body)`, `api.probe()`, `format.money/relativeDate/countdown`, `score.explainMatch(listing)`, `clipboard.copy(text)`, `storage.load/save`, `guards.sanitizeOverrides`.
- Frontend components export default Preact function components; `state/store.ts` exports `actions.{submitted,setStatus,markFollowed,syncUi,makeBespoke,toggleShortlist,setCategory,importExport}`.

- Email job-ad functions:
  - `scripts/gmail_client.py` — `resolve_gcli() -> str`, `read_messages(query: str, max_msgs: int=50) -> str`, `parse_messages(raw: str) -> list[dict]` (headers + HTML body), `message_uid(block) -> str`.
  - `scripts/email_ads.py` — `scan(*, days:int=7, max_msgs:int=80, cursor:EmailCursor|None=None) -> list[Candidate]`, `run_email_ads(root: Path|None=None, *, dry_run:bool=False, days:int=7) -> dict`, `load_cursor()/save_cursor(c)`, `email_dedupe_key(candidate) -> str`.
  - `scripts/scrapers/email_alerts/base.py` — `EmailAlertAdapter.parse(alert: EmailAlert) -> list[EmailJobLink]`, `extract_job_links(html_or_text: str) -> list[EmailJobLink]` (generic), `classify_email_source(sender_email: str, subject: str) -> EmailSource`.
  - Frontend — `EmailSourceBadge({source})`, store action `applyEmailFilter(source)`.

### Resume-engine functions
- `scripts/bespoke/validators.py` — `validate_docs(docs, listing, facts) -> list[str]` (superset of current `validate`), `find_markdown_links(text) -> list[str]` (only genuine `[text](url)`, never plain URLs), `is_targeted_headline(text, listing) -> bool`, `audit_metric_ownership(resume, facts) -> list[str]`, `check_year_only_and_gap(resume, gap) -> list[str]`.
- `scripts/bespoke/reviewer.py` — `build_reviewer_prompt(listing, resume, cover, facts) -> str`, `parse_review(raw_json) -> RecruiterReview`, `classify_false_positives(review, docs, facts) -> list[str]` (ACMA/White Card/targeted-title/plain-URL/year-only).
- `scripts/bespoke/state.py` — `self_heal_stale_jobs(state, max_age_s) -> list[str]`, `save_draft(listing_id, docs, pdfs) -> None`, `approve(listing_id) -> dict`.
- `scripts/bespoke_docs.py` — new `approve(listing_id: str) -> dict`; `generate(...)` writes draft PDFs+md for `pending_approval`/`failed` and calls `self_heal_stale_jobs` on entry.
- `netlify/functions/_bespoke.mts` — `sweepStaleDocs(store, maxAgeMs) -> number`, `storeDraft(store, listingId, record)`.
- `netlify/functions/api.mts` — `GET /bespoke/status` and `POST /bespoke` call `sweepStaleDocs` so a killed job self-heals; `POST /bespoke/approve` proxies to the home server/Python `approve`.
- Frontend — `BespokeDrawer` actions `approve(lid)`, `regenerate(lid)`.

### Modified functions
- `scripts/job_scout.py`
  - `classify_and_score_candidate` → thin re-export from `scoring.py`.
  - `run_job_scout(...)` → fetch via adapters (`asyncio.run`), feed `ingest.merge_candidates`; return shape unchanged.
  - `fetch_*_candidates()` → delegate to adapters; keep names as deprecated shims for tests.
- `scripts/seek_scraper.py::merge_listings(...)` → delegate to `ingest.enrich_listing_full` per row (keeps return tuple).
- `scripts/multi_scraper.py::merge_listings(...)` → same delegation.
- `scripts/alert_parser.py::merge_listings(...)` → same.
- `scripts/fetch_ads_backfill.py::extract_ad_meta(...)` → add `closes`; `fetch_*` → `httpx`+`selectolax`.
- `scripts/build_dashboard.py::main()` → load template from `app/dist/index.html` if present; keep `enrich_listing` for backward-compat but source `semantic_match` from persisted value when present. `enrich_listing(l, today_date, profile_text=None)` unchanged signature.
- `scripts/job_cli.py` create/update/sync functions → construct/validate `models.Application`; public signatures unchanged.
- `scripts/bespoke_docs.py::generate(...)` → use `render_pdf_weasy` (fallback `render_pdf`); everything else preserved.
- `app/server.py::main()` → launch uvicorn `create_app()`; `--legacy` launches existing stdlib server.

### Removed functions (with migration)
- `job_scout.fetch_seek_candidates/fetch_careers_vic_candidates/fetch_council_candidates/fetch_ethicaljobs_candidates/fetch_jora_candidates/fetch_ats_candidates/fetch_gmail_alert_candidates` → replaced by adapter classes; keep temporary shims that call the adapter so `tests/unit/test_job_scout.py` imports keep passing until it is ported.

## [Classes]

### New classes
- `scripts/scrapers/base.py::SourceAdapter` (Protocol) — contract `name: str`, `async fetch(client) -> list[Candidate]`. Implementations: `SeekAdapter`, `CareersVicAdapter`, `CouncilAdapter` (configurable portals), `EthicalJobsAdapter`, `JoraAdapter`, `AtsAdapter` (Greenhouse/Lever/Ashby configs), `AdzunaAdapter` (official API, key), `LinkedInAlertAdapter`, `GmailAlertAdapter`.
- `scripts/scrapers/email_alerts/*::EmailAlertAdapter` (base class, not a `SourceAdapter`) — parses one email into `list[EmailJobLink]`. Subclasses: `LinkedInAlertParser`, `SeekAlertParser`, `IndeedAlertParser`, `JoraAlertParser`, `AdzunaAlertParser`, `AtsAlertParser`, `RecruiterParser`, `CompanyParser`, and `GenericLinkParser` (fallback for any sender). Selected by `classify_email_source()`.
- `scripts/email_ads.py::EmailAdsScanner` — holds the `gmail_client`, the parser registry, and `EmailCursor`; methods `scan()` (incremental, deduped), `to_candidates()` (runs `ingest.enrich_listing_full` on each link), `status()`. Stateless w.r.t. global mutable state (unlike current module globals).
- `scripts/ingest.py::Ingestor` — holds `root`, `client`/fetcher, `master_resume_text`; methods `normalize`, `enrich`, `merge`, `run(sources)`. Composed of a `ScoringPolicy` (rules) and `EnrichmentPolicy` (what fields to fill).
- `scripts/api/app.py` — no custom classes (FastAPI routers); `scripts/api/service.py::PipelineService` class holds `base_dir` + lock and exposes the service methods used by routers (and by legacy `server.py`), replacing the global `_DEFAULT_LOCK`/`_BESPOKE_JOBS` dicts with instance state.
- `scripts/models.py` — Pydantic model classes (`Listing`, `Application`, `AdMeta`, `SemanticMatch`, `SuitabilityBreakdown`, `BespokeDoc`, `PipelineState`, `Candidate`, `HistoryEvent`).

### Frontend classes/modules (Preact)
- `app/src/state/store.ts::Store` — wraps signals; methods mirror `actions`. Replaces the global mutable `ov/S/tab/sel/qf/...` variables with an observable, testable store.
- `app/src/lib/api.ts::ApiClient` — `fetchState/post/probe`; knows `srv.mode` (local|netlify|gas|static) and mirrors the current `shouldProbeApi()`/static-mode guard logic.
- Components are function components (no inheritance). `JobCard` + `JobDetailDrawer` replace the monolithic `viewQueue().card()` string-template; `Today` replaces `viewToday()`; `Pipeline` replaces the kanban renderer; `Insights` replaces the insights renderer.

### Modified classes
- `app/server.py::JobCommandCenterServer` / `Handler` — superseded by FastAPI; kept only behind `--legacy`. No behavioral change for legacy callers.
- `netlify/functions/bespoke-worker-background.mts` — extract prompt/validation constants into `_generator.mts`; wrap as a `BespokeGenerator` object; proxy mode calls the home server.

### Removed classes
- `tests/e2e/cdp_client.py::_WSClient` / `_ChromeCDP` — replaced by Playwright's `Page`/`BrowserContext`; removed only after `tests/e2e2/**` reaches parity (kept meanwhile).

## [Dependencies]

### Python (new — `pyproject.toml`, installed with `uv sync`)
- Runtime: `httpx[http2] ~= 0.27` (async, pooling), `tenacity ~= 8.5` (retry/backoff), `selectolax ~= 0.3` (fast HTML parsing; fallback `lxml`), `python-dateutil ~= 2.9` (robust date/closes parsing), `pydantic ~= 2.7` (schema + validation), `fastapi ~= 0.111` + `uvicorn[standard] ~= 0.30` (backend), `weasyprint ~= 62` (PDF without Chrome), `pypdf ~= 5` (already installed) for PDF verification.
- Dev: `pytest`, `pytest-asyncio`, `respx` (mock httpx), `freezegun`, `ruff`, `mypy`.
- Optional: `playwright` (only if a source genuinely needs JS rendering AND robots.txt allows; otherwise not used — no bot evasion).

### Node (new — `package.json`)
- Build/runtime: `preact`, `@preact/preset-vite`, `vite`, `vite-plugin-singlefile`, `typescript`.
- State/UI: `@preact/signals`, `chart.js` (Insights charts) — or `uplot` for smaller payload.
- Tooling/tests: `vitest`, `@testing-library/preact`, `jsdom`, `@playwright/test`, `eslint` + `@typescript-eslint`, `prettier`, `json-schema-to-typescript`.
- Existing kept: `@netlify/blobs`, `@netlify/functions`, `pdf-lib` (fallback TS renderer).

### Version / integration notes
- Lockfiles committed (`uv.lock`, `package-lock.json`).
- Netlify build image: set `PYTHON_VERSION=3.13` and `NODE_VERSION=20` (already 20); `weasyprint` system libs (pango/cairo) are present on the Netlify Ubuntu image — verify in first deploy; if not, keep Chrome/playwright fallback for the Netlify path only.
- Removal of Chrome dependency: keep `render_pdf` (Chrome) as fallback; default to `render_pdf_weasy` locally. This removes the tripwire where Chrome prints valid PDFs but exits non-zero.

## [Testing]

### Approach
Behaviour-preserving migration with layered tests. Every phase ends with `pytest tests/unit`, `npm run test`, `npm run build`, and `python scripts/guardrail_check.py` all green, plus a manual `file://` + local-server smoke check.

### New Python tests (`tests/unit/`)
- `test_models_schema.py` — round-trip `Listing`/`Application` through `models`; exporting JSON Schema is stable; loading legacy rows without `schema_version` validates/migrates.
- `test_ingest_pipeline.py` — each adapter → `normalize_candidate` → `enrich_listing_full` yields `track`, `fit`, `relevance_score`, `semantic_match` (score>0 against a real description), `ad_meta`, and parsed `closes`; a parody of the current bug (a raw scraped row) must NOT persist with `track:null`.
- `test_closes_parse.py` — AU date formats, "closes Friday 12 December 2026", "applications close 5pm 1 Jan 2027", "closes in 5 days", unparseable → None.
- `test_semantic_full_jd.py` — `score_listing_semantic` with a 400+ char description produces a materially different (and non-trivial) score than the metadata-only blob; assert it reads `description`.
- `test_scrapers_adapters.py` (respx) — each adapter parses a captured fixture payload into `Candidate`s; unknown/bot-blocked responses degrade gracefully; robots-disallowed URL is skipped.
- `test_api_app.py` (httpx `ASGITransport` or `TestClient`) — every endpoint matches the legacy `server.py` contract (status codes + JSON shape) so the frontend is source-compatible.
- `test_migration_idempotent.py` — `migrate_schema.migrate()` twice ⇒ identical output; `--dry-run` writes nothing.
- Port/extend existing: `test_job_scout.py` to adapter API; `test_m1_pipeline.py`/`test_m2_server_cli.py`/`test_m3_ui.py`/`test_m4_backend_sync.py` kept until the new equivalents exist.
- `test_email_ads.py` — each `EmailAlertAdapter` parses a captured fixture email (LinkedIn digest, SEEK alert, Indeed, Jora, Adzuna, ATS, recruiter, unknown sender) into the expected `EmailJobLink`s; `extract_job_links()` finds canonical URLs (seek/linkedin/indeed/jora/greenhouse/lever/workday/careers.vic/ethicaljobs) and rejects tracking/redirect noise; `classify_email_source()` maps sender→source.
- `test_email_ads_pipeline.py` — a scanned email ad becomes a **fully-enriched** listing: `track` set, `fit>0`, `relevance_score`, persisted `semantic_match`, `ad_meta`, and (when the body states it) parsed `closes`. Explicit regression for the current bug: email-sourced rows must never persist with `track:null`.
- `test_email_cursor.py` — first run ingests; second run with an unchanged mailbox ingests **0** (cursor + `seen_uids` dedupe); a new email ingests exactly once; cursor JSON is idempotent and bounded.
- `test_email_readonly.py` — `gmail_client` only ever invokes `gmail readonly read` (asserts argv), and `guardrail_check` Gmail-mutation scan stays green; no send/delete/draft path exists.
- `test_email_dedupe.py` — an email ad already in `applications.jsonl`/`archive.jsonl` (or already a listing by canonical URL / seek-id / linkedin-id / normalized company+role) is merged, not duplicated.
- `test_gmail_client_resolution.py` — resolves `GCLI_BIN`, then `~/.gemini/antigravity/bin/gmail`, then PATH; graceful `skipped` status when absent (never raises).
- `test_bespoke_reviewer_no_false_positives.py` — the reviewer/validators must **not** flag: held ACMA Open Cabler + White Card + full licence + vehicle; an ad-derived headline title (e.g. "M365 Infrastructure Engineer" as the target headline); plain `linkedin.com/in/… | github.com/…`; the year-only end date "2021–2026" given a May 2026 gap start. (Regression for the exact production mis-flags, e.g. `L-jora-c60b189281`, `L-seek-96069985`, `L-gh-cultureamp-8435675`.)
- `test_bespoke_reviewer_true_positives.py` — still rejects genuine defects: invented skills (e.g. "Confined Space"), a metric re-attributed to the wrong employer, an over-claimed aggregate of a single-employer metric, AI slop ("resonates deeply"), real `[text](url)` markdown.
- `test_bespoke_stale_recovery.py` — a `generating` record older than `STALE_JOB_SECONDS` is healed to `failed` (Python) and `sweepStaleDocs` heals the Blobs copy (TS contract); a fresh in-flight record is untouched.
- `test_bespoke_draft_inspectable.py` — a `pending_approval` doc carries `draft_resume_pdf`/`draft_cover_pdf` + blockers; `approve()` promotes it to `ready` with the same PDFs; a `failed` doc keeps drafts too.
- `test_bespoke_track_b_lightweight.py` — Track B (mail sorter / pick-packer) uses the lightweight path (short resume + brief cover or the existing static Track B asset) rather than a full bespoke 2-page doc; never invents experience.
- `test_bespoke_python_ts_parity.py` — the generated `scripts/bespoke/prompts.json` consumed by the TS worker matches the Python constants (thresholds, banned/slop lists, cert block), so the two engines cannot drift.

### New frontend tests (`app/src/**/*.test.tsx`, Vitest + Testing Library)
- `JobCard.test.tsx` — renders company/role/match%/closes countdown/pay; suitability tooltip lists matched/gaps; knockout warning shown; actions dispatch store actions.
- `ApplyQueue.test.tsx` — filters (direct/near/A/B), sort, compact/grouped toggles, search focus behaviour, keyboard j/k/o/r/c/e/a parity with current shortcuts.
- `store.test.ts` — override semantics (`L:`/`M:` keys, server_id reconciliation, archive/restore, undo) match `job_cli.sync_ui_overrides` expected behaviour (driven by fixtures shared with Python tests).
- `Today.test.tsx` — hot leads / follow-ups / next-to-apply, Top-3 best-fit ordering, momentum KPI.
- `Pipeline.test.tsx` — DnD move + stage select posts the right status; column buckets match `colOf`.
- `api.test.ts` — static-mode guard never probes `/api/*`; netlify/local modes call correctly.

### E2E
- Add Playwright (`tests/e2e2/`) seeded with a fixed fixture dataset (writes a known `command_center.html` + a mock API) so snapshot tests are deterministic (fixes the current `test_m3_ui` data-drift skips). Cover: desktop + mobile, encrypted page unlock, apply→pipeline flow, bespoke generating→ready, multi-tab localStorage sync.
- Keep the existing raw-CDP `tests/e2e/` until Playwright reaches parity, then delete.

### Guardrail/contract tests (unchanged, must stay green)
- `guardrail_check.validate_all(ROOT) == []`; markers present; forbidden-token redaction intact; `audit_resume_ats` unchanged; `test_bespoke_integrity.py`/`test_quality_gates.py` pass against the canonical generator.

## [Implementation Order]
Each step is a shippable checkpoint: code compiles, guardrails pass, dashboard builds. Do not start the next step until the checkpoint is green.

1. **Scaffolding & deps (no behaviour change).** Add `pyproject.toml` + `uv.lock`, `package.json` deps/scripts, `tsconfig.json`, `vite.config.ts`, `.gitignore`, `.github/workflows/ci.yml`. Install locally. Verify existing `pytest tests/unit` + `guardrail_check.py` still green.
2. **Data contract.** Add `scripts/models.py` (Pydantic) + `models.export_json_schema()`; write `scripts/migrate_schema.py`; add `schema_version`. Run migration on `data/listings.json`/`applications.jsonl` (backfill `track/fit/relevance_score` for the 213 nulls, parse `closes`, persist `semantic_match`). Tests: `test_models_schema`, `test_migration_idempotent`. Confirm `guardrail_check` clean and listing counts unchanged.
3. **Unified ingestion & scoring.** Extract `scripts/scoring.py`; add `scripts/ingest.py`, `scripts/closes_parse.py`, `scripts/robots.py`. Rewire `seek_scraper`/`multi_scraper`/`alert_parser`/`adzuna` + `job_scout.run_job_scout` to funnel through `ingest.enrich_listing_full`. Persist `semantic_match` from the real JD (`semantic_matcher.score_listing_semantic` signature change). Tests: `test_ingest_pipeline`, `test_closes_parse`, `test_semantic_full_jd`. Checkpoint: re-run scout dry-run; assert 0 new rows with `track:null`.
3b. **Email job-ad ingestion (added requirement).** Add `scripts/gmail_client.py` (resolves the CLI at `~/.gemini/antigravity/bin/gmail`, read-only `gmail readonly read`) and `scripts/email_ads.py` + `scripts/scrapers/email_alerts/*`. Scan a configurable window for targeted job ads, parse each sender (LinkedIn/SEEK/Indeed/Jora/Adzuna/ATS/recruiter/company) plus a generic job-link fallback, dedupe via `EmailCursor` + canonical URL/seek-id/linkedin-id/company+role, then feed every link through `ingest.enrich_listing_full` so email ads become fully classified `Listing`s (track/fit/relevance/semantic/ad_meta/closes). Backfill the existing 68 unclassified email rows via `migrate_schema`/`ingest.backfill_all`. Wire into `refresh.py` (`--no-email`) and `job_scout`. Tests: `test_email_ads`, `test_email_ads_pipeline`, `test_email_cursor`, `test_email_readonly`, `test_email_dedupe`, `test_gmail_client_resolution`. Checkpoint: run `email_ads --status` and a `--dry-run`; assert email rows now have `track`/`fit` and appear as cards.
4. **Scraper adapters (dependencies upgrade).** Convert fetchers to `scripts/scrapers/*` using `httpx`+`selectolax`+`tenacity`+`robots`, add Adzuna official API. Keep `fetch_*_candidates` shims so `test_job_scout` stays green. Tests: `test_scrapers_adapters` (respx fixtures).
5. **Backend (FastAPI).** Add `scripts/api/{app,service}.py`; make `app/server.py` launch uvicorn (`--legacy` keeps stdlib). Endpoint parity tests (`test_api_app`). Verify `test_m2_server_cli` + local server smoke.
6. **Frontend scaffold (strangler start).** Create `app/src` Preact app that renders the *existing* structure with the smallest surface first (header, nav, toast, state store reading injected `S`); Vite build emits a single-file `app/dist/index.html` with the markers. Teach `build_dashboard.py` to prefer `app/dist/index.html` while still falling back to `app/template.html`. Checkpoint: `npm run build` + `build_dashboard.py` + `guardrail_check` + `test_m1`/`test_m3` green.
7. **Port views incrementally.** Today → Apply Queue (JobCard + JobDetailDrawer + suitability "why this matches") → Pipeline (DnD) → Insights (charts) → modals (PDF, Outreach, Add App, Answer Bank) → Bespoke pill/drawer. Each view ported behind the store, with a Vitest test, keeping legacy parity. Add "Why this matches you" (from `semantic_match.breakdown/matched/gaps`) and a true "closes in Nd" countdown now that `closes` is parsed. Add an "📧 Email Ads" source badge + filter chip/toggle so email-sourced cards render identically but are visibly distinct (and can be filtered to just email ads). Delete the corresponding inline JS from `template.html` per view.
8. **Resume generation consolidation.** Make `bespoke_docs.py` canonical; add `render_pdf_weasy` (Chrome fallback); point Netlify `bespoke-worker-background.mts` at the home server when `HOME_SERVER_URL` is set, else use `scripts/bespoke/prompts.json` (identical rules). Keep DOCX/TXT exporters. Verify `test_quality_gates`/`test_bespoke_integrity`; run `bespoke_docs --status` and one `--dry-run`.
8b. **Resume quality-gate corrections (pull forward — actively failing).** Move prompts + validators + reviewer into `scripts/bespoke/*` and fix the observed production defects: (i) reviewer must treat ACMA/White Card/licence/vehicle as **held** and an ad-derived **headline title** as allowed, must not misread plain URLs as markdown, and must accept year-only end dates alongside the May-2026 gap; (ii) deterministic gate still catches invented skills, mis-attributed metrics and slop (add `resonate/aligns/realm/passionate/deeply`); (iii) `save_draft` + `approve` so `pending_approval` docs are previewable and approvable; (iv) `self_heal_stale_jobs` on the Python side and `sweepStaleDocs` in `api.mts`/`_bespoke.mts` so no job stays `generating`; (v) Track B casual roles use the lightweight path. Tests: `test_bespoke_reviewer_no_false_positives`, `test_bespoke_reviewer_true_positives`, `test_bespoke_stale_recovery`, `test_bespoke_draft_inspectable`, `test_bespoke_track_b_lightweight`, `test_bespoke_python_ts_parity`. Re-run the real recordings in this doc as fixtures; the previously mis-rejected jobs (`L-jora-c60b189281`, `L-seek-96069985`, `L-gh-cultureamp-8435675`) must now either approve or fail only on genuine blockers, and the two stuck jobs must heal to a terminal state.
9. **E2E migration.** Add Playwright suite on a seeded fixture; retire `tests/e2e/cdp_client.py`/`harness.py` once parity. Fix the snapshot tests (no more data-drift skips).
10. **Deploy wiring.** Update `netlify.toml` (Node+Python build → single-file → `deploy_netlify`), set `PYTHON_VERSION`. Verify Netlify build locally (`npm ci && npm run build && python scripts/build_dashboard.py && cp …`). Push; confirm Netlify deploy.
11. **Cleanup & docs.** Delete `app/template.html` after full parity; prune shims; update `AGENTS.md`/`README.md`/`HANDOFF.md`/`COLLAB.md` with the new dev/build commands (`uv sync`, `npm ci`, `npm run dev`, `npm run build`, `python scripts/build_dashboard.py`), dependency policy, and migration notes.

### Risks, mitigations, rollback
- **Single-file output breaks a serving mode.** Mitigation: `vite-plugin-singlefile` + a parse/build test that asserts one HTML with inlined assets and the two markers; rollback = keep `app/template.html` and flip `build_dashboard.py` back to it (one-line switch).
- **Netlify build can't run Python/WeasyPrint.** Mitigation: build the single-file HTML locally/CI and commit `app/command_center.html` as today, leaving Netlify's build command unchanged; verify in a branch deploy before switching the default.
- **Schema migration corrupts pipeline data.** Mitigation: `migrate_schema --dry-run`, timestamped backups (`data/listings.backup-<ts>.json`), atomic writes, idempotency test; migration only *adds* fields, never drops.
- **Scraper rewrite regresses discovery.** Mitigation: keep `fetch_*_candidates` shims + golden fixtures; run `run_job_scout --dry-run` and diff added IDs vs the current engine before cutover.
- **Guardrail regressions.** Mitigation: `guardrail_check` runs in CI on every push; it also scans `app/src/**` for forbidden literals.
- **Node/Python toolchain drift.** Mitigation: commit `uv.lock` + `package-lock.json`; pin versions; CI is the source of truth.
- **Email volume / Gmail rate limits.** Mitigation: server-side Gmail search windows (`newer_than:`), `max_msgs` caps, the `EmailCursor` for incremental runs, reuse of `data/ad_cache.json`, and polite pacing on ad-page fetches; failures degrade to `email.skipped`/partial counts (never crash refresh).
- **Gmail safety.** Mitigation: a single `gmail_client` that only ever calls `gmail readonly read`; `guardrail_check` continues to statically forbid any Gmail mutation; hourly/scheduled runs never send, draft or delete.
- **Reviewer over-rejection / over-approval.** Mitigation: deterministic validators run first and are authoritative; the reviewer prompt carries the authoritative held-credentials block and explicit allowed-forms; `classify_false_positives` records misfires; the real production recordings become fixtures. A doc that only trips reviewer false-positives is auto-promoted to `ready`; a genuine fabrication still blocks.
- **Stuck/failed bespoke jobs.** Mitigation: worker writes a terminal state in `finally`; `sweepStaleDocs` runs on `GET /bespoke/status` and `POST /bespoke`; Python `self_heal_stale_jobs` on entry. `pending_approval` keeps drafts so a failure is always inspectable/approvable rather than lost.
- **Draft confidentiality.** Mitigation: drafts live in the same owner-only Blobs namespace as ready docs (no widening); `guardrail_check` continues to scan built HTML and PDFs for forbidden tokens.