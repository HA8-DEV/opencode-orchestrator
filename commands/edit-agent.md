---
description: Edit one agent's config (model, permissions, prompt) with confirmation
agent: orchestrator
---

Edit one agent's configuration. $ARGUMENTS

Interpret the first word as the agent name and the rest as the requested change; if there is no rest, only show the current config and stop.

1. Read the installed agent file `~/.config/opencode/agents/<agent>.md` (and note any project-local override at `.opencode/agents/<agent>.md`). Summarise its current frontmatter (description, mode, model, permissions) for me — never print secrets if any are present.
2. If the change is only the model pin, delegate `orchestrator.py model set|unset` to `git-manager` instead of hand-editing the file.
3. Otherwise propose the exact diff (frontmatter and/or body) and WAIT for my Proceed / Adjust / Stop before applying anything.
4. On Proceed, delegate the edit to `fullstack-developer` with a brief containing: the exact lines to change, an instruction to back up the file first (`<agent>.md.bak-<timestamp>`), and the verification step. The edit triggers an `external_directory` prompt — that is expected; if it is rejected, stop and report, do not retry with other spellings or tools.
5. Verify afterwards by delegating `opencode debug agents` (via `git-manager`) and confirm the resolved config matches the intent. Report a short before/after summary.
