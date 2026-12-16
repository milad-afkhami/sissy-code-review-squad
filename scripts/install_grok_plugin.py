#!/usr/bin/env python3
"""Materialize grok-plugin symlinks and install into Grok Build's local plugin directory."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SRC = ROOT / "grok-plugin"
DEFAULT_DEST = Path.home() / ".cursor" / "plugins" / "local" / "sissy-code-review-squad"


def normalize_install_path(path: Path) -> Path:
    """Absolute path that keeps a symlink at the final component unfollowed."""
    return Path(os.path.abspath(path.expanduser()))


def targets_plugin_source(dest: Path) -> bool:
    """True when dest is the repo's grok-plugin directory, not a symlink to it."""
    if dest == PLUGIN_SRC:
        return True
    return not dest.is_symlink() and dest.resolve() == PLUGIN_SRC.resolve()


def materialize(dest: Path) -> Path:
    """Copy grok-plugin with symlinks resolved and no Python cache artifacts.

    The copy lands in a sibling temp directory first. A symlink or file at
    dest is unlinked in place; a real directory is removed only after the
    copy succeeds. Neither path follows a symlink at dest, so a link to
    grok-plugin cannot delete the source tree.
    """
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".DS_Store")
    dest.parent.mkdir(parents=True, exist_ok=True)
    stage_root = Path(tempfile.mkdtemp(prefix=".sissy-grok-stage-", dir=dest.parent))
    staged = stage_root / dest.name
    try:
        shutil.copytree(PLUGIN_SRC, staged, symlinks=False, ignore=ignore)
    except Exception:
        shutil.rmtree(stage_root, ignore_errors=True)
        raise
    if dest.is_symlink() or dest.is_file():
        dest.unlink()
    elif dest.is_dir():
        shutil.rmtree(dest)
    staged.rename(dest)
    shutil.rmtree(stage_root, ignore_errors=True)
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
        staged = normalize_install_path(args.stage_only)
        if targets_plugin_source(staged):
            print(
                f"Error: refusing to install into the plugin source {PLUGIN_SRC}.",
                file=sys.stderr,
            )
            return 1
        materialize(staged)
        print(f"Staged materialized plugin at {staged}")
        return 0

    dest = normalize_install_path(args.dest)
    if targets_plugin_source(dest):
        print(
            f"Error: refusing to install into the plugin source {PLUGIN_SRC}.",
            file=sys.stderr,
        )
        return 1
    if (dest.exists() or dest.is_symlink()) and not args.replace:
        print(
            f"Error: {dest} already exists. Re-run with --replace to overwrite it.",
            file=sys.stderr,
        )
        return 1

    materialize(dest)
    manifest = dest / ".cursor-plugin" / "plugin.json"
    if not manifest.is_file():
        print(f"Error: materialized plugin is missing {manifest}", file=sys.stderr)
        return 1
    print(f"Installed Grok Build plugin at {dest}")
    print("Reload Grok Build to pick up the installed skills.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
