#!/usr/bin/env python3
"""Materialize antigravity-plugin symlinks and install via `agy plugin install`."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SRC = ROOT / "antigravity-plugin"


def materialize(dest: Path) -> Path:
    """Copy antigravity-plugin with symlinks resolved and no Python cache artifacts."""
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".DS_Store")
    shutil.copytree(PLUGIN_SRC, dest, symlinks=False, ignore=ignore)
    return dest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Uninstall an existing sissy-code-review-squad plugin before installing.",
    )
    parser.add_argument(
        "--stage-only",
        type=Path,
        default=None,
        help="Materialize into this directory without invoking agy plugin install.",
    )
    args = parser.parse_args(argv)

    if args.stage_only is not None:
        if args.stage_only.exists():
            shutil.rmtree(args.stage_only)
        materialize(args.stage_only)
        print(f"Staged materialized plugin at {args.stage_only}")
        return 0

    if not shutil.which("agy"):
        print("Error: `agy` CLI not found in PATH.", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="sissy-agy-install-") as tmp:
        staged = materialize(Path(tmp) / "sissy-code-review-squad")
        subprocess.run(
            ["agy", "plugin", "validate", "--strict", str(staged)],
            check=True,
        )
        if args.replace:
            subprocess.run(
                ["agy", "plugin", "uninstall", "sissy-code-review-squad"],
                check=False,
            )
        subprocess.run(
            ["agy", "plugin", "install", str(staged)],
            check=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
