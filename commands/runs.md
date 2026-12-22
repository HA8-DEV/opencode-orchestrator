---
description: List or clean up .orchestrator runs in this repository
agent: orchestrator
---

Manage `.orchestrator/` runs for this repository. $ARGUMENTS

- Default (empty or `list`): delegate `git-manager` to run `python ~/.config/opencode/scripts/orchestrator.py runs list --repo .` and present a concise summary table (run ID, pattern, progress `done/total`, stale count, approval status, title).
- If `$ARGUMENTS` asks to `clean`:
  1. First delegate `python ~/.config/opencode/scripts/orchestrator.py runs clean --repo . --dry-run` (forwarding `--older-than-days` or `--force` if requested).
  2. Show what would be removed and wait for user confirmation before running `runs clean` without `--dry-run`.
