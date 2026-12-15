#!/usr/bin/env python3
"""Install opencode-orchestrator into your OpenCode configuration.

Copies agents/*.md to <config>/agents/, commands/*.md to
<config>/commands/ and scripts/orchestrator.py to <config>/scripts/,
then sets "default_agent": "orchestrator" in your
opencode.json(c). Existing files are backed up before being overwritten.

Update behaviour:
  * A manifest (<config>/.opencode-orchestrator-manifest.json) records the
    files this installer placed, so updating prunes agents that older
    versions shipped but newer ones no longer do (backed up first).
    Your own agent files are never touched.
  * Uninstall removes identical-to-shipped files outright, but locally
    modified files are preserved as .bak-* backups instead of deleted.

Usage:
    python install.py [--config-dir PATH] [--dry-run] [--uninstall]
"""

import argparse
import json
import os
import re
import shutil
import stat
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_PATTERN = re.compile(r'("default_agent"\s*:\s*")([^"]*)(")')
MANIFEST_NAME = ".opencode-orchestrator-manifest.json"
VERSION = "1.1.0"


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


def make_writable(path):
    try:
        os.chmod(path, stat.S_IRWXU)
    except OSError:
        pass


def backup_file(path, dry_run):
    backup = path.with_name(f"{path.name}.bak-{stamp()}")
    counter = 1
    while backup.exists():
        backup = path.with_name(f"{path.name}.bak-{stamp()}-{counter}")
        counter += 1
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
    make_writable(dst)
    shutil.copy2(src, dst)
    print(f"  {verb}: {dst}")


def retire_file(dst, src, dry_run):
    """Remove an installed file without destroying local edits.

    Files identical to the shipped source are simply removed. Modified
    files (or files whose shipped source no longer exists) are backed
    up first, so updates/uninstalls never silently lose local changes.
    """
    if not dst.exists():
        return
    identical = src is not None and dst.read_bytes() == src.read_bytes()
    if dry_run:
        verb = "would remove" if identical else "would back up and remove"
        print(f"  [dry-run] {verb}: {dst}")
        return
    if not identical:
        backup_file(dst, dry_run=False)
    make_writable(dst)
    dst.unlink()
    print(f"  {'removed' if identical else 'removed (backup kept)'}: {dst}")


def pick_config_file(config_dir):
    jsonc = config_dir / "opencode.jsonc"
    js = config_dir / "opencode.json"
    if jsonc.exists():
        return jsonc
    if js.exists():
        return js
    return jsonc


def set_default_agent(config_path, value, dry_run):
    minimal = '{\n  "default_agent": "%s"\n}\n' % value
    if not config_path.exists():
        if dry_run:
            print(f'  [dry-run] would create {config_path} with default_agent={value}')
            return
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(minimal, encoding="utf-8")
        print(f"  created: {config_path} (default_agent={value})")
        return

    text = config_path.read_text(encoding="utf-8")
    if DEFAULT_PATTERN.search(text):
        # Replace every occurrence: JSONC allows duplicate keys and
        # parsers honour the last one, so fixing only the first could
        # leave the effective value unchanged.
        new_text = DEFAULT_PATTERN.sub(rf"\g<1>{value}\g<3>", text)
    else:
        brace = text.find("{")
        if brace == -1:
            # Empty or comment-only file: start fresh instead of
            # aborting the install halfway through.
            if dry_run:
                print(f'  [dry-run] would rewrite {config_path} with default_agent={value}')
                return
            if text.strip():
                backup_file(config_path, dry_run=False)
            make_writable(config_path)
            config_path.write_text(minimal, encoding="utf-8")
            print(f"  rewrote: {config_path} (default_agent={value})")
            return
        rest = text[brace + 1:].lstrip()
        if rest.startswith("}"):
            # Empty object: insert without a trailing comma so strict
            # JSON (.json, not .jsonc) stays valid.
            new_text = (
                text[: brace + 1]
                + f'\n  "default_agent": "{value}"\n'
                + text[brace + 1:]
            )
        else:
            new_text = text[: brace + 1] + f'\n  "default_agent": "{value}",' + text[brace + 1:]

    if new_text == text:
        print(f"  skip (default_agent already {value}): {config_path}")
        return
    backup_file(config_path, dry_run)
    if dry_run:
        print(f"  [dry-run] would set default_agent={value} in {config_path}")
        return
    make_writable(config_path)
    config_path.write_text(new_text, encoding="utf-8")
    print(f"  set default_agent={value}: {config_path}")


