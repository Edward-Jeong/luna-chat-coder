"""Offline risk routing, accounting and Codex JSONL integration contract tests."""
import importlib.util
import os
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "scripts" / "luna_model_router.py"
spec = importlib.util.spec_from_file_location("luna_model_router", MOD)
router = importlib.util.module_from_spec(spec)
spec.loader.exec_module(router)


class DecisionTests(unittest.TestCase):
    def test_bounded_requests_and_exceptions(self):
        for task in ("취약점 공지 요약해줘", "장애 메일 초안 작성해줘", "전체 설계 문서 요약해줘"):
            self.assertEqual(router.select_model(task)["model"], "gpt-6-luna")
        self.assertEqual(router.select_model("README 오타 수정해줘")["model"], "gpt-6.1-terra")
        self.assertEqual(router.task_kind("이게 맞는 말인가요?"), "routine")
        for task in ("비인가 접근 차단 코드 수정", "미인가 요청 정책 수정", "인가요청 구현",
                     "인가 정책 변경", "인증/인가 코드 수정", "취약점 공지 요약 및 영향 분석",
                     "장애 메일 초안 작성 후 원인 분석", "인증 코드 및 README 오타 수정"):
            self.assertEqual(router.select_model(task)["reasoning_effort"], "high", task)
        self.assertEqual(router.select_model("전체 설계 문서 요약", risk="high")["model"], "gpt-6-astra")
        self.assertEqual(router.select_model("요약", risk="critical")["model"], "gpt-6-astra")
        self.assertEqual(router.select_model("취약점 공지 요약", kind="security")["kind"], "security")
        self.assertEqual(router.select_model("README 오타 수정", files=2)["model"], "gpt-6.1-sol")

    def test_routine_summary_uses_luna(self):
        self.assertEqual(router.select_model("보고서 요약")["model"], "gpt-6-luna")

    def test_bounded_code_uses_terra_when_explicitly_low_risk(self):
        route = router.select_model("스크립트 코드 수정", risk="low", files=1)
        self.assertEqual((route["model"], route["reasoning_effort"]), ("gpt-6.1-terra", "medium"))

    def test_standard_code_uses_sol(self):
        self.assertEqual(router.select_model("신규 기능 개발 및 테스트")["model"], "gpt-6.1-sol")

    def test_security_default_sol_high(self):
        self.assertEqual(router.select_model("SecuMS CVE-2026-123 취약점 분석")["reasoning_effort"], "high")
        self.assertEqual(router.select_model("SecuMS CVE 취약점 분석")["model"], "gpt-6.1-sol")

    def test_high_risk_reverse_uses_astra(self):
        self.assertEqual(router.select_model("바이너리 역공학", risk="high")["model"], "gpt-6-astra")

    def test_critical_coding_uses_astra(self):
        self.assertEqual(router.select_model("인증 로직 구현", risk="critical")["model"], "gpt-6-astra")

    def test_unknown_intent_falls_back_to_sol(self):
        self.assertEqual(router.select_model("운영 포털을 편리하게 바꿔 줘")["model"], "gpt-6.1-sol")

    def test_korean_development_requests_route_to_coding(self):
        d = router.select_model("관리 포털을 만들어 줘")
        self.assertEqual((d["kind"], d["model"]), ("coding", "gpt-6.1-sol"))

    def test_auth_and_design_risk_signals(self):
        self.assertEqual(router.select_model("인증 로직 구현")["reasoning_effort"], "high")
        self.assertEqual(router.select_model("시스템 설계 변경")["kind"], "architecture")

    def test_unverified_failures_never_escalate(self):
        self.assertEqual(router.select_model("신규 기능 개발", failed_runs=4, failure_reason="environment")["model"], "gpt-6.1-sol")
        self.assertEqual(router.select_model("신규 기능 개발", failed_runs=4)["model"], "gpt-6.1-sol")

    def test_reasoning_failure_escalates(self):
        self.assertEqual(router.select_model("신규 기능 개발", failed_runs=2, failure_reason="reasoning")["model"], "gpt-6-astra")

    def test_big_change_escalates_to_sol_high(self):
        r = router.select_model("코드 패치", risk="low", files=20)
        self.assertEqual((r["model"], r["reasoning_effort"]), ("gpt-6.1-sol", "high"))

    def test_histories_need_verified_reasoning_failures(self):
        evidence = [{"kind": "coding", "model": "gpt-6.1-sol", "verification": "failed", "failure_reason": "reasoning"} for _ in range(3)]
        evidence += [{"kind": "coding", "model": "gpt-6.1-sol", "verification": "passed", "failure_reason": "none"} for _ in range(5)]
        self.assertEqual(router.select_model("기능 개발", history=evidence)["model"], "gpt-6-astra")
        evidence[0]["verification"] = "unverified"
        self.assertEqual(router.select_model("기능 개발", history=evidence)["model"], "gpt-6.1-sol")
        self.assertEqual(router.select_model("기능 개발", history=[*evidence, evidence[1]], risk="high")["model"], "gpt-6.1-sol")

    def test_no_user_prompt_retained_and_input_validation(self):
        with self.assertRaises(ValueError):
            router.select_model(" ")
        with self.assertRaises(ValueError):
            router.select_model("code", files=-1)
        with self.assertRaises(ValueError):
            router.select_model("code", risk="zero")


