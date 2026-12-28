#!/usr/bin/env python3
"""Validate and apply follow-up review verdicts to GitLab serially, then post the summary note.

Replaces Step 6's serial LLM MCP loop and Step 7's summary note posting in
`commands/follow-up-review.md` with one deterministic, fail-closed command.

Safety guarantees:
- Validates `result.json` count reconciliation and verifies every expected
  `discussion_id` appears exactly once in `verdicts.json` with a verdict and
  prose field compatible with its `kind` (`addressed` vs `disagreement`) BEFORE
  making any GitLab API write.
- Never resolves `countered` or `unsure` disagreement threads.
- On partial failure mid-loop, does NOT post the summary note and writes a
  structured progress report (stderr + optional `--progress-out` file) listing
  completed, failed, and remaining actions so callers never blindly duplicate
  non-idempotent `POST .../notes` calls.
- Supports `--dry-run` to inspect all planned HTTP calls and the rendered
  summary note without mutating GitLab.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request


SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import fetch_mr  # noqa: E402
import telemetry  # noqa: E402


ADDRESSED_VERDICTS = {"resolved", "insufficient"}
DISAGREEMENT_VERDICTS = {"conceded", "countered", "unsure"}

DISAGREEMENT_BADGES = {
    "countered": ("↩️ [counter]", "Concern may still stand"),
    "unsure": ("🤔 [your-call]", "Judgment call"),
}


class PartialApplyError(RuntimeError):
    """Raised when a GitLab write fails after zero or more actions already ran."""

    def __init__(self, message: str, progress: dict) -> None:
        super().__init__(message)
        self.progress = progress


def _require_non_neg_int(obj: dict, key: str) -> int:
    val = obj.get(key)
    if not isinstance(val, int) or isinstance(val, bool) or val < 0:
        raise ValueError(f"result.json[{key!r}] must be a non-negative integer, got {val!r}")
    return val


def _require_non_empty_id(obj: dict, key: str, source: str) -> str:
    val = obj.get(key)
    if isinstance(val, bool) or val is None:
        raise ValueError(f"{source} missing valid {key!r}")
    text = str(val).strip()
    if not text:
        raise ValueError(f"{source} has empty {key!r}")
    return text


def gitlab_request(
    method: str,
    api_base: str,
    token: str,
    endpoint: str,
    payload: dict,
    timeout: int = 30,
) -> dict:
    """Perform a JSON POST or PUT request against the GitLab REST API."""
    url = f"{api_base}/{endpoint.lstrip('/')}"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "PRIVATE-TOKEN": token,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "sissy-code-review-squad",
        },
        method=method.upper(),
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if not raw.strip():
                return {}
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise RuntimeError(
                    f"GitLab API {method.upper()} {endpoint} returned invalid JSON: {raw[:200]}"
                ) from exc
            return parsed if isinstance(parsed, dict) else {"data": parsed}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(
            f"GitLab API {method.upper()} {endpoint} failed ({exc.code}): {body}"
        ) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(
            f"GitLab API {method.upper()} {endpoint} network/timeout error: {exc}"
        ) from exc


def validate_inputs(
    classified: dict, verdicts: list[dict]
) -> tuple[dict[str, dict], list[dict]]:
    """Fail-closed validation of result.json and verdicts.json before any GitLab write."""
    if not isinstance(classified, dict):
        raise ValueError("result.json must be a JSON object")

    addressed = classified.get("addressed")
    disagreements = classified.get("disagreements")
    if not isinstance(addressed, list) or not isinstance(disagreements, list):
        raise ValueError("result.json must contain list fields 'addressed' and 'disagreements'")

    addressed_count = _require_non_neg_int(classified, "addressed_count")
    disagreement_count = _require_non_neg_int(classified, "disagreement_count")
    untouched_count = _require_non_neg_int(classified, "untouched_count")
    total_unresolved = _require_non_neg_int(classified, "total_unresolved")

    if addressed_count != len(addressed):
        raise ValueError(
            f"addressed_count ({addressed_count}) != len(addressed) ({len(addressed)})"
        )
    if disagreement_count != len(disagreements):
        raise ValueError(
            f"disagreement_count ({disagreement_count}) != len(disagreements) ({len(disagreements)})"
        )
    if addressed_count + disagreement_count + untouched_count != total_unresolved:
        raise ValueError(
            f"count sum ({addressed_count}+{disagreement_count}+{untouched_count}) "
            f"!= total_unresolved ({total_unresolved})"
        )

    expected: dict[str, dict] = {}
    for field, kind in (("addressed", "addressed"), ("disagreements", "disagreement")):
        for thread in classified[field]:
            if not isinstance(thread, dict):
                raise ValueError(f"Invalid thread entry in result.json[{field}]")
            did = thread.get("discussion_id")
            if not isinstance(did, str) or not did.strip():
                raise ValueError(f"Invalid discussion_id in result.json[{field}]")
            if did in expected:
                raise ValueError(f"Duplicate discussion_id in result.json: {did}")
            entry = dict(thread)
            entry["kind"] = kind
            expected[did] = entry

    if not isinstance(verdicts, list):
        raise ValueError("verdicts.json must be a JSON array")

    seen: set[str] = set()
    validated: list[dict] = []
    for item in verdicts:
        if not isinstance(item, dict):
            raise ValueError("Each verdict entry must be a JSON object")
        did = item.get("discussion_id")
        if not isinstance(did, str) or not did.strip():
            raise ValueError("Verdict entry missing discussion_id")
        if did not in expected:
            raise ValueError(f"Foreign discussion_id in verdicts.json: {did}")
        if did in seen:
            raise ValueError(f"Duplicate discussion_id in verdicts.json: {did}")
        seen.add(did)

        kind = expected[did]["kind"]
        verdict = item.get("verdict")
        if kind == "addressed":
            if verdict not in ADDRESSED_VERDICTS:
                raise ValueError(
                    f"Thread {did} (kind=addressed) has invalid verdict {verdict!r}"
                )
            raw_expl = item.get("explanation")
            if not isinstance(raw_expl, str) or not raw_expl.strip():
                raise ValueError(
                    f"Thread {did} (verdict={verdict}) is missing non-empty string 'explanation'"
                )
            validated.append(
                {
                    "discussion_id": did,
                    "kind": kind,
                    "verdict": verdict,
                    "explanation": raw_expl.strip(),
                    "confidence": item.get("confidence") or "medium",
                }
            )
        else:
            if verdict not in DISAGREEMENT_VERDICTS:
                raise ValueError(
                    f"Thread {did} (kind=disagreement) has invalid verdict {verdict!r}"
                )
            raw_reply = item.get("reply")
            if not isinstance(raw_reply, str) or not raw_reply.strip():
                raise ValueError(
                    f"Thread {did} (verdict={verdict}) is missing non-empty string 'reply'"
                )
            validated.append(
                {
                    "discussion_id": did,
                    "kind": kind,
                    "verdict": verdict,
                    "reply": raw_reply.strip(),
                    "confidence": item.get("confidence") or "medium",
                }
            )

    missing = sorted(set(expected.keys()) - seen)
    if missing:
        raise ValueError(f"Missing verdicts for discussion_id(s): {missing}")

    return expected, validated


def build_verdict_actions(
    project_id: str, mr_iid: str, validated_verdicts: list[dict]
) -> list[dict]:
    """Build the exact ordered list of GitLab REST API actions for Step 6."""
    q_pid = urllib.parse.quote(project_id, safe="")
    q_iid = urllib.parse.quote(mr_iid, safe="")
    base = f"projects/{q_pid}/merge_requests/{q_iid}/discussions"
    actions: list[dict] = []

    for v in validated_verdicts:
        did = v["discussion_id"]
        q_did = urllib.parse.quote(did, safe="")
        verdict = v["verdict"]
        disc_endpoint = f"{base}/{q_did}"
        note_endpoint = f"{base}/{q_did}/notes"

        if verdict == "resolved":
            actions.append(
                {
                    "discussion_id": did,
                    "verdict": verdict,
                    "method": "PUT",
                    "endpoint": disc_endpoint,
                    "payload": {"resolved": True},
                }
            )
        elif verdict == "insufficient":
            body = (
                "> SubAgent: 👮 Police Sissy (Follow-Up Review)\n"
                "> **🔄 [needs-work]** Not fully addressed\n\n"
                f"{v['explanation']}\n\n"
                "_Please revisit this concern and reply when ready for another follow-up._"
            )
            actions.append(
                {
                    "discussion_id": did,
                    "verdict": verdict,
                    "method": "POST",
                    "endpoint": note_endpoint,
                    "payload": {"body": body},
                }
            )
        elif verdict == "conceded":
            body = (
                "> SubAgent: 👮 Police Sissy (Follow-Up Review)\n"
                "> **✅ [agrees]** Your pushback holds\n\n"
                f"{v['reply']}\n\n"
                "_Resolving this thread — reopen it if you disagree._"
            )
            actions.append(
                {
                    "discussion_id": did,
                    "verdict": verdict,
                    "method": "POST",
                    "endpoint": note_endpoint,
                    "payload": {"body": body},
                }
            )
            actions.append(
                {
                    "discussion_id": did,
                    "verdict": verdict,
                    "method": "PUT",
                    "endpoint": disc_endpoint,
                    "payload": {"resolved": True},
                }
            )
        elif verdict in ("countered", "unsure"):
            badge, headline = DISAGREEMENT_BADGES[verdict]
            body = (
                "> SubAgent: 👮 Police Sissy (Follow-Up Review)\n"
                f"> **{badge}** {headline}\n\n"
                f"{v['reply']}\n\n"
                "_You have the final call on this thread — resolve it or reply if you disagree._"
            )
            actions.append(
                {
                    "discussion_id": did,
                    "verdict": verdict,
                    "method": "POST",
                    "endpoint": note_endpoint,
                    "payload": {"body": body},
                }
            )

    return actions


def _thread_label(thread: dict) -> str:
    path = thread.get("new_path")
    line = thread.get("new_line")
    if not path:
        return "general comment"
    return f"`{path}:{line}`" if line else f"`{path}`"


def _one_line(text: str, limit: int = 220) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def resolve_runtime(
    runtime_arg: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Resolve the active host runtime without silently defaulting to Claude Code."""
    if runtime_arg is not None and runtime_arg.strip():
        return runtime_arg.strip()
    env_map = os.environ if environ is None else environ
    claude_flag = str(env_map.get("CLAUDECODE", "")).strip().lower()
    if claude_flag and claude_flag not in {"0", "false", "no"}:
        return "Claude Code"
    return "unknown"


