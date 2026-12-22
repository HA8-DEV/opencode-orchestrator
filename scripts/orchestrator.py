#!/usr/bin/env python3
"""Local Antigravity-style orchestration helpers for OpenCode.

Subcommands:
  init      Scaffold an artifact run under .orchestrator/<run>/
  record    Write one worker report and upsert its board row
  worktree  Create/list/remove per-task git worktrees
  serve     Localhost artifact viewer (board + markdown artifacts)
  status    Per-task progress check: last-update age + STALE flags
  watch     Poll progress every few minutes, alerting on stale tasks
  model     Per-agent model pin: list/show/set/unset
  knowledge Shared cross-project memory: add/list/search/show/remove entries

Only stdlib is used. The viewer binds to 127.0.0.1 by default and only
exposes .orchestrator artifacts of the selected repository.
"""

import argparse
import html
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import unicodedata
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

VERSION = "1.2.0"

ARTIFACT_FILES = (
    "00-request.md",
    "01-implementation-plan.md",
    "02-progress.md",
    "03-walkthrough.md",
)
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


# --------------------------------------------------------------------------
# init: artifact scaffold
# --------------------------------------------------------------------------

REQUEST_TEMPLATE = """# Request — {title}

- Created: {created}
- Integrity: development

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

    created = datetime.now().astimezone().isoformat(timespec="seconds")
    values = {"title": args.title, "created": created}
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
        target.write_text(template.format(**values), encoding="utf-8")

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
    board.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def cmd_record(args):
    run_dir = locate_run(args.repo, args.run)
    validate_name(args.task, "task")
    report = run_dir / "reports" / f"{args.task}.md"
    report.parent.mkdir(parents=True, exist_ok=True)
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
    report.write_text(body, encoding="utf-8")
    upsert_board(
        run_dir, args.task, args.owner, args.status,
        args.files, args.evidence, args.blocker,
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
    return 0


def cmd_worktree_list(args):
    root = repo_root(args.repo)
    prefix = str((root / ".orchestrator-worktrees").resolve())
    if args.run:
        validate_name(args.run, "run")
        prefix = str((root / ".orchestrator-worktrees" / args.run).resolve())
    for entry in worktree_entries(root):
        path = str(Path(entry["path"]).resolve())
        if path.startswith(prefix):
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

    if args.delete_branch:
        flag = "-D" if args.force else "-d"
        git_text(root, "branch", flag, branch)
        print(f"DELETED_BRANCH={branch}")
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


def page_html(title, body):
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title><style>{PAGE_CSS}</style></head>"
        f"<body>{body}</body></html>"
    )


def safe_artifact_file(run_dir, rel):
    if rel in ARTIFACT_FILES:
        candidate = (run_dir / rel).resolve()
    elif rel.startswith("reports/") and rel.endswith(".md"):
        candidate = (run_dir / rel).resolve()
    else:
        return None
    if not candidate.is_relative_to(run_dir.resolve()) or not candidate.is_file():
        return None
    return candidate


def make_handler(orch_root):
    orch_root = orch_root.resolve()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # keep console clean
            pass

        def send_bytes(self, data, content_type="text/html; charset=utf-8", status=200):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def send_page(self, title, body, status=200):
            self.send_bytes(page_html(title, body).encode("utf-8"), status=status)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            query = parse_qs(parsed.query)
            parts = [p for p in path.split("/") if p]

            if not parts:
                items = []
                if orch_root.is_dir():
                    runs = sorted(
                        (p for p in orch_root.iterdir() if p.is_dir()),
                        key=lambda p: p.name,
                        reverse=True,
                    )
                    for run in runs:
                        items.append(
                            f"<li><a href='/run/{quote(run.name)}/'>{html.escape(run.name)}</a></li>"
                        )
                body = "<h1>Orchestrator artifacts</h1><ul>" + "".join(items) + "</ul>"
                if not items:
                    body += "<p>No runs yet. Create one with: orchestrator.py init</p>"
                return self.send_page("Orchestrator artifacts", body)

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
                links = []
                for name in ARTIFACT_FILES:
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
                    f"<p class='crumb'><a href='/'>runs</a> / {html.escape(run_name)}"
                    f" · <a href=''>refresh</a></p>"
                    f"<h1>{html.escape(run_name)}</h1>"
                    f"<ul>{''.join(links)}</ul><hr>{live_html}<hr>{board_html}"
                )
                return self.send_page(run_name, body)

            rel = "/".join(parts[2:])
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
    entry_id = f"{stamp}-{slugify(args.title, fallback='entry')}"
    created = datetime.now().astimezone().isoformat(timespec="seconds")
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


def cmd_knowledge_list(args):
    kdir = knowledge_dir(args.knowledge_dir)
    scanned = knowledge_scan(kdir, args.max_depth)
    files = [path for path, _rel, _mtime_ns, _size in reversed(scanned)][: args.limit]
    for path in files:
        with path.open(encoding="utf-8", errors="replace") as handle:
            head = handle.read(2048)
        title = path.stem
        for line in head.splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
        print(f"{path.stem} | {title}")
    return 0


def cmd_knowledge_search(args):
    kdir = knowledge_dir(args.knowledge_dir)
    tokens = sorted(knowledge_tokens(" ".join(args.query)))
    if not kdir.is_dir() or not tokens:
        return 0
    candidates = None
    try:
        conn = sync_knowledge_index(kdir, args.max_depth)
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
        for path, rel, _mtime_ns, _size in knowledge_scan(kdir, args.max_depth):
            parsed = parse_knowledge_entry(path, path.read_text(encoding="utf-8"))
            candidates.append(
                (rel, parsed["title"], parsed["tags"], " ".join(parsed["tokens"]))
            )
    scored = []
    for rel, title, tags, token_text in candidates:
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
            scored.append((score, rel, title))
    scored.sort(key=lambda item: (-item[0], item[1]))
    for score, rel, title in scored[: args.limit]:
        print(f"{Path(rel).stem} | score={score} | {title}")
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
        rows.append({"task": cells[0], "owner": cells[1], "status": cells[2]})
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
        lines = path.read_text(encoding="utf-8").splitlines()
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
    text = path.read_text(encoding="utf-8")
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


def cmd_serve(args):
    root = repo_root(args.repo)
    orch_root = orchestrator_root(root)
    orch_root.mkdir(parents=True, exist_ok=True)
    try:
        server = ThreadingHTTPServer((args.host, args.port), make_handler(orch_root))
    except OSError as exc:
        raise SystemExit(
            f"ERROR: cannot bind {args.host}:{args.port} ({exc}); pick another --port"
        )
    print(f"ARTIFACT_VIEWER=http://{args.host}:{args.port}/", flush=True)
    print(f"ARTIFACT_ROOT={orch_root}", flush=True)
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

    p_serve = sub.add_parser("serve", help="localhost artifact viewer")
    p_serve.add_argument("--repo", default=".")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.set_defaults(func=cmd_serve)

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
    p_klist.set_defaults(func=cmd_knowledge_list)
    p_ksearch = k_sub.add_parser("search", help="search entries by keywords")
    p_ksearch.add_argument("query", nargs="+")
    p_ksearch.add_argument("--limit", type=int, default=10)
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

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
