# Release Guide

This is the release process for Sissy Code Review Squad across Claude Code,
Codex CLI, Antigravity, and Grok Build.

When the user invokes `RELEASE.md` to perform a release, that request authorizes
the commits, PR creation and merge, tagging, publication, and local plugin updates
in this workflow. Review the diff and verification results, then continue through
completion without asking for separate approval at each step.

## Prerequisites

- You have write access to the GitHub repository.
- Git and GitHub CLI authentication are configured.
- The intended release changes are complete and locally verified.
- The user has requested the release.

## Version Files

Keep the version synchronized in all six files:

1. `package.json`
2. `.claude-plugin/plugin.json`
3. `.claude-plugin/marketplace.json`
4. `.codex-plugin/plugin.json`
5. `antigravity-plugin/plugin.json`
6. `grok-plugin/.cursor-plugin/plugin.json`

Use semantic versioning: patch for compatible fixes, minor for compatible
features, and major for breaking changes.

## Release Process

### 1. Update All Versions

Change only the `version` value in each version file, then verify equality:

```bash
python3 - <<'PY'
import json
from pathlib import Path

paths = (
    Path("package.json"),
    Path(".claude-plugin/plugin.json"),
    Path(".claude-plugin/marketplace.json"),
    Path(".codex-plugin/plugin.json"),
    Path("antigravity-plugin/plugin.json"),
    Path("grok-plugin/.cursor-plugin/plugin.json"),
)
versions = {str(path): json.loads(path.read_text())["version"] for path in paths}
print(versions)
if len(set(versions.values())) != 1:
    raise SystemExit("version mismatch")
PY
```

### 2. Run Release Verification

```bash
python3 scripts/test_classify_discussions.py
python3 -m unittest discover -s scripts -p 'test_*.py' -v
python3 -m py_compile scripts/classify_discussions.py scripts/test_classify_discussions.py scripts/test_codex_compatibility.py scripts/test_codex_snapshot.py scripts/test_codex_followup.py scripts/test_grok_compatibility.py scripts/install_grok_plugin.py .codex-plugin/snapshot.py .codex-plugin/followup.py
python3 -m json.tool package.json >/dev/null
python3 -m json.tool .claude-plugin/plugin.json >/dev/null
python3 -m json.tool .claude-plugin/marketplace.json >/dev/null
python3 -m json.tool .codex-plugin/plugin.json >/dev/null
python3 -m json.tool .agents/plugins/marketplace.json >/dev/null
python3 -m json.tool antigravity-plugin/plugin.json >/dev/null
python3 -m json.tool grok-plugin/.cursor-plugin/plugin.json >/dev/null
agy plugin validate --strict antigravity-plugin
python3 - <<'PY'
import shutil
import subprocess
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory() as temp_dir:
    projection = Path(temp_dir) / "claude-plugin"
    shutil.copytree("claude-plugin", projection)
    subprocess.run(
        ["claude", "--plugin-dir", str(projection), "plugin", "details", "sissy-code-review-squad"],
        check=True,
    )
PY
npm pack --dry-run --json
git diff --check
```

The temporary copy materializes the projection's symlinks, matching an installed
plugin. Confirm Claude reports exactly three skills (`clear-mr-comments`,
`follow-up-review`, and `sissy-squad`) with no duplicate names. Confirm the npm
file list contains the canonical Claude command, agent, and rule files while
excluding `.codex-plugin/`, `skills/`, `antigravity-plugin/`, and `grok-plugin/`.
Codex, Antigravity, and Grok Build are distributed from their own plugin
directories rather than the Claude-oriented npm artifact.

### 3. Review the Complete Diff

Inspect `git status --short`, the complete tracked and untracked release diff,
and the verification results. Include only intended release changes, then
continue to staging and committing under the user's release authorization.

### 4. Commit the Release

Stage only the intended release files and inspect the staged diff:

