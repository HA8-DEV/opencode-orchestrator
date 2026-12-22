---
description: Search, list, show, add, or remove entries in the shared cross-project knowledge base
agent: orchestrator
---

Query or manage the shared cross-project knowledge base. $ARGUMENTS

Route `$ARGUMENTS` to `python ~/.config/opencode/scripts/orchestrator.py knowledge ...` via `git-manager`:
- Empty or `list ...`: `knowledge list` (pass `--tag` / `--limit` if given).
- `show <id>`, `remove <id>`, or `add ...`: run the matching subcommand directly (for `remove`, confirm if the ID prefix is ambiguous or destructive).
- Any other keywords (or `search ...`): run `knowledge search <keywords>` (forwarding `--tag <tag>` if specified) and summarize matching entries; offer to `show <id>` for details.
