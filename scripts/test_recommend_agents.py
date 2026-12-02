#!/usr/bin/env python3
"""Unit and contract tests for MR-based agent recommendations in /sissy-squad."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import recommend_agents  # noqa: E402


def _extract_sissy_picker_block() -> str:
    body = (ROOT / "commands/sissy-squad.md").read_text(encoding="utf-8")
    marker = "**3c. Show the picker and write the config in ONE bash block**"
    assert marker in body, f"missing marker: {marker}"
    match = re.search(r"```bash\n(.*?)\n```", body.split(marker, 1)[1], re.DOTALL)
    assert match is not None, "missing zenity picker bash block"
    return match.group(1)


class RecommendAgentsTests(unittest.TestCase):
    def test_all_eleven_agents_always_present_in_canonical_order(self) -> None:
        result = recommend_agents.recommend_agents({"changed_files": []})
        self.assertEqual(
            list(recommend_agents.AGENT_ORDER),
            list(result["agents"].keys()),
        )
        self.assertEqual([], result["recommended"])
        self.assertIn("No MR file changes detected", result["summary"])

    def test_react_typescript_ui_component_mr(self) -> None:
        payload = {
            "title": "feat: add user profile form",
            "description": "Implements the editable profile form with validation and unit tests.",
            "source_branch": "feat/BEH-412-profile-form",
            "labels": ["frontend"],
            "changed_files": [
                {
                    "new_path": "src/components/ProfileForm.tsx",
                    "old_path": "src/components/ProfileForm.tsx",
                    "new_file": True,
                    "deleted_file": False,
                    "diff": (
                        "@@ -0,0 +1,12 @@\n"
                        "+import { useState } from 'react';\n"
                        "+export function ProfileForm() {\n"
                        "+  const [name, setName] = useState('');\n"
                        "+  return <form className=\"flex gap-4 rtl:flex-row-reverse\"><label htmlFor=\"n\">Name</label><input id=\"n\" /></form>;\n"
                        "+}\n"
                    ),
                },
                {
                    "new_path": "src/components/ProfileForm.test.tsx",
                    "old_path": "src/components/ProfileForm.test.tsx",
                    "new_file": True,
                    "deleted_file": False,
                    "diff": "@@ -0,0 +1,5 @@\n+test('submits profile', () => {});\n",
                },
            ],
        }
        result = recommend_agents.recommend_agents(payload)
        rec = set(result["recommended"])
        self.assertTrue(
            {"accessibility", "performance", "styling", "code-quality", "react", "typescript", "qa", "test-confidence"}
            <= rec,
            rec,
        )
        self.assertNotIn("seo", rec)
        self.assertNotIn("security", rec)
        self.assertNotIn("git", rec)
        self.assertEqual(recommend_agents.BADGE_RECOMMENDED, result["agents"]["react"]["badge"])
        self.assertEqual(recommend_agents.BADGE_NOT_RECOMMENDED, result["agents"]["seo"]["badge"])

    def test_pure_typescript_utility_excludes_ui_agents(self) -> None:
        payload = {
            "title": "refactor: extract currency formatting helper",
            "description": "Extracts shared currency formatting helpers for invoice totals.",
            "changed_files": [
                {
                    "new_path": "src/utils/currency.ts",
                    "old_path": "src/utils/currency.ts",
                    "new_file": False,
                    "deleted_file": False,
                    "diff": "@@ -1,3 +1,6 @@\n+export function formatRial(amount: number): string {\n+  return `${amount.toLocaleString()} IRR`;\n+}\n",
                }
            ],
        }
        result = recommend_agents.recommend_agents(payload)
        rec = set(result["recommended"])
        self.assertEqual({"code-quality", "typescript", "qa", "test-confidence"}, rec)
        for excluded in ("accessibility", "security", "performance", "seo", "styling", "react", "git"):
            self.assertNotIn(excluded, rec)

    def test_pure_css_styling_mr(self) -> None:
        payload = {
            "title": "fix: adjust RTL padding on cards",
            "description": "Updates logical padding utilities for RTL card spacing.",
            "changed_files": [
                {
                    "new_path": "src/styles/cards.css",
                    "old_path": "src/styles/cards.css",
                    "new_file": False,
                    "deleted_file": False,
                    "diff": "@@ -1,3 +1,3 @@\n-.card { padding-left: 16px; }\n+.card { padding-inline-start: 16px; }\n",
                }
            ],
        }
        result = recommend_agents.recommend_agents(payload)
        self.assertEqual(["styling"], result["recommended"])

    def test_nextjs_public_page_and_sitemap_recommends_seo(self) -> None:
        payload = {
            "title": "feat: add pricing landing page",
            "description": "Adds public pricing page with metadata and sitemap entry.",
            "changed_files": [
                {
                    "new_path": "src/app/pricing/page.tsx",
                    "old_path": "src/app/pricing/page.tsx",
                    "new_file": True,
                    "deleted_file": False,
                    "diff": (
                        "@@ -0,0 +1,6 @@\n"
                        "+export const metadata = { title: 'Pricing' };\n"
                        "+export default function PricingPage() { return <main><h1>Pricing</h1></main>; }\n"
                    ),
                },
                {
                    "new_path": "src/app/sitemap.ts",
                    "old_path": "src/app/sitemap.ts",
                    "new_file": False,
                    "deleted_file": False,
                    "diff": "@@ -1,2 +1,3 @@\n+  { url: 'https://example.com/pricing' },\n",
                },
            ],
        }
        result = recommend_agents.recommend_agents(payload)
        rec = set(result["recommended"])
        self.assertIn("seo", rec)
        self.assertIn("accessibility", rec)
        self.assertIn("react", rec)
        self.assertIn("typescript", rec)

    def test_python_backend_script_excludes_frontend_agents(self) -> None:
        payload = {
            "title": "feat: add discussion classifier helper",
            "description": "Deterministic discussion filtering and unit tests for follow-up review.",
            "changed_files": [
                {
                    "new_path": "app/scripts/classify_discussions.py",
                    "old_path": "app/scripts/classify_discussions.py",
                    "new_file": False,
                    "deleted_file": False,
                    "diff": "@@ -1,2 +1,4 @@\n+def filter_threads(items):\n+    return [i for i in items if not i.get('resolved')]\n",
                },
                {
                    "new_path": "app/scripts/test_classify_discussions.py",
                    "old_path": "app/scripts/test_classify_discussions.py",
                    "new_file": False,
                    "deleted_file": False,
                    "diff": "@@ -1,2 +1,3 @@\n+def test_filter(): assert True\n",
                },
            ],
        }
        result = recommend_agents.recommend_agents(payload)
        rec = set(result["recommended"])
        self.assertEqual({"security", "code-quality", "qa", "test-confidence"}, rec)
        self.assertNotIn("performance", rec)
        self.assertNotIn("react", rec)
        self.assertNotIn("typescript", rec)
        self.assertNotIn("accessibility", rec)

    def test_docs_only_mr_recommends_none(self) -> None:
        payload = {
            "title": "docs: update installation guide",
            "description": "Clarifies prerequisites and plugin setup.",
            "changed_files": [
                {"new_path": "README.md", "diff": "@@ -1 +1 @@\n+Updated docs\n"},
                {"new_path": "docs/installation.md", "diff": "@@ -1 +1 @@\n+More info\n"},
            ],
        }
        result = recommend_agents.recommend_agents(payload)
        self.assertEqual([], result["recommended"])
        self.assertIn("None strongly indicated", result["summary"])

    def test_security_signals_from_diff_and_metadata(self) -> None:
        payload = {
            "title": "fix: render rich announcement banner",
            "description": "Renders HTML announcement content from CMS response.",
            "changed_files": [
                {
                    "new_path": "src/utils/renderBanner.ts",
                    "diff": "@@ -1 +1 @@\n+element.innerHTML = payload.html;\n",
                }
            ],
        }
        result = recommend_agents.recommend_agents(payload)
        self.assertIn("security", result["recommended"])

    def test_git_signals_for_large_mr_missing_description_and_debug_added_only(self) -> None:
        # Removing console.log should NOT trigger git debug warning
        removed_debug = recommend_agents.recommend_agents(
            {
                "title": "chore: remove leftover debug log",
                "description": "Cleans up temporary console.log from previous debugging.",
                "changed_files": [
                    {
                        "new_path": "src/utils/math.ts",
                        "diff": "@@ -1,2 +1,1 @@\n-console.log('debug');\n export const x = 1;\n",
                    }
                ],
            }
        )
        self.assertNotIn("git", removed_debug["recommended"])

        # Adding console.log SHOULD trigger git
        added_debug = recommend_agents.recommend_agents(
            {
                "title": "chore: tweak math",
                "description": "Small update to math helper with enough description.",
                "changed_files": [
                    {
                        "new_path": "src/utils/math.ts",
                        "diff": "@@ -1 +1,2 @@\n+console.log('debug');\n",
                    }
                ],
            }
        )
        self.assertIn("git", added_debug["recommended"])

        # Missing description on code MR triggers git
        missing_desc = recommend_agents.recommend_agents(
            {
                "title": "update",
                "description": "   ",
                "changed_files": [{"new_path": "src/utils/math.ts", "diff": ""}],
            }
        )
        self.assertIn("git", missing_desc["recommended"])

        # 10+ changed files triggers git
        large_mr = recommend_agents.recommend_agents(
            {
                "title": "refactor: rename docs",
                "description": "Renames documentation files across folders.",
                "changed_files": [{"new_path": f"docs/file-{i}.md"} for i in range(10)],
            }
        )
        self.assertIn("git", large_mr["recommended"])

    def test_deleted_file_falls_back_to_old_path(self) -> None:
        result = recommend_agents.recommend_agents(
            {
                "changed_files": [
                    {
                        "new_path": "/dev/null",
                        "old_path": "src/styles/legacy.scss",
                        "deleted_file": True,
                        "diff": "",
                    }
                ]
            }
        )
        self.assertEqual(["styling"], result["recommended"])
        self.assertEqual(1, result["changed_file_count"])

    def test_dev_null_variants_are_ignored_and_fallback_works(self) -> None:
        result = recommend_agents.recommend_agents(
            {
                "changed_files": [
                    None,
                    123,
                    "",
                    " /dev/null ",
                    {"new_path": " /dev/null ", "old_path": "/dev/null"},
                    {"new_path": " /dev/null ", "old_path": "src/styles/theme.css"},
                ]
            }
        )
        self.assertEqual(1, result["changed_file_count"])
        self.assertEqual(["styling"], result["recommended"])

    def test_root_dotfiles_preserve_leading_dot_for_git_and_security(self) -> None:
        cases = [
            (".gitignore", {"git"}, set()),
            ("./.gitignore", {"git"}, set()),
            (".env", {"security", "git"}, set()),
            (".env.local", {"security", "git"}, set()),
            ("./.env.production", {"security", "git"}, set()),
            (".gitlab-ci.yml", {"security", "git"}, set()),
            (".github/workflows/ci.yml", {"security", "git"}, set()),
        ]
        for path, must_include, must_exclude in cases:
            with self.subTest(path=path):
                result = recommend_agents.recommend_agents({"changed_files": [path]})
                rec = set(result["recommended"])
                self.assertTrue(must_include <= rec, f"{path}: got {rec}")
                self.assertTrue(rec.isdisjoint(must_exclude), f"{path}: got {rec}")

    def test_camelcase_security_filenames_match_without_false_positives(self) -> None:
        for path in (
            "src/components/LoginForm.tsx",
            "src/providers/AuthProvider.tsx",
            "src/hooks/useAuth.ts",
            "src/services/TokenService.ts",
            "src/components/SignInModal.tsx",
        ):
            with self.subTest(should_match=path):
                result = recommend_agents.recommend_agents({"changed_files": [path]})
                self.assertIn("security", result["recommended"])

        for path in ("src/utils/author.ts", "src/utils/designing.ts"):
            with self.subTest(should_not_match=path):
                result = recommend_agents.recommend_agents({"changed_files": [path]})
                self.assertNotIn("security", result["recommended"])

    def test_docs_and_test_only_mrs_do_not_falsely_trigger_security_or_meta_agents(self) -> None:
        docs_result = recommend_agents.recommend_agents(
            {
                "title": "docs: document login flow, caching, SEO, and styling",
                "description": "Updates architecture guides for auth, performance, and theme.",
                "changed_files": [
                    {"new_path": "docs/security.md", "diff": "+# Security guide\n"},
                    {"new_path": "README.md", "diff": "+Updated docs\n"},
                ],
            }
        )
        self.assertEqual([], docs_result["recommended"])

        test_only_auth = recommend_agents.recommend_agents(
            {
                "title": "test: cover login helper edge cases",
                "description": "Adds unit tests for login helper.",
                "changed_files": [
                    {
                        "new_path": "src/auth/__tests__/login.test.ts",
                        "diff": "+test('validates input', () => {});\n",
                    }
                ],
            }
        )
        self.assertNotIn("security", test_only_auth["recommended"])
        self.assertIn("test-confidence", test_only_auth["recommended"])

    def test_sanitize_zenity_text_escapes_pango_and_shell_chars(self) -> None:
        raw = 'A & B <tag> "quoted" `cmd` $HOME \\path\nline2'
        sanitized = recommend_agents.sanitize_zenity_text(raw)
        self.assertNotIn("<tag>", sanitized)
        self.assertIn("&amp;", sanitized)
        self.assertIn("&lt;tag&gt;", sanitized)
        self.assertNotIn('"', sanitized)
        self.assertNotIn("`", sanitized)
        self.assertNotIn("$", sanitized)
        self.assertNotIn("\\", sanitized)
        self.assertNotIn("\n", sanitized)

    def test_cli_input_file_stdin_files_and_malformed_json(self) -> None:
        script = str(SCRIPTS_DIR / "recommend_agents.py")

        # --files mode
        completed = subprocess.run(
            [sys.executable, script, "--files", "src/utils/math.ts"],
            check=True,
            capture_output=True,
            text=True,
        )
        data = json.loads(completed.stdout)
        self.assertIn("typescript", data["recommended"])
        self.assertNotIn("react", data["recommended"])

        # --input file mode
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mr.json"
            path.write_text(
                json.dumps({"changed_files": [{"new_path": "styles/main.css"}]}),
                encoding="utf-8",
            )
            completed = subprocess.run(
                [sys.executable, script, "--input", str(path)],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(["styling"], json.loads(completed.stdout)["recommended"])

        # stdin mode (empty stdin -> graceful empty result)
        completed = subprocess.run(
            [sys.executable, script],
            input="",
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertEqual([], json.loads(completed.stdout)["recommended"])

        # malformed JSON -> exit 1
        failed = subprocess.run(
            [sys.executable, script],
            input="{not valid json",
            capture_output=True,
            text=True,
        )
        self.assertEqual(1, failed.returncode)
        self.assertIn("error:", failed.stderr)

    def test_sissy_squad_fetches_mr_data_before_picker(self) -> None:
        body = (ROOT / "commands/sissy-squad.md").read_text(encoding="utf-8")
        fetch_idx = body.index("### Step 2b: Fetch MR Data (Once)")
        config_idx = body.index("### Step 3: Configure Agents (Interactive)")
        self.assertLess(fetch_idx, config_idx)
        self.assertIn("recommend_agents.py", body)
        self.assertNotIn("Future idea (not implemented yet)", body)

    def test_sissy_squad_picker_bash_block_displays_recommendations_without_prefilling(self) -> None:
        block = _extract_sissy_picker_block()
        rec = recommend_agents.recommend_agents(
            {"changed_files": [{"new_path": "src/utils/currency.ts", "diff": ""}]}
        )

        # Saved config intentionally disagrees with recommendation: ONLY security=TRUE
        saved_config = {key: (key == "security") for key in recommend_agents.AGENT_ORDER}

        rendered = block
        rendered = rendered.replace("{project_path}", "group/project")
        rendered = rendered.replace("{mr_iid}", "42")
        rendered = rendered.replace("{recommended_summary}", rec["summary"])
        for key in recommend_agents.AGENT_ORDER:
            token = key.upper().replace("-", "_")
            rendered = rendered.replace(f"{{{{{token}}}}}", "TRUE" if saved_config[key] else "FALSE")
            rendered = rendered.replace(f"{{{{REC_{token}}}}}", rec["agents"][key]["badge"])

        # Ensure no unreplaced placeholders remain
        self.assertNotRegex(rendered, r"\{\{[A-Z0-9_]+\}\}")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_bin = root / "bin"
            fake_bin.mkdir()
            args_log = root / "zenity_args.json"
            fake_zenity = fake_bin / "zenity"
            fake_zenity.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                f"with open({str(args_log)!r}, 'w', encoding='utf-8') as fh:\n"
                "    json.dump(sys.argv[1:], fh)\n"
                "if os.environ.get('FAKE_ZENITY_CANCEL') == '1':\n"
                "    sys.exit(1)\n"
                "print('security,typescript')\n",
                encoding="utf-8",
            )
            fake_zenity.chmod(fake_zenity.stat().st_mode | stat.S_IXUSR)

            env = dict(os.environ)
            env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"

            # 1) OK flow
            completed = subprocess.run(
                ["bash", "-c", rendered],
                cwd=root,
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("SAVED:security,typescript", completed.stdout)
            argv = json.loads(args_log.read_text(encoding="utf-8"))

            columns = [a for a in argv if a.startswith("--column=")]
            self.assertEqual(
                ["--column=✓", "--column=Agent", "--column=Rec", "--column=Focus"],
                columns,
            )
            self.assertIn("--print-column=2", argv)

            text_arg = next(a for a in argv if a.startswith("--text="))
            self.assertIn("Reviewing group/project — MR !42", text_arg)
            self.assertIn("Recommended for this MR: code-quality, typescript, qa, test-confidence", text_arg)

            # Row args are the non-option args; 11 rows x 4 columns = 44
            row_args = [a for a in argv if not a.startswith("--")]
            self.assertEqual(44, len(row_args))
            rows = {row_args[i + 1]: row_args[i : i + 4] for i in range(0, len(row_args), 4)}

            # Verify checkboxes reflect saved config (NOT prefilled by recommendation)
            self.assertEqual("TRUE", rows["security"][0])
            self.assertEqual(recommend_agents.BADGE_NOT_RECOMMENDED, rows["security"][2])
            self.assertEqual("FALSE", rows["typescript"][0])
            self.assertEqual(recommend_agents.BADGE_RECOMMENDED, rows["typescript"][2])

            cfg = (root / ".sissy/review-config.yml").read_text(encoding="utf-8")
            self.assertIn("  security:\n    enabled: true\n", cfg)
            self.assertIn("  typescript:\n    enabled: true\n", cfg)
            self.assertIn("  react:\n    enabled: false\n", cfg)

            # 2) CANCELLED flow does not overwrite config
            (root / ".sissy/review-config.yml").write_text("sentinel\n", encoding="utf-8")
            env["FAKE_ZENITY_CANCEL"] = "1"
            cancelled = subprocess.run(
                ["bash", "-c", rendered],
                cwd=root,
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("CANCELLED", cancelled.stdout)
            self.assertEqual("sentinel\n", (root / ".sissy/review-config.yml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
