# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.4.0] - 2026-12-28

### Added

- Antigravity-style Mission Control Dashboard in `orchestrator.py serve`
  (`--open`, `--daemon`, `--stop`, `--config-dir`, `--knowledge-dir`):
  interactive SPA with 3s live polling, run progress KPIs, live focus
  banner, ordered steps checklist, worker/task cards with pinned model &
  heartbeat preview, approval/feedback gate (`POST /api/run/<run>/feedback`
  → `04-feedback.md`), activity timeline (`events.jsonl`), visual
  evidence gallery for images under `scratch/`, shared knowledge browser,
  and Agents & Doctor tab.
- OpenCode slash commands in `commands/`: `/dashboard`, `/doctor`,
  `/runs`, `/status`, and `/knowledge` so every feature can be invoked
  directly from OpenCode chat.
- Standalone uninstall scripts (`uninstall.py`, `uninstall.sh`,
  `uninstall.ps1`) with `--purge` support (removes the safety baseline
  block, `.bak-*` backups, and `orchestrator-knowledge/` in addition to
  shipped files and `default_agent` reset).
- Speed & quality overhaul:
  - All agents inherit the user's session model by default (removed
    forced free-tier `model:` pins); added `orchestrator.py model preset
    inherit|free-tier` to opt in/out in one command.
  - `orchestrator.md` now allows direct execution of `orchestrator.py`
    and read-only git inspection (`git status`/`diff`/`log`), removing
    unnecessary `git-manager` subagent spawns, and adds **Fast-Track
    Direct** (zero artifact/review ceremony for clear 1–3 file tasks).
  - Sharpened `fullstack-developer.md`, `planner.md`, `code-reviewer.md`,
    and `tester.md`, and updated slash commands to run `orchestrator.py`
    directly.
- New CLI subcommands: `focus`, `steps`, `heartbeat`, `feedback`,
  `runs list|clean`, `doctor [--check-models]`, `init --pattern --integrity`,
  and `--tag` filtering for `knowledge list|search`.
- `tests/test_agents.py` (and CI step) verifying all `agents/*.md` and
  `commands/*.md` have valid frontmatter, no UTF-8 BOM, and all routing
  targets in `orchestrator.md` exist.

### Fixed

- Stripped UTF-8 BOM from `agents/mcp-manager.md` and read frontmatter
  with `utf-8-sig` in `orchestrator.py` and `check_pinned_models.py`.
- `worktree list` now uses `Path.is_relative_to()` instead of string
  prefix matching; `knowledge add` appends a numeric suffix on
  same-second slug collisions; `record` / `upsert_board` / `state.json`
  use atomic temp-file writes; `install.py` `prune_backups` breaks ties
  deterministically using `(mtime_ns, stamp, counter)`.

## [1.3.0] - 2026-12-22

### Added

- Orchestrator prompt: tooling-awareness check — config reloads land
  live in running sessions, so before concluding a capability is
  missing (or at stall checkpoints) the Orchestrator inventories
  MCP/tools and re-searches shared knowledge instead of working
  around a gap that another tab may have just filled.
- `orchestrator.py watch` polls progress every `--interval-minutes`
  (default 5) with one-shot STALE alerts and a clean exit when all
  tasks are terminal; §8 now has long/parallel runs start it in the
  background before spawning workers, so a silent or stuck subagent
  surfaces on a timer instead of being waited on indefinitely.
- `orchestrator.py knowledge remove <id>` deletes a knowledge entry by
  ID or unique prefix and removes it from `.index.db`.
- `orchestrator.py serve` renders Markdown tables as real HTML `<table>`
  elements and displays a live per-task status table (`Age (min)` and
  `STALE`/`ACTIVE`/`DONE` badges) on run pages.
- `orchestrator.py model set|unset` prunes older `.bak-*` backups beyond
  the newest 5 per agent file.

### Fixed

- `orchestrator.py watch` now records announced stale tasks so alerts
  are one-shot per stale episode, keeps polling when the board is still
  empty before workers spawn, and treats `failed` as a terminal status.

## [1.2.0] - 2026-12-17

### Added

- `scripts/check_pinned_models.py` verifies the models pinned in agent
  frontmatter still exist in the models.dev catalog, and a weekly CI
  workflow (`.github/workflows/models-check.yml`, plus PRs touching
  `agents/**`) runs it — OpenCode 2.5.1 has no agent-level model
  fallback chain, so a deleted upstream model fails that subagent's
  spawn with `Model unavailable`. See "Models and fallback" in README.
- Slash commands in `commands/`, installed to
  `~/.config/opencode/commands/`: `/boost`, `/swarm` and `/teamwork`
  select the `orchestrator` agent and force the matching pattern.
- Shared cross-project knowledge base in the helper
  (`knowledge add|list|search|show`, stored under
  `<opencode-config>/orchestrator-knowledge/`): sessions do not share
  context between tabs/folders, so the Orchestrator now searches this
  base before planning and records verified reusable solutions after
  verification. Per-run `.orchestrator/` artifacts stay per-repo.
  Lookup is sqlite-indexed with an optional `--max-depth` subfolder
  scan (default: top level only); measured warm search over 5,000
  synthetic entries dropped from ~2s (full scan) to ~0.55s.
