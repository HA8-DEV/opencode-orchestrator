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
  * Install also applies a marked safety permission baseline to the
    global config unless --no-safety-baseline: prompt before touching
    paths outside the project, deny credential directories, and prompt
    before destructive shell commands or edits to OpenCode's own
    config. Uninstall deliberately leaves the baseline in place.

Usage:
    python install.py [--config-dir PATH] [--dry-run] [--uninstall]
                      [--no-safety-baseline]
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
VERSION = "1.3.0"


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


SAFETY_MARKER = "orchestrator-safety-baseline"
SAFETY_RULES = [
    {"action": "external_directory", "resource": "*", "effect": "ask"},
    {"action": "read", "resource": "~/.ssh/*", "effect": "deny"},
    {"action": "edit", "resource": "~/.ssh/*", "effect": "deny"},
    {"action": "read", "resource": "~/.gnupg/*", "effect": "deny"},
    {"action": "edit", "resource": "~/.gnupg/*", "effect": "deny"},
    {"action": "read", "resource": "~/.aws/*", "effect": "deny"},
    {"action": "edit", "resource": "~/.aws/*", "effect": "deny"},
    {"action": "read", "resource": "~/.kube/*", "effect": "deny"},
    {"action": "edit", "resource": "~/.kube/*", "effect": "deny"},
    {"action": "read", "resource": "~/.config/gh/*", "effect": "deny"},
    {"action": "edit", "resource": "~/.config/gh/*", "effect": "deny"},
    {"action": "edit", "resource": "~/.config/opencode/*", "effect": "ask"},
    {"action": "shell", "resource": "git push*", "effect": "ask"},
    {"action": "shell", "resource": "git reset --hard*", "effect": "ask"},
    {"action": "shell", "resource": "rm *", "effect": "ask"},
    {"action": "shell", "resource": "Remove-Item*", "effect": "ask"},
    {"action": "shell", "resource": "del *", "effect": "ask"},
    {"action": "shell", "resource": "format *", "effect": "ask"},
    {"action": "shell", "resource": "shutdown*", "effect": "ask"},
    {"action": "shell", "resource": "reg *", "effect": "ask"},
    {"action": "shell", "resource": "icacls *", "effect": "ask"},
    {"action": "shell", "resource": "net user *", "effect": "ask"},
    {"action": "read", "resource": "~/.local/share/opencode/auth.json", "effect": "deny"},
    {"action": "edit", "resource": "~/.local/share/opencode/auth.json", "effect": "deny"},
    {"action": "edit", "resource": ".git/hooks/*", "effect": "ask"},
    {
        "action": "edit",
        "resource": "~/AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup/*",
        "effect": "ask",
    },
    {"action": "shell", "resource": "git clean*", "effect": "ask"},
    {"action": "shell", "resource": "git checkout --*", "effect": "ask"},
    {"action": "shell", "resource": "git restore*", "effect": "ask"},
    {"action": "shell", "resource": "git branch -D*", "effect": "ask"},
    {"action": "shell", "resource": "npm publish*", "effect": "ask"},
    {"action": "shell", "resource": "twine upload*", "effect": "ask"},
    {"action": "shell", "resource": "docker volume*", "effect": "ask"},
    {"action": "shell", "resource": "kubectl delete*", "effect": "ask"},
    {"action": "shell", "resource": "schtasks*", "effect": "ask"},
    {"action": "shell", "resource": "sc create*", "effect": "ask"},
    {"action": "shell", "resource": "New-Service*", "effect": "ask"},
    {"action": "shell", "resource": "Set-ExecutionPolicy*", "effect": "ask"},
    {"action": "shell", "resource": "-EncodedCommand*", "effect": "ask"},
    {"action": "shell", "resource": "Invoke-Expression*", "effect": "ask"},
    {"action": "shell", "resource": "iex *", "effect": "ask"},
    {"action": "shell", "resource": "certutil*", "effect": "ask"},
    {"action": "shell", "resource": "bitsadmin*", "effect": "ask"},
    {"action": "shell", "resource": "mshta*", "effect": "ask"},
    {"action": "shell", "resource": "wscript*", "effect": "ask"},
    {"action": "shell", "resource": "cscript*", "effect": "ask"},
    {"action": "shell", "resource": "rundll32*", "effect": "ask"},
    {"action": "shell", "resource": "regsvr32*", "effect": "ask"},
    {"action": "edit", "resource": "C:/Windows/System32/*", "effect": "deny"},
    {"action": "shell", "resource": "*System32*", "effect": "ask"},
    {"action": "shell", "resource": "*system32*", "effect": "ask"},
    {"action": "shell", "resource": "rd *", "effect": "ask"},
    {"action": "shell", "resource": "rmdir*", "effect": "ask"},
    {"action": "shell", "resource": "erase *", "effect": "ask"},
    {"action": "shell", "resource": "ri *", "effect": "ask"},
    {"action": "shell", "resource": "*Remove-Item*", "effect": "ask"},
    {"action": "shell", "resource": "*rmtree*", "effect": "ask"},
    {"action": "shell", "resource": "*IO.Directory*", "effect": "ask"},
    {"action": "shell", "resource": "* rd *", "effect": "ask"},
    {"action": "shell", "resource": "cmd /c del*", "effect": "ask"},
    {"action": "shell", "resource": "cmd /c rd*", "effect": "ask"},
    {"action": "shell", "resource": "cmd /c erase*", "effect": "ask"},
    {"action": "shell", "resource": "cmd /c rmdir*", "effect": "ask"},
]