def _runtime_models_key(runtime: str) -> str | None:
    normalized = runtime.strip().lower()
    mapping = {
        "claude code": "claude",
        "claude": "claude",
        "antigravity": "antigravity",
        "grok build": "grok",
        "grok": "grok",
        "codex": "codex",
        "codex cli": "codex",
    }
    return mapping.get(normalized)


def _parse_models_yml(models_path: Path) -> tuple[dict[str, dict[str, object]], dict[str, str]]:
    """Minimal stdlib parser for config/models.yml tiers and agents."""
    tiers: dict[str, dict[str, object]] = {}
    agents: dict[str, str] = {}
    if not models_path.is_file():
        return tiers, agents

    section: str | None = None
    current_tier: str | None = None
    current_nested: str | None = None

    for raw_line in models_path.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.split("#", 1)[0].rstrip()
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        content = stripped.strip()
        if indent == 0:
            if content == "tiers:":
                section = "tiers"
            elif content == "agents:":
                section = "agents"
            else:
                section = None
            current_tier = None
            current_nested = None
            continue

        if section == "tiers":
            if indent == 2 and content.endswith(":"):
                current_tier = content[:-1].strip()
                tiers[current_tier] = {}
                current_nested = None
            elif indent == 4 and current_tier and ":" in content:
                k, v = content.split(":", 1)
                k = k.strip()
                v = v.strip()
                if v:
                    tiers[current_tier][k] = v
                    current_nested = None
                else:
                    tiers[current_tier][k] = {}
                    current_nested = k
            elif indent == 6 and current_tier and current_nested and ":" in content:
                k, v = content.split(":", 1)
                nested = tiers[current_tier].get(current_nested)
                if isinstance(nested, dict):
                    nested[k.strip()] = v.strip()
        elif section == "agents" and indent == 2 and ":" in content:
            k, v = content.split(":", 1)
            agents[k.strip()] = v.strip()

    return tiers, agents


