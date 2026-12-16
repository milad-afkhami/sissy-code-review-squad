# Sissy Code Review Squad

A multi-agent code review plugin for Claude Code, Codex CLI, Antigravity, and Grok Build that reviews GitLab merge requests across **19 specialized domains** organized into `frontend`, `backend`, and `fullstack` profiles.

## The Squad

### Shared Agents (all profiles)

| Agent | Key | Focus Area | Blocking Criteria |
|-------|-----|------------|-------------------|
| 🔒 **SecuSissy** | `security` | Security | Auth/IDOR bypass, XSS/injection, exposed secrets, PII leaks |
| 🧹 **KISS Sissy** | `code-quality` | Code Quality | Massive functions, unmaintainable code |
| 📚 **Detached-HEAD Sissy** | `git` | Git | Secrets in commits, broken MR hygiene |
| ✅ **BugSlayer Sissy** | `qa` | QA | Missing requirements, critical bugs |
| 🧪 **HardToPlease Sissy** | `test-confidence` | Test Confidence | False confidence, missing scenarios, weak assertions |

### Frontend Agents (`frontend` / `fullstack` profiles)

| Agent | Key | Focus Area | Blocking Criteria |
|-------|-----|------------|-------------------|
| 🦯 **Colorblind Sissy** | `accessibility` | Accessibility | WCAG A/AA violations |
| ⚡ **TurboSissy** | `cwv` | Core Web Vitals | LCP/CLS/INP regressions, heavy client bundles |
| 🌐 **Canonical Sissy** | `seo` | SEO | Hidden content, missing meta tags |
| 🎨 **ChicSissy** | `styling` | Styling | Design system violations, broken layouts |
| ⚛️ **Hooked Sissy** | `react` | React | Hook violations, missing cleanup, missing keys |
| 📝 **Unknown Sissy** | `typescript` | TypeScript | `any` types, unsafe assertions |

### Backend Agents (`backend` / `fullstack` profiles)

| Agent | Key | Focus Area | Blocking Criteria |
|-------|-----|------------|-------------------|
| 🧳 **Immigrant Sissy** | `migrations` | Migrations & Data Integrity | Deploy-breaking migrations, hot-table locks, unsafe cascades/floats |
| 👯 **Join Sissy** | `queries` | Queries | N+1 queries, unbounded scans, unsafe bulk writes |
| 🍄 **ACID Sissy** | `locks-transactions` | Locks & Transactions | Network I/O in `atomic()`, deadlocks, pooling-unsafe locks |
| 👷 **Worker Sissy** | `background-jobs` | Background Jobs | Unrouted/default queues, non-idempotent tasks, unbounded retries |
| 🍞 **Stale Sissy** | `caching` | Caching | `KEYS *`, fail-open locks/quotas, cross-tenant keys, stampedes |
| 🔌 **Throttled Sissy** | `runtime-resources` | Runtime & Resources | Worker/event-loop blocking, unbounded memory loads, leaks |
| ⚖️ **Lawyer Sissy** | `api-contracts` | API Contracts | Breaking payload changes, bad HTTP semantics, non-idempotent writes |
| 🐕 **Watchdog Sissy** | `resilience` | Resilience & Observability | Missing timeouts, swallowed exceptions, blind failure paths |

## Installation

### Claude Code

```bash
claude plugins install sissy-code-review-squad
```

### Codex CLI

```bash
codex plugin marketplace add milad-afkhami/sissy-code-review-squad --ref v2.5.6
codex plugin add sissy-code-review-squad@sissy-code-review-squad
```

Restart Codex after installation so it discovers the new skills.

### Grok Build

```bash
python3 scripts/install_grok_plugin.py --replace
```

Reload Grok Build, then invoke `/sissy-squad` with a GitLab merge request URL. `gitlab-mcp` must already be configured in `~/.cursor/mcp.json`.

## Quick Start

1. **Install the plugin** (see above)

2. **Run a review** on any GitLab MR from either runtime:

   Claude Code:

   ```text
   /sissy-code-review-squad:sissy-squad https://gitlab.com/your-org/your-project/-/merge_requests/123
   ```

   Codex CLI:

   ```text
   $sissy-squad https://gitlab.com/your-org/your-project/-/merge_requests/123
   ```

On each run, a zenity dialog shows MR-based agent recommendations (without
prefilling your saved checkboxes) and asks which agents to enable (saved to
`.sissy/review-config.yml`). The squad then reviews the MR in an **isolated git
worktree** — your working tree, including uncommitted changes, is never touched —
and posts comments directly to GitLab.

When the developer replies to the threads, run the follow-up to verify the fixes:

```text
/sissy-code-review-squad:follow-up-review https://gitlab.com/your-org/your-project/-/merge_requests/123
$follow-up-review https://gitlab.com/your-org/your-project/-/merge_requests/123
```

Both commands are self-contained: they provision the worktree from the MR's own
source branch and remove it when done. There is no separate setup step.

## Configuration

`sissy-squad` shows an interactive picker (`zenity` on Linux/macOS, native `osascript` fallback on macOS) each run and writes your selection to `.sissy/review-config.yml`. Set `profile` to `frontend` (default for existing configs), `backend`, or `fullstack` (auto-detected on new repos):

