#!/usr/bin/env python3
"""Deterministic MR-change-based agent recommender for /sissy-squad.

Analyzes the JSON payload returned by `@agents/fetch-mr-diffs.md` (or a plain
list of changed file paths) and produces advisory recommendations for the 11
Sissy Code Review Squad agents.

Recommendations are advisory only: they populate the Zenity dialog's summary
text and per-row "Rec" column without altering or prefilling the user's saved
checkbox selections in `.sissy/review-config.yml`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any


AGENT_ORDER = (
    "accessibility",
    "security",
    "performance",
    "seo",
    "styling",
    "code-quality",
    "react",
    "typescript",
    "git",
    "qa",
    "test-confidence",
)

BADGE_RECOMMENDED = "⭐ Yes"
BADGE_NOT_RECOMMENDED = "—"

TEST_PATH_RE = re.compile(
    r"(^|/)("
    r"__tests__|tests?|e2e|cypress|playwright"
    r")/|"
    r"(\.|_)(test|spec)\.[^/]+$|"
    r"(^|/)test_[^/]+\.py$|"
    r"_test\.go$",
    re.IGNORECASE,
)

DOC_EXTS = {".md", ".mdx", ".txt", ".rst", ".adoc"}
DOC_BASENAMES = {"license", "changelog", "readme", "contributing", "authors"}

LOCK_BASENAMES = {
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "bun.lockb",
    "bun.lock",
    "poetry.lock",
    "uv.lock",
    "cargo.lock",
    "go.sum",
    "gemfile.lock",
    "composer.lock",
}

STYLE_EXTS = {".css", ".scss", ".sass", ".less", ".styl"}
STYLE_PATH_RE = re.compile(
    r"(^|/)(tailwind|postcss)\.config\.[^/]+$|"
    r"(^|/)(theme|tokens|styles?)\.[^/]+$",
    re.IGNORECASE,
)

ASSET_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".avif",
    ".ico",
    ".svg",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".mp4",
    ".webm",
    ".pdf",
}

UI_MARKUP_EXTS = {".tsx", ".jsx", ".html", ".htm", ".vue", ".svelte", ".astro"}
JSX_EXTS = {".tsx", ".jsx"}
TS_EXTS = {".ts", ".tsx", ".mts", ".cts"}
BACKEND_SCRIPT_EXTS = {
    ".py",
    ".go",
    ".rb",
    ".php",
    ".java",
    ".cs",
    ".rs",
    ".kt",
    ".sql",
    ".sh",
    ".bash",
}
CODE_EXTS = (
    TS_EXTS
    | JSX_EXTS
    | {".js", ".mjs", ".cjs", ".vue", ".svelte", ".astro", ".swift"}
    | BACKEND_SCRIPT_EXTS
)

# --- Path regexes ---

SECURITY_PATH_RE = re.compile(
    r"(^|/)(docker-compose|\.github/workflows|\.gitlab-ci)([/._-]|$)|"
    r"(^|/)\.env(\.|$)|"
    r"(^|/)(package\.json|requirements[^/]*\.txt|pyproject\.toml|go\.mod|cargo\.toml|gemfile|composer\.json)$",
    re.IGNORECASE,
)

SECURITY_TOKENS = {
    "auth",
    "authn",
    "authz",
    "login",
    "signin",
    "signup",
    "logout",
    "session",
    "token",
    "jwt",
    "oauth",
    "sso",
    "permission",
    "permissions",
    "rbac",
    "acl",
    "middleware",
    "api",
    "server",
    "proxy",
    "cors",
    "csp",
    "security",
    "crypto",
    "secret",
    "secrets",
    "password",
    "passwd",
    "credential",
    "credentials",
    "dockerfile",
    "nginx",
    "helm",
    "k8s",
    "kubernetes",
}

SECURITY_TOKEN_BIGRAMS = {
    ("sign", "in"),
    ("sign", "up"),
    ("log", "in"),
}

PERF_FRONTEND_PATH_RE = re.compile(
    r"(^|/)("
    r"pages?|app|components?|hooks?|store|stores|context|contexts|providers?"
    r")([/._-]|$)",
    re.IGNORECASE,
)

PERF_BUILD_PATH_RE = re.compile(
    r"(^|/)(next\.config|vite\.config|webpack\.config|tailwind\.config|package\.json)([._-]|$)",
    re.IGNORECASE,
)

FRONTEND_EXTS = TS_EXTS | JSX_EXTS | {".js", ".mjs", ".cjs", ".vue", ".svelte", ".astro", ".html", ".htm"}

SEO_PATH_RE = re.compile(
    r"(^|/)app/(.+/)?(page|layout|head|sitemap|robots|manifest|opengraph-image|twitter-image)\.[^/]+$|"
    r"(^|/)pages/(?!api/).+\.(tsx|jsx|ts|js|mdx?)$|"
    r"(^|/)(sitemap|robots|seo|metadata|next\.config)\.[^/]+$|"
    r"\.(html|htm)$",
    re.IGNORECASE,
)

REACT_PATH_RE = re.compile(
    r"(^|/)(hooks|components|context|contexts|providers)/|"
    r"(^|/)use[A-Z][^/]*\.(ts|tsx|js|jsx)$",
)

GIT_HYGIENE_PATH_RE = re.compile(
    r"(^|/)(\.gitignore|\.env(\.|$)|\.gitlab-ci|\.github/)",
    re.IGNORECASE,
)

# --- Diff signal regexes ---

A11Y_DIFF_RE = re.compile(
    r"aria-[a-z]+|role=|tabIndex|tabindex|<img\b|<button\b|<input\b|<form\b|"
    r"<label\b|<dialog\b|alt=|sr-only|focus-visible",
    re.IGNORECASE,
)

SECURITY_DIFF_RE = re.compile(
    r"dangerouslySetInnerHTML|\binnerHTML\b|\bouterHTML\b|document\.write|"
    r"\beval\s*\(|new\s+Function\s*\(|child_process|\bsubprocess\b|"
    r"localStorage|sessionStorage|document\.cookie|set-cookie|"
    r"\bAuthorization\b|Bearer\s+|process\.env|NEXT_PUBLIC_|"
    r"\b(jwt|password|passwd|secret|api_key|apikey|private_key)\b|"
    r"postMessage|\bsrcDoc\b|"
    r"\b(SELECT|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b",
    re.IGNORECASE,
)

PERF_DIFF_RE = re.compile(
    r"\b(useEffect|useMemo|useCallback|createContext|setInterval|setTimeout|"
    r"addEventListener|ResizeObserver|IntersectionObserver|MutationObserver|"
    r"React\.lazy|Suspense|Promise\.all|useQuery|useSWR|revalidate)\b|"
    r"\bdynamic\s*\(|next/(image|script|font)",
)

SEO_DIFF_RE = re.compile(
    r"\b(generateMetadata|getServerSideProps|getStaticProps|jsonLd)\b|"
    r"export\s+const\s+metadata\b|<Head\b|next/head|<meta\b|<title\b|"
    r"\bcanonical\b|og:|twitter:|application/ld\+json|schema\.org|"
    r"\b(noindex|nofollow|hreflang)\b|<h1\b",
)

STYLING_DIFF_RE = re.compile(
    r"\bclassName\s*=|\bclass\s*=|\bstyle\s*=|\bstyled\.|\bsx\s*=|"
    r"\b(clsx|cn|cva)\s*\(|\b(rtl|ltr):|\bdir\s*=|@apply|@tailwind",
)

REACT_DIFF_RE = re.compile(
    r"""from\s+['"]react['"/]|from\s+['"]next/|"""
    r"\b(useState|useEffect|useRef|useMemo|useCallback|useContext|useReducer|"
    r"useLayoutEffect|useTransition|forwardRef|createContext)\b|"
    r"""['"]use\s+(client|server)['"]""",
)