def _jsonc_skip_string(text, start):
    """Index just past the closing quote of the string starting at start."""
    i = start + 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == '"':
            return i + 1
        i += 1
    return len(text)


def _jsonc_skip_trivia(text, i):
    while i < len(text):
        if text[i] in " \t\r\n":
            i += 1
        elif text.startswith("//", i):
            nl = text.find("\n", i)
            i = len(text) if nl == -1 else nl + 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = len(text) if end == -1 else end + 2
        else:
            break
    return i


def _matching_bracket(text, open_idx, open_ch="[", close_ch="]"):
    """Index of the close_ch matching the open_ch at open_idx, or -1."""
    depth = 0
    i = open_idx
    while i < len(text):
        ch = text[i]
        if ch == '"':
            i = _jsonc_skip_string(text, i)
            continue
        if text.startswith("//", i) or text.startswith("/*", i):
            i = _jsonc_skip_trivia(text, i)
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def find_permissions_array(text):
    """(open_idx, close_idx) of the top-level "permissions" array, or None."""
    depth = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if text.startswith("//", i) or text.startswith("/*", i):
            i = _jsonc_skip_trivia(text, i)
            continue
        if ch == '"':
            end_str = _jsonc_skip_string(text, i)
            token = text[i + 1 : end_str - 1] if end_str - i >= 2 else ""
            if token.replace("\\", "") == "permissions" and depth == 1:
                j = _jsonc_skip_trivia(text, end_str)
                if j < len(text) and text[j] == ":":
                    j = _jsonc_skip_trivia(text, j + 1)
                    if j < len(text) and text[j] == "[":
                        close = _matching_bracket(text, j)
                        return (j, close) if close != -1 else None
            i = end_str
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        i += 1
    return None


def _parse_jsonc(text):
    stripped_chars = []
    i = 0
    while i < len(text):
        if text[i] == '"':
            end_str = _jsonc_skip_string(text, i)
            stripped_chars.append(text[i:end_str])
            i = end_str
            continue
        if text.startswith("//", i) or text.startswith("/*", i):
            i = _jsonc_skip_trivia(text, i)
            continue
        stripped_chars.append(text[i])
        i += 1
    stripped = re.sub(r",(\s*[}\]])", r"\1", "".join(stripped_chars))
    return json.loads(stripped)


SAFETY_VERSION = 3
# A rule that only exists in v3+, so configs carrying the v1/v2 blocks
# get upgraded (appended) instead of being mistaken for fully applied.
SAFETY_SENTINEL = json.dumps(
    {"action": "shell", "resource": "*System32*", "effect": "ask"}
)


def safety_rules_text(indent, include_comment=True):
    lines = []
    if include_comment:
        lines.append(
            f"{indent}// >> {SAFETY_MARKER}-v{SAFETY_VERSION} (added by install.py; delete this block to opt out)"
        )
    rule_lines = [indent + json.dumps(rule) for rule in SAFETY_RULES]
    lines.append(",\n".join(rule_lines))
    return "\n".join(lines)


