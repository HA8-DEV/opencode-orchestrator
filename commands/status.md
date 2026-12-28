---
description: Check task progress, staleness, and dashboard feedback for an orchestrator run
agent: orchestrator
---

Check current run status directly (do not spawn a subagent). $ARGUMENTS

1. Pick the run ID from `$ARGUMENTS` (or run `python ~/.config/opencode/scripts/orchestrator.py runs list --repo .` to pick the latest run).
2. Run `python ~/.config/opencode/scripts/orchestrator.py status --repo . --run <run>`.
3. Read `<run>/02-progress.md`, `<run>/state.json`, and `<run>/04-feedback.md` (if present) for live focus, steps checklist, and dashboard feedback.
4. Report progress, any `STALE` tasks, and any pending feedback concisely.
