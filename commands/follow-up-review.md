---
model: sonnet
description: Follow-up review for a GitLab MR — provisions an isolated worktree, evaluates addressed threads, and resolves or replies
---

# Follow-Up Review

Evaluate developer fixes on merge request `$ARGUMENTS` by checking which review threads have been acknowledged by the developer.

## How It Works

This is a single self-contained command — there is no separate setup step:

1. Fetches all unresolved discussion threads on the MR
2. Checks each thread for developer replies to classify them
3. Categorizes threads into: addressed (developer's reply signals they tried to fix it), disagreement (developer's reply pushes back on the concern), or untouched
4. For addressed **and disagreed** threads, provisions an isolated worktree of the MR's **source branch** and spawns evaluator agents against the current code in that worktree
5. Resolves verified fixes; replies with feedback on inadequate fixes; and posts a position on each disagreement (agree / counter / your-call) — resolving a disagreement **only when it agrees the developer's pushback holds** (`agree`), and leaving `counter` / `your-call` threads open so you keep the final call
6. Posts a summary note and removes the worktree

Your default checkout — including uncommitted, unstaged changes — is never
modified. The worktree is a detached mirror of `origin/<source_branch>`, built
from the MR's own branch (so it can never evaluate against the wrong code) and
removed when the review finishes. If there are **no addressed threads**, no
worktree is created at all.

### Developer Workflow

After a review, developers should reply to each thread:

- If they've addressed it: reply with "done"/"fixed"/etc., or simply describe the change they made ("extracted a shared component", "deleted the unused export") — a plain description counts just as well.
- If they disagree: reply explaining why. A reply that declines or defers the change is treated as a disagreement — Police Sissy will post a position on it (agree / counter / your-call). If it **agrees** the pushback holds, it resolves the thread (reopen it if you disagree); for **counter** / **your-call** it replies and leaves the thread open, so the final call is yours. Tone doesn't change the classification; the conclusion does.

QA's generated Test Checklist is accepted on the developer's testing report,
based on trust. It does not require independent retesting or checked boxes;
disclosed verification limits remain in the summary. Actual defect threads
continue to require the ordinary source-based evaluation.

## Instructions

### Step 1 & 2: Fetch MR Metadata, Discussions, and Classify Threads

First, run the bundled fetcher script to parse the MR URL, fetch MR metadata (`source_branch`, `description`, `diff_refs`, `author.username`), paginate all MR discussions, and run `classify_discussions.py prep`:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/fetch_mr.py" fetch-followup --mr-url "$ARGUMENTS" --runtime "{runtime}"
```

(If `{runtime}` is not set by an active runtime adapter, omit `--runtime` so `fetch_mr.py` auto-detects from `CLAUDECODE` or reports `unknown`. If the command exits with code `42`, stop immediately and show the preflight policy error message to the user.)

Parse the JSON printed to stdout to get:
- `run_dir`, `repo_dir`, `mr_meta_path`, `worksheet_path`
- `project_id`, `mr_iid`, `project_path`, `title`, `author`, `source_branch`, `target_branch`, `description`, `diff_refs`
- `total_unresolved`, `untouched_count`, `to_classify_count`

- If `to_classify_count == 0`, skip classification, skip worktree creation, and jump directly to Step 6 (post summary with `--untouched-only {untouched_count}`).
- If `to_classify_count > 0`, spawn `@agents/classify-mr-discussions.md` with:
  - `project_id`, `mr_iid`
  - `plugin_root`: resolved `${CLAUDE_PLUGIN_ROOT}`
  - `run_dir`: `{run_dir}`
  - `worksheet_path`: `{worksheet_path}`

Wait for the classifier to complete. It writes `{run_dir}/classification.json`, runs `classify_discussions.py assemble` (persisting `{run_dir}/result.json`), and returns a compact summary JSON:
- `result_path` (`{run_dir}/result.json`)
- `total_unresolved`, `addressed_count`, `disagreement_count`, `untouched_count`, and optional `warnings`

**Consistency guardrail (do this before proceeding):** verify:

- `addressed_count + disagreement_count + untouched_count == total_unresolved`

If any check fails, or the output contains a `warnings` array, **do not silently
proceed** — print a short warning noting the discrepancy (and any `warnings`
entries) so the run is auditable, then continue with the numbers as returned.

If `addressed_count == 0` **and** `disagreement_count == 0`, skip directly to Step 6 (post summary with `--untouched-only {untouched_count}`). **No worktree is created and no cleanup is needed** in that case. If either count is > 0, continue.

### Step 3: Resolve MR Branch & Changed Files

`source_branch`, `description`, and `diff_refs` are already available from `{run_dir}/mr_meta.json` (fetched in Step 1 & 2).

### Step 3b: Provision the Isolated Worktree

Create a detached worktree mirroring the MR's `source_branch`, re-fetched so it
holds the developer's latest pushed code. This never touches your working tree.
Substitute `{repo_dir}` and `{source_branch}` with the values from Step 1 & 2:

```bash
# Reclaim registry entries whose worktree directory is already gone (e.g. cleared
# on reboot). This only removes dead entries — never a live worktree — so
# concurrent reviews on the same repo don't disturb each other.
git -C "{repo_dir}" worktree prune

