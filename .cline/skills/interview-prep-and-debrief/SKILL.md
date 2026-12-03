---
name: interview-prep-and-debrief
description: "Prepares tailored interview guides, maps behavioural STAR stories, runs mock interviews, and conducts structured post-interview debriefs that feed the adaptive learning system. Triggers on: prep me for this interview, mock interview, debrief my interview, interview questions for."
---
# Interview Prep & Debrief

## 0. Step 0
Load `prompt-upgrader` first: company, stage and timing resolved from the
pipeline. Pass the upgraded spec to `interview-coach`.

## 1. Preparation (`interview-coach`)
Read `profile/master_profile.md`, `profile/star_stories.md`,
`memory/adaptation_rules.md`, and the company dossier in `research/`.
Create `/Users/s/job-search/interviews/<company-slug>_<stage>_prep.md` with:
- Likely technical / architecture / domain questions for this role and stage.
- Behavioural questions mapped to specific stories in `star_stories.md`.
- 3–5 sharp questions for Sam to ask the interviewer(s).
- Pitfalls from `memory/lessons_learned.md`.

## 2. Post-interview debrief (required after every round)
- Use `templates/interview_debrief_template.md` → save to
  `interviews/<company-slug>_<stage>_debrief.md`.
- Update status: `python3 /Users/s/job-search/scripts/job_cli.py update`.
- Log the signal:
  ```bash
  python3 /Users/s/job-search/scripts/job_cli.py log-feedback --category interview --company "<Company>" --signal "..." --lesson "..."
  ```
- Update `profile/star_stories.md`, `memory/lessons_learned.md` and
  `memory/adaptation_rules.md` with concrete improvements.