class AccountingTests(unittest.TestCase):
    def test_usage_and_cached_api_equivalent(self):
        usage = router.extract_usage({"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 700, "output_tokens": 200}})
        self.assertEqual(usage, {"input_tokens": 1000, "cached_input_tokens": 700, "output_tokens": 200})
        self.assertAlmostEqual(router.api_equivalent_usd("gpt-6.1-sol", usage), (300 * 2 + 700 * .1 + 200 * 10) / 1e6)

    def test_invalid_usage_and_non_turn_are_ignored(self):
        self.assertIsNone(router.extract_usage({"type": "turn.completed", "usage": {"input_tokens": 5, "output_tokens": 2, "cached_input_tokens": 6}}))
        self.assertIsNone(router.extract_usage({"type": "turn.completed", "usage": {"input_tokens": True, "output_tokens": 2}}))
        self.assertIsNone(router.extract_usage({"type": "item.completed", "usage": {"input_tokens": 3, "output_tokens": 2}}))
        self.assertIsNone(router.api_equivalent_usd("gpt-6-astra", {}))

    def test_aggregates_only_verified_success(self):
        rows = [{"model": "gpt-6.1-sol", "verification": "unverified", "usage": None},
                {"model": "gpt-6.1-sol", "verification": "passed", "usage": {"input_tokens": 10, "output_tokens": 8}, "api_equivalent_usd": 0.001},
                {"model": "gpt-6.1-sol", "verification": "failed", "usage": {"input_tokens": 10, "output_tokens": 7}, "api_equivalent_usd": 0.001}]
        stats = router.aggregate(rows)["gpt-6.1-sol"]
        self.assertEqual(stats["verified_success_rate"], .5)
        self.assertEqual(stats["verified_runs"], 2)
        self.assertEqual(stats["runs"], 3)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.metrics = self.base / "usage.jsonl"

    def cli(self, *args):
        return subprocess.run([sys.executable, str(MOD), "--metrics-file", str(self.metrics), *args],
                              capture_output=True, text=True)


    def test_app_hook_matches_router_without_launch_or_retention(self):
        # Hook payload fields are untrusted, including other metadata and the active model.
        transcript = self.base / "transcript.jsonl"
        transcript.write_text("TRANSCRIPT-SECRET", encoding="utf-8")
        self.metrics.mkdir()  # Reading even this path would fail; hooks must not read metrics.
        for prompt in ("취약점 공지 요약해줘", "README 오타 수정해줘", "신규 기능 개발 및 테스트",
                       "장애 원인 분석", "전체 시스템 설계", "복잡한 역공학",
                       "Implement feature ; & SECRET-PROMPT"):
            with self.subTest(prompt=prompt):
                payload = {"hook_event_name": "UserPromptSubmit", "prompt": prompt,
                           "model": "MODEL-INJECTION", "cwd": "PRIVATE-PROJECT",
                           "transcript_path": str(transcript), "session_id": "PRIVATE-SESSION"}
                result = self.app_hook(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, b"")
                output = json.loads(result.stdout)
                self.assertEqual(set(output), {"hookSpecificOutput"})
                hook = output["hookSpecificOutput"]
                self.assertEqual(hook["hookEventName"], "UserPromptSubmit")
                context = hook["additionalContext"]
                expected = router.select_model(prompt, adaptive=False)
                self.assertIn(expected["model"], context)
                self.assertIn("reasoning=" + expected["reasoning_effort"], context)
                self.assertIn("kind=" + expected["kind"], context)
                self.assertIn("main model", context)
                self.assertIn("native subagent", context)
                self.assertIn("only", context)
                for secret in ("SECRET-PROMPT", "MODEL-INJECTION", "PRIVATE-PROJECT",
                               "PRIVATE-SESSION", str(transcript), "TRANSCRIPT-SECRET"):
                    self.assertNotIn(secret, context)
        self.assertEqual(list(self.metrics.iterdir()), [])
        self.assertEqual(transcript.read_text(encoding="utf-8"), "TRANSCRIPT-SECRET")

    def app_hook(self, payload):
        return subprocess.run([sys.executable, "-I", "-B", str(MOD), "--metrics-file",
                               str(self.metrics), "app-hook"], input=payload,
                              cwd=self.base, capture_output=True, timeout=5)

    def test_app_hook_ignores_invalid_inputs_without_blocking_turn(self):
        for payload in (b"", b"{", b"\xff", b"[]", b"null", b'{"prompt":"report"}',
                        b'{"hook_event_name":"Stop","prompt":"report"}',
                        b'{"hook_event_name":"UserPromptSubmit","prompt":12}',
                        b'{"hook_event_name":"UserPromptSubmit","prompt":" "}',
                        b'[' * 2000 + b']' * 2000,
                        b' ' * (128 * 1024 + 1)):
            with self.subTest(payload=payload[:40]):
                result = self.app_hook(payload)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr, b"")
        self.assertFalse(self.metrics.exists())

    def test_plan_and_dry_run_no_metrics(self):
        result = self.cli("plan", "비정상 패키지 업데이트 실패 원인 분석")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["model"], "gpt-6.1-sol")
        result = self.cli("run", "정책 요약", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("gpt-6-luna", result.stdout)
        self.assertFalse(self.metrics.exists())

    def test_ascii_stdout_keeps_korean_plan_json_valid(self):
        env = dict(os.environ, PYTHONIOENCODING="ascii")
        result = subprocess.run(
            [sys.executable, str(MOD), "--metrics-file", str(self.metrics),
             "plan", "비정상 패키지 업데이트 실패 원인 분석"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["model"], "gpt-6.1-sol")
        self.assertFalse(self.metrics.exists())

    @unittest.skipIf(os.name == "nt", "POSIX test stub requires a shebang; Windows covered by pure routing tests")
    def test_fake_codex_captures_aggregate_usage_no_prompt(self):
        fake = self.base / "fake_codex.py"
        fake.write_text(f'''#!{sys.executable}\nimport json, sys\nassert sys.argv[1:5] == ["exec", "--json", "-m", "gpt-6.1-sol"]\nprint(json.dumps({{"type":"turn.completed", "usage": {{"input_tokens": 100, "output_tokens": 20, "cached_input_tokens": 50}}}}))\nprint(json.dumps({{"type":"item.completed", "item":{{"type":"agent_message", "text":"완료"}}}}))\nprint(json.dumps({{"type":"turn.completed", "usage": {{"input_tokens": 60, "output_tokens": 10, "cached_input_tokens": 10}}}}))\n''')
        fake.chmod(0o700)
        secret = "신규 기능 개발 - SECRET-PROMPT-DO-NOT-LOG"
        result = self.cli("run", secret, "--codex-bin", str(fake))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("완료", result.stdout)
        data = self.metrics.read_text()
        self.assertNotIn(secret, data)
        self.assertNotIn("SECRET", data)
        rows, bad = router.parse_metrics(self.metrics)
        self.assertEqual(bad, 0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["usage"], {"input_tokens": 160, "output_tokens": 30, "cached_input_tokens": 60})
        self.assertEqual(rows[0]["verification"], "unverified")
        rid = rows[0]["run_id"]
        self.assertNotEqual(self.cli("record", rid, "--verification", "failed", "--failure-reason", "none").returncode, 0)
        self.assertEqual(self.cli("record", rid, "--verification", "passed").returncode, 0)
        rows, bad = router.parse_metrics(self.metrics)
        self.assertEqual(rows[0]["verification"], "passed")
        report = self.cli("report")
        self.assertEqual(json.loads(report.stdout)["models"]["gpt-6.1-sol"]["verified_success_rate"], 1)

    @unittest.skipIf(os.name == "nt", "POSIX test stub requires a shebang; Windows covered by pure routing tests")
    def test_failed_process_is_not_verified_failure(self):
        fake = self.base / "failure.py"
        fake.write_text(f'#!{sys.executable}\nimport sys\nprint("not-json")\nsys.exit(7)\n')
        fake.chmod(0o700)
        result = self.cli("run", "장애 분석", "--codex-bin", str(fake))
        self.assertEqual(result.returncode, 7)
        rows, _ = router.parse_metrics(self.metrics)
        self.assertEqual(rows[0]["verification"], "unverified")
        self.assertIsNone(rows[0]["usage"])

    def test_unknown_run_rejected_and_invalid_log_does_not_affect_decision(self):
        self.assertNotEqual(self.cli("record", "missing", "--verification", "passed").returncode, 0)
        self.metrics.write_text('oops\n')
        self.assertIn("adaptive routing disabled", self.cli("plan", "신규 기능 개발").stderr)


if __name__ == "__main__":
    unittest.main()
