#!/usr/bin/env python3
"""Confidence-focused tests for scripts/apply_verdicts.py."""

from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import apply_verdicts  # noqa: E402


def _write_json(path: Path, obj: object) -> Path:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _sample_meta(root: Path) -> Path:
    return _write_json(
        root / "mr_meta.json",
        {
            "project_id": "22107",
            "mr_iid": "158",
            "web_url": "https://hamgit.ir/org/repo/-/merge_requests/158",
        },
    )


def _sample_result(root: Path) -> Path:
    return _write_json(
        root / "result.json",
        {
            "addressed": [
                {"discussion_id": "d-res", "new_path": "src/a.ts", "new_line": 10, "notes": []},
                {"discussion_id": "d-ins", "new_path": "src/b.ts", "new_line": 22, "notes": []},
            ],
            "disagreements": [
                {"discussion_id": "d-con", "new_path": "src/c.ts", "new_line": 5, "notes": []},
                {"discussion_id": "d-cnt", "new_path": "src/d.ts", "new_line": 8, "notes": []},
                {"discussion_id": "d-uns", "new_path": None, "new_line": None, "notes": []},
            ],
            "addressed_count": 2,
            "disagreement_count": 3,
            "untouched_count": 1,
            "total_unresolved": 6,
        },
    )


def _sample_verdicts(root: Path) -> Path:
    return _write_json(
        root / "verdicts.json",
        [
            {"discussion_id": "d-res", "verdict": "resolved", "explanation": "Removed unused import.", "confidence": "high"},
            {"discussion_id": "d-ins", "verdict": "insufficient", "explanation": "Still missing null check on line 22.", "confidence": "high"},
            {"discussion_id": "d-con", "verdict": "conceded", "reply": "You're right — guarded upstream.", "confidence": "high"},
            {"discussion_id": "d-cnt", "verdict": "countered", "reply": "Raw user input still reaches the sink.", "confidence": "high"},
            {"discussion_id": "d-uns", "verdict": "unsure", "reply": "Tradeoff between payload size and RTT.", "confidence": "medium"},
        ],
    )


class GitLabRequestTests(unittest.TestCase):
    def test_gitlab_request_sets_headers_encodes_json_and_handles_empty_body(self) -> None:
        captured: dict = {}

        class FakeResp:
            def __init__(self, body: bytes) -> None:
                self._body = body

            def read(self) -> bytes:
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=30):
            captured["url"] = req.full_url
            captured["method"] = req.get_method()
            captured["token"] = req.get_header("Private-token")
            captured["ctype"] = req.get_header("Content-type")
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return FakeResp(b"")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            resp = apply_verdicts.gitlab_request(
                "PUT", "https://hamgit.ir/api/v4", "secret-tok", "projects/1/merge_requests/2/discussions/d1", {"resolved": True}
            )

        self.assertEqual({}, resp)
        self.assertEqual("https://hamgit.ir/api/v4/projects/1/merge_requests/2/discussions/d1", captured["url"])
        self.assertEqual("PUT", captured["method"])
        self.assertEqual("secret-tok", captured["token"])
        self.assertEqual("application/json", captured["ctype"])
        self.assertEqual({"resolved": True}, captured["body"])

    def test_gitlab_request_wraps_http_and_network_errors(self) -> None:
        http_err = urllib.error.HTTPError(
            "https://hamgit.ir/api/v4/x", 502, "Bad Gateway", {}, io.BytesIO(b"upstream down")
        )
        try:
            with mock.patch("urllib.request.urlopen", side_effect=http_err):
                with self.assertRaises(RuntimeError) as ctx:
                    apply_verdicts.gitlab_request("POST", "https://hamgit.ir/api/v4", "tok", "x", {})
                self.assertIn("502", str(ctx.exception))
                self.assertIn("upstream down", str(ctx.exception))
        finally:
            http_err.close()

        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("dns failed")):
            with self.assertRaises(RuntimeError) as ctx:
                apply_verdicts.gitlab_request("PUT", "https://hamgit.ir/api/v4", "tok", "x", {})
            self.assertIn("network/timeout error", str(ctx.exception))


