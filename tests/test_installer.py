import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "install.py"
SHIPPED = sorted(p.name for p in (ROOT / "agents").glob("*.md"))
COMMANDS = sorted(p.name for p in (ROOT / "commands").glob("*.md"))


def run_install(config_dir, *extra):
    proc = subprocess.run(
        [sys.executable, str(INSTALLER), "--config-dir", str(config_dir), *extra],
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


def main():
    proc = subprocess.run(
        [sys.executable, str(INSTALLER), "--version"], text=True, capture_output=True
    )
    assert proc.returncode == 0 and "1.4.0" in proc.stdout, proc.stdout + proc.stderr

    with tempfile.TemporaryDirectory(prefix="orchestrator-install-test-") as tmp:
        config = pathlib.Path(tmp) / "opencode"
        config.mkdir(parents=True)
        (config / "opencode.jsonc").write_text(
            '{\n  // my comment\n  "model": "some/provider",\n}\n',
            encoding="utf-8",
        )

        # dry-run writes nothing
        out = run_install(config, "--dry-run")
        assert "dry-run" in out
        assert not (config / "agents" / "orchestrator.md").exists()

        # real install
        run_install(config)
        for name in SHIPPED:
            assert (config / "agents" / name).is_file(), name
        for name in COMMANDS:
            assert (config / "commands" / name).is_file(), name
        edit_agent = (config / "commands" / "edit-agent.md").read_text(encoding="utf-8")
        assert "agent: orchestrator" in edit_agent and "$ARGUMENTS" in edit_agent
        assert (config / "scripts" / "orchestrator.py").is_file()
        manifest = json.loads(
            (config / ".opencode-orchestrator-manifest.json").read_text(encoding="utf-8")
        )
        assert all(f"commands/{name}" in manifest["files"] for name in COMMANDS)
        assert manifest["orchestrator_version"] == "1.4.0"
        text = (config / "opencode.jsonc").read_text(encoding="utf-8")
        assert '"default_agent": "orchestrator"' in text
        assert "// my comment" in text and '"some/provider"' in text

        # reinstall over a locally modified file creates a backup
        target = config / "agents" / "orchestrator.md"
        target.write_text(target.read_text(encoding="utf-8") + "\nLOCAL EDIT\n", encoding="utf-8")
        run_install(config)
        backups = list((config / "agents").glob("orchestrator.md.bak-*"))
        assert backups, "expected a backup of the modified file"
        assert "LOCAL EDIT" not in target.read_text(encoding="utf-8")

        # a user-owned extra agent survives uninstall
        keep = config / "agents" / "my-own-agent.md"
        keep.write_text("keep me\n", encoding="utf-8")
        keep_cmd = config / "commands" / "my-own-command.md"
        keep_cmd.write_text("keep me too\n", encoding="utf-8")

        run_install(config, "--uninstall", "--dry-run")
        assert target.exists(), "dry-run uninstall must not delete"

        run_install(config, "--uninstall")
        assert not target.exists()
        assert not (config / "scripts" / "orchestrator.py").exists()
        assert not (config / "commands" / COMMANDS[0]).exists()
        assert keep.is_file()
        assert keep_cmd.is_file()
        text = (config / "opencode.jsonc").read_text(encoding="utf-8")
        assert '"default_agent": "build"' in text, text

    # existing opencode.json (not jsonc) with a default_agent gets replaced
    with tempfile.TemporaryDirectory(prefix="orchestrator-install-test2-") as tmp:
        config = pathlib.Path(tmp) / "opencode"
        config.mkdir(parents=True)
        (config / "opencode.json").write_text(
            '{\n  "default_agent": "build",\n  "theme": "tokyo-night"\n}\n',
            encoding="utf-8",
        )
        run_install(config)
        text = (config / "opencode.json").read_text(encoding="utf-8")
        assert '"default_agent": "orchestrator"' in text
        assert '"tokyo-night"' in text

    # empty config file must not abort the install halfway through
    with tempfile.TemporaryDirectory(prefix="orchestrator-install-test3-") as tmp:
        config = pathlib.Path(tmp) / "opencode"
        config.mkdir(parents=True)
        (config / "opencode.jsonc").write_text("", encoding="utf-8")
        run_install(config)
        text = (config / "opencode.jsonc").read_text(encoding="utf-8")
        assert '"default_agent": "orchestrator"' in text

    # inserting into an empty-object strict-JSON config keeps it valid JSON
    with tempfile.TemporaryDirectory(prefix="orchestrator-install-test4-") as tmp:
        config = pathlib.Path(tmp) / "opencode"
        config.mkdir(parents=True)
        (config / "opencode.json").write_text("{}", encoding="utf-8")
        run_install(config)
        data = json.loads((config / "opencode.json").read_text(encoding="utf-8"))
        assert data["default_agent"] == "orchestrator"

    # duplicate default_agent keys are all updated (parsers honour the last)
    with tempfile.TemporaryDirectory(prefix="orchestrator-install-test5-") as tmp:
        config = pathlib.Path(tmp) / "opencode"
        config.mkdir(parents=True)
        (config / "opencode.jsonc").write_text(
            '{"default_agent": "build", "default_agent"  :\t"build"}\n',
            encoding="utf-8",
        )
        run_install(config)
        text = (config / "opencode.jsonc").read_text(encoding="utf-8")
        assert text.count('"orchestrator"') == 2, text
        assert '"build"' not in text, text

    # uninstall preserves locally modified files as backups, removes the
    # rest, and resets default_agent even with whitespace-variant spacing
    with tempfile.TemporaryDirectory(prefix="orchestrator-install-test6-") as tmp:
        config = pathlib.Path(tmp) / "opencode"
        config.mkdir(parents=True)
        run_install(config)
        planner = config / "agents" / "planner.md"
        planner.write_text(planner.read_text(encoding="utf-8") + "\nLOCAL EDIT\n", encoding="utf-8")
        cfg = config / "opencode.jsonc"
        cfg.write_text(
            cfg.read_text(encoding="utf-8").replace(
                '"default_agent": "orchestrator"', '"default_agent"  :  "orchestrator"'
            ),
            encoding="utf-8",
        )
        run_install(config, "--uninstall")
        assert not planner.exists()
        backups = list((config / "agents").glob("planner.md.bak-*"))
        assert backups and "LOCAL EDIT" in backups[0].read_text(encoding="utf-8")
        assert not (config / "agents" / "orchestrator.md").exists()
        assert not (config / ".opencode-orchestrator-manifest.json").exists()
        assert '"build"' in cfg.read_text(encoding="utf-8")

    # updating prunes agents shipped by older versions (backed up first),
    # while user-owned agents absent from the manifest survive untouched
    with tempfile.TemporaryDirectory(prefix="orchestrator-install-test7-") as tmp:
        config = pathlib.Path(tmp) / "opencode"
        config.mkdir(parents=True)
        run_install(config)
        manifest = config / ".opencode-orchestrator-manifest.json"
        assert manifest.is_file(), "install must write a manifest"
        stale = config / "agents" / "removed-agent.md"
        stale.write_text("stale\n", encoding="utf-8")
        mine = config / "agents" / "my-own-agent.md"
        mine.write_text("mine\n", encoding="utf-8")
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["files"].append("agents/removed-agent.md")
        manifest.write_text(json.dumps(data), encoding="utf-8")

        run_install(config, "--dry-run")
        assert stale.is_file(), "dry-run update must not prune"

        run_install(config)
        assert not stale.exists(), "stale shipped agent must be pruned"
        assert list((config / "agents").glob("removed-agent.md.bak-*"))
        assert mine.is_file()
        data = json.loads(manifest.read_text(encoding="utf-8"))
        assert "agents/removed-agent.md" not in data["files"]

    # safety baseline: applied on install, idempotent, preserves existing rules
    with tempfile.TemporaryDirectory(prefix="orchestrator-install-test8-") as tmp:
        config = pathlib.Path(tmp) / "opencode"
        config.mkdir(parents=True)
        cfg = config / "opencode.jsonc"
        cfg.write_text(
            '{\n  "permissions": [\n'
            '    { "action": "read", "resource": "src/**", "effect": "allow" }\n'
            "  ]\n}\n",
            encoding="utf-8",
        )
        run_install(config, "--dry-run")
        assert "orchestrator-safety-baseline" not in cfg.read_text(encoding="utf-8")
        run_install(config)
        text = cfg.read_text(encoding="utf-8")
        assert text.count("orchestrator-safety-baseline") == 1
        assert '"external_directory"' in text and '"ask"' in text
        assert '"~/.ssh/*"' in text and '"deny"' in text
        assert '"src/**"' in text, "pre-existing rule must be preserved"
        run_install(config)
        assert cfg.read_text(encoding="utf-8").count("orchestrator-safety-baseline") == 1

        # no permissions key at all (plain .json): baseline creates the array
        (config / "opencode.json").write_text('{"theme": "x"}\n', encoding="utf-8")
        (config / "opencode.jsonc").unlink()
        run_install(config)
        text = (config / "opencode.json").read_text(encoding="utf-8")
        assert '"external_directory"' in text
        assert '"default_agent": "orchestrator"' in text
        # strict JSON: no comment lines may be introduced into .json files
        assert "orchestrator-safety-baseline" not in text
        assert json.loads(text)["permissions"]

        # opt-out flag leaves the config untouched
        (config / "opencode.json").write_text('{"theme": "x"}\n', encoding="utf-8")
        run_install(config, "--no-safety-baseline")
        assert '"external_directory"' not in (
            config / "opencode.json"
        ).read_text(encoding="utf-8")

    # baseline upgrade: a config carrying only the v1 block gets the current version appended
    with tempfile.TemporaryDirectory(prefix="orchestrator-install-test9-") as tmp:
        config = pathlib.Path(tmp) / "opencode"
        config.mkdir(parents=True)
        cfg = config / "opencode.jsonc"
        cfg.write_text(
            '{\n  "permissions": [\n'
            '    // >> orchestrator-safety-baseline (added by install.py; delete this block to opt out)\n'
            '    {"action": "external_directory", "resource": "*", "effect": "ask"}\n'
            "  ]\n}\n",
            encoding="utf-8",
        )
        run_install(config)
        text = cfg.read_text(encoding="utf-8")
        assert "orchestrator-safety-baseline-v3" in text
        assert '"~/.local/share/opencode/auth.json"' in text
        assert '"*System32*"' in text

    # backup pruning keeps the newest 5 per original file
    with tempfile.TemporaryDirectory(prefix="orchestrator-install-test10-") as tmp:
        config = pathlib.Path(tmp) / "opencode"
        agents_dir = config / "agents"
        agents_dir.mkdir(parents=True)
        for idx in range(7):
            victim = agents_dir / f"planner.md.bak-2026120100000{idx}"
            victim.write_text(f"backup {idx}\n", encoding="utf-8")
            when = 1733000000 + idx * 100
            os.utime(victim, (when, when))
        run_install(config, "--dry-run")
        assert len(list(agents_dir.glob("planner.md.bak-*"))) == 7
        run_install(config)
        remaining = sorted(p.name for p in agents_dir.glob("planner.md.bak-*"))
        assert remaining == [
            f"planner.md.bak-2026120100000{idx}" for idx in (2, 3, 4, 5, 6)
        ], remaining

    # standalone uninstall.py: safe default + --purge removes baseline, backups, knowledge
    uninstall_script = ROOT / "uninstall.py"
    with tempfile.TemporaryDirectory(prefix="orchestrator-uninstall-test-") as tmp:
        config = pathlib.Path(tmp) / "opencode"
        config.mkdir(parents=True)
        cfg = config / "opencode.jsonc"
        cfg.write_text(
            '{\n  "permissions": [\n'
            '    { "action": "read", "resource": "src/**", "effect": "allow" }\n'
            "  ]\n}\n",
            encoding="utf-8",
        )
        run_install(config)
        (config / "agents" / "my-custom.md").write_text("custom\n", encoding="utf-8")
        (config / "orchestrator-knowledge").mkdir()
        (config / "orchestrator-knowledge" / "note.md").write_text("# Note\n", encoding="utf-8")
        (config / "agents" / "planner.md.bak-20261201000001").write_text("bak\n", encoding="utf-8")

        proc = subprocess.run(
            [sys.executable, str(uninstall_script), "--config-dir", str(config), "--purge"],
            text=True,
            capture_output=True,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert not (config / "agents" / "orchestrator.md").exists()
        assert (config / "agents" / "my-custom.md").is_file()
        assert not (config / "orchestrator-knowledge").exists()
        assert not list((config / "agents").glob("*.bak-*"))
        purged_text = cfg.read_text(encoding="utf-8")
        assert '"default_agent": "build"' in purged_text
        assert "orchestrator-safety-baseline" not in purged_text
        assert '"src/**"' in purged_text

    print("ALL_TESTS_OK=True")


if __name__ == "__main__":
    main()