GIT_DEBUG_DIFF_RE = re.compile(
    r"\bconsole\.log\s*\(|\bdebugger\b",
)

# --- Metadata keyword regexes ---

SECURITY_META_RE = re.compile(
    r"\b(auth|security|login|token|jwt|permission|rbac|oauth|sso|payment|"
    r"checkout|xss|csrf|secret|encrypt|credential)\b",
    re.IGNORECASE,
)

PERF_META_RE = re.compile(
    r"\b(perf|performance|bundle|cwv|lcp|cls|inp|cache|caching|optimi\w*|"
    r"lazy|memo|memory\s+leak|re-?render)\b",
    re.IGNORECASE,
)

SEO_META_RE = re.compile(
    r"\b(seo|meta\s*tags?|sitemap|robots|canonical|ssr|crawl\w*|schema|"
    r"open\s*graph|landing\s+page)\b",
    re.IGNORECASE,
)

STYLING_META_RE = re.compile(
    r"\b(style|styling|css|tailwind|rtl|ltr|theme|design\s+system|"
    r"responsive|dark\s+mode)\b",
    re.IGNORECASE,
)

QA_META_RE = re.compile(
    r"\b[A-Z]{2,}-\d+\b|#\d+\b|\b(feat|fix|bug|jira|requirement|acceptance)\b",
    re.IGNORECASE,
)