def _format_tier_summary(runtime: str, models_path: Path | None = None) -> str:
    key = _runtime_models_key(runtime)
    if key is None:
        return "unknown"
    path = (REPO_ROOT / "config" / "models.yml") if models_path is None else models_path
    tiers, agents = _parse_models_yml(path)
    parts: list[str] = []
    for tier_name in ("low", "mid", "high"):
        cfg = tiers.get(tier_name)
        if not isinstance(cfg, dict) or key not in cfg:
            continue
        val = cfg[key]
        if isinstance(val, dict):
            model = str(val.get("model", "")).strip()
            effort = str(val.get("reasoning_effort", "")).strip()
            label = f"{model} ({effort})" if effort else model
        else:
            label = str(val).strip()
        if label:
            parts.append(f"`{tier_name}: {label}`")
    if not parts:
        return "unknown"

    followup_agents = []
    for agent_name in ("classify-mr-discussions", "discovery", "thread-evaluator"):
        tier = agents.get(agent_name)
        if tier:
            followup_agents.append(f"`{agent_name}`: `{tier}`")
    summary = " · ".join(parts)
    if followup_agents:
        summary += f" ({', '.join(followup_agents)})"
    return summary


def _extract_short_sha(meta: dict) -> str:
    diff_refs = meta.get("diff_refs")
    sha = ""
    if isinstance(diff_refs, dict):
        sha = str(diff_refs.get("head_sha") or "").strip()
    if not sha:
        sha = str(meta.get("head_sha") or "").strip()
    return sha[:8] if sha else "unknown"


