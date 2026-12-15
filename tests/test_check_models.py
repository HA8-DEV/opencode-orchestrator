import json
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_pinned_models.py"


def run_check(agents_dir, catalog_file):
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--agents-dir",
            str(agents_dir),
            "--catalog-file",
            str(catalog_file),
        ],
        text=True,
        capture_output=True,
    )


def main():
    with tempfile.TemporaryDirectory(prefix="orchestrator-modelcheck-test-") as tmp:
        base = pathlib.Path(tmp)
        agents = base / "agents"
        agents.mkdir()
        (agents / "pinned.md").write_text(
            "---\ndescription: x\nmode: subagent\nmodel: opencode/big-pickle\n---\nbody\n",
            encoding="utf-8",
        )
        (agents / "variant.md").write_text(
            "---\ndescription: y\nmode: subagent\nmodel: someprov/some-model#high\n---\nbody\n",
            encoding="utf-8",
        )
        (agents / "unpinned.md").write_text(
            "---\ndescription: z\nmode: subagent\n---\nbody\n",
            encoding="utf-8",
        )
        catalog = base / "catalog.json"
        catalog.write_text(
            json.dumps(
                {
                    "opencode": {"models": {"big-pickle": {}, "deepseek-v4.1-flash-free": {}}},
                    "someprov": {"models": {"some-model": {}}},
                }
            ),
            encoding="utf-8",
        )

        # all pins present (variant suffix stripped) -> exit 0
        proc = run_check(agents, catalog)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "big-pickle" in proc.stdout and "some-model" in proc.stdout
        assert "unpinned" not in proc.stdout

        # a pinned model that no longer exists -> exit 1 naming the pin
        catalog.write_text(
            json.dumps({"opencode": {"models": {"deepseek-v4.1-flash-free": {}}}}),
            encoding="utf-8",
        )
        proc = run_check(agents, catalog)
        assert proc.returncode == 1, proc.stdout + proc.stderr
        assert "MISSING pinned.md: opencode/big-pickle" in proc.stdout
        assert "someprov/some-model" in proc.stdout

        # unreadable catalog -> exit 2, distinct from "model missing"
        proc = run_check(agents, base / "does-not-exist.json")
        assert proc.returncode == 2, proc.stdout + proc.stderr

    print("ALL_TESTS_OK=True")


if __name__ == "__main__":
    main()
