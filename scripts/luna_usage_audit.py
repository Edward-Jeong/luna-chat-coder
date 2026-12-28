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

from luna_model_router import KINDS, task_kind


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
    return values if all(type(n) is int and n >= 0 for n in values) else None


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


def model_name(value):
    if isinstance(value, str) and re.fullmatch(r"(?:gpt-[0-9]|o[0-9])[a-z0-9.-]{0,60}", value):
        return value
    return "unknown"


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


def audit(home: Path, days: int, now: datetime, metrics: Path | None = None, *, windows=None):
    start = windows[0].start if windows else now - timedelta(days=days)
    warnings = Counter()
    sessions = {k: defaultdict(Counter) for k in ("model", "project", "estimated_kind", "day_utc")}
    projects, seen, ids = {}, set(), set()
    for folder in ("sessions", "archived_sessions"):
        for path in sorted((home / folder).rglob("*.jsonl")):
            sid, previous = path.stem, (0, 0)
            model = project = kind = "unknown"
            previous_cache, request = 0, 0
            for row in records(path, warnings):
                p = row.get("payload")
                if not isinstance(p, dict):
                    continue
                if row.get("type") in ("session_meta", "turn_context"):
                    if row["type"] == "session_meta" and isinstance(p.get("id"), str):
                        sid = p["id"]
                    if "model" in p:
                        model = model_name(p["model"])
                    cwd = p.get("cwd")
                    if isinstance(cwd, str) and cwd:
                        project = projects.setdefault(os.path.normcase(cwd), f"P{len(projects)+1:03}")
                    continue
                if row.get("type") != "event_msg":
                    continue
                if p.get("type") == "user_message":
                    request += 1
                    msg = p.get("message")
                    kind = task_kind(msg) if isinstance(msg, str) and msg.strip() else "unknown"
                if p.get("type") != "token_count":
                    continue
                info = p.get("info")
                totals = info.get("total_token_usage") if isinstance(info, dict) else None
                current = tokens(totals)
                if current is None:
                    warnings["missing_cumulative_counts"] += 1
                    continue
                # Establish the baseline even for pre-window events. Repeated
                # rate-limit notifications commonly carry identical totals.
                delta = tuple(a - b for a, b in zip(current, previous))
                previous = current
                cache = totals.get("cached_input_tokens")
                if type(cache) is not int or not 0 <= cache <= current[0]:
                    cache = None
                cached = cache - previous_cache if None not in (cache, previous_cache) else None
                previous_cache = cache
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
                if windows:
                    window = windows[int(when >= windows[1].start)]
                    window.observe(when, model, project, kind, (sid, request) if request else None,
                                   delta, cached)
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
            if windows:
                window = windows[int(when >= windows[1].start)]
                window.routed(row.get("exit_code"), usage)
            if usage is None:
                warnings["runs_without_usage"] += 1
                continue
            kind = row.get("kind")
            add(routed["kind"], kind if kind in KINDS else "unknown", usage)
            add(routed["model"], model_name(row.get("model")), usage)
    return {"runtime_vs_auditor_directory": runtime_status(home), "from_utc": start.isoformat(), "through_utc": now.isoformat(),
            "sessions_with_usage": len(ids), "sessions": sessions,
            "router_file_found": metrics.is_file(), "router_runs": len(runs), "router": routed,
            "warnings_all_files": warnings,
            "note": "Separate overlapping sources; do not add. Input includes cache. Not credits. "
                    "Project = local cwd alias. Task kinds are estimates. Empty data means unknown."}


KST = timezone(timedelta(hours=9))


class Week:
    """Keep only aggregates and local keys for counting distinct observed requests."""

    def __init__(self, start):
        self.start = start
        self.models, self.projects = Counter(), Counter()
        self.requests, self.days = set(), set()
        self.inputs = self.outputs = self.cached = self.unattributed = 0
        self.runs = self.failed = self.failed_tokens = self.unknown_exits = 0
        self.routine_astra = 0

    def observe(self, when, model, project, kind, request, delta, cached):
        total = sum(delta)
        self.days.add(when.astimezone(KST).date())
        self.models[model] += total
        self.projects[project] += total
        self.inputs += delta[0]
        self.outputs += delta[1]
        if self.cached is None or cached is None or not 0 <= cached <= delta[0]:
            self.cached = None
        else:
            self.cached += cached
        if request:
            self.requests.add(request)
        else:
            self.unattributed += total
        if "astra" in model and kind == "routine":
            self.routine_astra += total

    def routed(self, exit_code, usage):
        self.runs += 1
        if type(exit_code) is not int:
            self.unknown_exits += 1
        elif exit_code:
            self.failed += 1
            if usage is None:
                self.failed_tokens = None
            elif self.failed_tokens is not None:
                self.failed_tokens += sum(usage)

    def summary(self):
        total = self.inputs + self.outputs
        per_request = total / len(self.requests) if self.requests and not self.unattributed else None
        return {
            "from_kst": self.start.date().isoformat(),
            "through_kst": (self.start + timedelta(days=6)).date().isoformat(),
            "active_days": len(self.days), "requests_with_usage": len(self.requests),
            "input_tokens": self.inputs if total else None, "output_tokens": self.outputs if total else None,
            "total_tokens": total or None, "cached_input_tokens": self.cached if total else None,
            "tokens_per_request": round(per_request, 2) if per_request else None,
            "by_model": self.models, "by_project": self.projects,
            "signals": {
                "tokens_without_user_event": self.unattributed if total else None,
                "estimated_routine_astra_tokens": self.routine_astra if total else None,
                "router_runs": self.runs, "unknown_exit_codes": self.unknown_exits,
                "failed_router_runs": self.failed if self.runs else None,
                "failed_router_tokens": self.failed_tokens if self.runs else None,
            },
        }


def monitor(home: Path, now: datetime, metrics: Path | None = None):
    """Compare complete Korea calendar days in one pass, sharing project aliases."""
    end = now.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    windows = [Week(end - timedelta(days=n)) for n in (14, 7)]
    report = audit(home, 14, end - timedelta(microseconds=1), metrics, windows=windows)
    previous, recent = [window.summary() for window in windows]
    changes = {}
    for key in ("total_tokens", "tokens_per_request"):
        old, new = previous[key], recent[key]
        changes[key] = round((new / old - 1) * 100, 2) if old and new is not None else None
    return {
        "schema": "luna.monitor.v1", "generated_at_utc": now.astimezone(timezone.utc).isoformat(),
        "previous": previous, "recent": recent, "observed_change_pct": changes,
        "router_file_found": report["router_file_found"], "warnings_all_files": report["warnings_all_files"],
        "note": "Observed token changes, not causal savings or credits. Cache is included in input. "
                "Compare cwd aliases only within this report. Requests with usage count once per week. "
                "Routine includes unclassified tasks. Signals are leads only. Router data overlaps sessions. "
                "Missing data is unknown. Check warnings and workload mix before interpreting trends.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path(os.getenv("CODEX_HOME") or Path.home() / ".codex"))
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--days", type=int, default=30)
    group.add_argument("--monitor", action="store_true", help="compare the last two complete 7-day KST periods")
    args = parser.parse_args()
    if not 1 <= args.days <= 3650:
        parser.error("--days must be between 1 and 3650")
    now = datetime.now(timezone.utc)
    result = monitor(args.home, now) if args.monitor else audit(args.home, args.days, now)
    print(json.dumps(result, indent=2, sort_keys=True))
