#!/usr/bin/env python3
"""Local Antigravity-style orchestration helpers for OpenCode.

Subcommands:
  init      Scaffold an artifact run under .orchestrator/<run>/
  record    Write one worker report and upsert its board row
  heartbeat Append a timestamped worker heartbeat note
  focus     Update the run's live focus banner
  steps     Manage the run's ordered steps checklist
  feedback  Record user approval / change request / comment
  worktree  Create/list/remove per-task git worktrees
  serve     Antigravity-style localhost mission control dashboard
  status    Per-task progress check: last-update age + STALE flags
  watch     Poll progress every few minutes, alerting on stale tasks
  runs      List or clean up .orchestrator runs
  doctor    Verify OpenCode config, agents, worktrees, and model pins
  model     Per-agent model pin: list/show/set/unset
  knowledge Shared cross-project memory: add/list/search/show/remove entries

Only stdlib is used. The viewer binds to 127.0.0.1 by default and only
exposes .orchestrator artifacts of the selected repository.
"""

import argparse
import html
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.request
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

VERSION = "1.4.0"

ARTIFACT_FILES = (
    "00-request.md",
    "01-implementation-plan.md",
    "02-progress.md",
    "03-walkthrough.md",
)
EXTRA_ARTIFACT_FILES = ("04-feedback.md",)
MEDIA_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
MEDIA_CONTENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
}
VALID_PATTERNS = ("orchestrated", "boost", "swarm", "workflow", "teamwork")
VALID_INTEGRITY = ("development", "strict")
VALID_STEP_STATUSES = ("pending", "in_progress", "done", "skipped", "failed")
VALID_APPROVAL_STATUSES = ("approved", "changes-requested", "comment")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------

def slugify(text, fallback="run"):
    ascii_text = (
        unicodedata.normalize("NFKD", text)
        .encode("ascii", "ignore")
        .decode("ascii")
    )
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_text).strip("-").lower()[:48]
    return slug.strip("-") or fallback


def validate_name(value, label):
    if not NAME_RE.fullmatch(value) or ".." in value:
        raise SystemExit(f"ERROR: invalid {label}: {value!r}")
    return value


def git_text(repo, *args, check=True):
    proc = subprocess.run(
        ["git", *args], cwd=str(repo), text=True, capture_output=True
    )
    if check and proc.returncode != 0:
        raise SystemExit(
            f"ERROR: git {' '.join(args)} failed:\n{proc.stdout}{proc.stderr}"
        )
    return proc


def repo_root(path):
    """Git top-level if inside a repo, otherwise the resolved path."""
    proc = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=str(Path(path).resolve()),
        text=True,
        capture_output=True,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return Path(proc.stdout.strip()).resolve()
    return Path(path).resolve()


def orchestrator_root(repo):
    return repo_root(repo) / ".orchestrator"


def locate_run(repo, run):
    base = orchestrator_root(repo).resolve()
    run_dir = (base / validate_name(run, "run")).resolve()
    if run_dir.parent != base or not run_dir.is_dir():
        raise SystemExit(f"ERROR: run not found: {run_dir}")
    return run_dir


def clean_cell(value):
    text = " ".join(str(value or "").split()).replace("|", "/").strip()
    return text or "-"


def iso_now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def atomic_write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def run_state_path(run_dir):
    return run_dir / "state.json"


def _parse_request_meta(run_dir):
    req = run_dir / "00-request.md"
    title = run_dir.name
    pattern = "orchestrated"
    integrity = "development"
    created = ""
    if not req.is_file():
        return title, pattern, integrity, created
    for line in req.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("# Request — "):
            title = line[len("# Request — ") :].strip() or title
        elif line.startswith("# Request - "):
            title = line[len("# Request - ") :].strip() or title
        elif line.startswith("- Pattern: "):
            val = line[len("- Pattern: ") :].strip().lower()
            if val in VALID_PATTERNS:
                pattern = val
        elif line.startswith("- Integrity: "):
            val = line[len("- Integrity: ") :].strip().lower()
            if val in VALID_INTEGRITY:
                integrity = val
        elif line.startswith("- Created: "):
            created = line[len("- Created: ") :].strip()
    return title, pattern, integrity, created


def load_run_state(run_dir):
    title, pattern, integrity, created = _parse_request_meta(run_dir)
    default_state = {
        "title": title,
        "pattern": pattern,
        "integrity": integrity,
        "created": created,
        "focus": {"text": "", "phase": "", "updated_at": ""},
        "steps": [],
        "approval": {
            "status": "pending",
            "comment": "",
            "updated_at": "",
        },
    }
    path = run_state_path(run_dir)
    if not path.is_file():
        return default_state
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default_state
    if not isinstance(loaded, dict):
        return default_state
    for key in ("title", "pattern", "integrity", "created"):
        if isinstance(loaded.get(key), str) and loaded[key]:
            default_state[key] = loaded[key]
    if isinstance(loaded.get("focus"), dict):
        default_state["focus"].update(loaded["focus"])
    if isinstance(loaded.get("steps"), list):
        default_state["steps"] = loaded["steps"]
    if isinstance(loaded.get("approval"), dict):
        default_state["approval"].update(loaded["approval"])
    return default_state


def save_run_state(run_dir, state):
    atomic_write_text(
        run_state_path(run_dir), json.dumps(state, indent=2, ensure_ascii=False) + "\n"
    )


def append_event(run_dir, kind, message, **extra):
    payload = {"ts": iso_now(), "kind": kind, "message": message}
    payload.update(extra)
    events_file = run_dir / "events.jsonl"
    try:
        with events_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except OSError:
        pass


def read_events(run_dir, limit=100):
    events_file = run_dir / "events.jsonl"
    if not events_file.is_file():
        return []
    items = []
    for line in events_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except ValueError:
            continue
    return items[-limit:]


def latest_heartbeat_note(run_dir, task):
    hb = run_dir / "scratch" / task / "heartbeat.md"
    if not hb.is_file():
        return ""
    lines = [
        line.strip()
        for line in hb.read_text(encoding="utf-8", errors="replace").splitlines()
        if line.strip()
    ]
    return lines[-1] if lines else ""


def record_feedback(run_dir, status, comment=""):
    if status not in VALID_APPROVAL_STATUSES:
        raise SystemExit(
            f"ERROR: invalid feedback status: {status!r} "
            f"(want {', '.join(VALID_APPROVAL_STATUSES)})"
        )
    state = load_run_state(run_dir)
    now_str = iso_now()
    clean_comment = (comment or "").strip()
    if status in ("approved", "changes-requested"):
        state["approval"] = {
            "status": status,
            "comment": clean_comment,
            "updated_at": now_str,
        }
    else:
        state["approval"]["comment"] = clean_comment or state["approval"].get("comment", "")
        state["approval"]["updated_at"] = now_str
    save_run_state(run_dir, state)

    fb_path = run_dir / "04-feedback.md"
    header = "# Feedback & Approval Log\n\n" if not fb_path.exists() else ""
    existing = fb_path.read_text(encoding="utf-8", errors="replace") if fb_path.exists() else ""
    block = f"## [{now_str}] {status}\n\n{clean_comment or '(no comment)'}\n\n"
    atomic_write_text(fb_path, header + existing + block)
    append_event(
        run_dir,
        "feedback",
        f"Approval {status}" + (f": {clean_comment[:120]}" if clean_comment else ""),
        status=status,
    )
    return state["approval"], fb_path


# --------------------------------------------------------------------------
# init: artifact scaffold
# --------------------------------------------------------------------------

REQUEST_TEMPLATE = """# Request — {title}

- Created: {created}
- Pattern: {pattern}
- Integrity: {integrity}

## Goal

TODO: one observable outcome.

## Non-goals

TODO.

## Context / constraints

TODO.

## Acceptance criteria and verification

| # | Requirement | Verification (exact check) |
|---|---|---|
| R1 | TODO | TODO |

## Assumptions / open questions

TODO.
"""

PLAN_TEMPLATE = """# Implementation plan — {title}

## Milestones

| # | Milestone | Tasks | Depends on | Gate |
|---|---|---|---|---|
| M1 | TODO | T1 | - | reviewer + tester |

## Tasks and file ownership

| Task | Owner agent | Owned files/dirs | Depends on | Acceptance |
|---|---|---|---|---|
| T1 | fullstack-developer | TODO | - | TODO |

## Risks / rollback

TODO.
"""

PROGRESS_TEMPLATE = """# Progress board — {title}

Single writer: orchestrator. Workers write reports/<task>.md instead.

| Task | Owner | Status | Files | Evidence | Blocker |
|---|---|---|---|---|---|
"""

WALKTHROUGH_TEMPLATE = """# Walkthrough — {title}

Status: BLOCKED

## Summary

TODO.

## Requirement → verification → result

| Requirement | Verification | Result |
|---|---|---|
| R1 | TODO | TODO |

## Risks / follow-ups

TODO.
"""


def cmd_init(args):
    root = repo_root(args.repo)
    run = args.slug or (
        datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + slugify(args.title)
    )
    validate_name(run, "run")
    run_dir = orchestrator_root(root) / run
    if run_dir.exists() and not args.force:
        raise SystemExit(f"ERROR: run already exists: {run_dir} (use --force to reuse)")

    created = iso_now()
    pattern = getattr(args, "pattern", None) or "orchestrated"
    integrity = getattr(args, "integrity", None) or "development"
    values = {
        "title": args.title,
        "created": created,
        "pattern": pattern,
        "integrity": integrity,
    }
    templates = {
        "00-request.md": REQUEST_TEMPLATE,
        "01-implementation-plan.md": PLAN_TEMPLATE,
        "02-progress.md": PROGRESS_TEMPLATE,
        "03-walkthrough.md": WALKTHROUGH_TEMPLATE,
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "reports").mkdir(exist_ok=True)
    (run_dir / "scratch").mkdir(exist_ok=True)
    for name, template in templates.items():
        target = run_dir / name
        if args.force and target.exists():
            continue
        atomic_write_text(target, template.format(**values))
    if not (args.force and run_state_path(run_dir).exists()):
        save_run_state(
            run_dir,
            {
                "title": args.title,
                "pattern": pattern,
                "integrity": integrity,
                "created": created,
                "focus": {"text": "", "phase": "", "updated_at": ""},
                "steps": [],
                "approval": {"status": "pending", "comment": "", "updated_at": ""},
            },
        )
    append_event(run_dir, "init", f"Initialized {pattern} run: {args.title}")

    print(f"RUN={run}")
    print(f"RUN_DIR={run_dir}")
    print(f"BOARD={run_dir / '02-progress.md'}")
    return 0


# --------------------------------------------------------------------------
# record: worker report + board upsert
# --------------------------------------------------------------------------

def upsert_board(run_dir, task, owner, status, files, evidence, blocker):
    board = run_dir / "02-progress.md"
    content = board.read_text(encoding="utf-8") if board.exists() else PROGRESS_TEMPLATE.format(
        title=run_dir.name, created=""
    )
    row = (
        f"| {clean_cell(task)} | {clean_cell(owner)} | {clean_cell(status)} "
        f"| {clean_cell(files)} | {clean_cell(evidence)} | {clean_cell(blocker)} |"
    )
    lines = content.splitlines()
    prefix = f"| {clean_cell(task)} |"
    for idx, line in enumerate(lines):
        if line.strip().startswith(prefix):
            lines[idx] = row
            break
    else:
        lines.append(row)
    atomic_write_text(board, "\n".join(lines).rstrip() + "\n")


def cmd_record(args):
    run_dir = locate_run(args.repo, args.run)
    validate_name(args.task, "task")
    report = run_dir / "reports" / f"{args.task}.md"
    body = f"""# {args.task} — {args.owner}

- Status: {args.status}
- Files: {args.files or "-"}

## Summary

{args.summary or "TODO"}

## Evidence

{args.evidence or "-"}

## Blocker / risks

{args.blocker or "-"}
"""
    atomic_write_text(report, body)
    upsert_board(
        run_dir, args.task, args.owner, args.status,
        args.files, args.evidence, args.blocker,
    )
    append_event(
        run_dir,
        "record",
        f"{args.task} ({args.owner}) -> {args.status}",
        task=args.task,
        owner=args.owner,
        status=args.status,
    )
    print(f"REPORT={report}")
    print(f"BOARD={run_dir / '02-progress.md'}")
    return 0


# --------------------------------------------------------------------------
# worktree: per-task isolation
# --------------------------------------------------------------------------

def worktree_entries(root):
    out = git_text(root, "worktree", "list", "--porcelain").stdout
    entries = []
    current = {}
    for line in out.splitlines() + [""]:
        if line.startswith("worktree "):
            current = {"path": line[9:].strip()}
        elif line.startswith("branch "):
            current["branch"] = line[7:].strip()
        elif line.startswith("HEAD "):
            current["head"] = line[5:].strip()
        elif not line and current:
            entries.append(current)
            current = {}
    return entries


