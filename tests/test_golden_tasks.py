import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]

class GoldenTaskContractTests(unittest.TestCase):
    def test_cases_are_unique_and_have_fixed_checks(self):
        spec = json.loads((ROOT / "benchmarks/golden-tasks.json").read_text(encoding="utf-8"))
        self.assertRegex(spec["baseline_commit"], r"^[0-9a-f]{40}$")
        cases = spec["cases"]
        self.assertEqual(len(cases), 6)
        self.assertEqual(len({c["id"] for c in cases}), len(cases))
        for case in cases:
            self.assertTrue(case["prompt"].strip())
            self.assertGreaterEqual(len(case["checks"]), 3)
            self.assertEqual(len(set(case["checks"])), len(case["checks"]))

    def test_adaptive_response_suite_and_router_pointer(self):
        suite = json.loads((ROOT / "benchmarks/adaptive-response.json").read_text(encoding="utf-8"))
        self.assertRegex(suite["baseline_commit"], r"^[0-9a-f]{40}$")
        cases = suite["cases"]
        self.assertEqual(len(cases), 7)
        self.assertEqual({c["id"] for c in cases},
                         {"capacity", "compare", "explain", "flow", "ideas", "rewrite", "literal"})
        for case in cases:
            self.assertTrue(case["prompt"].strip())
            self.assertGreaterEqual(len(set(case["checks"])), 3)
        router = ROOT / "integrations/codex/agents/luna-router.toml"
        instructions = router.read_text(encoding="utf-8")
        try:
            import tomllib
        except ImportError:
            pass  # Python < 3.11 still checks the pointer.
        else:
            instructions = tomllib.loads(instructions)["developer_instructions"]
        core = (ROOT / "docs/CORE_ENGINEERING_PROTOCOL_V2.md").read_text(encoding="utf-8")
        heading = "Adaptive response guidance"
        self.assertIn(heading, instructions)
        self.assertIn("### " + heading, core)
