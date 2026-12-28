---
description: Run environment diagnostics on OpenCode config, agents, worktrees, and pinned models
agent: orchestrator
---

Run Orchestrator diagnostics directly (do not spawn a subagent). $ARGUMENTS

1. Run `python ~/.config/opencode/scripts/orchestrator.py doctor --repo . --check-models` (omit `--check-models` if `$ARGUMENTS` says `offline`).
2. Summarize `[OK]`, `[WARN]`, and `[FAIL]` items concisely and propose exact fixes for any warning or failure.
