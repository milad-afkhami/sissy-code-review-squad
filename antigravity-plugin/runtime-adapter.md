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
- `Model`: map the canonical agent file's `model` frontmatter to Antigravity's `Model` parameter:

| Canonical tier | Antigravity `Model` | Agents |
| --- | --- | --- |
| `haiku` | `"flash"` | `parse-mr-metadata.md`, `fetch-mr-diffs.md` |
| `sonnet` | `"inherit"` | `discovery.md`, `classify-mr-discussions.md`, `thread-evaluator.md`, `accessibility.md`, `code-quality.md`, `git.md`, `performance.md`, `qa.md`, `react.md`, `seo.md`, `styling.md`, `test-confidence.md`, `typescript.md` |
| `opus` | `"pro"` | `security.md` |

- `Prompt`:
  1. Tell the subagent to read its canonical agent file completely via `read_file` using the absolute path `{canonical_root}/agents/<name>.md`, and follow it verbatim. Do not preload or summarize the agent file in the orchestrator.
  2. Include the exact canonical inputs required by the command (e.g., for `sissy-squad`: embedded `rules/code-review-standards.md`, MR Context, Project Root worktree path, Diff Refs, Architecture Context, Changed Files / diffs).
  3. Include this brief Antigravity tool note so the subagent uses the right MCP syntax:
     > Host translation: translate every `mcp__gitlab-mcp__<operation>` call to `call_mcp_tool(ServerName="gitlab-mcp", ToolName="<operation>", Arguments={...})` with string `project_id` and `merge_request_iid`.

### Parallel Stages and Reactive Wakeup

- Launch all enabled review agents in Step 7 of `sissy-squad` (or all file buckets in Step 5 of `follow-up-review`) in a **single turn** with multiple `invoke_subagent` calls.
- After launching subagents, stop calling tools and wait for their completion messages (reactive wakeup — do not poll).
- Wait until every launched subagent in the stage has reported back before aggregating results or processing verdicts.
- If a subagent reports a transient error or omits a required published output (for example, a domain summary note or QA's Analysis Note / Test Checklist thread), send a targeted `send_message` to that existing subagent to complete the missing step rather than restarting the whole review.

## Large Tool Outputs and Diffs

- When `run_command` or `call_mcp_tool` truncates output and saves the full payload to a file, read the saved file completely (paging via `read_file` or a small `python3` snippet in `run_command`) — never reconstruct diffs or JSON from a truncated preview.
- Verify that `diff_refs` SHAs (`base_sha`, `head_sha`, `start_sha`) returned by `fetch-mr-diffs` are complete 40-character hex strings before spawning review agents; if any SHA is shorter or malformed, fetch `diff_refs` directly via `call_mcp_tool(ServerName="gitlab-mcp", ToolName="get_merge_request", ...)` so inline thread positions never fail validation.
- In `sissy-squad`, if the full unified diff is large enough to strain a single prompt, save the complete diff to a run-specific file under `/tmp/sissy-agy-XXXXXX/mr_diff.txt`, pass the file list and per-file metadata inline, and give every reviewer the exact diff file path plus `{worktree_path}` so each reviewer reads the full diff and worktree files directly.

## Interactive Picker (`zenity`)

In `sissy-squad` Step 3c, run the `zenity` bash block via `run_command` with `WaitMsBeforeAsync: 10000` and `NotificationTimeoutSeconds: 600`. If the command backgrounds while waiting for the user to click OK/Cancel, stop calling tools and wait for the completion notification; do not kill or re-run it.

## Jira Requirements (When Referenced)

When a canonical agent (such as `agents/qa.md`) needs to read a referenced Jira issue and no global Jira MCP server is enabled:

1. Check if the `idk-jira` skill is available and use it to fetch the issue and comments.
2. If `idk-jira` is unavailable or fails, fall back to the `browser-use` skill if available.
3. If Jira cannot be accessed, continue the review and clearly note the unavailable Jira context in the output rather than blocking the entire review.

## Clear MR Comments (`clear-mr-comments`)

In `commands/clear-mr-comments.md` Step 2, resolve `GITLAB_PERSONAL_ACCESS_TOKEN` and `GITLAB_API_URL` from `~/.gemini/config/mcp_config.json` first, falling back to `~/.claude/.mcp.json` if not present there.

## Completion and Cleanup

Follow all canonical summary, desktop notification, and `git worktree remove --force` cleanup steps, including on downstream failure paths once a worktree has been created.