def shipped_agents():
    return sorted((ROOT / "agents").glob("*.md"))


def shipped_commands():
    commands_dir = ROOT / "commands"
    return sorted(commands_dir.glob("*.md")) if commands_dir.is_dir() else []


def shipped_files():
    """Relative paths (POSIX-style) of every file this installer ships."""
    rel_paths = [f"agents/{src.name}" for src in shipped_agents()]
    rel_paths.extend(f"commands/{src.name}" for src in shipped_commands())
    rel_paths.append("scripts/orchestrator.py")
    return rel_paths


def manifest_path(config_dir):
    return config_dir / MANIFEST_NAME


def read_manifest(config_dir):
    path = manifest_path(config_dir)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, list):
        return []
    return [entry for entry in files if isinstance(entry, str)]


def write_manifest(config_dir, rel_paths, dry_run):
    path = manifest_path(config_dir)
    payload = {"version": 1, "orchestrator_version": VERSION, "files": sorted(rel_paths)}
    content = json.dumps(payload, indent=2) + "\n"
    if dry_run:
        print(f"  [dry-run] would write manifest: {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    print(f"  manifest: {path}")


def install(config_dir, dry_run):
    print(f"Installing into: {config_dir}")
    for src in shipped_agents():
        copy_file(src, config_dir / "agents" / src.name, dry_run)
    for src in shipped_commands():
        copy_file(src, config_dir / "commands" / src.name, dry_run)
    copy_file(
        ROOT / "scripts" / "orchestrator.py",
        config_dir / "scripts" / "orchestrator.py",
        dry_run,
    )
    rel_paths = shipped_files()
    # Prune files a previous version shipped but this one no longer
    # does (e.g. renamed agents) so stale copies cannot shadow current
    # ones. Provenance comes from the old manifest; user-owned files
    # are not listed there and are left alone.
    for rel in read_manifest(config_dir):
        if rel not in rel_paths:
            retire_file(config_dir / rel, None, dry_run)
    write_manifest(config_dir, rel_paths, dry_run)
    set_default_agent(pick_config_file(config_dir), "orchestrator", dry_run)
    print("Done. Restart OpenCode and start a new session (Orchestrator is the default agent).")


def uninstall(config_dir, dry_run):
    print(f"Uninstalling from: {config_dir}")
    shipped = {rel: ROOT / rel for rel in shipped_files()}
    installed = read_manifest(config_dir) or sorted(shipped)
    for rel in installed:
        retire_file(config_dir / rel, shipped.get(rel), dry_run)
    mpath = manifest_path(config_dir)
    if mpath.exists():
        if dry_run:
            print(f"  [dry-run] would remove: {mpath}")
        else:
            make_writable(mpath)
            mpath.unlink()
            print(f"  removed: {mpath}")
    config_path = pick_config_file(config_dir)
    if config_path.exists():
        text = config_path.read_text(encoding="utf-8")
        match = DEFAULT_PATTERN.search(text)
        if match and match.group(2) == "orchestrator":
            set_default_agent(config_path, "build", dry_run)
    print(
        "Done. Restart OpenCode. Locally modified files were preserved as "
        ".bak-* backups; your project .orchestrator/ data was not touched."
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-dir", type=Path, default=None,
                        help="OpenCode config dir (default: ~/.config/opencode)")
    parser.add_argument("--dry-run", action="store_true", help="print actions without writing")
    parser.add_argument("--uninstall", action="store_true", help="remove installed files")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    args = parser.parse_args(argv)

    config_dir = (args.config_dir or default_config_dir()).expanduser().resolve()
    if args.uninstall:
        uninstall(config_dir, args.dry_run)
    else:
        install(config_dir, args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
