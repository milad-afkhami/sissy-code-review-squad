#!/usr/bin/env python3
"""Confidence-focused tests for scripts/batch_followup.py."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import batch_followup  # noqa: E402


def _thread(did: str, path: str | None, body: str = "note") -> dict:
    return {
        "discussion_id": did,
        "new_path": path,
        "new_line": 10 if path else None,
        "notes": [{"author": "rev", "body": body}, {"author": "dev", "body": "done"}],
    }


class BatchFollowupTests(unittest.TestCase):
    def test_packs_many_small_files_without_splitting_files_or_corrupting_notes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            long_note = "Original review finding with `code` and unicode ✅\n" * 20
            addressed = [_thread(f"d-{i}", f"src/file_{i}.ts", body=long_note) for i in range(10)]
            addressed.append(_thread("d-0b", "src/file_0.ts", body="second concern"))
            result = {
                "addressed": addressed,
                "disagreements": [],
                "total_unresolved": 13,
                "addressed_count": 11,
                "disagreement_count": 0,
                "untouched_count": 2,
            }
            result_path = root / "result.json"
            result_path.write_text(json.dumps(result), encoding="utf-8")

            manifest = batch_followup.build_batches(
                result_path, root / "batches", project_root="/tmp/wt"
            )

            self.assertEqual(3, manifest["batch_count"])
            self.assertEqual(10, manifest["unique_file_count"])

            seen_ids = []
            for batch in manifest["batches"]:
                payload = json.loads(Path(batch["path"]).read_text(encoding="utf-8"))
                self.assertEqual("/tmp/wt", payload["project_root"])
                for fg in payload["files"]:
                    for t in fg["threads"]:
                        seen_ids.append(t["discussion_id"])
                        self.assertEqual("addressed", t["kind"])
                        if t["discussion_id"] == "d-0":
                            self.assertEqual(long_note, t["notes"][0]["body"])
            self.assertEqual(11, len(seen_ids))
            self.assertEqual(11, len(set(seen_ids)))

            batch_for_file0 = [
                b for b in manifest["batches"] if "src/file_0.ts" in b["files"]
            ]
            self.assertEqual(1, len(batch_for_file0))
            self.assertIn("d-0", batch_for_file0[0]["discussion_ids"])
            self.assertIn("d-0b", batch_for_file0[0]["discussion_ids"])

    def test_large_or_disagreement_heavy_file_gets_dedicated_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            addressed = [_thread(f"big-{i}", "src/Big.tsx") for i in range(6)]
            addressed.append(_thread("small-1", "src/SmallA.tsx"))
            addressed.append(_thread("small-2", "src/SmallB.tsx"))
            disagreements = [
                _thread("dis-1", "src/Hot.tsx"),
                _thread("dis-2", "src/Hot.tsx"),
                _thread("dis-3", "src/Hot.tsx"),
            ]
            result = {
                "addressed": addressed,
                "disagreements": disagreements,
                "total_unresolved": 11,
                "addressed_count": 8,
                "disagreement_count": 3,
                "untouched_count": 0,
            }
            result_path = root / "result.json"
            result_path.write_text(json.dumps(result), encoding="utf-8")

            manifest = batch_followup.build_batches(result_path, root / "batches")
            self.assertEqual(3, manifest["batch_count"])
            files_per_batch = [b["files"] for b in manifest["batches"]]
            self.assertIn(["src/Big.tsx"], files_per_batch)
            self.assertIn(["src/Hot.tsx"], files_per_batch)
            self.assertIn(["src/SmallA.tsx", "src/SmallB.tsx"], files_per_batch)

    def test_mixed_addressed_disagreement_and_general_comments_preserve_kind_and_grouping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = {
                "addressed": [
                    _thread("addr-1", "src/shared.py"),
                    _thread("gen-1", None),
                ],
                "disagreements": [
                    _thread("dis-1", "src/shared.py"),
                ],
                "total_unresolved": 3,
                "addressed_count": 2,
                "disagreement_count": 1,
                "untouched_count": 0,
            }
            result_path = root / "result.json"
            result_path.write_text(json.dumps(result), encoding="utf-8")

            manifest = batch_followup.build_batches(result_path, root / "batches")
            self.assertEqual(1, manifest["batch_count"])
            payload = json.loads(Path(manifest["batches"][0]["path"]).read_text(encoding="utf-8"))
            by_file = {fg["file_path"]: fg for fg in payload["files"]}

            # Same file keeps both addressed and disagreement threads with distinct kinds
            shared_threads = {t["discussion_id"]: t["kind"] for t in by_file["src/shared.py"]["threads"]}
            self.assertEqual({"addr-1": "addressed", "dis-1": "disagreement"}, shared_threads)

            # General comment uses canonical label and null raw_path
            gen_group = by_file["General comment (no file)"]
            self.assertTrue(gen_group["is_general"])
            self.assertIsNone(gen_group["raw_path"])
            self.assertEqual(["gen-1"], [t["discussion_id"] for t in gen_group["threads"]])

    def test_zero_selected_threads_produces_empty_valid_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = {
                "addressed": [],
                "disagreements": [],
                "total_unresolved": 4,
                "addressed_count": 0,
                "disagreement_count": 0,
                "untouched_count": 4,
            }
            result_path = root / "result.json"
            result_path.write_text(json.dumps(result), encoding="utf-8")

            manifest = batch_followup.build_batches(result_path, root / "batches")
            self.assertEqual(0, manifest["batch_count"])
            self.assertEqual([], manifest["batches"])
            self.assertEqual(4, manifest["untouched_count"])

    def test_rejects_count_mismatch_and_duplicate_discussion_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_count = {
                "addressed": [_thread("d-1", "a.py")],
                "disagreements": [],
                "total_unresolved": 5,
                "addressed_count": 1,
                "disagreement_count": 0,
                "untouched_count": 1,
            }
            p1 = root / "bad_count.json"
            p1.write_text(json.dumps(bad_count), encoding="utf-8")
            with self.assertRaises(ValueError):
                batch_followup.build_batches(p1, root / "out1")

            dup_id = {
                "addressed": [_thread("dup-1", "a.py")],
                "disagreements": [_thread("dup-1", "a.py")],
                "total_unresolved": 2,
                "addressed_count": 1,
                "disagreement_count": 1,
                "untouched_count": 0,
            }
            p2 = root / "dup_id.json"
            p2.write_text(json.dumps(dup_id), encoding="utf-8")
            with self.assertRaises(ValueError):
                batch_followup.build_batches(p2, root / "out2")


if __name__ == "__main__":
    unittest.main()
