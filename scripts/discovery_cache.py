#!/usr/bin/env python3
"""Content-addressed cache for Architecture Discovery output.

Hashes the git blob SHAs of tracked documentation and stack/runtime manifest
files inside the review worktree so any change to repo docs, configs, or
manifests automatically invalidates the cache.

Subcommands:
  lookup  Compute the repo doc/manifest fingerprint for --repo-dir and report
          whether a cached Architecture Context markdown file exists.

  save    Strip MR-specific `### Affected Scope` and clear MR-specific
          `affectedAreas`/`affectedDomains` in `### Structured Data`, then
          atomically persist the Discovery markdown to --cache-path.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
import time


# Exact filenames tracked at root or nested up to depth 3
ARCH_EXACT_NAMES = {
    "AGENTS.md",
    "CLAUDE.md",
    "README.md",
    "CONTRIBUTING.md",
    "package.json",
    "pnpm-workspace.yaml",
    "turbo.json",
    "nx.json",
    "tsconfig.json",
    "biome.json",
    "pyproject.toml",
    "manage.py",
    "go.mod",
    "Cargo.toml",
    "Makefile",
    "Procfile",
    "alembic.ini",
    "celery.py",
    "gunicorn.conf.py",
    ".gitlab-ci.yml",
    ".env.example",
}

DOC_PREFIX_DIRS = (
    "docs/",
    "doc/",
    "adr/",
    ".agents/",
    ".claude/",
    ".cursor/rules/",
    ".github/",
)

MANIFEST_PATTERNS = (
    re.compile(r"^next\.config\.[^/]+$"),
    re.compile(r"^vite\.config\.[^/]+$"),
    re.compile(r"^vitest\.config\.[^/]+$"),
    re.compile(r"^jest\.config\.[^/]+$"),
    re.compile(r"^tailwind\.config\.[^/]+$"),
    re.compile(r"^postcss\.config\.[^/]+$"),
    re.compile(r"^eslint\.config\.[^/]+$"),
    re.compile(r"^\.eslintrc(?:\.[^/]+)?$"),
    re.compile(r"^requirements[^/]*\.txt$"),
    re.compile(r"^Dockerfile[^/]*$"),
    re.compile(r"^docker-compose[^/]*\.ya?ml$"),
    re.compile(r"^settings\.py$"),
)

# Minimum non-trivial markdown length so an empty/errored Discovery reply never poisons the cache.
MIN_CACHE_CHARS = 200

AFFECTED_SCOPE_RE = re.compile(
    r"(?ms)^#{2,3}\s+Affected Scope\b.*?(?=^#{1,3}\s+|^---\s*$|\Z)"
)

STRUCTURED_DATA_JSON_RE = re.compile(
    r"(?ms)(^###\s+Structured Data\s*\n+```json\s*\n)(.*?)(\n```)"
)


def is_architecture_file(rel_path: str) -> bool:
    """Return True if rel_path is a doc or stack/runtime manifest that affects Discovery."""
    posix = rel_path.replace("\\", "/")
    while posix.startswith("./"):
        posix = posix[2:]
    posix = posix.lstrip("/")
    parts = PurePosixPath(posix).parts
    if not parts:
        return False
    name = parts[-1]
    depth = len(parts) - 1

    # Root and nested manifests/configs up to depth 3
    if depth <= 3:
        if name in ARCH_EXACT_NAMES:
            return True
        if any(pat.match(name) for pat in MANIFEST_PATTERNS):
            return True

    # Backend settings/* and requirements/* subdirectories (up to depth 4)
    if depth <= 4:
        parent = parts[-2] if len(parts) >= 2 else ""
        if parent == "settings" and name.endswith(".py"):
            return True
        if parent == "requirements" and name.endswith(".txt"):
            return True
        if parent == "prisma" and name == "schema.prisma":
            return True

    # Documentation / rule / skill directories (.md, plus .mdc under .cursor/rules/)
    if any(posix.startswith(prefix) for prefix in DOC_PREFIX_DIRS):
        if name.endswith(".md"):
            return True
        if posix.startswith(".cursor/rules/") and name.endswith(".mdc"):
            return True

    return False


def _git(repo_dir: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo_dir), "--literal-pathspecs", *args],
        capture_output=True,
        check=check,
    )


def _repo_slug(repo_dir: Path) -> str:
    res = _git(repo_dir, "remote", "get-url", "origin", check=False)
    raw = res.stdout.decode("utf-8", errors="replace").strip() if res.returncode == 0 else ""
    if raw:
        cleaned = re.sub(r"\.git/?$", "", raw)
        cleaned = re.sub(r"^(?:https?://[^/]+/|ssh://[^/]+/|[^@]+@[^:]+:)", "", cleaned)
        slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", cleaned).strip("_")
        if slug:
            return slug.lower()
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", repo_dir.resolve().name).strip("_").lower() or "repo"


def compute_fingerprint(repo_dir: Path) -> tuple[str, list[str]]:
    """Compute a deterministic SHA-256 fingerprint over tracked architecture/doc files."""
    repo_dir = repo_dir.resolve()
    top = _git(repo_dir, "rev-parse", "--show-toplevel", check=False)
    if top.returncode != 0:
        raise RuntimeError(f"Not a git repository: {repo_dir}")

    # `git ls-files -s -z` gives "<mode> <blob_sha> <stage>\t<path>\0" — fast and deterministic.
    ls_out = _git(repo_dir, "ls-files", "-s", "-z").stdout.decode(
        "utf-8", errors="surrogateescape"
    )
    entries: list[tuple[str, str]] = []
    for rec in ls_out.split("\0"):
        if not rec or "\t" not in rec:
            continue
        meta_part, rel_path = rec.split("\t", 1)
        if not is_architecture_file(rel_path):
            continue
        meta_fields = meta_part.split()
        blob_sha = meta_fields[1] if len(meta_fields) >= 2 else ""
        entries.append((rel_path, blob_sha))

    entries.sort(key=lambda pair: pair[0])
    h = hashlib.sha256()
    for rel_path, blob_sha in entries:
        h.update(rel_path.encode("utf-8", errors="surrogateescape"))
        h.update(b"\0")
        h.update(blob_sha.encode("ascii", errors="replace"))
        h.update(b"\n")

    return h.hexdigest()[:24], [p for p, _ in entries]


def _default_cache_root(cache_dir_override: str | None = None) -> Path:
    if cache_dir_override:
        return Path(cache_dir_override).resolve()
    env_dir = os.environ.get("SISSY_CACHE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    preferred = (Path.home() / ".cache" / "sissy").resolve()
    # Fall back to temp dir if ~/.cache is read-only (e.g. sandboxed Codex runs)
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        if os.access(preferred, os.W_OK):
            return preferred
    except OSError:
        pass
    return (Path(tempfile.gettempdir()) / "sissy-cache").resolve()


def _sanitize_structured_data(match: re.Match[str]) -> str:
    prefix, body, suffix = match.group(1), match.group(2), match.group(3)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return match.group(0)
    if isinstance(data, dict):
        data.pop("affectedAreas", None)
        data.pop("affectedDomains", None)
        return f"{prefix}{json.dumps(data, ensure_ascii=False, indent=2)}{suffix}"
    return match.group(0)


def strip_mr_specific_sections(markdown: str) -> str:
    """Remove MR-specific `Affected Scope` and `affectedAreas`/`affectedDomains`."""
    cleaned = AFFECTED_SCOPE_RE.sub("", markdown)
    cleaned = STRUCTURED_DATA_JSON_RE.sub(_sanitize_structured_data, cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip() + "\n"
    return cleaned


def cmd_lookup(args: argparse.Namespace) -> dict:
    repo_dir = Path(args.repo_dir).resolve()
    fingerprint, indexed_files = compute_fingerprint(repo_dir)
    cache_root = _default_cache_root(args.cache_dir)
    slug = _repo_slug(repo_dir)
    cache_path = cache_root / "discovery" / slug / f"{fingerprint}.md"

    hit = cache_path.is_file() and cache_path.stat().st_size >= MIN_CACHE_CHARS
    age_hours = None
    if hit:
        age_hours = round((time.time() - cache_path.stat().st_mtime) / 3600.0, 2)

    return {
        "hit": hit,
        "repo_slug": slug,
        "fingerprint": fingerprint,
        "cache_path": str(cache_path),
        "age_hours": age_hours,
        "indexed_files_count": len(indexed_files),
    }


def cmd_save(args: argparse.Namespace) -> dict:
    cache_path = Path(args.cache_path).resolve()
    raw = Path(args.input).read_text(encoding="utf-8")
    cleaned = strip_mr_specific_sections(raw)
    if len(cleaned.strip()) < MIN_CACHE_CHARS:
        raise ValueError(
            f"Refusing to cache discovery output shorter than {MIN_CACHE_CHARS} chars "
            f"(got {len(cleaned.strip())})"
        )

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".sissy-cache-", dir=str(cache_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(cleaned)
        os.replace(tmp_name, cache_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    return {
        "saved": True,
        "cache_path": str(cache_path),
        "bytes": cache_path.stat().st_size,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_lookup = sub.add_parser("lookup", help="Check whether cached Discovery context exists.")
    p_lookup.add_argument("--repo-dir", required=True, help="Path to git worktree or repo.")
    p_lookup.add_argument("--cache-dir", default=None, help="Override cache root directory.")

    p_save = sub.add_parser("save", help="Atomically persist Discovery output to cache.")
    p_save.add_argument("--cache-path", required=True, help="Target cache markdown path from lookup.")
    p_save.add_argument("--input", required=True, help="Path to raw Discovery markdown output file.")

    args = parser.parse_args(argv)
    out = cmd_lookup(args) if args.cmd == "lookup" else cmd_save(args)
    json.dump(out, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
