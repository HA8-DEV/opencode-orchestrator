# Security Policy

## Reporting a vulnerability

Please report suspected vulnerabilities privately via
[GitHub Security Advisories](https://github.com/HA8-DEV/opencode-orchestrator/security/advisories/new)
instead of opening a public issue. You should get an acknowledgement
within a few days; fixes are released as tagged versions.

## Scope notes

- The installer (`install.py`) only writes inside the OpenCode config
  directory you point it at (`~/.config/opencode` by default): agent
  Markdown files under `agents/`, the helper under `scripts/`, a small
  install manifest, and the `default_agent` key of `opencode.json(c)`.
  It makes no network calls. Existing files are backed up (`.bak-*`)
  before being overwritten or removed.
- The helper (`scripts/orchestrator.py serve`) binds to `127.0.0.1` by
  default and only exposes `.orchestrator/**` artifacts of the selected
  repository. Binding it to a non-loopback `--host` exposes those files
  to your network — do so only on networks you trust.
- Agent Markdown files are prompts, not code; the repository contains
  no executable plugins. Review any third-party agent/plugin files you
  add yourself.
