import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "install.py"
SHIPPED = sorted(p.name for p in (ROOT / "agents").glob("*.md"))


def run_install(config_dir, *extra):
    proc = subprocess.run(
        [sys.executable, str(INSTALLER), "--config-dir", str(config_dir), *extra],
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


def main():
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
        assert (config / "scripts" / "orchestrator.py").is_file()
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

        run_install(config, "--uninstall", "--dry-run")
        assert target.exists(), "dry-run uninstall must not delete"

        run_install(config, "--uninstall")
        assert not target.exists()
        assert not (config / "scripts" / "orchestrator.py").exists()
        assert keep.is_file()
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

    print("ALL_TESTS_OK=True")


if __name__ == "__main__":
    main()