def ensure_safety_baseline(config_path, dry_run):
    if not config_path.exists():
        print(f"  skip (safety baseline: no config file yet): {config_path}")
        return
    text = config_path.read_text(encoding="utf-8")
    # Idempotency: the marker comment (JSONC only) or the sentinel rule.
    # Strict-JSON (.json) files get no comment line, so the parsed
    # result stays valid JSON there.
    if f"{SAFETY_MARKER}-v{SAFETY_VERSION}" in text or SAFETY_SENTINEL in text:
        print(f"  skip (safety baseline already applied): {config_path}")
        return
    include_comment = config_path.suffix.lower() == ".jsonc"
    found = find_permissions_array(text)
    if found is not None:
        open_idx, close_idx = found
        rules = safety_rules_text("  ", include_comment)
        if text[open_idx + 1 : close_idx].strip() == "":
            new_text = text[:close_idx] + "\n" + rules + "\n" + text[close_idx:]
        else:
            j = close_idx - 1
            while text[j] in " \t\r\n":
                j -= 1
            prefix = "" if text[j] == "," else ","
            new_text = text[:close_idx] + prefix + "\n" + rules + "\n" + text[close_idx:]
    else:
        brace = text.find("{")
        if brace == -1:
            print(f"  skip (safety baseline: no opening brace in {config_path})")
            return
        block = f'"permissions": [\n{safety_rules_text("    ", include_comment)}\n  ]'
        suffix = "" if text[brace + 1 :].lstrip().startswith("}") else ","
        new_text = text[: brace + 1] + f"\n  {block}{suffix}" + text[brace + 1 :]
    try:
        _parse_jsonc(new_text)
    except ValueError as exc:
        raise SystemExit(
            f"ERROR: refusing to modify {config_path}: result would not parse ({exc})"
        )
    if dry_run:
        print(f"  [dry-run] would apply safety baseline to {config_path}")
        return
    backup_file(config_path, dry_run=False)
    make_writable(config_path)
    config_path.write_text(new_text, encoding="utf-8")
    print(
        f"  safety baseline applied: {config_path} "
        "(ask outside project, deny credential dirs, ask destructive shell)"
    )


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


def _backup_sort_key(path):
    match = re.search(r"\.bak-(\d+)(?:-(\d+))?$", path.name)
    stamp_val = int(match.group(1)) if match else 0
    counter_val = int(match.group(2)) if match and match.group(2) else 0
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    return (mtime_ns, stamp_val, counter_val)


def prune_backups(config_dir, dry_run, keep=5):
    """Delete .bak-* backups beyond the newest `keep` per original file.

    Only touches this installer's own managed locations (agents/,
    commands/, scripts/ and the opencode.json(c) backups beside them).
    """
    targets = []
    for sub in ("agents", "commands", "scripts"):
        folder = config_dir / sub
        if folder.is_dir():
            targets += list(folder.glob("*.bak-*"))
    targets += list(config_dir.glob("opencode.json.bak-*"))
    targets += list(config_dir.glob("opencode.jsonc.bak-*"))
    groups = {}
    for path in targets:
        prefix = path.name.split(".bak-", 1)[0]
        groups.setdefault((path.parent, prefix), []).append(path)
    for group in groups.values():
        group.sort(key=_backup_sort_key, reverse=True)
        for path in group[keep:]:
            if dry_run:
                print(f"  [dry-run] would prune old backup: {path}")
            else:
                make_writable(path)
                path.unlink()
                print(f"  pruned old backup: {path}")


def install(config_dir, dry_run, apply_safety=True):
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
    prune_backups(config_dir, dry_run)
    write_manifest(config_dir, rel_paths, dry_run)
    set_default_agent(pick_config_file(config_dir), "orchestrator", dry_run)
    if apply_safety:
        ensure_safety_baseline(pick_config_file(config_dir), dry_run)
    else:
        print("  skip (safety baseline disabled via --no-safety-baseline)")
    print("Done. Restart OpenCode and start a new session (Orchestrator is the default agent).")


def _extract_array_elements(inner):
    """Split a JSONC array body into [(leading_trivia, elem_text)] pairs."""
    items = []
    i = 0
    n = len(inner)
    trivia_start = 0
    while i < n:
        i = _jsonc_skip_trivia(inner, i)
        if i >= n:
            break
        if inner[i] == ",":
            i += 1
            continue
        trivia = inner[trivia_start:i]
        if inner[i] == "{":
            end = _matching_bracket(inner, i, "{", "}")
            elem = inner[i : end + 1]
            i = end + 1
        elif inner[i] == "[":
            end = _matching_bracket(inner, i, "[", "]")
            elem = inner[i : end + 1]
            i = end + 1
        elif inner[i] == '"':
            end = _jsonc_skip_string(inner, i)
            elem = inner[i:end]
            i = end
        else:
            start = i
            while i < n and inner[i] not in ",]} \t\r\n":
                i += 1
            elem = inner[start:i]
        items.append((trivia, elem))
        i = _jsonc_skip_trivia(inner, i)
        if i < n and inner[i] == ",":
            i += 1
        trivia_start = i
    trailing = inner[trivia_start:]
    return items, trailing


