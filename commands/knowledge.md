---
description: Search, list, show, add, or remove entries in the shared cross-project knowledge base
agent: orchestrator
---

Query or manage the shared cross-project knowledge base directly (do not spawn a subagent). $ARGUMENTS

Run `python ~/.config/opencode/scripts/orchestrator.py knowledge ...`:
- Empty or `list ...`: `knowledge list` (forward `--tag` / `--limit` if given).
- `show <id>`, `remove <id>`, or `add ...`: run the matching subcommand directly (confirm before `remove` if ambiguous or destructive).
- Any other keywords (or `search ...`): run `knowledge search <keywords>` (forward `--tag <tag>` if given) and summarize matching entries.
