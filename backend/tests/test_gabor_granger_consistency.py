"""Tests for price ordering and inconsistent Gabor-Granger responses."""
import unittest

from app.services import choice_methods as cm


class GaborGrangerConsistencyTests(unittest.TestCase):
    def test_price_formats(self):
        for value, expected in [("$9.99", 9.99), ("9,99", 9.99), ("$1,234.50", 1234.5),
                                ("1,000", 1000.0), ("free", None)]:
            with self.subTest(value=value):
                self.assertEqual(cm._price_num(value), expected)

    def test_monotone_and_nonmonotone_answers(self):
        prices = ["$5", "$9.99", "$20"]
        self.assertFalse(cm._non_monotone(prices, [True, True, False]))
        self.assertTrue(cm._non_monotone(prices, [True, False, True]))
        self.assertFalse(cm._non_monotone(prices, [False, False, False]))
        self.assertFalse(cm._non_monotone(prices, [None, None, None]))
        self.assertTrue(cm._non_monotone(prices, [False, None, True]))
        self.assertFalse(cm._non_monotone(prices, [True, None, False]))

    def test_decimal_comma_does_not_reverse_price_order(self):
        self.assertFalse(cm._non_monotone(["$20", "9,99"], [False, True]))
        self.assertTrue(cm._non_monotone(["$20", "9,99"], [True, False]))

    def test_curve_counts_inconsistent_people_and_excludes_missing_answers(self):
        result = cm.gg_curve(["$5", "9,99", "$20"],
                             [[True, True, False], [False, None, True], [True, None, False]])
        self.assertEqual(result["inconsistent_people"], 1)
        self.assertEqual([row["n"] for row in result["curve"]], [3, 1, 3])
        self.assertEqual(result["curve"][1]["revenue_index"], 9.99)
        self.assertEqual(result["revenue_max_price"], "9,99")
