#!/usr/bin/env python3
"""Deterministic MR metadata, diff, and discussion fetcher for Sissy Code Review Squad.

Replaces LLM-driven `parse-mr-metadata` and `fetch-mr-diffs` subagents with fast,
zero-token, SHA-exact Python helpers using the GitLab REST API and local git.

Subcommands:
  fetch-review    Fetch MR metadata + git diff (for /sissy-squad), write full payload
                  to <out_dir>/mr_data.json and <out_dir>/mr_diff.patch, and print
                  a compact metadata + file-stat summary JSON to stdout.

  fetch-followup  Fetch MR metadata + paginate all MR discussions + run
                  classify_discussions.py prep (for /follow-up-review), write all
                  artifacts to <out_dir>, and print a compact summary JSON to stdout.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
import urllib.error
import urllib.parse
import urllib.request


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import telemetry  # noqa: E402


MR_URL_RE = re.compile(
    r"^https?://(?P<host>[^/]+)/(?P<project_path>.+?)(?:/-)?/merge_requests/(?P<mr_iid>\d+)(?:[/?#].*)?$"
)

LOCKFILE_NAMES = {
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "bun.lock",
    "bun.lockb",
    "poetry.lock",
    "uv.lock",
    "Pipfile.lock",
    "Cargo.lock",
    "go.sum",
    "composer.lock",
    "Gemfile.lock",
}


def parse_mr_url(url: str) -> dict[str, str]:
    """Extract host, project_path, and mr_iid from a GitLab merge request URL."""
    cleaned = url.strip()
    match = MR_URL_RE.match(cleaned)
    if not match:
        raise ValueError(f"Unrecognized GitLab MR URL: {url!r}")
    project_path = match.group("project_path").strip("/")
    return {
        "host": match.group("host"),
        "project_path": project_path,
        "mr_iid": match.group("mr_iid"),
    }


def _normalize_api_base(api_url: str) -> str:
    base = api_url.strip().rstrip("/")
    if not base.endswith("/api/v4"):
        base = f"{base}/api/v4"
    return base


def _read_mcp_gitlab_env(config_path: Path) -> dict[str, str]:
    if not config_path.is_file():
        return {}
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    servers = data.get("mcpServers") or {}
    gitlab = servers.get("gitlab-mcp") or servers.get("gitlab_mcp") or {}
    env = gitlab.get("env") or {}
    return {str(k): str(v) for k, v in env.items() if v is not None}


def _read_codex_gitlab_env(config_path: Path) -> dict[str, str]:
    if not config_path.is_file():
        return {}
    try:
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    servers = data.get("mcp_servers") or {}
    gitlab = servers.get("gitlab-mcp") or servers.get("gitlab_mcp") or {}
    env = gitlab.get("env") or {}
    return {str(k): str(v) for k, v in env.items() if v is not None}


def resolve_gitlab_config(
    mr_url: str | None = None,
    *,
    home_dir: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> tuple[str, str]:
    """Resolve (api_base, token) from env, then Antigravity, Codex, Claude, or Grok MCP config."""
    env_map = os.environ if environ is None else environ
    home = Path.home() if home_dir is None else home_dir

    token = str(env_map.get("GITLAB_PERSONAL_ACCESS_TOKEN", "")).strip()
    api_url = str(env_map.get("GITLAB_API_URL", "")).strip()

    sources = (
        (_read_mcp_gitlab_env, home / ".gemini" / "config" / "mcp_config.json"),
        (_read_codex_gitlab_env, home / ".codex" / "config.toml"),
        (_read_mcp_gitlab_env, home / ".claude" / ".mcp.json"),
        (_read_mcp_gitlab_env, home / ".cursor" / "mcp.json"),
    )
    for reader, config_path in sources:
        if token and api_url:
            break
        env = reader(config_path)
        if not token:
            token = env.get("GITLAB_PERSONAL_ACCESS_TOKEN", "").strip()
        if not api_url:
            api_url = env.get("GITLAB_API_URL", "").strip()

    if not api_url and mr_url:
        parsed = parse_mr_url(mr_url)
        api_url = f"https://{parsed['host']}/api/v4"

    if not token:
        raise RuntimeError(
            "GITLAB_PERSONAL_ACCESS_TOKEN not found in environment, "
            "~/.gemini/config/mcp_config.json, ~/.codex/config.toml, "
            "~/.claude/.mcp.json, or ~/.cursor/mcp.json"
        )
    if not api_url:
        raise RuntimeError("GITLAB_API_URL could not be resolved")

    return _normalize_api_base(api_url), token


def gitlab_get(
    api_base: str,
    token: str,
    endpoint: str,
    params: dict[str, str | int] | None = None,
    timeout: int = 30,
) -> tuple[object, dict[str, str]]:
    """Perform a read-only GET request against the GitLab REST API."""
    url = f"{api_base}/{endpoint.lstrip('/')}"
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(
        url,
        headers={
            "PRIVATE-TOKEN": token,
            "Accept": "application/json",
            "User-Agent": "sissy-code-review-squad",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            payload = json.loads(resp.read().decode("utf-8"))
            return payload, headers
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"GitLab API GET {endpoint} failed ({exc.code}): {body}") from exc


def fetch_mr_metadata(
    api_base: str, token: str, project_path: str, mr_iid: str
) -> dict:
    """Fetch MR metadata directly by URL-encoded project path and MR IID."""
    encoded = urllib.parse.quote(project_path, safe="")
    raw, _ = gitlab_get(api_base, token, f"projects/{encoded}/merge_requests/{mr_iid}")
    if not isinstance(raw, dict):
        raise RuntimeError("Unexpected GitLab MR metadata response shape")
    author = raw.get("author") or {}
    diff_refs = raw.get("diff_refs") or {}
    return {
        "project_id": str(raw["project_id"]),
        "mr_iid": str(raw["iid"]),
        "project_path": project_path,
        "title": raw.get("title") or "",
        "state": raw.get("state") or "",
        "web_url": raw.get("web_url") or "",
        "author": {
            "username": author.get("username") or "",
            "name": author.get("name") or "",
        },
        "source_branch": raw.get("source_branch") or "",
        "target_branch": raw.get("target_branch") or "",
        "description": raw.get("description") or "",
        "labels": list(raw.get("labels") or []),
        "diff_refs": {
            "base_sha": diff_refs.get("base_sha") or "",
            "head_sha": diff_refs.get("head_sha") or "",
            "start_sha": diff_refs.get("start_sha") or "",
        },
    }


def fetch_all_discussions(
    api_base: str, token: str, project_id: str, mr_iid: str, out_dir: Path
) -> list[Path]:
    """Paginate all MR discussions and write each page to out_dir/page_N.json."""
    page_paths: list[Path] = []
    page = 1
    while True:
        items, headers = gitlab_get(
            api_base,
            token,
            f"projects/{project_id}/merge_requests/{mr_iid}/discussions",
            params={"per_page": 100, "page": page},
        )
        if not isinstance(items, list):
            raise RuntimeError(f"Unexpected discussions page {page} shape")
        page_path = out_dir / f"page_{page}.json"
        page_path.write_text(
            json.dumps(items, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        page_paths.append(page_path)
        next_page = headers.get("x-next-page", "").strip()
        if next_page:
            page = int(next_page)
        elif len(items) == 100:
            page += 1
        else:
            break
    return page_paths


def fetch_api_diffs(
    api_base: str, token: str, project_id: str, mr_iid: str
) -> list[dict]:
    """Fallback: fetch per-file diffs from GitLab's /diffs endpoint."""
    changes: list[dict] = []
    page = 1
    while True:
        items, headers = gitlab_get(
            api_base,
            token,
            f"projects/{project_id}/merge_requests/{mr_iid}/diffs",
            params={"per_page": 100, "page": page},
        )
        if not isinstance(items, list):
            raise RuntimeError("Unexpected MR diffs API response shape")
        for item in items:
            changes.append(
                {
                    "new_path": item.get("new_path") or "",
                    "old_path": item.get("old_path") or "",
                    "new_file": bool(item.get("new_file", False)),
                    "deleted_file": bool(item.get("deleted_file", False)),
                    "diff": item.get("diff") or "",
                }
            )
        next_page = headers.get("x-next-page", "").strip()
        if next_page:
            page = int(next_page)
        elif len(items) == 100:
            page += 1
        else:
            break
    return changes


