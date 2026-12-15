#!/usr/bin/env python3
"""Unit tests for scripts/batch_followup.py."""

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
    def test_packs_many_small_files_into_fewer_batches_without_splitting_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            addressed = [_thread(f"d-{i}", f"src/file_{i}.ts") for i in range(10)]
            # Add a second thread on file_0 to verify same-file threads stay together
            addressed.append(_thread("d-0b", "src/file_0.ts"))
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

            # 10 files with 11 threads -> packed into 3 batches (max 4 files/batch)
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
            self.assertEqual(11, len(seen_ids))
            self.assertEqual(len(set(seen_ids)), 11)

            # Verify d-0 and d-0b are in the same batch and same file entry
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
            # Big.tsx (6 threads) dedicated, Hot.tsx (3 disagreements) dedicated, SmallA+SmallB packed
            self.assertEqual(3, manifest["batch_count"])
            files_per_batch = [b["files"] for b in manifest["batches"]]
            self.assertIn(["src/Big.tsx"], files_per_batch)
            self.assertIn(["src/Hot.tsx"], files_per_batch)
            self.assertIn(["src/SmallA.tsx", "src/SmallB.tsx"], files_per_batch)

    def test_rejects_count_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = {
                "addressed": [_thread("d-1", "a.py")],
                "disagreements": [],
                "total_unresolved": 5,
                "addressed_count": 1,
                "disagreement_count": 0,
                "untouched_count": 1,  # 1 + 0 + 1 != 5
            }
            result_path = root / "result.json"
            result_path.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(ValueError):
                batch_followup.build_batches(result_path, root / "batches")


if __name__ == "__main__":
    unittest.main()
