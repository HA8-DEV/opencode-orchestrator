---
description: Launch or stop the Antigravity-style Mission Control dashboard on localhost
agent: orchestrator
---

Manage the Mission Control dashboard for this repository. $ARGUMENTS

- If `$ARGUMENTS` starts with `stop`: delegate `git-manager` to run:
  `python ~/.config/opencode/scripts/orchestrator.py serve --repo . --stop`
- Otherwise: delegate `git-manager` to start the dashboard in the background and open it in the browser:
  `python ~/.config/opencode/scripts/orchestrator.py serve --repo . --daemon --open`
  (If `$ARGUMENTS` specifies a port like `8800` or `--port 8800`, pass `--port <N>`.)
- Also run `python ~/.config/opencode/scripts/orchestrator.py runs list --repo .` in the same delegation if helpful, and reply with the dashboard URL, PID, and active runs summary.
