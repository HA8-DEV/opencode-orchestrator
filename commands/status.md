---
description: Check task progress, staleness, and dashboard feedback for an orchestrator run
agent: orchestrator
---

Check current run status and staleness. $ARGUMENTS

1. Identify the target run: use the run ID from `$ARGUMENTS`, or if omitted, delegate `runs list --repo .` (via `git-manager`) / inspect `.orchestrator/` to pick the most recent run.
2. Delegate `git-manager` to run:
   `python ~/.config/opencode/scripts/orchestrator.py status --repo . --run <run>`
3. Read `<run>/02-progress.md`, `<run>/state.json`, and `<run>/04-feedback.md` (if present) to check live focus, steps checklist, and any user approval/change-request from the dashboard.
4. Report a concise summary: progress, any `STALE` tasks, and any pending feedback.
