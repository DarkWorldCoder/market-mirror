"""Regression coverage for the scores shared by people cards and leads.csv."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from report_view import person_lead_score


class LeadScoreTests(unittest.TestCase):
    def test_empty_answers_have_no_score(self):
        for answer in ({}, None, []):
            with self.subTest(answer=answer):
                self.assertIsNone(person_lead_score(answer))

    def test_ssr_purchase_mean_overrides_stated_intent(self):
        answer = {"ssr": {"purchase": {"mean": 3}}, "would_convert": "no",
                  "trust": 8, "would_click": "yes"}
        self.assertEqual(person_lead_score(answer), 65)
        self.assertEqual(person_lead_score({**answer, "ssr": {"purchase": {"mean": "5"}}}), 95)

    def test_stated_intent_fallback(self):
        for value, expected in [("yes", 70), ("maybe", 40), ("no", 10), ("unknown", 25)]:
            with self.subTest(value=value):
                self.assertEqual(person_lead_score({"would_convert": value}), expected)
        self.assertEqual(person_lead_score({"ssr": {"purchase": {"mean": "unknown"}},
                                           "would_convert": "maybe"}), 40)

    def test_trust_and_click_contributions(self):
        self.assertEqual(person_lead_score({"would_convert": "no", "trust": "8", "would_click": "maybe"}), 27)
        self.assertEqual(person_lead_score({"would_convert": "no", "trust": "high"}), 10)
        self.assertEqual(person_lead_score({"would_convert": "no", "trust": 0}), 0)

    def test_out_of_range_components_are_clamped(self):
        cases = [({"ssr": {"purchase": {"mean": 9}}, "trust": 15, "would_click": "yes"}, 100),
                 ({"ssr": {"purchase": {"mean": -4}}, "trust": -10}, 0),
                 ({"ssr": {"purchase": {"mean": 5}}, "trust": 10, "would_click": "yes"}, 100)]
        for answer, expected in cases:
            with self.subTest(answer=answer):
                score = person_lead_score(answer)
                self.assertEqual(score, expected)
                self.assertGreaterEqual(score, 0)
                self.assertLessEqual(score, 100)
