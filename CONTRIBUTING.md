# Contributing

Thanks for helping improve opencode-orchestrator.

## Development

Requirements: Python 3.11+ (3.9+ works for the helper itself), git.

```bash
python tests/test_orchestrator_tool.py
python tests/test_installer.py
python tests/test_check_models.py
ruff check install.py scripts tests
```

Both suites must pass on your platform before opening a PR. CI also runs
them on Ubuntu and Windows.

## Guidelines

- Keep the helper stdlib-only; no new runtime dependencies.
- The Orchestrator's hard boundary is its V2 `permissions` list
  (edit/shell deny, `.orchestrator/**` allow, subagent allow). Do not
  weaken it without discussing the change.
- Subagent routing in `agents/orchestrator.md` must only reference
  agents that ship in `agents/`. If you add an agent there, add its
  file and mention it in the routing table.
- Update `CHANGELOG.md` under an "Unreleased" heading for user-visible
  changes.
- Keep artifacts, worktrees and caches out of commits (see `.gitignore`).
