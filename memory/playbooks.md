# Playbooks — proven procedures

> Short, repeatable recipes. If a step stops working, fix it here.

## Build & verify (after any UI/script change)
```bash
cd /Users/s/job-search
.venv/bin/python3 scripts/dev.py build     # template -> command_center.html -> protected/index.html
.venv/bin/python3 scripts/dev.py check     # guardrails + environment doctor
.venv/bin/python3 scripts/dev.py test      # fast unit suite
```
Then commit. Never hand-edit `app/command_center.html`, `app/protected/index.html`
or `data/*.jsonl`; they are generated.

## Environment triage (something broke, you don't know what)
1. `.venv/bin/python3 scripts/dev.py doctor`
2. Read the FAIL lines only. `module:cryptography` → `pip install cryptography` in the venv.
3. `build artifacts` drift → `dev.py build`.
4. `node — not installed` is normal on this machine.
5. `gmail CLI` unresolved → set `GCLI_BIN` to the binary path.

## Terminal / shell integration is wedged
Commands may still execute without the tool seeing output. Run detached and read the file:
```bash
nohup sh -c 'cd /Users/s/job-search && .venv/bin/python3 scripts/dev.py check > /tmp/check.log 2>&1 </dev/null' &
cat /tmp/check.log
```
`</dev/null` prevents `init_sys_streams: Bad file descriptor` in child processes.
Before re-running UI tests: `pkill -f "Chrome for Testing"`.

## UI test suite (headless Chrome)
```bash
.venv/bin/python3 scripts/dev.py test --ui
```
It binds a local mock server + CDP. Only one run at a time. Failures that read
`TimeoutError: timed out` inside `Page.navigate` are leftover-browser flakes — kill
Chrome and re-run once before believing them.

## Bespoke resume + cover letter
```bash
.venv/bin/python3 scripts/bespoke_docs.py --listing <id>     # generate
.venv/bin/python3 scripts/bespoke_docs.py --status           # inspect
.venv/bin/python3 scripts/recruiter_agent.py --listing <id>  # re-review
BESPOKE_MODEL=anthropic/claude-sonnet-4.5 ...                # stronger writer
```
`ready` requires recruiter approval; rejected drafts park as `pending_approval`
and stay downloadable. Never send a rejected or unreviewed document.

## Daily refresh
```bash
.venv/bin/python3 scripts/refresh.py            # Gmail (read-only) + reconcile + archive + rebuild + Drive
.venv/bin/python3 scripts/refresh.py --no-drive # local only
```

## Tracker hygiene (follow-ups and ghosts)
```bash
.venv/bin/python3 scripts/job_cli.py due             # applied >= 7d, no follow-up logged
.venv/bin/python3 scripts/job_cli.py due --format json
.venv/bin/python3 scripts/job_cli.py stale           # applied >= 21d, still 'applied'
```
`due` is the daily driver; `stale` is the weekly clean-up. Withdraw or archive from
the dashboard (or `update --status withdrawn`); never delete rows — archived rows
still feed the conversion metrics.

## Scraper invariants (do not regress)
- **One card per job.** `scripts/dedupe.py` matches company + near-identical role +
  compatible locality across SEEK/LinkedIn/alerts, keeps the most direct apply URL
  and records the others in `also_seen_on` instead of adding a duplicate.
- **Pay floor is parsed, not regex-guessed.** `scripts/pay_parse.py` understands
  `$33.05/hr`, `33.05 per hour`, `p/h`, ranges and annual salaries — annual or
  unknown pay is never treated as hourly, so nothing is dropped on a guess.
- **Archive on evidence only** (404/410/closed page). Time-based hiding stays the
  dashboard's 14-day rule, never the scraper's decision.
- **Re-verify stale rows:** `python3 scripts/verify_ads.py --days 10 --limit 20`
  (bounded, politely paced; runs in the daily workflow). Blocked/limited responses
  are "unknown" and never archive anything.
- **All outbound HTTP goes through `scripts/resilient_http.py`.** It honours
  `Retry-After`, cools a domain after 403/429 and never retries 404/410. Do **not**
  add fingerprint rotation, proxy hopping or other anti-bot evasion (AGENTS.md §7).
- **Ad bodies:** prefer `scripts/jsonld.py` (Schema.org JobPosting) before
  site-specific selectors — it works across Greenhouse/Lever/company career pages.


## Adding a listing field the UI needs
1. Derive it in `scripts/enrich.py` (coverage guarantee) and/or
   `scripts/build_dashboard.py::enrich_listing` (presentation).
2. Recompute it even when the stored value is `null` (`if not l.get(...)`).
3. Render it in `app/template.html` (both compact and detailed cards).
4. Add/extend a unit test (see `tests/unit/test_enrich.py`, `test_job_cards.py`).
5. `dev.py build && dev.py check && dev.py test`.