def cmd_worktree_create(args):
    root = repo_root(args.repo)
    validate_name(args.run, "run")
    validate_name(args.task, "task")
    wt_path = (root / ".orchestrator-worktrees" / args.run / args.task).resolve()
    branch = f"{args.branch_prefix}/{args.run}/{args.task}"

    for entry in worktree_entries(root):
        if Path(entry["path"]).resolve() == wt_path:
            print("EXISTS=True")
            print(f"WORKTREE={wt_path}")
            print(f"BRANCH={branch}")
            print(f"TASK={args.task}")
            print(f"RUN={args.run}")
            return 0
    if wt_path.exists():
        raise SystemExit(f"ERROR: destination exists but is not a registered worktree: {wt_path}")

    branch_exists = (
        git_text(root, "show-ref", "--verify", f"refs/heads/{branch}", check=False).returncode == 0
    )
    if branch_exists:
        git_text(root, "worktree", "add", str(wt_path), branch)
    else:
        git_text(root, "worktree", "add", "-b", branch, str(wt_path), args.base)

    print("EXISTS=False")
    print(f"WORKTREE={wt_path}")
    print(f"BRANCH={branch}")
    print(f"TASK={args.task}")
    print(f"RUN={args.run}")
    run_dir = orchestrator_root(root) / args.run
    if run_dir.is_dir():
        append_event(run_dir, "worktree", f"Created worktree {args.task} ({branch})", task=args.task)
    return 0


def cmd_worktree_list(args):
    root = repo_root(args.repo)
    prefix = (root / ".orchestrator-worktrees").resolve()
    if args.run:
        validate_name(args.run, "run")
        prefix = (root / ".orchestrator-worktrees" / args.run).resolve()
    for entry in worktree_entries(root):
        path = Path(entry["path"]).resolve()
        if path.is_relative_to(prefix):
            branch = entry.get("branch", "-").removeprefix("refs/heads/")
            print(f"{branch}\t{entry.get('head', '-')}\t{path}")
    return 0


def cmd_worktree_remove(args):
    root = repo_root(args.repo)
    validate_name(args.run, "run")
    validate_name(args.task, "task")
    wt_path = (root / ".orchestrator-worktrees" / args.run / args.task).resolve()
    branch = f"{args.branch_prefix}/{args.run}/{args.task}"

    if not wt_path.exists():
        raise SystemExit(f"ERROR: worktree not found: {wt_path}")
    dirty = git_text(wt_path, "status", "--porcelain").stdout.strip()
    if dirty and not args.force:
        print(f"ERROR: worktree is dirty, refusing to remove: {wt_path}", file=sys.stderr)
        print(dirty, file=sys.stderr)
        return 2

    cmd = ["worktree", "remove"] + (["--force"] if args.force else []) + [str(wt_path)]
    git_text(root, *cmd)
    print(f"REMOVED_WORKTREE={wt_path}")
    try:
        wt_path.parent.rmdir()
    except OSError:
        pass

    if args.delete_branch:
        flag = "-D" if args.force else "-d"
        git_text(root, "branch", flag, branch)
        print(f"DELETED_BRANCH={branch}")
    run_dir = orchestrator_root(root) / args.run
    if run_dir.is_dir():
        append_event(run_dir, "worktree", f"Removed worktree {args.task}", task=args.task)
    return 0


# --------------------------------------------------------------------------
# serve: localhost artifact viewer
# --------------------------------------------------------------------------

def inline_md(text):
    escaped = html.escape(text, quote=True)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
        r'<a href="\2" rel="noopener">\1</a>',
        escaped,
    )
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    return escaped


def render_markdown(text):
    out, code, table_rows, in_code, in_list = [], [], [], False, False

    def close_list():
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    def is_table_sep(row):
        return bool(row) and all(
            set(cell) <= {"-", ":", " "} and "-" in cell for cell in row
        )

    def flush_table():
        if not table_rows:
            return
        out.append("<table>")
        if len(table_rows) >= 2 and is_table_sep(table_rows[1]):
            header = "".join(f"<th>{inline_md(cell)}</th>" for cell in table_rows[0])
            out.append(f"<thead><tr>{header}</tr></thead>")
            body_rows = table_rows[2:]
        else:
            body_rows = table_rows
        if body_rows:
            out.append("<tbody>")
            for row in body_rows:
                cells = "".join(f"<td>{inline_md(cell)}</td>" for cell in row)
                out.append(f"<tr>{cells}</tr>")
            out.append("</tbody>")
        out.append("</table>")
        table_rows.clear()

    for raw in text.splitlines():
        line = raw.rstrip()
        if line.strip().startswith("```"):
            flush_table()
            if in_code:
                out.append("<pre><code>" + html.escape("\n".join(code)) + "</code></pre>")
                code, in_code = [], False
            else:
                close_list()
                in_code = True
            continue
        if in_code:
            code.append(line)
            continue
        if line.lstrip().startswith("|"):
            close_list()
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            table_rows.append(cells)
            continue
        flush_table()
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            close_list()
            level = len(heading.group(1))
            out.append(f"<h{level}>{inline_md(heading.group(2))}</h{level}>")
            continue
        item = re.match(r"^\s*[-*]\s+(.*)$", line)
        if item:
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{inline_md(item.group(1))}</li>")
            continue
        close_list()
        if line.strip():
            out.append(f"<p>{inline_md(line.strip())}</p>")
    if in_code:
        out.append("<pre><code>" + html.escape("\n".join(code)) + "</code></pre>")
    flush_table()
    close_list()
    return "\n".join(out)


PAGE_CSS = """
body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:900px;padding:0 1rem;line-height:1.55;background:#0d1117;color:#e6edf3}
a{color:#58a6ff} pre{background:#161b22;padding:1rem;overflow:auto;border-radius:8px}
code{background:#161b22;padding:.1rem .3rem;border-radius:4px} pre code{padding:0}
table{border-collapse:collapse;width:100%;margin:1rem 0}
th,td{border:1px solid #30363d;padding:.4rem .6rem;text-align:left}
th{background:#161b22}
.badge{display:inline-block;padding:.1rem .45rem;border-radius:999px;font-size:.8em;font-weight:600}
.badge-stale{background:#6e1b1b;color:#ffb4b4}
.badge-active{background:#1f3a5f;color:#9ecbff}
.badge-done{background:#1b4721;color:#9be9a8}
li{margin:.2rem 0} .crumb{opacity:.75;font-size:.9em}
"""


def render_live_status_html(run_dir, stale_after_minutes=15, now_ts=None):
    rows = parse_board_rows(run_dir)
    if not rows:
        return "<p><em>No tasks recorded on the board yet.</em></p>"
    board = run_dir / "02-progress.md"
    board_mtime = board.stat().st_mtime if board.exists() else None
    now = time.time() if now_ts is None else now_ts
    trs = []
    for row in rows:
        last = task_last_update(run_dir, row["task"])
        if last is None:
            last = board_mtime
        age_min = int((now - last) // 60) if last is not None else -1
        terminal = row["status"].strip().lower() in TERMINAL_STATUSES
        stale = (not terminal) and age_min >= stale_after_minutes
        if stale:
            badge = "<span class='badge badge-stale'>STALE</span>"
        elif terminal:
            badge = "<span class='badge badge-done'>DONE</span>"
        else:
            badge = "<span class='badge badge-active'>ACTIVE</span>"
        age_text = str(age_min) if age_min >= 0 else "-"
        trs.append(
            "<tr>"
            f"<td>{html.escape(row['task'])}</td>"
            f"<td>{html.escape(row['owner'])}</td>"
            f"<td>{html.escape(row['status'])}</td>"
            f"<td>{age_text}</td>"
            f"<td>{badge}</td>"
            "</tr>"
        )
    return (
        "<h2>Live status</h2>"
        "<table><thead><tr><th>Task</th><th>Owner</th><th>Status</th>"
        "<th>Age (min)</th><th>Health</th></tr></thead>"
        f"<tbody>{''.join(trs)}</tbody></table>"
    )


def page_html(title, body, refresh_sec=0):
    refresh_tag = (
        f"<meta http-equiv='refresh' content='{int(refresh_sec)}'>"
        if refresh_sec and refresh_sec > 0
        else ""
    )
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"{refresh_tag}"
        f"<title>{html.escape(title)}</title><style>{PAGE_CSS}</style></head>"
        f"<body>{body}</body></html>"
    )


def safe_artifact_file(run_dir, rel):
    rel = (rel or "").lstrip("/")
    if rel in ARTIFACT_FILES or rel in EXTRA_ARTIFACT_FILES:
        candidate = (run_dir / rel).resolve()
    elif rel.startswith("reports/") and rel.endswith(".md"):
        candidate = (run_dir / rel).resolve()
    elif rel.startswith("scratch/") and rel.endswith("/heartbeat.md"):
        candidate = (run_dir / rel).resolve()
    else:
        return None
    if not candidate.is_relative_to(run_dir.resolve()) or not candidate.is_file():
        return None
    return candidate


def safe_media_file(run_dir, rel):
    rel = (rel or "").lstrip("/")
    if not rel.startswith("scratch/"):
        return None
    candidate = (run_dir / rel).resolve()
    if not candidate.is_relative_to((run_dir / "scratch").resolve()):
        return None
    if not candidate.is_file() or candidate.suffix.lower() not in MEDIA_EXTENSIONS:
        return None
    return candidate


def list_run_dirs(orch_root):
    if not orch_root.is_dir():
        return []
    return sorted(
        (p for p in orch_root.iterdir() if p.is_dir()),
        key=lambda p: p.name,
        reverse=True,
    )


def agent_models_map(agents_dir=None):
    adir = model_agents_dir(agents_dir)
    result = {}
    if not adir.is_dir():
        return result
    for path in sorted(adir.glob("*.md")):
        result[path.stem] = frontmatter_model_of(path) or "(inherit)"
    return result


