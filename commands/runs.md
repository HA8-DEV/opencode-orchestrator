---
description: List or clean up .orchestrator runs in this repository
agent: orchestrator
---

Manage `.orchestrator/` runs directly (do not spawn a subagent). $ARGUMENTS

- Default (empty or `list`): run `python ~/.config/opencode/scripts/orchestrator.py runs list --repo .` and show a concise table.
- If `$ARGUMENTS` asks to `clean`:
  1. Run `python ~/.config/opencode/scripts/orchestrator.py runs clean --repo . --dry-run` (forwarding `--older-than-days` or `--force` if given).
  2. Show what would be removed and wait for confirmation before running `runs clean` without `--dry-run`.