git -C "{repo_dir}" fetch origin || { echo "FETCH_FAILED"; exit 1; }
git -C "{repo_dir}" rev-parse --verify --quiet "origin/{source_branch}" >/dev/null || { echo "BRANCH_MISSING"; exit 1; }

WORKTREE_PATH=$(mktemp -u --tmpdir "sissy-review-wt-XXXXXX")
git -C "{repo_dir}" worktree add --detach "$WORKTREE_PATH" "origin/{source_branch}" || { echo "WORKTREE_FAILED"; exit 1; }
echo "WORKTREE_PATH=$WORKTREE_PATH"
```

Interpret the output:

- `FETCH_FAILED` → **stop** and print `❌ git fetch failed. Check your network connection and remote configuration.`
- `BRANCH_MISSING` → **stop** and print `❌ origin/{source_branch} not found — has the MR's source branch been pushed?`
- `WORKTREE_FAILED` → **stop** and print `❌ Could not create the review worktree. If you're in a restricted or sandboxed environment, check that $TMPDIR (or /tmp) is writable.`
- `WORKTREE_PATH=<path>` → store `<path>` as `{worktree_path}` for Steps 4, 5, and 7. A disagreement-only MR (no addressed threads) still reaches this step, so the worktree is available to judge pushbacks against.

### Step 4: Batch Threads & Resolve Architecture Context

First, build balanced evaluator batches directly from `{result_path}` (`{run_dir}/result.json`):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/batch_followup.py" \
  --result "{result_path}" \
  --project-root "{worktree_path}"
```

`batch_followup.py` reconciles counts, reads complete note bodies from `{result_path}`, keeps all threads for any single file together, isolates large or disagreement-heavy files, and packs small single-thread files into `{run_dir}/batch-NN.json` files. It prints a manifest JSON with `batches` (`[{batch_id, path, file_count, thread_count, files, discussion_ids}]`) and `unique_files`.

Next, check the content-addressed discovery cache for `{worktree_path}` (runs in <100ms, zero tokens):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/discovery_cache.py" lookup \
  --repo-dir "{worktree_path}" \
  --mr-key "{project_id}:{mr_iid}"
```

- If `hit` is `true`, read `{cache_path}`, store its contents as `{architecture_context}`, and record `{discovery_source}` = `cached` — skip spawning `@agents/discovery.md`. (If `{architecture_context}` from an earlier `/sissy-squad` run on this repo is already in the current conversation and the fingerprint matches `{cache_path}`, you may reuse it without re-reading and still record `{discovery_source}` = `cached`.)
- If `hit` is `false` (or if `discovery_cache.py` fails — treat cache errors as non-fatal), record `{discovery_source}` = `fresh` and spawn `@agents/discovery.md` with:
  - **Project Root**: `{worktree_path from Step 3b}`
  - **Changed Files**: List all `unique_files` from `batch_followup.py`, one per line
  - **MR Description**: `{description from Step 1 & 2 if available}`
  Wait for it to complete, store its output as `{architecture_context}`, write it to `{run_dir}/discovery.md`, and save it to the cache (non-fatal if `save` fails):
  ```bash
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/discovery_cache.py" save \
    --cache-path "{cache_path}" \
    --input "{run_dir}/discovery.md"
  ```