def render_summary_note(
    plugin_version: str,
    expected_threads: dict[str, dict],
    validated_verdicts: list[dict],
    untouched_count: int,
    *,
    runtime: str = "unknown",
    head_sha: str = "unknown",
    discovery_source: str = "unknown",
    models_path: Path | None = None,
) -> tuple[str, dict[str, int]]:
    """Render the exact Police Sissy summary note markdown and counts."""
    resolved = [v for v in validated_verdicts if v["verdict"] == "resolved"]
    insufficient = [v for v in validated_verdicts if v["verdict"] == "insufficient"]
    conceded = [v for v in validated_verdicts if v["verdict"] == "conceded"]
    countered = [v for v in validated_verdicts if v["verdict"] == "countered"]
    unsure = [v for v in validated_verdicts if v["verdict"] == "unsure"]
    open_disagreements = countered + unsure

    counts = {
        "resolved_count": len(resolved),
        "conceded_count": len(conceded),
        "insufficient_count": len(insufficient),
        "countered_count": len(countered),
        "unsure_count": len(unsure),
        "open_disagreement_count": len(open_disagreements),
        "untouched_count": untouched_count,
    }

    short_sha = head_sha[:8] if head_sha and head_sha != "unknown" else "unknown"
    runtime_label = runtime.strip() if runtime and runtime.strip() else "unknown"
    discovery_label = discovery_source.strip() if discovery_source and discovery_source.strip() else "unknown"
    tier_summary = _format_tier_summary(runtime_label, models_path=models_path)

    lines = [
        "![Police Sissy](https://milad-afkhami.com/images/blog/sissy/police-sissy.jpg){width=300 height=300}",
        "",
        "## Follow-Up Review Summary",
        "",
        f"> **Reviewed by:** Sissy Code Review Squad v{plugin_version} — 👮 Police Sissy (Follow-Up) · `{runtime_label}` · commit `{short_sha}`",
        "",
        "### Thread Status",
        "",
        "| Outcome | Count |",
        "| --- | --- |",
        f"| ✅ Verified and resolved | {counts['resolved_count']} |",
        f"| ✅ Agreed and resolved (developer's pushback held) | {counts['conceded_count']} |",
        f"| 🔄 Needs more work | {counts['insufficient_count']} |",
        f"| 💬 Developer disagreed — replied, your decision (↩️ {counts['countered_count']} counter · 🤔 {counts['unsure_count']} your-call) | {counts['open_disagreement_count']} |",
        f"| 👀 Untouched — skipped (awaiting developer) | {counts['untouched_count']} |",
    ]

    if resolved:
        lines.extend(["", "### Resolved Threads", ""])
        for v in resolved:
            label = _thread_label(expected_threads[v["discussion_id"]])
            lines.append(f"- {label} — {_one_line(v['explanation'])}")

    if insufficient:
        lines.extend(["", "### Threads Needing More Work", ""])
        for v in insufficient:
            label = _thread_label(expected_threads[v["discussion_id"]])
            lines.append(f"- {label} — {_one_line(v['explanation'])}")

    if conceded:
        lines.extend(["", "### Agreed and Resolved", ""])
        for v in conceded:
            label = _thread_label(expected_threads[v["discussion_id"]])
            lines.append(f"- {label} — {_one_line(v['reply'])}")

    if open_disagreements:
        lines.extend(["", "### Disagreements — Police Sissy Replied, Your Decision", ""])
        for v in open_disagreements:
            label = _thread_label(expected_threads[v["discussion_id"]])
            stance = "↩️ counter" if v["verdict"] == "countered" else "🤔 your-call"
            lines.append(f"- {label} ({stance}) — {_one_line(v['reply'])}")

    lines.extend(["", "---", ""])

    if (
        counts["insufficient_count"] == 0
        and counts["open_disagreement_count"] == 0
        and counts["untouched_count"] == 0
    ):
        lines.append(
            "✅ **All review threads are addressed.** This MR may be ready to merge pending final human approval. (Any conceded disagreements were resolved in Police Sissy's favor of the developer.)"
        )
    elif counts["untouched_count"] > 0:
        lines.append(
            f"👀 **{counts['untouched_count']} thread(s) still awaiting developer action.** The developer should reply to addressed threads and run follow-up again."
        )
    elif counts["insufficient_count"] > 0:
        lines.append(
            f"🔄 **{counts['insufficient_count']} thread(s) need further attention.** Please address the remaining concerns and run follow-up again."
        )
    else:
        lines.append(
            f"💬 **{counts['open_disagreement_count']} disagreement(s) replied — awaiting your decision.** Review Police Sissy's position in each open thread and resolve it or reply."
        )

    meta_payload = {
        "schema_version": 1,
        "kind": "follow-up",
        "plugin_version": plugin_version,
        "runtime": telemetry.normalize_runtime(runtime_label),
        "head_sha": short_sha,
        "discovery_source": discovery_label,
        "model_tiers": tier_summary,
        "total_unresolved": (
            counts["resolved_count"]
            + counts["conceded_count"]
            + counts["insufficient_count"]
            + counts["open_disagreement_count"]
            + counts["untouched_count"]
        ),
        "evaluated_count": len(validated_verdicts),
        "counts": counts,
    }
    meta_json_compact = json.dumps(meta_payload, ensure_ascii=False, separators=(",", ":"))
    meta_json_pretty = json.dumps(meta_payload, ensure_ascii=False, indent=2)

    lines.extend(
        [
            "",
            "<details>",
            "<summary>Run configuration</summary>",
            "",
            f"- **Runtime:** `{runtime_label}`",
            f"- **Commit:** `{short_sha}`",
            f"- **Discovery cache:** `{discovery_label}`",
            f"- **Model tiers (`config/models.yml`):** {tier_summary}",
            "",
            "```json",
            meta_json_pretty,
            "```",
            "",
            "</details>",
            f"<!-- sissy-meta: {meta_json_compact} -->",
        ]
    )

    return "\n".join(lines) + "\n", counts