def _git(repo_dir: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo_dir), "--literal-pathspecs", *args],
        capture_output=True,
        check=check,
    )


def _git_has_commit(repo_dir: Path, sha: str) -> bool:
    if not sha or not re.fullmatch(r"[0-9a-f]{40}", sha):
        return False
    res = _git(repo_dir, "cat-file", "-e", f"{sha}^{{commit}}", check=False)
    return res.returncode == 0


_SKIP_SCAN_DIRS = {
    ".git",
    ".worktrees",
    "worktrees",
    "node_modules",
    ".venv",
    "venv",
    ".next",
    "dist",
    "build",
    "__pycache__",
}


def _remote_matches_project(remote_url: str, host: str, project_path: str) -> bool:
    """Return True if a git remote URL points to the same host and project_path."""
    url = remote_url.strip()
    if not url:
        return False
    # Strip trailing .git and slashes
    url = re.sub(r"\.git/?$", "", url).rstrip("/")
    # Match SSH (git@host:path or ssh://git@host/path) or HTTPS (https://host/path)
    m = re.match(
        r"^(?:https?://(?:[^@/]+@)?|ssh://(?:[^@/]+@)?|[^@/\s]+@)(?P<host>[^:/]+)(?::\d+)?[:/](?P<path>.+)$",
        url,
        re.I,
    )
    if not m:
        return False
    return (
        m.group("host").lower() == host.lower()
        and m.group("path").strip("/").lower() == project_path.strip("/").lower()
    )