```yaml
profile: frontend  # frontend | backend | fullstack

agents:
  # Shared
  security:
    enabled: true
  code-quality:
    enabled: true
  git:
    enabled: true
  qa:
    enabled: true
  test-confidence:
    enabled: true
  # Frontend
  accessibility:
    enabled: true
  cwv:
    enabled: true
  seo:
    enabled: false    # Disable for non-web projects
  styling:
    enabled: true
  react:
    enabled: true
  typescript:
    enabled: true
```

When upgrading, if `.sissy/review-config.yml` is absent and `.claude/review-config.yml` exists, the next `sissy-squad` run copies the legacy file unchanged to `.sissy/`. Existing `performance:` entries are automatically mapped to `cwv:`.

## Comment Format

All review comments use consistent severity prefixes:

| Prefix | Meaning | Blocking? |
|--------|---------|-----------|
| `❗ [blocking]` | Must fix before merge | Yes |
| `💡 [suggestion]` | Recommended improvement | No |
| `💅 [nit]` | Style preference | No |
| `❓ [question]` | Needs clarification | No |

## Project Documentation Discovery

Discovery automatically indexes all documentation in your repository (`AGENTS.md`, `CLAUDE.md`, `.agents/skills/`, `.claude/rules/`, `docs/`, nested `AGENTS.md`/`README.md`) and generously reads everything relevant to each MR's changed files, preserving concrete runtime constraints verbatim for all reviewers.

## How It Works

```
┌─────────────────────────────────────────────────────────────┐
│                    CODE REVIEW PIPELINE                     │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│  1. PARSE MR METADATA                                       │
│     └── Extract project ID and MR IID from URL              │
│                                                             │
│  2. FETCH MR DATA                                           │
│     └── Get MR details + diffs (incl. source branch)        │
│                                                             │
│  3. CONFIGURE AGENTS                                        │
│     └── recommend agents → zenity picker → review-config    │
│                                                             │
│  4. PROVISION WORKTREE                                      │
│     └── Detached mirror of origin/<source_branch> in /tmp   │
│         (your working tree is never touched)                │
│                                                             │
│  5. ARCHITECTURE DISCOVERY                                  │
│     └── Gather project context from the worktree            │
│                                                             │
│  6. PARALLEL REVIEW                                         │
│     └── All enabled agents review simultaneously            │
│                                                             │
│  7. SUMMARY + CLEANUP                                       │
│     └── Post summary to MR, then remove the worktree        │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

## Prerequisites

- **Claude Code CLI** (v1.0.0 or later) or **Codex CLI** with plugin support
- **Git** (any version with worktree support — 2.5+)
- **GitLab MCP Server** configured with access token
- **GitLab Project** with merge requests
- **zenity** — for the agent-selection dialog (`sudo apt install zenity`; if absent, the review falls back to your existing `.sissy/review-config.yml`)
- **notify-send** (`libnotify`) — for the completion desktop notification (optional)

### GitLab MCP Setup

The plugin uses the GitLab MCP server already configured in the runtime; it does
not install or own the server or its credentials. For Codex, verify the existing
configuration with `codex mcp list`. For Claude Code, a configuration has this
shape:

```json
{
  "mcpServers": {
    "gitlab-mcp": {
      "command": "npx",
      "args": ["-y", "@anthropic/gitlab-mcp"],
      "env": {
        "GITLAB_TOKEN": "your-gitlab-token",
        "GITLAB_URL": "https://gitlab.com"
      }
    }
  }
}
```

## Commands

| Runtime | Command | Description |
|---------|---------|-------------|
| Claude Code | `/sissy-code-review-squad:sissy-squad <MR_URL>` | Pick agents, provision a worktree, run the full review, clean up |
| Codex CLI | `$sissy-squad <MR_URL>` | Run the same canonical initial-review workflow |
| Claude Code | `/sissy-code-review-squad:follow-up-review <MR_URL>` | Verify developer fixes on addressed threads and resolve/reply |
| Codex CLI | `$follow-up-review <MR_URL>` | Run the same canonical follow-up workflow |
| Claude Code only | `/sissy-code-review-squad:clear-mr-comments <MR_URL>` | Remove all Sissy discussions and notes from an MR |

## Example Output

After running the command, you'll see:

1. **Individual comments** posted to specific lines in the MR
2. **Agent summary notes** from each agent with their findings
3. **Final summary** with aggregated results:

```markdown
## Comprehensive Code Review Summary

### Review Results by Agent

| Agent | ❗ Blocking | 💡 Suggestions | 💅 Nits |
|-------|------------|----------------|---------|
| 🦯 Colorblind Sissy | 1 | 3 | 2 |
| 🔒 SecuSissy | 0 | 1 | 0 |
| ⚡ TurboSissy | 0 | 2 | 1 |
| ... | ... | ... | ... |
| **Total** | **1** | **12** | **8** |

### Verdict
⚠️ **CHANGES REQUESTED** - Blocking issues must be resolved
```

## Troubleshooting

### "Project not found" error
- Verify the MR URL is correct and accessible
- Check your GitLab token has `read_api` scope
- Ensure the project path matches exactly

### "No MR found for branch" error
- The MR might not exist yet - create it first
- Check if the MR is in a different state (closed, merged)

### Agents not posting comments
- Verify GitLab token has `api` scope (not just `read_api`)
- Check if the MR allows comments from your account

### Configuration not loading
- Ensure `.sissy/review-config.yml` is valid YAML
- Check the file path is exactly `.sissy/review-config.yml`

## Contributing

Contributions are welcome! Please see [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

## License

MIT License - see [LICENSE](LICENSE) for details.

---

**Built with 💜 for better code reviews**
