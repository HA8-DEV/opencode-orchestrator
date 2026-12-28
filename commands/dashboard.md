---
description: Launch or stop the Antigravity-style Mission Control dashboard on localhost
agent: orchestrator
---

Manage the Mission Control dashboard for this repository directly (do not spawn a subagent). $ARGUMENTS

- If `$ARGUMENTS` starts with `stop`: run `python ~/.config/opencode/scripts/orchestrator.py serve --repo . --stop`.
- Otherwise: run `python ~/.config/opencode/scripts/orchestrator.py serve --repo . --daemon --open` (forwarding `--port <N>` if specified) and `python ~/.config/opencode/scripts/orchestrator.py runs list --repo .`.
- Reply concisely with the dashboard URL, PID, and active runs summary.
