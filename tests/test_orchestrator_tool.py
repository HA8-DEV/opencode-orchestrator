import http.client
import importlib.util
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "orchestrator.py"
BASE = pathlib.Path(tempfile.mkdtemp(prefix="orchestrator-tool-test-"))
REPO = BASE / "repo"


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def run(cmd, cwd=None, check=True):
    proc = subprocess.run(
        cmd, cwd=cwd, text=True, encoding="utf-8", errors="replace", capture_output=True
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"command failed {cmd}\n{proc.stdout}\n{proc.stderr}")
    return proc


def git(*args, cwd=REPO):
    return run(["git", *args], cwd=cwd)


def main():
    proc = run([sys.executable, str(SCRIPT), "--version"])
    assert "1.3.0" in proc.stdout, proc.stdout + proc.stderr

    REPO.mkdir(parents=True)
    git("init", "-b", "main")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Orchestrator Test")
    (REPO / "README.md").write_text("# test\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "init")

    proc = run([sys.executable, str(SCRIPT), "init", "--repo", str(REPO), "--title", "Test Run Alpha"])
    kv = dict(line.split("=", 1) for line in proc.stdout.strip().splitlines() if "=" in line)
    run_id = kv["RUN"]
    run_dir = pathlib.Path(kv["RUN_DIR"])
    for name in ("00-request.md", "01-implementation-plan.md", "02-progress.md", "03-walkthrough.md"):
        assert (run_dir / name).is_file(), name
    assert (run_dir / "reports").is_dir() and (run_dir / "scratch").is_dir()

    for status in ("running", "done"):
        run([
            sys.executable, str(SCRIPT), "record",
            "--repo", str(REPO), "--run", run_id, "--task", "T1",
            "--owner", "fullstack-developer", "--status", status,
            "--summary", "did the thing", "--files", "src/a.py",
            "--evidence", "pytest 3 passed", "--blocker", "",
        ])
    board = (run_dir / "02-progress.md").read_text(encoding="utf-8")
    assert board.count("| T1 |") == 1 and "| done |" in board, board
    assert (run_dir / "reports" / "T1.md").is_file()

    def create_wt(task):
        proc = run([
            sys.executable, str(SCRIPT), "worktree", "create",
            "--repo", str(REPO), "--run", run_id, "--task", task,
        ])
        data = dict(line.split("=", 1) for line in proc.stdout.strip().splitlines() if "=" in line)
        return pathlib.Path(data["WORKTREE"]), data["BRANCH"]

    wt1, branch1 = create_wt("T1")
    wt2, branch2 = create_wt("T2")
    assert branch1.endswith(run_id + "/T1") and branch2.endswith(run_id + "/T2")
    for wt, fname in ((wt1, "one.txt"), (wt2, "two.txt")):
        (wt / fname).write_text(fname + "\n", encoding="utf-8")
        git("add", ".", cwd=wt)
        git("commit", "-m", f"work {fname}", cwd=wt)

    proc = run([sys.executable, str(SCRIPT), "worktree", "list", "--repo", str(REPO), "--run", run_id])
    assert branch1 in proc.stdout and branch2 in proc.stdout

    wt3, _ = create_wt("T3")
    (wt3 / "README.md").write_text("dirty\n", encoding="utf-8")
    proc = run([
        sys.executable, str(SCRIPT), "worktree", "remove",
        "--repo", str(REPO), "--run", run_id, "--task", "T3",
    ], check=False)
    assert proc.returncode == 2 and wt3.exists()
    git("checkout", "--", "README.md", cwd=wt3)
    run([
        sys.executable, str(SCRIPT), "worktree", "remove",
        "--repo", str(REPO), "--run", run_id, "--task", "T3",
    ])
    assert not wt3.exists()

    spec = importlib.util.spec_from_file_location("orchestrator_tool", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rendered = mod.render_markdown(
        "# Hello\n\n<script>alert(1)</script>\n\n- a **b**\n\n"
        "| A | B |\n|---|---|\n| 1 | <b>x</b> |\n"
    )
    assert "<h1>Hello</h1>" in rendered and "&lt;script&gt;" in rendered, rendered
    assert "<strong>b</strong>" in rendered, rendered
    assert "<table>" in rendered and "<thead>" in rendered, rendered
    assert "<th>A</th>" in rendered and "<td>&lt;b&gt;x&lt;/b&gt;</td>" in rendered, rendered

    port = free_port()
    server = subprocess.Popen(
        [sys.executable, str(SCRIPT), "serve", "--repo", str(REPO), "--port", str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        body = None
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as resp:
                    body = resp.read().decode("utf-8")
                break
            except Exception:
                time.sleep(0.3)
        assert body and run_id in body, body

        def get(path):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", path)
            resp = conn.getresponse()
            data = resp.read().decode("utf-8", errors="replace")
            conn.close()
            return resp.status, data

        status, data = get(f"/run/{run_id}/")
        assert status == 200 and "02-progress" in data, (status, data[:500])
        assert "<h2>Live status</h2>" in data and "<table>" in data, data
        assert "badge-done" in data, data
        status, data = get(f"/run/{run_id}/02-progress.md")
        assert status == 200 and "T1" in data, (status, data[:500])
        status, data = get(f"/run/{run_id}/reports/T1.md")
        assert status == 200 and "did the thing" in data, (status, data[:500])
        status, _ = get(f"/run/{run_id}/../02-progress.md")
        assert status == 404
        status, _ = get(f"/run/{run_id}/../../README.md")
        assert status == 404
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()

    # status: progress/staleness from report + heartbeat mtimes
    run(
        [
            sys.executable, str(SCRIPT), "record",
            "--repo", str(REPO), "--run", run_id,
            "--task", "T2", "--owner", "debugger", "--status", "in-progress",
            "--summary", "investigating",
        ]
    )
    heartbeat = REPO / ".orchestrator" / run_id / "scratch" / "T2" / "heartbeat.md"
    heartbeat.parent.mkdir(parents=True, exist_ok=True)
    heartbeat.write_text("working\n", encoding="utf-8")
    proc = run([sys.executable, str(SCRIPT), "status", "--repo", str(REPO), "--run", run_id])
    assert "TASK=T2" in proc.stdout and "STALE=False" in proc.stdout, proc.stdout
    assert "TASK=T1" in proc.stdout, proc.stdout
    old = time.time() - 3600
    os.utime(heartbeat, (old, old))
    report2 = REPO / ".orchestrator" / run_id / "reports" / "T2.md"
    if report2.exists():
        os.utime(report2, (old, old))
    proc = run(
        [
            sys.executable, str(SCRIPT), "status",
            "--repo", str(REPO), "--run", run_id,
            "--stale-after-minutes", "15",
        ]
    )
    assert "TASK=T2" in proc.stdout and "STALE=True" in proc.stdout, proc.stdout
    stale_html = mod.render_live_status_html(run_dir, stale_after_minutes=15)
    assert "badge-stale" in stale_html and "STALE" in stale_html, stale_html
    proc = run(
        [sys.executable, str(SCRIPT), "status", "--repo", str(REPO), "--run", "no-such-run"],
        check=False,
    )
    assert proc.returncode != 0, proc.stdout

    # watch: stale in-progress task alerts once across multiple ticks, then
    # max-minutes stops it; once every task is terminal it exits with WATCH done
    proc = run(
        [
            sys.executable, str(SCRIPT), "watch",
            "--repo", str(REPO), "--run", run_id,
            "--interval-minutes", "0.005", "--max-minutes", "0.02",
        ]
    )
    assert proc.stdout.count("WATCH tick=") >= 2, proc.stdout
    assert proc.stdout.count("ALERT stale task: T2") == 1, proc.stdout
    assert "WATCH timeout" in proc.stdout, proc.stdout
    run(
        [
            sys.executable, str(SCRIPT), "record",
            "--repo", str(REPO), "--run", run_id,
            "--task", "T2", "--owner", "debugger", "--status", "done",
            "--summary", "finished",
        ]
    )
    proc = run(
        [
            sys.executable, str(SCRIPT), "watch",
            "--repo", str(REPO), "--run", run_id,
            "--interval-minutes", "0.01", "--max-minutes", "0.02",
        ]
    )
    assert "WATCH done" in proc.stdout, proc.stdout

    # watch on empty board keeps polling until max-minutes; failed is terminal
    proc = run(
        [
            sys.executable, str(SCRIPT), "init",
            "--repo", str(REPO), "--title", "Empty Watch Run",
        ]
    )
    empty_kv = dict(
        line.split("=", 1) for line in proc.stdout.strip().splitlines() if "=" in line
    )
    empty_run_id = empty_kv["RUN"]
    proc = run(
        [
            sys.executable, str(SCRIPT), "watch",
            "--repo", str(REPO), "--run", empty_run_id,
            "--interval-minutes", "0.005", "--max-minutes", "0.015",
        ]
    )
    assert "WATCH timeout" in proc.stdout and "WATCH done" not in proc.stdout, proc.stdout
    run(
        [
            sys.executable, str(SCRIPT), "record",
            "--repo", str(REPO), "--run", empty_run_id,
            "--task", "T1", "--owner", "debugger", "--status", "failed",
            "--summary", "gave up",
        ]
    )
    failed_report = REPO / ".orchestrator" / empty_run_id / "reports" / "T1.md"
    os.utime(failed_report, (old, old))
    proc = run(
        [
            sys.executable, str(SCRIPT), "status",
            "--repo", str(REPO), "--run", empty_run_id,
            "--stale-after-minutes", "15",
        ]
    )
    assert "TASK=T1" in proc.stdout and "STALE=False" in proc.stdout, proc.stdout
    proc = run(
        [
            sys.executable, str(SCRIPT), "watch",
            "--repo", str(REPO), "--run", empty_run_id,
            "--interval-minutes", "0.005", "--max-minutes", "0.02",
        ]
    )
    assert "WATCH done" in proc.stdout, proc.stdout

    # knowledge: shared cross-project memory in an isolated dir
    kdir = BASE / "knowledge"

    def knowledge(*args, **kwargs):
        cmd = [sys.executable, str(SCRIPT), "knowledge", "--knowledge-dir", str(kdir), *args]
        return run(cmd, **kwargs)

    proc = knowledge(
        "add",
        "--title", "Fix flaky login test",
        "--problem", "Race in token refresh under parallel tests",
        "--solution", "Serialize refresh behind a single-flight lock",
        "--tags", "race,auth,testing",
        "--evidence", "suite green 10/10 runs",
        "--source", "project-a",
    )
    assert "ID=" in proc.stdout, proc.stdout
    entry_id = proc.stdout.split("ID=")[1].splitlines()[0].strip()
    knowledge(
        "add",
        "--title", "Bake sourdough starter",
        "--problem", "starter smells bad",
        "--solution", "feed daily",
        "--source", "project-b",
    )
    proc = knowledge("search", "race", "token")
    assert entry_id in proc.stdout and "score=" in proc.stdout, proc.stdout
    proc = knowledge("search", "sourdough")
    assert entry_id not in proc.stdout, proc.stdout
    proc = knowledge("list")
    assert entry_id in proc.stdout and "Fix flaky login test" in proc.stdout, proc.stdout
    proc = knowledge("show", entry_id)
    assert "Serialize refresh" in proc.stdout, proc.stdout
    proc = knowledge("show", entry_id[:-3])
    assert "Serialize refresh" in proc.stdout, proc.stdout
    proc = knowledge("show", "no-such-entry", check=False)
    assert proc.returncode != 0, proc.stdout

    # depth: subfolder entries are invisible at depth 0, visible when widened
    nested = kdir / "deep" / "20261215-000000-nested-entry.md"
    nested.parent.mkdir(parents=True)
    nested.write_text(
        "# Nested entry\n\n- tags: nested\n\n## Problem\nx\n\n## Solution\ny\n",
        encoding="utf-8",
    )
    proc = knowledge("search", "nested")
    assert "Nested entry" not in proc.stdout, proc.stdout
    proc = knowledge("--max-depth", "1", "search", "nested")
    assert "Nested entry" in proc.stdout, proc.stdout

    # the on-disk index is written and reused by later searches
    assert (kdir / ".index.db").is_file()
    proc = knowledge("search", "race", "token")
    assert entry_id in proc.stdout, proc.stdout

    # Vietnamese queries tokenize with diacritics intact; README is not an entry
    knowledge(
        "add",
        "--title", "Sửa lỗi đăng nhập quá chậm",
        "--problem", "Token hết hạn phải xử lí lại từ đầu mỗi request",
        "--solution", "Cache token trong bộ nhớ kèm khóa refresh",
        "--source", "project-c",
    )
    proc = knowledge("search", "xử", "lí")
    assert "Sửa lỗi đăng nhập" in proc.stdout, proc.stdout
    assert (kdir / "README.md").is_file()
    proc = knowledge("search", "disposable")
    assert "disposable" not in proc.stdout, proc.stdout
    proc = knowledge(
        "add",
        "--title", "Fix flaky login test",
        "--problem", "again",
        "--solution", "again",
        check=False,
    )
    assert "WARNING" in proc.stderr, proc.stderr

    # remove: deletes entry by unique prefix and drops it from sqlite index
    proc = knowledge("remove", entry_id[:-3])
    assert f"REMOVED_ID={entry_id}" in proc.stdout, proc.stdout
    assert not (kdir / f"{entry_id}.md").exists()
    proc = knowledge("show", entry_id, check=False)
    assert proc.returncode != 0, proc.stdout
    proc = knowledge("search", "single-flight")
    assert entry_id not in proc.stdout, proc.stdout
    proc = knowledge("search", "sourdough")
    assert "Bake sourdough starter" in proc.stdout, proc.stdout
    proc = knowledge("remove", "no-such-entry", check=False)
    assert proc.returncode != 0, proc.stdout

    # model: per-agent pin config on an isolated agents dir
    agents_dir = BASE / "agents-model-test"
    agents_dir.mkdir(parents=True)
    (agents_dir / "alpha.md").write_text(
        "---\ndescription: a\nmode: subagent\nmodel: oldprov/old-model\n---\nbody\n",
        encoding="utf-8",
    )
    (agents_dir / "beta.md").write_text(
        "---\ndescription: b\nmode: subagent\n---\nbody\n",
        encoding="utf-8",
    )

    def model(*args, **kwargs):
        cmd = [sys.executable, str(SCRIPT), "model", "--agents-dir", str(agents_dir), *args]
        return run(cmd, **kwargs)

    proc = model("list")
    assert "alpha: oldprov/old-model" in proc.stdout, proc.stdout
    assert "beta: (inherit)" in proc.stdout, proc.stdout
    proc = model("show", "alpha")
    assert "MODEL=oldprov/old-model" in proc.stdout, proc.stdout
    proc = model("set", "beta", "opencode/big-pickle#high")
    assert "MODEL=opencode/big-pickle#high" in proc.stdout, proc.stdout
    assert "model: opencode/big-pickle#high" in (agents_dir / "beta.md").read_text(
        encoding="utf-8"
    )
    assert list(agents_dir.glob("beta.md.bak-*")), "set must back up first"
    proc = model("set", "alpha", "newprov/new-model")
    assert "model: newprov/new-model" in (agents_dir / "alpha.md").read_text(
        encoding="utf-8"
    )
    proc = model("unset", "alpha")
    assert "MODEL=(inherit)" in proc.stdout, proc.stdout
    assert "model:" not in (agents_dir / "alpha.md").read_text(encoding="utf-8")
    proc = model("set", "beta", "noslash", check=False)
    assert proc.returncode != 0, proc.stdout
    proc = model("show", "ghost", check=False)
    assert proc.returncode != 0, proc.stdout

    # backup pruning: model set/unset keeps at most 5 newest backups per agent
    for idx in range(7):
        model("set", "beta", f"opencode/model-{idx}")
    assert len(list(agents_dir.glob("beta.md.bak-*"))) == 5

    print("ALL_TESTS_OK=True")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(BASE, ignore_errors=True)
