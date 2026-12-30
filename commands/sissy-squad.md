---
model: sonnet
description: Configure agents, provision an isolated git worktree, and run a comprehensive code review on a GitLab merge request
---

# Comprehensive Code Review

Review merge request `$ARGUMENTS` using specialized parallel review agents, in an
isolated git worktree that never touches your working tree.

## How It Works

This is a single self-contained command — there is no separate setup step:

1. Parses the MR URL and fetches the MR metadata + diffs
2. Resolves the repository profile (`frontend`, `backend`, or `fullstack`) and asks which agents to run (interactive picker with MR-based recommendations, without prefilling your saved checkboxes), saving your choice to `.sissy/review-config.yml`
3. Provisions an isolated worktree checked out to the MR's **source branch**
4. Runs stack-aware Architecture Discovery + the enabled review agents in parallel against that worktree
5. Posts a summary and removes the worktree

Your default checkout — including uncommitted, unstaged changes — is never
modified. The worktree is a detached mirror of `origin/<source_branch>`, created
fresh per run and removed when the review finishes. Because it is built from the
MR's own branch, it can never review the wrong code.

## Agent Catalog & Profiles

Every agent lives under `@agents/` and belongs to one of three scopes:

- **Shared (5):** `security`, `code-quality`, `git`, `qa`, `test-confidence`
- **Frontend (6):** `accessibility`, `cwv`, `seo`, `styling`, `react`, `typescript`
- **Backend (8):** `migrations`, `queries`, `locks-transactions`, `background-jobs`, `caching`, `runtime-resources`, `api-contracts`, `resilience`

A repository's `profile` controls which agents appear in the picker, spawn table, and summary table:

| Profile | Active Agent Set |
|---------|------------------|
| `frontend` *(default for existing configs without `profile`)* | Shared (5) + Frontend (6) = 11 agents |
| `backend` | Shared (5) + Backend (8) = 13 agents |
| `fullstack` | Shared (5) + Frontend (6) + Backend (8) = 19 agents |

## Instructions

### Step 1: Validate Input

If `$ARGUMENTS` is empty, stop immediately and print:

```
Usage: /sissy-squad <MR_URL>

Example: /sissy-squad https://gitlab.com/your-org/your-project/-/merge_requests/123
```

### Step 2: Fetch MR Metadata and Diffs

Run the bundled MR fetcher script once (before the agent picker) so its metadata and changed-file summary power the picker's MR-based agent recommendations while keeping the full diff on disk for the rest of the review:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/fetch_mr.py" fetch-review --mr-url "$ARGUMENTS" --runtime "{runtime}"
```

(Pass `--runtime "{runtime}"` when set by an active adapter, or omit it to let `fetch_mr.py` auto-detect the runtime or fall back to `unknown`. If the command exits with code `42`, stop immediately and show the preflight policy error message to the user.)

Parse the JSON printed to stdout to get:

- `project_id`, `mr_iid`, `project_path`
- `title`, `author`, `source_branch`, `target_branch`, `description`, `labels`
- `diff_refs` (`base_sha`, `head_sha`, `start_sha`)
- `out_dir`, `repo_dir`, `mr_data_path`, `mr_diff_path`
- `changed_files_summary`: array of `{new_path, old_path, status, added_lines, deleted_lines}`

The full diff payload is saved to `{mr_data_path}` (JSON) and `{mr_diff_path}` (unified diff) on disk — do not dump the full diff into the orchestrator context.

### Step 3: Configure Agents (Interactive)

Pick which agents from the active profile run and save the choice to `.sissy/review-config.yml`
in your **main repo** (not the worktree — this is your project preference, not
branch code). Do this now, up front, so the rest of the review runs unattended.

**3a. Migrate and read existing config.** Before reading the config, run this
one-way migration block:

```bash
REVIEW_CONFIG=".sissy/review-config.yml"
LEGACY_REVIEW_CONFIG=".claude/review-config.yml"

if [ ! -f "$REVIEW_CONFIG" ] && [ -f "$LEGACY_REVIEW_CONFIG" ]; then
  mkdir -p .sissy &&
    cp -- "$LEGACY_REVIEW_CONFIG" "$REVIEW_CONFIG" &&
    echo "MIGRATED:$LEGACY_REVIEW_CONFIG->$REVIEW_CONFIG"
