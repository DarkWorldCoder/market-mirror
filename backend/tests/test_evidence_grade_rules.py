"""Boundary tests for the stdlib-only evidence scoring rules."""
import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "evidence_rules", Path(__file__).resolve().parents[1] / "app/services/evidence.py"
)
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


class EvidenceRulesTest(unittest.TestCase):
    def check(self, bundle, points, reason=None, flags=None):
        result = evidence.grade(bundle, flags)
        self.assertEqual(result["points"], points)
        if reason:
            self.assertTrue(any(reason in item for item in result["reasons"]), result)
        return result

    def test_answer_count_boundaries(self):
        for n, points in [(0, 0), (1, 0), (49, 0), (50, 1), (199, 1), (200, 2)]:
            with self.subTest(n=n):
                self.check({"survey": {"responses": [{"answer": "yes"}] * n + [{"answer": ""}]}}, points,
                           "simulated people answered" if n else None)
        self.check({"feed_test": {"sessions": [{"agent_id": i} for i in range(50)] * 2}}, 1,
                   "50 simulated people")

    def test_seed_agreement_boundaries(self):
        for n, agreement, points in [(1, 100, 0), (2, 59, 0), (2, 60, 1),
                                     (2, 100, 1), (3, 79, 1), (3, 80, 2), (3, None, 0)]:
            with self.subTest(n=n, agreement=agreement):
                self.check({"feed_test": {"multi_seed": {"n": n, "winner_agreement": agreement}}},
                           points, "same winner" if points else "one seed")

    def test_ssr_and_retest_boundaries(self):
        self.check({"survey": {"ssr": {"used": True}}}, 1, "SSR")
        self.check({"survey": {"ssr": {"used": False}}}, 0)
        for agreement, points in [(0, -1), (49, -1), (50, 0), (69, 0), (70, 1), (100, 1)]:
            with self.subTest(agreement=agreement):
                self.check({"survey": {"retest": {"agreement_pct": agreement}}}, points,
                           "retest" if points else None)

    def test_real_check_and_spread(self):
        for cal in [{"overlap": {"n": 1}}, {"ppi": {"estimate": 2}}, {"n_real": 1}]:
            with self.subTest(cal=cal):
                self.check({"calibration": cal}, 2, "real answers")
        for verdict in ("too alike", "too spread out", "similar"):
            self.check({"calibration": {"n_real": 1, "spread": {"verdict": verdict}}},
                       2 if verdict == "similar" else 1, "real answers")
        self.check({"calibration": {"spread": {"verdict": "too alike"}}}, 0)

    def test_only_providers_with_calls_count(self):
        feed = {"usage_by_provider": {"one": {"calls": 1}, "two": {"calls": 0}, "three": None}}
        self.check({"feed_test": feed}, 0)
        feed["usage_by_provider"]["two"]["calls"] = 1
        self.check({"feed_test": feed}, 1, "2 model providers")

    def test_flags_penalty_is_capped(self):
        for flags, points in [({}, 0), ({"uniform": True}, -1), ({"caricature": True}, -1),
                              ({"positive_skew": True}, -1),
                              ({"uniform": True, "caricature": True, "positive_skew": True}, -2)]:
            self.check({}, points, "feelings flagged" if points else None, flags)

    def test_grade_thresholds_and_caps(self):
        bundle = {"survey": {"responses": [{"answer": "yes"}] * 200, "ssr": {"used": True},
                             "retest": {"agreement_pct": 70}},
                  "feed_test": {"multi_seed": {"n": 3, "winner_agreement": 80},
                                "usage_by_provider": {"a": {"calls": 1}, "b": {"calls": 1}}}}
        self.assertEqual(self.check(bundle, 7, "capped at B")["grade"], "B")
        bundle["profiles"] = [{"country": "Ghana"}, {"country": "UK"}]
        self.assertEqual(self.check(bundle, 7, "one grade lower")["grade"], "C")
        bundle["calibration"] = {"n_real": 10}
        self.assertEqual(self.check(bundle, 9)["grade"], "A")
        self.assertEqual(self.check({"profiles": [{"country": "Ghana"}]}, 0)["grade"], "D")
        for n, expected in [(49, "D"), (50, "C"), (200, "C")]:
            self.assertEqual(evidence.grade({"survey": {"responses": [{"answer": "yes"}] * n},
                                              "calibration": {"n_real": 1}})["grade"], expected)
