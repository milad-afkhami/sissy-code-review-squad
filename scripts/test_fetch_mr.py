#!/usr/bin/env python3
"""Unit tests for scripts/fetch_mr.py."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import fetch_mr  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args],
        stderr=subprocess.PIPE,
    ).decode("utf-8")


class FetchMrUrlAndConfigTests(unittest.TestCase):
    def test_parse_mr_url_variants(self) -> None:
        cases = [
            (
                "https://hamgit.ir/behtarino/front-end/Behtarino/back-office/-/merge_requests/105",
                ("hamgit.ir", "behtarino/front-end/Behtarino/back-office", "105"),
            ),
            (
                "https://gitlab.com/org/repo/-/merge_requests/42/diffs#note_999",
                ("gitlab.com", "org/repo", "42"),
            ),
            (
                "https://hamgit.ir/org/repo/merge_requests/7?tab=overview",
                ("hamgit.ir", "org/repo", "7"),
            ),
        ]
        for url, expected in cases:
            with self.subTest(url=url):
                parsed = fetch_mr.parse_mr_url(url)
                self.assertEqual(
                    expected,
                    (parsed["host"], parsed["project_path"], parsed["mr_iid"]),
                )

    def test_parse_mr_url_rejects_invalid(self) -> None:
        with self.assertRaises(ValueError):
            fetch_mr.parse_mr_url("https://hamgit.ir/org/repo/issues/12")

    def test_normalize_api_base_avoids_double_api_v4(self) -> None:
        self.assertEqual(
            "https://hamgit.ir/api/v4",
            fetch_mr._normalize_api_base("https://hamgit.ir/api/v4/"),
        )
        self.assertEqual(
            "https://hamgit.ir/api/v4",
            fetch_mr._normalize_api_base("https://hamgit.ir"),
        )


class ExtractGitDiffTests(unittest.TestCase):
    def _init_repo(self, root: Path) -> None:
        _git(root, "init", "-b", "main")
        _git(root, "config", "user.email", "dev@example.com")
        _git(root, "config", "user.name", "Dev")
        (root / "a.py").write_text("x = 1\n", encoding="utf-8")
        (root / "b.py").write_text("y = 2\n", encoding="utf-8")
        (root / "keep.py").write_text("z = 3\n", encoding="utf-8")
        _git(root, "add", ".")
        _git(root, "commit", "-m", "initial")

    def test_extract_git_diff_excludes_merge_only_noise_and_handles_renames_and_deletes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            self._init_repo(repo)
            base_sha = _git(repo, "rev-parse", "HEAD").strip()

            # Feature branch: modify a.py, rename b.py -> b_renamed.py, add c.py
            _git(repo, "checkout", "-b", "feat/demo")
            (repo / "a.py").write_text("x = 10\n", encoding="utf-8")
            _git(repo, "mv", "b.py", "b_renamed.py")
            (repo / "c.py").write_text("new = True\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "feat: author changes")

            # Advance main with an unrelated file and merge it into feat/demo
            _git(repo, "checkout", "main")
            (repo / "unrelated.py").write_text("noise = 1\n", encoding="utf-8")
            _git(repo, "add", "unrelated.py")
            _git(repo, "commit", "-m", "chore: unrelated main commit")
            start_sha = _git(repo, "rev-parse", "HEAD").strip()

            _git(repo, "checkout", "feat/demo")
            _git(repo, "merge", "--no-ff", "main", "-m", "Merge main into feat/demo")
            head_sha = _git(repo, "rev-parse", "HEAD").strip()

            meta = {
                "source_branch": "feat/demo",
                "target_branch": "main",
                "diff_refs": {
                    "base_sha": base_sha,
                    "head_sha": head_sha,
                    "start_sha": start_sha,
                },
            }
            changed_files, full_patch = fetch_mr.extract_git_diff(
                repo, meta, skip_fetch=True
            )
            paths = {c["new_path"] for c in changed_files}
            self.assertEqual({"a.py", "b_renamed.py", "c.py"}, paths)
            self.assertNotIn("unrelated.py", paths)
            self.assertIn("diff --git a/a.py b/a.py", full_patch)

            summary, added, deleted = fetch_mr.summarize_changed_files(changed_files)
            by_path = {s["new_path"]: s for s in summary}
            self.assertEqual("modified", by_path["a.py"]["status"])
            self.assertEqual("renamed", by_path["b_renamed.py"]["status"])
            self.assertEqual("added", by_path["c.py"]["status"])
            self.assertGreater(added, 0)
            self.assertGreater(deleted, 0)

    def test_fetch_followup_writes_artifacts_and_preps_worksheet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "run"
            fake_meta = {
                "project_id": "123",
                "mr_iid": "45",
                "project_path": "org/repo",
                "title": "Test MR",
                "state": "opened",
                "web_url": "https://hamgit.ir/org/repo/-/merge_requests/45",
                "author": {"username": "dev.user", "name": "Dev User"},
                "source_branch": "feat/x",
                "target_branch": "main",
                "description": "Desc",
                "labels": [],
                "diff_refs": {
                    "base_sha": "a" * 40,
                    "head_sha": "b" * 40,
                    "start_sha": "c" * 40,
                },
            }
            fake_discussions = [
                {
                    "id": "disc-1",
                    "individual_note": False,
                    "notes": [
                        {
                            "author": {"username": "reviewer"},
                            "body": "> SubAgent: SecuSissy\nFix auth",
                            "resolvable": True,
                            "resolved": False,
                            "system": False,
                            "position": {"new_path": "app.py", "new_line": 10},
                        },
                        {
                            "author": {"username": "dev.user"},
                            "body": "Fixed in latest commit",
                            "resolvable": True,
                            "resolved": False,
                            "system": False,
                        },
                    ],
                },
                {
                    "id": "disc-2",
                    "individual_note": False,
                    "notes": [
                        {
                            "author": {"username": "reviewer"},
                            "body": "> SubAgent: KISS Sissy\nRename var",
                            "resolvable": True,
                            "resolved": False,
                            "system": False,
                            "position": {"new_path": "app.py", "new_line": 20},
                        }
                    ],
                },
            ]

            with (
                mock.patch.object(
                    fetch_mr, "resolve_gitlab_config", return_value=("https://hamgit.ir/api/v4", "tok")
                ),
                mock.patch.object(fetch_mr, "fetch_mr_metadata", return_value=fake_meta),
                mock.patch.object(
                    fetch_mr,
                    "gitlab_get",
                    return_value=(fake_discussions, {"x-next-page": ""}),
                ),
            ):
                args = mock.MagicMock(
                    mr_url="https://hamgit.ir/org/repo/-/merge_requests/45",
                    out_dir=str(out_dir),
                )
                out = fetch_mr.cmd_fetch_followup(args)

            self.assertEqual(2, out["total_unresolved"])
            self.assertEqual(1, out["untouched_count"])
            self.assertEqual(1, out["to_classify_count"])
            self.assertTrue(out["worksheet_inline"])
            self.assertEqual("disc-1", out["worksheet"][0]["discussion_id"])
            self.assertTrue((out_dir / "mr_meta.json").is_file())
            self.assertTrue((out_dir / "filtered.json").is_file())
            self.assertTrue((out_dir / "worksheet.json").is_file())


if __name__ == "__main__":
    unittest.main()