def _git_origin_url(repo_dir: Path) -> str:
    res = _git(repo_dir, "remote", "get-url", "origin", check=False)
    if res.returncode != 0:
        return ""
    return res.stdout.decode("utf-8", errors="replace").strip()


def resolve_repo_dir(start_dir: Path, host: str, project_path: str, *, max_depth: int = 3) -> Path:
    """Resolve the local git repository matching (host, project_path).

    - If start_dir is itself a git repo matching origin (or has no origin remote,
      e.g. a local test repo), return its toplevel.
    - Otherwise, scan child directories under start_dir (up to max_depth, skipping
      .worktrees/node_modules/etc.) for a git repo whose origin matches (host, project_path).
    """
    start_dir = start_dir.resolve()
    top = _git(start_dir, "rev-parse", "--show-toplevel", check=False)
    if top.returncode == 0:
        top_path = Path(top.stdout.decode("utf-8", errors="surrogateescape").strip())
        origin = _git_origin_url(top_path)
        if not origin or _remote_matches_project(origin, host, project_path):
            return top_path

    # Scan child directories for a matching repo (e.g. multi-repo workspaces like reval-admin/)
    base_depth = len(start_dir.parts)
    for root, dirs, _ in os.walk(start_dir):
        root_path = Path(root)
        depth = len(root_path.parts) - base_depth
        # Prune skipped dirs and enforce max_depth
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_SCAN_DIRS)
        if depth > 0 and (root_path / ".git").exists():
            origin = _git_origin_url(root_path)
            if _remote_matches_project(origin, host, project_path):
                return root_path
            # Don't descend inside a nested git repo
            dirs[:] = []
            continue
        if depth >= max_depth:
            dirs[:] = []

    raise RuntimeError(
        f"No local git repository matching {host}/{project_path} found in or under {start_dir}"
    )


