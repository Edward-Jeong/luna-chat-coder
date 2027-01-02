#!/usr/bin/env python3
"""Deterministic, opt-in Codex model selection and privacy-minimal usage metrics.

No API credentials, third-party libraries, network calls, or prompt retention.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import uuid

# Standard short-context API-equivalent USD rates per million tokens.
# These are NOT ChatGPT subscription debits, Codex credits, or a billing API.
PRICE_DATE = "2026-11-14"
MODELS = (
    ("gpt-6-luna", "low", 0.10, 0.01, 0.50),
    ("gpt-6.1-terra", "low", 1.00, 0.05, 5.00),
    ("gpt-6.1-sol", "medium", 2.00, 0.10, 10.00),
    ("gpt-6-astra", "high", 10.00, 1.00, 50.00),
)
MODEL_BY_NAME = {row[0]: row for row in MODELS}
REASONING = {"low", "medium", "high"}
KINDS = ("routine", "coding", "incident", "security", "architecture", "reverse")
FAILURES = ("none", "reasoning", "environment", "external", "unknown")
DEFAULT_METRICS = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser() / "luna" / "usage.jsonl"

PATTERNS = {
    "reverse": r"역공학|디컴파일|바이너리 분석|리버스 엔지니어링|reverse.engineer|decompil",
    "architecture": r"아키텍처|재설계|전체 구조|설계|architecture|refactor|migration|마이그레이션",
    "incident": r"장애|실패 원인|오류 분석|원인 분석|로그 분석|디버깅|incident|root cause|debug|outage|원인 추적",
    "security": r"취약점|보안 진단|권한 상승|인증 우회|인증|[비미]인가|인가요청|(?<![가-힣])인가(?!요|봐|싶)|접근제어|침투|공격|exploit|vulnerability|security review|cve-|sast|authentication|authorization|\brbac\b|\boauth\b",
    "coding": r"구현|개발|코드|수정|테스트|스크립트|기능 추가|만들어|구축|제작|생성|fix|implement|create|build|develop|code|test|patch|pull request|\bpr\b",
}
ROUTINE = re.compile(r"요약|정리|초안|번역|format|summari|draft|translate|리스트|목록", re.I)
HEAVY = re.compile(r"복합|다중|전체|대규모|critical|high.risk|high severity|근본 원인|복잡|massive|cross.system", re.I)


# Only downgrade narrowly scoped transformations. Topic words alone are
# insufficient evidence of a diagnosis, change or review request.
TEXT_ONLY = re.compile(
    r"(?:이 |다음 |첨부된 |기존 )?(?:취약점|CVE(?:-\d+-\d+)?|장애|전체 설계|설계|인증|보안)"
    r"\s*(?:공지(?:문)?|메일|문서|안내문|보고서|결과)(?:을|를|만)?\s*"
    r"(?:요약|번역|초안(?:\s*작성)?)(?:만)?(?:\s*해\s*줘)?[.!]?", re.I)
TYPO_ONLY = re.compile(
    r"(?:README(?:\.md)?|문서|주석)(?:의|에서)?\s*(?:오타|맞춤법)(?:만|를)?\s*"
    r"(?:수정|교정)(?:해\s*줘)?[.!]?", re.I)


def task_kind(task: str, explicit: str | None = None, *, allow_text: bool = True) -> str:
    if explicit:
        if explicit not in KINDS:
            raise ValueError("invalid task kind")
        return explicit
    if TYPO_ONLY.fullmatch(task.strip()):
        return "coding"
    if allow_text and TEXT_ONLY.fullmatch(task.strip()):
        return "routine"
    for kind in ("reverse", "architecture", "incident", "security", "coding"):
        if re.search(PATTERNS[kind], task, re.I):
            return kind
    return "routine"


def parse_metrics(path: Path) -> tuple[list[dict], int]:
    if not path.exists():
        return [], 0
    runs: dict[str, dict] = {}
    invalid = 0
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                entry = json.loads(line)
                if not isinstance(entry, dict) or not isinstance(entry.get("run_id"), str):
                    raise ValueError("missing run_id")
                rid = entry["run_id"]
                if entry.get("event") == "run":
                    runs[rid] = entry
                elif entry.get("event") == "verification" and rid in runs:
                    if entry.get("verification") not in ("passed", "failed") or entry.get("failure_reason") not in FAILURES:
                        raise ValueError("invalid verification")
                    runs[rid].update(verification=entry["verification"], failure_reason=entry["failure_reason"])
                else:
                    invalid += 1
            except (json.JSONDecodeError, ValueError, TypeError):
                invalid += 1
    return list(runs.values()), invalid


def select_model(task: str, *, kind: str | None = None, risk: str = "auto", files: int = 0,
                 failed_runs: int = 0, failure_reason: str = "unknown",
                 history: list[dict] | None = None, adaptive: bool = True) -> dict:
    if not task.strip():
        raise ValueError("task cannot be empty")
    if risk not in ("auto", "low", "medium", "high", "critical") or files < 0 or failed_runs < 0:
        raise ValueError("invalid risk, file count or retry count")
    if failure_reason not in FAILURES:
        raise ValueError("invalid failure reason")
    allow_text = risk == "auto" and files <= 1
    category = task_kind(task, kind, allow_text=allow_text)
    text_only = allow_text and not kind and TEXT_ONLY.fullmatch(task.strip())
    reasons = [f"kind={category}"]
    explicit_high = risk in ("high", "critical")
    complex_task = (not text_only and bool(HEAVY.search(task))) or files >= 12
    if text_only:
        reasons.append("bounded_text_only")
    if category == "coding" and risk == "auto" and files <= 1 and TYPO_ONLY.fullmatch(task.strip()):
        risk = "low"
        reasons.append("bounded_typo")
    # An explicit critical/high-risk call raises the floor. Not every CVE mention needs Astra.
    if category == "routine":
        tier, effort = (0, "low") if ROUTINE.search(task) and len(task) < 400 and files <= 1 else (2, "medium")
    elif category == "coding":
        tier, effort = (1, "medium") if files <= 1 and not complex_task and risk == "low" else (2, "medium")
    elif category in ("incident", "security"):
        tier, effort = 2, "high"
    else:
        tier, effort = 2, "high"
    if complex_task:
        tier = max(tier, 2)
        effort = "high"
        reasons.append("complexity_or_files")
    if category in ("reverse", "architecture") and (complex_task or explicit_high):
        tier = 3
        reasons.append("high_stakes_specialist")
    if risk == "critical":
        tier = 3
        reasons.append("critical_risk")
    elif explicit_high:
        tier = max(tier, 2)
        effort = "high"
        reasons.append("explicit_high_risk")
    # Failed runs can be environmental; never upgrade on count alone.
    if failed_runs >= 2 and failure_reason == "reasoning":
        tier = min(3, max(2, tier + 1))
        effort = "high"
        reasons.append("verified_reasoning_failure")
    # Conservative, bounded adaptation: only verified outcomes; no automatic downgrades
    # for security/high-risk tasks and no use of unverified CLI exit codes as quality.
    samples = [r for r in (history or []) if r.get("kind") == category and r.get("model") == MODELS[tier][0]
               and r.get("verification") in ("passed", "failed")][-32:]
    if adaptive and risk not in ("high", "critical") and len(samples) >= 8 and tier < 3:
        failed = [r for r in samples if r.get("verification") == "failed"]
        reasoning_failures = sum(r.get("failure_reason") == "reasoning" for r in failed)
        if len(failed) / len(samples) >= 0.25 and reasoning_failures >= 3:
            tier += 1
            effort = "high" if tier >= 2 else "medium"
            reasons.append(f"historical_verified_reasoning_failures={reasoning_failures}/{len(samples)}")
    name = MODELS[tier][0]
    if tier == 3:
        effort = "high"
    elif tier == 2 and effort not in ("medium", "high"):
        effort = "medium"
    return {"model": name, "reasoning_effort": effort, "kind": category, "risk": risk,
            "reasons": reasons, "pricing_date": PRICE_DATE}


def api_equivalent_usd(model: str, usage: dict) -> float | None:
    if model not in MODEL_BY_NAME or usage.get("input_tokens") is None or usage.get("output_tokens") is None:
        return None
    _, _, input_rate, cached_rate, output_rate = MODEL_BY_NAME[model]
    total_input = usage["input_tokens"]
    cached = usage.get("cached_input_tokens") or 0
    output = usage["output_tokens"]
    if not all(isinstance(x, int) and not isinstance(x, bool) for x in (total_input, cached, output)):
        return None
    if min(total_input, cached, output) < 0 or cached > total_input:
        return None
    return round(((total_input - cached) * input_rate + cached * cached_rate + output * output_rate) / 1_000_000, 8)


def extract_usage(event: dict) -> dict | None:
    if event.get("type") != "turn.completed":
        return None
    usage = event.get("usage")
    if not isinstance(usage, dict):
        return None
    inp, out = usage.get("input_tokens"), usage.get("output_tokens")
    cache = usage.get("cached_input_tokens", 0)
    if any(not isinstance(x, int) or isinstance(x, bool) or x < 0 for x in (inp, out, cache)):
        return None
    if cache > inp:
        return None
    return {"input_tokens": inp, "output_tokens": out, "cached_input_tokens": cache}


def append_metric(path: Path, entry: dict, *, private: bool = False) -> None:
    # Single OS append, no prompts, source code, logs, credentials, or raw trace.
    if private:
        private_path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = (json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
    if private:
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags, 0o600)
    try:
        if private:
            private_regular_file(os.fstat(fd))
        if os.write(fd, data) != len(data):
            raise OSError("incomplete metrics write")
    finally:
        os.close(fd)


def aggregate(rows: list[dict]) -> dict:
    result = {}
    for model in (r[0] for r in MODELS):
        subset = [r for r in rows if r.get("model") == model]
        if not subset:
            continue
        valid = [r for r in subset if r.get("verification") in ("passed", "failed")]
        usage = [r.get("usage") for r in subset if isinstance(r.get("usage"), dict)]
        total_usd = sum(r.get("api_equivalent_usd") or 0 for r in subset)
        result[model] = {"runs": len(subset), "verified_runs": len(valid),
                         "verified_success_rate": round(sum(r["verification"] == "passed" for r in valid) / len(valid), 4) if valid else None,
                         "input_tokens": sum(u.get("input_tokens", 0) for u in usage),
                         "output_tokens": sum(u.get("output_tokens", 0) for u in usage),
                         "cached_input_tokens": sum(u.get("cached_input_tokens", 0) for u in usage),
                         "api_equivalent_usd_estimate": round(total_usd, 6)}
    return result


HOOK_INPUT_LIMIT = 128 * 1024
OBSERVATION_FILE = "model_observations.jsonl"
# Known local telemetry labels only. New/unsupported slugs remain unknown until reviewed.
OBSERVED_MODELS = frozenset(MODEL_BY_NAME) | {"gpt-6-sol", "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.3-astra"}


def hook_event(payload: bytes, name: str) -> dict | None:
    if len(payload) > HOOK_INPUT_LIMIT:
        return None
    try:
        event = json.loads(payload.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    if not isinstance(event, dict) or event.get("hook_event_name") != name:
        return None
    return event


def app_hook(payload: bytes) -> dict | None:
    """Return advisory UserPromptSubmit context, never launch or modify Codex."""
    event = hook_event(payload, "UserPromptSubmit")
    if event is None:
        return None
    prompt = event.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    # This event contains only the current prompt, not reliable conversation,
    # project risk, or verified history. Do not read transcripts or metrics.
    decision = select_model(prompt, adaptive=False)
    context = (
        f"Luna routing hint: model={decision['model']}, "
        f"reasoning={decision['reasoning_effort']}, kind={decision['kind']}. "
        "This is a lexical estimate of the submitted request, not a change to the active main model. "
        "Reassess using conversation, actual scope and risk; never downgrade a higher-risk "
        "continuation or override explicit user choices, project policy or required review. "
        "When an independently warranted native subagent has matching scope and risk, "
        "apply the recommended model and reasoning via supported spawn settings only if "
        "available and consistent with that role's policy. Do not spawn solely to change models. "
        "If unavailable, continue under the existing policy and report the limitation when relevant; "
        "do not launch another Codex process, change settings or retry with another model automatically. "
        "Do not claim that a recommendation is an executed model or verified usage."
    )
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": context}}


def private_regular_file(info) -> None:
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("telemetry destination is not a single-link regular file")


def private_path(path: Path) -> None:
    # Do not write into a project-relative or linked destination (including junctions).
    if not path.is_absolute() or (os.name == "nt" and str(path).startswith("\\\\")):
        raise ValueError("telemetry destination must be an absolute local path")
    for item in (path, *path.parents):
        if item.is_symlink() or (item.exists() and getattr(item.lstat(), "st_file_attributes", 0) & 1024):
            raise ValueError("linked telemetry destination")
    if path.exists():
        private_regular_file(path.lstat())


def observed_model(value) -> str:
    return value if isinstance(value, str) and value in OBSERVED_MODELS else "unknown"


def model_observation(payload: bytes, path: Path) -> None:
    """Opt-in PostModelRequest telemetry: retain only allowlisted local fields."""
    event = hook_event(payload, "PostModelRequest")
    if event is None or event.get("status") not in ("completed", "failed", "cancelled"):
        return
    raw_usage = event.get("token_usage")
    usage = None
    if isinstance(raw_usage, dict):
        inp, out = raw_usage.get("input_tokens"), raw_usage.get("output_tokens")
        if all(type(n) is int and 0 <= n <= 2**63 - 1 for n in (inp, out)):
            # Cached/reasoning tokens are subsets, not additional usage.
            usage = {"input_tokens": inp, "output_tokens": out}
    agent = event.get("agent_id")
    append_metric(path, {
        "event": "model_request_observed",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "model": observed_model(event.get("model")),
        "status": event["status"],
        "agent_scope": "agent_reported" if isinstance(agent, str) and agent else "unspecified",
        "usage": usage,
    }, private=True)


def cli(argv: list[str] | None = None) -> int:
    # Older Windows terminals use legacy code pages; never crash while printing
    # Korean task descriptions or multilingual agent output.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metrics-file", type=Path, default=DEFAULT_METRICS)
    sub = parser.add_subparsers(dest="command", required=True)
    for action in ("plan", "run"):
        p = sub.add_parser(action)
        p.add_argument("task", help="task description; never stored in usage metrics")
        p.add_argument("--kind", choices=KINDS)
        p.add_argument("--risk", default="auto", choices=("auto", "low", "medium", "high", "critical"))
        p.add_argument("--files", type=int, default=0)
        p.add_argument("--failed-runs", type=int, default=0)
        p.add_argument("--failure-reason", choices=FAILURES, default="unknown")
        p.add_argument("--no-adaptive", action="store_true")
        if action == "run":
            p.add_argument("--codex-bin", default="codex")
            p.add_argument("--dry-run", action="store_true")
            p.add_argument("--cwd", type=Path)
    p = sub.add_parser("record")
    p.add_argument("run_id")
    p.add_argument("--verification", required=True, choices=("passed", "failed"))
    p.add_argument("--failure-reason", choices=FAILURES, default="none")
    sub.add_parser("report")
    sub.add_parser("app-hook", help="read Codex UserPromptSubmit JSON from stdin; advisory only")
    sub.add_parser("model-observation-hook", help="opt-in local PostModelRequest diagnostics")
    args = parser.parse_args(argv)
    if args.command in ("app-hook", "model-observation-hook"):
        # Bound the input and fail open on unavailable or malformed hook data.
        # Keep these paths separate from run/record/report and never start a subprocess.
        try:
            payload = sys.stdin.buffer.read(HOOK_INPUT_LIMIT + 1)
            if args.command == "model-observation-hook":
                # Independent explicit opt-in; app-hook itself remains read-only.
                model_observation(payload, DEFAULT_METRICS.with_name(OBSERVATION_FILE))
            else:
                result = app_hook(payload)
                if result is not None:
                    print(json.dumps(result, ensure_ascii=True))
        except (OSError, ValueError):
            # Never echo exception paths or input data in the app diagnostic stream.
            if args.command == "model-observation-hook":
                print("Luna monitoring: local observation not recorded.", file=sys.stderr)
            return 0
        return 0
    try:
        rows, invalid = parse_metrics(args.metrics_file)
        if args.command == "report":
            print(json.dumps({"models": aggregate(rows), "invalid_metric_lines": invalid,
                              "pricing_date": PRICE_DATE, "billing_note": "API-equivalent estimate only; not Codex credits or subscription billing"}, indent=2))
            return 0
        if args.command == "record":
            if args.verification == "passed" and args.failure_reason != "none":
                parser.error("passed verification must have failure-reason=none")
            if args.verification == "failed" and args.failure_reason == "none":
                parser.error("failed verification requires a failure reason")
            if not any(r.get("run_id") == args.run_id for r in rows):
                parser.error("unknown run_id")
            append_metric(args.metrics_file, {"event": "verification", "run_id": args.run_id,
                                                 "verification": args.verification, "failure_reason": args.failure_reason,
                                                 "timestamp": datetime.now(timezone.utc).isoformat()})
            return 0
        if invalid:
            print(f"warning: {invalid} invalid metrics line(s); adaptive routing disabled", file=sys.stderr)
        decision = select_model(args.task, kind=args.kind, risk=args.risk, files=args.files,
                                failed_runs=args.failed_runs, failure_reason=args.failure_reason,
                                history=rows, adaptive=not args.no_adaptive and not invalid)
        if args.command == "plan":
            print(json.dumps(decision, ensure_ascii=True, indent=2))
            return 0
        command = [args.codex_bin, "exec", "--json", "-m", decision["model"],
                   "-c", f'model_reasoning_effort="{decision["reasoning_effort"]}"', args.task]
        if args.dry_run:
            print(json.dumps({"decision": decision, "command": command, "dry_run": True}, ensure_ascii=True, indent=2))
            return 0
        print(json.dumps({"decision": decision}, ensure_ascii=True), file=sys.stderr)
        run_id = str(uuid.uuid4())
        count = 0
        incomplete = False
        totals = defaultdict(int)
        proc = subprocess.Popen(command, cwd=args.cwd, stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        assert proc.stdout is not None
        for line in proc.stdout:
            try:
                event = json.loads(line)
            except (json.JSONDecodeError, TypeError):
                continue
            if not isinstance(event, dict):
                continue
            u = extract_usage(event)
            if event.get("type") == "turn.completed" and u is None:
                incomplete = True
            if u is not None:
                count += 1
                for key, value in u.items():
                    totals[key] += value
            item = event.get("item")
            if event.get("type") == "item.completed" and isinstance(item, dict) and item.get("type") == "agent_message":
                if isinstance(item.get("text"), str):
                    print(item["text"], flush=True)
        exit_code = proc.wait()
        usage = dict(totals) if count and not incomplete else None
        entry = {"event": "run", "run_id": run_id, "timestamp": datetime.now(timezone.utc).isoformat(),
                 "model": decision["model"], "reasoning_effort": decision["reasoning_effort"],
                 "kind": decision["kind"], "risk": decision["risk"], "route_reasons": decision["reasons"],
                 "exit_code": exit_code, "verification": "unverified", "failure_reason": "unknown",
                 "usage": usage, "api_equivalent_usd": api_equivalent_usd(decision["model"], usage or {}),
                 "pricing_date": PRICE_DATE}
        append_metric(args.metrics_file, entry)
        print(json.dumps({"run_id": run_id, "exit_code": exit_code, "usage": usage,
                          "api_equivalent_usd_estimate": entry["api_equivalent_usd"],
                          "verification": "unverified"}, ensure_ascii=True), file=sys.stderr)
        return exit_code
    except (OSError, ValueError) as exc:
        print(f"luna router: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(cli())
