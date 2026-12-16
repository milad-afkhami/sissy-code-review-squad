---
name: follow-up-review
description: Follow-up review for a GitLab merge request. Provisions an isolated worktree, evaluates addressed and disagreed threads, and resolves or replies. Use only when the user explicitly invokes /follow-up-review with a merge request URL.
disable-model-invocation: true
---

# Follow-Up Review

Treat the complete text supplied after this skill invocation as `$ARGUMENTS`.

1. Resolve the plugin root as two directories above the directory that contains this `SKILL.md` (the directory that contains `.cursor-plugin/plugin.json`).
2. Read `runtime-adapter.md` from the plugin root completely.
3. Read `canonical/commands/follow-up-review.md` from the plugin root completely.
4. Execute the canonical command once, substituting the skill arguments for `$ARGUMENTS` and applying only the Grok Build host translations in `runtime-adapter.md`.

Keep the canonical command and its referenced agent and rule files authoritative.