- Installer-applied safety permission baseline (marked
  `orchestrator-safety-baseline` block in the global config): prompt
  before accessing paths outside the project, deny credential
  directories, and prompt before destructive shell commands or edits
  to OpenCode's own config. Idempotent, backed up, skippable via
  `--no-safety-baseline`, and left in place by uninstall.
- Safety baseline v2 (appended on update to configs already carrying
  v1): deny OpenCode's own auth store, ask before editing git hooks or
  the Windows Startup folder, and ask before further destructive or
  download-and-exec shell patterns (LOLBins, publish/upload commands,
  execution-policy bypass). The installer now also prunes `.bak-*`
  backups beyond the newest 5 per file.
- Knowledge usability: Unicode-aware tokenization (diacritic queries
  such as Vietnamese match as typed), a duplicate-title warning on
  `add`, a self-written README inside the knowledge dir (excluded from
  search), and a clean error when `serve` cannot bind its port.
- Repository hygiene: `.editorconfig`, issue/PR templates, a release
  badge, and a hardened `install.ps1` that detects the Microsoft Store
  Python stub instead of launching it.
- Orchestrator prompt: search-before-you-build (delegate `researcher`
  to check official docs, upstream issues/PRs, and established
  libraries before designing from scratch, with findings cited in the
  plan) and an explicit cross-project scope rule — upstream bugs or
  better approaches elsewhere are recorded as findings with options,
  and another repo is only touched when the user expands scope.
- Safety baseline v3: deny edits under `C:/Windows/System32/*` and ask
  before shell commands mentioning `System32` or using recursive-delete
  spellings anywhere in the command (`rd`, `rmdir`, `rmtree`,
  `Remove-Item`) — a live test showed `cmd /c rd /s /q` previously
  deleted outside the project without prompting.
- `orchestrator.py status` progress/staleness check (report +
  heartbeat mtimes vs `--stale-after-minutes`) and Orchestrator §8
  wait discipline: record spawn time and expected duration per task,
  heartbeat files for long tasks, one follow-up on stale tasks, then
  retry/mark-failed instead of waiting unbounded on a silent subagent.
- `orchestrator.py model list|show|set|unset` manages per-agent model
  pins in the installed agents dir (frontmatter `model:` lines), with
  a backup before every write and `provider/model[#variant]`
  validation — the supported way to change or drop a pin instead of
  hand-editing frontmatter.
- `/edit-agent` slash command: shows an agent's current config,
  proposes the exact diff, waits for confirmation, then delegates the
  edit (with backup) and verifies the resolved config — model-only
  changes route through `orchestrator.py model set|unset`.

## [1.1.0] - 2026-12-14

### Added

- `--version` flags on `install.py` and `scripts/orchestrator.py`; the
  install manifest now records `orchestrator_version` so you can tell
  which release is installed.
- Repository automation: Dependabot (weekly GitHub Actions updates),
  a tag-triggered release workflow, `SECURITY.md`, a CI badge in the
  README, a ruff lint job in CI, and an expanded test matrix
  (Python 3.10–3.13 on Ubuntu + Windows).
- `.gitattributes` pins LF line endings for all text files.

### Changed

- CI: bump `actions/checkout` v4 → v7 and `actions/setup-python` v5 → v7
  (drops the Node 20 deprecation warning).
- Installer writes a manifest (`.opencode-orchestrator-manifest.json`) of
  shipped files; updating prunes agents that older versions shipped but
  newer ones removed (backed up first). User-owned agent files are never
  touched.

### Fixed

- Uninstall no longer deletes locally modified installed files: they are
  preserved as `.bak-*` backups (previously deleted outright).
- Installer no longer aborts midway on an empty or comment-only config
  file; inserting `default_agent` into an empty `{}` object keeps strict
  JSON (`.json`) valid; duplicate `default_agent` keys are all updated;
  uninstall resets `default_agent` regardless of spacing variants.
- `install.sh` falls back to `python` when `python3` is unavailable.
- Clear ruff findings in `install.py` (unused `sys` import) and
  `scripts/orchestrator.py` (redundant f-string prefix).
- Ignore local `.opencode/` session state in git.
- README: replace `<you>` clone URL placeholder with the actual repo
  owner, and fix the installed-agents path (`agents/`, not `agent/`) in
  the Vietnamese section.

## [1.0.0] - 2026-12-14

### Added

- `orchestrator` primary agent (Antigravity-style): pattern selection
  (Direct / Orchestrated / Boost / Swarm-like / Workflow / Teamwork),
  artifact-based planning with approval gates, exclusive file ownership,
  async subagent coordination and adversarial verification. Hard
  permission boundary: `edit`/`shell` denied except `.orchestrator/**`
  artifacts.
- Bundled subagents the orchestrator routes to (`scout`, `planner`,
  `fullstack-developer`, `code-reviewer`, `tester`, `debugger`,
  specialists, codebase-memory agents), with planner/executor model pairing.
- `scripts/orchestrator.py` helper CLI (stdlib only):
  - `init` — scaffold a `.orchestrator/<run>/` artifact run
  - `record` — worker report + shared board upsert
  - `worktree create|list|remove` — per-task git worktree isolation
  - `serve` — localhost artifact viewer
- Cross-platform installer (`install.py`, `install.sh`, `install.ps1`)
  with backup-on-overwrite, `--dry-run` and `--uninstall`.
- End-to-end tests for the helper CLI and installer (Windows + Ubuntu CI).