def build_run_overview(
    run_dir, stale_after_minutes=15, now_ts=None, root=None, agents_dir=None
):
    now = time.time() if now_ts is None else now_ts
    state = load_run_state(run_dir)
    board = run_dir / "02-progress.md"
    board_mtime = board.stat().st_mtime if board.exists() else None
    models = agent_models_map(agents_dir)
    rows = parse_board_rows(run_dir)
    tasks = []
    done_count = active_count = stale_count = failed_count = blocked_count = 0
    latest_mtime = board_mtime or run_dir.stat().st_mtime

    for row in rows:
        last = task_last_update(run_dir, row["task"])
        if last is None:
            last = board_mtime
        if last is not None and last > latest_mtime:
            latest_mtime = last
        age_min = int((now - last) // 60) if last is not None else -1
        status_l = row["status"].strip().lower()
        terminal = status_l in TERMINAL_STATUSES
        stale = (not terminal) and age_min >= stale_after_minutes
        if status_l == "failed":
            failed_count += 1
        elif status_l == "blocked":
            blocked_count += 1
        if terminal:
            done_count += 1
        else:
            active_count += 1
        if stale:
            stale_count += 1
        tasks.append(
            {
                "task": row["task"],
                "owner": row["owner"],
                "model": models.get(row["owner"], "(inherit)"),
                "status": row["status"],
                "files": row.get("files", "-"),
                "evidence": row.get("evidence", "-"),
                "blocker": row.get("blocker", "-"),
                "age_min": age_min,
                "stale": stale,
                "terminal": terminal,
                "has_report": (run_dir / "reports" / f"{row['task']}.md").is_file(),
                "last_heartbeat": latest_heartbeat_note(run_dir, row["task"]),
            }
        )

    total = len(tasks)
    percent = int(round((done_count / total) * 100)) if total else 0

    artifacts = [name for name in (*ARTIFACT_FILES, *EXTRA_ARTIFACT_FILES) if (run_dir / name).is_file()]
    reports_dir = run_dir / "reports"
    if reports_dir.is_dir():
        for rep in sorted(reports_dir.glob("*.md")):
            artifacts.append(f"reports/{rep.name}")

    media = []
    scratch_dir = run_dir / "scratch"
    if scratch_dir.is_dir():
        for item in sorted(scratch_dir.rglob("*")):
            if item.is_file() and item.suffix.lower() in MEDIA_EXTENSIONS:
                rel = item.relative_to(run_dir).as_posix()
                media.append(
                    {
                        "name": item.name,
                        "path": rel,
                        "url": f"/run/{quote(run_dir.name)}/{quote(rel)}",
                    }
                )

    worktrees = []
    if root is not None:
        prefix = (root / ".orchestrator-worktrees" / run_dir.name).resolve()
        if prefix.is_dir():
            try:
                for entry in worktree_entries(root):
                    wt_p = Path(entry["path"]).resolve()
                    if wt_p.is_relative_to(prefix):
                        worktrees.append(
                            {
                                "branch": entry.get("branch", "-").removeprefix("refs/heads/"),
                                "head": entry.get("head", "-")[:8],
                                "path": str(wt_p),
                            }
                        )
            except SystemExit:
                pass

    return {
        "run": run_dir.name,
        "title": state.get("title", run_dir.name),
        "pattern": state.get("pattern", "orchestrated"),
        "integrity": state.get("integrity", "development"),
        "created": state.get("created", ""),
        "updated_at": datetime.fromtimestamp(latest_mtime).astimezone().isoformat(timespec="seconds"),
        "focus": state.get("focus", {"text": "", "phase": "", "updated_at": ""}),
        "approval": state.get("approval", {"status": "pending", "comment": "", "updated_at": ""}),
        "steps": state.get("steps", []),
        "summary": {
            "total": total,
            "done": done_count,
            "active": active_count,
            "stale": stale_count,
            "failed": failed_count,
            "blocked": blocked_count,
            "percent": percent,
        },
        "tasks": tasks,
        "artifacts": artifacts,
        "media": media,
        "worktrees": worktrees,
        "events": read_events(run_dir, limit=80),
    }


DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Antigravity Orchestrator — Mission Control</title>
<style>
:root{
  --bg:#0b0f17;--panel:#111827;--panel2:#161f30;--border:#243044;
  --text:#e6edf3;--muted:#8b9bb4;--accent:#58a6ff;--accent2:#a371f7;
  --ok:#3fb950;--warn:#d29922;--bad:#f85149;--info:#58a6ff;
}
*{box-sizing:border-box}
body{margin:0;font-family:system-ui,-apple-system,Segoe UI,sans-serif;background:var(--bg);color:var(--text);display:flex;min-height:100vh}
a{color:var(--accent);text-decoration:none} a:hover{text-decoration:underline}
.sidebar{width:290px;flex-shrink:0;background:var(--panel);border-right:1px solid var(--border);display:flex;flex-direction:column;height:100vh;position:sticky;top:0}
.brand{padding:1rem 1.1rem;border-bottom:1px solid var(--border);display:flex;align-items:center;justify-content:space-between}
.brand-title{font-weight:700;font-size:1rem;letter-spacing:.2px}
.brand-ver{font-size:.75rem;color:var(--muted);background:var(--panel2);padding:.15rem .45rem;border-radius:999px;border:1px solid var(--border)}
.nav-tabs{display:flex;gap:.35rem;padding:.65rem .75rem;border-bottom:1px solid var(--border)}
.nav-btn{flex:1;background:transparent;border:1px solid transparent;color:var(--muted);padding:.42rem .5rem;border-radius:8px;cursor:pointer;font-size:.82rem;font-weight:600}
.nav-btn.active{background:var(--panel2);color:var(--text);border-color:var(--border)}
.run-list{flex:1;overflow:auto;padding:.5rem}
.run-item{display:block;width:100%;text-align:left;background:transparent;border:1px solid transparent;color:var(--text);padding:.6rem .7rem;border-radius:8px;cursor:pointer;margin-bottom:.3rem}
.run-item:hover{background:var(--panel2)}
.run-item.active{background:#182438;border-color:#33507a}
.run-item-title{font-weight:600;font-size:.88rem;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.run-item-meta{display:flex;gap:.4rem;align-items:center;margin-top:.28rem;font-size:.74rem;color:var(--muted)}
.main{flex:1;min-width:0;padding:1.25rem 1.5rem;max-width:1280px}
.topbar{display:flex;flex-wrap:wrap;gap:.75rem;align-items:center;justify-content:space-between;margin-bottom:1rem}
.title-row{display:flex;flex-wrap:wrap;align-items:center;gap:.55rem}
.title-row h1{margin:0;font-size:1.35rem}
.pill{display:inline-flex;align-items:center;gap:.3rem;padding:.18rem .55rem;border-radius:999px;font-size:.75rem;font-weight:600;border:1px solid var(--border);background:var(--panel2);color:var(--text)}
.pill-ok{background:#132e1b;border-color:#265d36;color:#7ee787}
.pill-warn{background:#33240a;border-color:#6b4c10;color:#f2cc60}
.pill-bad{background:#3a1418;border-color:#742329;color:#ffa198}
.pill-info{background:#132844;border-color:#274f82;color:#79c0ff}
.pill-accent{background:#251a3d;border-color:#4d3480;color:#d2a8ff}
.controls{display:flex;align-items:center;gap:.5rem;flex-wrap:wrap}
button.btn{background:var(--panel2);color:var(--text);border:1px solid var(--border);padding:.4rem .75rem;border-radius:8px;cursor:pointer;font-size:.82rem;font-weight:600}
button.btn:hover{border-color:var(--accent)}
button.btn-ok{background:#1a4727;border-color:#2f7d44;color:#aff5b4}
button.btn-bad{background:#4b181d;border-color:#8b2c35;color:#ffb4b4}
.pulse{width:8px;height:8px;border-radius:50%;background:var(--ok);display:inline-block;box-shadow:0 0 0 0 rgba(63,185,80,.7);animation:pulse 2s infinite}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(63,185,80,.6)}70%{box-shadow:0 0 0 7px rgba(63,185,80,0)}100%{box-shadow:0 0 0 0 rgba(63,185,80,0)}}
.focus-banner{background:linear-gradient(90deg,#132238,#1b1733);border:1px solid #2c4366;border-radius:10px;padding:.75rem 1rem;margin-bottom:1rem;display:flex;align-items:center;justify-content:space-between;gap:1rem}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:.65rem;margin-bottom:1rem}
.kpi{background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:.7rem .85rem}
.kpi-label{font-size:.74rem;color:var(--muted);text-transform:uppercase;letter-spacing:.4px}
.kpi-val{font-size:1.35rem;font-weight:700;margin-top:.2rem}
.progress-wrap{background:var(--panel);border:1px solid var(--border);border-radius:999px;height:10px;overflow:hidden;margin-bottom:1rem}
.progress-fill{height:100%;background:linear-gradient(90deg,var(--accent),var(--ok));transition:width .25s ease}
.subtabs{display:flex;gap:.4rem;border-bottom:1px solid var(--border);margin-bottom:1rem}
.subtab{background:transparent;border:none;border-bottom:2px solid transparent;color:var(--muted);padding:.55rem .85rem;cursor:pointer;font-weight:600;font-size:.88rem}
.subtab.active{color:var(--text);border-bottom-color:var(--accent)}
.grid-2{display:grid;grid-template-columns:1.35fr 1fr;gap:1rem;align-items:start}
@media(max-width:960px){body{flex-direction:column}.sidebar{width:100%;height:auto;position:static}.grid-2{grid-template-columns:1fr}}
.card{background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:.9rem 1rem;margin-bottom:1rem}
.card h3{margin:0 0 .7rem 0;font-size:.95rem;display:flex;align-items:center;justify-content:space-between}
.step-row{display:flex;align-items:center;gap:.55rem;padding:.38rem 0;border-bottom:1px solid rgba(255,255,255,.04);font-size:.88rem}
.step-row:last-child{border-bottom:none}
.task-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:.75rem}
.task-card{background:var(--panel2);border:1px solid var(--border);border-radius:10px;padding:.75rem .85rem}
.task-head{display:flex;justify-content:space-between;align-items:center;gap:.5rem;margin-bottom:.4rem}
.task-meta{font-size:.78rem;color:var(--muted);margin:.2rem 0;word-break:break-word}
.timeline{max-height:360px;overflow:auto;font-size:.82rem}
.event-row{display:grid;grid-template-columns:72px 72px 1fr;gap:.5rem;padding:.35rem 0;border-bottom:1px solid rgba(255,255,255,.04)}
.event-ts{color:var(--muted);font-family:ui-monospace,monospace;font-size:.75rem}
.md-box{background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:1rem 1.2rem;overflow:auto}
.md-box table{border-collapse:collapse;width:100%;margin:.75rem 0}
.md-box th,.md-box td{border:1px solid var(--border);padding:.4rem .6rem;text-align:left}
.md-box th{background:var(--panel2)}
.md-box pre{background:#090d14;padding:.85rem;border-radius:8px;overflow:auto}
.gallery{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:.75rem}
.gallery img{width:100%;height:160px;object-fit:cover;border-radius:8px;border:1px solid var(--border);background:#000}
input,textarea{background:var(--panel2);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:.45rem .65rem;font-family:inherit;font-size:.86rem}
.muted{color:var(--muted)} .mono{font-family:ui-monospace,monospace;font-size:.8rem}
</style>
</head>
<body>
<aside class="sidebar">
  <div class="brand">
    <span class="brand-title">Antigravity Orchestrator</span>
    <span class="brand-ver" id="verBadge">v__VERSION__</span>
  </div>
  <div class="nav-tabs">
    <button class="nav-btn active" data-view="runs">Runs</button>
    <button class="nav-btn" data-view="knowledge">Knowledge</button>
    <button class="nav-btn" data-view="agents">Agents &amp; Doctor</button>
  </div>
  <div class="run-list" id="runList"></div>
</aside>
<main class="main" id="mainArea">
  <p class="muted">Loading dashboard…</p>
</main>
<script id="bootstrap" type="application/json">__BOOTSTRAP__</script>
<noscript>
  <div style="padding:1rem"><h2>Runs</h2>__NOSCRIPT_RUNS__</div>
</noscript>
<script>
const BOOT = JSON.parse(document.getElementById('bootstrap').textContent || '{}');
const state = {
  view: 'runs',
  selectedRun: (BOOT.runs && BOOT.runs[0]) ? BOOT.runs[0].run : null,
  subtab: 'overview',
  selectedArtifact: '02-progress.md',
  rawMode: false,
  autoRefresh: true,
  overview: BOOT,
  runData: null,
  knowledgeQuery: '',
  knowledgeTag: '',
  knowledgeItems: [],
  knowledgeSelected: null,
};

function esc(s){
  return String(s == null ? '' : s)
    .replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
    .replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}

async function api(url, opts){
  const res = await fetch(url, opts);
  if(!res.ok) throw new Error('HTTP ' + res.status);
  return res.json();
}

function healthPill(t){
  if(t.stale) return '<span class="pill pill-bad">STALE</span>';
  if(t.terminal) return '<span class="pill pill-ok">DONE</span>';
  return '<span class="pill pill-info">ACTIVE</span>';
}

function approvalPill(a){
  const st = (a && a.status) || 'pending';
  if(st === 'approved') return '<span class="pill pill-ok">APPROVED</span>';
  if(st === 'changes-requested') return '<span class="pill pill-bad">CHANGES REQUESTED</span>';
  return '<span class="pill pill-warn">PENDING APPROVAL</span>';
}

function stepIcon(st){
  if(st === 'done') return '✅';
  if(st === 'in_progress') return '⏳';
  if(st === 'failed') return '❌';
  if(st === 'skipped') return '⏭️';
  return '⬜';
}

function renderSidebar(){
  const list = document.getElementById('runList');
  const runs = (state.overview && state.overview.runs) || [];
  if(!runs.length){
    list.innerHTML = '<p class="muted" style="padding:.6rem">No runs yet. Start one with <code>orchestrator.py init</code>.</p>';
    return;
  }
  list.innerHTML = runs.map(r => {
    const active = r.run === state.selectedRun ? 'active' : '';
    const staleDot = r.stale ? '<span class="pill pill-bad">' + r.stale + ' stale</span>' : '';
    return `<button class="run-item ${active}" data-run="${esc(r.run)}">
      <div class="run-item-title">${esc(r.title || r.run)}</div>
      <div class="run-item-meta">
        <span>${esc(r.pattern)}</span>
        <span>${r.done}/${r.total}</span>
        ${staleDot}
      </div>
    </button>`;
  }).join('');
  list.querySelectorAll('.run-item').forEach(btn => {
    btn.onclick = () => {
      state.view = 'runs';
      state.selectedRun = btn.dataset.run;
      syncNav();
      loadRun(state.selectedRun);
    };
  });
}

function syncNav(){
  document.querySelectorAll('.nav-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.view === state.view);
  });
}

async function loadOverview(){
  state.overview = await api('/api/overview');
  if(!state.selectedRun && state.overview.runs.length){
    state.selectedRun = state.overview.runs[0].run;
  }
  renderSidebar();
  if(state.view === 'agents') renderAgentsView();
}

async function loadRun(runId){
  if(!runId){
    document.getElementById('mainArea').innerHTML = '<div class="card"><h3>No runs yet</h3><p class="muted">Create a run via <code>orchestrator.py init --repo . --title "..."</code>.</p></div>';
    return;
  }
  state.runData = await api('/api/run/' + encodeURIComponent(runId) + '/status');
  renderSidebar();
  if(state.view === 'runs') renderRunView();
}

async function sendFeedback(status){
  const box = document.getElementById('fbComment');
  const comment = box ? box.value : '';
  await api('/api/run/' + encodeURIComponent(state.selectedRun) + '/feedback', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({status, comment}),
  });
  await loadRun(state.selectedRun);
}

async function loadArtifact(rel){
  state.selectedArtifact = rel;
  const data = await api('/api/run/' + encodeURIComponent(state.selectedRun) + '/file?path=' + encodeURIComponent(rel));
  const viewer = document.getElementById('artifactContent');
  if(viewer){
    viewer.innerHTML = state.rawMode ? `<pre>${esc(data.raw)}</pre>` : data.html;
  }
}

function renderRunView(){
  const d = state.runData;
  const main = document.getElementById('mainArea');
  if(!d){ main.innerHTML = '<p class="muted">Select a run.</p>'; return; }
  const s = d.summary || {};
  const focusHtml = (d.focus && d.focus.text)
    ? `<div class="focus-banner">
        <div><span class="pill pill-accent">${esc(d.focus.phase || 'FOCUS')}</span> <strong>${esc(d.focus.text)}</strong></div>
        <span class="muted mono">${esc(d.focus.updated_at || '')}</span>
       </div>`
    : '';

  let bodyHtml = '';
  if(state.subtab === 'overview'){
    const stepsHtml = (d.steps && d.steps.length)
      ? d.steps.map((st, i) => `<div class="step-row"><span>${stepIcon(st.status)}</span><span>${i+1}. ${esc(st.title)}</span><span class="muted" style="margin-left:auto">${esc(st.status)}</span></div>`).join('')
      : '<p class="muted">No steps registered yet (<code>orchestrator.py steps</code>).</p>';

    const tasksHtml = (d.tasks && d.tasks.length)
      ? `<div class="task-grid">${d.tasks.map(t => `
          <div class="task-card">
            <div class="task-head"><strong>${esc(t.task)}</strong>${healthPill(t)}</div>
            <div class="task-meta">Owner: <strong>${esc(t.owner)}</strong> <span class="pill">${esc(t.model)}</span></div>
            <div class="task-meta">Status: ${esc(t.status)} · Age: ${t.age_min >= 0 ? t.age_min + 'm' : '-'}</div>
            <div class="task-meta">Files: ${esc(t.files)}</div>
            ${t.last_heartbeat ? `<div class="task-meta mono">♥ ${esc(t.last_heartbeat)}</div>` : ''}
            ${t.blocker && t.blocker !== '-' ? `<div class="task-meta" style="color:var(--bad)">Blocker: ${esc(t.blocker)}</div>` : ''}
            ${t.has_report ? `<div style="margin-top:.45rem"><button class="btn" onclick="openArtifact('reports/${esc(t.task)}.md')">Open report</button></div>` : ''}
          </div>`).join('')}</div>`
      : '<p class="muted">No tasks recorded on the board yet.</p>';

    const wtHtml = (d.worktrees && d.worktrees.length)
      ? d.worktrees.map(w => `<div class="task-meta mono">${esc(w.branch)} (${esc(w.head)}) → ${esc(w.path)}</div>`).join('')
      : '<p class="muted">No isolated worktrees active for this run.</p>';

    const eventsHtml = (d.events && d.events.length)
      ? [...d.events].reverse().map(ev => `<div class="event-row"><span class="event-ts">${esc((ev.ts||'').slice(11,19))}</span><span class="pill">${esc(ev.kind||'event')}</span><span>${esc(ev.message||'')}</span></div>`).join('')
      : '<p class="muted">No events recorded yet.</p>';

    bodyHtml = `
      <div class="grid-2">
        <div>
          <div class="card"><h3>Workers &amp; Task Board</h3>${tasksHtml}</div>
          <div class="card"><h3>Activity Timeline</h3><div class="timeline">${eventsHtml}</div></div>
        </div>
        <div>
          <div class="card"><h3>Steps Checklist</h3>${stepsHtml}</div>
          <div class="card">
            <h3>Approval &amp; Feedback Gate ${approvalPill(d.approval)}</h3>
            <textarea id="fbComment" rows="3" style="width:100%;margin-bottom:.55rem" placeholder="Feedback / steering note for orchestrator...">${esc((d.approval && d.approval.comment) || '')}</textarea>
            <div class="controls">
              <button class="btn btn-ok" onclick="sendFeedback('approved')">Approve</button>
              <button class="btn btn-bad" onclick="sendFeedback('changes-requested')">Request Changes</button>
              <button class="btn" onclick="sendFeedback('comment')">Comment</button>
            </div>
          </div>
          <div class="card"><h3>Worktrees</h3>${wtHtml}</div>
        </div>
      </div>`;
  } else if(state.subtab === 'artifacts'){
    const tabs = (d.artifacts || []).map(a => `<button class="btn ${a === state.selectedArtifact ? 'pill-info' : ''}" onclick="openArtifact('${esc(a)}')">${esc(a)}</button>`).join(' ');
    bodyHtml = `
      <div class="card">
        <div class="controls" style="justify-content:space-between;margin-bottom:.75rem">
          <div class="controls">${tabs || '<span class="muted">No artifacts</span>'}</div>
          <button class="btn" onclick="state.rawMode=!state.rawMode;loadArtifact(state.selectedArtifact)">${state.rawMode ? 'Rendered' : 'Raw'}</button>
        </div>
        <div class="md-box" id="artifactContent"><p class="muted">Loading…</p></div>
      </div>`;
  } else if(state.subtab === 'media'){
    bodyHtml = (d.media && d.media.length)
      ? `<div class="gallery">${d.media.map(m => `<div class="card"><a href="${esc(m.url)}" target="_blank"><img src="${esc(m.url)}" alt="${esc(m.name)}"></a><div class="task-meta mono">${esc(m.path)}</div></div>`).join('')}</div>`
      : '<div class="card"><p class="muted">No screenshots or images under <code>scratch/</code> yet.</p></div>';
  }

  main.innerHTML = `
    <div class="topbar">
      <div class="title-row">
        <h1>${esc(d.title || d.run)}</h1>
        <span class="pill pill-accent">${esc(d.pattern)}</span>
        <span class="pill">${esc(d.integrity)}</span>
        ${approvalPill(d.approval)}
      </div>
      <div class="controls">
        <button class="btn" id="autoBtn">${state.autoRefresh ? '<span class="pulse"></span> Live 3s' : 'Paused'}</button>
        <button class="btn" onclick="loadRun(state.selectedRun)">Refresh</button>
        <a class="btn" href="/run/${encodeURIComponent(d.run)}/">Static view</a>
      </div>
    </div>
    ${focusHtml}
    <div class="kpis">
      <div class="kpi"><div class="kpi-label">Progress</div><div class="kpi-val">${s.percent || 0}%</div></div>
      <div class="kpi"><div class="kpi-label">Done</div><div class="kpi-val" style="color:var(--ok)">${s.done || 0}/${s.total || 0}</div></div>
      <div class="kpi"><div class="kpi-label">Active</div><div class="kpi-val" style="color:var(--info)">${s.active || 0}</div></div>
      <div class="kpi"><div class="kpi-label">Stale</div><div class="kpi-val" style="color:var(--bad)">${s.stale || 0}</div></div>
      <div class="kpi"><div class="kpi-label">Failed</div><div class="kpi-val">${s.failed || 0}</div></div>
    </div>
    <div class="progress-wrap"><div class="progress-fill" style="width:${s.percent || 0}%"></div></div>
    <div class="subtabs">
      <button class="subtab ${state.subtab==='overview'?'active':''}" onclick="state.subtab='overview';renderRunView()">Overview</button>
      <button class="subtab ${state.subtab==='artifacts'?'active':''}" onclick="state.subtab='artifacts';renderRunView();loadArtifact(state.selectedArtifact)">Artifacts (${(d.artifacts||[]).length})</button>
      <button class="subtab ${state.subtab==='media'?'active':''}" onclick="state.subtab='media';renderRunView()">Visual Evidence (${(d.media||[]).length})</button>
    </div>
    ${bodyHtml}`;

  document.getElementById('autoBtn').onclick = () => {
    state.autoRefresh = !state.autoRefresh;
    renderRunView();
  };
  if(state.subtab === 'artifacts' && d.artifacts && d.artifacts.length){
    if(!d.artifacts.includes(state.selectedArtifact)) state.selectedArtifact = d.artifacts[0];
    loadArtifact(state.selectedArtifact);
  }
}

window.openArtifact = (rel) => {
  state.subtab = 'artifacts';
  state.selectedArtifact = rel;
  renderRunView();
};

async function loadKnowledge(){
  const q = encodeURIComponent(state.knowledgeQuery);
  const t = encodeURIComponent(state.knowledgeTag);
  const data = await api(`/api/knowledge?q=${q}&tag=${t}&limit=40`);
  state.knowledgeItems = data.entries || [];
  renderKnowledgeView();
}

async function showKnowledgeEntry(id){
  state.knowledgeSelected = await api('/api/knowledge/' + encodeURIComponent(id));
  renderKnowledgeView();
}

function renderKnowledgeView(){
  const main = document.getElementById('mainArea');
  const rows = state.knowledgeItems.map(k => `
    <div class="step-row" style="cursor:pointer" onclick="showKnowledgeEntry('${esc(k.id)}')">
      <strong>${esc(k.title)}</strong>
      <span class="pill" style="margin-left:auto">${esc(k.tags || 'untagged')}</span>
    </div>`).join('') || '<p class="muted">No matching entries.</p>';
  const preview = state.knowledgeSelected
    ? `<div class="md-box">${state.knowledgeSelected.html}</div>`
    : '<p class="muted">Select an entry to preview.</p>';
  main.innerHTML = `
    <div class="topbar"><h1>Shared Knowledge Base</h1></div>
    <div class="card">
      <div class="controls" style="margin-bottom:.75rem">
        <input id="kq" placeholder="Search keywords..." value="${esc(state.knowledgeQuery)}" style="flex:1;min-width:200px">
        <input id="kt" placeholder="Filter by tag..." value="${esc(state.knowledgeTag)}" style="width:180px">
        <button class="btn" id="kSearchBtn">Search</button>
      </div>
      <div class="grid-2">
        <div>${rows}</div>
        <div>${preview}</div>
      </div>
    </div>`;
  document.getElementById('kSearchBtn').onclick = () => {
    state.knowledgeQuery = document.getElementById('kq').value;
    state.knowledgeTag = document.getElementById('kt').value;
    loadKnowledge();
  };
}

function renderAgentsView(){
  const main = document.getElementById('mainArea');
  const agents = (state.overview && state.overview.agents) || [];
  const checks = (state.overview && state.overview.doctor) || [];
  const agentRows = agents.map(a => `<tr><td>${esc(a.name)}</td><td class="mono">${esc(a.model)}</td></tr>`).join('');
  const docRows = checks.map(c => {
    const cls = c.level === 'OK' ? 'pill-ok' : (c.level === 'WARN' ? 'pill-warn' : 'pill-bad');
    return `<div class="step-row"><span class="pill ${cls}">${esc(c.level)}</span><strong>${esc(c.check)}</strong><span class="muted">${esc(c.detail)}</span></div>`;
  }).join('');
  main.innerHTML = `
    <div class="topbar"><h1>Agents &amp; Doctor</h1><button class="btn" onclick="loadOverview()">Re-check</button></div>
    <div class="grid-2">
      <div class="card"><h3>Installed Agents (${agents.length})</h3><div class="md-box"><table><thead><tr><th>Agent</th><th>Model Pin</th></tr></thead><tbody>${agentRows}</tbody></table></div></div>
      <div class="card"><h3>System Doctor</h3>${docRows}</div>
    </div>`;
}

document.querySelectorAll('.nav-btn').forEach(btn => {
  btn.onclick = () => {
    state.view = btn.dataset.view;
    syncNav();
    if(state.view === 'runs') loadRun(state.selectedRun);
    else if(state.view === 'knowledge') loadKnowledge();
    else if(state.view === 'agents') loadOverview();
  };
});

setInterval(() => {
  if(state.autoRefresh && state.view === 'runs' && state.selectedRun){
    loadRun(state.selectedRun).catch(() => {});
  }
}, 3000);

renderSidebar();
if(state.selectedRun) loadRun(state.selectedRun);
else renderRunView();
</script>
</body>
</html>
"""


def make_handler(orch_root, repo_dir=None, config_dir=None, kdir=None):
    orch_root = orch_root.resolve()
    root_path = (repo_dir or orch_root.parent).resolve()

    def build_overview_payload():
        runs_summary = []
        for run_dir in list_run_dirs(orch_root):
            ov = build_run_overview(
                run_dir,
                root=root_path,
                agents_dir=model_agents_dir(config_dir / "agents" if config_dir else None),
            )
            runs_summary.append(
                {
                    "run": ov["run"],
                    "title": ov["title"],
                    "pattern": ov["pattern"],
                    "integrity": ov["integrity"],
                    "approval": ov["approval"]["status"],
                    "total": ov["summary"]["total"],
                    "done": ov["summary"]["done"],
                    "stale": ov["summary"]["stale"],
                    "percent": ov["summary"]["percent"],
                    "updated_at": ov["updated_at"],
                }
            )
        adir = model_agents_dir(config_dir / "agents" if config_dir else None)
        agents = [{"name": k, "model": v} for k, v in sorted(agent_models_map(adir).items())]
        doc_checks = run_doctor(root_path, config_dir or opencode_config_dir(), check_models=False)
        return {
            "repo": str(root_path),
            "version": VERSION,
            "runs": runs_summary,
            "agents": agents,
            "doctor": doc_checks,
        }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # keep console clean
            pass

        def send_bytes(self, data, content_type="text/html; charset=utf-8", status=200):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def send_json(self, payload, status=200):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_bytes(raw, "application/json; charset=utf-8", status=status)

        def send_page(self, title, body, status=200, refresh_sec=0):
            self.send_bytes(
                page_html(title, body, refresh_sec=refresh_sec).encode("utf-8"),
                status=status,
            )

        def _localhost_allowed(self):
            host = (self.headers.get("Host") or "").split(":", 1)[0].lower()
            if host and host not in ("127.0.0.1", "localhost", "::1"):
                return False
            origin = self.headers.get("Origin")
            if origin:
                orig_host = (urlparse(origin).hostname or "").lower()
                if orig_host not in ("127.0.0.1", "localhost", "::1"):
                    return False
            return True

        def do_POST(self):
            if not self._localhost_allowed():
                return self.send_json({"error": "forbidden origin"}, status=403)
            parsed = urlparse(self.path)
            parts = [p for p in unquote(parsed.path).split("/") if p]
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "run" and parts[3] == "feedback":
                run_name = parts[2] if NAME_RE.fullmatch(parts[2] or "") else None
                if not run_name:
                    return self.send_json({"error": "invalid run"}, status=404)
                run_dir = (orch_root / run_name).resolve()
                if run_dir.parent != orch_root or not run_dir.is_dir():
                    return self.send_json({"error": "run not found"}, status=404)
                try:
                    length = int(self.headers.get("Content-Length") or "0")
                except ValueError:
                    return self.send_json({"error": "invalid content-length"}, status=400)
                if length <= 0 or length > 65536:
                    return self.send_json({"error": "invalid body size"}, status=400)
                try:
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    return self.send_json({"error": "invalid json"}, status=400)
                status_val = str(body.get("status", "")).strip()
                if status_val not in VALID_APPROVAL_STATUSES:
                    return self.send_json({"error": "invalid status"}, status=400)
                approval, fb_path = record_feedback(run_dir, status_val, body.get("comment", ""))
                return self.send_json(
                    {"ok": True, "approval": approval, "feedback_path": str(fb_path)}
                )
            return self.send_json({"error": "not found"}, status=404)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            query = parse_qs(parsed.query)
            parts = [p for p in path.split("/") if p]

            if not parts:
                overview = build_overview_payload()
                boot_json = json.dumps(overview, ensure_ascii=False).replace("</", "<\\/")
                noscript_items = "".join(
                    f"<li><a href='/run/{quote(r['run'])}/'>{html.escape(r['run'])}</a></li>"
                    for r in overview["runs"]
                )
                page = (
                    DASHBOARD_HTML.replace("__VERSION__", html.escape(VERSION))
                    .replace("__BOOTSTRAP__", boot_json)
                    .replace("__NOSCRIPT_RUNS__", f"<ul>{noscript_items}</ul>")
                )
                return self.send_bytes(page.encode("utf-8"))

            if parts[0] == "api":
                if len(parts) == 2 and parts[1] == "overview":
                    return self.send_json(build_overview_payload())
                if len(parts) >= 2 and parts[1] == "knowledge":
                    actual_kdir = knowledge_dir(kdir)
                    if len(parts) == 2:
                        q_text = (query.get("q") or [""])[0]
                        tag = (query.get("tag") or [""])[0]
                        try:
                            limit = max(1, min(200, int((query.get("limit") or ["40"])[0])))
                        except ValueError:
                            limit = 40
                        entries = query_knowledge_entries(
                            actual_kdir,
                            q_text.split(),
                            wanted_tag=tag or None,
                            limit=limit,
                        )
                        return self.send_json({"entries": entries})
                    if len(parts) == 3:
                        try:
                            kpath, _rel = resolve_knowledge_entry(actual_kdir, parts[2])
                        except SystemExit:
                            return self.send_json({"error": "not found"}, status=404)
                        raw = kpath.read_text(encoding="utf-8", errors="replace")
                        return self.send_json(
                            {"id": kpath.stem, "raw": raw, "html": render_markdown(raw)}
                        )
                if len(parts) == 4 and parts[1] == "run":
                    run_name = parts[2] if NAME_RE.fullmatch(parts[2] or "") else None
                    if not run_name:
                        return self.send_json({"error": "not found"}, status=404)
                    run_dir = (orch_root / run_name).resolve()
                    if run_dir.parent != orch_root or not run_dir.is_dir():
                        return self.send_json({"error": "not found"}, status=404)
                    if parts[3] == "status":
                        stale_min = 15
                        if "stale" in query:
                            try:
                                parsed_stale = int(query["stale"][0])
                                if parsed_stale >= 0:
                                    stale_min = parsed_stale
                            except ValueError:
                                pass
                        adir = config_dir / "agents" if config_dir else None
                        return self.send_json(
                            build_run_overview(
                                run_dir,
                                stale_after_minutes=stale_min,
                                root=root_path,
                                agents_dir=adir,
                            )
                        )
                    if parts[3] == "file":
                        rel = (query.get("path") or [""])[0]
                        target = safe_artifact_file(run_dir, rel)
                        if target is None:
                            return self.send_json({"error": "not found"}, status=404)
                        raw = target.read_text(encoding="utf-8", errors="replace")
                        return self.send_json(
                            {"path": rel, "raw": raw, "html": render_markdown(raw)}
                        )
                return self.send_json({"error": "not found"}, status=404)

            if parts[0] != "run" or len(parts) < 2:
                return self.send_page("Not found", "<h1>404</h1>", status=404)

            run_name = validate_name(parts[1], "run") if NAME_RE.fullmatch(parts[1] or "") else None
            if not run_name:
                return self.send_page("Not found", "<h1>404</h1>", status=404)
            run_dir = (orch_root / run_name).resolve()
            if run_dir.parent != orch_root or not run_dir.is_dir():
                return self.send_page("Not found", "<h1>404</h1>", status=404)

            if len(parts) == 2:
                stale_min = 15
                if "stale" in query:
                    try:
                        parsed_stale = int(query["stale"][0])
                        if parsed_stale >= 0:
                            stale_min = parsed_stale
                    except ValueError:
                        pass
                refresh_sec = 0
                if "refresh" in query:
                    try:
                        refresh_sec = max(0, int(query["refresh"][0]))
                    except ValueError:
                        pass
                links = []
                for name in (*ARTIFACT_FILES, *EXTRA_ARTIFACT_FILES):
                    if (run_dir / name).is_file():
                        links.append(f"<li><a href='{quote(name)}'>{html.escape(name)}</a></li>")
                reports = run_dir / "reports"
                if reports.is_dir():
                    for rep in sorted(reports.glob("*.md")):
                        rel = f"reports/{rep.name}"
                        links.append(f"<li><a href='{quote(rel)}'>{html.escape(rel)}</a></li>")
                live_html = render_live_status_html(run_dir, stale_after_minutes=stale_min)
                board = run_dir / "02-progress.md"
                board_html = (
                    render_markdown(board.read_text(encoding="utf-8", errors="replace"))
                    if board.is_file()
                    else "<p>No progress board yet.</p>"
                )
                body = (
                    f"<p class='crumb'><a href='/'>Dashboard</a> / {html.escape(run_name)}"
                    f" · <a href=''>refresh</a></p>"
                    f"<h1>{html.escape(run_name)}</h1>"
                    f"<ul>{''.join(links)}</ul><hr>{live_html}<hr>{board_html}"
                )
                return self.send_page(run_name, body, refresh_sec=refresh_sec)

            rel = "/".join(parts[2:])
            media_target = safe_media_file(run_dir, rel)
            if media_target is not None:
                ctype = MEDIA_CONTENT_TYPES.get(
                    media_target.suffix.lower(), "application/octet-stream"
                )
                return self.send_bytes(media_target.read_bytes(), content_type=ctype)
            target = safe_artifact_file(run_dir, rel)
            if target is None:
                return self.send_page("Not found", "<h1>404</h1>", status=404)
            content = target.read_text(encoding="utf-8", errors="replace")
            if query.get("raw"):
                return self.send_bytes(
                    content.encode("utf-8"), "text/plain; charset=utf-8"
                )
            body = (
                f"<p class='crumb'><a href='/run/{quote(run_name)}/'>{html.escape(run_name)}</a>"
                f" / {html.escape(rel)} · <a href='?raw=1'>raw</a></p>"
                + render_markdown(content)
            )
            return self.send_page(rel, body)

    return Handler


# --------------------------------------------------------------------------
# knowledge: shared cross-project memory (global, not per-repo)
# --------------------------------------------------------------------------

def opencode_config_dir():
    config_env = os.environ.get("OPENCODE_CONFIG_DIR")
    if config_env:
        return Path(config_env).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg).expanduser() / "opencode"
    return Path.home() / ".config" / "opencode"


def knowledge_dir(explicit=None):
    if explicit:
        return Path(explicit).expanduser()
    env_dir = os.environ.get("ORCHESTRATOR_KNOWLEDGE_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    return opencode_config_dir() / "orchestrator-knowledge"


def model_agents_dir(explicit=None):
    if explicit:
        return Path(explicit).expanduser()
    return opencode_config_dir() / "agents"


def knowledge_field(text, name):
    match = re.search(rf"^- {re.escape(name)}: (.*)$", text, re.M)
    return match.group(1).strip() if match else ""


def knowledge_scan(kdir, max_depth=0):
    """[(path, rel_posix, mtime_ns, size)] for entries within max_depth.

    Uses os.scandir so stat data comes from the directory sweep itself
    (an order of magnitude faster than statting every path afterwards
    on Windows). Depth 0 means the top level only.
    """
    if not kdir.is_dir():
        return []
    found = []
    stack = [(kdir, 0, "")]
    while stack:
        current, depth, prefix = stack.pop()
        try:
            scanned = list(os.scandir(current))
        except OSError:
            continue
        for entry in scanned:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if depth < max_depth:
                        stack.append(
                            (Path(entry.path), depth + 1, prefix + entry.name + "/")
                        )
                elif entry.name.endswith(".md") and entry.name.lower() != "readme.md":
                    stat = entry.stat(follow_symlinks=False)
                    found.append(
                        (
                            Path(entry.path),
                            prefix + entry.name,
                            stat.st_mtime_ns,
                            stat.st_size,
                        )
                    )
            except OSError:
                continue
    return sorted(found, key=lambda item: item[1])


def knowledge_tokens(text):
    """Word tokens for indexing/search, keeping non-ASCII letters.

    [a-z0-9]+ would splinter Vietnamese words into single letters;
    [^\\W_]+ keeps accented words intact so queries match as typed.
    """
    return set(re.findall(r"[^\W_]+", text.lower()))


def parse_knowledge_entry(path, text):
    title = ""
    for line in text.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
            break
    return {
        "title": title or path.stem,
        "tags": knowledge_field(text, "tags"),
        "tokens": sorted(knowledge_tokens(text)),
    }


def sync_knowledge_index(kdir, max_depth=0):
    """Sync entry files into a sqlite index inside the knowledge dir.

    One-shot CLI processes cannot amortize an in-memory cache, and a
    JSON index costs as much to parse as the corpus itself, so the
    index lives in sqlite (stdlib): each run stats the entry files,
    re-parses only new/changed ones, and queries candidates by token.
    Returns the open connection (caller closes it).
    """
    scanned = knowledge_scan(kdir, max_depth)
    conn = sqlite3.connect(kdir / ".index.db")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS entries ("
        "rel TEXT PRIMARY KEY, mtime_ns INTEGER, size INTEGER,"
        " title TEXT, tags TEXT, tokens TEXT)"
    )
    known = {
        rel: (mtime_ns, size)
        for rel, mtime_ns, size in conn.execute("SELECT rel, mtime_ns, size FROM entries")
    }
    seen = set()
    upserts = []
    for path, rel, mtime_ns, size in scanned:
        seen.add(rel)
        if known.get(rel) == (mtime_ns, size):
            continue
        parsed = parse_knowledge_entry(path, path.read_text(encoding="utf-8"))
        upserts.append(
            (
                rel,
                mtime_ns,
                size,
                parsed["title"],
                parsed["tags"],
                " ".join(parsed["tokens"]),
            )
        )
    if upserts:
        conn.executemany("INSERT OR REPLACE INTO entries VALUES (?,?,?,?,?,?)", upserts)
    stale = [(rel,) for rel in known if rel not in seen]
    if stale:
        conn.executemany("DELETE FROM entries WHERE rel = ?", stale)
    conn.commit()
    return conn


KNOWLEDGE_README = """# Shared knowledge base

One entry per verified reusable solution, written by
`orchestrator.py knowledge add` and reusable from any project/tab.
This README is documentation, not an entry (excluded from search).

`.index.db` is a disposable sqlite search index regenerated on demand;
safe to delete. Entries are Markdown: title, id/created/source/tags
metadata, then Problem / Solution / Evidence sections. Treat entries
as hints and re-verify against the current codebase before reusing.
"""


def cmd_knowledge_add(args):
    kdir = knowledge_dir(args.knowledge_dir)
    kdir.mkdir(parents=True, exist_ok=True)
    readme = kdir / "README.md"
    if not readme.exists():
        readme.write_text(KNOWLEDGE_README, encoding="utf-8")
    for path, _rel, _mtime_ns, _size in knowledge_scan(kdir):
        existing = parse_knowledge_entry(path, path.read_text(encoding="utf-8"))["title"]
        if existing.lower() == args.title.strip().lower():
            print(
                f"WARNING: entry with this title already exists: {path.stem}",
                file=sys.stderr,
            )
            break
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base_id = f"{stamp}-{slugify(args.title, fallback='entry')}"
    entry_id = base_id
    suffix = 1
    while (kdir / f"{entry_id}.md").exists():
        entry_id = f"{base_id}-{suffix}"
        suffix += 1
    created = iso_now()
    tags = ", ".join(t.strip() for t in args.tags.split(",") if t.strip())
    source = args.source or Path.cwd().name
    lines = [
        f"# {args.title}",
        "",
        f"- id: {entry_id}",
        f"- created: {created}",
        f"- source: {source}",
    ]
    if tags:
        lines.append(f"- tags: {tags}")
    lines += [
        "",
        "## Problem",
        args.problem.strip(),
        "",
        "## Solution",
        args.solution.strip(),
        "",
    ]
    if args.evidence.strip():
        lines += ["## Evidence", args.evidence.strip(), ""]
    target = kdir / f"{entry_id}.md"
    target.write_text("\n".join(lines), encoding="utf-8")
    print(f"ID={entry_id}")
    print(f"PATH={target}")
    return 0


def entry_has_tag(tags_text, wanted_tag):
    if not wanted_tag:
        return True
    needle = wanted_tag.strip().lower()
    if not needle:
        return True
    tags = [t.strip().lower() for t in (tags_text or "").split(",") if t.strip()]
    return needle in tags


def cmd_knowledge_list(args):
    kdir = knowledge_dir(args.knowledge_dir)
    scanned = knowledge_scan(kdir, args.max_depth)
    wanted_tag = getattr(args, "tag", None)
    shown = 0
    for path, _rel, _mtime_ns, _size in reversed(scanned):
        if shown >= args.limit:
            break
        text = path.read_text(encoding="utf-8", errors="replace")
        if wanted_tag and not entry_has_tag(knowledge_field(text, "tags"), wanted_tag):
            continue
        title = path.stem
        for line in text.splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
        print(f"{path.stem} | {title}")
        shown += 1
    return 0


def query_knowledge_entries(kdir, query_words, max_depth=0, wanted_tag=None, limit=10):
    tokens = sorted(knowledge_tokens(" ".join(query_words)))
    if not kdir.is_dir():
        return []
    if not tokens:
        results = []
        for path, rel, _mtime_ns, _size in reversed(knowledge_scan(kdir, max_depth)):
            text = path.read_text(encoding="utf-8", errors="replace")
            parsed = parse_knowledge_entry(path, text)
            if wanted_tag and not entry_has_tag(parsed["tags"], wanted_tag):
                continue
            results.append(
                {
                    "id": Path(rel).stem,
                    "title": parsed["title"],
                    "tags": parsed["tags"],
                    "score": 0,
                }
            )
            if len(results) >= limit:
                break
        return results
    candidates = None
    try:
        conn = sync_knowledge_index(kdir, max_depth)
        try:
            conds = " OR ".join("instr(' ' || tokens || ' ', ?) > 0" for _ in tokens)
            params = [f" {tok} " for tok in tokens]
            candidates = conn.execute(
                f"SELECT rel, title, tags, tokens FROM entries WHERE {conds}", params
            ).fetchall()
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        candidates = None
    if candidates is None:
        # sqlite unavailable (e.g. read-only dir): plain scan fallback
        candidates = []
        for path, rel, _mtime_ns, _size in knowledge_scan(kdir, max_depth):
            parsed = parse_knowledge_entry(path, path.read_text(encoding="utf-8"))
            candidates.append(
                (rel, parsed["title"], parsed["tags"], " ".join(parsed["tokens"]))
            )
    scored = []
    for rel, title, tags, token_text in candidates:
        if wanted_tag and not entry_has_tag(tags, wanted_tag):
            continue
        title_l = title.lower()
        tags_l = (tags or "").lower()
        token_set = set(token_text.split())
        score = 0
        for tok in tokens:
            if tok in title_l:
                score += 3
            if tok in tags_l:
                score += 2
            if tok in token_set:
                score += 1
        if score:
            scored.append((score, rel, title, tags or ""))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [
        {"id": Path(rel).stem, "title": title, "tags": tags, "score": score}
        for score, rel, title, tags in scored[:limit]
    ]


def cmd_knowledge_search(args):
    kdir = knowledge_dir(args.knowledge_dir)
    wanted_tag = getattr(args, "tag", None)
    for item in query_knowledge_entries(
        kdir, args.query, max_depth=args.max_depth, wanted_tag=wanted_tag, limit=args.limit
    ):
        print(f"{item['id']} | score={item['score']} | {item['title']}")
    return 0


def resolve_knowledge_entry(kdir, entry_id, max_depth=0):
    scanned = knowledge_scan(kdir, max_depth)
    exact = [(p, rel) for p, rel, _mtime_ns, _size in scanned if p.stem == entry_id]
    if len(exact) == 1:
        return exact[0]
    matches = [
        (p, rel)
        for p, rel, _mtime_ns, _size in scanned
        if p.stem.startswith(entry_id)
    ]
    if not matches:
        raise SystemExit(f"ERROR: knowledge entry not found: {entry_id}")
    if len(matches) > 1:
        ids = ", ".join(p.stem for p, _rel in matches)
        raise SystemExit(f"ERROR: ambiguous knowledge id prefix {entry_id!r}: {ids}")
    return matches[0]


def cmd_knowledge_show(args):
    kdir = knowledge_dir(args.knowledge_dir)
    path, _rel = resolve_knowledge_entry(kdir, args.id, args.max_depth)
    print(path.read_text(encoding="utf-8").rstrip())
    return 0


def cmd_knowledge_remove(args):
    kdir = knowledge_dir(args.knowledge_dir)
    path, rel = resolve_knowledge_entry(kdir, args.id, args.max_depth)
    path.unlink()
    db_path = kdir / ".index.db"
    if db_path.is_file():
        try:
            conn = sqlite3.connect(db_path)
            try:
                conn.execute("DELETE FROM entries WHERE rel = ?", (rel,))
                conn.commit()
            finally:
                conn.close()
        except (OSError, sqlite3.Error):
            pass
    print(f"REMOVED_ID={path.stem}")
    print(f"REMOVED_PATH={path}")
    return 0


TERMINAL_STATUSES = {"done", "cancelled", "canceled", "complete", "completed", "failed"}


def parse_board_rows(run_dir):
    board = run_dir / "02-progress.md"
    if not board.exists():
        return []
    rows = []
    for line in board.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 3 or cells[0] == "Task" or set(cells[0]) <= {"-", " "}:
            continue
        rows.append(
            {
                "task": cells[0],
                "owner": cells[1],
                "status": cells[2],
                "files": cells[3] if len(cells) > 3 else "-",
                "evidence": cells[4] if len(cells) > 4 else "-",
                "blocker": cells[5] if len(cells) > 5 else "-",
            }
        )
    return rows


def task_last_update(run_dir, task):
    candidates = []
    report = run_dir / "reports" / f"{task}.md"
    if report.exists():
        candidates.append(report.stat().st_mtime)
    scratch = run_dir / "scratch" / task
    if scratch.is_dir():
        for path in scratch.rglob("*"):
            if path.is_file():
                candidates.append(path.stat().st_mtime)
    return max(candidates) if candidates else None


def cmd_status(args):
    run_dir = locate_run(args.repo, args.run)
    board = run_dir / "02-progress.md"
    board_mtime = board.stat().st_mtime if board.exists() else None
    now = time.time()
    for row in parse_board_rows(run_dir):
        last = task_last_update(run_dir, row["task"])
        if last is None:
            last = board_mtime
        age_min = int((now - last) // 60) if last is not None else -1
        stale = (
            row["status"].strip().lower() not in TERMINAL_STATUSES
            and age_min >= args.stale_after_minutes
        )
        print(
            f"TASK={row['task']} OWNER={row['owner']} STATUS={row['status']} "
            f"AGE_MIN={age_min} STALE={stale}"
        )
    return 0


MODEL_REF_RE = re.compile(r"^[^/\s#]+/[^\s#]+(#[^\s#]+)?$")


def frontmatter_model_of(path):
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return None
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = re.match(r"model:\s*(\S+)", line)
        if match:
            return match.group(1)
    return None


def resolve_agent_file(agents_dir, agent):
    if "/" in agent or "\\" in agent or ".." in agent:
        raise SystemExit(f"ERROR: invalid agent name: {agent!r}")
    path = agents_dir / f"{agent}.md"
    if not path.is_file():
        raise SystemExit(f"ERROR: agent file not found: {path}")
    return path


def read_agent_frontmatter(path):
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise SystemExit(f"ERROR: no frontmatter in {path}")
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            return text, lines, idx
    raise SystemExit(f"ERROR: unterminated frontmatter in {path}")


MAX_AGENT_BACKUPS = 5


def _agent_backup_key(path):
    match = re.search(r"\.bak-(\d+)(?:-(\d+))?$", path.name)
    stamp = int(match.group(1)) if match else 0
    counter = int(match.group(2)) if match and match.group(2) else 0
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    return (mtime_ns, stamp, counter)


def backup_agent_file(path, keep=MAX_AGENT_BACKUPS):
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    counter = 1
    while backup.exists():
        backup = path.with_name(f"{path.name}.bak-{stamp}-{counter}")
        counter += 1
    shutil.copy2(path, backup)
    print(f"BACKUP={backup}")
    backups = sorted(
        path.parent.glob(f"{path.name}.bak-*"),
        key=_agent_backup_key,
        reverse=True,
    )
    for old in backups[keep:]:
        try:
            old.unlink()
        except OSError:
            pass
    return backup


def write_agent_lines(path, lines, original_text):
    newline = "\r\n" if "\r\n" in original_text else "\n"
    content = newline.join(lines)
    if original_text.endswith("\n"):
        content += newline
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(content)


def cmd_model_list(args):
    agents_dir = model_agents_dir(args.agents_dir)
    if not agents_dir.is_dir():
        raise SystemExit(f"ERROR: agents dir not found: {agents_dir}")
    for path in sorted(agents_dir.glob("*.md")):
        ref = frontmatter_model_of(path)
        print(f"{path.stem}: {ref if ref else '(inherit)'}")
    return 0


def cmd_model_show(args):
    path = resolve_agent_file(model_agents_dir(args.agents_dir), args.agent)
    ref = frontmatter_model_of(path)
    print(f"AGENT={args.agent}")
    print(f"MODEL={ref if ref else '(inherit)'}")
    print(f"FILE={path}")
    return 0


def cmd_model_set(args):
    if not MODEL_REF_RE.match(args.model):
        raise SystemExit(
            f"ERROR: invalid model reference: {args.model!r} (want provider/model[#variant])"
        )
    path = resolve_agent_file(model_agents_dir(args.agents_dir), args.agent)
    text, lines, fm_end = read_agent_frontmatter(path)
    for idx in range(1, fm_end):
        if re.match(r"model:\s*", lines[idx]):
            lines[idx] = f"model: {args.model}"
            break
    else:
        insert_at = fm_end
        for idx in range(1, fm_end):
            if re.match(r"mode:\s*", lines[idx]):
                insert_at = idx + 1
                break
        lines.insert(insert_at, f"model: {args.model}")
    backup_agent_file(path)
    write_agent_lines(path, lines, text)
    print(f"AGENT={args.agent}")
    print(f"MODEL={args.model}")
    print(f"FILE={path}")
    return 0


def cmd_model_unset(args):
    path = resolve_agent_file(model_agents_dir(args.agents_dir), args.agent)
    text, lines, fm_end = read_agent_frontmatter(path)
    for idx in range(1, fm_end):
        if re.match(r"model:\s*", lines[idx]):
            del lines[idx]
            backup_agent_file(path)
            write_agent_lines(path, lines, text)
            break
    print(f"AGENT={args.agent}")
    print("MODEL=(inherit)")
    print(f"FILE={path}")
    return 0


MODEL_PRESETS = {
    "inherit": {},
    "free-tier": {
        "planner": "opencode/big-pickle",
        "code-reviewer": "opencode/big-pickle",
        "fullstack-developer": "opencode/deepseek-v4.1-flash-free",
        "tester": "opencode/mimo-v2.6-flash-free",
    },
}


def cmd_model_preset(args):
    agents_dir = model_agents_dir(args.agents_dir)
    if not agents_dir.is_dir():
        raise SystemExit(f"ERROR: agents dir not found: {agents_dir}")
    pins = MODEL_PRESETS[args.preset]
    for path in sorted(agents_dir.glob("*.md")):
        agent = path.stem
        desired = pins.get(agent)
        current = frontmatter_model_of(path)
        if desired is None:
            if current is not None:
                cmd_model_unset(
                    argparse.Namespace(agents_dir=args.agents_dir, agent=agent)
                )
        elif current != desired:
            cmd_model_set(
                argparse.Namespace(
                    agents_dir=args.agents_dir, agent=agent, model=desired
                )
            )
    print(f"PRESET={args.preset}")
    return 0


def watch_tick(run_dir, stale_after_minutes, now_ts):
    """One progress snapshot: (per-task lines, all_terminal, stale_tasks)."""
    board = run_dir / "02-progress.md"
    board_mtime = board.stat().st_mtime if board.exists() else None
    rows = parse_board_rows(run_dir)
    lines = []
    all_terminal = bool(rows)
    stale_tasks = []
    for row in rows:
        last = task_last_update(run_dir, row["task"])
        if last is None:
            last = board_mtime
        age_min = int((now_ts - last) // 60) if last is not None else -1
        terminal = row["status"].strip().lower() in TERMINAL_STATUSES
        if not terminal:
            all_terminal = False
        stale = (not terminal) and age_min >= stale_after_minutes
        if stale:
            stale_tasks.append(row["task"])
        lines.append(
            f"TASK={row['task']} STATUS={row['status']} AGE_MIN={age_min} STALE={stale}"
        )
    return lines, all_terminal, stale_tasks


def cmd_watch(args):
    run_dir = locate_run(args.repo, args.run)
    deadline = time.time() + args.max_minutes * 60 if args.max_minutes > 0 else None
    announced_stale = set()
    tick = 0
    while True:
        tick += 1
        now = time.time()
        lines, all_terminal, stale_tasks = watch_tick(
            run_dir, args.stale_after_minutes, now
        )
        stamp = datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds")
        print(f"WATCH tick={tick} at={stamp} run={args.run}", flush=True)
        for line in lines:
            print(f"  {line}", flush=True)
        for task in stale_tasks:
            if task not in announced_stale:
                print(
                    f"ALERT stale task: {task} "
                    f"(no report/heartbeat for {args.stale_after_minutes}+ min)",
                    flush=True,
                )
                announced_stale.add(task)
        announced_stale &= set(stale_tasks)
        if all_terminal:
            print("WATCH done: all tasks terminal", flush=True)
            return 0
        if deadline is not None and now >= deadline:
            print("WATCH timeout: max-minutes reached", flush=True)
            return 0
        time.sleep(max(args.interval_minutes, 0.0) * 60)


def cmd_focus(args):
    run_dir = locate_run(args.repo, args.run)
    state = load_run_state(run_dir)
    state["focus"] = {
        "text": args.text.strip(),
        "phase": (args.phase or "").strip(),
        "updated_at": iso_now(),
    }
    save_run_state(run_dir, state)
    label = f"[{state['focus']['phase']}] " if state["focus"]["phase"] else ""
    append_event(run_dir, "focus", f"{label}{state['focus']['text']}")
    print(f"FOCUS={label}{state['focus']['text']}")
    return 0


def cmd_steps(args):
    run_dir = locate_run(args.repo, args.run)
    state = load_run_state(run_dir)
    steps = list(state.get("steps", []))
    mutated = False
    if args.step:
        new_steps = []
        for raw in args.step:
            if "|" in raw:
                title, st = raw.rsplit("|", 1)
                title, st = title.strip(), st.strip().lower()
            else:
                title, st = raw.strip(), "pending"
            if st not in VALID_STEP_STATUSES:
                raise SystemExit(
                    f"ERROR: invalid step status: {st!r} (want {', '.join(VALID_STEP_STATUSES)})"
                )
            new_steps.append({"title": title, "status": st})
        steps = new_steps
        mutated = True
    elif args.index is not None:
        if not args.status:
            raise SystemExit("ERROR: --status is required with --index")
        st = args.status.strip().lower()
        if st not in VALID_STEP_STATUSES:
            raise SystemExit(
                f"ERROR: invalid step status: {st!r} (want {', '.join(VALID_STEP_STATUSES)})"
            )
        idx = args.index - 1
        if idx < 0 or idx >= len(steps):
            raise SystemExit(f"ERROR: step index out of range: {args.index}")
        steps[idx]["status"] = st
        mutated = True

    if mutated:
        state["steps"] = steps
        save_run_state(run_dir, state)
        done = sum(1 for item in steps if item.get("status") == "done")
        append_event(run_dir, "steps", f"Checklist updated ({done}/{len(steps)} done)")

    for i, item in enumerate(steps, 1):
        print(f"{i}. [{item.get('status', 'pending')}] {item.get('title', '')}")
    return 0


def cmd_heartbeat(args):
    run_dir = locate_run(args.repo, args.run)
    validate_name(args.task, "task")
    hb = run_dir / "scratch" / args.task / "heartbeat.md"
    hb.parent.mkdir(parents=True, exist_ok=True)
    line = f"- [{iso_now()}] {args.note.strip()}\n"
    with hb.open("a", encoding="utf-8") as handle:
        handle.write(line)
    append_event(run_dir, "heartbeat", f"{args.task}: {args.note.strip()}", task=args.task)
    print(f"HEARTBEAT={hb}")
    return 0


def cmd_feedback(args):
    run_dir = locate_run(args.repo, args.run)
    approval, fb_path = record_feedback(run_dir, args.status, args.comment)
    print(f"APPROVAL={approval['status']}")
    print(f"FEEDBACK={fb_path}")
    return 0


def cmd_runs_list(args):
    root = repo_root(args.repo)
    orch_root = orchestrator_root(root)
    for run_dir in list_run_dirs(orch_root):
        ov = build_run_overview(run_dir, stale_after_minutes=args.stale_after_minutes, root=root)
        s = ov["summary"]
        print(
            f"RUN={ov['run']} PATTERN={ov['pattern']} "
            f"DONE={s['done']}/{s['total']} STALE={s['stale']} "
            f"APPROVAL={ov['approval']['status']} TITLE={ov['title']}"
        )
    return 0


def cmd_runs_clean(args):
    root = repo_root(args.repo)
    orch_root = orchestrator_root(root)
    cutoff = time.time() - max(args.older_than_days, 0.0) * 86400.0
    for run_dir in list_run_dirs(orch_root):
        ov = build_run_overview(run_dir, root=root)
        s = ov["summary"]
        if args.older_than_days > 0:
            mtime = max(
                (p.stat().st_mtime for p in run_dir.rglob("*") if p.is_file()),
                default=run_dir.stat().st_mtime,
            )
            if mtime > cutoff:
                continue
        if not args.force:
            if s["active"] > 0 or ov["worktrees"]:
                print(
                    f"SKIP={run_dir.name} (active={s['active']}, worktrees={len(ov['worktrees'])})"
                )
                continue
        if args.dry_run:
            print(f"[dry-run] WOULD_REMOVE_RUN={run_dir.name}")
        else:
            shutil.rmtree(run_dir)
            print(f"REMOVED_RUN={run_dir.name}")
    return 0


def run_doctor(repo, config_dir, check_models=False, catalog_file=None):
    checks = []
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    checks.append(
        {
            "level": "OK" if sys.version_info >= (3, 9) else "FAIL",
            "check": "python",
            "detail": f"Python {py_ver}",
        }
    )
    git_proc = subprocess.run(["git", "--version"], text=True, capture_output=True)
    checks.append(
        {
            "level": "OK" if git_proc.returncode == 0 else "WARN",
            "check": "git",
            "detail": git_proc.stdout.strip() or "git unavailable",
        }
    )

    cfg_path = config_dir / "opencode.jsonc"
    if not cfg_path.is_file():
        cfg_path = config_dir / "opencode.json"
    if cfg_path.is_file():
        cfg_text = cfg_path.read_text(encoding="utf-8", errors="replace")
        has_default = bool(re.search(r'"default_agent"\s*:\s*"orchestrator"', cfg_text))
        checks.append(
            {
                "level": "OK" if has_default else "WARN",
                "check": "default_agent",
                "detail": f"{cfg_path.name} default_agent={'orchestrator' if has_default else 'not orchestrator'}",
            }
        )
        has_safety = (
            "orchestrator-safety-baseline-v3" in cfg_text
            or '"*System32*"' in cfg_text
        )
        checks.append(
            {
                "level": "OK" if has_safety else "WARN",
                "check": "safety_baseline",
                "detail": "v3 present" if has_safety else "safety baseline missing/older",
            }
        )
    else:
        checks.append(
            {
                "level": "WARN",
                "check": "opencode_config",
                "detail": f"no opencode.json(c) in {config_dir}",
            }
        )

    manifest_file = config_dir / ".opencode-orchestrator-manifest.json"
    if manifest_file.is_file():
        try:
            mdata = json.loads(manifest_file.read_text(encoding="utf-8"))
            mver = mdata.get("orchestrator_version", "unknown")
            checks.append(
                {
                    "level": "OK" if mver == VERSION else "WARN",
                    "check": "manifest",
                    "detail": f"installed={mver}, script={VERSION}",
                }
            )
        except ValueError as exc:
            checks.append({"level": "FAIL", "check": "manifest", "detail": str(exc)})
    else:
        checks.append(
            {
                "level": "WARN",
                "check": "manifest",
                "detail": f"not installed in {config_dir}",
            }
        )

    agents_dir = config_dir / "agents"
    pinned_refs = []
    if agents_dir.is_dir():
        bom_files = []
        bad_fm = []
        bad_models = []
        agent_files = sorted(agents_dir.glob("*.md"))
        for ap in agent_files:
            raw = ap.read_bytes()
            if raw.startswith(b"\xef\xbb\xbf"):
                bom_files.append(ap.name)
            text = raw.decode("utf-8-sig", errors="replace")
            lines = text.splitlines()
            if not lines or lines[0].strip() != "---" or "---" not in [x.strip() for x in lines[1:]]:
                bad_fm.append(ap.name)
                continue
            ref = frontmatter_model_of(ap)
            if ref:
                if not MODEL_REF_RE.match(ref):
                    bad_models.append(f"{ap.name}:{ref}")
                else:
                    pinned_refs.append((ap.name, ref.split("#", 1)[0]))
        if bom_files:
            checks.append(
                {"level": "WARN", "check": "agent_bom", "detail": f"UTF-8 BOM in {', '.join(bom_files)}"}
            )
        if bad_fm:
            checks.append(
                {"level": "FAIL", "check": "agent_frontmatter", "detail": f"invalid frontmatter: {', '.join(bad_fm)}"}
            )
        if bad_models:
            checks.append(
                {"level": "FAIL", "check": "agent_models", "detail": f"invalid model ref: {', '.join(bad_models)}"}
            )
        if not bom_files and not bad_fm and not bad_models:
            checks.append(
                {
                    "level": "OK",
                    "check": "installed_agents",
                    "detail": f"{len(agent_files)} agents valid, {len(pinned_refs)} pinned",
                }
            )
    else:
        checks.append(
            {"level": "WARN", "check": "installed_agents", "detail": f"missing {agents_dir}"}
        )

    root = repo_root(repo)
    wt_root = root / ".orchestrator-worktrees"
    orphans = []
    if wt_root.is_dir():
        for run_wt in sorted(wt_root.iterdir()):
            if not run_wt.is_dir():
                continue
            run_dir = orchestrator_root(root) / run_wt.name
            if not run_dir.is_dir():
                orphans.append(run_wt.name)
                continue
            rows = {r["task"]: r["status"].strip().lower() for r in parse_board_rows(run_dir)}
            for task_wt in sorted(run_wt.iterdir()):
                if task_wt.is_dir() and rows.get(task_wt.name) in TERMINAL_STATUSES:
                    orphans.append(f"{run_wt.name}/{task_wt.name}")
    checks.append(
        {
            "level": "WARN" if orphans else "OK",
            "check": "orphan_worktrees",
            "detail": ", ".join(orphans) if orphans else "none",
        }
    )

    if check_models and pinned_refs:
        try:
            if catalog_file:
                catalog = json.loads(Path(catalog_file).read_text(encoding="utf-8"))
            else:
                req = urllib.request.Request(
                    "https://models.dev/api.json",
                    headers={"User-Agent": "opencode-orchestrator-doctor"},
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    catalog = json.loads(resp.read().decode("utf-8"))
            missing = []
            for fname, ref in pinned_refs:
                prov, mod_id = ref.split("/", 1)
                models = (catalog.get(prov) or {}).get("models", {})
                if mod_id not in models:
                    missing.append(f"{fname}:{ref}")
            checks.append(
                {
                    "level": "FAIL" if missing else "OK",
                    "check": "pinned_models_catalog",
                    "detail": ", ".join(missing) if missing else f"all {len(pinned_refs)} present",
                }
            )
        except Exception as exc:
            checks.append(
                {"level": "WARN", "check": "pinned_models_catalog", "detail": f"unreachable: {exc}"}
            )
    return checks


def cmd_doctor(args):
    cfg = Path(args.config_dir).expanduser() if args.config_dir else opencode_config_dir()
    checks = run_doctor(
        args.repo,
        cfg,
        check_models=args.check_models,
        catalog_file=args.catalog_file,
    )
    has_fail = any(c["level"] == "FAIL" for c in checks)
    has_warn = any(c["level"] == "WARN" for c in checks)
    for item in checks:
        print(f"[{item['level']}] {item['check']}: {item['detail']}")
    overall = "FAIL" if has_fail else ("WARN" if has_warn else "OK")
    print(f"DOCTOR_STATUS={overall}")
    return 1 if has_fail else 0


def dashboard_pid_path(orch_root):
    return orch_root / ".dashboard.json"


def _dashboard_alive(url, expected_repo=None):
    try:
        req = urllib.request.Request(url.rstrip("/") + "/api/overview")
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            if resp.status != 200:
                return False
            if expected_repo is None:
                return True
            data = json.loads(resp.read().decode("utf-8"))
            return Path(data.get("repo", "")).resolve() == Path(expected_repo).resolve()
    except Exception:
        return False


def stop_dashboard(orch_root):
    meta_path = dashboard_pid_path(orch_root)
    if not meta_path.is_file():
        print("STOPPED=False")
        return 0
    pid = None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        pid = int(data.get("pid"))
    except (OSError, ValueError, TypeError):
        pid = None
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    try:
        meta_path.unlink()
    except OSError:
        pass
    print("STOPPED=True")
    if pid:
        print(f"PID={pid}")
    return 0


def cmd_serve(args):
    root = repo_root(args.repo)
    orch_root = orchestrator_root(root)
    orch_root.mkdir(parents=True, exist_ok=True)
    if getattr(args, "stop", False):
        return stop_dashboard(orch_root)

    cfg_dir = Path(args.config_dir).expanduser() if getattr(args, "config_dir", None) else None
    k_dir = getattr(args, "knowledge_dir", None)
    url = f"http://{args.host}:{args.port}/"

    if getattr(args, "daemon", False):
        meta_path = dashboard_pid_path(orch_root)
        if meta_path.is_file():
            try:
                saved = json.loads(meta_path.read_text(encoding="utf-8"))
                saved_url = saved.get("url", url)
                saved_pid = saved.get("pid")
                if _dashboard_alive(saved_url, expected_repo=root):
                    print("ALREADY_RUNNING=True", flush=True)
                    print(f"ARTIFACT_VIEWER={saved_url}", flush=True)
                    print(f"PID={saved_pid}", flush=True)
                    if getattr(args, "open", False):
                        webbrowser.open(saved_url)
                    return 0
            except (OSError, ValueError):
                pass
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "serve",
            "--repo",
            str(root),
            "--host",
            args.host,
            "--port",
            str(args.port),
        ]
        if cfg_dir is not None:
            cmd += ["--config-dir", str(cfg_dir)]
        if k_dir is not None:
            cmd += ["--knowledge-dir", str(k_dir)]
        spawn_kwargs = {}
        if os.name == "nt":
            spawn_kwargs["creationflags"] = (
                subprocess.DETACHED_PROCESS
                | subprocess.CREATE_NEW_PROCESS_GROUP
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
        else:
            spawn_kwargs["start_new_session"] = True
        child = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            **spawn_kwargs,
        )
        deadline = time.time() + 5.0
        alive = False
        while time.time() < deadline:
            if _dashboard_alive(url, expected_repo=root):
                alive = True
                break
            if child.poll() is not None:
                break
            time.sleep(0.15)
        if not alive:
            if child.poll() is None:
                child.terminate()
            raise SystemExit(
                f"ERROR: dashboard failed to start on {url}; pick another --port"
            )
        atomic_write_text(
            meta_path,
            json.dumps(
                {
                    "pid": child.pid,
                    "host": args.host,
                    "port": args.port,
                    "url": url,
                    "repo": str(root),
                    "started_at": iso_now(),
                },
                indent=2,
            )
            + "\n",
        )
        if getattr(args, "open", False):
            webbrowser.open(url)
        print("DAEMON=True", flush=True)
        print(f"ARTIFACT_VIEWER={url}", flush=True)
        print(f"PID={child.pid}", flush=True)
        print(f"ARTIFACT_ROOT={orch_root}", flush=True)
        return 0

    try:
        server = ThreadingHTTPServer(
            (args.host, args.port),
            make_handler(orch_root, repo_dir=root, config_dir=cfg_dir, kdir=k_dir),
        )
    except OSError as exc:
        raise SystemExit(
            f"ERROR: cannot bind {args.host}:{args.port} ({exc}); pick another --port"
        )
    print(f"ARTIFACT_VIEWER={url}", flush=True)
    print(f"ARTIFACT_ROOT={orch_root}", flush=True)
    if getattr(args, "open", False):
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


# --------------------------------------------------------------------------

def main(argv=None):
    # Always emit UTF-8: on Windows the default console codepage would
    # otherwise mangle non-ASCII output (e.g. Vietnamese knowledge titles).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, OSError, ValueError):
            pass
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="scaffold an artifact run")
    p_init.add_argument("--repo", default=".")
    p_init.add_argument("--title", required=True)
    p_init.add_argument("--slug")
    p_init.add_argument("--pattern", choices=VALID_PATTERNS, default="orchestrated")
    p_init.add_argument("--integrity", choices=VALID_INTEGRITY, default="development")
    p_init.add_argument("--force", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_record = sub.add_parser("record", help="write worker report + update board")
    p_record.add_argument("--repo", default=".")
    p_record.add_argument("--run", required=True)
    p_record.add_argument("--task", required=True)
    p_record.add_argument("--owner", required=True)
    p_record.add_argument("--status", required=True)
    p_record.add_argument("--summary", default="")
    p_record.add_argument("--files", default="")
    p_record.add_argument("--evidence", default="")
    p_record.add_argument("--blocker", default="")
    p_record.set_defaults(func=cmd_record)

    p_wt = sub.add_parser("worktree", help="per-task git worktree management")
    wt_sub = p_wt.add_subparsers(dest="wt_command", required=True)
    p_create = wt_sub.add_parser("create")
    p_create.add_argument("--repo", default=".")
    p_create.add_argument("--run", required=True)
    p_create.add_argument("--task", required=True)
    p_create.add_argument("--base", default="HEAD")
    p_create.add_argument("--branch-prefix", default="orchestrator")
    p_create.set_defaults(func=cmd_worktree_create)
    p_list = wt_sub.add_parser("list")
    p_list.add_argument("--repo", default=".")
    p_list.add_argument("--run")
    p_list.set_defaults(func=cmd_worktree_list)
    p_remove = wt_sub.add_parser("remove")
    p_remove.add_argument("--repo", default=".")
    p_remove.add_argument("--run", required=True)
    p_remove.add_argument("--task", required=True)
    p_remove.add_argument("--branch-prefix", default="orchestrator")
    p_remove.add_argument("--force", action="store_true")
    p_remove.add_argument("--delete-branch", action="store_true")
    p_remove.set_defaults(func=cmd_worktree_remove)

    p_serve = sub.add_parser("serve", help="Antigravity-style localhost mission control dashboard")
    p_serve.add_argument("--repo", default=".")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--open", action="store_true", help="open dashboard in default browser")
    p_serve.add_argument("--daemon", action="store_true", help="start dashboard in background and return")
    p_serve.add_argument("--stop", action="store_true", help="stop background dashboard for this repo")
    p_serve.add_argument("--config-dir", default=None)
    p_serve.add_argument("--knowledge-dir", default=None)
    p_serve.set_defaults(func=cmd_serve)

    p_focus = sub.add_parser("focus", help="update live focus banner for a run")
    p_focus.add_argument("--repo", default=".")
    p_focus.add_argument("--run", required=True)
    p_focus.add_argument("--text", required=True)
    p_focus.add_argument("--phase", default="")
    p_focus.set_defaults(func=cmd_focus)

    p_steps = sub.add_parser("steps", help="manage ordered steps checklist for a run")
    p_steps.add_argument("--repo", default=".")
    p_steps.add_argument("--run", required=True)
    p_steps.add_argument(
        "--step",
        action="append",
        help="repeatable 'Title|status' entry (replaces checklist)",
    )
    p_steps.add_argument("--index", type=int, default=None, help="1-based step index to update")
    p_steps.add_argument("--status", choices=VALID_STEP_STATUSES, default=None)
    p_steps.add_argument("--show", action="store_true")
    p_steps.set_defaults(func=cmd_steps)

    p_hb = sub.add_parser("heartbeat", help="append a timestamped worker heartbeat note")
    p_hb.add_argument("--repo", default=".")
    p_hb.add_argument("--run", required=True)
    p_hb.add_argument("--task", required=True)
    p_hb.add_argument("--note", required=True)
    p_hb.set_defaults(func=cmd_heartbeat)

    p_fb = sub.add_parser("feedback", help="record user approval or change request")
    p_fb.add_argument("--repo", default=".")
    p_fb.add_argument("--run", required=True)
    p_fb.add_argument("--status", choices=VALID_APPROVAL_STATUSES, required=True)
    p_fb.add_argument("--comment", default="")
    p_fb.set_defaults(func=cmd_feedback)

    p_runs = sub.add_parser("runs", help="list or clean up .orchestrator runs")
    runs_sub = p_runs.add_subparsers(dest="runs_command", required=True)
    p_rlist = runs_sub.add_parser("list", help="list runs with progress summary")
    p_rlist.add_argument("--repo", default=".")
    p_rlist.add_argument("--stale-after-minutes", type=int, default=15)
    p_rlist.set_defaults(func=cmd_runs_list)
    p_rclean = runs_sub.add_parser("clean", help="remove finished runs")
    p_rclean.add_argument("--repo", default=".")
    p_rclean.add_argument("--older-than-days", type=float, default=0.0)
    p_rclean.add_argument("--dry-run", action="store_true")
    p_rclean.add_argument("--force", action="store_true")
    p_rclean.set_defaults(func=cmd_runs_clean)

    p_doc = sub.add_parser("doctor", help="verify OpenCode config, agents, worktrees, and pins")
    p_doc.add_argument("--repo", default=".")
    p_doc.add_argument("--config-dir", default=None)
    p_doc.add_argument("--check-models", action="store_true")
    p_doc.add_argument("--catalog-file", default=None)
    p_doc.set_defaults(func=cmd_doctor)

    p_knowledge = sub.add_parser("knowledge", help="shared cross-project knowledge base")
    p_knowledge.add_argument(
        "--knowledge-dir",
        default=None,
        help="override knowledge dir (default: <opencode-config>/orchestrator-knowledge)",
    )
    p_knowledge.add_argument(
        "--max-depth",
        type=int,
        default=0,
        help="subfolder levels to scan for entries (0 = top level only)",
    )
    k_sub = p_knowledge.add_subparsers(dest="k_command", required=True)
    p_kadd = k_sub.add_parser("add", help="record a verified reusable solution")
    p_kadd.add_argument("--title", required=True)
    p_kadd.add_argument("--problem", required=True)
    p_kadd.add_argument("--solution", required=True)
    p_kadd.add_argument("--tags", default="")
    p_kadd.add_argument("--evidence", default="")
    p_kadd.add_argument("--source", default="")
    p_kadd.set_defaults(func=cmd_knowledge_add)
    p_klist = k_sub.add_parser("list", help="list entries, newest first")
    p_klist.add_argument("--limit", type=int, default=20)
    p_klist.add_argument("--tag", default=None)
    p_klist.set_defaults(func=cmd_knowledge_list)
    p_ksearch = k_sub.add_parser("search", help="search entries by keywords")
    p_ksearch.add_argument("query", nargs="+")
    p_ksearch.add_argument("--limit", type=int, default=10)
    p_ksearch.add_argument("--tag", default=None)
    p_ksearch.set_defaults(func=cmd_knowledge_search)
    p_kshow = k_sub.add_parser("show", help="print one entry by id or unique prefix")
    p_kshow.add_argument("id")
    p_kshow.set_defaults(func=cmd_knowledge_show)
    p_krm = k_sub.add_parser("remove", help="delete one entry by id or unique prefix")
    p_krm.add_argument("id")
    p_krm.set_defaults(func=cmd_knowledge_remove)

    p_status = sub.add_parser("status", help="per-task progress/staleness check")
    p_status.add_argument("--repo", default=".")
    p_status.add_argument("--run", required=True)
    p_status.add_argument("--stale-after-minutes", type=int, default=15)
    p_status.set_defaults(func=cmd_status)

    p_watch = sub.add_parser("watch", help="poll progress until all tasks finish")
    p_watch.add_argument("--repo", default=".")
    p_watch.add_argument("--run", required=True)
    p_watch.add_argument("--interval-minutes", type=float, default=5)
    p_watch.add_argument("--stale-after-minutes", type=int, default=15)
    p_watch.add_argument(
        "--max-minutes",
        type=float,
        default=0,
        help="stop after N minutes (0 = until all tasks terminal)",
    )
    p_watch.set_defaults(func=cmd_watch)

    p_model = sub.add_parser("model", help="per-agent model pin config")
    p_model.add_argument(
        "--agents-dir",
        default=None,
        help="agents dir (default: <opencode-config>/agents)",
    )
    m_sub = p_model.add_subparsers(dest="m_command", required=True)
    p_mlist = m_sub.add_parser("list", help="list agents and their model pins")
    p_mlist.set_defaults(func=cmd_model_list)
    p_mshow = m_sub.add_parser("show", help="show one agent's model pin")
    p_mshow.add_argument("agent")
    p_mshow.set_defaults(func=cmd_model_show)
    p_mset = m_sub.add_parser("set", help="set or replace an agent's model pin")
    p_mset.add_argument("agent")
    p_mset.add_argument("model", help="provider/model[#variant]")
    p_mset.set_defaults(func=cmd_model_set)
    p_munset = m_sub.add_parser("unset", help="remove a pin (inherit session model)")
    p_munset.add_argument("agent")
    p_munset.set_defaults(func=cmd_model_unset)
    p_mpreset = m_sub.add_parser("preset", help="apply a preset across agents (inherit or free-tier)")
    p_mpreset.add_argument("preset", choices=sorted(MODEL_PRESETS))
    p_mpreset.set_defaults(func=cmd_model_preset)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
