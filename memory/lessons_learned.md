# Lessons Learned

> **Purpose:** Synthesized patterns from application outcomes, recruiter/interviewer feedback, and user corrections.

## Initial Baseline (Imported from 303 Historical Applications + Gmail, Nov 2026)
- **Direct Applications Outperform Job Boards:** Across 303 imported applications, **Direct** applications achieved a **4.1% screen rate** (4/97), more than **2.5x higher** than **SEEK** (**1.6%**, 2/127), while **LinkedIn** (0/50) and **Indeed** (0/24) produced **0% screen conversion**.
- **One-Click Apply Saturation:** Multiple SEEK One-Click rejections cite `>100 candidates applied` or `Position expired and closed`. High-volume One-Click Apply has very low ROI without direct follow-up or tailoring.
- **Salary Preference Knockouts:** Several SEEK rejections (e.g., Envirogroup, Zetta, Nerd Neighbour) were triggered automatically by salary-preference / screening-question mismatches.
- **Active Momentum in Telecoms / Field / Ops:** Recent Gmail threads (Nov 20–28, 2026) show active interview traction in Telecommunications Technician (Hawkmoon Solutions — Laura Alvarado / Tayy Alvarado) and Storeperson/Ops (Staff Australia).

## What's Working (Double Down)
- Direct applications & recruiter representation (e.g., Talent International / AWS, Atlassian direct, Hawkmoon Solutions).
- Tailored role-specific resumes (separate tracks for Senior Cloud/M365 vs. Telecoms/Field vs. Logistics/Ops).

## What's Not Working (Adjust or Stop)
- Untargeted LinkedIn/Indeed Easy Apply & SEEK One-Click Apply into >100-applicant pools.
- Answering screening/salary knockout questions misaligned with the role's band.

## Open Hypotheses to Test
- Does pairing Direct applications with a short, customized Hiring Manager note improve screen rate from 4.1% to >10%?
- Does focusing on 5–10 high-fit roles/week (with full `role-scout` + `application-tailor` workflow) outperform high-volume board applications?

## Operational lessons (2026-12)

### Derived fields must recompute, not skip on null
- Rule/fact: When deriving a pipeline field, use `if not l.get("field")` — a stored `"field": null` does not mean "already set".
- Why: `pool_warning` vanished from 72 listings after aggregators were reclassified, because the old guard was `if "pool_warning" not in l`.
- Scope: tool (build_dashboard / enrich)
- Confidence: confirmed
- Last verified: 2026-12-04

### DOM order is not queue order
- Rule/fact: In UI tests assert ranking via `qList()`, never via `document.querySelectorAll('.q')` order.
- Why: cards render inside per-category `<details>` groups, so DOM order follows category, not priority.
- Scope: tool (tests)
- Confidence: confirmed
- Last verified: 2026-12-04

### Bare `python3` can lose the venv
- Rule/fact: Always invoke `.venv/bin/python3` (or `scripts/dev.py`, which pins it).
- Why: PATH `python3` dropped the venv mid-session and produced confusing missing-module errors.
- Scope: tool
- Confidence: confirmed
- Last verified: 2026-12-04

### Detached children need stdin closed
- Rule/fact: Wrap detached runs as `nohup sh -c '... > log 2>&1 </dev/null' &`.
- Why: `encrypt_page.py` died with `init_sys_streams: Bad file descriptor` when it inherited a dead pty stdin.
- Scope: tool
- Confidence: confirmed
- Last verified: 2026-12-04

### Snapshot UI tests should encode invariants, not counts
- Rule/fact: Assert properties (direct-first ranking, filter obeys, search matches) instead of fixed counts/ids from one month's data.
- Why: hard-coded 5/29/17/15 and `AHPRA=1` failed on live-data drift and hid the real regressions.
- Scope: tool (tests)
- Confidence: confirmed
- Last verified: 2026-12-04

### Cheapest-capable is not the same as reliable (model routing)
- Rule/fact: Choose models for personal-data drafting by measured output-shape reliability, not by price; `qwen/qwen3.7-flash` returned empty completions and a provider 400 on 4 of 5 benchmark tasks, and `qwen/qwen3-235b-a22b-2507` corrupted a JSON key into `wrong游戏副本`.
- Why: benchmark of 2026-12-04 (`memory/model_benchmark.md`), 30 calls, $0.0021 - `deepseek-v4.1-flash-1017`, `glm-5.3-flash` and `deepseek-v3.2` scored 5/5; `glm-5.3` scored 4/5 by inventing a shell command instead of editing code.
- Scope: tool (scripts/openrouter_client.py, memory/model_routing.json)
- Confidence: tentative (one run, one sample per task)
- Last verified: 2026-12-04

### A too-strict check looks exactly like a model failure
- Rule/fact: Read the model's actual output before recording a benchmark failure; a correct `range(1, len(values))` fix was scored as failing because the check demanded one literal spelling, and a third "failure" came from an overwritten `return` in my own harness.
- Why: first benchmark run of 2026-12-04; two of three reported failures were bugs in the grading code, not the models.
- Scope: tool (any eval harness)
- Confidence: confirmed
- Last verified: 2026-12-04

