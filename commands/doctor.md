---
description: Run environment diagnostics on OpenCode config, agents, worktrees, and pinned models
agent: orchestrator
---

Run Orchestrator diagnostics for this repository and OpenCode installation. $ARGUMENTS

1. Delegate `git-manager` to run:
   `python ~/.config/opencode/scripts/orchestrator.py doctor --repo . --check-models`
   (Omit `--check-models` if `$ARGUMENTS` says `offline`.)
2. Summarize the `[OK]`, `[WARN]`, and `[FAIL]` checks concisely, and propose exact remediation steps if any warning or failure appears.