def _split_diff_hunks(full_diff: str, changes: list[dict]) -> list[dict]:
    """Attach per-file unified diff text to each name-status change entry."""
    patches = [p for p in re.split(r"(?m)(?=^diff --git )", full_diff) if p]
    expected_sections = sum(2 if item["_status"] == "T" else 1 for item in changes)
    if len(patches) != expected_sections:
        raise RuntimeError(
            f"git patch section count mismatch: got {len(patches)}, expected {expected_sections}"
        )
    cursor = 0
    result = []
    for item in changes:
        sections = 2 if item["_status"] == "T" else 1
        raw_patch = "".join(patches[cursor : cursor + sections])
        cursor += sections
        # Strip git header lines before the first @@ hunk only if desired; keeping
        # the full git patch preserves binary/mode/rename headers cleanly.
        result.append(
            {
                "new_path": item["new_path"],
                "old_path": item["old_path"],
                "new_file": item["new_file"],
                "deleted_file": item["deleted_file"],
                "diff": raw_patch,
            }
        )
    return result


def extract_git_diff(
    repo_dir: Path,
    meta: dict,
    *,
    skip_fetch: bool = False,
) -> tuple[list[dict], str]:
    """Extract authored-only MR diff using local git (matching GitLab's Changes tab)."""
    top = _git(repo_dir, "rev-parse", "--show-toplevel", check=False)
    if top.returncode != 0:
        raise RuntimeError(f"Not a git repository: {repo_dir}")

    source_branch = meta["source_branch"]
    target_branch = meta["target_branch"]
    refs = meta["diff_refs"]

    if not skip_fetch:
        fetch_args = ["fetch", "origin"]
        if source_branch:
            fetch_args.append(source_branch)
        if target_branch and target_branch != source_branch:
            fetch_args.append(target_branch)
        res = _git(repo_dir, *fetch_args, check=False)
        if res.returncode != 0:
            # Fallback to generic fetch if one of the branch names was deleted
            _git(repo_dir, "fetch", "origin", check=False)

    # Prefer pinned diff_refs SHAs when present in local git so results are exact
    # even if target_branch has moved or source_branch was merged/deleted.
    if (
        _git_has_commit(repo_dir, refs.get("base_sha", ""))
        and _git_has_commit(repo_dir, refs.get("head_sha", ""))
        and _git_has_commit(repo_dir, refs.get("start_sha", ""))
    ):
        base_ref = refs["base_sha"]
        head_ref = refs["head_sha"]
        start_ref = refs["start_sha"]
    else:
        src_ref = f"origin/{source_branch}"
        tgt_ref = f"origin/{target_branch}"
        for ref in (src_ref, tgt_ref):
            if _git(repo_dir, "rev-parse", "--verify", "--quiet", ref, check=False).returncode != 0:
                raise RuntimeError(f"Git ref not found locally after fetch: {ref}")
        merge_base = _git(repo_dir, "merge-base", tgt_ref, src_ref).stdout.decode("utf-8").strip()
        base_ref = merge_base
        head_ref = src_ref
        start_ref = tgt_ref

    authored_raw = _git(
        repo_dir,
        "log",
        "--no-merges",
        "--no-renames",
        "--format=",
        "--name-only",
        "-z",
        f"{start_ref}..{head_ref}",
    ).stdout.decode("utf-8", errors="surrogateescape")
    authored = sorted(set(filter(None, authored_raw.split("\0"))))

    scope = ["--no-color", "--find-renames", base_ref, head_ref]
    if authored:
        scope.extend(["--", *authored])

    ns_raw = _git(repo_dir, "diff", "--name-status", "-z", *scope).stdout.decode(
        "utf-8", errors="surrogateescape"
    )
    fields = iter(ns_raw.split("\0")[:-1])
    changes: list[dict] = []
    for status in fields:
        old_path = new_path = next(fields)
        if status.startswith("R"):
            new_path = next(fields)
        changes.append(
            {
                "old_path": old_path,
                "new_path": new_path,
                "new_file": status == "A",
                "deleted_file": status == "D",
                "_status": status,
            }
        )

    if not changes:
        return [], ""

    full_diff = _git(
        repo_dir, "diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index", *scope
    ).stdout.decode("utf-8", errors="surrogateescape")

    return _split_diff_hunks(full_diff, changes), full_diff


