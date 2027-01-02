"""Synthetic local rollouts only. No credentials or actual Codex runs."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "luna_usage_audit.py"


def event(t, payload, typ="event_msg"):
    return {"timestamp": t.isoformat().replace("+00:00", "Z"), "type": typ, "payload": payload}


def counts(t, i, o):
    return event(t, {"type": "token_count", "info": {"total_token_usage": {
        "input_tokens": i, "output_tokens": o, "cached_input_tokens": i // 2,
        "reasoning_output_tokens": o // 2}}})


class UsageAudit(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.t = datetime.now(timezone.utc) - timedelta(days=1)

    def write(self, path, rows):
        path = self.home / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    def report(self, *args, read_only=True):
        before = {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}
        output = subprocess.check_output([sys.executable, "-B", str(SCRIPT), "--home", str(self.home), *args])
        self.assertNotIn(b"SECRET", output)
        self.assertNotIn(b"secret-customer", output)
        if read_only:
            self.assertEqual(before, {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()})
        return json.loads(output)

    def test_boundary_cache_duplicates_and_attribution(self):
        t = self.t
        rows = [event(t, {"id": "SECRET", "cwd": "SECRET"}, "session_meta"),
                counts(t - timedelta(days=31), 1000, 90),
                event(t, {"model": "gpt-6.1-sol"}, "turn_context"),
                event(t, {"type": "user_message", "message": "SECRET 코드 수정"}),
                counts(t, 1010, 92), counts(t + timedelta(seconds=1), 1010, 92),
                event(t, {"model": "gpt-6-astra"}, "turn_context"),
                counts(t, 1020, 93), counts(t + timedelta(days=2), 9999, 300)]
        self.write("sessions/2026/12/active.jsonl", rows)
        self.write("archived_sessions/copy.jsonl", rows)
        result = self.report()
        self.assertEqual(result["sessions_with_usage"], 1)
        stats = result["sessions"]
        self.assertEqual(stats["model"]["gpt-6.1-sol"]["total_tokens"], 12)
        self.assertEqual(stats["model"]["gpt-6-astra"]["total_tokens"], 11)
        self.assertEqual(stats["project"]["P001"]["total_tokens"], 23)
        self.assertEqual(stats["estimated_kind"]["coding"]["total_tokens"], 23)

    def test_router_separate_window_and_missing_data(self):
        row = {"run_id": "SECRET", "event": "run", "timestamp": self.t.isoformat(),
               "model": "gpt-6-secret-customer", "kind": "SECRET", "usage": {"input_tokens": 20, "output_tokens": 4}}
        self.write("luna/usage.jsonl", [row, row, dict(row, run_id="other", usage=None),
                   dict(row, run_id="past", timestamp=(self.t - timedelta(days=32)).isoformat())])
        result = self.report()
        self.assertEqual(result["router_runs"], 2)
        self.assertEqual(result["router"]["model"]["unknown"]["total_tokens"], 24)
        self.assertEqual(result["warnings_all_files"]["runs_without_usage"], 1)
        self.assertEqual(result["sessions_with_usage"], 0)

    def test_resets_malformed_and_archived(self):
        t = self.t
        self.write("archived_sessions/a.jsonl", [None, event(t, {"model": "gpt-6-secret-customer"}, "turn_context"), counts(t, 5, 1), counts(t, 0, 0),
                                               counts(t, 2, 1), counts(t, -1, 1)])
        report = self.report()
        self.assertEqual(report["sessions"]["model"]["unknown"]["total_tokens"], 9)
        self.assertFalse(report["router_file_found"])
        self.assertEqual(report["warnings_all_files"], {"invalid_lines": 1, "counter_resets_skipped": 1,
                                                       "missing_cumulative_counts": 1})

    def test_local_attempt_hook_and_monitor_report(self):
        router = SCRIPT.with_name("luna_model_router.py")
        env = dict(os.environ, CODEX_HOME=str(self.home))
        payload = {"hook_event_name": "PostModelRequest", "model": "gpt-6.2-sol",
                   "status": "completed", "agent_id": "SECRET-agent",
                   "agent_type": "SECRET-role", "turn_id": "SECRET-turn",
                   "cwd": "SECRET-path", "error": "SECRET-error",
                   "token_usage": {"input_tokens": 40, "output_tokens": 10}}
        def hook(row):
            result = subprocess.run([sys.executable, "-I", "-B", str(router), "model-observation-hook"],
                                    input=json.dumps(row).encode(), env=env, cwd=self.home,
                                    capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, b"")
        hook(payload)
        hook(dict(payload, status="failed", model="gpt-6.1-sol", token_usage={"input_tokens": 8, "output_tokens": 2}))
        hook(dict(payload, status="cancelled", token_usage=None, model="gpt-6-secret-customer"))
        hook(dict(payload, hook_event_name="UserPromptSubmit"))
        log = self.home / "luna/model_observations.jsonl"
        raw = log.read_bytes()
        self.assertNotIn(b"SECRET", raw)
        self.assertNotIn(b"secret-customer", raw)
        rows = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["agent_scope"], "agent_reported")
        self.assertEqual(rows[2]["model"], "unknown")
        self.assertIsNone(rows[2]["usage"])
        self.assertFalse((self.home / "luna/usage.jsonl").exists())
        audit = self.report()
        obs = audit["model_request_observations"]
        self.assertEqual(obs["attempts_observed"], 3)
        self.assertEqual(obs["attempts_with_usage"], 2)
        self.assertEqual(obs["by_model"]["gpt-6.2-sol"]["total_tokens"], 50)
        self.assertEqual(obs["by_scope_and_model"]["agent_reported/gpt-6.2-sol"]["total_tokens"], 50)
        self.assertEqual(obs["by_status"]["failed"]["total_tokens"], 10)
        self.assertEqual(obs["by_status"]["cancelled"]["missing_usage"], 1)
        monitor = self.report("--monitor", "--save-monitor", read_only=False)
        saved = self.home / "luna/monitor/report.json"
        self.assertEqual(json.loads(saved.read_bytes()), monitor)
        self.assertNotIn(b"SECRET", saved.read_bytes())
        self.assertIsNone(monitor["trend"]["model_request_observations"]["delta_tokens"])
        self.assertEqual(monitor["review_signals"]["observed_noncompleted_attempt_tokens"], 10)
        self.assertEqual(monitor["review_signals"]["observed_attempts_missing_usage"], 1)
        self.assertFalse((self.home / "hooks.json").exists())

    def test_monitor_compares_nonoverlapping_windows_and_prompt_hints(self):
        t = self.t
        previous = t - timedelta(days=7)
        self.write("sessions/a.jsonl", [
            event(previous, {"id": "SECRET-session", "cwd": "SECRET-project", "model": "gpt-6-astra"}, "session_meta"),
            event(previous, {"type": "user_message", "message": "README 오타 수정해줘"}),
            counts(previous, 80, 20),
            event(t, {"model": "gpt-6.1-terra"}, "turn_context"),
            event(t, {"type": "user_message", "message": "README 오타 수정해줘"}),
            counts(t, 120, 30),
        ])
        result = self.report("--monitor", "--days", "7")
        self.assertEqual(result["trend"]["sessions"]["previous_total_tokens"], 100)
        self.assertEqual(result["trend"]["sessions"]["current_total_tokens"], 50)
        self.assertEqual(result["trend"]["sessions"]["delta_tokens"], -50)
        self.assertEqual(result["trend"]["sessions"]["delta_percent"], -50.0)
        self.assertEqual(result["review_signals"]["session_input_share_percent"], 80.0)
        self.assertEqual(result["current"]["sessions"]["estimated_hint_alignment"]["matches_hint"]["total_tokens"], 50)
        self.assertEqual(result["previous"]["sessions"]["estimated_hint_alignment"]["higher_tier_than_hint"]["total_tokens"], 100)
        self.assertIsNone(result["trend"]["router"]["delta_tokens"])
        self.assertFalse((self.home / "luna/monitor/report.json").exists())

    def test_linked_observation_destination_is_not_written(self):
        destination = self.home / "luna"
        destination.mkdir()
        outside = self.home / "outside"
        outside.write_text("preserve", encoding="utf-8")
        try:
            (destination / "model_observations.jsonl").symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        payload = {"hook_event_name": "PostModelRequest", "model": "gpt-6.1-sol",
                   "status": "completed", "token_usage": {"input_tokens": 4, "output_tokens": 1}}
        result = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT.with_name("luna_model_router.py")),
                                 "model-observation-hook"], input=json.dumps(payload).encode(),
                                env=dict(os.environ, CODEX_HOME=str(self.home)), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(outside.read_text(encoding="utf-8"), "preserve")

    def test_nonregular_or_hardlinked_observation_file_is_refused(self):
        destination = self.home / "luna"
        destination.mkdir()
        outside = self.home / "outside"
        outside.write_text("preserve", encoding="utf-8")
        target = destination / "model_observations.jsonl"
        payload = {"hook_event_name": "PostModelRequest", "model": "gpt-6.1-sol",
                   "status": "completed", "token_usage": {"input_tokens": 4, "output_tokens": 1}}
        command = [sys.executable, "-I", "-B", str(SCRIPT.with_name("luna_model_router.py")),
                   "model-observation-hook"]
        env = dict(os.environ, CODEX_HOME=str(self.home))
        try:
            os.link(outside, target)
        except (OSError, NotImplementedError):
            self.skipTest("hardlinks unavailable")
        result = subprocess.run(command, input=json.dumps(payload).encode(), env=env,
                                capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(outside.read_text(encoding="utf-8"), "preserve")
        self.assertFalse(self.report()["model_request_observations"]["file_found"])
        target.unlink()
        if hasattr(os, "mkfifo"):
            os.mkfifo(target)
            result = subprocess.run(command, input=json.dumps(payload).encode(), env=env,
                                    capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            # audit must not try to open the FIFO either
            self.assertFalse(self.report()["model_request_observations"]["file_found"])

    def test_monitor_handles_corrupt_token_counts(self):
        t = self.t
        self.write("luna/usage.jsonl", [
            {"event": "run", "run_id": str(i), "timestamp": t.isoformat(), "model": "gpt-6.1-sol",
             "kind": "coding", "usage": {"input_tokens": value, "output_tokens": 1}}
            for i, value in enumerate([True, -1, 10**400, 20])
        ])
        result = self.report("--monitor")
        self.assertEqual(result["trend"]["router"]["current_total_tokens"], 21)
        self.assertEqual(result["current"]["warnings_all_files"]["runs_without_usage"], 3)
