# Cline environment setup

Set up: 2026-12-04 · Machine: macOS (Ss-MacBook-Air) · Cline version at setup: 4.1.28

This documents how Cline is configured for Sam's job-search environment: what was
imported from the other agents' configs, where it lives, and how to keep it current.
**The pipeline itself is unchanged** — nothing in `data/`, `app/`, `scripts/` or
`memory/user_preferences.json` was edited by this setup.

## 1. Where Cline reads configuration

| Scope | Path | What lives there |
|---|---|---|
| Global rules | `~/.cline/rules/` (also read: `~/Documents/Cline/Rules/`, `~/.agents/AGENTS.md`) | `sam-global.md` |
| Global skills | `~/.cline/skills/<name>/SKILL.md` | 10 generic skills (below) |
| Global workflows | `~/.cline/workflows/` | (empty — repo workflow is project-scoped) |
| Project rules | `/Users/s/job-search/AGENTS.md` (auto-loaded) | Full operating protocol (Sections 0–10) |
| Project skills | `/Users/s/job-search/.cline/skills/<name>/SKILL.md` | 5 job-search skills |
| Project workflows | `/Users/s/job-search/.cline/workflows/` | `daily-refresh.md` |
| Provider / app state | `~/.cline/data/settings/*.json`, `~/.cline/data/globalState.json` | Untouched (OpenRouter + DeepSeek Flash, auto-approve already on) |

`~/Documents/Cline/Rules/sam-global.md` is a **symlink** to `~/.cline/rules/sam-global.md`
so both of Cline's global-rule search paths resolve to one file. Do not edit the copy.

## 2. Global skills — `~/.cline/skills/`

| Skill | Imported from | Why it is global |
|---|---|---|
| `prompt-upgrader` | Antigravity `~/.gemini/skills` (richer body) + CodeGPT trigger line | Step 0 runs on *every* message, in any workspace |
| `commit-message` | `.perplexicode/skills/` | Conventional Commits from the staged diff |
| `debug-playbook` | `.perplexicode/skills/` | Reproduce → hypothesise → verify → fix |
| `write-tests` | `.perplexicode/skills/` | Add tests in the project's existing framework |
| `code-reviewer` | `.perplexicode/agents/code-reviewer.md` (subagent → skill) | Severity-ordered review of the diff |
| `debugger` | `.perplexicode/agents/debugger.md` | Hypothesis-driven root-cause hunt |
| `explorer` | `.perplexicode/agents/explorer.md` | Read-only "where is it / how does it flow" |
| `test-writer` | `.perplexicode/agents/test-writer.md` | Focused tests for a module or change |
| `browser-automation` | CodeGPT (`SKILL.md` + `browser.mjs`) | Headless QA: console/network/DOM/screenshot |
| `game-development` | CodeGPT (`SKILL.md` + `game.mjs`, `bytes.mjs`, `ide.mjs`, `archive.mjs`, `engines.md`) | Run-and-look loop for any game engine |

## 3. Project skills — `/Users/s/job-search/.cline/skills/`

Copied verbatim from `~/.codegpt/skills/` (they reference this repo's absolute
paths and the two-agent protocol, so they belong with the repo, not the machine):

- `job-search-orchestrator` — Step 0, context load, delegation map, learning loop
- `job-refresh` — daily Gmail → pipeline → dashboard → Drive refresh
- `job-pipeline-sync` — Gmail/Drive comms reconciliation (read-only defaults)
- `job-application-engine` — research → tailor → PDF → recruiter gate
- `interview-prep-and-debrief` — prep guides and post-interview debriefs

## 4. Workflow — `.cline/workflows/daily-refresh.md`

One-command version of the refresh loop (`/daily-refresh`): run, check
`data/last_run.json`, report only deltas, then `guardrail_check.py` + unit test.

## 5. What came from where (and what was deliberately not imported)

**Antigravity / Gemini (`~/.gemini/`)**
- `config/rules/sam-global.md` → `~/.cline/rules/sam-global.md` (Step 0 flow, the
  non-job-search override clause, the `~/.codegpt/bin/node` PATH note, collaboration rules).
- `GEMINI.md` and `~/.gemini/config/rules/sam-global.md` were the source for the existing
  `/Users/s/job-search/AGENTS.md`, which Cline loads automatically — so the full 10-section
  protocol already applies in Cline with no duplication.
- **Not imported:** the `gmail`, `gdrive`, `figma`, `mobbin`, `netlify` and
  `data-agent-kit` Antigravity *plugins*. They are editor plugin binaries backed by
  OAuth tokens held by Antigravity. Cline has no equivalent handshake for them, and
  copying tokens into `~/.cline/data/settings/cline_mcp_settings.json` would break
  AGENTS.md §7 (never store credentials). Gmail/Drive work stays in Antigravity or
  goes through `gcloud`/the repo scripts.

