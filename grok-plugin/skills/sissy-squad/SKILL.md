---
name: sissy-squad
description: Configure agents, provision an isolated git worktree, and run a comprehensive multi-agent code review on a GitLab merge request. Use only when the user explicitly invokes /sissy-squad with a merge request URL.
disable-model-invocation: true
---

# Sissy Squad

Treat the complete text supplied after this skill invocation as `$ARGUMENTS`.

1. Resolve the plugin root as two directories above the directory that contains this `SKILL.md` (the directory that contains `.cursor-plugin/plugin.json`).
2. Read `runtime-adapter.md` from the plugin root completely.
3. Read `canonical/commands/sissy-squad.md` from the plugin root completely.
4. Execute the canonical command once, substituting the skill arguments for `$ARGUMENTS` and applying only the Grok Build host translations in `runtime-adapter.md`.

Keep the canonical command and its referenced agent and rule files authoritative.
