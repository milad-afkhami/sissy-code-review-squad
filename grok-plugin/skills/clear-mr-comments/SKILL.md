---
name: clear-mr-comments
description: Remove all discussions and notes from a GitLab merge request to prepare for a fresh review. Use only when the user explicitly invokes /clear-mr-comments with a merge request URL.
disable-model-invocation: true
---

# Clear MR Comments

Treat the complete text supplied after this skill invocation as `$ARGUMENTS`.

1. Resolve the plugin root as two directories above the directory that contains this `SKILL.md` (the directory that contains `.cursor-plugin/plugin.json`).
2. Read `runtime-adapter.md` from the plugin root completely.
3. Read `canonical/commands/clear-mr-comments.md` from the plugin root completely.
4. Execute the canonical command once, substituting the skill arguments for `$ARGUMENTS` and applying only the Grok Build host translations in `runtime-adapter.md`.

Keep the canonical command and its referenced agent files authoritative.
