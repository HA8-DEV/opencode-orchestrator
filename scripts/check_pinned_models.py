#!/usr/bin/env python3
"""Verify that models pinned in agent frontmatter still exist upstream.

Reads `model: provider/model[#variant]` lines from agents/*.md and checks
each one against the models.dev catalog (the same catalog OpenCode uses).
This matters because OpenCode has no agent-level model fallback chain in
2.5.1: if a pinned subagent model is removed upstream, spawning that
subagent fails with "Model unavailable" (the primary agent, which
inherits the session model, keeps running).

Exit codes: 0 = all pins present, 1 = missing pins, 2 = catalog error.
Stdlib only.
"""

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOG_URL = "https://models.dev/api.json"
USER_AGENT = "opencode-orchestrator-model-check"
MODEL_LINE = re.compile(r"^model:\s*([^\s#]+)(?:#.*)?$", re.M)


def pinned_models(agents_dir):
    """Return [(agent_file, provider, model)] for every frontmatter pin."""
    pins = []
    for path in sorted(agents_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8-sig")
        head = ""
        if text.startswith("---"):
            parts = text.split("---", 2)
            head = parts[1] if len(parts) > 1 else ""
        match = MODEL_LINE.search(head)
        if not match:
            continue
        ref = match.group(1).strip().strip("\"'")
        if "/" in ref:
            provider, model = ref.split("/", 1)
        else:
            provider, model = ref, ""
        pins.append((path.name, provider, model))
    return pins


def load_catalog(catalog_file):
    if catalog_file:
        return json.loads(Path(catalog_file).read_text(encoding="utf-8"))
    request = urllib.request.Request(CATALOG_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agents-dir", type=Path, default=ROOT / "agents")
    parser.add_argument(
        "--catalog-file",
        type=Path,
        default=None,
        help="load catalog JSON from a local file instead of fetching models.dev",
    )
    parser.add_argument("--quiet", action="store_true", help="only print failures")
    args = parser.parse_args(argv)

    pins = pinned_models(args.agents_dir)
    try:
        catalog = load_catalog(args.catalog_file)
    except Exception as exc:
        print(f"ERROR: could not load model catalog: {exc}", file=sys.stderr)
        return 2

    missing = []
    for fname, provider, model in pins:
        entry = catalog.get(provider) if isinstance(catalog, dict) else None
        models = entry.get("models", {}) if isinstance(entry, dict) else {}
        label = f"{provider}/{model}" if model else provider
        if model and model in models:
            if not args.quiet:
                print(f"OK {fname}: {label}")
        else:
            missing.append(f"{fname}: {label}")
            print(f"MISSING {fname}: {label}")

    if missing:
        print(f"\n{len(missing)} pinned model(s) not in catalog:", file=sys.stderr)
        for item in missing:
            print(f"  {item}", file=sys.stderr)
        return 1
    if not args.quiet:
        print(f"All {len(pins)} pinned model(s) present in catalog.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