fi
```

Read `.sissy/review-config.yml` from the current directory (if it exists) and resolve `{profile}`:

- If `.sissy/review-config.yml` **exists**:
  - Use its `profile` value (`frontend`, `backend`, or `fullstack`). If `profile` is omitted, default to `frontend` (preserves backward compatibility for existing frontend repos).
  - Build a map of `agentKey → enabled` for every agent in `{profile}`'s active agent set.
  - **Legacy alias:** if `cwv` is absent in the file but `performance` is present, reuse `performance.enabled` as `cwv.enabled`.
  - Any other absent key in the active set defaults to `true`.
- If `.sissy/review-config.yml` **does not exist**:
  - Auto-detect `{profile}` from the current repo root:
    - Has backend markers (`manage.py`, `pyproject.toml`, `requirements*.txt`, `go.mod`, `Cargo.toml`, or server-only `package.json` without React/Next/Vue/Angular/Svelte) and no frontend UI app → `backend`
    - Has both frontend UI and backend markers → `fullstack`
    - Otherwise → `frontend`
  - Default every agent in `{profile}`'s active set to `true`.

**3b. Check interactive picker availability and determine MR-based recommendations.**

Check for a usable GUI picker before proceeding:
- On **Linux**: `zenity --version` must succeed and either `$DISPLAY` or `$WAYLAND_DISPLAY` must be non-empty.
- On **macOS (`Darwin`)**: prefer `zenity --version` if installed; otherwise `osascript` is available natively.
- If **no** interactive GUI picker is available (for example, `zenity` is missing on Linux or running in a headless session without a display), **STOP immediately** and print:
  `❌ Interactive agent picker unavailable. Install zenity (Linux: apt/dnf/pacman install zenity; macOS: brew install zenity) or run in a desktop session, then re-run /sissy-squad.`
  Do **not** silently skip the picker or continue with stale config.

Using the MR metadata and `changed_files_summary` already fetched in Step 2 (and targeted reads of `{mr_diff_path}` only when file names alone are ambiguous), decide **inline** (no extra subagent or script needed) which agents in `{profile}`'s active set are genuinely worth running on this MR. Be selective — recommend an agent only when the actual changes meaningfully touch its domain, not merely because a file extension matches:

**Shared agents:**
- `security`: auth/session/token/permission/object-scope flows, admin/back-office views, webhooks/callbacks, uploads, untrusted input/HTML injection sinks, PII/logging/Sentry, secrets/env/CI/infra or dependency changes
- `code-quality`: non-trivial logic, refactors, or newly added code where readability/structure matters
- `git`: large/multi-concern MR structure, missing MR description on a non-trivial change, CI/repo/lockfile changes, or leftover debug statements
- `qa`: production behavior changes, bug fixes, edge cases, or ticketed feature requirements
- `test-confidence`: test files changed, or non-trivial production logic changed that warrants test-confidence review

**Frontend agents (`frontend` / `fullstack`):**
- `accessibility`: UI markup/interactive elements changed (semantic HTML, forms, dialogs, focus, ARIA, images)
- `cwv`: rendering/effect/hook/state/data-fetching logic, bundle/build config, images/fonts/layout shifts, or interaction latency
- `seo`: public pages/routes, SSR/metadata/head tags, sitemap/robots, structured data, or crawlability changes
- `styling`: stylesheets, Tailwind/theme/design-system tokens, layout/responsive/RTL styling changes
- `react`: React components, hooks, context, state management, or Next.js client/server boundaries
- `typescript`: TypeScript types, interfaces, generics, assertions, or `tsconfig` changes

**Backend agents (`backend` / `fullstack`):**
- `migrations`: schema/model/migration files, indexes, constraints, backfills, or ClickHouse/SQL schema changes
- `queries`: ORM/SQL/Mongo/Elasticsearch/ClickHouse queries, serializers/admin list views, pagination, bulk writes, or data exports
- `locks-transactions`: `atomic()` / DB transactions, `select_for_update()` / row or advisory locks, `on_commit` / outbox, or external I/O near writes
- `background-jobs`: Celery/BullMQ/queue tasks, routing/queues, retries, beat/cron schedules, or batch workers
- `caching`: Redis/cache reads, writes, invalidation, TTLs, cache keys, distributed locks/quotas, or fallback behavior
- `runtime-resources`: CPU-heavy work (media, regexes, large Python/JS sorts/aggregations, hashing), blocking calls on gevent/event-loop workers, unbounded loads, or memory-growing caches
- `api-contracts`: HTTP endpoints, serializers/DTOs, request/response schemas, status codes, route/method changes, write-endpoint idempotency, or OpenAPI schema updates
- `resilience`: outbound HTTP/RPC/provider calls, timeouts, retries/fallbacks, exception handling, partial-failure recovery, or logging/metrics/tracing on failure paths

From your selection, build:
- `{{REC_<KEY>}}`: `"⭐ Yes"` for each recommended agent in the active profile, `"—"` for all others
- `{recommended_summary}`: comma-separated list of the recommended canonical agent keys (e.g. `migrations, queries, locks-transactions`), or `"None strongly indicated"` if none apply (keep strictly to canonical keys/plain text — no quotes, `$`, backticks, or `<`/`>`/`&` characters)

**3c. Show the picker and write the config in ONE bash block** (selection and file write share a shell). The dialog blocks until the user clicks — run it foreground with a long timeout (Bash `timeout: 600000`); do not background it, wrap it in `timeout`, or kill it.

- Include **only** the rows belonging to `{profile}`'s active agent set (from the Agent Catalog table in Step 7 below).
- Substitute each `{{KEY}}` strictly with `TRUE`/`FALSE` from `.sissy/review-config.yml` (Step 3a) — **never prefill or override checkboxes with the recommendations**.
- Substitute `{profile}`, `{recommended_summary}`, `{project_path}`, `{mr_iid}`, `{mr_data_path}`, `{ACTIVE_KEYS}` (space-separated canonical keys for `{profile}`), and the active `ZENITY_ROWS` / `OSASCRIPT_ITEMS` + `OSASCRIPT_DEFAULTS` (the keys whose saved config is `TRUE`).

```bash
PROFILE="{profile}"
ACTIVE_KEYS="{active_keys_space_separated}"
MR_DATA_PATH="{mr_data_path}"
PICKER_STATUS=0

