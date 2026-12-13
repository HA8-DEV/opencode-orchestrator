#!/usr/bin/env python3
"""Install opencode-orchestrator into your OpenCode configuration.

Copies agents/*.md to <config>/agents/ and scripts/orchestrator.py to
<config>/scripts/, then sets "default_agent": "orchestrator" in your
opencode.json(c). Existing files are backed up before being overwritten.

Usage:
    python install.py [--config-dir PATH] [--dry-run] [--uninstall]
"""

import argparse
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_PATTERN = re.compile(r'("default_agent"\s*:\s*")[^"]*(")')


def default_config_dir():
    env = os.environ.get("OPENCODE_CONFIG_DIR")
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg).expanduser() / "opencode"
    return Path.home() / ".config" / "opencode"


def stamp():
    return datetime.now().strftime("%Y%m%d%H%M%S")


def backup_file(path, dry_run):
    backup = path.with_name(f"{path.name}.bak-{stamp()}")
    if dry_run:
        print(f"  [dry-run] would back up {path} -> {backup}")
    else:
        shutil.copy2(path, backup)
        print(f"  backup: {backup}")
    return backup


def copy_file(src, dst, dry_run):
    if dst.exists() and dst.read_bytes() == src.read_bytes():
        print(f"  skip (identical): {dst}")
        return
    verb = "update" if dst.exists() else "copy"
    if dst.exists():
        backup_file(dst, dry_run)
    if dry_run:
        print(f"  [dry-run] would {verb}: {src} -> {dst}")
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    print(f"  {verb}: {dst}")


def remove_file(path, dry_run):
    if not path.exists():
        return
    if dry_run:
        print(f"  [dry-run] would remove: {path}")
        return
    path.unlink()
    print(f"  removed: {path}")


def pick_config_file(config_dir):
    jsonc = config_dir / "opencode.jsonc"
    js = config_dir / "opencode.json"
    if jsonc.exists():
        return jsonc
    if js.exists():
        return js
    return jsonc


def set_default_agent(config_path, value, dry_run):
    if not config_path.exists():
        content = '{\n  "default_agent": "%s"\n}\n' % value
        if dry_run:
            print(f'  [dry-run] would create {config_path} with default_agent={value}')
            return
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(content, encoding="utf-8")
        print(f"  created: {config_path} (default_agent={value})")
        return

    text = config_path.read_text(encoding="utf-8")
    if DEFAULT_PATTERN.search(text):
        new_text = DEFAULT_PATTERN.sub(rf"\g<1>{value}\g<2>", text, count=1)
    else:
        brace = text.find("{")
        if brace == -1:
            raise SystemExit(f"ERROR: no opening brace found in {config_path}")
        new_text = text[: brace + 1] + f'\n  "default_agent": "{value}",' + text[brace + 1 :]

    if new_text == text:
        print(f"  skip (default_agent already {value}): {config_path}")
        return
    backup_file(config_path, dry_run)
    if dry_run:
        print(f"  [dry-run] would set default_agent={value} in {config_path}")
        return
    config_path.write_text(new_text, encoding="utf-8")
    print(f"  set default_agent={value}: {config_path}")


def shipped_agents():
    return sorted((ROOT / "agents").glob("*.md"))


def install(config_dir, dry_run):
    print(f"Installing into: {config_dir}")
    for src in shipped_agents():
        copy_file(src, config_dir / "agents" / src.name, dry_run)
    copy_file(
        ROOT / "scripts" / "orchestrator.py",
        config_dir / "scripts" / "orchestrator.py",
        dry_run,
    )
    set_default_agent(pick_config_file(config_dir), "orchestrator", dry_run)
    print("Done. Restart OpenCode and start a new session (Orchestrator is the default agent).")


def uninstall(config_dir, dry_run):
    print(f"Uninstalling from: {config_dir}")
    for src in shipped_agents():
        remove_file(config_dir / "agents" / src.name, dry_run)
    remove_file(config_dir / "scripts" / "orchestrator.py", dry_run)
    config_path = pick_config_file(config_dir)
    if config_path.exists():
        text = config_path.read_text(encoding="utf-8")
        if '"default_agent": "orchestrator"' in text or '"default_agent":"orchestrator"' in text:
            set_default_agent(config_path, "build", dry_run)
    print("Done. Restart OpenCode. Your project .orchestrator/ data was not touched.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-dir", type=Path, default=None,
                        help="OpenCode config dir (default: ~/.config/opencode)")
    parser.add_argument("--dry-run", action="store_true", help="print actions without writing")
    parser.add_argument("--uninstall", action="store_true", help="remove installed files")
    args = parser.parse_args(argv)

    config_dir = (args.config_dir or default_config_dir()).expanduser().resolve()
    if args.uninstall:
        uninstall(config_dir, args.dry_run)
    else:
        install(config_dir, args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
