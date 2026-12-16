#!/usr/bin/env python3
"""Materialize grok-plugin symlinks and install into Grok Build's local plugin directory."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys


ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SRC = ROOT / "grok-plugin"
DEFAULT_DEST = Path.home() / ".cursor" / "plugins" / "local" / "sissy-code-review-squad"


def materialize(dest: Path) -> Path:
    """Copy grok-plugin with symlinks resolved and no Python cache artifacts."""
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".DS_Store")
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(PLUGIN_SRC, dest, symlinks=False, ignore=ignore)
    return dest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Replace an existing local sissy-code-review-squad plugin.",
    )
    parser.add_argument(
        "--dest",
        type=Path,
        default=DEFAULT_DEST,
        help=f"Install directory (default: {DEFAULT_DEST}).",
    )
    parser.add_argument(
        "--stage-only",
        type=Path,
        default=None,
        help="Materialize into this directory without installing.",
    )
    args = parser.parse_args(argv)

    if args.stage_only is not None:
        materialize(args.stage_only)
        print(f"Staged materialized plugin at {args.stage_only}")
        return 0

    dest = args.dest.expanduser().resolve()
    if dest.exists() and not args.replace:
        print(
            f"Error: {dest} already exists. Re-run with --replace to overwrite it.",
            file=sys.stderr,
        )
        return 1

    dest.parent.mkdir(parents=True, exist_ok=True)
    materialize(dest)
    manifest = dest / ".cursor-plugin" / "plugin.json"
    if not manifest.is_file():
        print(f"Error: materialized plugin is missing {manifest}", file=sys.stderr)
        return 1
    user_commands = Path.home() / ".cursor" / "commands"
    user_commands.mkdir(parents=True, exist_ok=True)
    for command in sorted((dest / "commands").glob("*.md")):
        target = user_commands / command.name
        target.write_text(command.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"Installed slash command {target}")
    print(f"Installed Grok Build plugin at {dest}")
    print("Reload Grok Build. /sissy-squad must show the short Grok Build entrypoint, not the Claude cache command.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
