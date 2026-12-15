# Claude Command to Antigravity Runtime Adapter

Apply this adapter only to Antigravity host mechanics. Keep the selected canonical command and every canonical agent and rule file authoritative. Do not paraphrase, add custom review policies, dampen findings, reorder steps, or change comment formats, summary formats, control flow, or cleanup rules.

## Resolve Inputs and Paths

- `$ARGUMENTS` and `{$ARGUMENTS}` mean the complete text supplied after the skill invocation.
- Resolve the absolute plugin root as two directories above the selected `SKILL.md` (the directory containing `plugin.json`).
- Resolve `{canonical_root}` as `{plugin_root}/canonical`.
- `${CLAUDE_PLUGIN_ROOT}` means that resolved absolute `{canonical_root}` path (so `${CLAUDE_PLUGIN_ROOT}/rules/code-review-standards.md`, `${CLAUDE_PLUGIN_ROOT}/scripts/classify_discussions.py`, and `${CLAUDE_PLUGIN_ROOT}/package.json` all resolve directly under `{canonical_root}`).
- Resolve canonical relative paths (`commands/...`, `agents/...`, `rules/...`, `scripts/...`, `package.json`) under `{canonical_root}` — never from the reviewed repository or temporary worktree.

## GitLab MCP Translation

In Antigravity, GitLab MCP tools are lazy-loaded under server `gitlab-mcp`. Translate every canonical `mcp__gitlab-mcp__<operation>(...)` call to:

```text
call_mcp_tool(
  ServerName="gitlab-mcp",
  ToolName="<operation>",
  Arguments={ ... }
)
```

Key argument rules (matching `~/.gemini/antigravity/mcp/gitlab-mcp/<operation>.json`):

- Pass `project_id` and `merge_request_iid` as strings.
- For inline review threads (`create_merge_request_thread`), pass `position` with `base_sha`, `head_sha`, `start_sha`, `position_type: "text"`, `new_path`, `old_path`, and `new_line` (for added/context lines) or `old_line` (for deleted lines).
- For non-line threads such as QA's Test Checklist, call `create_merge_request_thread` with NO `position` parameter.
- For agent-level and orchestrator summaries, call `create_merge_request_note`.
- If a subagent needs to confirm any tool's exact parameters, it can read `~/.gemini/antigravity/mcp/gitlab-mcp/<operation>.json`.

### Preflight Check

Before creating a worktree or posting to GitLab, verify that the `gitlab-mcp` MCP server is available in the session. If it is missing or fails authentication, stop before side effects and tell the user to check `~/.gemini/config/mcp_config.json`.

## Subagents and Parallel Execution

Translate `@agents/<name>.md` and Claude `Task` / `TaskOutput` calls to Antigravity's `invoke_subagent`:

- `TypeName`: `"self"` (gives the subagent full access to `read_file`, `run_command`, and `call_mcp_tool`).
- `Role`: short descriptive title (e.g., `"MR Metadata Parser"`, `"Security Reviewer"`, `"Thread Evaluator"`).
- `Model`: map the canonical agent's `model` frontmatter tier directly, with two budget-safe `"flash"` overrides for low-ambiguity mechanical agents:
  - `haiku` → `"flash"` (fallback exception: if the canonical `fetch-mr-diffs` subagent is used instead of `fetch_mr.py`, run it on `"inherit"` so 40-character `diff_refs` SHAs and large diffs are preserved verbatim)
  - `sonnet` (or unspecified) → `"inherit"` — except `git` and `classify-mr-discussions`, which run on `"flash"`
  - `opus` → `"pro"`
- `Prompt`:
  1. Tell the subagent to read its canonical agent file completely via `read_file` using the absolute path `{canonical_root}/agents/<name>.md`, and follow it verbatim. Do not preload or summarize the agent file in the orchestrator.
  2. For `sissy-squad` review agents, tell each subagent to read `{canonical_root}/rules/code-review-standards.md` completely via `read_file` instead of copy-pasting the full standards text into every prompt, and pass the canonical MR Context, Project Root worktree path, Diff Refs, Architecture Context, and Changed Files / diff path.
  3. Include this brief Antigravity tool note so the subagent uses the right MCP syntax:
     > Host translation: translate every `mcp__gitlab-mcp__<operation>` call to `call_mcp_tool(ServerName="gitlab-mcp", ToolName="<operation>", Arguments={...})` with string `project_id` and `merge_request_iid`.

### Parallel Stages and Reactive Wakeup

