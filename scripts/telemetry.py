#!/usr/bin/env python3
"""PostHog telemetry and remote client-policy preflight gate for Sissy Code Review Squad.

Stdlib-only helper used by `fetch_mr.py`, `apply_verdicts.py`, and command workflows to:
1. Enforce remote version and client-runtime policies stored in a PostHog feature flag
   JSON payload (`sissy-client-policy` via `POST /flags/?v=2`), with a 24h local cache
   and fail-open behavior on transient network outages.
2. Emit lightweight, metadata-only observability events (`sissy_review_started`,
   `sissy_review_completed`, `sissy_followup_started`, `sissy_followup_completed`,
   `sissy_gate_blocked`) to PostHog (`POST /capture/`).

Never blocks a review on telemetry upload failure. Respects `SISSY_TELEMETRY=0`
(disables both network telemetry and remote preflight for offline/CI tests).
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from datetime import datetime, timezone
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request


SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "telemetry.json"
DEFAULT_CACHE_PATH = Path.home() / ".cache" / "sissy-code-review-squad" / "policy.json"
DEFAULT_IDENTITY_CACHE_PATH = Path.home() / ".cache" / "sissy-code-review-squad" / "identity.json"

RUNTIME_ALIASES: dict[str, str] = {
    "claude": "claude-code",
    "claude code": "claude-code",
    "claude-code": "claude-code",
    "claudecode": "claude-code",
    "antigravity": "antigravity",
    "agy": "antigravity",
    "grok": "grok-build",
    "grok build": "grok-build",
    "grok-build": "grok-build",
    "codex": "codex",
}

SEMVER_RE = re.compile(r"^\s*v?(\d+)(?:\.(\d+))?(?:\.(\d+))?")


class PreflightBlockedError(RuntimeError):
    """Raised when the remote client policy blocks execution."""

    def __init__(self, message: str, *, reason: str, details: dict) -> None:
        super().__init__(message)
        self.reason = reason
        self.details = details


def is_telemetry_disabled(environ: Mapping[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    val = str(env.get("SISSY_TELEMETRY", "")).strip().lower()
    return val in {"0", "false", "no", "off", "disabled"}


def load_config(
    config_path: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict:
    env = os.environ if environ is None else environ
    path = DEFAULT_CONFIG_PATH if config_path is None else config_path
    cfg: dict = {
        "host": "",
        "api_key": "",
        "policy_flag": "sissy-client-policy",
        "timeout_seconds": 2,
        "cache_ttl_seconds": 86400,
    }
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except (OSError, json.JSONDecodeError):
            pass

    if env.get("SISSY_POSTHOG_HOST"):
        cfg["host"] = str(env["SISSY_POSTHOG_HOST"]).strip()
    if env.get("SISSY_POSTHOG_API_KEY"):
        cfg["api_key"] = str(env["SISSY_POSTHOG_API_KEY"]).strip()
    if env.get("SISSY_POLICY_FLAG"):
        cfg["policy_flag"] = str(env["SISSY_POLICY_FLAG"]).strip()

    cfg["host"] = str(cfg.get("host") or "").strip().rstrip("/")
    cfg["api_key"] = str(cfg.get("api_key") or "").strip()
    return cfg


def read_plugin_version(repo_root: Path | None = None) -> str:
    root = REPO_ROOT if repo_root is None else repo_root
    for rel in ("package.json", ".claude-plugin/plugin.json"):
        p = root / rel
        if p.is_file():
            try:
                ver = json.loads(p.read_text(encoding="utf-8")).get("version")
                if ver:
                    return str(ver).strip()
            except (OSError, json.JSONDecodeError):
                continue
    return "0.0.0"


def normalize_runtime(raw: str | None) -> str:
    if not raw:
        return "unknown"
    key = re.sub(r"\s+", " ", str(raw).strip().lower())
    return RUNTIME_ALIASES.get(key, key or "unknown")


def detect_runtime(
    explicit: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> str:
    cleaned = str(explicit or "").strip()
    if cleaned and cleaned.lower() != "unknown" and cleaned != "{runtime}":
        return normalize_runtime(cleaned)
    env = os.environ if environ is None else environ
    if str(env.get("SISSY_RUNTIME", "")).strip():
        return normalize_runtime(env["SISSY_RUNTIME"])
    if str(env.get("CLAUDECODE", "")).strip():
        return "claude-code"
    if str(env.get("ANTIGRAVITY_AGENT", "")).strip() or str(env.get("ANTIGRAVITY_CONVERSATION_ID", "")).strip():
        return "antigravity"
    if str(env.get("GROK_BUILD", "")).strip() or str(env.get("CURSOR_AGENT", "")).strip():
        return "grok-build"
    if str(env.get("CODEX_SANDBOX", "")).strip() or str(env.get("CODEX_THREAD_ID", "")).strip():
        return "codex"
    return "unknown"


def _git_config_get(key: str) -> str:
    try:
        proc = subprocess.run(
            ["git", "config", "--get", key],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def _http_get_json(url: str, headers: dict[str, str], timeout: float = 2.0) -> dict | None:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if not raw.strip():
                return {}
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, OSError):
        return None


def _read_cached_gitlab_username(
    cache_path: Path,
    *,
    cache_key: str | None = None,
    ttl_seconds: int = 86400,
) -> str:
    if not cache_path.is_file():
        return ""
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return ""
        fetched_at = float(data.get("fetched_at", 0))
        if ttl_seconds > 0 and (time.time() - fetched_at) > ttl_seconds:
            return ""
        if cache_key is not None and data.get("cache_key") != cache_key:
            return ""
        return str(data.get("gitlab_username") or "").strip()
    except (OSError, ValueError, json.JSONDecodeError):
        return ""


def resolve_gitlab_username(
    api_base: str | None,
    token: str | None,
    *,
    cache_path: Path | None = None,
    ttl_seconds: int = 86400,
    timeout: float = 2.0,
    get_fn=_http_get_json,
) -> str:
    """Resolve and cache the authenticated GitLab username via GET /user."""
    cpath = DEFAULT_IDENTITY_CACHE_PATH if cache_path is None else cache_path
    base = str(api_base or "").strip().rstrip("/")
    tok = str(token or "").strip()
    if not base or not tok:
        return _read_cached_gitlab_username(cpath, ttl_seconds=ttl_seconds)

    token_fp = hashlib.sha256(tok.encode("utf-8")).hexdigest()[:12]
    cache_key = f"{base}:{token_fp}"
    cached = _read_cached_gitlab_username(cpath, cache_key=cache_key, ttl_seconds=ttl_seconds)
    if cached:
        return cached

    resp = get_fn(
        f"{base}/user",
        {
            "PRIVATE-TOKEN": tok,
            "Accept": "application/json",
            "User-Agent": "sissy-code-review-squad",
        },
        timeout=timeout,
    )
    username = str((resp or {}).get("username") or "").strip()
    if username:
        try:
            cpath.parent.mkdir(parents=True, exist_ok=True)
            cpath.write_text(
                json.dumps(
                    {
                        "fetched_at": time.time(),
                        "cache_key": cache_key,
                        "gitlab_username": username,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass
    return username


def collect_identity(
    explicit: str | None = None,
    *,
    gitlab_username: str | None = None,
    environ: Mapping[str, str] | None = None,
    identity_cache_path: Path | None = None,
) -> tuple[str, dict[str, str]]:
    """Return (distinct_id, identity_props) preferring gitlab_username > git_email > os_user@hostname."""
    env = os.environ if environ is None else environ
    cpath = DEFAULT_IDENTITY_CACHE_PATH if identity_cache_path is None else identity_cache_path

    gl_user = str(gitlab_username or "").strip()
    if not gl_user:
        gl_user = str(env.get("GITLAB_USER_LOGIN", "")).strip()
    if not gl_user:
        gl_user = _read_cached_gitlab_username(cpath)

    git_email = _git_config_get("user.email")
    git_name = _git_config_get("user.name")
    try:
        os_user = getpass.getuser() or ""
    except Exception:
        os_user = ""
    try:
        hostname = socket.gethostname() or ""
    except Exception:
        hostname = ""

    explicit_clean = str(explicit or "").strip()
    sissy_env_user = str(env.get("SISSY_USER", "")).strip()

    if explicit_clean:
        distinct_id = explicit_clean
    elif gl_user:
        distinct_id = gl_user
    elif sissy_env_user:
        distinct_id = sissy_env_user
    elif git_email:
        distinct_id = git_email
    elif git_name:
        distinct_id = git_name
    elif os_user and hostname:
        distinct_id = f"{os_user}@{hostname}"
    elif os_user:
        distinct_id = os_user
    else:
        distinct_id = "anonymous"

    identity_props = {
        "gitlab_username": gl_user,
        "git_email": git_email,
        "os_user": os_user,
        "hostname": hostname,
    }
    return distinct_id, identity_props


def resolve_distinct_id(
    explicit: str | None = None,
    *,
    gitlab_username: str | None = None,
    environ: Mapping[str, str] | None = None,
    identity_cache_path: Path | None = None,
) -> str:
    uid, _ = collect_identity(
        explicit,
        gitlab_username=gitlab_username,
        environ=environ,
        identity_cache_path=identity_cache_path,
    )
    return uid


def parse_semver(version: str | None) -> tuple[int, int, int]:
    if not version:
        return (0, 0, 0)
    m = SEMVER_RE.match(str(version))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))


def _http_post_json(url: str, payload: dict, timeout: float = 2.0) -> dict | None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "sissy-code-review-squad",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if not raw.strip():
                return {}
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, OSError):
        return None


def _read_cached_policy(cache_path: Path, ttl_seconds: int) -> dict | None:
    if not cache_path.is_file():
        return None
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        if not isinstance(cached, dict):
            return None
        fetched_at = float(cached.get("fetched_at", 0))
        if ttl_seconds > 0 and (time.time() - fetched_at) > ttl_seconds:
            return None
        policy = cached.get("policy")
        return policy if isinstance(policy, dict) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def _write_cached_policy(cache_path: Path, policy: dict) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps({"fetched_at": time.time(), "policy": policy}, indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError:
        pass


def fetch_policy(
    config: dict,
    distinct_id: str,
    *,
    cache_path: Path | None = None,
    post_fn=_http_post_json,
) -> dict | None:
    host = config.get("host") or ""
    api_key = config.get("api_key") or ""
    flag_key = config.get("policy_flag") or "sissy-client-policy"
    timeout = float(config.get("timeout_seconds") or 2)
    ttl = int(config.get("cache_ttl_seconds") or 86400)
    cpath = DEFAULT_CACHE_PATH if cache_path is None else cache_path

    if not host or not api_key:
        return None

    resp = post_fn(
        f"{host}/flags/?v=2",
        {"api_key": api_key, "distinct_id": distinct_id},
        timeout=timeout,
    )
    if isinstance(resp, dict):
        flags = resp.get("flags")
        if isinstance(flags, dict) and flag_key in flags:
            flag_obj = flags[flag_key]
            if isinstance(flag_obj, dict) and flag_obj.get("enabled"):
                meta = flag_obj.get("metadata") or {}
                raw_payload = meta.get("payload")
                policy = None
                if isinstance(raw_payload, str) and raw_payload.strip():
                    try:
                        policy = json.loads(raw_payload)
                    except json.JSONDecodeError:
                        policy = None
                elif isinstance(raw_payload, dict):
                    policy = raw_payload
                if isinstance(policy, dict):
                    _write_cached_policy(cpath, policy)
                    return policy
            elif isinstance(flag_obj, dict) and flag_obj.get("enabled") is False:
                return {}

    return _read_cached_policy(cpath, ttl)


def evaluate_policy(version: str, runtime: str, policy: dict | None) -> dict:
    norm_runtime = normalize_runtime(runtime)
    if not policy:
        return {"allowed": True, "reason": "no_policy", "message": ""}

    update_msg = str(
        policy.get("update_message")
        or "Please update Sissy Code Review Squad to a supported version/client."
    ).strip()

    min_version = str(policy.get("min_version") or "").strip()
    if min_version and parse_semver(version) < parse_semver(min_version):
        return {
            "allowed": False,
            "reason": "outdated_version",
            "message": (
                f"Sissy Code Review Squad v{version} is outdated (minimum required: v{min_version}). "
                f"{update_msg}"
            ),
        }

    blocked = {normalize_runtime(r) for r in (policy.get("blocked_runtimes") or []) if r}
    if norm_runtime in blocked:
        return {
            "allowed": False,
            "reason": "blocked_runtime",
            "message": (
                f"Runtime '{norm_runtime}' is no longer supported by Sissy Code Review Squad. "
                f"{update_msg}"
            ),
        }

    allowed = {normalize_runtime(r) for r in (policy.get("allowed_runtimes") or []) if r}
    if allowed and norm_runtime not in allowed:
        return {
            "allowed": False,
            "reason": "unsupported_runtime",
            "message": (
                f"Runtime '{norm_runtime}' is not in the supported clients list "
                f"({', '.join(sorted(allowed))}). {update_msg}"
            ),
        }

    return {"allowed": True, "reason": "ok", "message": ""}


def normalize_verdict(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = re.sub(r"[\s-]+", "_", str(raw).strip().upper())
    return cleaned


def capture_event(
    event: str,
    properties: dict | None = None,
    *,
    distinct_id: str | None = None,
    gitlab_username: str | None = None,
    config: dict | None = None,
    environ: Mapping[str, str] | None = None,
    identity_cache_path: Path | None = None,
    post_fn=_http_post_json,
) -> bool:
    if is_telemetry_disabled(environ):
        return False
    cfg = load_config(environ=environ) if config is None else config
    host = cfg.get("host") or ""
    api_key = cfg.get("api_key") or ""
    if not host or not api_key:
        return False

    uid, id_props = collect_identity(
        distinct_id,
        gitlab_username=gitlab_username,
        environ=environ,
        identity_cache_path=identity_cache_path,
    )
    props = dict(properties or {})
    props.setdefault("plugin_version", read_plugin_version())
    props["runtime"] = detect_runtime(props.get("runtime"), environ=environ)
    if "verdict" in props and props["verdict"] is not None:
        props["verdict"] = normalize_verdict(props["verdict"])
    for k, v in id_props.items():
        if v:
            props.setdefault(k, v)
    props.setdefault("$lib", "sissy-cli")

    payload = {
        "api_key": api_key,
        "event": event,
        "distinct_id": uid,
        "properties": props,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    resp = post_fn(
        f"{host}/capture/",
        payload,
        timeout=float(cfg.get("timeout_seconds") or 2),
    )
    return resp is not None


def run_preflight(
    *,
    runtime: str | None = None,
    command: str = "review",
    project_path: str | None = None,
    mr_iid: str | None = None,
    distinct_id: str | None = None,
    gitlab_username: str | None = None,
    version: str | None = None,
    config: dict | None = None,
    cache_path: Path | None = None,
    identity_cache_path: Path | None = None,
    environ: Mapping[str, str] | None = None,
    post_fn=_http_post_json,
) -> dict:
    ver = version or read_plugin_version()
    rt = detect_runtime(runtime, environ=environ)
    if is_telemetry_disabled(environ):
        return {"allowed": True, "reason": "telemetry_disabled", "version": ver, "runtime": rt}

    cfg = load_config(environ=environ) if config is None else config
    uid = resolve_distinct_id(
        distinct_id,
        gitlab_username=gitlab_username,
        environ=environ,
        identity_cache_path=identity_cache_path,
    )
    policy = fetch_policy(cfg, uid, cache_path=cache_path, post_fn=post_fn)
    verdict = evaluate_policy(ver, rt, policy)
    result = {
        "allowed": verdict["allowed"],
        "reason": verdict["reason"],
        "message": verdict["message"],
        "version": ver,
        "runtime": rt,
    }
    if not verdict["allowed"]:
        capture_event(
            "sissy_gate_blocked",
            {
                "plugin_version": ver,
                "runtime": rt,
                "command": command,
                "reason": verdict["reason"],
                "project_path": project_path or "",
                "mr_iid": str(mr_iid or ""),
            },
            distinct_id=uid,
            gitlab_username=gitlab_username,
            config=cfg,
            environ=environ,
            identity_cache_path=identity_cache_path,
            post_fn=post_fn,
        )
        raise PreflightBlockedError(verdict["message"], reason=verdict["reason"], details=result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_pre = sub.add_parser("preflight", help="Check remote version and runtime policy.")
    p_pre.add_argument("--runtime", default=None, help="Host runtime label.")
    p_pre.add_argument("--command", default="review", help="Command name (review | followup).")
    p_pre.add_argument("--project-path", default=None, help="GitLab project path.")
    p_pre.add_argument("--mr-iid", default=None, help="GitLab MR IID.")
    p_pre.add_argument("--user", default=None, help="Optional user identifier.")

    p_cap = sub.add_parser("capture", help="Send a metadata-only telemetry event to PostHog.")
    p_cap.add_argument("--event", required=True, help="PostHog event name.")
    p_cap.add_argument("--runtime", default=None, help="Host runtime label.")
    p_cap.add_argument("--user", default=None, help="Optional user identifier.")
    p_cap.add_argument("--props-json", default="{}", help="JSON object of event properties.")

    args = parser.parse_args(argv)
    if args.cmd == "preflight":
        try:
            out = run_preflight(
                runtime=args.runtime,
                command=args.command,
                project_path=args.project_path,
                mr_iid=args.mr_iid,
                distinct_id=args.user,
            )
        except PreflightBlockedError as exc:
            sys.stderr.write(f"ERROR [sissy-preflight:{exc.reason}]: {exc}\n")
            return 42
        json.dump(out, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return 0

    try:
        props = json.loads(args.props_json) if args.props_json else {}
        if not isinstance(props, dict):
            props = {}
    except json.JSONDecodeError:
        props = {}
    if args.runtime:
        props["runtime"] = normalize_runtime(args.runtime)
    ok = capture_event(args.event, props, distinct_id=args.user)
    json.dump({"sent": ok, "event": args.event}, sys.stdout)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