def sanitize_zenity_text(text: str) -> str:
    """Make text safe for both Zenity Pango markup and double-quoted bash."""
    cleaned = re.sub(r"[\r\n\t]+", " ", text)
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", cleaned)
    cleaned = cleaned.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    cleaned = cleaned.replace('"', "'").replace("`", "'").replace("$", "").replace("\\", "")
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _is_dev_null(raw_path: str) -> bool:
    return raw_path.strip().replace("\\", "/") == "/dev/null"


def _normalize_path(raw_path: str) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
    if not cleaned or cleaned == "/dev/null":
        return ""
    return re.sub(r"^(?:\./|/)+", "", cleaned)


def _path_tokens(path: str) -> list[str]:
    """Split a path into lowercase tokens across separators and camelCase boundaries."""
    tokens: list[str] = []
    for segment in re.split(r"[^A-Za-z0-9]+", path):
        if not segment:
            continue
        parts = re.sub(
            r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])",
            " ",
            segment,
        ).split()
        tokens.extend(part.lower() for part in parts)
    return tokens


def _is_security_path(path: str) -> bool:
    if SECURITY_PATH_RE.search(path):
        return True
    tokens = _path_tokens(path)
    if any(tok in SECURITY_TOKENS for tok in tokens):
        return True
    return any((tokens[i], tokens[i + 1]) in SECURITY_TOKEN_BIGRAMS for i in range(len(tokens) - 1))


def _extract_changed_lines(diff_text: str) -> tuple[str, int]:
    """Return (added_and_removed_lines_text, added_line_count)."""
    if not diff_text:
        return "", 0
    changed: list[str] = []
    added_count = 0
    for line in diff_text.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            changed.append(line[1:])
            added_count += 1
        elif line.startswith("-"):
            changed.append(line[1:])
    return "\n".join(changed), added_count


def _extract_added_lines(diff_text: str) -> str:
    if not diff_text:
        return ""
    lines = [
        line[1:]
        for line in diff_text.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]
    return "\n".join(lines)


def _normalize_file_entry(entry: Any) -> dict[str, Any] | None:
    if isinstance(entry, str):
        path = _normalize_path(entry)
        if not path:
            return None
        return {"path": path, "new_file": False, "deleted_file": False, "diff": ""}

    if not isinstance(entry, dict):
        return None

    new_raw = str(entry.get("new_path") or entry.get("path") or "")
    old_raw = str(entry.get("old_path") or "")
    chosen = old_raw if (not new_raw.strip() or _is_dev_null(new_raw)) else new_raw
    path = _normalize_path(chosen)
    if not path:
        return None

    return {
        "path": path,
        "new_file": bool(entry.get("new_file", False)),
        "deleted_file": bool(entry.get("deleted_file", False)),
        "diff": str(entry.get("diff") or ""),
    }


def _file_ext_and_base(path: str) -> tuple[str, str]:
    base = os.path.basename(path).lower()
    _, ext = os.path.splitext(base)
    return ext, base


def _is_test_path(path: str) -> bool:
    return bool(TEST_PATH_RE.search(path))


def _is_doc_path(path: str) -> bool:
    ext, base = _file_ext_and_base(path)
    stem = os.path.splitext(base)[0]
    return ext in DOC_EXTS or stem in DOC_BASENAMES