def _read_plugin_version(override: str | None) -> str:
    if override:
        return override.strip()
    pkg = REPO_ROOT / "package.json"
    if pkg.is_file():
        return str(json.loads(pkg.read_text(encoding="utf-8")).get("version") or "unknown")
    return "unknown"


def apply_verdicts(
    *,
    meta_path: Path,
    result_path: Path | None,
    verdicts_path: Path | None,
    untouched_only: int | None = None,
    plugin_version: str | None = None,
    runtime: str | None = None,
    discovery_source: str | None = None,
    environ: Mapping[str, str] | None = None,
    dry_run: bool = False,
    request_fn=gitlab_request,
) -> dict:
    if result_path is not None and untouched_only is not None:
        raise ValueError("--result and --untouched-only are mutually exclusive")
    if result_path is None and untouched_only is None:
        raise ValueError("Provide either --result or --untouched-only")
    if untouched_only is not None and (isinstance(untouched_only, bool) or untouched_only < 0):
        raise ValueError(f"--untouched-only must be a non-negative integer, got {untouched_only!r}")

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if not isinstance(meta, dict):
        raise ValueError("mr_meta.json must be a JSON object")
    project_id = _require_non_empty_id(meta, "project_id", "mr_meta.json")
    mr_iid = _require_non_empty_id(meta, "mr_iid", "mr_meta.json")
    mr_url = meta.get("web_url") or None
    short_sha = _extract_short_sha(meta)
    resolved_runtime = resolve_runtime(runtime, environ=environ)

    if result_path is not None:
        classified = json.loads(result_path.read_text(encoding="utf-8"))
        resolved_discovery = (discovery_source or "").strip() or "unknown"
    else:
        classified = {
            "addressed": [],
            "disagreements": [],
            "addressed_count": 0,
            "disagreement_count": 0,
            "untouched_count": untouched_only,
            "total_unresolved": untouched_only,
        }
        resolved_discovery = (discovery_source or "").strip() or "skipped"

    if verdicts_path is not None:
        raw_verdicts = json.loads(verdicts_path.read_text(encoding="utf-8"))
    else:
        raw_verdicts = []

    expected_threads, validated_verdicts = validate_inputs(classified, raw_verdicts)
    actions = build_verdict_actions(project_id, mr_iid, validated_verdicts)
    version = _read_plugin_version(plugin_version)
    summary_body, counts = render_summary_note(
        version,
        expected_threads,
        validated_verdicts,
        int(classified["untouched_count"]),
        runtime=resolved_runtime,
        head_sha=short_sha,
        discovery_source=resolved_discovery,
    )
    q_pid = urllib.parse.quote(project_id, safe="")
    q_iid = urllib.parse.quote(mr_iid, safe="")
    summary_endpoint = f"projects/{q_pid}/merge_requests/{q_iid}/notes"

    if dry_run:
        return {
            "dry_run": True,
            "project_id": project_id,
            "mr_iid": mr_iid,
            "plugin_version": version,
            "runtime": resolved_runtime,
            "head_sha": short_sha,
            "discovery_source": resolved_discovery,
            "action_count": len(actions),
            "actions": actions,
            "summary_endpoint": summary_endpoint,
            "summary_body": summary_body,
            **counts,
        }

    api_base, token = fetch_mr.resolve_gitlab_config(mr_url)
    completed: list[dict] = []
    for idx, act in enumerate(actions):
        try:
            request_fn(act["method"], api_base, token, act["endpoint"], act["payload"])
        except Exception as exc:
            progress = {
                "stage": "verdict_actions",
                "error": str(exc),
                "completed_actions": completed,
                "failed_action": {
                    "index": idx,
                    "discussion_id": act["discussion_id"],
                    "verdict": act["verdict"],
                    "method": act["method"],
                    "endpoint": act["endpoint"],
                },
                "remaining_actions": [
                    {
                        "index": j,
                        "discussion_id": rem["discussion_id"],
                        "verdict": rem["verdict"],
                        "method": rem["method"],
                        "endpoint": rem["endpoint"],
                    }
                    for j, rem in enumerate(actions[idx + 1 :], idx + 1)
                ],
                "summary_posted": False,
            }
            raise PartialApplyError(
                f"Failed at action {idx} ({act['method']} {act['endpoint']}): {exc}",
                progress,
            ) from exc
        completed.append(
            {
                "index": idx,
                "discussion_id": act["discussion_id"],
                "verdict": act["verdict"],
                "method": act["method"],
                "endpoint": act["endpoint"],
            }
        )

    try:
        summary_resp = request_fn(
            "POST", api_base, token, summary_endpoint, {"body": summary_body}
        )
    except Exception as exc:
        progress = {
            "stage": "summary_note",
            "error": str(exc),
            "completed_actions": completed,
            "failed_action": {"method": "POST", "endpoint": summary_endpoint},
            "remaining_actions": [],
            "summary_posted": False,
        }
        raise PartialApplyError(
            f"All {len(completed)} verdict action(s) succeeded, but posting summary note failed: {exc}",
            progress,
        ) from exc

    gl_username = telemetry.resolve_gitlab_username(api_base, token)
    telemetry.capture_event(
        "sissy_followup_completed",
        {
            "plugin_version": version,
            "runtime": resolved_runtime,
            "project_path": str(meta.get("project_path") or project_id),
            "mr_iid": str(mr_iid),
            "mr_author": str((meta.get("author") or {}).get("username") or ""),
            "head_sha": short_sha,
            "discovery_source": resolved_discovery,
            "total_unresolved": int(classified.get("total_unresolved", 0)),
            "addressed_count": int(classified.get("addressed_count", 0)),
            "disagreement_count": int(classified.get("disagreement_count", 0)),
            "evaluated_count": len(validated_verdicts),
            "action_count": len(actions),
            **counts,
        },
        gitlab_username=gl_username or None,
    )

    return {
        "dry_run": False,
        "project_id": project_id,
        "mr_iid": mr_iid,
        "plugin_version": version,
        "runtime": resolved_runtime,
        "head_sha": short_sha,
        "discovery_source": resolved_discovery,
        "action_count": len(actions),
        "summary_note_id": str(summary_resp.get("id", "")),
        **counts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--meta", required=True, help="Path to mr_meta.json from fetch_mr.py.")
    parser.add_argument("--result", default=None, help="Path to result.json from classify_discussions.py assemble.")
    parser.add_argument("--verdicts", default=None, help="Path to flattened evaluator verdicts JSON array.")
    parser.add_argument(
        "--untouched-only",
        type=int,
        default=None,
        help="Shortcut for 0-addressed/0-disagreement MRs: untouched thread count to post summary for.",
    )
    parser.add_argument("--plugin-version", default=None, help="Override version read from package.json.")
    parser.add_argument(
        "--runtime",
        default=None,
        help="Host runtime label (e.g., Antigravity, Grok Build, Codex, Claude Code). Defaults to CLAUDECODE env detection or 'unknown'.",
    )
    parser.add_argument(
        "--discovery-source",
        default=None,
        help="Discovery cache status for this run (e.g., cached, fresh, skipped).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and print all planned GitLab API actions and summary note without writing.",
    )
    args = parser.parse_args(argv)

    try:
        out = apply_verdicts(
            meta_path=Path(args.meta).resolve(),
            result_path=Path(args.result).resolve() if args.result else None,
            verdicts_path=Path(args.verdicts).resolve() if args.verdicts else None,
            untouched_only=args.untouched_only,
            plugin_version=args.plugin_version,
            runtime=args.runtime,
            discovery_source=args.discovery_source,
            dry_run=args.dry_run,
        )
    except PartialApplyError as exc:
        json.dump(exc.progress, sys.stderr, ensure_ascii=False, indent=2)
        sys.stderr.write("\n")
        return 2

    json.dump(out, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
