#!/usr/bin/env python3
"""Contract tests for the Grok Build plugin bundle."""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR = ROOT / "grok-plugin"

ALLOWED_MANIFEST_KEYS = {
    "name",
    "description",
    "version",
    "author",
    "homepage",
    "repository",
    "license",
    "keywords",
    "logo",
    "rules",
    "agents",
    "skills",
    "commands",
    "hooks",
    "mcpServers",
    "variables",
}


def read_text(relative_path: str) -> str:
    path = ROOT / relative_path
    assert path.is_file(), f"missing required file: {relative_path}"
    return path.read_text(encoding="utf-8")


class GrokCompatibilityTests(unittest.TestCase):
    def test_manifest_uses_cursor_plugin_fields_and_matches_version(self) -> None:
        manifest = json.loads(read_text("grok-plugin/.cursor-plugin/plugin.json"))
        self.assertEqual("sissy-code-review-squad", manifest["name"])
        self.assertEqual("./skills/", manifest["skills"])
        self.assertEqual("./commands/", manifest["commands"])
        self.assertEqual(
            json.loads(read_text("package.json"))["version"],
            manifest["version"],
        )
        self.assertEqual({"name"}, set(manifest["author"]))
        self.assertIsInstance(manifest["repository"], str)
        unknown_keys = set(manifest.keys()) - ALLOWED_MANIFEST_KEYS
        self.assertEqual(set(), unknown_keys)
        self.assertNotIn("mcpServers", manifest)

    def test_canonical_symlinks_resolve_to_repo_sources(self) -> None:
        expected = {
            "grok-plugin/canonical/agents": "agents",
            "grok-plugin/canonical/commands": "commands",
            "grok-plugin/canonical/config": "config",
            "grok-plugin/canonical/rules": "rules",
            "grok-plugin/canonical/scripts": "scripts",
            "grok-plugin/canonical/package.json": "package.json",
        }
        for link_rel, target_rel in expected.items():
            with self.subTest(path=link_rel):
                path = ROOT / link_rel
                self.assertTrue(path.is_symlink(), f"not a symlink: {link_rel}")
                self.assertEqual((ROOT / target_rel).resolve(), path.resolve())

    def test_no_host_component_directories_at_plugin_root(self) -> None:
        for reserved in ("agents", "rules", "hooks"):
            self.assertFalse(
                (PLUGIN_DIR / reserved).exists(),
                f"discovered directory at plugin root would bypass the adapter: {reserved}",
            )
        self.assertFalse((PLUGIN_DIR / "mcp.json").exists())
        self.assertFalse((PLUGIN_DIR / "plugin.json").exists())

    def test_exposes_exact_three_skills(self) -> None:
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
                body = read_text(f"grok-plugin/skills/{name}/SKILL.md")
                self.assertRegex(body, rf"(?m)^name: {re.escape(name)}$")
                self.assertIn("disable-model-invocation: true", body)
                self.assertIn("runtime-adapter.md", body)
                self.assertIn(f"canonical/commands/{name}.md", body)
                self.assertIn(".cursor-plugin/plugin.json", body)

    def test_commands_are_grok_entrypoints_not_canonical_copies(self) -> None:
        names = sorted(path.stem for path in (PLUGIN_DIR / "commands").glob("*.md"))
        self.assertEqual(
            ["clear-mr-comments", "follow-up-review", "sissy-squad"],
            names,
        )
        for name in names:
            with self.subTest(command=name):
                body = read_text(f"grok-plugin/commands/{name}.md")
                canonical = read_text(f"commands/{name}.md")
                self.assertRegex(body, rf"(?m)^name: {re.escape(name)}$")
                self.assertIn("Grok Build", body)
                self.assertIn("runtime-adapter.md", body)
                self.assertIn(f"canonical/commands/{name}.md", body)
                self.assertIn("~/.claude/plugins/cache", body)
                self.assertIn("must not be followed", body)
                self.assertNotIn(canonical, body)

    def test_runtime_adapter_covers_grok_mechanics_only(self) -> None:
        body = read_text("grok-plugin/runtime-adapter.md")
        for token in (
            "$ARGUMENTS",
            "${CLAUDE_PLUGIN_ROOT}",
            "CallDynamicTool",
            "GetDynamicTools",
            'subagent_type`: `"generalPurpose"',
            "config/models.yml",
            "tiers.<tier>.grok",
            "~/.cursor/mcp.json",
            "idk-jira",
            "zenity",
            "block_until_ms",
        ):
            self.assertIn(token, body)
        for banned in (
            "zero findings is valid",
            "Challenge each finding",
            "do not inflate severity",
        ):
            self.assertNotIn(banned, body)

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

    def test_npm_package_excludes_grok_plugin(self) -> None:
        completed = subprocess.run(
            ["npm", "pack", "--dry-run", "--json"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        payload = json.loads(completed.stdout)
        packaged = {entry["path"] for entry in payload[0]["files"]}
        grok_files = {path for path in packaged if path.startswith("grok-plugin/")}
        self.assertEqual(set(), grok_files)

    def test_stage_only_materializes_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            staged = Path(temp_dir) / "sissy-code-review-squad"
            completed = subprocess.run(
                [
                    "python3",
                    "scripts/install_grok_plugin.py",
                    "--stage-only",
                    str(staged),
                ],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn(str(staged), completed.stdout)
            self.assertTrue((staged / ".cursor-plugin" / "plugin.json").is_file())
            self.assertFalse((staged / "canonical" / "agents").is_symlink())
            self.assertTrue((staged / "canonical" / "agents" / "security.md").is_file())
            self.assertTrue((staged / "skills" / "sissy-squad" / "SKILL.md").is_file())
            self.assertFalse((staged / "agents").exists())


if __name__ == "__main__":
    unittest.main()
