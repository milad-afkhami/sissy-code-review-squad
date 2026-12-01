---
name: follow-up-review
description: Follow-up review for a GitLab MR — provisions an isolated worktree, evaluates addressed and disagreed threads, and resolves or replies.
---

# Follow-Up Review

Treat the complete text supplied after this skill invocation as `$ARGUMENTS`.

1. Resolve the plugin root as two directories above this `SKILL.md`.
2. Read `runtime-adapter.md` from the plugin root completely.
3. Read `canonical/commands/follow-up-review.md` from the plugin root completely.
4. Execute the canonical command once, substituting the skill arguments for `$ARGUMENTS` and applying only the Antigravity host translations in `runtime-adapter.md`.

Keep the canonical command and its referenced agent and rule files authoritative.
