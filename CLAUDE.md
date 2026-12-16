# Claude Code — Project Guidelines

## Commit and Release Authorization

Follow the user's authorization for commits and releases. When the user invokes
`RELEASE.md` to perform a release, complete its commits, PR creation and merge,
tagging, publication, and local plugin updates without requesting repeated
approval. Inspect the complete diff and run the required checks before committing.

## Release Process

The full release process is documented in [RELEASE.md](RELEASE.md).

## Current Review Reliability Work

Read [the Codex review handoff](docs/codex-review-handoff.md) for the released
baseline, validated findings, and the next agreed patch before implementation.

## Agent File Reference Syntax

Two distinct patterns are used in command and agent files — **do not confuse them**:

| Syntax | Meaning | Used for |
|--------|---------|----------|
| `@agents/foo.md` | Invoke `foo` as a subagent | `classify-mr-discussions`, `discovery`, `thread-evaluator`, specialist reviewers |
| `${CLAUDE_PLUGIN_ROOT}/rules/foo.md` | Read file contents and embed verbatim in the prompt | `code-review-standards` |

Using `${CLAUDE_PLUGIN_ROOT}/...` on an agent file would embed its raw markdown text into the prompt instead of running it as a subagent — a silent correctness bug.

## Key Architecture Facts

- **`scripts/fetch_mr.py`** — Deterministic Python script (replaced `fetch-mr-diffs` and `parse-mr-metadata` in `v2.10.0`). Fetches MR metadata + diffs via GitLab REST API (normalizing `GITLAB_API_URL`, reading credentials from env or `~/.codex/config.toml`), handles branch checkout, and discovers child git repos in multi-repo parent workspaces (`resolve_repo_dir()`, e.g., `reval-admin/`).
- **`scripts/batch_followup.py`** — Disk-backed follow-up thread bucketing by file (`v2.10.0`), preventing orchestrator context bloat.
- **`scripts/discovery_cache.py`** — Per-MR discovery cache keyed by `--mr-key <project_id>:<mr_iid>` (`v2.11.0`), reused between `sissy-squad` and `follow-up-review`. Cross-MR repo-level caching was intentionally rejected (2026-12-16): parallel MRs finish too late to share cache, and `main` advances between staggered runs.
- **`scripts/apply_verdicts.py`** — Deterministic GitLab verdict applier for `follow-up-review` (`v2.11.0`), replacing per-thread MCP write turns. Fail-closed type validation, URL quoting, and `PartialApplyError` progress reporting.
- **`config/models.yml`** — Single source of truth for agent model tiers (`low`/`mid`/`high`) across Claude Code (`haiku`/`sonnet`/`opus`), Antigravity (`flash_lite`/`flash`/`pro`), and Codex (`gpt-6-luna`/`gpt-6-sol`). Enforced in sync with `agents/*.md` frontmatter by `scripts/test_models_config.py`; neither runtime adapter duplicates tier tables.
- **`agents/classify-mr-discussions.md`** — `low`-tier subagent. Fetches, paginates, filters, and classifies all MR discussion threads. Returns compact JSON. Discussions never touch main orchestrator context.
- **`agents/thread-evaluator.md`** — `mid`-tier subagent (downgraded from `high` in `v2.11.1`). Reads source files directly from local disk (not diff text). Source branch must be checked out before running `follow-up-review`.
- **Persisted MCP output** — When an MCP call returns >~50KB, Claude saves it to a file and passes the path. `classify-mr-discussions` detects this and reads the file via Bash. The actual format is plain JSON (`{"items": [...]}` for discussions) — NOT a wrapped `[{type:"text", text:"..."}]` format.

## Budget & Model Tier Decisions (as of 2026-12-16, `v2.11.1`)

- **Antigravity tier mapping & pricing (verified from transcripts + pricing):**
  - `flash_lite` → `gemini-3.5-flash-lite`
  - `flash` → `gemini-4-hydrogen-tiered-high` ($1.50/$0.075/$7.50 per 1M)
  - `pro` → `gemini-4-hydrogen-tiered-xhigh` ($1.50/$0.075/$7.50 per 1M)
  - `inherit` → session model (`gemini-4-neon-medium`, $3.00/$0.15/$15.00 per 1M)
- **Current tier overrides (`v2.11.1`, `c53b088`):** `typescript`, `accessibility`, `react`, `styling` → `low`; `thread-evaluator` → `mid`; `security` kept on `high`. Live MR validation of `v2.11.1` quality/cost is the next user-driven check.

