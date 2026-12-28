# Architecture — Antigravity patterns mapped to OpenCode

This project ports the *working patterns* of Google Antigravity's
Orchestrator / Boost / Swarm / Workflow (`/run-workflow`) / Teamwork to
OpenCode, using only agent Markdown files and environment primitives
OpenCode already has. Nothing here requires a plugin runtime.

## Pattern mapping

| Antigravity | This project | Mechanism |
|---|---|---|
| Orchestrator (planner + fast executor, one chat) | `orchestrator` primary + executor subagents | Primary plans/splits/spot-checks, never edits code (`edit` denied except `.orchestrator/**`), runs read-only git inspection and `orchestrator.py` directly (zero `git-manager` hops); uses **Fast-Track Direct** for 1–3 file tasks. |
| `/boost` (implement → challenge → fix → re-verify) | Boost pipeline in the Orchestrator prompt | One concrete check first (repro/benchmark/edge list), challenger subagent different from the coder, max 2 rounds, orchestrator spot-check. |
| `/swarm` (coordinator + shared board + verifier) | Swarm-like mode | Parallel workers on disjoint scopes, board = `.orchestrator/<run>/02-progress.md` (single writer), sequential integration, final verifier pass. |
| Dynamic Workflows (same steps over many items) | Workflow mode | Identical brief template per item, structured one-line result per item, fan-in table on the board. |
| `/teamwork` (scoping interview → milestones → adversarial gates) | Teamwork mode | Phase-1 scoping with a Proceed gate, milestone gates, fresh-context handoffs via artifacts, integrity levels (`development`/`strict`). |
| Artifacts (plan / progress / walkthrough / focus / steps) | `.orchestrator/<run>/*.md` + `state.json` + Mission Control `serve` | Markdown artifacts + live focus (`focus`), ordered checklist (`steps`), approval gate (`feedback`/`04-feedback.md`), activity timeline (`events.jsonl`), and localhost Antigravity-style dashboard at `127.0.0.1`. |
| Progress polling & heartbeats | `status`, `watch`, `heartbeat` | Per-task report/heartbeat staleness detection, periodic polling with one-shot `STALE` alerts, and `runs list|clean` + `doctor` diagnostics. |
| Model pairing & config | `agents/*.md`, `model`, `/edit-agent` | Per-agent `model:` frontmatter pins managed safely via `orchestrator.py model` (with backup pruning) and `/edit-agent`. |
| Cross-project memory | `orchestrator.py knowledge` | Global sqlite-indexed Markdown knowledge base (`add/list/search/show/remove`, `--tag` filter) shared across repos/tabs. |
| Worktrees per worker | `orchestrator.py worktree` | Per-task branch + `.orchestrator-worktrees/<run>/<task>`; dirty worktrees refuse removal; merge is a single-owner sequential step. |

## Adaptations and limits

- **Localhost Mission Control Dashboard.** Antigravity renders
  interactive artifact cards inside the IDE; OpenCode previews Markdown
  files natively, and `serve --open` provides a self-contained localhost
  dashboard (`127.0.0.1:8765`) with live 3s polling, focus banner,
  steps checklist, worker cards, approval/feedback buttons
  (`04-feedback.md`), activity timeline, visual evidence gallery,
  knowledge search, and `doctor` health checks.
- **No peer-to-peer worker messaging.** Workers report to the
  orchestrator; the board file is the shared state, written by one
  writer to avoid concurrent-edit conflicts. Each worker owns its
  `reports/<task>.md` and `scratch/<task>/` instead.
- **No automatic worktree spawn.** OpenCode subagents share the
  workspace; isolation is created explicitly through the helper CLI
  before spawning parallel coders, and only when committing to the task
  branch is authorized. Otherwise execution falls back to sequential.
- **Opt-in model pairing.** All agents inherit the session model by
  default for full quality and speed; `orchestrator.py model preset free-tier`
  (or `inherit`) toggles per-subagent frontmatter pins in one command.
- **Trust model is prompt + permissions.** The hard boundary is the
  V2 permission list (edit/shell deny, artifact allowlist). Everything
  else is disciplined prompting: briefs must be self-contained because
  subagents start with fresh context.