**CodeGPT (`~/.codegpt/`)**
- The six job-search skills + `browser-automation` + `game-development` and their
  bundled `.mjs` runner scripts. Frontmatter was reduced to Cline's required
  `name` + `description`; the CodeGPT-only `allowed-tools` key was dropped (Cline
  governs tool use via auto-approve settings). The skill bodies only call `node`,
  `git` and plain shell commands, so they work unchanged.
- **Not imported:** `settings.json` (CodeGPT's internal tool toggles, meaningless here)
  and `mcp_config.json` (empty). The originals are left untouched so CodeGPT keeps working.

**Perplexity / Perplexicode (`.perplexicode/` in this repo)**
- The three skills and the four subagent prompts were converted to Cline skills (a
  Perplexity "agent" is just a specialised prompt, and Cline loads skills on demand —
  the same on-demand behaviour, with correct frontmatter).

## 6. Design decisions

- **Rules vs skills.** Only what must apply to *every* message went into a rule. Everything
  else is a skill so it costs ~100 tokens of metadata until it is actually needed.
- **Global vs project.** Job-search skills hard-code `/Users/s/job-search/...` paths, so they
  are project-scoped: in another repo they cannot fire and misroute work. Generic dev skills
  are global so they work in any workspace.
- **No hooks were added.** Cline hooks execute shell commands on lifecycle events. That is a
  standing code-execution surface, and nothing in this setup needs it — the `launchd` refresh
  agent (`com.samludwig.jobsearch.refresh`) already covers the scheduled case.
- **One canonical copy per file.** CodeGPT and Gemini keep their own copies; this setup does
  not fork their content silently. When a skill changes, update the CodeGPT/Antigravity source
  first, then re-copy (`cp`) into `~/.cline/skills` or `.cline/skills` and re-diff.

## 7. Verification

```bash
# Cline can see the config
ls ~/.cline/rules ~/.cline/skills ~/.cline/workflows
ls /Users/s/job-search/.cline/skills /Users/s/job-search/.cline/workflows
# every SKILL.md frontmatter must name its own directory
python3 - <<'PY'
import re, pathlib
for root in [pathlib.Path.home()/".cline/skills", pathlib.Path("/Users/s/job-search/.cline/skills")]:
    for sk in sorted(root.glob("*/SKILL.md")):
        head = sk.read_text().split("---")[1]
        name = re.search(r"^name:\s*(\S+)", head, re.M).group(1).strip('"')
        assert name == sk.parent.name, f"name mismatch: {sk} -> {name}"
        print("ok", sk.parent.name)
PY
# the workflow and rules are readable markdown
head -20 /Users/s/job-search/.cline/workflows/daily-refresh.md
```

## 8. Known gaps / follow-ups (not fixed here)

1. **RESOLVED 2026-12-04 — Sam confirmed: 8+ years, AZ-104 held.**
   `memory/user_preferences.json` and `profile/fact_inventory.json` were already correct;
   the stale "6+ years / AZ-104 not held" text lived in `HANDOFF.md`,
   `agents/subagent_specs.md`, `templates/*`, the imported skills and the
   scouting/matching guardrails (`job_scout`, `seek_sync`, `semantic_matcher`,
   `backend_sync` fallback, dashboard answer bank). All aligned on the same day.
2. **Pre-existing (not caused by this setup): scraped ad text can trip the guardrail.**
   A live ad in `data/listings.json` contains the literal "WWCC" in its description, so
   `app/command_center.html` fails `guardrail_check.validate_all` ("forbidden token
   'WWCC'"). Fix at the source: redact forbidden tokens from ad text in
   `scripts/build_dashboard.py` before embedding it, or stop embedding full descriptions.
2. **`references/` does not exist.** `AGENTS.md` §3A and the skills point at
   `/Users/s/job-search/references/job_search_reference.md`; only `templates/` and
   `docs/` exist locally. Restore it from Drive/`job-search-1` or amend §3A.
3. **Memory filenames in AGENTS.md §5** (`lessons.md`, `writing_style.md`, `outcomes.md`,
   `playbooks.md`, `open_questions.md`) do not all exist; the repo has
   `lessons_learned.md`, `adaptation_rules.md`, `feedback_log.jsonl`, `prompt_log.jsonl`.
4. **MCP servers are unconfigured** (`~/.cline/data/settings/cline_mcp_settings.json` is `{}`).
   Candidates if wanted later: a Gmail/Drive read-only MCP (needs OAuth), and the Antigravity
   `agentapi` binary if it exposes an MCP endpoint.
5. **Workflow discovery is version-dependent.** If `/daily-refresh` does not appear in the
   slash menu, the same instructions are in the `job-refresh` skill — nothing is lost.

