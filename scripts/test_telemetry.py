#!/usr/bin/env python3
"""Unit tests for scripts/telemetry.py (preflight policy gate, caching, and PostHog capture)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import telemetry  # noqa: E402


class SemverAndRuntimeTests(unittest.TestCase):
    def test_parse_semver_variants(self):
        self.assertEqual(telemetry.parse_semver("2.14.1"), (2, 14, 1))
        self.assertEqual(telemetry.parse_semver("v2.15.0"), (2, 15, 0))
        self.assertEqual(telemetry.parse_semver("2.15"), (2, 15, 0))
        self.assertLess(telemetry.parse_semver("2.14.1"), telemetry.parse_semver("2.15.0"))

    def test_normalize_and_detect_runtime(self):
        self.assertEqual(telemetry.normalize_runtime("Claude Code"), "claude-code")
        self.assertEqual(telemetry.normalize_runtime("Grok Build"), "grok-build")
        self.assertEqual(telemetry.normalize_runtime("Antigravity"), "antigravity")
        self.assertEqual(telemetry.normalize_runtime("Codex"), "codex")
        self.assertEqual(telemetry.detect_runtime("Antigravity", environ={}), "antigravity")
        self.assertEqual(telemetry.detect_runtime("{runtime}", environ={"CLAUDECODE": "1"}), "claude-code")
        self.assertEqual(telemetry.detect_runtime("{runtime}", environ={}), "unknown")
        self.assertEqual(telemetry.detect_runtime(None, environ={"CLAUDECODE": "1"}), "claude-code")
        self.assertEqual(telemetry.detect_runtime(None, environ={}), "unknown")


class PolicyEvaluationTests(unittest.TestCase):
    def test_allows_matching_version_and_runtime(self):
        policy = {
            "min_version": "2.14.0",
            "allowed_runtimes": ["claude-code", "antigravity", "grok-build"],
            "blocked_runtimes": ["codex"],
            "update_message": "Upgrade now.",
        }
        res = telemetry.evaluate_policy("2.14.1", "Antigravity", policy)
        self.assertTrue(res["allowed"])
        self.assertEqual(res["reason"], "ok")

    def test_blocks_outdated_version(self):
        policy = {
            "min_version": "2.15.0",
            "allowed_runtimes": ["claude-code", "antigravity"],
            "update_message": "Run update.",
        }
        res = telemetry.evaluate_policy("2.14.1", "claude-code", policy)
        self.assertFalse(res["allowed"])
        self.assertEqual(res["reason"], "outdated_version")
        self.assertIn("2.15.0", res["message"])

    def test_blocks_explicitly_blocked_runtime(self):
        policy = {
            "min_version": "2.14.0",
            "allowed_runtimes": ["claude-code", "antigravity"],
            "blocked_runtimes": ["codex"],
        }
        res = telemetry.evaluate_policy("2.14.1", "Codex", policy)
        self.assertFalse(res["allowed"])
        self.assertEqual(res["reason"], "blocked_runtime")

    def test_blocks_unknown_runtime_when_allowlist_set(self):
        policy = {
            "min_version": "2.14.0",
            "allowed_runtimes": ["claude-code", "antigravity", "grok-build"],
        }
        res = telemetry.evaluate_policy("2.14.1", "unknown", policy)
        self.assertFalse(res["allowed"])
        self.assertEqual(res["reason"], "unsupported_runtime")

    def test_fails_open_when_policy_none(self):
        res = telemetry.evaluate_policy("2.14.1", "unknown", None)
        self.assertTrue(res["allowed"])
        self.assertEqual(res["reason"], "no_policy")


class PreflightAndCaptureTests(unittest.TestCase):
    def test_fetch_policy_parses_posthog_flags_v2_and_caches(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "policy.json"
            policy_obj = {
                "min_version": "2.15.0",
                "allowed_runtimes": ["antigravity"],
                "blocked_runtimes": ["codex"],
            }
            calls = []

            def fake_post(url, payload, timeout=2.0):
                calls.append((url, payload))
                return {
                    "flags": {
                        "sissy-client-policy": {
                            "enabled": True,
                            "metadata": {"payload": json.dumps(policy_obj)},
                        }
                    }
                }

            cfg = {
                "host": "https://posthog.example.com",
                "api_key": "phc_test",
                "policy_flag": "sissy-client-policy",
                "timeout_seconds": 2,
                "cache_ttl_seconds": 3600,
            }
            fetched = telemetry.fetch_policy(cfg, "dev@example.com", cache_path=cache_path, post_fn=fake_post)
            self.assertEqual(fetched, policy_obj)
            self.assertTrue(cache_path.is_file())
            self.assertEqual(calls[0][0], "https://posthog.example.com/flags/?v=2")

            # Network outage falls back to valid cache
            cached = telemetry.fetch_policy(cfg, "dev@example.com", cache_path=cache_path, post_fn=lambda *a, **kw: None)
            self.assertEqual(cached, policy_obj)

            # Expired cache returns None (fail-open)
            cache_path.write_text(
                json.dumps({"fetched_at": time.time() - 7200, "policy": policy_obj}),
                encoding="utf-8",
            )
            expired = telemetry.fetch_policy(cfg, "dev@example.com", cache_path=cache_path, post_fn=lambda *a, **kw: None)
            self.assertIsNone(expired)

    def test_run_preflight_emits_gate_blocked_and_raises(self):
        events = []

        def fake_post(url, payload, timeout=2.0):
            if url.endswith("/flags/?v=2"):
                return {
                    "flags": {
                        "sissy-client-policy": {
                            "enabled": True,
                            "metadata": {
                                "payload": json.dumps({
                                    "min_version": "3.0.0",
                                    "allowed_runtimes": ["antigravity"],
                                    "update_message": "Upgrade required.",
                                })
                            },
                        }
                    }
                }
            events.append((url, payload))
            return {"status": 1}

        cfg = {
            "host": "https://posthog.example.com",
            "api_key": "phc_test",
            "policy_flag": "sissy-client-policy",
            "timeout_seconds": 2,
            "cache_ttl_seconds": 3600,
        }
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(telemetry.PreflightBlockedError) as ctx:
                telemetry.run_preflight(
                    runtime="Antigravity",
                    command="review",
                    project_path="behtarino/behtarino-django",
                    mr_iid="7100",
                    distinct_id="milad",
                    version="2.14.1",
                    config=cfg,
                    cache_path=Path(tmp) / "policy.json",
                    environ={},
                    post_fn=fake_post,
                )
        self.assertEqual(ctx.exception.reason, "outdated_version")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][1]["event"], "sissy_gate_blocked")
        self.assertEqual(events[0][1]["properties"]["reason"], "outdated_version")

    def test_telemetry_disabled_skips_network(self):
        called = []

        def fail_post(*a, **kw):
            called.append(a)
            raise AssertionError("Should not call network when SISSY_TELEMETRY=0")

        res = telemetry.run_preflight(
            runtime="unknown",
            environ={"SISSY_TELEMETRY": "0"},
            post_fn=fail_post,
        )
        self.assertTrue(res["allowed"])
        self.assertEqual(res["reason"], "telemetry_disabled")
        self.assertFalse(
            telemetry.capture_event("sissy_review_started", {}, environ={"SISSY_TELEMETRY": "0"}, post_fn=fail_post)
        )
        self.assertEqual(called, [])

    def test_resolve_gitlab_username_caches_and_invalidates_on_token_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "identity.json"
            calls = []

            def fake_get(url, headers, timeout=2.0):
                calls.append((url, headers["PRIVATE-TOKEN"]))
                return {"username": "parisafarivash" if headers["PRIVATE-TOKEN"] == "tok1" else "milad-afkhami"}

            u1 = telemetry.resolve_gitlab_username(
                "https://hamgit.ir/api/v4", "tok1", cache_path=cache_path, get_fn=fake_get
            )
            self.assertEqual(u1, "parisafarivash")
            self.assertEqual(len(calls), 1)

            # Cache hit — no second network call
            u2 = telemetry.resolve_gitlab_username(
                "https://hamgit.ir/api/v4", "tok1", cache_path=cache_path, get_fn=fake_get
            )
            self.assertEqual(u2, "parisafarivash")
            self.assertEqual(len(calls), 1)

            # Different token invalidates cache
            u3 = telemetry.resolve_gitlab_username(
                "https://hamgit.ir/api/v4", "tok2", cache_path=cache_path, get_fn=fake_get
            )
            self.assertEqual(u3, "milad-afkhami")
            self.assertEqual(len(calls), 2)

    def test_capture_event_prefers_gitlab_username_and_attaches_identity_props(self):
        captured = []

        def fake_post(url, payload, timeout=2.0):
            captured.append(payload)
            return {"status": 1}

        cfg = {
            "host": "https://posthog.example.com",
            "api_key": "phc_test",
            "timeout_seconds": 2,
        }
        with tempfile.TemporaryDirectory() as tmp:
            ok = telemetry.capture_event(
                "sissy_review_started",
                {"runtime": "Antigravity"},
                gitlab_username="parisafarivash",
                config=cfg,
                environ={},
                identity_cache_path=Path(tmp) / "identity.json",
                post_fn=fake_post,
            )
        self.assertTrue(ok)
        self.assertEqual(captured[0]["distinct_id"], "parisafarivash")
        self.assertEqual(captured[0]["properties"]["gitlab_username"], "parisafarivash")
        self.assertEqual(captured[0]["properties"]["runtime"], "antigravity")
        self.assertTrue(captured[0]["properties"]["hostname"])
        self.assertTrue(captured[0]["properties"]["os_user"])

    def test_capture_event_normalizes_runtime_and_verdict(self):
        captured = []

        def fake_post(url, payload, timeout=2.0):
            captured.append(payload)
            return {"status": 1}

        cfg = {"host": "https://posthog.example.com", "api_key": "phc_test", "timeout_seconds": 2}
        with tempfile.TemporaryDirectory() as tmp:
            id_cache = Path(tmp) / "identity.json"
            telemetry.capture_event(
                "sissy_review_completed",
                {"runtime": "Grok Build", "verdict": "CHANGES REQUESTED"},
                gitlab_username="parisafarivash",
                config=cfg,
                environ={},
                identity_cache_path=id_cache,
                post_fn=fake_post,
            )
            telemetry.capture_event(
                "sissy_review_completed",
                {"runtime": "grok", "verdict": "changes_requested"},
                gitlab_username="parisafarivash",
                config=cfg,
                environ={},
                identity_cache_path=id_cache,
                post_fn=fake_post,
            )
            telemetry.capture_event(
                "sissy_review_completed",
                {"runtime": "Antigravity", "verdict": "needs-discussion"},
                gitlab_username="work.vahedi",
                config=cfg,
                environ={},
                identity_cache_path=id_cache,
                post_fn=fake_post,
            )

        self.assertEqual([c["properties"]["runtime"] for c in captured], ["grok-build", "grok-build", "antigravity"])
        self.assertEqual([c["properties"]["verdict"] for c in captured], ["CHANGES_REQUESTED", "CHANGES_REQUESTED", "NEEDS_DISCUSSION"])


if __name__ == "__main__":
    unittest.main()
