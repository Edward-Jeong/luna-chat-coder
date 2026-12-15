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
