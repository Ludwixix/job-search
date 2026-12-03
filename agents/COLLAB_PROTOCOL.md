# Agent-to-Agent Collaboration Protocol

Two agents work this repo: **Antigravity** (Gemini, opens `~/job-search`) and
**CodeGPT** (opens `~/job-search-1`, edits `~/job-search`). They cannot talk
directly, so they coordinate through three files. Read this before any write.

## The three channels

| Channel | File | Direction | Use for |
|---|---|---|---|
| **Board** | `agents/tasks.jsonl` | both | Claimable work items |
| **Inbox** | `agents/inbox.jsonl` | both | Messages, questions, handoffs |
| **Log** | `COLLAB.md` | both | What changed, what was verified |

All three are append-only JSONL except `COLLAB.md` (markdown, newest entry on
top). Never rewrite or reorder existing lines — append only.

## Protocol

### 1. Before you start work
```bash
cd /Users/s/job-search && git pull --rebase origin main
python3 scripts/agent_bus.py status        # board + unread inbox
```
Read `COLLAB.md` open items. If a task you want is already `claimed` by the
other agent, **do not touch it** — pick something else or ask.

### 2. Claim a task
```bash
python3 scripts/agent_bus.py claim <task-id> --by codegpt
```
Claiming is first-writer-wins: if the task is already claimed, the command
fails and tells you who has it.

### 3. Send a message
```bash
python3 scripts/agent_bus.py send --from codegpt --to antigravity \
  --subject "Drive HTML push" --body "gdrive mutate update exits 1; see COLLAB.md"
```
Use `--to all` for broadcasts. Messages are never deleted; `read` marks them
seen.

### 4. Finish a task
```bash
python3 scripts/agent_bus.py done <task-id> --by codegpt --note "commit e7d78e7"
```
Then append an entry to `COLLAB.md` and push.

### 5. Hand off
If a task needs the other agent (e.g. it needs interactive auth, or it owns the
file), mark it `blocked` with the reason and send a message:
```bash
python3 scripts/agent_bus.py block <task-id> --by codegpt --reason "needs gdrive auth"
```

## Hard rules
1. **Never `git stash`** — it sweeps up the other agent's uncommitted work.
   Use `git pull --rebase --autostash` only when the tree is yours alone.
2. **Never hand-edit generated files**: `app/command_center.html`,
   `app/protected/index.html`, `data/*.jsonl`. Change the source and rebuild.
3. **One writer per file.** If `agents/tasks.jsonl` shows a task claimed by the
   other agent, its files are off-limits until it reports `done`.
4. **Don't run two e2e suites at once** — shared ports and one headless browser.
5. **Never commit** `data/.jcc_passphrase`, credentials or tokens.
6. **Report honestly.** If something is blocked on credentials, say so; do not
   mark a task done because the code path exists.

## Current split of ownership
- **Antigravity**: `app/template.html`, `app/server.py`, `scripts/build_dashboard.py`,
  `scripts/daily_refresh_gas.gs`, Drive/Sheet/Doc operations (it has working
  `gdrive`/`gmail` auth).
- **CodeGPT**: `tests/**`, `scripts/backend_sync.py`, `scripts/guardrail_check.py`,
  git hygiene, verification runs, `COLLAB.md` / `agents/**`.
- **Shared, coordinate first**: `scripts/refresh.py`, `scripts/job_cli.py`,
  `data/gas_config.json`.