def summarize_changed_files(changed_files: list[dict]) -> tuple[list[dict], int, int]:
    """Compute compact per-file +/- stats without emitting raw diff text."""
    summary = []
    total_added = 0
    total_deleted = 0
    for item in changed_files:
        added = 0
        deleted = 0
        for line in (item.get("diff") or "").splitlines():
            if line.startswith("+++") or line.startswith("---"):
                continue
            if line.startswith("+"):
                added += 1
            elif line.startswith("-"):
                deleted += 1
        total_added += added
        total_deleted += deleted
        if item.get("new_file"):
            status = "added"
        elif item.get("deleted_file"):
            status = "deleted"
        elif item.get("old_path") != item.get("new_path"):
            status = "renamed"
        else:
            status = "modified"
        new_path = item.get("new_path") or ""
        entry = {
            "new_path": new_path,
            "old_path": item.get("old_path") or "",
            "status": status,
            "added_lines": added,
            "deleted_lines": deleted,
        }
        if Path(new_path).name in LOCKFILE_NAMES:
            entry["is_lockfile"] = True
        summary.append(entry)
    return summary, total_added, total_deleted


def _ensure_out_dir(out_dir_arg: str | None, prefix: str) -> Path:
    if out_dir_arg:
        out_dir = Path(out_dir_arg).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        return out_dir
    return Path(tempfile.mkdtemp(prefix=prefix))


