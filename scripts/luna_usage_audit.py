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


def audit(home: Path, days: int, now: datetime, metrics: Path | None = None):
    start = now - timedelta(days=days)
    warnings = Counter()
    sessions = {k: defaultdict(Counter) for k in ("model", "project", "estimated_kind", "day_utc")}
    projects, seen, ids = {}, set(), set()
    for folder in ("sessions", "archived_sessions"):
        for path in sorted((home / folder).rglob("*.jsonl")):
            sid, previous = path.stem, (0, 0)
            model = project = kind = "unknown"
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
                    msg = p.get("message")
                    kind = task_kind(msg) if isinstance(msg, str) and msg.strip() else "unknown"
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
            add(routed["model"], model_name(row.get("model")), usage)
    return {"runtime_vs_auditor_directory": runtime_status(home), "from_utc": start.isoformat(), "through_utc": now.isoformat(),
            "sessions_with_usage": len(ids), "sessions": sessions,
            "router_file_found": metrics.is_file(), "router_runs": len(runs), "router": routed,
            "warnings_all_files": warnings,
            "note": "Separate overlapping sources; do not add. Input includes cache. Not credits. "
                    "Project = local cwd alias. Task kinds are estimates. Empty data means unknown."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path(os.getenv("CODEX_HOME") or Path.home() / ".codex"))
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()
    if not 1 <= args.days <= 3650:
        parser.error("--days must be between 1 and 3650")
    print(json.dumps(audit(args.home, args.days, datetime.now(timezone.utc)), indent=2, sort_keys=True))