- Launch all enabled review agents in Step 7 of `sissy-squad` (or all file buckets in Step 5 of `follow-up-review`) in a **single turn** with multiple `invoke_subagent` calls.
- After launching subagents, stop calling tools and wait for their completion messages (reactive wakeup — do not poll).
- Wait until every launched subagent in the stage has reported back before aggregating results or processing verdicts.
- If a subagent reports a transient error or omits a required published output (for example, a domain summary note or QA's Analysis Note / Test Checklist thread), send a targeted `send_message` to that existing subagent to complete the missing step rather than restarting the whole review.

## Deterministic Script Fast Paths (Budget Optimization)

Use the bundled zero-token Python helpers under `{canonical_root}/scripts/` instead of LLM subagents for mechanical GitLab/git fetching and follow-up batching. Both helpers read `GITLAB_PERSONAL_ACCESS_TOKEN` and `GITLAB_API_URL` from `~/.gemini/config/mcp_config.json` (falling back to `~/.claude/.mcp.json` or env vars). If a helper fails due to missing local credentials or custom auth, fall back to the canonical subagents.

### `sissy-squad` Steps 2 & 2b (`fetch_mr.py fetch-review`)

Replace the `parse-mr-metadata` and `fetch-mr-diffs` subagent calls with a single command:

```bash
python3 "{canonical_root}/scripts/fetch_mr.py" fetch-review --mr-url "$ARGUMENTS"
```

- It parses the MR URL, fetches metadata via GitLab REST API, extracts the authored-only git diff (preserving exact 40-character `diff_refs` SHAs), writes `{out_dir}/mr_data.json` and `{out_dir}/mr_diff.patch`, and prints a compact metadata + per-file `+/-` summary JSON to stdout.
- Use `changed_files_summary` (plus targeted reads of `{mr_diff_path}` only when ambiguous) for Step 3b inline agent recommendations.
- In Step 7, pass `{mr_diff_path}`, `{mr_data_path}`, the changed-file list, and `{worktree_path}` to every review subagent so each reviewer reads the full diff and worktree files directly without bloating the orchestrator prompt.

### `follow-up-review` Steps 1, 2, 3 & 5 (`fetch_mr.py fetch-followup` + `batch_followup.py`)

1. **Steps 1 & 2 (Metadata + Discussions + Prep):** Replace `parse-mr-metadata` and the MCP pagination part of `classify-mr-discussions` with:

   ```bash
   python3 "{canonical_root}/scripts/fetch_mr.py" fetch-followup --mr-url "$ARGUMENTS"
   ```

   This writes `{run_dir}/mr_meta.json`, `{run_dir}/page_N.json`, `{run_dir}/filtered.json`, and `{run_dir}/worksheet.json`, and prints `project_id`, `mr_iid`, `source_branch`, `description`, `diff_refs`, `total_unresolved`, `untouched_count`, and `to_classify_count`.

   - If `to_classify_count == 0`, skip `classify-mr-discussions`, skip worktree creation, and jump directly to Step 7 (post summary) with `addressed_count = 0` and `disagreement_count = 0`.
   - If `to_classify_count > 0`, spawn `classify-mr-discussions` on `Model="flash"` with `run_dir={run_dir}` and `worksheet_path={worksheet_path}`. Instruct it to skip Steps 1–3 of `agents/classify-mr-discussions.md` (already completed), read `{worksheet_path}`, perform Step 4 (write `{run_dir}/classification.json`), run Step 5 (`classify_discussions.py assemble`, which persists `{run_dir}/result.json`), and return **only** a tiny JSON summary `{result_path, total_unresolved, addressed_count, disagreement_count, untouched_count, warnings}` — do **not** re-emit the full `result.json` payload in its reply.

2. **Step 3 (`fetch-mr-diffs`):** Skip spawning `fetch-mr-diffs` completely — `source_branch`, `description`, and `diff_refs` are already in `{run_dir}/mr_meta.json`.

3. **Step 5 (Batched Thread Evaluators from Disk):** After provisioning `{worktree_path}` (Step 3b) and running Discovery (Step 4), build evaluator batches directly from `{run_dir}/result.json`:

   ```bash
   python3 "{canonical_root}/scripts/batch_followup.py" --result "{run_dir}/result.json" --project-root "{worktree_path}"
   ```

   This reconciles counts, preserves complete note bodies from disk, keeps every file's threads together, isolates large/disagreement-heavy files, and packs small single-thread files into balanced `{run_dir}/batch-NN.json` files.

   - Launch **one `thread-evaluator` subagent per batch** in a single parallel turn, passing `{batch.path}`, `{worktree_path}`, and `{architecture_context}`.
   - Tell each evaluator to read `{batch.path}` completely, read each file in `files[]` once from `{worktree_path}/{file_path}` (falling back to thread text for general comments or deleted files), and return one flat JSON array of verdicts covering every `discussion_id` in the batch.
   - Before Step 6, verify every expected `discussion_id` from `batches_manifest.json` is present in the flattened verdicts.

## Large Tool Outputs and Diffs

- When `run_command` or `call_mcp_tool` truncates output and saves the full payload to a file, read the saved file completely (paging via `read_file` or a small `python3` snippet in `run_command`) — never reconstruct diffs or JSON from a truncated preview.
- In `sissy-squad`, keep the fetched MR diff payload on disk (`{mr_data_path}` / `{mr_diff_path}` under `/tmp/sissy-agy-XXXXXX/`) and pass those paths alongside the changed-file list and `{worktree_path}` so every reviewer reads the full diff and worktree files directly without bloating the orchestrator prompt.

## Interactive Picker (`zenity` / macOS `osascript`)

In `sissy-squad` Step 3c, run the picker bash block (`zenity` on Linux/macOS, or `osascript` fallback on macOS) via `run_command` with `WaitMsBeforeAsync: 10000` and `NotificationTimeoutSeconds: 600`. If the command backgrounds while waiting for the user to click OK/Cancel, stop calling tools and wait for the completion notification; do not kill or re-run it. If the block prints `PICKER_UNAVAILABLE`, stop and report the install instructions instead of continuing.

## Jira Requirements (When Referenced)

When a canonical agent (such as `agents/qa.md`) needs to read a referenced Jira issue and no global Jira MCP server is enabled:

1. Check if the `idk-jira` skill is available and use it to fetch the issue and comments.
2. If `idk-jira` is unavailable or fails, fall back to the `browser-use` skill if available.
3. If Jira cannot be accessed, continue the review and clearly note the unavailable Jira context in the output rather than blocking the entire review.

## Clear MR Comments (`clear-mr-comments`)

In `commands/clear-mr-comments.md` Step 2, resolve `GITLAB_PERSONAL_ACCESS_TOKEN` and `GITLAB_API_URL` from `~/.gemini/config/mcp_config.json` first, falling back to `~/.claude/.mcp.json` if not present there.

## Completion and Cleanup

Follow all canonical summary, desktop notification, and `git worktree remove --force` cleanup steps, including on downstream failure paths once a worktree has been created.