def _is_lock_path(path: str) -> bool:
    _, base = _file_ext_and_base(path)
    return base in LOCK_BASENAMES


def _is_style_path(path: str) -> bool:
    ext, _ = _file_ext_and_base(path)
    return ext in STYLE_EXTS or bool(STYLE_PATH_RE.search(path))


def _is_asset_path(path: str) -> bool:
    ext, _ = _file_ext_and_base(path)
    return ext in ASSET_EXTS


def _is_ts_path(path: str) -> bool:
    ext, base = _file_ext_and_base(path)
    return ext in TS_EXTS or (base.startswith("tsconfig") and base.endswith(".json"))


def _is_code_path(path: str) -> bool:
    if _is_lock_path(path):
        return False
    ext, _ = _file_ext_and_base(path)
    return ext in CODE_EXTS


def recommend_agents(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute advisory agent recommendations from an MR payload."""
    raw_files = payload.get("changed_files")
    if not isinstance(raw_files, list):
        raw_files = []

    files = [
        item
        for item in (_normalize_file_entry(entry) for entry in raw_files)
        if item is not None
    ]

    title = str(payload.get("title") or "")
    description = str(payload.get("description") or "")
    source_branch = str(payload.get("source_branch") or "")
    raw_labels = payload.get("labels")
    labels_text = (
        " ".join(str(lbl) for lbl in raw_labels)
        if isinstance(raw_labels, list)
        else ""
    )
    has_metadata = any(
        key in payload for key in ("title", "description", "source_branch", "labels")
    )
    meta_text = " ".join(part for part in (title, description, source_branch, labels_text) if part)

    reasons: dict[str, list[str]] = {key: [] for key in AGENT_ORDER}

    def add_reason(agent: str, reason: str) -> None:
        if reason not in reasons[agent]:
            reasons[agent].append(reason)

    total_added_lines = 0
    code_added_lines = 0

    for entry in files:
        path = entry["path"]
        ext, _ = _file_ext_and_base(path)
        diff_text = entry["diff"]
        changed_lines, added_count = _extract_changed_lines(diff_text)
        added_lines = _extract_added_lines(diff_text)
        total_added_lines += added_count

        is_test = _is_test_path(path)
        is_doc = _is_doc_path(path)
        is_lock = _is_lock_path(path)
        is_style = _is_style_path(path)
        is_asset = _is_asset_path(path)
        is_ts = _is_ts_path(path)
        is_code = _is_code_path(path)
        is_prod_code = is_code and not is_test
        is_ui_markup = (ext in UI_MARKUP_EXTS) and not is_test

        if is_code:
            code_added_lines += added_count

        # 1. accessibility
        if is_ui_markup:
            add_reason("accessibility", "UI markup/component files")
        elif not is_test and not is_doc and A11Y_DIFF_RE.search(changed_lines):
            add_reason("accessibility", "ARIA/semantic HTML patterns")

        # 2. security
        if not is_doc and not is_test and _is_security_path(path):
            add_reason("security", "auth/API/infra/dependency files")
        if is_prod_code and ext in BACKEND_SCRIPT_EXTS:
            add_reason("security", "backend/script code")
        if not is_test and not is_doc and SECURITY_DIFF_RE.search(changed_lines):
            add_reason("security", "security-sensitive patterns in diff")

        # 3. performance
        if (
            (not is_test and ext in FRONTEND_EXTS and PERF_FRONTEND_PATH_RE.search(path))
            or (not is_test and PERF_BUILD_PATH_RE.search(path))
            or is_asset
        ):
            add_reason("performance", "UI/bundle/asset paths")
        if not is_test and not is_doc and PERF_DIFF_RE.search(changed_lines):
            add_reason("performance", "render/async/caching patterns")

        # 4. seo
        if not is_test and SEO_PATH_RE.search(path):
            add_reason("seo", "page/route/metadata files")
        if not is_test and not is_doc and SEO_DIFF_RE.search(changed_lines):
            add_reason("seo", "SEO/meta/crawlability patterns")

        # 5. styling
        if is_style:
            add_reason("styling", "stylesheet/theme files")
        elif is_ui_markup and STYLING_DIFF_RE.search(changed_lines):
            add_reason("styling", "UI styling/RTL changes")

        # 6. code-quality
        if is_code:
            add_reason("code-quality", "source code changes")

        # 7. react
        if ext in JSX_EXTS and not is_test:
            add_reason("react", "JSX/TSX components")
        if not is_test and REACT_PATH_RE.search(path):
            add_reason("react", "React hooks/component paths")
        if not is_test and not is_doc and REACT_DIFF_RE.search(changed_lines):
            add_reason("react", "React/Next.js APIs")

        # 8. typescript
        if is_ts:
            add_reason("typescript", "TypeScript files")

        # 9. git
        if GIT_HYGIENE_PATH_RE.search(path) or is_lock:
            add_reason("git", "CI/repo/lockfile changes")
        if not is_test and not is_doc and GIT_DEBUG_DIFF_RE.search(added_lines):
            add_reason("git", "debug artifacts in diff")

        # 10. qa
        if is_prod_code:
            add_reason("qa", "production behavior changes")

        # 11. test-confidence
        if is_test:
            add_reason("test-confidence", "test files changed")
        elif is_prod_code:
            add_reason("test-confidence", "production logic changes")

    # MR-level signals (only when files exist or metadata explicitly signals)
    if code_added_lines >= 150:
        add_reason("performance", "large code diff")

    if len(files) >= 10 or total_added_lines >= 300:
        add_reason("git", "large MR structure")

    if (
        has_metadata
        and files
        and not description.strip()
        and (len(files) >= 3 or any(_is_code_path(f["path"]) for f in files))
    ):
        add_reason("git", "missing MR description")

    has_prod_or_config_files = any(
        not _is_doc_path(f["path"]) and not _is_test_path(f["path"]) for f in files
    )
    if meta_text and has_prod_or_config_files:
        if SECURITY_META_RE.search(meta_text):
            add_reason("security", "security-related MR metadata")
        if PERF_META_RE.search(meta_text):
            add_reason("performance", "performance-related MR metadata")
        if SEO_META_RE.search(meta_text):
            add_reason("seo", "SEO-related MR metadata")
        if STYLING_META_RE.search(meta_text):
            add_reason("styling", "styling-related MR metadata")
        if QA_META_RE.search(meta_text) and any(
            _is_code_path(f["path"]) for f in files
        ):
            add_reason("qa", "feature/bugfix or ticket reference")

    recommended = [key for key in AGENT_ORDER if reasons[key]]
    agents_out = {
        key: {
            "recommended": bool(reasons[key]),
            "badge": BADGE_RECOMMENDED if reasons[key] else BADGE_NOT_RECOMMENDED,
            "reasons": reasons[key],
        }
        for key in AGENT_ORDER
    }

    if not files:
        summary = "No MR file changes detected — choose agents manually"
    elif recommended:
        summary = ", ".join(recommended)
    else:
        summary = "None strongly indicated (non-code/docs changes only)"

    return {
        "recommended": recommended,
        "agents": agents_out,
        "summary": sanitize_zenity_text(summary),
        "changed_file_count": len(files),
    }


def _load_payload(args: argparse.Namespace) -> dict[str, Any]:
    if args.files:
        return {"changed_files": list(args.files)}

    if args.input and args.input != "-":
        with open(args.input, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    else:
        text = sys.stdin.read().strip()
        if not text:
            return {"changed_files": []}
        raw = json.loads(text)

    if isinstance(raw, list):
        return {"changed_files": raw}
    if isinstance(raw, dict):
        return raw
    raise ValueError("Expected a JSON object (MR payload) or JSON array of changed files")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Recommend Sissy Code Review Squad agents from MR changes."
    )
    parser.add_argument(
        "--input",
        "-i",
        default="-",
        help="Path to fetch-mr-diffs JSON file, or '-' to read from stdin (default).",
    )
    parser.add_argument(
        "--files",
        nargs="+",
        help="Optional list of changed file paths (alternative to --input JSON).",
    )
    args = parser.parse_args(argv)

    try:
        payload = _load_payload(args)
        result = recommend_agents(payload)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