def _strip_safety_marker_lines(text):
    lines = [line for line in text.splitlines(keepends=True) if SAFETY_MARKER not in line]
    return "".join(lines)


def remove_safety_baseline(config_path, dry_run):
    if not config_path.exists():
        return
    text = config_path.read_text(encoding="utf-8")
    found = find_permissions_array(text)
    if found is None:
        return
    open_idx, close_idx = found
    inner = text[open_idx + 1 : close_idx]
    items, trailing = _extract_array_elements(inner)
    kept = []
    removed_any = False
    for trivia, elem in items:
        clean_trivia = _strip_safety_marker_lines(trivia)
        if SAFETY_MARKER in trivia:
            removed_any = True
        is_safety = False
        if elem.startswith("{"):
            try:
                parsed = _parse_jsonc(elem)
                if isinstance(parsed, dict) and parsed in SAFETY_RULES:
                    is_safety = True
            except ValueError:
                pass
        if is_safety:
            removed_any = True
            continue
        kept.append((clean_trivia, elem))
    clean_trailing = _strip_safety_marker_lines(trailing)
    if not removed_any:
        return
    if not kept:
        new_inner = "\n  " if "\n" in inner else ""
    else:
        parts = []
        for idx, (trivia, elem) in enumerate(kept):
            t = trivia.lstrip(",")
            if idx == 0:
                if not t.strip():
                    t = "\n    " if "\n" in inner else ""
                parts.append(t + elem)
            else:
                if not t.strip():
                    t = "\n    " if "\n" in inner else " "
                parts.append("," + t + elem)
        new_inner = "".join(parts) + (clean_trailing if clean_trailing.strip() else ("\n  " if "\n" in inner else ""))
    new_text = text[: open_idx + 1] + new_inner + text[close_idx:]
    try:
        _parse_jsonc(new_text)
    except ValueError as exc:
        raise SystemExit(
            f"ERROR: refusing to modify {config_path}: result would not parse ({exc})"
        )
    if dry_run:
        print(f"  [dry-run] would remove safety baseline from {config_path}")
        return
    backup_file(config_path, dry_run=False)
    make_writable(config_path)
    config_path.write_text(new_text, encoding="utf-8")
    print(f"  removed safety baseline: {config_path}")


def uninstall(config_dir, dry_run, purge=False):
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
        if purge:
            remove_safety_baseline(config_path, dry_run)
    if purge:
        prune_backups(config_dir, dry_run, keep=0)
        kdir = config_dir / "orchestrator-knowledge"
        if kdir.is_dir():
            if dry_run:
                print(f"  [dry-run] would remove knowledge dir: {kdir}")
            else:
                shutil.rmtree(kdir)
                print(f"  removed knowledge dir: {kdir}")
    print(
        "Done. Restart OpenCode."
        + (
            " Purged safety baseline, backups, and shared knowledge dir."
            if purge
            else " Locally modified files were preserved as .bak-* backups; "
            "your project .orchestrator/ data was not touched. "
            "Use --purge to also remove the safety baseline, backups, and shared knowledge."
        )
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-dir", type=Path, default=None,
                        help="OpenCode config dir (default: ~/.config/opencode)")
    parser.add_argument("--dry-run", action="store_true", help="print actions without writing")
    parser.add_argument("--uninstall", action="store_true", help="remove installed files")
    parser.add_argument(
        "--purge",
        action="store_true",
        help="with --uninstall, also remove safety baseline, .bak-* backups, and knowledge dir",
    )
    parser.add_argument("--no-safety-baseline", action="store_true",
                        help="do not add the ask-before-dangerous permission baseline")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    args = parser.parse_args(argv)

    config_dir = (args.config_dir or default_config_dir()).expanduser().resolve()
    if args.uninstall:
        uninstall(config_dir, args.dry_run, purge=args.purge)
    else:
        install(config_dir, args.dry_run, apply_safety=not args.no_safety_baseline)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
