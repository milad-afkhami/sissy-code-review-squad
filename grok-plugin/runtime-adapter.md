# Claude Command to Grok Build Runtime Adapter

Apply this adapter only to Grok Build host mechanics. Keep the selected canonical command and every canonical agent and rule file authoritative. Do not paraphrase, add custom review policies, dampen findings, reorder steps, or change comment formats, summary formats, control flow, or cleanup rules.

## Resolve Inputs and Paths

- `$ARGUMENTS` and `{$ARGUMENTS}` mean the complete text supplied after the skill invocation.
- Resolve the absolute plugin root as the directory that contains `.cursor-plugin/plugin.json`. From a skill file, that is two directories above the directory containing `SKILL.md`.
- Resolve `{canonical_root}` as `{plugin_root}/canonical`.
- `${CLAUDE_PLUGIN_ROOT}` means that resolved absolute `{canonical_root}` path (so `${CLAUDE_PLUGIN_ROOT}/rules/code-review-standards.md`, `${CLAUDE_PLUGIN_ROOT}/scripts/classify_discussions.py`, and `${CLAUDE_PLUGIN_ROOT}/package.json` all resolve directly under `{canonical_root}`).
- Resolve canonical relative paths (`commands/...`, `agents/...`, `rules/...`, `scripts/...`, `package.json`) under `{canonical_root}` — never from the reviewed repository or temporary worktree.
- Run canonical `Read file:` steps with the Read tool. Run canonical bash blocks with the Shell tool.
- Set `{runtime}` to `Grok Build` for GitLab summary notes, and pass `--runtime "Grok Build"` to `scripts/apply_verdicts.py`.

## GitLab MCP Translation

Grok Build exposes the configured GitLab MCP server as a dynamic tool namespace. The user's server name is `gitlab-mcp`. Translate every canonical `mcp__gitlab-mcp__<operation>(...)` call as follows:

1. Call `GetDynamicTools` with pattern `gitlab` and choose the namespace for that server.
2. Call `GetDynamicTools` for that namespace and tool, and follow the returned schema.
3. Call `CallDynamicTool` with that namespace, `toolName` set to `<operation>`, and the canonical arguments.

Key argument rules:

- Pass `project_id` and `merge_request_iid` as strings.
- For inline review threads (`create_merge_request_thread`), pass `position` with `base_sha`, `head_sha`, `start_sha`, `position_type: "text"`, `new_path`, `old_path`, and `new_line` (for added/context lines) or `old_line` (for deleted lines).
- For non-line threads such as QA's Test Checklist, call `create_merge_request_thread` with NO `position` parameter.
- For agent-level and orchestrator summaries, call `create_merge_request_note`.

### Preflight Check

Before creating a worktree or posting to GitLab, verify that a GitLab MCP namespace is available. If it is missing or fails authentication, stop before side effects and tell the user to configure the `gitlab-mcp` server in Grok Build MCP settings (`~/.cursor/mcp.json`). Do not print tokens or other secret values.

## Subagents and Parallel Execution

Translate `@agents/<name>.md` and Claude `Task` / `TaskOutput` calls to Grok Build's Task tool. Do not spawn a pre-registered copy of the canonical agent file: its frontmatter model is Claude-only, and Grok Build does not expand `$ARGUMENTS` inside that file.

- `subagent_type`: `"generalPurpose"` (full Read, Shell, and dynamic MCP access).
- `description`: short role title (for example, `"Security Reviewer"`, `"Thread Evaluator"`).
- `model`: read `{canonical_root}/config/models.yml` once at the start of the run, look up the agent's tier under `agents.<name>` (`low` / `mid` / `high`, defaulting to `mid` if unlisted), and pass `tiers.<tier>.grok` as the Task `model`. Do not use the agent file's frontmatter model.
- Do not set `run_in_background`. The Task tool returns the subagent result; there is no separate `TaskOutput` wait.
- `prompt`:
  1. Tell the subagent to read its canonical agent file completely with the Read tool at `{canonical_root}/agents/<name>.md`, and follow it verbatim. Do not preload or summarize the agent file in the orchestrator. Treat the context below as that file's `$ARGUMENTS`.
  2. For `sissy-squad` review agents, tell each subagent to read `{canonical_root}/rules/code-review-standards.md` completely with the Read tool instead of copy-pasting the full standards text into every prompt, and pass the canonical MR Context, Project Root worktree path, Diff Refs, Architecture Context, and Changed Files / diff path.
  3. Include this brief Grok Build tool note so the subagent uses the right MCP syntax:
     > Host translation: translate every `mcp__gitlab-mcp__<operation>` call to `GetDynamicTools` (pattern `gitlab`) plus `CallDynamicTool` on that namespace with `toolName` `<operation>`. Pass `project_id` and `merge_request_iid` as strings.

### Parallel Stages

- Launch all enabled review agents in Step 7 of `sissy-squad` (or all file batches in Step 5 of `follow-up-review`) in a **single message** with multiple Task calls.
- Wait until every launched subagent in the stage has returned before aggregating results or processing verdicts.
- If a subagent reports a transient error or omits a required published output (for example, a domain summary note or QA's Analysis Note / Test Checklist thread), resume that same subagent with a targeted completion prompt rather than restarting the whole review.

## Large Tool Outputs and Diffs

- When a tool result is saved to a file, Read that file completely. Never reconstruct diffs or JSON from a truncated preview.
- In `sissy-squad`, keep the fetched MR diff payload on disk (`{mr_data_path}` / `{mr_diff_path}` from `fetch_mr.py`) and pass those paths alongside the changed-file list and `{worktree_path}` so every reviewer reads the full diff and worktree files directly.

## Interactive Picker (`zenity` / macOS `osascript`)

In `sissy-squad` Step 3c, run the picker bash block via the Shell tool with `block_until_ms` of `600000`. If the command backgrounds while waiting for the user to click OK/Cancel, wait for the completion notification; do not kill or re-run it. If the block prints `PICKER_UNAVAILABLE`, stop and report the install instructions instead of continuing.

## Jira Requirements (When Referenced)

When a canonical agent (such as `agents/qa.md`) needs to read a referenced Jira issue and no global Jira MCP server is enabled:

1. Check if the `idk-jira` skill is available and use it to fetch the issue and comments.
2. If `idk-jira` is unavailable or fails, fall back to the `browser-use` skill if available.
3. If Jira cannot be accessed, continue the review and clearly note the unavailable Jira context in the output rather than blocking the entire review.

## Clear MR Comments (`clear-mr-comments`)

In `commands/clear-mr-comments.md` Step 2, resolve `GITLAB_PERSONAL_ACCESS_TOKEN` and `GITLAB_API_URL` from `~/.cursor/mcp.json` (`mcpServers.gitlab-mcp.env`) first, falling back to `~/.claude/.mcp.json` if not present there. If `GITLAB_API_URL` already ends with `/api/v4`, use it as `BASE_URL`; otherwise append `/api/v4`. Never print the token.

`scripts/fetch_mr.py` reads `~/.cursor/mcp.json` after the Antigravity, Codex, and Claude credential files. Environment variables still win.

## Completion and Cleanup

Follow all canonical summary, desktop notification, and `git worktree remove --force` cleanup steps, including on downstream failure paths once a worktree has been created.
