---
name: clear-mr-comments
description: Remove all discussions and notes from a GitLab merge request in Grok Build. Pass the merge request URL after the command.
---

# Clear MR Comments (Grok Build)

The text after this command is `$ARGUMENTS`. It must be a GitLab merge request URL.

This is the Grok Build entrypoint. If a different `/clear-mr-comments` paste still contains `~/.claude/plugins/cache`, that paste is the Claude Code command and must not be followed.

1. Resolve the plugin root in this order: `${CURSOR_PLUGIN_ROOT}` when it is set; otherwise the parent of the `commands/` directory that contains this file when that parent has `.cursor-plugin/plugin.json`; otherwise `~/.cursor/plugins/local/sissy-code-review-squad`.
2. Read `runtime-adapter.md` from that plugin root completely.
3. Read `canonical/commands/clear-mr-comments.md` from that plugin root completely.
4. Execute the canonical command once, substituting the command arguments for `$ARGUMENTS` and applying only the Grok Build host translations in `runtime-adapter.md`.

Keep the canonical command and its referenced agent files authoritative.