### Step 5: Spawn Thread Evaluator Agents (Parallel, Batched from Disk)

Launch **one Thread Evaluator Agent per batch** from `batches_manifest.json` (Step 4), all in a single message with multiple Task tool calls (parallel execution). Each agent reads its `batch-NN.json` file, reads each referenced file in `files[]` once from `{worktree_path}`, and returns one flat JSON array of verdicts covering every `discussion_id` in the batch.

Each agent prompt should include:

```
## Batch Under Review

**Project Root:** {worktree_path from Step 3b}
**Batch File:** {batch.path}

Read `{batch.path}` completely. For each entry in `files[]`, read `{Project Root}/{file_path}` once (or fall back to the thread notes for `"General comment (no file)"` / deleted files) and evaluate every thread in that entry.

---

## Architecture Context

{architecture_context}

---

{Content from @agents/thread-evaluator.md}
```

Before Step 6, verify that every expected `discussion_id` listed in `batches_manifest.json` has a verdict in the flattened results.

**Task Tool Parameters for ALL thread evaluator agents:**

- `subagent_type: "general-purpose"`

### Step 6: Apply Verdicts and Post Summary Note

Wait for all Thread Evaluator Agents to complete. Each agent returns a JSON **array** — flatten all arrays into a single JSON array and write it to `{run_dir}/verdicts.json`. `resolved`/`insufficient` (addressed) verdicts carry `discussion_id`, `verdict`, `explanation`, `confidence`; `conceded`/`countered`/`unsure` (disagreement) verdicts carry `discussion_id`, `verdict`, `reply`, `confidence`.

Apply all verdicts serially and post the Police Sissy summary note in one command (include `--runtime "{runtime}"` when set by an active runtime adapter; otherwise omit `--runtime` so `apply_verdicts.py` detects `CLAUDECODE` or records `unknown`):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/apply_verdicts.py" \
  --meta "{run_dir}/mr_meta.json" \
  --result "{result_path}" \
  --verdicts "{run_dir}/verdicts.json" \
  --discovery-source "{discovery_source}"
```

When `to_classify_count == 0` (or `addressed_count == 0` and `disagreement_count == 0`), skip worktree creation and run the summary-only mode instead (still passing `--runtime "{runtime}"` when set by an active runtime adapter):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/apply_verdicts.py" \
  --meta "{run_dir}/mr_meta.json" \
  --untouched-only {untouched_count}
```

`apply_verdicts.py` enforces these rules deterministically before and during writes:

- Validates `result.json` count reconciliation and verifies every expected `discussion_id` appears once in `verdicts.json` with a verdict and prose field matching its `kind` (`addressed` vs `disagreement`) before making any GitLab write.
- Processes each verdict **serially** (no GitLab race conditions):
  - `resolved` → resolves thread silently
  - `insufficient` → posts `🔄 [needs-work]` Police Sissy reply
  - `conceded` → posts `✅ [agrees]` Police Sissy reply, then resolves thread
  - `countered` → posts `↩️ [counter]` reply and **never** resolves
  - `unsure` → posts `🤔 [your-call]` reply and **never** resolves
- Posts the Police Sissy summary note with version from `package.json`, Thread Status table, per-outcome breakdowns, and status footer.
- Prints the reconciled counts JSON (`resolved_count`, `conceded_count`, `insufficient_count`, `countered_count`, `unsure_count`, `open_disagreement_count`, `untouched_count`) to stdout.

After `apply_verdicts.py` completes, run:

```bash
(result=$(notify-send "👮 Follow-Up Review Complete" "✅ {resolved_count} resolved · 🤝 {conceded_count} agreed · 🔄 {insufficient_count} needs work · 💬 {open_disagreement_count} replied · 👀 {untouched_count} untouched" --action="default=Open MR" --wait --icon=dialog-information); [ "$result" = "default" ] && xdg-open "$ARGUMENTS") &
```

Where each count comes from the JSON printed by `apply_verdicts.py`. Clicking "Open MR" in the notification opens the MR URL (`$ARGUMENTS`) in the browser.

### Step 7: Clean Up the Worktree

If a worktree was provisioned in Step 3b (i.e. `addressed_count > 0` OR `disagreement_count > 0`), remove it.
Substitute `{worktree_path}` with the path captured in Step 3b:

