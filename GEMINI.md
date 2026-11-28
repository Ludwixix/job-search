# Global rules — Sam Ludwig's environment

## Step 0 on every message: Prompt Analysis & Upgrade
Before any tool call, delegation or answer, load the `prompt-upgrader` skill and upgrade Sam's raw message into a structured spec:
1. Run `python3 /Users/s/job-search/scripts/upgrade_prompt.py "<raw message>"`. It gives intent, live pipeline context and guardrails from `memory/user_preferences.json`.
2. Refine the draft with conversation context. Resolve "1", "yes", "done" and "it" against the previous turn. Keep every part of a multi-part request. State assumptions. Ask only questions that genuinely block the work.
3. Start the reply with `🎯 Interpreted as: ...` (display mode in `user_preferences.json`). Overrides: `/raw` skips the upgrade, `/upgrade` previews only, `show prompt` shows the full spec.
4. Execute the spec, run its VERIFY checks, and report against its OUTPUT CONTRACT. Pass the upgraded spec, not the raw text, to any subagent.

Protocol: `/Users/s/job-search/templates/prompt_upgrade_framework.md`. Job-search work then continues with the `job-search-orchestrator` skill.
