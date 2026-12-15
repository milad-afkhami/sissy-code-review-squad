#!/usr/bin/env python3
"""Tests for classify_discussions.assemble — disagreement payload enrichment."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), "classify_discussions.py")


class ReplyIdentityTests(unittest.TestCase):
    def prepare(self, replies, developer_author=None):
        original = {"author": {"username": "reviewer"}, "body": "Original concern",
                    "system": False, "resolvable": True, "resolved": False}
        notes = [original] + [dict(system=False, **n) for n in replies]
        with tempfile.TemporaryDirectory() as directory:
            source = os.path.join(directory, "page.json")
            with open(source, "w") as file:
                json.dump([{"id": "d1", "individual_note": False, "notes": notes}], file)
            command = [sys.executable, SCRIPT, "prep", source, "--out-dir", directory]
            if developer_author:
                command += ["--developer-author", developer_author]
            completed = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(0, completed.returncode, completed.stderr)
            result = completed.stdout
            with open(os.path.join(directory, "filtered.json")) as file:
                filtered = json.load(file)
        return json.loads(result), filtered

    def test_reviewer_clarification_is_untouched(self):
        result, _ = self.prepare([{"author": {"username": "reviewer"}, "body": "Clarification"}])
        self.assertEqual(1, result["untouched_count"])
        self.assertEqual([], result["worksheet"])

    def test_police_reply_does_not_reprocess_old_developer_action(self):
        result, filtered = self.prepare([
            {"author": {"username": "developer"}, "body": "Fixed"},
            {"author": {"username": "reviewer"}, "body": "> SubAgent: 👮 Police Sissy (Follow-Up Review)\nStill missing"},
        ])
        self.assertEqual(1, result["untouched_count"])
        self.assertEqual(3, len(filtered[0]["notes"]))

    def test_new_developer_reply_wins_and_full_context_is_preserved(self):
        result, filtered = self.prepare([
            {"author": "developer", "body": "Intentional"},
            {"author": "reviewer", "body": "Please fix the second consumer"},
            {"author": "developer", "body": "Fixed both consumers"},
        ])
        self.assertEqual(0, result["untouched_count"])
        self.assertEqual([{"author": "developer", "body": "Fixed both consumers"}],
                         result["worksheet"][0]["replies"])
        self.assertEqual(4, len(filtered[0]["notes"]))

    def test_bot_and_other_squad_account_are_not_developer_replies(self):
        for author, body in [
            ({"username": "ci", "bot": True}, "Pipeline succeeded"),
            ({"username": "automation"}, "> SubAgent: 👮 Police Sissy (Follow-Up Review)\nNeeds work"),
        ]:
            with self.subTest(author=author):
                result, _ = self.prepare([{"author": author, "body": body}])
                self.assertEqual(1, result["untouched_count"])

    def test_mr_author_can_reply_using_the_same_account_as_sissy(self):
        notes = [{"author": "reviewer", "body": "Fixed and tested"}]
        result, _ = self.prepare(notes, developer_author="reviewer")
        self.assertEqual(1, result["to_classify_count"])
        notes += [{"author": "reviewer", "body": "> SubAgent: 👮 Police Sissy (Follow-Up Review)\nNeeds work"}]
        result, _ = self.prepare(notes, developer_author="reviewer")
        self.assertEqual(1, result["untouched_count"])
        notes += [{"author": "reviewer", "body": "Fixed the remaining case"}]
        result, _ = self.prepare(notes, developer_author="reviewer")
        self.assertEqual([{"author": "reviewer", "body": "Fixed the remaining case"}],
                         result["worksheet"][0]["replies"])

    def test_assemble_saves_the_same_complete_result_it_prints(self):
        with tempfile.TemporaryDirectory() as directory:
            body = "## Test Checklist\n" + "- [ ] Preserve this case 🧪\n" * 180
            filtered = [{"discussion_id": "d1", "new_path": None, "new_line": None,
                         "notes": [{"author": "reviewer", "body": body},
                                   {"author": "developer", "body": "Done"}], "has_reply": True}]
            with open(os.path.join(directory, "filtered.json"), "w") as file:
                json.dump(filtered, file)
            classification = os.path.join(directory, "classification.json")
            with open(classification, "w") as file:
                json.dump({"d1": "addressed"}, file)
            output = subprocess.check_output([sys.executable, SCRIPT, "assemble", "--dir", directory,
                                              "--classification", classification], text=True)
            artifact = os.path.join(directory, "result.json")
            self.assertTrue(os.path.isfile(artifact), "complete classifier artifact was not saved")
            with open(artifact) as file:
                saved = json.load(file)
            self.assertEqual(json.loads(output), saved)
            self.assertEqual(body, saved["addressed"][0]["notes"][0]["body"])


def _run_assemble(filtered, classification):
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "filtered.json"), "w") as fh:
            json.dump(filtered, fh)
        cls_path = os.path.join(d, "classification.json")
        with open(cls_path, "w") as fh:
            json.dump(classification, fh)
        out = subprocess.check_output(
            [sys.executable, SCRIPT, "assemble", "--dir", d, "--classification", cls_path],
            text=True,
        )
        return json.loads(out)


class AssembleAndFilterTests(unittest.TestCase):
    def test_disagreement_carries_notes_and_position(self):
        filtered = [
            {"discussion_id": "d1", "new_path": "src/a.css", "new_line": 12,
             "notes": [{"author": "milad", "body": "This causes reflow."},
                       {"author": "dev", "body": "Intentional; scrollbar breaks otherwise."}],
             "has_reply": True},
        ]
        classification = {"d1": {"bucket": "disagreement", "reason": "declined; scrollbar"}}
        result = _run_assemble(filtered, classification)

        self.assertEqual(1, result["disagreement_count"])
        dis = result["disagreements"][0]
        self.assertEqual("d1", dis["discussion_id"])
        self.assertEqual("src/a.css", dis["new_path"])
        self.assertEqual(12, dis["new_line"])
        self.assertEqual("declined; scrollbar", dis["reason"])
        self.assertEqual(filtered[0]["notes"], dis["notes"])

    def test_counts_reconcile_across_all_buckets(self):
        filtered = [
            {"discussion_id": "a1", "new_path": "src/x.tsx", "new_line": 3,
             "notes": [{"author": "milad", "body": "n+1"}, {"author": "dev", "body": "fixed"}],
             "has_reply": True},
            {"discussion_id": "d1", "new_path": "src/y.tsx", "new_line": 9,
             "notes": [{"author": "milad", "body": "unsafe"}, {"author": "dev", "body": "no, it's fine"}],
             "has_reply": True},
            {"discussion_id": "u1", "new_path": "src/z.tsx", "new_line": 1,
             "notes": [{"author": "milad", "body": "typo"}], "has_reply": False},
        ]
        classification = {"a1": {"bucket": "addressed", "reason": ""},
                          "d1": {"bucket": "disagreement", "reason": "disputes premise"}}
        result = _run_assemble(filtered, classification)

        self.assertEqual(1, result["addressed_count"])
        self.assertEqual(1, result["disagreement_count"])
        self.assertEqual(1, result["untouched_count"])
        self.assertEqual(3, result["total_unresolved"])

    def test_missing_or_invalid_classification_defaults_to_addressed_with_warning(self):
        filtered = [
            {"discussion_id": "m1", "new_path": "a.py", "new_line": 5,
             "notes": [{"author": "rev", "body": "fix"}, {"author": "dev", "body": "done"}],
             "has_reply": True},
            {"discussion_id": "bad1", "new_path": "b.py", "new_line": 8,
             "notes": [{"author": "rev", "body": "fix"}, {"author": "dev", "body": "done"}],
             "has_reply": True},
        ]
        result = _run_assemble(filtered, {"bad1": {"bucket": "unknown_bucket"}})

        self.assertEqual(2, result["addressed_count"])
        self.assertEqual(0, result["disagreement_count"])
        self.assertEqual(2, result["total_unresolved"])
        self.assertIn("warnings", result)
        self.assertEqual(2, len(result["warnings"]))

    def test_prep_excludes_individual_resolved_unresolvable_and_system_discussions(self):
        discussions = [
            # Valid unresolved threaded discussion -> kept
            {"id": "keep", "individual_note": False, "notes": [
                {"author": {"username": "rev"}, "body": "real concern",
                 "resolvable": True, "resolved": False, "system": False}
            ]},
            # Individual note -> excluded
            {"id": "indiv", "individual_note": True, "notes": [
                {"author": {"username": "rev"}, "body": "summary",
                 "resolvable": True, "resolved": False, "system": False}
            ]},
            # Already resolved -> excluded
            {"id": "resolved", "individual_note": False, "notes": [
                {"author": {"username": "rev"}, "body": "old",
                 "resolvable": True, "resolved": True, "system": False}
            ]},
            # Not resolvable -> excluded
            {"id": "unresolvable", "individual_note": False, "notes": [
                {"author": {"username": "rev"}, "body": "info",
                 "resolvable": False, "resolved": False, "system": False}
            ]},
            # System note -> excluded
            {"id": "sys", "individual_note": False, "notes": [
                {"author": {"username": "rev"}, "body": "assigned",
                 "resolvable": True, "resolved": False, "system": True}
            ]},
        ]
        with tempfile.TemporaryDirectory() as d:
            # Wrap in {"items": [...]} to also verify wrapped MCP payload normalization
            page = os.path.join(d, "page_1.json")
            with open(page, "w") as fh:
                json.dump({"items": discussions}, fh)
            out = subprocess.check_output(
                [sys.executable, SCRIPT, "prep", page, "--out-dir", d], text=True
            )
            parsed = json.loads(out)
        self.assertEqual(1, parsed["total_unresolved"])
        self.assertEqual(1, parsed["untouched_count"])

    def test_prep_fails_closed_on_unrecognized_payload_shape(self):
        with tempfile.TemporaryDirectory() as d:
            page = os.path.join(d, "bad.json")
            with open(page, "w") as fh:
                json.dump({"unexpected_key": 123}, fh)
            proc = subprocess.run(
                [sys.executable, SCRIPT, "prep", page, "--out-dir", d],
                capture_output=True, text=True,
            )
        self.assertNotEqual(0, proc.returncode)
        self.assertIn("Unrecognized discussions payload shape", proc.stderr)


if __name__ == "__main__":
    unittest.main()
