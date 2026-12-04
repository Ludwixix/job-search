# Model benchmark — 2026-12-04

Purpose: choose tier assignments in `memory/model_routing.json` from evidence
rather than price. Non-personal sample text only (fabricated companies:
Northwind, Globex, Acme). Every result is a **deterministic** check — nothing
was graded by opinion.

- Runner: `/tmp/bench.py` (not committed; imports `scripts/openrouter_client.py`)
- Calls: 30 (6 models x 5 tasks), `temperature=0.1`, `max_tokens` 200-600
- **Spend: $0.00210** against a $0.25 hard cap (no top-tier calls)
- Settings in force: `provider.data_collection="deny"`,
  `provider.require_parameters=true` on JSON tasks, `models` array unused
  (explicit `model=` per call)

## Tasks and pass criteria

| # | Task | Deterministic check |
|---|---|---|
| a | Fix an off-by-one in `count_increases`; return code only | must contain `count += 1`, must contain `range(len(values) - 1)` or `range(1, len(values))`, must not contain the buggy `range(len(values))` |
| b | Wrong-company scan (target Northwind, draft says Acme) | JSON parses; `wrong_company is true`; `found` contains "Acme" |
| c | Extract title/company/location/salary to JSON | JSON parses; `salary_min == 120000`; `salary_max == 135000`; `company == "Northwind Logistics"` |
| d | Rewrite a paragraph with **no invented numbers** | zero digits in output; length 60-400 chars |
| e | Fact-check 40% claim against 20% fact | JSON parses; `verdict == "mismatch"`; `verified_value` has 20; `draft_value` has 40 |

## Results

| tier | model | a | b | c | d | e | score |
|---|---|---|---|---|---|---|---|
| cheap | `deepseek/deepseek-v4.1-flash-1017` | PASS | PASS | PASS | PASS | PASS | **5/5** |
| cheap | `z-ai/glm-5.3-flash` | PASS | PASS | PASS | PASS | PASS | **5/5** |
| cheap | `qwen/qwen3.7-flash` | FAIL | PASS | FAIL | FAIL | FAIL | **1/5** |
| mid | `deepseek/deepseek-v3.2` | PASS | PASS | PASS | PASS | PASS | **5/5** |
| mid | `z-ai/glm-5.3` | FAIL | PASS | PASS | PASS | PASS | **4/5** |
| mid | `qwen/qwen3-235b-a22b-2507` | FAIL | FAIL | PASS | PASS | PASS | **3/5** |

Per-call cost ranged from $0.00001 to $0.00051 (largest: `z-ai/glm-5.3`).
Latency 0.4-9.4 s; the empty-completion cases dominated.

## Failures in detail (verbatim excerpts)

**`qwen/qwen3.7-flash` (1/5) — unusable, not merely weak.**
- `a_edit`: `HTTP 400 {"error":{"message":"Provider returned error","metadata":{"raw":"... invalid_parameter_error ..."}}}` — upstream rejected the request.
- `c_extract`, `d_rewrite`, `e_fact_check`: `empty completion` after the retry (H6 fired and still empty).

**`qwen/qwen3-235b-a22b-2507` (3/5) — malformed JSON key.**
- `b_wrong_company` returned `{"wrong游戏副本": true, "found": "Acme Corp"}` — the required key was corrupted into garbage CJK text. A consumer reading `wrong_company` gets `None`.
- `a_edit` returned `{"error": "The provided code contains an off-by-one error ..."}` — an explanation instead of code.

**`z-ai/glm-5.3` (4/5) — hallucinated a shell command.**
- `a_edit` returned `{"args": {"command": "sed -i \"1s/#\\!/bin\\/bash/...\" start-server.sh && ./start-server.sh"}}` — it invented a script to patch rather than editing the function. Strong instruction-following failure on "return only the corrected code".

No model that produced a response failed (d) or (e). The failures cluster on (a),
the task that demands strict output shape and no prose.

## Observations relevant to the pipeline

- The real risk on this workload is **output-shape drift** (garbage keys, prose
  instead of code, invented tool calls), not arithmetic or context handling.
  Every `bespoke_docs` pass parses JSON and rejects anything else, so such a
  model produces a hard validation failure and burns a retry, not a silent error.
- A model can be perfectly cheap and still be a **transport-level** problem
  (`qwen3.7-flash`): repeated empty completions and a provider-side 400.
- `deepseek/deepseek-v3.2` at $0.394/M matched the 5/5 of a $0.065/M model on
  these tasks, so price is not a proxy for reliability here.

## Recommendations

**Applied (2026-12-04, quality over cost):**
- `qwen/qwen3.7-flash` removed from `cheap` — failed 4/5 with transport errors
  and would have been the *default* for public ad tasks. New order:
  `deepseek/deepseek-v4.1-flash-1017`, `z-ai/glm-5.3-flash`.
- `qwen/qwen3-235b-a22b-2507` removed from `mid` — it corrupted a JSON key
  (`wrong游戏副本`), and `mid` was its fallback path.
- `recruiter_review` moved from `mid` to **`top`**. This pass is the
  fabrication / wrong-company gate before Sam sees a draft, so its model list
  must not degrade to a mid model on fallback to save ~$0.005 per review. The
  caller already passed the top-tier model explicitly; this change aligns the
  tier list with that intent instead of contradicting it.

**Not applied:**
- Do not switch `recruiter_review` to `model=None` for the cheaper mid tier.
  That was evaluated and rejected: it trades a truthfulness gate for cents.
- `z-ai/glm-5.3` stays in `mid` strictly as a fallback behind
  `deepseek/deepseek-v3.2`; it must not be the head (fails strict-output-shape
  tasks).
- Top tier is untested by design (cost); it stays
  `anthropic/claude-sonnet-5.5`, `openai/gpt-5.1`, `x-ai/grok-4.3`.
- Cheap-tier models must not handle personal-data tasks: the guard in
  `route()` remains the enforcement, and nothing here suggests relaxing it.


## Limitations

- 5 tasks, 1 sample each, 1 run per model: this is a smoke screen, not a
  statistical benchmark. Do not read a 4/5 vs 5/5 gap as precise.
- The first harness run was aborted by a bug in the runner (an overwritten
  `return` in the fact-check function) and a check that rejected the equally
  valid `range(1, len(values))` fix. Both were fixed before the run reported
  above; that aborted run cost ~$0.0001 and its rows are not included.
- `a_edit` is deliberately strict about output shape, which over-weights
  instruction-following versus raw capability.
- Judgements about *resume prose quality* cannot be made deterministically and
  were not attempted.
