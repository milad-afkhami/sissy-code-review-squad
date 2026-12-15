#!/usr/bin/env python3
"""Contract tests for Antigravity desktop/CLI plugin compatibility."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR = ROOT / "antigravity-plugin"

ALLOWED_MANIFEST_KEYS = {
    "name",
    "displayName",
    "version",
    "description",
    "author",
    "homepage",
    "repository",
    "logo",
    "suggestedPrompts",
    "disabled",
}


def read_text(relative_path: str) -> str:
    path = ROOT / relative_path
    assert path.is_file(), f"missing required file: {relative_path}"
    return path.read_text(encoding="utf-8")


class AntigravityCompatibilityTests(unittest.TestCase):
    def test_manifest_uses_only_supported_fields_and_matches_version(self) -> None:
        manifest = json.loads(read_text("antigravity-plugin/plugin.json"))
        self.assertEqual("sissy-code-review-squad", manifest["name"])
        self.assertEqual("Sissy Code Review Squad", manifest["displayName"])
        self.assertEqual(
            json.loads(read_text("package.json"))["version"],
            manifest["version"],
        )
        unknown_keys = set(manifest.keys()) - ALLOWED_MANIFEST_KEYS
        self.assertEqual(set(), unknown_keys)
        self.assertLessEqual(len(manifest.get("suggestedPrompts", [])), 3)

    def test_canonical_symlinks_resolve_to_repo_sources(self) -> None:
        expected = {
            "antigravity-plugin/canonical/agents": "agents",
            "antigravity-plugin/canonical/commands": "commands",
            "antigravity-plugin/canonical/config": "config",
            "antigravity-plugin/canonical/rules": "rules",
            "antigravity-plugin/canonical/scripts": "scripts",
            "antigravity-plugin/canonical/package.json": "package.json",
        }
        for link_rel, target_rel in expected.items():
            with self.subTest(path=link_rel):
                path = ROOT / link_rel
                self.assertTrue(path.is_symlink(), f"not a symlink: {link_rel}")
                self.assertEqual((ROOT / target_rel).resolve(), path.resolve())

    def test_no_reserved_claude_directories_at_antigravity_plugin_root(self) -> None:
        for reserved in ("agents", "commands", "rules"):
            self.assertFalse(
                (PLUGIN_DIR / reserved).exists(),
                f"reserved directory at plugin root breaks Antigravity validation: {reserved}",
            )

    def test_exposes_exact_three_antigravity_skills(self) -> None:
        skills = sorted(
            path.parent.name
            for path in (PLUGIN_DIR / "skills").glob("*/SKILL.md")
        )
        self.assertEqual(
            ["clear-mr-comments", "follow-up-review", "sissy-squad"],
            skills,
        )

    def test_each_skill_references_adapter_and_canonical_command(self) -> None:
        for name in ("sissy-squad", "follow-up-review", "clear-mr-comments"):
            with self.subTest(skill=name):
                body = read_text(f"antigravity-plugin/skills/{name}/SKILL.md")
                self.assertRegex(body, rf"(?m)^name: {re.escape(name)}$")
                self.assertIn("runtime-adapter.md", body)
                self.assertIn(f"canonical/commands/{name}.md", body)

    def test_runtime_adapter_covers_antigravity_mechanics_only(self) -> None:
        body = read_text("antigravity-plugin/runtime-adapter.md")
        for token in (
            "$ARGUMENTS",
            "${CLAUDE_PLUGIN_ROOT}",
            "call_mcp_tool",
            'ServerName="gitlab-mcp"',
            "invoke_subagent",
            'TypeName`: `"self"',
            "~/.gemini/config/mcp_config.json",
            "idk-jira",
            "zenity",
        ):
            self.assertIn(token, body)

        # Adapter must not copy canonical prompt bodies verbatim.
        canonical_paths = [
            ROOT / "commands/sissy-squad.md",
            ROOT / "commands/follow-up-review.md",
            ROOT / "commands/clear-mr-comments.md",
            ROOT / "rules/code-review-standards.md",
            *sorted((ROOT / "agents").glob("*.md")),
        ]
        for path in canonical_paths:
            with self.subTest(path=path.relative_to(ROOT)):
                self.assertNotIn(path.read_text(encoding="utf-8"), body)

    def test_npm_package_excludes_antigravity_plugin(self) -> None:
        completed = subprocess.run(
            ["npm", "pack", "--dry-run", "--json"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        payload = json.loads(completed.stdout)
        packaged = {entry["path"] for entry in payload[0]["files"]}
        agy_files = {
            path for path in packaged if path.startswith("antigravity-plugin/")
        }
        self.assertEqual(set(), agy_files)

    @unittest.skipUnless(shutil.which("agy"), "Antigravity CLI is not installed")
    def test_agy_plugin_validate_passes_strict_materialized(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            materialized = Path(temp_dir) / "sissy-code-review-squad"
            shutil.copytree(PLUGIN_DIR, materialized)
            completed = subprocess.run(
                ["agy", "plugin", "validate", "--strict", str(materialized)],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
        self.assertEqual(0, completed.returncode, completed.stderr or completed.stdout)
        self.assertIn("skills 3", completed.stdout)


if __name__ == "__main__":
    unittest.main()
