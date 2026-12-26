#!/usr/bin/env python3
"""Confidence-focused tests for scripts/fetch_mr.py."""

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


class UrlAndCredentialResolutionTests(unittest.TestCase):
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

    def test_resolve_gitlab_config_reads_codex_toml_and_respects_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            # Only Codex config present
            codex_cfg = home / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True)
            codex_cfg.write_text(
                '[mcp_servers."gitlab-mcp".env]\n'
                'GITLAB_API_URL = "https://hamgit.ir/api/v4"\n'
                'GITLAB_PERSONAL_ACCESS_TOKEN = "codex-token"\n',
                encoding="utf-8",
            )
            claude_cfg = home / ".claude" / ".mcp.json"
            claude_cfg.parent.mkdir(parents=True)
            claude_cfg.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "gitlab-mcp": {
                                "env": {
                                    "GITLAB_API_URL": "https://claude.example/api/v4",
                                    "GITLAB_PERSONAL_ACCESS_TOKEN": "claude-token",
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )

            # Codex wins over Claude when Antigravity config is absent
            api_base, token = fetch_mr.resolve_gitlab_config(home_dir=home, environ={})
            self.assertEqual("https://hamgit.ir/api/v4", api_base)
            self.assertEqual("codex-token", token)

            # Malformed Antigravity JSON falls through cleanly to Codex
            agy_cfg = home / ".gemini" / "config" / "mcp_config.json"
            agy_cfg.parent.mkdir(parents=True)
            agy_cfg.write_text("{not valid json", encoding="utf-8")
            api_base, token = fetch_mr.resolve_gitlab_config(home_dir=home, environ={})
            self.assertEqual("codex-token", token)

            # Valid Antigravity config wins over Codex
            agy_cfg.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "gitlab-mcp": {
                                "env": {
                                    "GITLAB_API_URL": "https://agy.example",
                                    "GITLAB_PERSONAL_ACCESS_TOKEN": "agy-token",
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            api_base, token = fetch_mr.resolve_gitlab_config(home_dir=home, environ={})
            self.assertEqual("https://agy.example/api/v4", api_base)
            self.assertEqual("agy-token", token)

            # Explicit env vars win over all config files
            api_base, token = fetch_mr.resolve_gitlab_config(
                home_dir=home,
                environ={
                    "GITLAB_PERSONAL_ACCESS_TOKEN": "env-token",
                    "GITLAB_API_URL": "https://env.example/api/v4/",
                },
            )
            self.assertEqual("https://env.example/api/v4", api_base)
            self.assertEqual("env-token", token)

    def test_resolve_gitlab_config_reads_grok_cursor_mcp_json_last(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cursor_cfg = home / ".cursor" / "mcp.json"
            cursor_cfg.parent.mkdir(parents=True)
            cursor_cfg.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "gitlab-mcp": {
                                "env": {
                                    "GITLAB_API_URL": "https://hamgit.ir/api/v4",
                                    "GITLAB_PERSONAL_ACCESS_TOKEN": "grok-token",
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            api_base, token = fetch_mr.resolve_gitlab_config(home_dir=home, environ={})
            self.assertEqual("https://hamgit.ir/api/v4", api_base)
            self.assertEqual("grok-token", token)

            agy_cfg = home / ".gemini" / "config" / "mcp_config.json"
            agy_cfg.parent.mkdir(parents=True)
            agy_cfg.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "gitlab-mcp": {
                                "env": {
                                    "GITLAB_API_URL": "https://agy.example",
                                    "GITLAB_PERSONAL_ACCESS_TOKEN": "agy-token",
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            api_base, token = fetch_mr.resolve_gitlab_config(home_dir=home, environ={})
            self.assertEqual("https://agy.example/api/v4", api_base)
            self.assertEqual("agy-token", token)

    def test_resolve_gitlab_config_fails_closed_without_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError) as ctx:
                fetch_mr.resolve_gitlab_config(
                    mr_url="https://hamgit.ir/org/repo/-/merge_requests/1",
                    home_dir=Path(tmp),
                    environ={},
                )
            self.assertIn("GITLAB_PERSONAL_ACCESS_TOKEN", str(ctx.exception))


class GitLabApiHelperTests(unittest.TestCase):
    def test_fetch_mr_metadata_url_encodes_nested_project_path(self) -> None:
        calls: list[str] = []

        def fake_get(api_base, token, endpoint, params=None, timeout=30):
            calls.append(endpoint)
            return (
                {
                    "project_id": 16208,
                    "iid": 105,
                    "title": "Fix auth",
                    "state": "opened",
                    "web_url": "https://hamgit.ir/behtarino/front-end/app/-/merge_requests/105",
                    "author": {"username": "dev.x", "name": "Dev X"},
                    "source_branch": "fix/auth",
                    "target_branch": "main",
                    "description": "Details",
                    "labels": ["bug"],
                    "diff_refs": {
                        "base_sha": "1" * 40,
                        "head_sha": "2" * 40,
                        "start_sha": "3" * 40,
                    },
                },
                {},
            )

        with mock.patch.object(fetch_mr, "gitlab_get", side_effect=fake_get):
            meta = fetch_mr.fetch_mr_metadata(
                "https://hamgit.ir/api/v4",
                "tok",
                "behtarino/front-end/app",
                "105",
            )

        self.assertEqual(
            ["projects/behtarino%2Ffront-end%2Fapp/merge_requests/105"], calls
        )
        self.assertEqual("16208", meta["project_id"])
        self.assertEqual("105", meta["mr_iid"])
        self.assertEqual("2" * 40, meta["diff_refs"]["head_sha"])

    def test_fetch_all_discussions_paginates_via_x_next_page(self) -> None:
        pages_requested: list[int] = []

        def fake_get(api_base, token, endpoint, params=None, timeout=30):
            page = int((params or {})["page"])
            pages_requested.append(page)
            if page == 1:
                return ([{"id": "d1"}], {"x-next-page": "2"})
            return ([{"id": "d2"}], {"x-next-page": ""})

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(fetch_mr, "gitlab_get", side_effect=fake_get):
                paths = fetch_mr.fetch_all_discussions(
                    "https://hamgit.ir/api/v4", "tok", "123", "45", Path(tmp)
                )
            self.assertEqual([1, 2], pages_requested)
            self.assertEqual(["page_1.json", "page_2.json"], [p.name for p in paths])
            self.assertEqual([{"id": "d1"}], json.loads(paths[0].read_text()))
            self.assertEqual([{"id": "d2"}], json.loads(paths[1].read_text()))


class ExtractGitDiffAndCommandTests(unittest.TestCase):
    def _init_repo(self, root: Path) -> None:
        _git(root, "init", "-b", "main")
        _git(root, "config", "user.email", "dev@example.com")
        _git(root, "config", "user.name", "Dev")
        (root / "a.py").write_text("x = 1\n", encoding="utf-8")
        (root / "b.py").write_text("y = 2\n", encoding="utf-8")
        (root / "drop.py").write_text("remove_me = True\n", encoding="utf-8")
        (root / "swap.txt").write_text("plain file\n", encoding="utf-8")
        _git(root, "add", ".")
        _git(root, "commit", "-m", "initial")

    def test_extract_git_diff_handles_modify_rename_add_delete_typechange_and_excludes_merge_noise(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            self._init_repo(repo)
            base_sha = _git(repo, "rev-parse", "HEAD").strip()

            # Feature branch: modify, rename, add, delete, type-change (file -> symlink), lockfile
            _git(repo, "checkout", "-b", "feat/demo")
            (repo / "a.py").write_text("x = 10\n", encoding="utf-8")
            _git(repo, "mv", "b.py", "b_renamed.py")
            (repo / "drop.py").unlink()
            (repo / "swap.txt").unlink()
            os.symlink("a.py", repo / "swap.txt")
            (repo / "package-lock.json").write_text('{"lockfileVersion": 3}\n', encoding="utf-8")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "feat: author changes")

            # Advance main with unrelated commit and merge it into feat/demo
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
            self.assertEqual(
                {"a.py", "b_renamed.py", "drop.py", "swap.txt", "package-lock.json"},
                paths,
            )
            self.assertNotIn("unrelated.py", paths)
            self.assertIn("diff --git a/a.py b/a.py", full_patch)

            summary, added, deleted = fetch_mr.summarize_changed_files(changed_files)
            by_path = {s["new_path"]: s for s in summary}
            self.assertEqual("modified", by_path["a.py"]["status"])
            self.assertEqual("renamed", by_path["b_renamed.py"]["status"])
            self.assertEqual("deleted", by_path["drop.py"]["status"])
            self.assertTrue(by_path["package-lock.json"].get("is_lockfile"))
            self.assertGreater(added, 0)
            self.assertGreater(deleted, 0)

    def test_fetch_review_fails_closed_without_api_fallback_and_succeeds_with_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            non_repo = Path(tmp) / "not-a-repo"
            non_repo.mkdir()
            fake_meta = {
                "project_id": "99",
                "mr_iid": "12",
                "project_path": "org/repo",
                "title": "MR",
                "state": "merged",
                "web_url": "https://hamgit.ir/org/repo/-/merge_requests/12",
                "author": {"username": "dev", "name": "Dev"},
                "source_branch": "feat/gone",
                "target_branch": "main",
                "description": "",
                "labels": [],
                "diff_refs": {"base_sha": "a" * 40, "head_sha": "b" * 40, "start_sha": "c" * 40},
            }
            api_diffs = [
                {"new_path": "keep.py", "old_path": "keep.py", "new_file": False, "deleted_file": False, "diff": "@@ -1 +1 @@\n-a\n+b\n"},
                {"new_path": "skip.py", "old_path": "skip.py", "new_file": False, "deleted_file": False, "diff": "@@ -1 +1 @@\n-x\n+y\n"},
            ]

            with (
                mock.patch.object(fetch_mr, "resolve_gitlab_config", return_value=("https://hamgit.ir/api/v4", "tok")),
                mock.patch.object(fetch_mr, "fetch_mr_metadata", return_value=fake_meta),
                mock.patch.object(fetch_mr, "fetch_api_diffs", return_value=api_diffs) as mock_api_diffs,
            ):
                # Without --allow-api-diff-fallback: must fail closed and never call API diffs
                args_strict = mock.MagicMock(
                    mr_url="https://hamgit.ir/org/repo/-/merge_requests/12",
                    repo_dir=str(non_repo),
                    out_dir=str(Path(tmp) / "out1"),
                    skip_fetch=True,
                    allow_api_diff_fallback=False,
                    file_filter=None,
                )
                with self.assertRaises(RuntimeError):
                    fetch_mr.cmd_fetch_review(args_strict)
                mock_api_diffs.assert_not_called()

                # With --allow-api-diff-fallback + --file-filter: succeeds and filters
                args_fb = mock.MagicMock(
                    mr_url="https://hamgit.ir/org/repo/-/merge_requests/12",
                    repo_dir=str(non_repo),
                    out_dir=str(Path(tmp) / "out2"),
                    skip_fetch=True,
                    allow_api_diff_fallback=True,
                    file_filter=["keep.py"],
                )
                out = fetch_mr.cmd_fetch_review(args_fb)
                self.assertEqual("gitlab-api", out["diff_source"])
                self.assertEqual(1, out["total_files"])
                self.assertEqual("keep.py", out["changed_files_summary"][0]["new_path"])

    def test_fetch_followup_suppresses_inline_worksheet_when_large(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "run"
            fake_meta = {
                "project_id": "123",
                "mr_iid": "45",
                "project_path": "org/repo",
                "title": "Large MR",
                "state": "opened",
                "web_url": "https://hamgit.ir/org/repo/-/merge_requests/45",
                "author": {"username": "dev.user", "name": "Dev User"},
                "source_branch": "feat/x",
                "target_branch": "main",
                "description": "Desc",
                "labels": [],
                "diff_refs": {"base_sha": "a" * 40, "head_sha": "b" * 40, "start_sha": "c" * 40},
            }
            # 18 threads with developer replies -> exceeds 15-item inline cap
            fake_discussions = [
                {
                    "id": f"disc-{i}",
                    "individual_note": False,
                    "notes": [
                        {
                            "author": {"username": "reviewer"},
                            "body": f"> SubAgent: SecuSissy\nConcern {i}",
                            "resolvable": True,
                            "resolved": False,
                            "system": False,
                            "position": {"new_path": f"app_{i}.py", "new_line": 10},
                        },
                        {
                            "author": {"username": "dev.user"},
                            "body": f"Fixed {i}",
                            "resolvable": True,
                            "resolved": False,
                            "system": False,
                        },
                    ],
                }
                for i in range(18)
            ]

            with (
                mock.patch.object(fetch_mr, "resolve_gitlab_config", return_value=("https://hamgit.ir/api/v4", "tok")),
                mock.patch.object(fetch_mr, "fetch_mr_metadata", return_value=fake_meta),
                mock.patch.object(fetch_mr, "gitlab_get", return_value=(fake_discussions, {"x-next-page": ""})),
            ):
                args = mock.MagicMock(
                    mr_url="https://hamgit.ir/org/repo/-/merge_requests/45",
                    out_dir=str(out_dir),
                )
                out = fetch_mr.cmd_fetch_followup(args)

            self.assertEqual(18, out["to_classify_count"])
            self.assertFalse(out["worksheet_inline"])
            self.assertNotIn("worksheet", out)
            disk_ws = json.loads(Path(out["worksheet_path"]).read_text(encoding="utf-8"))
            self.assertEqual(18, len(disk_ws["worksheet"]))

    def test_resolve_repo_dir_finds_matching_child_repo_and_skips_worktrees(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "reval-admin"
            workspace.mkdir()

            # Create two child repos + a .worktrees copy that must be skipped
            host_repo = workspace / "host"
            host_repo.mkdir()
            self._init_repo(host_repo)
            _git(host_repo, "remote", "add", "origin", "git@hamgit.ir:behtarino/front-end/Behtarino/admin/reval/host.git")

            beh_repo = workspace / "behtarino"
            beh_repo.mkdir()
            self._init_repo(beh_repo)
            _git(beh_repo, "remote", "add", "origin", "https://hamgit.ir/behtarino/front-end/Behtarino/admin/reval/behtarino.git")

            wt_copy = workspace / ".worktrees" / "host-copy"
            wt_copy.mkdir(parents=True)
            self._init_repo(wt_copy)
            _git(wt_copy, "remote", "add", "origin", "git@hamgit.ir:behtarino/front-end/Behtarino/admin/reval/host.git")

            # From non-git parent workspace, resolves exact child repo by remote URL (case-insensitive)
            resolved_host = fetch_mr.resolve_repo_dir(
                workspace, "hamgit.ir", "behtarino/front-end/behtarino/admin/reval/host"
            )
            self.assertEqual(host_repo.resolve(), resolved_host)

            resolved_beh = fetch_mr.resolve_repo_dir(
                workspace, "hamgit.ir", "behtarino/front-end/Behtarino/admin/reval/behtarino"
            )
            self.assertEqual(beh_repo.resolve(), resolved_beh)

            # Fails closed when no child repo matches
            with self.assertRaises(RuntimeError):
                fetch_mr.resolve_repo_dir(workspace, "hamgit.ir", "behtarino/nonexistent/repo")


class PickerTitleTests(unittest.TestCase):
    def test_format_picker_title_normalizes_truncates_and_escapes_pango(self) -> None:
        self.assertEqual(
            "Fix <Input> & <Select> \"$USER\" `cmd`",
            fetch_mr.format_picker_title('  Fix  <Input>\n& <Select>   "$USER" `cmd`  '),
        )
        self.assertEqual(
            "Fix &lt;Input&gt; &amp; &lt;Select&gt; \"$USER\" `cmd`",
            fetch_mr.format_picker_title(
                '  Fix  <Input>\n& <Select>   "$USER" `cmd`  ',
                pango=True,
            ),
        )
        long_title = "feat: " + "a" * 120
        truncated = fetch_mr.format_picker_title(long_title, max_len=40)
        self.assertLessEqual(len(truncated), 40)
        self.assertTrue(truncated.endswith("..."))
        self.assertEqual("", fetch_mr.format_picker_title(None))
        self.assertEqual("", fetch_mr.format_picker_title("   \n\t  "))

    def test_picker_title_cli_reads_mr_data_and_handles_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mr_data = Path(tmp) / "mr_data.json"
            mr_data.write_text(
                json.dumps({"title": "Fix A & B <tag>"}),
                encoding="utf-8",
            )
            pango = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "fetch_mr.py"),
                    "picker-title",
                    "--mr-data",
                    str(mr_data),
                    "--pango",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual("Fix A &amp; B &lt;tag&gt;\n", pango.stdout)

            plain = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "fetch_mr.py"),
                    "picker-title",
                    "--mr-data",
                    str(mr_data),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual("Fix A & B <tag>\n", plain.stdout)

            missing = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_DIR / "fetch_mr.py"),
                    "picker-title",
                    "--mr-data",
                    str(Path(tmp) / "does-not-exist.json"),
                    "--pango",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual("\n", missing.stdout)


if __name__ == "__main__":
    unittest.main()