class ApplyVerdictsSafetyAndExecutionTests(unittest.TestCase):
    def test_all_five_verdict_types_execute_exact_serial_api_calls_and_never_resolve_open_disagreements(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meta_p = _sample_meta(root)
            res_p = _sample_result(root)
            verd_p = _sample_verdicts(root)

            calls: list[tuple[str, str, dict]] = []

            def fake_request(method, api_base, token, endpoint, payload, timeout=30):
                calls.append((method, endpoint, payload))
                return {"id": 999}

            with mock.patch.object(
                apply_verdicts.fetch_mr,
                "resolve_gitlab_config",
                return_value=("https://hamgit.ir/api/v4", "tok"),
            ):
                out = apply_verdicts.apply_verdicts(
                    meta_path=meta_p,
                    result_path=res_p,
                    verdicts_path=verd_p,
                    plugin_version="2.10.0",
                    dry_run=False,
                    request_fn=fake_request,
                )

            self.assertFalse(out["dry_run"])
            self.assertEqual(1, out["resolved_count"])
            self.assertEqual(1, out["insufficient_count"])
            self.assertEqual(1, out["conceded_count"])
            self.assertEqual(1, out["countered_count"])
            self.assertEqual(1, out["unsure_count"])
            self.assertEqual(2, out["open_disagreement_count"])
            self.assertEqual(1, out["untouched_count"])
            self.assertEqual("999", out["summary_note_id"])

            base = "projects/22107/merge_requests/158/discussions"
            self.assertEqual(
                [
                    ("PUT", f"{base}/d-res"),
                    ("POST", f"{base}/d-ins/notes"),
                    ("POST", f"{base}/d-con/notes"),
                    ("PUT", f"{base}/d-con"),
                    ("POST", f"{base}/d-cnt/notes"),
                    ("POST", f"{base}/d-uns/notes"),
                    ("POST", "projects/22107/merge_requests/158/notes"),
                ],
                [(m, ep) for m, ep, _ in calls],
            )
            self.assertEqual({"resolved": True}, calls[0][2])
            self.assertIn("**🔄 [needs-work]**", calls[1][2]["body"])
            self.assertIn("**✅ [agrees]**", calls[2][2]["body"])
            self.assertEqual({"resolved": True}, calls[3][2])
            self.assertIn("**↩️ [counter]**", calls[4][2]["body"])
            self.assertIn("**🤔 [your-call]**", calls[5][2]["body"])

            summary_body = calls[6][2]["body"]
            self.assertIn("Sissy Code Review Squad v2.10.0", summary_body)
            self.assertIn("### Resolved Threads", summary_body)
            self.assertIn("### Threads Needing More Work", summary_body)
            self.assertIn("### Agreed and Resolved", summary_body)
            self.assertIn("### Disagreements — Police Sissy Replied, Your Decision", summary_body)
            self.assertIn("general comment (🤔 your-call)", summary_body)
            self.assertIn("1 thread(s) still awaiting developer action", summary_body)

    def test_partial_failure_aborts_before_summary_and_reports_completed_and_remaining_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meta_p = _sample_meta(root)
            res_p = _sample_result(root)
            verd_p = _sample_verdicts(root)

            call_idx = 0

            def flaky_request(method, api_base, token, endpoint, payload, timeout=30):
                nonlocal call_idx
                call_idx += 1
                # Fail on action #4 (the PUT resolve of d-con, after d-con's POST note succeeded)
                if call_idx == 4:
                    raise RuntimeError("502 Bad Gateway")
                return {"id": call_idx}

            with mock.patch.object(
                apply_verdicts.fetch_mr,
                "resolve_gitlab_config",
                return_value=("https://hamgit.ir/api/v4", "tok"),
            ):
                with self.assertRaises(apply_verdicts.PartialApplyError) as ctx:
                    apply_verdicts.apply_verdicts(
                        meta_path=meta_p,
                        result_path=res_p,
                        verdicts_path=verd_p,
                        plugin_version="2.10.0",
                        dry_run=False,
                        request_fn=flaky_request,
                    )

            progress = ctx.exception.progress
            self.assertEqual("verdict_actions", progress["stage"])
            self.assertFalse(progress["summary_posted"])
            self.assertEqual(3, len(progress["completed_actions"]))
            self.assertEqual("d-con", progress["failed_action"]["discussion_id"])
            self.assertEqual("PUT", progress["failed_action"]["method"])
            self.assertEqual(2, len(progress["remaining_actions"]))

    def test_fails_closed_before_any_gitlab_write_on_invalid_inputs(self) -> None:
        bad_verdict_cases = [
            ("missing_verdict", [{"discussion_id": "d-res", "verdict": "resolved", "explanation": "ok"}]),
            (
                "duplicate_verdict",
                [
                    {"discussion_id": "d-res", "verdict": "resolved", "explanation": "ok"},
                    {"discussion_id": "d-res", "verdict": "resolved", "explanation": "dup"},
                ],
            ),
            (
                "foreign_discussion_id",
                [{"discussion_id": "d-unknown", "verdict": "resolved", "explanation": "ok"}],
            ),
            (
                "disagreement_verdict_on_addressed",
                [
                    {"discussion_id": "d-res", "verdict": "conceded", "reply": "wrong kind"},
                    {"discussion_id": "d-ins", "verdict": "insufficient", "explanation": "ok"},
                    {"discussion_id": "d-con", "verdict": "conceded", "reply": "ok"},
                    {"discussion_id": "d-cnt", "verdict": "countered", "reply": "ok"},
                    {"discussion_id": "d-uns", "verdict": "unsure", "reply": "ok"},
                ],
            ),
            (
                "addressed_verdict_on_disagreement",
                [
                    {"discussion_id": "d-res", "verdict": "resolved", "explanation": "ok"},
                    {"discussion_id": "d-ins", "verdict": "insufficient", "explanation": "ok"},
                    {"discussion_id": "d-con", "verdict": "resolved", "explanation": "wrong kind"},
                    {"discussion_id": "d-cnt", "verdict": "countered", "reply": "ok"},
                    {"discussion_id": "d-uns", "verdict": "unsure", "reply": "ok"},
                ],
            ),
            (
                "non_string_explanation",
                [
                    {"discussion_id": "d-res", "verdict": "resolved", "explanation": ["not", "a", "str"]},
                    {"discussion_id": "d-ins", "verdict": "insufficient", "explanation": "ok"},
                    {"discussion_id": "d-con", "verdict": "conceded", "reply": "ok"},
                    {"discussion_id": "d-cnt", "verdict": "countered", "reply": "ok"},
                    {"discussion_id": "d-uns", "verdict": "unsure", "reply": "ok"},
                ],
            ),
            (
                "empty_reply_on_disagreement",
                [
                    {"discussion_id": "d-res", "verdict": "resolved", "explanation": "ok"},
                    {"discussion_id": "d-ins", "verdict": "insufficient", "explanation": "ok"},
                    {"discussion_id": "d-con", "verdict": "conceded", "reply": "   "},
                    {"discussion_id": "d-cnt", "verdict": "countered", "reply": "ok"},
                    {"discussion_id": "d-uns", "verdict": "unsure", "reply": "ok"},
                ],
            ),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meta_p = _sample_meta(root)
            res_p = _sample_result(root)

            for name, bad_verdicts in bad_verdict_cases:
                with self.subTest(case=name):
                    vp = _write_json(root / f"{name}.json", bad_verdicts)
                    spy = mock.MagicMock()
                    with self.assertRaises(ValueError):
                        apply_verdicts.apply_verdicts(
                            meta_path=meta_p, result_path=res_p, verdicts_path=vp, dry_run=False, request_fn=spy
                        )
                    spy.assert_not_called()

            # Mutually exclusive flags, negative untouched_only, and result count mismatch
            with self.assertRaises(ValueError):
                apply_verdicts.apply_verdicts(
                    meta_path=meta_p, result_path=res_p, verdicts_path=None, untouched_only=1, dry_run=True
                )
            with self.assertRaises(ValueError):
                apply_verdicts.apply_verdicts(
                    meta_path=meta_p, result_path=None, verdicts_path=None, untouched_only=-2, dry_run=True
                )
            bad_res = _write_json(
                root / "bad_res.json",
                {"addressed": [], "disagreements": [], "addressed_count": 0, "disagreement_count": 0, "untouched_count": 1, "total_unresolved": 9},
            )
            with self.assertRaises(ValueError):
                apply_verdicts.apply_verdicts(
                    meta_path=meta_p, result_path=bad_res, verdicts_path=_write_json(root / "empty.json", []), dry_run=True
                )

    def test_dry_run_works_offline_and_covers_all_footer_branches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meta_p = _sample_meta(root)

            # 1. All addressed footer
            r1 = _write_json(root / "r1.json", {"addressed": [{"discussion_id": "d1", "new_path": "a.py", "new_line": 1, "notes": []}], "disagreements": [], "addressed_count": 1, "disagreement_count": 0, "untouched_count": 0, "total_unresolved": 1})
            v1 = _write_json(root / "v1.json", [{"discussion_id": "d1", "verdict": "resolved", "explanation": "Fixed."}])
            with mock.patch.object(apply_verdicts.fetch_mr, "resolve_gitlab_config", side_effect=AssertionError("offline")):
                out1 = apply_verdicts.apply_verdicts(meta_path=meta_p, result_path=r1, verdicts_path=v1, plugin_version="2.10.0", dry_run=True)
            self.assertIn("All review threads are addressed.", out1["summary_body"])

            # 2. Insufficient footer (untouched == 0)
            v2 = _write_json(root / "v2.json", [{"discussion_id": "d1", "verdict": "insufficient", "explanation": "Still broken."}])
            out2 = apply_verdicts.apply_verdicts(meta_path=meta_p, result_path=r1, verdicts_path=v2, plugin_version="2.10.0", dry_run=True)
            self.assertIn("1 thread(s) need further attention.", out2["summary_body"])

            # 3. Open disagreement footer (untouched == 0, insufficient == 0)
            r3 = _write_json(root / "r3.json", {"addressed": [], "disagreements": [{"discussion_id": "d2", "new_path": "b.py", "new_line": 4, "notes": []}], "addressed_count": 0, "disagreement_count": 1, "untouched_count": 0, "total_unresolved": 1})
            v3 = _write_json(root / "v3.json", [{"discussion_id": "d2", "verdict": "countered", "reply": "Concern stands."}])
            out3 = apply_verdicts.apply_verdicts(meta_path=meta_p, result_path=r3, verdicts_path=v3, plugin_version="2.10.0", dry_run=True)
            self.assertIn("1 disagreement(s) replied — awaiting your decision.", out3["summary_body"])

            # 4. Untouched-only CLI entrypoint
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = apply_verdicts.main(["--meta", str(meta_p), "--untouched-only", "3", "--dry-run"])
            self.assertEqual(0, rc)
            cli_out = json.loads(buf.getvalue())
            self.assertEqual(0, cli_out["action_count"])
            self.assertEqual("skipped", cli_out["discovery_source"])
            self.assertIn("3 thread(s) still awaiting developer action", cli_out["summary_body"])
            self.assertIn("<details>", cli_out["summary_body"])
            self.assertIn("<summary>Run configuration</summary>", cli_out["summary_body"])

    def test_run_metadata_header_and_details_respect_runtime_without_defaulting_to_claude(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meta_p = _write_json(
                root / "mr_meta.json",
                {
                    "project_id": "22107",
                    "mr_iid": "158",
                    "web_url": "https://hamgit.ir/org/repo/-/merge_requests/158",
                    "diff_refs": {"head_sha": "abcdef1234567890"},
                },
            )
            r1 = _write_json(
                root / "r1.json",
                {
                    "addressed": [{"discussion_id": "d1", "new_path": "a.py", "new_line": 1, "notes": []}],
                    "disagreements": [],
                    "addressed_count": 1,
                    "disagreement_count": 0,
                    "untouched_count": 0,
                    "total_unresolved": 1,
                },
            )
            v1 = _write_json(
                root / "v1.json",
                [{"discussion_id": "d1", "verdict": "resolved", "explanation": "Fixed."}],
            )

            # 1. Explicit runtime (Antigravity) + cached discovery + commit SHA
            out_agy = apply_verdicts.apply_verdicts(
                meta_path=meta_p,
                result_path=r1,
                verdicts_path=v1,
                plugin_version="2.13.0",
                runtime="Antigravity",
                discovery_source="cached",
                environ={},
                dry_run=True,
            )
            body_agy = out_agy["summary_body"]
            self.assertEqual("Antigravity", out_agy["runtime"])
            self.assertEqual("abcdef12", out_agy["head_sha"])
            self.assertIn("· `Antigravity` · commit `abcdef12`", body_agy)
            self.assertIn("- **Discovery cache:** `cached`", body_agy)
            self.assertIn("`low: flash_lite` · `mid: flash` · `high: pro`", body_agy)

            # 2. Grok Build runtime maps to grok tiers in models.yml
            out_grok = apply_verdicts.apply_verdicts(
                meta_path=meta_p,
                result_path=r1,
                verdicts_path=v1,
                plugin_version="2.13.0",
                runtime="Grok Build",
                discovery_source="fresh",
                environ={},
                dry_run=True,
            )
            self.assertIn("`low: grok-4.7-low` · `mid: grok-4.7-medium` · `high: grok-4.7-high`", out_grok["summary_body"])

            # 3. CLAUDECODE env var detects Claude Code without explicit --runtime
            out_claude = apply_verdicts.apply_verdicts(
                meta_path=meta_p,
                result_path=r1,
                verdicts_path=v1,
                plugin_version="2.13.0",
                environ={"CLAUDECODE": "1"},
                dry_run=True,
            )
            self.assertEqual("Claude Code", out_claude["runtime"])
            self.assertIn("· `Claude Code` · commit `abcdef12`", out_claude["summary_body"])
            self.assertIn("`low: haiku` · `mid: sonnet` · `high: opus`", out_claude["summary_body"])

            # 4. No --runtime and no CLAUDECODE must report 'unknown' explicitly (never default to Claude Code)
            out_unknown = apply_verdicts.apply_verdicts(
                meta_path=meta_p,
                result_path=r1,
                verdicts_path=v1,
                plugin_version="2.13.0",
                environ={},
                dry_run=True,
            )
            self.assertEqual("unknown", out_unknown["runtime"])
            self.assertIn("· `unknown` · commit `abcdef12`", out_unknown["summary_body"])
            self.assertIn("- **Model tiers (`config/models.yml`):** unknown", out_unknown["summary_body"])
            self.assertNotIn("Claude Code", out_unknown["summary_body"])


if __name__ == "__main__":
    unittest.main()
