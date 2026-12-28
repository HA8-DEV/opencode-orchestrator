# opencode-orchestrator

> Một primary agent cho OpenCode tự chia việc, giao cho subagent, theo dõi qua artifact và kiểm chứng — theo mẫu Antigravity Orchestrator, không cần plugin swarm nặng.

![License](https://img.shields.io/badge/license-MIT-blue)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![OpenCode](https://img.shields.io/badge/OpenCode-2.x-black)
![Tests](https://github.com/HA8-DEV/opencode-orchestrator/actions/workflows/tests.yml/badge.svg)
![Release](https://img.shields.io/github/v/release/HA8-DEV/opencode-orchestrator)

[English](#english) · [Tiếng Việt](#tiếng-việt)

## English

An **Antigravity-style orchestrator for OpenCode**, built from plain agent
Markdown files plus a small stdlib-only Python helper. No plugin, no
database, no daemon: the main agent is forbidden from editing code itself
(`edit`/`shell` denied, except its own `.orchestrator/**` artifacts) and
must delegate every change to specialist subagents, coordinate parallel
work safely, and verify results before reporting done.

### Features

- **Pattern selection (speed-first)** — Direct, **Fast-Track Direct**
  (1–3 file tasks with zero artifact/review overhead — matches native
  `build` speed), Orchestrated, Boost (deep bug), Swarm-like (breadth),
  Workflow (repeatable fan-out/fan-in), Teamwork (long, multi-milestone).
- **Reviewable artifacts** — per-run `00-request.md`,
  `01-implementation-plan.md`, `02-progress.md` (shared board),
  `03-walkthrough.md`, plus a worker-owned `reports/<task>.md`.
- **Local helper CLI & Antigravity-style Mission Control Dashboard**
  (`orchestrator.py`): scaffold runs (`init --pattern --integrity`),
  track live focus (`focus`), ordered steps (`steps`), worker
  heartbeats (`heartbeat`), and approval gates (`feedback`); manage
  per-task **git worktrees**; serve a **localhost Mission Control
  dashboard** (`serve --open`, with live auto-refresh, worker cards,
  activity timeline, visual evidence gallery, approval buttons, and
  knowledge browser); inspect/clean runs (`runs list|clean`), run
  environment diagnostics (`doctor`), and maintain a shared
  cross-project **knowledge base** (`knowledge add/list/search/show/remove`
  with `--tag` filtering). Search is sqlite-indexed and scans the top
  level only unless `--max-depth` widens it.
- **Conflict-safe parallelism** — exclusive file ownership, sequential
  integration points, optional worktree isolation per worker.
- **Adversarial verification** — coder self-check → independent review →
  independent test run → findings sent back to the coder (max 2 rounds),
  with an integrity level (`development`/`strict`).
- **Session-model inheritance by default** — every agent (primary and
  subagents) inherits the session model you chose in OpenCode for full
  quality, with zero forced downgrade. Optional one-command
  `orchestrator.py model preset free-tier` enables the free planner/executor
  split (`opencode/big-pickle`, `opencode/deepseek-v4.1-flash-free`,
  `opencode/mimo-v2.6-flash-free`).

### Install

Requirements: OpenCode 2.x with access to the models above (or edit the
`model:` lines first), Python 3.9+ for the helper, git for worktrees.

```bash
git clone https://github.com/HA8-DEV/opencode-orchestrator.git
cd opencode-orchestrator
./install.sh            # Windows: .\install.ps1
# or: python3 install.py --dry-run   (preview only)
```

The installer copies `agents/*.md` → `~/.config/opencode/agents/`,
`commands/*.md` → `~/.config/opencode/commands/` (the `/boost`,
`/swarm`, `/teamwork`, `/edit-agent`, `/dashboard`, `/doctor`, `/runs`,
`/status` and `/knowledge` slash commands),
`scripts/orchestrator.py` → `~/.config/opencode/scripts/`, backs up any
overwritten files, and sets `"default_agent": "orchestrator"` in your
`opencode.json(c)`. Restart OpenCode and start a new session.

To update later, just re-run the installer: locally edited files are
backed up before overwrite, and agents removed in newer versions are
backed up and pruned (tracked via a manifest in your config dir).
Uninstall likewise preserves your edits as `.bak-*` backups instead of
deleting them; your own agent files are never touched.

Manual install works too: copy the two folders and set `default_agent`
yourself.

### Usage

Just talk to the (default) Orchestrator normally, e.g.:

```text
Thêm tính năng đăng nhập bằng JWT có refresh token và test đầy đủ
/boost sửa race condition trong session cache, phải có test tái hiện
swarm: migrate 3 module độc lập sang ESM, mỗi module một worker
teamwork: chuyển toàn bộ API từ Express sang Fastify kèm test suite
kiểm tra mọi file trong docs/ theo checklist này, trả bảng pass/fail từng file
```

Helper CLI (usually run by the delegated `git-manager`, or by you):

```bash
python ~/.config/opencode/scripts/orchestrator.py init --repo . --title "My feature"
python ~/.config/opencode/scripts/orchestrator.py record --repo . --run <run> \
  --task T1 --owner fullstack-developer --status done \
  --summary "..." --files "src/a.py" --evidence "pytest 3 passed"
python ~/.config/opencode/scripts/orchestrator.py worktree create --repo . --run <run> --task T1
python ~/.config/opencode/scripts/orchestrator.py worktree list   --repo . --run <run>
python ~/.config/opencode/scripts/orchestrator.py worktree remove --repo . --run <run> --task T1 --delete-branch
python ~/.config/opencode/scripts/orchestrator.py serve           --repo . --daemon --open   # http://127.0.0.1:8765/
python ~/.config/opencode/scripts/orchestrator.py serve           --repo . --stop
python ~/.config/opencode/scripts/orchestrator.py focus           --repo . --run <run> --phase "Coding" --text "Implementing API"
python ~/.config/opencode/scripts/orchestrator.py steps           --repo . --run <run> --step "Plan|done" --step "Implement|in_progress"
python ~/.config/opencode/scripts/orchestrator.py heartbeat       --repo . --run <run> --task T1 --note "tests passing"
python ~/.config/opencode/scripts/orchestrator.py feedback        --repo . --run <run> --status approved --comment "LGTM"
python ~/.config/opencode/scripts/orchestrator.py runs list       --repo .
python ~/.config/opencode/scripts/orchestrator.py doctor          --repo . --check-models
python ~/.config/opencode/scripts/orchestrator.py knowledge add --title "Fix X" --problem "..." --solution "..." --tags "a,b" --evidence "..."
python ~/.config/opencode/scripts/orchestrator.py knowledge search <keywords>   # shared across folders/tabs
python ~/.config/opencode/scripts/orchestrator.py knowledge remove <id>         # delete an obsolete entry
python ~/.config/opencode/scripts/orchestrator.py status --repo . --run <run>   # task progress/staleness check
python ~/.config/opencode/scripts/orchestrator.py watch --repo . --run <run>    # poll every 5 min, ALERT on stale tasks
python ~/.config/opencode/scripts/orchestrator.py model list                    # per-agent model pins
python ~/.config/opencode/scripts/orchestrator.py model set planner opencode/big-pickle
python ~/.config/opencode/scripts/orchestrator.py model unset tester            # back to inheriting the session model
python ~/.config/opencode/scripts/orchestrator.py model preset free-tier          # optional free planner/executor pins
python ~/.config/opencode/scripts/orchestrator.py model preset inherit            # reset all agents to session model
```

### Uninstall

```bash
./uninstall.sh          # Windows: .\uninstall.ps1
# or: python uninstall.py --dry-run
# or: python uninstall.py --purge   (also removes safety baseline, .bak-* backups & shared knowledge)
```

Removes the shipped agent/command files + helper and resets
`default_agent` to `build` (preserving locally modified files as
`.bak-*` backups). Your projects' `.orchestrator/` data is not touched.
Pass `--purge` if you also want to remove the `orchestrator-safety-baseline`
block, `.bak-*` backups, and `orchestrator-knowledge/`.

### Models and fallback

By default, **all agents inherit the session model** you pick in OpenCode
so subagents never downgrade your quality or stall on slow/unavailable
free models. To opt into the free planner/executor split (or switch back):

```bash
python ~/.config/opencode/scripts/orchestrator.py model preset free-tier
python ~/.config/opencode/scripts/orchestrator.py model preset inherit
```

The `free-tier` preset pins:

| Agent(s) | Pinned model |
|---|---|
| `planner`, `code-reviewer` | `opencode/big-pickle` |
| `fullstack-developer` | `opencode/deepseek-v4.1-flash-free` |
| `tester` | `opencode/mimo-v2.6-flash-free` |

Failure behaviour (OpenCode 2.5.1, verified experimentally):

- Transient provider errors (connection reset, timeout) are retried
  automatically.
- There is **no agent-level model fallback chain** in this version.
  If a pinned model is removed upstream, spawning that subagent fails
  with `Model unavailable: <provider/model>`; the primary agent keeps
  running and the Orchestrator *may* route around the broken subagent,
  but treat a deleted model as breakage to fix, not a supported path.
- A weekly CI check (`scripts/check_pinned_models.py` against
  models.dev) flags deleted pins before users hit them; run it locally
  after editing any pin.
- To opt out of pinning, delete the `model:` line from the agent file
  and it inherits the session model.

### Access scope (which folders agents may touch)

Which paths an agent can read/edit is governed by V2 permission rules
(`action`/`resource`/`effect` = `allow`|`ask`|`deny`, last match wins).
A path outside the active project/location is checked against
`external_directory` *before* the tool's own `read`/`edit` rules.
Project `.opencode` discovery walks from the working directory up to
the filesystem root. Three practical modes (all verified on
OpenCode 2.5.1 / Windows):

- **Locked down** — ask first, then allow exact roots:

  ```jsonc
  {
    "permissions": [
      { "action": "external_directory", "resource": "*", "effect": "ask" },
      { "action": "external_directory", "resource": "C:/Users/<you>/reference/*", "effect": "allow" },
      { "action": "read", "resource": "C:/Users/<you>/reference/*", "effect": "allow" },
      { "action": "edit", "resource": "C:/Users/<you>/reference/*", "effect": "deny" }
    ]
  }
  ```

  The last three rules open that tree read-only. Per-agent rules
  (frontmatter `permissions:` or `agents.<id>.permissions`) append
  after global ones and win for that agent — how `orchestrator` here
  denies `edit`/`shell`.
- **Default (permissive)** — V2 starts from a wildcard allow, so
  outside paths are *not* prompted unless you add rules (base rules
  still ask before reading `.env`). "No rules" effectively means
  whole-disk read/edit access for tools; remember `shell` always runs
  with your OS-user authority, and `external_directory` is only
  strictly enforced for the shell working directory.
- **Wide open, one run** — `opencode run --auto` auto-approves
  everything not explicitly denied, for that run only; an explicit
  `deny` always wins.

To open whole drives, prefer enumerating roots
(`C:/Users/<you>/projects/*`, `D:/reference/*`) over `"*"`, and keep
explicit denies for credential dirs (`~/.ssh/*`, cloud configs).
Denying `shell` outright is the reliable fence for read-only agents.

**Safety baseline (applied by default on install).** The installer adds
a marked (`orchestrator-safety-baseline`) permission block to your
global config: prompt before any access outside the project, deny
credential directories (`~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.kube`,
`~/.config/gh`), and prompt before destructive shell commands
(`git push`, `git reset --hard`, `rm`/`Remove-Item`, `format`,
`shutdown`, `reg`, …) or edits to OpenCode's own config. It is
idempotent and backed up, can be skipped with `--no-safety-baseline`,
and is deliberately left in place by uninstall (delete the marked
block to opt out later). Normal in-project work and safe commands
(`git status`, running tests) stay prompt-free. Later revisions also
deny edits under `C:/Windows/System32/*` and prompt on shell commands
mentioning `System32` or using recursive-delete spellings anywhere in
the command (`rd`, `rmdir`, `rmtree`, `Remove-Item`) — pattern lists
raise the bar but cannot cover every interpreter spelling, so the
prompt (and OS ACLs) remain the real fence for `shell`.

### Project layout

```text
agents/            orchestrator + the subagents it routes to
commands/          /boost /swarm /teamwork /edit-agent slash commands
scripts/           orchestrator.py (init/record/heartbeat/focus/steps/feedback/worktree/status/watch/runs/doctor/model/knowledge/serve)
docs/ARCHITECTURE.md
tests/             end-to-end tests for the helper and installer
install.py/.sh/.ps1
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for how Antigravity's
patterns map onto OpenCode and what is adapted vs. native.

### Development

```bash
python tests/test_orchestrator_tool.py
python tests/test_installer.py
python tests/test_check_models.py
python tests/test_agents.py
ruff check install.py scripts tests
```

## Tiếng Việt

Cài xong, mở session mới là Orchestrator làm agent chính: nó không tự sửa
code (quyền `edit`/`shell` bị khóa, trừ thư mục `.orchestrator/` của chính
nó) mà tự chia việc cho `scout`, `fullstack-developer`, `code-reviewer`,
`tester`, `debugger`…; việc song song được tách worktree riêng khi dùng
git, và mọi kết quả đều qua review + test độc lập trước khi báo xong.

Cài đặt nhanh (Windows):

```powershell
git clone https://github.com/HA8-DEV/opencode-orchestrator.git
cd opencode-orchestrator
.\install.ps1
```

Gỡ cài đặt: `.\uninstall.ps1` (hoặc `.\uninstall.ps1 --purge` để xóa luôn khối phân quyền an toàn, file `.bak-*` và `orchestrator-knowledge/`).
Mặc định mọi subagent dùng chung model của session để giữ nguyên tốc độ và chất lượng; nếu muốn tách sang bộ model free thì chạy `orchestrator.py model preset free-tier` (hoặc `inherit` để hoàn lại).
Nếu một model được pin bị xóa khỏi catalog, spawn đúng subagent đó sẽ lỗi
`Model unavailable` (agent chính không bị ảnh hưởng); CI kiểm tra hằng tuần
rằng các model pin còn tồn tại (`python scripts/check_pinned_models.py`).
Kèm sẵn 9 slash command ngay trong ô nhập lệnh: `/boost`, `/swarm`, `/teamwork`, `/edit-agent`, `/dashboard` (mở dashboard trực quan kiểu Antigravity trên localhost), `/doctor`, `/runs`, `/status` và `/knowledge`.

## License

MIT — see [LICENSE](LICENSE).
