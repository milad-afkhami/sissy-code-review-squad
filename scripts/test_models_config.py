#!/usr/bin/env python3
"""Contract tests ensuring config/models.yml is the single source of truth for model tiers."""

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


def _parse_models_yml(text: str) -> tuple[dict[str, dict[str, str]], dict[str, str]]:
    """Minimal deterministic parser for config/models.yml (stdlib-only)."""
    tiers: dict[str, dict[str, str]] = {}
    agents: dict[str, str] = {}
    section: str | None = None
    current_tier: str | None = None
    in_codex = False

    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()

        if indent == 0 and stripped.endswith(":"):
            section = stripped[:-1]
            current_tier = None
            in_codex = False
            continue

        if section == "tiers":
            if indent == 2 and stripped.endswith(":"):
                current_tier = stripped[:-1]
                tiers[current_tier] = {}
                in_codex = False
            elif indent == 4 and current_tier:
                if stripped == "codex:":
                    in_codex = True
                else:
                    in_codex = False
                    k, v = [p.strip() for p in stripped.split(":", 1)]
                    tiers[current_tier][k] = v
            elif indent == 6 and current_tier and in_codex:
                k, v = [p.strip() for p in stripped.split(":", 1)]
                tiers[current_tier][f"codex.{k}"] = v
        elif section == "agents" and indent == 2:
            k, v = [p.strip() for p in stripped.split(":", 1)]
            agents[k] = v

    return tiers, agents


class ModelTierConsistencyTests(unittest.TestCase):
    def test_models_yml_defines_clean_low_mid_high_tiers_and_matches_all_agents(self) -> None:
        text = (ROOT / "config" / "models.yml").read_text(encoding="utf-8")
        tiers, agents = _parse_models_yml(text)

        self.assertEqual({"low", "mid", "high"}, set(tiers.keys()))
        self.assertEqual("gpt-6-luna", tiers["low"]["codex.model"])
        self.assertEqual("medium", tiers["low"]["codex.reasoning_effort"])
        self.assertEqual("gpt-6-sol", tiers["mid"]["codex.model"])
        self.assertEqual("medium", tiers["mid"]["codex.reasoning_effort"])
        self.assertEqual("gpt-6-sol", tiers["high"]["codex.model"])
        self.assertEqual("high", tiers["high"]["codex.reasoning_effort"])
        self.assertNotIn("gpt-5.6", text)

        self.assertEqual("flash_lite", tiers["low"]["antigravity"])
        self.assertEqual("flash", tiers["mid"]["antigravity"])
        self.assertEqual("pro", tiers["high"]["antigravity"])
        self.assertEqual("grok-4.7-low", tiers["low"]["grok"])
        self.assertEqual("grok-4.7-medium", tiers["mid"]["grok"])
        self.assertEqual("grok-4.7-high", tiers["high"]["grok"])
        # Antigravity invoke_subagent only accepts these 4 enum values
        valid_agy = {"flash_lite", "flash", "inherit", "pro"}
        for tier_name, cfg in tiers.items():
            self.assertIn(cfg["antigravity"], valid_agy, f"invalid antigravity enum for {tier_name}")

        # Every agent file must be listed in config/models.yml and its Claude frontmatter must match its tier
        agent_files = sorted((ROOT / "agents").glob("*.md"))
        self.assertEqual({p.stem for p in agent_files}, set(agents.keys()))
        for path in agent_files:
            with self.subTest(agent=path.name):
                tier = agents[path.stem]
                self.assertIn(tier, tiers)
                self.assertEqual(tiers[tier]["claude"], _parse_agent_model(path))

    def test_adapters_delegate_to_models_yml_without_duplicating_tables_or_deleted_agents(self) -> None:
        self.assertFalse((ROOT / "agents" / "parse-mr-metadata.md").exists())
        self.assertFalse((ROOT / "agents" / "fetch-mr-diffs.md").exists())

        for rel in (
            "antigravity-plugin/runtime-adapter.md",
            ".codex-plugin/runtime-adapter.md",
            "grok-plugin/runtime-adapter.md",
        ):
            body = (ROOT / rel).read_text(encoding="utf-8")
            with self.subTest(path=rel):
                self.assertIn("config/models.yml", body)
                self.assertNotIn("parse-mr-metadata", body)
                self.assertNotIn("fetch-mr-diffs", body)
                self.assertNotIn("`haiku`", body)
                self.assertNotIn("`sonnet`", body)
                self.assertNotIn("`opus`", body)
                self.assertNotIn("| Haiku |", body)
                self.assertNotIn("| Sonnet |", body)
                self.assertNotIn("| Opus |", body)


if __name__ == "__main__":
    unittest.main()
