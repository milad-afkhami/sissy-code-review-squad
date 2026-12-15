#!/usr/bin/env python3
"""Confidence-focused tests for scripts/discovery_cache.py."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import discovery_cache  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args],
        stderr=subprocess.PIPE,
    ).decode("utf-8")


SAMPLE_DISCOVERY = """## Architecture Context for Code Review

### Tech Stack & Runtime Summary

- **Stack / Framework:** Next.js 15 App Router + TypeScript
- **Runtime / Concurrency:** Node 20 SSR + browser

### Hard Runtime & Repo Constraints

- Always use `next/image` with explicit dimensions for hero media.
- Never import server-only modules into client components.

### Project Structure

- **Type:** Monorepo
- **Architecture:** Feature-based
"""


class DiscoveryCacheTests(unittest.TestCase):
    def _init_repo(self, repo: Path) -> None:
        _git(repo, "init", "-b", "main")
        _git(repo, "config", "user.email", "dev@example.com")
        _git(repo, "config", "user.name", "Dev")
        (repo / "AGENTS.md").write_text("# Agents\nRules v1\n", encoding="utf-8")
        (repo / "package.json").write_text('{"name": "demo"}\n', encoding="utf-8")
        (repo / "src").mkdir()
        (repo / "src" / "app.ts").write_text("export const x = 1;\n", encoding="utf-8")
        (repo / "docs").mkdir()
        (repo / "docs" / "arch.md").write_text("# Arch v1\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "initial")

    def test_fingerprint_invalidates_on_docs_nested_manifests_and_backend_settings_but_ignores_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            self._init_repo(repo)

            fp_initial, files_initial = discovery_cache.compute_fingerprint(repo)
            self.assertEqual(["AGENTS.md", "docs/arch.md", "package.json"], files_initial)

            # Editing normal source code + untracked file must NOT invalidate cache
            (repo / "src" / "app.ts").write_text("export const x = 2;\n", encoding="utf-8")
            (repo / "untracked.tmp").write_text("ignore me\n", encoding="utf-8")
            _git(repo, "add", "src/app.ts")
            _git(repo, "commit", "-m", "feat: update app code")
            fp_after_code, _ = discovery_cache.compute_fingerprint(repo)
            self.assertEqual(fp_initial, fp_after_code)

            # Adding nested monorepo next.config.ts, backend settings/prod.py, and .cursor/rules/*.mdc MUST invalidate
            (repo / "apps" / "web").mkdir(parents=True)
            (repo / "apps" / "web" / "next.config.ts").write_text("export default {};\n", encoding="utf-8")
            (repo / "backend" / "settings").mkdir(parents=True)
            (repo / "backend" / "settings" / "prod.py").write_text("CONN_MAX_AGE = 0\n", encoding="utf-8")
            (repo / ".cursor" / "rules").mkdir(parents=True)
            (repo / ".cursor" / "rules" / "style.mdc").write_text("# cursor rule\n", encoding="utf-8")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "chore: add nested configs")
            fp_after_configs, indexed = discovery_cache.compute_fingerprint(repo)
            self.assertNotEqual(fp_initial, fp_after_configs)
            self.assertIn("apps/web/next.config.ts", indexed)
            self.assertIn("backend/settings/prod.py", indexed)
            self.assertIn(".cursor/rules/style.mdc", indexed)

    def test_cache_is_isolated_per_mr_key_and_preserves_discovery_verbatim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            self._init_repo(repo)
            cache_dir = root / "cache"

            # Save for MR 22107:158
            miss_158 = discovery_cache.cmd_lookup(
                mock.MagicMock(repo_dir=str(repo), mr_key="22107:158", cache_dir=str(cache_dir))
            )
            self.assertFalse(miss_158["hit"])
            raw_in = root / "raw.md"
            raw_in.write_text(SAMPLE_DISCOVERY, encoding="utf-8")
            discovery_cache.cmd_save(
                mock.MagicMock(cache_path=miss_158["cache_path"], input=str(raw_in))
            )

            # Same MR hits and preserves content verbatim
            hit_158 = discovery_cache.cmd_lookup(
                mock.MagicMock(repo_dir=str(repo), mr_key="22107:158", cache_dir=str(cache_dir))
            )
            self.assertTrue(hit_158["hit"])
            self.assertEqual(SAMPLE_DISCOVERY, Path(hit_158["cache_path"]).read_text(encoding="utf-8"))

            # Different MR in same repo MUST NOT collide
            miss_159 = discovery_cache.cmd_lookup(
                mock.MagicMock(repo_dir=str(repo), mr_key="22107:159", cache_dir=str(cache_dir))
            )
            self.assertFalse(miss_159["hit"])
            self.assertNotEqual(hit_158["cache_path"], miss_159["cache_path"])

    def test_rejects_tiny_cache_files_on_both_save_and_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            self._init_repo(repo)
            cache_dir = root / "cache"

            bad_in = root / "bad.md"
            bad_in.write_text("Error: failed", encoding="utf-8")
            miss = discovery_cache.cmd_lookup(
                mock.MagicMock(repo_dir=str(repo), mr_key="1:1", cache_dir=str(cache_dir))
            )
            with self.assertRaises(ValueError):
                discovery_cache.cmd_save(
                    mock.MagicMock(cache_path=miss["cache_path"], input=str(bad_in))
                )
            self.assertFalse(Path(miss["cache_path"]).exists())

            Path(miss["cache_path"]).parent.mkdir(parents=True, exist_ok=True)
            Path(miss["cache_path"]).write_text("truncated", encoding="utf-8")
            corrupt_lookup = discovery_cache.cmd_lookup(
                mock.MagicMock(repo_dir=str(repo), mr_key="1:1", cache_dir=str(cache_dir))
            )
            self.assertFalse(corrupt_lookup["hit"])

    def test_lookup_respects_sissy_cache_dir_env_and_fails_closed_on_invalid_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            repo.mkdir()
            self._init_repo(repo)
            custom_cache = root / "custom-cache"
            with mock.patch.dict("os.environ", {"SISSY_CACHE_DIR": str(custom_cache)}):
                res = discovery_cache.cmd_lookup(
                    mock.MagicMock(repo_dir=str(repo), mr_key="10:20", cache_dir=None)
                )
            self.assertTrue(res["cache_path"].startswith(str(custom_cache.resolve())))

            with self.assertRaises(ValueError):
                discovery_cache.cmd_lookup(
                    mock.MagicMock(repo_dir=str(repo), mr_key=":::", cache_dir=str(custom_cache))
                )

            non_git = root / "not-git"
            non_git.mkdir()
            with self.assertRaises(RuntimeError):
                discovery_cache.cmd_lookup(
                    mock.MagicMock(repo_dir=str(non_git), mr_key="10:20", cache_dir=str(custom_cache))
                )


if __name__ == "__main__":
    unittest.main()
