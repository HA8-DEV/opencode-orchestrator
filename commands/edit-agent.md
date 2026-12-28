---
description: Edit one agent's config (model, permissions, prompt) with confirmation
agent: orchestrator
---

Edit one agent's configuration. $ARGUMENTS

Interpret the first word as the agent name and the rest as the requested change; if there is no rest, only show the current config and stop.

1. Read `~/.config/opencode/agents/<agent>.md` (and note any `.opencode/agents/<agent>.md` override). Summarize its current frontmatter (`description`, `mode`, `model`, `permissions`) without printing any secrets.
2. If the change is only the model pin (or a preset `inherit` / `free-tier`), run `python ~/.config/opencode/scripts/orchestrator.py model set|unset|preset ...` directly.
3. Otherwise propose the exact diff and WAIT for Proceed / Adjust / Stop before applying anything.
4. On Proceed, delegate the edit to `fullstack-developer` with the exact lines, an instruction to back up `<agent>.md.bak-<timestamp>` first, and verification.
5. Verify afterwards by running `python ~/.config/opencode/scripts/orchestrator.py doctor --repo .` and report a short before/after summary.
