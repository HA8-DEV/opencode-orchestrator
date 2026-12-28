#!/usr/bin/env python3
"""Uninstall opencode-orchestrator from your OpenCode configuration.

Usage:
    python uninstall.py [--config-dir PATH] [--dry-run] [--purge]
"""

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from install import VERSION, default_config_dir, uninstall  # noqa: E402


def _stop_local_dashboard(dry_run):
    dash = Path.cwd() / ".orchestrator" / ".dashboard.json"
    if not dash.is_file():
        return
    if dry_run:
        print(f"  [dry-run] would stop running dashboard tracked at {dash}")
        return
    script = ROOT / "scripts" / "orchestrator.py"
    if script.is_file():
        subprocess.run(
            [sys.executable, str(script), "serve", "--repo", ".", "--stop"],
            check=False,
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=None,
        help="OpenCode config dir (default: ~/.config/opencode)",
    )
    parser.add_argument("--dry-run", action="store_true", help="print actions without writing")
    parser.add_argument(
        "--purge",
        action="store_true",
        help="also remove the safety baseline block, .bak-* backups, and shared knowledge dir",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    args = parser.parse_args(argv)

    _stop_local_dashboard(args.dry_run)
    config_dir = (args.config_dir or default_config_dir()).expanduser().resolve()
    uninstall(config_dir, dry_run=args.dry_run, purge=args.purge)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
