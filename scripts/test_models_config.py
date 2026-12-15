#!/usr/bin/env python3
"""Contract tests ensuring config/models.yml, agents/*.md, and all runtime adapters stay in sync."""

from __future__ import annotations

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


def _parse_agent_model(agent_path: Path) -> str:
    text = agent_path.read_text(encoding="utf-8")
    match = re.search(r"(?m)^model:\s*(\S+)\s*$", text)
    assert match is not None, f"missing model frontmatter in {agent_path.name}"
    return match.group(1)


class ModelTierConsistencyTests(unittest.TestCase):
    def test_every_agent_frontmatter_maps_to_a_canonical_tier_in_models_yml(self) -> None:
        models_yml = (ROOT / "config" / "models.yml").read_text(encoding="utf-8")
        defined_claude_tiers = set(re.findall(r"(?m)^\s+claude:\s*(\S+)\s*$", models_yml))
        self.assertEqual({"haiku", "sonnet", "opus"}, defined_claude_tiers)

        agent_files = sorted((ROOT / "agents").glob("*.md"))
        self.assertGreater(len(agent_files), 0)
        for path in agent_files:
            with self.subTest(agent=path.name):
                self.assertIn(_parse_agent_model(path), defined_claude_tiers)

    def test_codex_adapter_agent_table_matches_canonical_agents_exactly(self) -> None:
        codex_adapter = (ROOT / ".codex-plugin" / "runtime-adapter.md").read_text(encoding="utf-8")
        rows = dict(
            re.findall(
                r"(?m)^\|\s*`(agents/[^`]+\.md)`\s*\|\s*(Haiku|Sonnet|Opus)\s*\|$",
                codex_adapter,
            )
        )
        expected = {
            f"agents/{p.name}": _parse_agent_model(p).capitalize()
            for p in sorted((ROOT / "agents").glob("*.md"))
        }
        self.assertEqual(expected, rows)

    def test_adapters_reference_models_yml_and_no_deleted_fetcher_agents_remain(self) -> None:
        self.assertFalse((ROOT / "agents" / "parse-mr-metadata.md").exists())
        self.assertFalse((ROOT / "agents" / "fetch-mr-diffs.md").exists())

        for rel in (
            "antigravity-plugin/runtime-adapter.md",
            ".codex-plugin/runtime-adapter.md",
        ):
            body = (ROOT / rel).read_text(encoding="utf-8")
            with self.subTest(path=rel):
                self.assertIn("config/models.yml", body)
                self.assertNotIn("parse-mr-metadata", body)
                self.assertNotIn("fetch-mr-diffs", body)


if __name__ == "__main__":
    unittest.main()