```bash
git add <release-files>
git diff --cached --check
git diff --cached
git commit -m "<release-commit-message>"
```

### 5. Create and Verify the Annotated Tag

```bash
git tag -a "v<new-version>" -m "Release v<new-version>"
git tag -n99 -l "v<new-version>"
```

### 6. Push Main and the Tag

```bash
git push origin main
git push origin "v<new-version>"
```

### 7. Publish the GitHub Release

Write release notes to a Markdown file and publish them without shell-embedded
multiline text:

```bash
gh release create "v<new-version>" \
  --title "v<new-version>" \
  --notes-file "/absolute/path/to/release-notes.md"
gh release view "v<new-version>"
```

Release notes should describe user-visible features, configuration migrations,
compatibility, and the full changelog link.

### 8. Update Claude Code Locally

Use the command spelling supported by the installed Claude CLI:

```bash
claude plugin update sissy-code-review-squad@sissy-code-review-squad
claude plugin details sissy-code-review-squad@sissy-code-review-squad
```

If the local CLI uses `plugins` rather than `plugin`, follow `claude --help`.
The details output must list exactly the three canonical Claude commands, with
no duplicate `sissy-squad` or `follow-up-review` entry.

### 9. Install the Released Codex Plugin

Codex marketplaces are pinned to a Git ref. `marketplace upgrade` refreshes the
existing pin; it does **not** move an older release tag to the new tag.

For an existing installation, replace this marketplace's old pin and reinstall:

```bash
codex plugin marketplace remove sissy-code-review-squad --json
codex plugin marketplace add milad-afkhami/sissy-code-review-squad --ref "v<new-version>" --json
codex plugin add sissy-code-review-squad@sissy-code-review-squad --json
```

For a first installation, skip only the `remove` command. Operate on this named
marketplace only. Confirm `add` reports the intended plugin version.

### 10. Install the Grok Build Plugin Locally

```bash
python3 scripts/install_grok_plugin.py --replace
```

Confirm `~/.cursor/plugins/local/sissy-code-review-squad/.cursor-plugin/plugin.json` matches the released version and the installed tree has exactly `clear-mr-comments`, `follow-up-review`, and `sissy-squad`. Tell the user to reload Grok Build; keep the running session intact.

### 11. Verify Local State and Report

```bash
codex plugin marketplace list --json
codex plugin list --json
```

Confirm the released version is installed and enabled, the cached manifest is
valid, `$sissy-squad` and `$follow-up-review` exist, and no Codex
`$clear-mr-comments` skill exists. Inspect the installed manifest and
`skills/*/SKILL.md` files for these checks; use Claude's `plugin details` inventory
from Step 8 for its three commands. Standard CLI inventory and installed files
are sufficient: no model conversation, custom configuration, or custom discovery
probe is required.

Report the PR/release links, verification results, and local installed versions.
Tell the user to restart Codex and Claude Code sessions to load the
update; keep their running sessions intact.

## Release Notes Template

```markdown
## What's Changed

### Features
- ...

### Configuration
- ...

### Compatibility
- ...

**Full Changelog**: https://github.com/milad-afkhami/sissy-code-review-squad/compare/v<previous-version>...v<new-version>
```

## Verification Checklist

- [ ] All six version files match.
- [ ] Automated tests, JSON validation, package dry run, and diff check pass.
- [ ] The complete diff and verification results were reviewed before commit.
- [ ] The annotated tag exists locally and on GitHub.
- [ ] The GitHub release is published with the intended notes.
- [ ] The local Claude plugin update completed.
- [ ] The Codex marketplace points to the released tag.
- [ ] The Codex plugin is installed and enabled.
- [ ] CLI inventories and cached commands/skills are verified; restart guidance was provided.

## Rollback

Do not delete a published release or remote tag as a routine recovery step. Those
actions affect other users and require explicit approval after confirming the
exact tag and release. Prefer a forward fix or a reviewed revert release when
the published artifact has already been consumed.
