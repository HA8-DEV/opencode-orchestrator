import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
AGENTS_DIR = ROOT / "agents"
COMMANDS_DIR = ROOT / "commands"
CHECK_MODELS = ROOT / "scripts" / "check_pinned_models.py"


def parse_frontmatter(path):
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM found in {path}"
    text = raw.decode("utf-8")
    lines = text.splitlines()
    assert lines and lines[0].strip() == "---", f"Missing frontmatter start in {path}"
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    assert end_idx is not None, f"Unterminated frontmatter in {path}"
    return "\n".join(lines[1:end_idx])


def main():
    agent_files = sorted(AGENTS_DIR.glob("*.md"))
    assert agent_files, "No agent files found"
    agent_names = {p.stem for p in agent_files}

    for path in agent_files:
        fm = parse_frontmatter(path)
        assert re.search(r"^description:\s*\S+", fm, re.M), f"Missing description in {path}"
        mode_match = re.search(r"^mode:\s*(\S+)", fm, re.M)
        assert mode_match and mode_match.group(1) in ("primary", "subagent"), (
            f"Invalid mode in {path}"
        )

    command_files = sorted(COMMANDS_DIR.glob("*.md"))
    assert command_files, "No command files found"
    for path in command_files:
        fm = parse_frontmatter(path)
        assert re.search(r"^description:\s*\S+", fm, re.M), f"Missing description in {path}"
        assert re.search(r"^agent:\s*\S+", fm, re.M), f"Missing agent in {path}"

    # Every subagent listed in orchestrator.md §4 routing must exist
    orch_text = (AGENTS_DIR / "orchestrator.md").read_text(encoding="utf-8")
    sec4 = orch_text.split("## 4. Routing", 1)[1].split("## 5.", 1)[0]
    for line in sec4.splitlines():
        if line.startswith("- "):
            for ref in re.findall(r"`([a-z0-9-]+)`", line):
                assert ref in agent_names, f"Routing target {ref!r} missing in agents/"

    # Regression: check_pinned_models.py handles BOM-prefixed files defensively
    with tempfile.TemporaryDirectory(prefix="orchestrator-bom-test-") as tmp:
        base = pathlib.Path(tmp)
        adir = base / "agents"
        adir.mkdir()
        (adir / "bom.md").write_bytes(
            b"\xef\xbb\xbf---\ndescription: x\nmode: subagent\nmodel: opencode/big-pickle\n---\n"
        )
        cat = base / "cat.json"
        cat.write_text('{"opencode": {"models": {"big-pickle": {}}}}', encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(CHECK_MODELS), "--agents-dir", str(adir), "--catalog-file", str(cat)],
            text=True,
            capture_output=True,
        )
        assert proc.returncode == 0 and "big-pickle" in proc.stdout, proc.stdout + proc.stderr

    print("ALL_TESTS_OK=True")


if __name__ == "__main__":
    main()