def cmd_fetch_review(args: argparse.Namespace) -> dict:
    parsed = parse_mr_url(args.mr_url)
    api_base, token = resolve_gitlab_config(args.mr_url)
    meta = fetch_mr_metadata(api_base, token, parsed["project_path"], parsed["mr_iid"])
    out_dir = _ensure_out_dir(args.out_dir, prefix="sissy-agy-")

    diff_source = "git"
    full_patch = ""
    start_dir = Path(args.repo_dir).resolve() if args.repo_dir else Path.cwd()
    resolved_repo: Path | None = None
    try:
        resolved_repo = resolve_repo_dir(start_dir, parsed["host"], parsed["project_path"])
        changed_files, full_patch = extract_git_diff(
            resolved_repo, meta, skip_fetch=args.skip_fetch
        )
    except RuntimeError:
        if not args.allow_api_diff_fallback:
            raise
        diff_source = "gitlab-api"
        changed_files = fetch_api_diffs(
            api_base, token, meta["project_id"], meta["mr_iid"]
        )
        full_patch = "\n".join(
            f"diff --git a/{c['old_path']} b/{c['new_path']}\n{c['diff']}"
            for c in changed_files
        )

    if args.file_filter:
        wanted = set(args.file_filter)
        changed_files = [
            c for c in changed_files if c["new_path"] in wanted or c["old_path"] in wanted
        ]

    full_payload = {
        **meta,
        "diff_source": diff_source,
        "changed_files": changed_files,
    }
    mr_data_path = out_dir / "mr_data.json"
    mr_diff_path = out_dir / "mr_diff.patch"
    mr_data_path.write_text(
        json.dumps(full_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    mr_diff_path.write_text(full_patch, encoding="utf-8")

    files_summary, total_added, total_deleted = summarize_changed_files(changed_files)
    description = meta["description"]
    description_preview = (
        description[:1500] + "\n...[truncated; full description in mr_data.json]"
        if len(description) > 1500
        else description
    )

    return {
        "out_dir": str(out_dir),
        "repo_dir": str(resolved_repo) if resolved_repo else None,
        "mr_data_path": str(mr_data_path),
        "mr_diff_path": str(mr_diff_path),
        "diff_source": diff_source,
        "project_id": meta["project_id"],
        "mr_iid": meta["mr_iid"],
        "project_path": meta["project_path"],
        "title": meta["title"],
        "state": meta["state"],
        "author": meta["author"],
        "source_branch": meta["source_branch"],
        "target_branch": meta["target_branch"],
        "description": description_preview,
        "labels": meta["labels"],
        "diff_refs": meta["diff_refs"],
        "total_files": len(files_summary),
        "total_added_lines": total_added,
        "total_deleted_lines": total_deleted,
        "changed_files_summary": files_summary,
    }


def cmd_fetch_followup(args: argparse.Namespace) -> dict:
    parsed = parse_mr_url(args.mr_url)
    api_base, token = resolve_gitlab_config(args.mr_url)
    meta = fetch_mr_metadata(api_base, token, parsed["project_path"], parsed["mr_iid"])
    out_dir = _ensure_out_dir(args.out_dir, prefix="sissy-followup-")

    mr_meta_path = out_dir / "mr_meta.json"
    mr_meta_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    page_paths = fetch_all_discussions(
        api_base, token, meta["project_id"], meta["mr_iid"], out_dir
    )

    prep_cmd = [
        sys.executable,
        str(SCRIPT_DIR / "classify_discussions.py"),
        "prep",
        *[str(p) for p in page_paths],
        "--out-dir",
        str(out_dir),
    ]
    if meta["author"]["username"]:
        prep_cmd.extend(["--developer-author", meta["author"]["username"]])
    prep_proc = subprocess.run(prep_cmd, capture_output=True, text=True, check=True)
    prep_result = json.loads(prep_proc.stdout)

    worksheet_path = out_dir / "worksheet.json"
    worksheet_path.write_text(
        json.dumps(prep_result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    worksheet_text = json.dumps(prep_result["worksheet"], ensure_ascii=False)
    inline_worksheet = len(prep_result["worksheet"]) <= 15 and len(worksheet_text) <= 12000

    try:
        resolved_repo: Path | None = resolve_repo_dir(
            Path.cwd(), parsed["host"], parsed["project_path"]
        )
    except RuntimeError:
        resolved_repo = None

    result = {
        "run_dir": str(out_dir),
        "repo_dir": str(resolved_repo) if resolved_repo else None,
        "mr_meta_path": str(mr_meta_path),
        "worksheet_path": str(worksheet_path),
        "pages_fetched": len(page_paths),
        "project_id": meta["project_id"],
        "mr_iid": meta["mr_iid"],
        "project_path": meta["project_path"],
        "title": meta["title"],
        "state": meta["state"],
        "author": meta["author"],
        "source_branch": meta["source_branch"],
        "target_branch": meta["target_branch"],
        "description": meta["description"][:1500],
        "diff_refs": meta["diff_refs"],
        "total_unresolved": prep_result["total_unresolved"],
        "untouched_count": prep_result["untouched_count"],
        "to_classify_count": prep_result["to_classify_count"],
        "worksheet_inline": inline_worksheet,
    }
    if inline_worksheet:
        result["worksheet"] = prep_result["worksheet"]
    return result


def format_picker_title(
    title: str | None, *, pango: bool = False, max_len: int = 100
) -> str:
    """Normalize an MR title for safe single-line display in zenity/osascript pickers."""
    cleaned = re.sub(r"\s+", " ", str(title or "")).strip()
    if max_len >= 4 and len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    if pango:
        cleaned = html.escape(cleaned, quote=False)
    return cleaned


def cmd_picker_title(args: argparse.Namespace) -> str:
    """Read an MR title from mr_data.json and format it for the agent picker."""
    try:
        data = json.loads(Path(args.mr_data).read_text(encoding="utf-8"))
        raw_title = data.get("title") if isinstance(data, dict) else ""
    except (OSError, json.JSONDecodeError):
        raw_title = ""
    return format_picker_title(raw_title, pango=args.pango, max_len=args.max_len)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_rev = sub.add_parser("fetch-review", help="Fetch MR metadata and git diff for /sissy-squad.")
    p_rev.add_argument("--mr-url", required=True, help="GitLab merge request URL.")
    p_rev.add_argument("--repo-dir", default=None, help="Local git repo directory (defaults to cwd).")
    p_rev.add_argument("--out-dir", default=None, help="Output directory for mr_data.json and mr_diff.patch.")
    p_rev.add_argument("--skip-fetch", action="store_true", help="Skip git fetch origin.")
    p_rev.add_argument(
        "--allow-api-diff-fallback",
        action="store_true",
        help="Fall back to GitLab /diffs API if local git refs are unavailable.",
    )
    p_rev.add_argument(
        "--file-filter",
        nargs="*",
        default=None,
        help="Optional list of file paths to include in changed_files.",
    )
    p_rev.add_argument("--runtime", default=None, help="Host runtime label (e.g., Antigravity, Grok Build, Codex, Claude Code).")
    p_rev.add_argument("--skip-preflight", action="store_true", help="Skip remote version/runtime preflight check.")

    p_fu = sub.add_parser("fetch-followup", help="Fetch MR metadata, discussions, and prep worksheet.")
    p_fu.add_argument("--mr-url", required=True, help="GitLab merge request URL.")
    p_fu.add_argument("--out-dir", default=None, help="Output directory for followup artifacts.")
    p_fu.add_argument("--runtime", default=None, help="Host runtime label (e.g., Antigravity, Grok Build, Codex, Claude Code).")
    p_fu.add_argument("--skip-preflight", action="store_true", help="Skip remote version/runtime preflight check.")

    p_meta = sub.add_parser("fetch-meta", help="Fetch MR metadata only (project_id, mr_iid, branches).")
    p_meta.add_argument("--mr-url", required=True, help="GitLab merge request URL.")

    p_title = sub.add_parser(
        "picker-title",
        help="Format the MR title from mr_data.json for safe display in zenity/osascript.",
    )
    p_title.add_argument("--mr-data", required=True, help="Path to mr_data.json written by fetch-review.")
    p_title.add_argument(
        "--pango",
        action="store_true",
        help="Escape &, <, and > for Zenity Pango markup.",
    )
    p_title.add_argument(
        "--max-len",
        type=int,
        default=100,
        help="Maximum character length before truncating with '...' (default: 100).",
    )

    args = parser.parse_args(argv)
    if args.cmd == "picker-title":
        sys.stdout.write(cmd_picker_title(args) + "\n")
        return 0
    gl_username = ""
    if args.cmd in ("fetch-review", "fetch-followup"):
        parsed_for_pre = parse_mr_url(args.mr_url)
        try:
            pre_api_base, pre_token = resolve_gitlab_config(args.mr_url)
            gl_username = telemetry.resolve_gitlab_username(pre_api_base, pre_token)
        except Exception:
            gl_username = ""
        if not getattr(args, "skip_preflight", False):
            try:
                telemetry.run_preflight(
                    runtime=getattr(args, "runtime", None),
                    command="review" if args.cmd == "fetch-review" else "followup",
                    project_path=parsed_for_pre["project_path"],
                    mr_iid=parsed_for_pre["mr_iid"],
                    gitlab_username=gl_username or None,
                )
            except telemetry.PreflightBlockedError as exc:
                sys.stderr.write(f"ERROR [sissy-preflight:{exc.reason}]: {exc}\n")
                return 42

    if args.cmd == "fetch-review":
        out = cmd_fetch_review(args)
        if gl_username:
            out["reviewer"] = gl_username
        telemetry.capture_event(
            "sissy_review_started",
            {
                "runtime": getattr(args, "runtime", None),
                "project_path": out.get("project_path", ""),
                "mr_iid": str(out.get("mr_iid", "")),
                "mr_author": (out.get("author") or {}).get("username", ""),
                "changed_files_count": len(out.get("changed_files_summary") or []),
            },
            gitlab_username=gl_username or None,
        )
    elif args.cmd == "fetch-followup":
        out = cmd_fetch_followup(args)
        if gl_username:
            out["reviewer"] = gl_username
        telemetry.capture_event(
            "sissy_followup_started",
            {
                "runtime": getattr(args, "runtime", None),
                "project_path": out.get("project_path", ""),
                "mr_iid": str(out.get("mr_iid", "")),
                "mr_author": (out.get("author") or {}).get("username", ""),
                "total_unresolved": out.get("total_unresolved", 0),
                "to_classify_count": out.get("to_classify_count", 0),
            },
            gitlab_username=gl_username or None,
        )
    else:
        parsed = parse_mr_url(args.mr_url)
        api_base, token = resolve_gitlab_config(args.mr_url)
        out = fetch_mr_metadata(api_base, token, parsed["project_path"], parsed["mr_iid"])

    json.dump(out, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