```bash
git -C "{repo_dir}" worktree remove --force "{worktree_path}" 2>/dev/null
git -C "{repo_dir}" worktree prune
```

Run this even if earlier steps reported issues, so no worktree is left behind. If
`addressed_count == 0` and `disagreement_count == 0`, there is no worktree to remove — skip this step.

## Pipeline Overview

1. **FETCH METADATA, DISCUSSIONS & PREP** → `fetch_mr.py fetch-followup`
   - Fetches MR metadata (`source_branch`, `description`, `diff_refs`), paginates discussions, and runs `classify_discussions.py prep`
   - If `to_classify_count == 0` → skip directly to summary (no subagents, no worktree)

2. **CLASSIFY THREADS** → Task(classify-mr-discussions)
   - Classifies `worksheet.json`, runs `assemble` → persists `{run_dir}/result.json`
   - Guardrail: counts must reconcile against `total_unresolved`
   - If 0 addressed AND 0 disagreements → skip to summary (no worktree)

3. **PROVISION WORKTREE** → prune orphans → fetch → `git worktree add --detach origin/<source_branch>` → `{worktree_path}`

4. **ARCHITECTURE DISCOVERY** → reuse from conversation if already present, else `discovery_cache.py lookup` → Task(discovery) + `discovery_cache.py save` on miss

5. **SPAWN THREAD EVALUATORS** (parallel, single message) → `batch_followup.py` + Task(thread-evaluator) × batches
   - Threads grouped by `new_path` and packed into `batch-NN.json` files
   - Each returns per-thread verdicts: addressed → `resolved|insufficient` + `explanation`; disagreement → `conceded|countered|unsure` + `reply`

6. **APPLY VERDICTS & POST SUMMARY NOTE** → `apply_verdicts.py` (serial GitLab REST API writes + summary note)

7. **CLEAN UP WORKTREE** → `git -C "{repo_dir}" worktree remove` + `prune` (only if one was created)

## Important Notes

1. **Self-contained**: There is no `sissy-setup`. This command provisions the worktree of the MR's source branch itself, evaluates, and cleans up in one run.
2. **Isolation**: Evaluators read the detached worktree, never the reviewer's working tree. Because the worktree is built from the MR's own `source_branch`, it can never evaluate fixes against the wrong branch.
3. **Discussion Classifier**: Owns the entire fetch + paginate + filter + classify pipeline. Returns compact JSON — discussions never touch main context. `untouched` (threads with no developer reply) is decided mechanically by a helper script, so a replied-to thread can never be misfiled as untouched; the model only judges `addressed` vs `disagreement` on threads that have a reply. Note bodies for `addressed` threads are extracted deterministically, not transcribed by the model.
4. **Last developer reply wins**: A thread is classified by its fresh developer/collaborator response after the original reviewer's latest feedback. Reviewer clarification and automated replies do not count as developer action. A long or polite reply that declines the change is a `disagreement`, not `addressed` — the conclusion is judged, not the tone.
5. **Discovery Agent**: Only spawned on a `discovery_cache.py lookup` miss when there are addressed **or disagreed** threads (uses `mid` tier from `config/models.yml`). Explores the worktree via its `Project Root` input.
6. **Parallel Evaluation**: All thread evaluator agents MUST be spawned in a single message (use Opus).
7. **Serial Processing**: Verdicts are processed serially to avoid race conditions on GitLab state.
8. **No new issues**: Police Sissy only evaluates existing concerns. It does NOT raise new issues.
9. **Benefit of the doubt**: When evidence is ambiguous, resolve in the developer's favor.
10. **Skip policy**: Untouched threads are always skipped (awaiting the developer). Disagreements are NOT skipped — Police Sissy posts a position in each. It auto-resolves a disagreement **only** when it agrees the developer's pushback holds (`conceded`); `countered` and `unsure` threads are left open for the human to decide.
11. **File reads**: Evaluators read source files from the worktree at `{worktree_path}/{File Path}` (the `Project Root` passed in each prompt). If a file is absent (e.g., deleted in the MR), the evaluator falls back to the diff text.
12. **Concurrent reviews are safe**: each run uses a uniquely-named worktree and removes only its own, so multiple reviews can run against the same repo at once.
```
