"""Synthetic local rollouts only. No credentials or actual Codex runs."""
from datetime import datetime, timedelta, timezone
import json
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

    def report(self, *args):
        before = {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}
        output = subprocess.check_output([sys.executable, "-B", str(SCRIPT), "--home", str(self.home), *args])
        self.assertNotIn(b"SECRET", output)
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
               "model": "SECRET", "kind": "SECRET", "usage": {"input_tokens": 20, "output_tokens": 4}}
        self.write("luna/usage.jsonl", [row, row, dict(row, run_id="other", usage=None),
                   dict(row, run_id="past", timestamp=(self.t - timedelta(days=32)).isoformat())])
        result = self.report()
        self.assertEqual(result["router_runs"], 2)
        self.assertEqual(result["router"]["model"]["unknown"]["total_tokens"], 24)
        self.assertEqual(result["warnings_all_files"]["runs_without_usage"], 1)
        self.assertEqual(result["sessions_with_usage"], 0)

    def test_resets_malformed_and_archived(self):
        t = self.t
        self.write("archived_sessions/a.jsonl", [None, counts(t, 5, 1), counts(t, 0, 0),
                                               counts(t, 2, 1), counts(t, -1, 1)])
        report = self.report()
        self.assertEqual(report["sessions"]["model"]["unknown"]["total_tokens"], 9)
        self.assertFalse(report["router_file_found"])
        self.assertEqual(report["warnings_all_files"], {"invalid_lines": 1, "counter_resets_skipped": 1,
                                                       "missing_cumulative_counts": 1})

    def test_monitor_complete_kst_weeks_cache_and_request_comparison(self):
        end = datetime.now(timezone(timedelta(hours=9))).replace(hour=0, minute=0, second=0, microsecond=0)
        prev, recent = end - timedelta(days=14), end - timedelta(days=7)
        user = {"type": "user_message", "message": "SECRET 메일 요약"}
        rows = [event(prev, {"id": "SECRET", "cwd": "SECRET"}, "session_meta"),
                event(prev, {"model": "gpt-6-astra"}, "turn_context"),
                counts(prev - timedelta(microseconds=1), 20, 2),
                event(prev, user), counts(prev, 120, 12),
                event(recent.astimezone(timezone.utc), user),
                counts(recent, 140, 14), counts(recent + timedelta(days=1), 170, 17),
                event(recent + timedelta(days=2), user), counts(end - timedelta(microseconds=1), 220, 22),
                counts(end, 900, 99)]
        self.write("sessions/s.jsonl", rows)
        self.write("archived_sessions/duplicate.jsonl", rows)
        self.write("luna/usage.jsonl", [{"event": "run", "run_id": "SECRET",
                   "timestamp": recent.isoformat(), "exit_code": 7,
                   "usage": {"input_tokens": 11, "output_tokens": 2}}])
        result = self.report("--monitor")
        self.assertEqual(result["schema"], "luna.monitor.v1")
        self.assertEqual(result["previous"]["total_tokens"], 110)
        current = result["recent"]
        self.assertEqual(current["requests_with_usage"], 2)
        self.assertEqual(current["cached_input_tokens"], 50)
        self.assertEqual(current["by_project"], {"P001": 110})
        self.assertEqual(current["by_model"], {"gpt-6-astra": 110})
        self.assertEqual(current["signals"]["failed_router_tokens"], 13)
        self.assertEqual(current["signals"]["estimated_routine_astra_tokens"], 110)
        self.assertEqual(result["observed_change_pct"], {"tokens_per_request": -50, "total_tokens": 0})

    def test_monitor_unknown_baseline_and_gaps(self):
        t = self.t - timedelta(days=1)
        row = counts(t, 90, 10)
        del row["payload"]["info"]["total_token_usage"]["cached_input_tokens"]
        self.write("sessions/simple.jsonl", [row])
        report = self.report("--monitor")
        self.assertIsNone(report["previous"]["total_tokens"])
        self.assertIsNone(report["recent"]["tokens_per_request"])
        self.assertIsNone(report["recent"]["cached_input_tokens"])
        self.assertIsNone(report["observed_change_pct"]["total_tokens"])
        self.assertIsNone(report["observed_change_pct"]["tokens_per_request"])
        self.assertIsNone(report["recent"]["signals"]["failed_router_tokens"])
