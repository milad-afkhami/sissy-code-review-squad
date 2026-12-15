#!/usr/bin/env python3
"""Pack classified follow-up threads from disk into balanced evaluator batches.

Reads <run_dir>/result.json (produced by `classify_discussions.py assemble`)
directly from disk so the classifier subagent never has to re-emit full note
bodies through LLM output tokens, and packs small single-thread file buckets
together to avoid spawning one subagent per tiny file.

Guarantees:
- Exact count reconciliation against `total_unresolved` before creating batches.
- All threads for a single file always stay together in the same batch (read
  each file once from the worktree).
- Large files (>= `large_file_threshold` threads) or heavy disagreement files
  are kept in dedicated/smaller batches to preserve full evaluation quality.
- Every thread's complete note bodies and `kind` (`addressed` | `disagreement`)
  are preserved verbatim in the batch JSON files on disk.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


def _validate_and_collect(classified: dict) -> list[dict]:
    addressed = classified.get("addressed")
    disagreements = classified.get("disagreements")
    if not isinstance(addressed, list) or not isinstance(disagreements, list):
        raise ValueError("result.json must contain list fields 'addressed' and 'disagreements'")

    addressed_count = classified.get("addressed_count")
    disagreement_count = classified.get("disagreement_count")
    untouched_count = classified.get("untouched_count")
    total_unresolved = classified.get("total_unresolved")

    if addressed_count != len(addressed):
        raise ValueError(
            f"addressed_count ({addressed_count}) != len(addressed) ({len(addressed)})"
        )
    if disagreement_count != len(disagreements):
        raise ValueError(
            f"disagreement_count ({disagreement_count}) != len(disagreements) ({len(disagreements)})"
        )
    if addressed_count + disagreement_count + untouched_count != total_unresolved:
        raise ValueError(
            f"count sum ({addressed_count}+{disagreement_count}+{untouched_count}) "
            f"!= total_unresolved ({total_unresolved})"
        )

    seen_ids: set[str] = set()
    items: list[dict] = []
    for field, kind in (("addressed", "addressed"), ("disagreements", "disagreement")):
        for thread in classified[field]:
            did = thread.get("discussion_id")
            if not isinstance(did, str) or not did:
                raise ValueError(f"Missing or invalid discussion_id in {field}")
            if did in seen_ids:
                raise ValueError(f"Duplicate discussion_id across buckets: {did}")
            seen_ids.add(did)
            entry = dict(thread)
            entry["kind"] = kind
            items.append(entry)
    return items


def pack_file_groups(
    threads: list[dict],
    *,
    max_threads_per_batch: int = 8,
    max_files_per_batch: int = 4,
    large_file_threshold: int = 5,
) -> list[list[dict]]:
    """Group threads by file, then bin-pack small file groups into balanced batches.

    Returns a list of batches, where each batch is a list of file-group dicts:
        {"file_path": str, "is_general": bool, "threads": [dict, ...]}
    """
    grouped: dict[str, list[dict]] = {}
    order: list[str] = []
    for thread in threads:
        key = thread.get("new_path") or "__general__"
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(thread)

    file_groups = [
        {
            "file_path": "General comment (no file)" if key == "__general__" else key,
            "raw_path": None if key == "__general__" else key,
            "is_general": key == "__general__",
            "threads": grouped[key],
        }
        for key in order
    ]

    # Sort descending by thread count (First-Fit Decreasing) for tighter packing
    # while keeping deterministic tie-breaking by original file order.
    indexed = list(enumerate(file_groups))
    indexed.sort(key=lambda pair: (-len(pair[1]["threads"]), pair[0]))

    batches: list[list[dict]] = []
    batch_thread_counts: list[int] = []

    for _, fg in indexed:
        fg_threads = len(fg["threads"])
        fg_disagreements = sum(1 for t in fg["threads"] if t["kind"] == "disagreement")

        # Keep large files or disagreement-heavy files in their own dedicated batch
        # so the evaluator can focus deeply without context dilution.
        if fg_threads >= large_file_threshold or fg_disagreements >= 3:
            batches.append([fg])
            batch_thread_counts.append(fg_threads)
            continue

        placed = False
        for idx, batch in enumerate(batches):
            # Don't pack into a batch that already holds a dedicated large file
            if len(batch) == 1 and (
                len(batch[0]["threads"]) >= large_file_threshold
                or sum(1 for t in batch[0]["threads"] if t["kind"] == "disagreement") >= 3
            ):
                continue
            if (
                len(batch) < max_files_per_batch
                and batch_thread_counts[idx] + fg_threads <= max_threads_per_batch
            ):
                batch.append(fg)
                batch_thread_counts[idx] += fg_threads
                placed = True
                break

        if not placed:
            batches.append([fg])
            batch_thread_counts.append(fg_threads)

    return batches


def build_batches(
    result_path: Path,
    out_dir: Path,
    *,
    project_root: str | None = None,
    max_threads_per_batch: int = 8,
    max_files_per_batch: int = 4,
    large_file_threshold: int = 5,
) -> dict:
    classified = json.loads(result_path.read_text(encoding="utf-8"))
    threads = _validate_and_collect(classified)

    out_dir.mkdir(parents=True, exist_ok=True)
    packed = pack_file_groups(
        threads,
        max_threads_per_batch=max_threads_per_batch,
        max_files_per_batch=max_files_per_batch,
        large_file_threshold=large_file_threshold,
    )

    batch_summaries = []
    unique_files = sorted(
        {t["new_path"] for t in threads if t.get("new_path")}
    )

    for idx, file_groups in enumerate(packed, 1):
        batch_id = f"batch-{idx:02d}"
        batch_path = out_dir / f"{batch_id}.json"
        discussion_ids = [
            t["discussion_id"] for fg in file_groups for t in fg["threads"]
        ]
        payload = {
            "batch_id": batch_id,
            "project_root": project_root,
            "files": [
                {
                    "file_path": fg["file_path"],
                    "raw_path": fg["raw_path"],
                    "is_general": fg["is_general"],
                    "threads": fg["threads"],
                }
                for fg in file_groups
            ],
        }
        batch_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        batch_summaries.append(
            {
                "batch_id": batch_id,
                "path": str(batch_path),
                "file_count": len(file_groups),
                "thread_count": len(discussion_ids),
                "files": [fg["file_path"] for fg in file_groups],
                "discussion_ids": discussion_ids,
            }
        )

    manifest = {
        "result_path": str(result_path),
        "total_unresolved": classified["total_unresolved"],
        "addressed_count": classified["addressed_count"],
        "disagreement_count": classified["disagreement_count"],
        "untouched_count": classified["untouched_count"],
        "warnings": classified.get("warnings", []),
        "unique_file_count": len(unique_files),
        "unique_files": unique_files,
        "batch_count": len(batch_summaries),
        "batches": batch_summaries,
    }
    manifest_path = out_dir / "batches_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--result",
        required=True,
        help="Path to result.json produced by classify_discussions.py assemble.",
    )
    parser.add_argument(
        "--out-dir",
        default=None,
        help="Directory for batch-NN.json files (defaults to result.json's parent).",
    )
    parser.add_argument(
        "--project-root",
        default=None,
        help="Optional worktree project root to embed in each batch file.",
    )
    parser.add_argument("--max-threads", type=int, default=8)
    parser.add_argument("--max-files", type=int, default=4)
    parser.add_argument("--large-file-threshold", type=int, default=5)
    args = parser.parse_args(argv)

    result_path = Path(args.result).resolve()
    out_dir = Path(args.out_dir).resolve() if args.out_dir else result_path.parent
    manifest = build_batches(
        result_path,
        out_dir,
        project_root=args.project_root,
        max_threads_per_batch=args.max_threads,
        max_files_per_batch=args.max_files,
        large_file_threshold=args.large_file_threshold,
    )
    json.dump(manifest, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