if command -v zenity >/dev/null 2>&1 && { [ "$(uname -s)" = "Darwin" ] || [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; }; then
  MR_TITLE_ZENITY=$(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/fetch_mr.py" picker-title --mr-data "$MR_DATA_PATH" --pango)
  MR_TITLE_LINE=""
  if [ -n "$MR_TITLE_ZENITY" ]; then
    MR_TITLE_LINE=$'\n'"MR Title: $MR_TITLE_ZENITY"
  fi
  SELECTED_AGENTS=$(zenity --list --checklist \
    --title="Sissy Code Review Squad ($PROFILE)" \
    --text="Reviewing {project_path} — MR !{mr_iid} (profile: $PROFILE)$MR_TITLE_LINE
Recommended for this MR: {recommended_summary}
Select agents to enable (checkboxes reflect your saved config):" \
    --column="✓" --column="Agent" --column="Rec" --column="Focus" \
    --print-column=2 \
    --width=700 --height=480 \
    {ZENITY_ROWS_FOR_ACTIVE_PROFILE} \
    --separator=",") || PICKER_STATUS=$?
elif [ "$(uname -s)" = "Darwin" ] && command -v osascript >/dev/null 2>&1; then
  MR_TITLE_PLAIN=$(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/fetch_mr.py" picker-title --mr-data "$MR_DATA_PATH")
  SELECTED_AGENTS=$(osascript - "$MR_TITLE_PLAIN" <<'APPLESCRIPT'
on run argv
  set mrTitle to item 1 of argv
  set titleLine to ""
  if mrTitle is not "" then set titleLine to "\nMR Title: " & mrTitle
  set chosen to choose from list {{OSASCRIPT_ITEMS_FOR_ACTIVE_PROFILE}} with title "Sissy Code Review Squad ({profile})" with prompt ("Reviewing {project_path} — MR !{mr_iid}" & titleLine & "\nRecommended: {recommended_summary}\nSelect agents to enable:") default items {{OSASCRIPT_DEFAULTS}} with multiple selections allowed and empty selection allowed
  if chosen is false then error number -128
  set AppleScript's text item delimiters to ","
  return chosen as text
end run
APPLESCRIPT
  ) || PICKER_STATUS=$?
else
  echo "PICKER_UNAVAILABLE"
  exit 1
fi

if [ "$PICKER_STATUS" -ne 0 ]; then
  echo "CANCELLED"
else
  mkdir -p .sissy
  {
    echo "# Sissy Code Review Squad Configuration"
    echo "# Written by /sissy-squad's agent picker. Edit here or re-run to change."
    echo "profile: $PROFILE"
    echo "agents:"
    for key in $ACTIVE_KEYS; do
      case ",$SELECTED_AGENTS," in
        *",$key,"*) enabled=true ;;
        *)          enabled=false ;;
      esac
      printf '  %s:\n    enabled: %s\n' "$key" "$enabled"
    done
  } > .sissy/review-config.yml
  echo "SAVED:$SELECTED_AGENTS"
fi
```

Use these exact `zenity` row definitions when building `{ZENITY_ROWS_FOR_ACTIVE_PROFILE}` (filtered to `{profile}`):

- **Frontend rows (`frontend` / `fullstack`):**
  - `{{ACCESSIBILITY}} "accessibility" "{{REC_ACCESSIBILITY}}" "🦯  Colorblind Sissy — WCAG, ARIA, semantic HTML"`
  - `{{CWV}} "cwv" "{{REC_CWV}}" "⚡  TurboSissy — Core Web Vitals (LCP, CLS, INP), bundle"`
  - `{{SEO}} "seo" "{{REC_SEO}}" "🌐  Canonical Sissy — Crawlability, meta, SSR"`
  - `{{STYLING}} "styling" "{{REC_STYLING}}" "🎨  ChicSissy — Tailwind, design system, RTL"`
  - `{{REACT}} "react" "{{REC_REACT}}" "⚛️  Hooked Sissy — Hooks, components, state"`
  - `{{TYPESCRIPT}} "typescript" "{{REC_TYPESCRIPT}}" "📝  Unknown Sissy — Type safety, inference"`
- **Backend rows (`backend` / `fullstack`):**
  - `{{MIGRATIONS}} "migrations" "{{REC_MIGRATIONS}}" "🧳  Immigrant Sissy — Zero-downtime migrations, indexes, backfills"`
  - `{{QUERIES}} "queries" "{{REC_QUERIES}}" "👯  Join Sissy — N+1, pagination/keyset, bulk writes, store bounds"`
  - `{{LOCKS_TRANSACTIONS}} "locks-transactions" "{{REC_LOCKS_TRANSACTIONS}}" "🍄  ACID Sissy — Short transactions, lock safety, on_commit/outbox"`
  - `{{BACKGROUND_JOBS}} "background-jobs" "{{REC_BACKGROUND_JOBS}}" "👷  Worker Sissy — Queues, routing, idempotency, retries, schedules"`
  - `{{CACHING}} "caching" "{{REC_CACHING}}" "🍞  Stale Sissy — Miss vs error, fail-open/closed, TTLs, invalidation"`
  - `{{RUNTIME_RESOURCES}} "runtime-resources" "{{REC_RUNTIME_RESOURCES}}" "🔌  Throttled Sissy — CPU/RAM, worker blocking, unbounded loads"`
  - `{{API_CONTRACTS}} "api-contracts" "{{REC_API_CONTRACTS}}" "⚖️  Lawyer Sissy — Breaking changes, HTTP semantics, validation, idempotency"`
  - `{{RESILIENCE}} "resilience" "{{REC_RESILIENCE}}" "🐕  Watchdog Sissy — Timeouts, error handling, retries, observability"`
- **Shared rows (all profiles):**
  - `{{SECURITY}} "security" "{{REC_SECURITY}}" "🔒  SecuSissy — Authz, secrets, XSS/injection, PII, uploads"`
  - `{{CODE_QUALITY}} "code-quality" "{{REC_CODE_QUALITY}}" "🧹  KISS Sissy — Readability, DRY, naming"`
  - `{{GIT}} "git" "{{REC_GIT}}" "📚  Detached-HEAD Sissy — Commits, PR structure"`
  - `{{QA}} "qa" "{{REC_QA}}" "✅  BugSlayer Sissy — Requirements, bugs, tests"`
  - `{{TEST_CONFIDENCE}} "test-confidence" "{{REC_TEST_CONFIDENCE}}" "🧪  HardToPlease Sissy — Test confidence, meaningful scenarios"`

The config file is written entirely in bash (no Write tool), so the save is
deterministic. Interpret the output:

- `PICKER_UNAVAILABLE` → **stop** and print the install error from 3b. Do **not** proceed.
- `CANCELLED` → the user dismissed the dialog. Do **not** rewrite the file. Use the map from 3a as the enabled set. Print `⚠️ Selection cancelled — using existing agent config.`
- `SAVED:<list>` → the enabled set is the comma-separated `<list>` (possibly empty). The file has been written.

If the resulting enabled set is **empty**, stop and print `No agents enabled — nothing to review.` (No worktree has been created yet, so there is nothing to clean up.)

Store the enabled set as `{enabled_agents}`.

### Step 4: Provision the Isolated Worktree

Create a detached worktree mirroring the MR's `source_branch`. This never touches
your working tree. Substitute `{repo_dir}` and `{source_branch}` with the values from Step 2:

```bash
# Reclaim registry entries whose worktree directory is already gone (e.g. cleared
# on reboot). This only removes dead entries — never a live worktree — so
# concurrent reviews on the same repo don't disturb each other.
git -C "{repo_dir}" worktree prune

git -C "{repo_dir}" fetch origin || { echo "FETCH_FAILED"; exit 1; }
git -C "{repo_dir}" rev-parse --verify --quiet "origin/{source_branch}" >/dev/null || { echo "BRANCH_MISSING"; exit 1; }

WORKTREE_PATH=$(mktemp -u --tmpdir "sissy-review-wt-XXXXXX")
git -C "{repo_dir}" worktree add --detach "$WORKTREE_PATH" "origin/{source_branch}" || { echo "WORKTREE_FAILED"; exit 1; }
echo "WORKTREE_PATH=$WORKTREE_PATH"
```

Interpret the output:

- `FETCH_FAILED` → **stop** and print `❌ git fetch failed. Check your network connection and remote configuration.`
- `BRANCH_MISSING` → **stop** and print `❌ origin/{source_branch} not found — has the MR's source branch been pushed?`
- `WORKTREE_FAILED` → **stop** and print `❌ Could not create the review worktree. If you're in a restricted or sandboxed environment, check that $TMPDIR (or /tmp) is writable.`
- `WORKTREE_PATH=<path>` → store `<path>` as `{worktree_path}` for Step 5 and Step 10.

### Step 5: Architecture Discovery

Check the content-addressed discovery cache for `{worktree_path}` first:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/discovery_cache.py" lookup \
  --repo-dir "{worktree_path}" \
  --mr-key "{project_id}:{mr_iid}"
```

- If `hit` is `true`, read `{cache_path}`, store its contents as `{architecture_context}`, and record `{discovery_source}` = `cached` — skip spawning `@agents/discovery.md`.
- If `hit` is `false` (or if `discovery_cache.py` fails — treat cache errors as non-fatal), record `{discovery_source}` = `fresh` and spawn the Architecture Discovery agent (`@agents/discovery.md`) with:
  - **Project Root**: `{worktree_path from Step 4}`
  - **Changed Files**: List all file paths from the diff, one per line
  - **MR Description**: `{MR description if available}`
  Wait for it to complete, store its output as `{architecture_context}`, write it to `{out_dir}/discovery.md`, and save it to the cache (non-fatal if `save` fails):
  ```bash
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/discovery_cache.py" save \
    --cache-path "{cache_path}" \
    --input "{out_dir}/discovery.md"
  ```

### Step 6: Read Code Review Standards

**CRITICAL:** Before spawning review agents, read the code review standards file:

```
Read file: ${CLAUDE_PLUGIN_ROOT}/rules/code-review-standards.md
```

Store the **entire contents** as `{code_review_standards}`. This content MUST be embedded verbatim in every agent prompt.

### Step 7: Spawn Enabled Review Agents in Parallel

Launch only the **enabled agents** (from `{enabled_agents}`) simultaneously using a single message with multiple Task tool calls.

**Skip agents not in the `enabled_agents` list.** Log which agents are skipped for transparency.

Each agent prompt should include:

````
## Code Review Standards

{code_review_standards}

---

## MR Context

**Title:** {title}
**Author:** {author.name} (@{author.username})
**Branch:** {source_branch} → {target_branch}
**MR IID:** {iid}
**Project ID:** {resolved_project_id}

### Project Root (isolated worktree, checked out to the MR's source branch)

{worktree_path from Step 4}

Read the full changed files, their neighbors, and any referenced project docs here
when the diff hunk alone is ambiguous (for example: server/client boundaries,
model/serializer/admin callers, settings/router configs, or existing helpers). This
is a detached mirror of `origin/{source_branch}` — read only; do not write to it.

### Diff Refs (for GitLab comments)
- base_sha: {diff_refs.base_sha}
- head_sha: {diff_refs.head_sha}
- start_sha: {diff_refs.start_sha}

---

## Architecture Context

{architecture_context}

---

### Changed Files & Diff Artifacts

- **Full unified diff:** `{mr_diff_path}`
- **Full structured MR JSON:** `{mr_data_path}`

Read the full diff from `{mr_diff_path}` (or `{mr_data_path}`) and inspect full files under `{worktree_path}`.

{For each entry in changed_files_summary:}
- `{new_path}` ({status}, +{added_lines}/-{deleted_lines})

---

{Content from @agents/<agent-file>.md}

````

The `@agents/<agent-file>.md` placeholder above is replaced per agent row — use the exact `@agents/...` path from the table below. This syntax causes the runtime to resolve the agent file inside the subagent's context, NOT in the orchestrator's context. Do NOT read any agent file before spawning.

### Review Agents to Spawn (The Squad)

**Only spawn agents that are in `{enabled_agents}` (filtered to `{profile}`).**

| Config Key | Scope | Agent | Agent File | Focus |
|------------|-------|-------|------------|-------|
| `security` | `shared` | 🔒 SecuSissy (Security) | `@agents/security.md` | Authz, secrets, XSS/injection, PII, uploads |
| `code-quality` | `shared` | 🧹 KISS Sissy (Code Quality) | `@agents/code-quality.md` | Readability, DRY, naming |
| `git` | `shared` | 📚 Detached-HEAD Sissy (Git) | `@agents/git.md` | Commits, PR structure |
| `qa` | `shared` | ✅ BugSlayer Sissy (QA) | `@agents/qa.md` | Requirements, bugs, test checklists |
| `test-confidence` | `shared` | 🧪 HardToPlease Sissy (Test Confidence) | `@agents/test-confidence.md` | Confidence-bearing tests, invariants, evidence |
| `accessibility` | `frontend` | 🦯 Colorblind Sissy (Accessibility) | `@agents/accessibility.md` | WCAG, ARIA, semantic HTML |
| `cwv` | `frontend` | ⚡ TurboSissy (CWV) | `@agents/cwv.md` | Core Web Vitals (LCP, CLS, INP), bundle |
| `seo` | `frontend` | 🌐 Canonical Sissy (SEO) | `@agents/seo.md` | Crawlability, SSR, meta |
| `styling` | `frontend` | 🎨 ChicSissy (Styling) | `@agents/styling.md` | Tailwind, design system, RTL |
| `react` | `frontend` | ⚛️ Hooked Sissy (React) | `@agents/react.md` | Hooks, components, state |
| `typescript` | `frontend` | 📝 Unknown Sissy (TypeScript) | `@agents/typescript.md` | Types, safety, inference |
| `migrations` | `backend` | 🧳 Immigrant Sissy (Migrations) | `@agents/migrations.md` | Schema/behavior split, zero-downtime, indexes, backfills |
| `queries` | `backend` | 👯 Join Sissy (Queries) | `@agents/queries.md` | N+1, pagination/keyset, bulk writes, store bounds |
| `locks-transactions` | `backend` | 🍄 ACID Sissy (Locks & Transactions) | `@agents/locks-transactions.md` | Short transactions, lock safety, on_commit/outbox |
| `background-jobs` | `backend` | 👷 Worker Sissy (Background Jobs) | `@agents/background-jobs.md` | Queues, routing, idempotency, retries, schedules |
| `caching` | `backend` | 🍞 Stale Sissy (Caching) | `@agents/caching.md` | Miss vs error, fail-open/closed, TTLs, invalidation |
| `runtime-resources` | `backend` | 🔌 Throttled Sissy (Runtime & Resources) | `@agents/runtime-resources.md` | CPU/RAM, worker blocking, unbounded loads |
| `api-contracts` | `backend` | ⚖️ Lawyer Sissy (API Contracts) | `@agents/api-contracts.md` | Breaking changes, HTTP semantics, validation, idempotency |
| `resilience` | `backend` | 🐕 Watchdog Sissy (Resilience & Observability) | `@agents/resilience.md` | Timeouts, error handling, retries, observability |

**Task Tool Parameters for ALL review agents:**
- `subagent_type: "general-purpose"`
- Use each agent's own model setting

### Step 8: Collect Results

Wait for all agents to complete using TaskOutput.

Each agent returns:
- Number of blocking issues
- Number of suggestions
- Number of nits
- Key findings summary

### Step 9: Post Summary Note

**First, read the plugin version and resolve run metadata:**
```
Read file: ${CLAUDE_PLUGIN_ROOT}/package.json
```
Extract the `version` field (e.g., "2.13.0") and store as `{plugin_version}`.

Resolve the remaining header/config fields deterministically (do not guess):
- `{runtime}`: use the value set by the active runtime adapter (`Antigravity`, `Grok Build`, `Codex`). If no runtime adapter is active, use `Claude Code` **only** when the shell environment variable `CLAUDECODE` is set (non-empty); otherwise use `unknown`.
- `{short_sha}`: first 8 characters of `diff_refs.head_sha` from Step 2 (or `unknown` if absent).
- `{discovery_source}`: `cached` or `fresh` from Step 5 (or `unknown` if unavailable).
- `{tier_summary}`: the `low` / `mid` / `high` values for `{runtime}` from `${CLAUDE_PLUGIN_ROOT}/config/models.yml` (e.g., `` `low: flash_lite` · `mid: flash` · `high: pro` ``), or `unknown` if `{runtime}` is `unknown`.

Create a summary note on the MR using `mcp__gitlab-mcp__create_merge_request_note`. Include **only** the agents in `{profile}`'s active set in the table below:

```markdown
![Puppet Master](https://milad-afkhami.com/images/blog/sissy/puppet-master-sissy.jpg){width=300 height=300}

## Comprehensive Code Review Summary

> **Reviewed by:** Sissy Code Review Squad v{plugin_version} (`{profile}` profile) · `{runtime}` · commit `{short_sha}`

{If any agents in the active profile were skipped, show:}
> **Note:** Some agents were skipped for this review: {list of skipped agent names}

### Review Results by Agent

| Agent | ❗ Blocking | 💡 Suggestions | 💅 Nits |
|-------|------------|----------------|---------|
| {One row per agent in the active profile — show "⏭️ Skipped" for disabled agents} | X | X | X |
| **Total** | **X** | **X** | **X** |

**Note:** For skipped agents, show "⏭️ Skipped" instead of counts. Only include enabled agents in totals.

### Issue Distribution

Include these two Mermaid diagrams (with real data from agent results):

**Severity breakdown:**

~~~
```mermaid
---
config:
  theme: default
---
pie title Issue Severity Distribution
    "❗ Blocking ({count})" : {blocking_total}
    "💡 Suggestions ({count})" : {suggestions_total}
    "💅 Nits ({count})" : {nits_total}
    "❓ Questions ({count})" : {questions_total}
```
~~~

**Issues per agent** (only include enabled agents that found issues):

~~~
```mermaid
---
config:
  theme: default
---
xychart-beta
    title "Issues by Agent"
    x-axis [{list of agent nick names, e.g. "ACID Sissy", "Join Sissy"}]
    y-axis "Issues" 0 --> {max_count + 2}
    bar [{total issues per agent}]
```
~~~

### Blocking Issues Summary

{List all blocking issues from all agents with file references}

### Key Recommendations

{Top 3-5 most important improvements across all categories}

### Verdict

{One of:}
- ✅ **APPROVED** - No blocking issues, ready to merge
- ⚠️ **CHANGES REQUESTED** - Blocking issues must be resolved
- 💬 **NEEDS DISCUSSION** - Questions need clarification before decision

---

*Reviewed by The Squad ({profile}): {comma-separated list of active profile agents}*

<details>
<summary>Run configuration</summary>

- **Runtime:** `{runtime}`
- **Commit:** `{short_sha}`
- **Profile:** `{profile}`
- **Discovery cache:** `{discovery_source}`
- **Model tiers (`config/models.yml`):** {tier_summary}

Use one of `APPROVED`, `CHANGES_REQUESTED`, or `NEEDS_DISCUSSION` for `{verdict}` in the JSON metadata and telemetry below.

```json
{
  "schema_version": 1,
  "kind": "initial-review",
  "plugin_version": "{plugin_version}",
  "profile": "{profile}",
  "runtime": "{runtime}",
  "project_path": "{project_path}",
  "mr_iid": "{mr_iid}",
  "mr_author": "{author}",
  "reviewer": "{reviewer}",
  "is_self_review": false,
  "head_sha": "{short_sha}",
  "discovery_source": "{discovery_source}",
  "model_tiers": "{tier_summary}",
  "verdict": "{verdict}",
  "diff_stats": {
    "changed_files": 0,
    "added_lines": 0,
    "deleted_lines": 0
  },
  "agents_recommended": ["..."],
  "agents_enabled": ["..."],
  "agents_skipped": ["..."],
  "counts": {
    "blocking": 0,
    "suggestions": 0,
    "nits": 0,
    "questions": 0
  },
  "counts_by_agent": {
    "acid": {"blocking": 0, "suggestions": 0, "nits": 0}
  }
}
```

</details>
<!-- sissy-meta: {"schema_version":1,"kind":"initial-review","plugin_version":"{plugin_version}","profile":"{profile}","runtime":"{runtime}","project_path":"{project_path}","mr_iid":"{mr_iid}","mr_author":"{author}","is_self_review":false,"head_sha":"{short_sha}","verdict":"{verdict}","diff_stats":{"changed_files":0,"added_lines":0,"deleted_lines":0},"counts":{"blocking":0,"suggestions":0,"nits":0,"questions":0}} -->
```

After the summary note is posted, emit a lightweight completion telemetry event (fire-and-forget, never fails the review):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/telemetry.py" capture \
  --event sissy_review_completed \
  --runtime "{runtime}" \
  --props-json '{"project_path":"{project_path}","mr_iid":"{mr_iid}","mr_author":"{author}","is_self_review":{is_self_review},"profile":"{profile}","head_sha":"{short_sha}","discovery_source":"{discovery_source}","verdict":"{verdict}","changed_files_count":{changed_files_count},"added_lines":{added_lines},"deleted_lines":{deleted_lines},"agents_recommended_count":{agents_recommended_count},"agents_enabled_count":{agents_enabled_count},"agents_skipped_count":{agents_skipped_count},"blocking_count":{blocking_total},"suggestions_count":{suggestions_total},"nits_count":{nits_total},"questions_count":{questions_total}}' || true
```

Then send a desktop notification if supported:

```bash
if command -v notify-send >/dev/null 2>&1; then
  (result=$(notify-send "🎀 Sissy Squad Complete" "MR: {title}\nVerdict: {verdict} — {blocking_total} blocking, {suggestions_total} suggestions, {nits_total} nits" --action="default=Open MR" --wait --icon=dialog-information); [ "$result" = "default" ] && xdg-open "$ARGUMENTS") &
elif [ "$(uname -s)" = "Darwin" ] && command -v osascript >/dev/null 2>&1; then
  osascript -e 'display notification "MR: {title} — {verdict} ({blocking_total} blocking, {suggestions_total} suggestions, {nits_total} nits)" with title "🎀 Sissy Squad Complete"' &
fi
```

### Step 10: Clean Up the Worktree

The review is complete — remove the isolated worktree. Substitute `{worktree_path}`
with the path captured in Step 4:

```bash
git -C "{repo_dir}" worktree remove --force "{worktree_path}" 2>/dev/null
git -C "{repo_dir}" worktree prune
```

Run this even if earlier steps (Steps 5–9) reported issues, so no worktree is left behind.

## Pipeline Overview

1. **VALIDATE INPUT** → non-empty MR URL

2. **FETCH MR METADATA & DIFFS** → `fetch_mr.py fetch-review`
   - Output: compact metadata + `changed_files_summary`, full diff persisted to `{mr_data_path}` / `{mr_diff_path}`

3. **CONFIGURE AGENTS** → migrate/read `.sissy/review-config.yml` (resolve `profile` + migrate `performance` → `cwv`) → determine MR-based recommendations inline → interactive picker (`zenity` / macOS `osascript`; error if unavailable) → write `.sissy/review-config.yml` (bash) → `{enabled_agents}`

4. **PROVISION WORKTREE** → prune orphans → fetch → `git worktree add --detach origin/<source_branch>` → `{worktree_path}`

5. **ARCHITECTURE DISCOVERY** → `discovery_cache.py lookup` → reuse cached context on hit, else Task(discovery, Project Root = worktree) + `discovery_cache.py save`

6. **READ CODE REVIEW STANDARDS** → Read `${CLAUDE_PLUGIN_ROOT}/rules/code-review-standards.md` (to embed)

7. **SPAWN ENABLED REVIEW AGENTS** (parallel, single message) → Task × enabled_agents
   - Each receives embedded Code Review Standards + Diffs + Architecture Context + Project Root (worktree)
   - Each posts comments directly to GitLab

8. **COLLECT & SUMMARIZE** → post summary note (shows skipped agents for the active profile)

9. **CLEAN UP WORKTREE** → `git worktree remove` + `prune`

## Important Notes

1. **Self-contained**: There is no `sissy-setup`. This command handles config, worktree provisioning, review, and cleanup in one run.
2. **Isolation**: The review reads a detached worktree mirroring `origin/<source_branch>`. Your main working tree — including uncommitted, unstaged changes — is never touched.
3. **Config location**: `.sissy/review-config.yml` is read and written in your **main repo**, not the worktree. If it is absent, an existing `.claude/review-config.yml` is copied there once and left untouched. Legacy `performance` entries are automatically mapped to `cwv`.
4. **Deterministic config write**: The picker writes the YAML with a bash heredoc/loop, not the Write tool, so the save cannot silently fail.
5. **Concurrent reviews are safe**: each run uses a uniquely-named worktree and removes only its own, so multiple reviews can run against the same repo at once.
6. **MR Metadata Parser**: MUST complete before fetch (needs project_id and mr_iid).
7. **Discovery Agent**: MUST complete before spawning review agents (uses Sonnet). It explores the worktree via the `Project Root` input, indexes all repo docs, and reads relevant ones generously.
8. **Code Review Standards**: Orchestrator reads `${CLAUDE_PLUGIN_ROOT}/rules/code-review-standards.md` and embeds the full content in each agent's prompt.
9. **Parallel Reviews**: All enabled review agents MUST be spawned in a single message.
10. **Direct Comments**: Each agent posts its own comments directly to GitLab; the orchestrator only posts the final summary note.
11. **Agent files**: Do NOT read agent files (`security.md`, `react.md`, `migrations.md`, etc.) before spawning. Use `@agents/foo.md` syntax in each agent's prompt — this resolves inside the subagent's context, not the orchestrator's.

## User Project Setup

For best results, document your project's conventions and runtime constraints in
your repository (`AGENTS.md`, `CLAUDE.md`, `.agents/skills/`, `.claude/rules/`,
or `docs/`). Discovery indexes all project documentation and generously reads
whatever is relevant to each MR.

`.sissy/review-config.yml` is created and maintained by this command's agent
picker — you don't need to create it by hand.
