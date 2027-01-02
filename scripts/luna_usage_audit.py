#!/usr/bin/env python3
"""Local-only Codex token audit. Emit aggregates, never prompts, paths or session IDs."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from luna_model_router import (KINDS, MODELS, OBSERVATION_FILE, observed_model,
                               private_path, select_model, task_kind)


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (ValueError, OverflowError):
        return None


def tokens(usage):
    if not isinstance(usage, dict):
        return None
    values = tuple(usage.get(k) for k in ("input_tokens", "output_tokens"))
    return values if all(type(n) is int and 0 <= n <= 2**63 - 1 for n in values) else None


def records(path, warnings):
    try:
        with path.open("rb") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    if isinstance(row, dict):
                        yield row
                        continue
                except (ValueError, RecursionError):
                    pass
                warnings["invalid_lines"] += 1
    except OSError:
        warnings["unreadable_files"] += 1


def add(groups, key, delta):
    groups[key].update(input_tokens=delta[0], output_tokens=delta[1], total_tokens=sum(delta))


def runtime_status(home: Path):
    result = {}
    for name in ("luna_workspace.py", "luna_model_router.py"):
        local = home / "luna" / "runtime" / name
        reference = Path(__file__).with_name(name)
        try:
            if not local.is_file():
                result[name] = "missing"
            elif local.samefile(reference):
                result[name] = "running_installed_copy"
            else:
                result[name] = ("same" if hashlib.sha256(local.read_bytes()).digest() ==
                                hashlib.sha256(reference.read_bytes()).digest() else "different")
        except OSError:
            result[name] = "unknown"
    return result


def audit(home: Path, days: int, now: datetime, metrics: Path | None = None):
    start = now - timedelta(days=days)
    warnings = Counter()
    sessions = {k: defaultdict(Counter) for k in (
        "model", "project", "estimated_kind", "day_utc", "estimated_hint_alignment")}
    tiers = {row[0]: i for i, row in enumerate(MODELS)}
    projects, seen, ids = {}, set(), set()
    for folder in ("sessions", "archived_sessions"):
        for path in sorted((home / folder).rglob("*.jsonl")):
            sid, previous = path.stem, (0, 0)
            model = project = kind = hint = "unknown"
            for row in records(path, warnings):
                p = row.get("payload")
                if not isinstance(p, dict):
                    continue
                if row.get("type") in ("session_meta", "turn_context"):
                    if row["type"] == "session_meta" and isinstance(p.get("id"), str):
                        sid = p["id"]
                    if "model" in p:
                        model = observed_model(p["model"])
                    cwd = p.get("cwd")
                    if isinstance(cwd, str) and cwd:
                        project = projects.setdefault(os.path.normcase(cwd), f"P{len(projects)+1:03}")
                    continue
                if row.get("type") != "event_msg":
                    continue
                if p.get("type") == "user_message":
                    msg = p.get("message")
                    kind = task_kind(msg) if isinstance(msg, str) and msg.strip() else "unknown"
                    # Recomputed lexical estimate, not proof that app-hook actually ran.
                    # A short context-dependent reply must not be interpreted as a cheap route.
                    hint = (select_model(msg, adaptive=False)["model"]
                            if isinstance(msg, str) and msg.strip() and len(msg) <= 128 * 1024
                            and not re.fullmatch(r"(?:Q[0-9]+\s*)?(?:계속|진행|이어서)(?:해\s*줘)?[.!]?",
                                                 msg.strip(), re.I)
                            else "unknown")
                if p.get("type") != "token_count":
                    continue
                info = p.get("info")
                current = tokens(info.get("total_token_usage")) if isinstance(info, dict) else None
                if current is None:
                    warnings["missing_cumulative_counts"] += 1
                    continue
                # Establish the baseline even for pre-window events. Repeated
                # rate-limit notifications commonly carry identical totals.
                delta = tuple(a - b for a, b in zip(current, previous))
                previous = current
                if min(delta) < 0:
                    warnings["counter_resets_skipped"] += 1
                    continue
                when = timestamp(row.get("timestamp"))
                if when is None:
                    warnings["invalid_timestamps"] += 1
                    continue
                key = sid, when, current
                if not start <= when <= now or not sum(delta) or key in seen:
                    continue
                seen.add(key)
                ids.add(sid)
                alignment = "unknown"
                if model in tiers and hint in tiers:
                    alignment = ("matches_hint" if tiers[model] == tiers[hint] else
                                 "higher_tier_than_hint" if tiers[model] > tiers[hint] else
                                 "lower_tier_than_hint")
                add(sessions["estimated_hint_alignment"], alignment, delta)
                for axis, label in (("model", model), ("project", project), ("estimated_kind", kind),
                                    ("day_utc", when.date().isoformat())):
                    add(sessions[axis], label, delta)

    metrics = metrics or home / "luna" / "usage.jsonl"
    routed = {"model": defaultdict(Counter), "kind": defaultdict(Counter)}
    runs = set()
    if metrics.is_file():
        for row in records(metrics, warnings):
            if row.get("event") != "run":
                continue
            rid, when = row.get("run_id"), timestamp(row.get("timestamp"))
            if not isinstance(rid, str) or not rid or when is None:
                warnings["invalid_runs"] += 1
                continue
            if not start <= when <= now or rid in runs:
                continue
            runs.add(rid)
            usage = tokens(row.get("usage"))
            if usage is None:
                warnings["runs_without_usage"] += 1
                continue
            kind = row.get("kind")
            add(routed["kind"], kind if kind in KINDS else "unknown", usage)
            add(routed["model"], observed_model(row.get("model")), usage)
    observations = observation_audit(home, start, now, warnings)
    return {"model_request_observations": observations,
            "runtime_vs_auditor_directory": runtime_status(home), "from_utc": start.isoformat(), "through_utc": now.isoformat(),
            "sessions_with_usage": len(ids), "sessions": sessions,
            "router_file_found": metrics.is_file(), "router_runs": len(runs), "router": routed,
            "warnings_all_files": warnings,
            "note": "Separate overlapping sources; do not add. Input includes cache. Not credits. "
                    "Project = local cwd alias. Task kinds and hint alignment are estimates. Empty data means unknown. "
                    "PostModelRequest observations may overlap both sources; never add them."}


def observation_audit(home, start, now, warnings):
    path = home / "luna" / OBSERVATION_FILE
    groups = {name: defaultdict(Counter) for name in ("by_model", "by_status", "by_agent_scope", "by_scope_and_model")}
    observed = measured = 0
    try:
        private_path(path)
        found = path.is_file()
    except (OSError, ValueError):
        found = False
        warnings["linked_or_unavailable_observation_file"] += 1
    if found:
        for row in records(path, warnings):
            when = timestamp(row.get("timestamp"))
            status = row.get("status")
            if row.get("event") != "model_request_observed" or when is None or status not in ("completed", "failed", "cancelled"):
                warnings["invalid_observations"] += 1
                continue
            if not start <= when <= now:
                continue
            usage = tokens(row.get("usage"))
            scope = "agent_reported" if row.get("agent_scope") == "agent_reported" else "unspecified"
            observed += 1
            measured += usage is not None
            model = observed_model(row.get("model"))
            for axis, label in (("by_model", model), ("by_status", status), ("by_agent_scope", scope),
                                ("by_scope_and_model", scope + "/" + model)):
                group = groups[axis][label]
                group["attempts_observed"] += 1
                if usage is None:
                    group["missing_usage"] += 1
                else:
                    group["attempts_with_usage"] += 1
                    add(groups[axis], label, usage)
    return {"file_found": found, "attempts_observed": observed, "attempts_with_usage": measured,
            **groups, "note": "Observed diagnostic hook events, not unique turns. Missing agent ID does not prove root. "
            "Failed/cancelled usage is not necessarily wasted. Duplicate hook registrations may duplicate observations."}


def sum_usage(groups):
    measured = [row["total_tokens"] for row in groups.values() if "total_tokens" in row]
    return sum(measured) if measured else None


def monitor(home: Path, days: int, now: datetime):
    current = audit(home, days, now)
    # Existing audit bounds are inclusive; avoid counting the shared endpoint twice.
    previous = audit(home, days, now - timedelta(days=days, microseconds=1))
    trend = {}
    for source, axis in (("sessions", "model"), ("router", "model"), ("model_request_observations", "by_model")):
        a, b = sum_usage(current[source][axis]), sum_usage(previous[source][axis])
        delta = a - b if a is not None and b is not None else None
        trend[source] = {"current_total_tokens": a, "previous_total_tokens": b,
                         "delta_tokens": delta,
                         "delta_percent": round(100 * delta / b, 2) if delta is not None and b else None}
    obs = current["model_request_observations"]
    session_models = current["sessions"]["model"]
    session_total = sum_usage(session_models)
    noncompleted = sum_usage({k: v for k, v in obs["by_status"].items() if k in ("failed", "cancelled")})
    hints = current["sessions"]["estimated_hint_alignment"]
    signals = {
        "higher_tier_than_lexical_hint_tokens": hints.get("higher_tier_than_hint", {}).get("total_tokens"),
        "session_input_share_percent": round(100 * sum(v["input_tokens"] for v in session_models.values()) / session_total, 2)
        if session_total else None,
        "observed_noncompleted_attempt_tokens": noncompleted,
        "observed_attempts_missing_usage": obs["attempts_observed"] - obs["attempts_with_usage"]
        if obs["file_found"] else None,
    }
    return {"schema_version": 1, "report_generated_at_utc": now.isoformat(),
            "window_days": days, "current": current, "previous": previous, "trend": trend,
            "review_signals": signals,
            "interpretation": [
                "Sources overlap: never sum them. Observations require optional PostModelRequest hook.",
                "Hint alignment is recomputed from prompt text and the recorded model, not an applied-routing or waste measure.",
                "Window deltas are changes in observed tokens, not causal savings; workload and coverage may differ.",
                "Compare task mix and missing usage before interpreting changes; project aliases are run-local.",
                "No direct account quota, actual bill, or quality-adjusted savings are measured.",
                "Review signals are candidates for investigation, not measured waste; runtime status refers to report generation.",
            ]}


def save_monitor(home: Path, report: dict) -> None:
    path = home / "luna" / "monitor" / "report.json"
    private_path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write((json.dumps(report, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        except Exception:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        private_path(path)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path(os.getenv("CODEX_HOME") or Path.home() / ".codex"))
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--monitor", action="store_true", help="compare current and previous windows, local only")
    parser.add_argument("--save-monitor", action="store_true", help="save monitor/report.json inside Codex home")
    args = parser.parse_args()
    if args.save_monitor and not args.monitor:
        parser.error("--save-monitor requires --monitor")
    if not 1 <= args.days <= 3650:
        parser.error("--days must be between 1 and 3650")
    now = datetime.now(timezone.utc)
    report = monitor(args.home, args.days, now) if args.monitor else audit(args.home, args.days, now)
    if args.save_monitor:
        try:
            save_monitor(args.home, report)
        except (OSError, ValueError):
            parser.error("could not save local monitor report")
    print(json.dumps(report, indent=2, sort_keys=True))
