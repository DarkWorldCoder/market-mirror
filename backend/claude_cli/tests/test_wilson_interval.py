"""The dashboard, comparisons and experiments report the same interval in different units."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import compare  # noqa: E402
import experiments  # noqa: E402
import marketing  # noqa: E402
import settle  # noqa: E402
from wilson_interval import wilson_interval  # noqa: E402


class WilsonIntervalTest(unittest.TestCase):
    def test_reported_bounds(self):
        for k, n, low, high in [(0, 10, 0.0, 27.8), (10, 10, 72.2, 100.0), (1, 3, 6.1, 79.2)]:
            with self.subTest(k=k, n=n):
                pct = 100 * k / n
                self.assertEqual(marketing._wilson_pct(pct, n), (low, high))
                self.assertEqual(compare._wilson(pct, n), {"pct": round(pct, 1), "lo": low, "hi": high, "n": n})
                self.assertEqual([round(100 * bound, 1) for bound in experiments._wilson(k, n)], [low, high])

    def test_unrounded_and_stopping_intervals(self):
        interval = wilson_interval(0.5, 2)
        self.assertAlmostEqual(interval.center, 0.5)
        self.assertAlmostEqual(interval.low, 0.0945286548)
        self.assertAlmostEqual(interval.high, 0.9054713452)
        self.assertAlmostEqual(settle.half_width(1, 2), 43.5194139889)
        self.assertAlmostEqual(settle.half_width(1, 2, z=1.96), 100 * interval.half_width)

    def test_empty_samples(self):
        self.assertEqual(marketing._wilson_pct(0, 0), (None, None))
        self.assertEqual(compare._wilson(None, 0), {"pct": None, "lo": None, "hi": None, "n": 0})
        self.assertIsNone(experiments._wilson(0, 0))
        self.assertEqual(settle.half_width(0, 0), 100.0)

    def test_stop_at_the_exact_margin(self):
        answers = [{"cell": "all", "yes": i < 55, "no": i >= 55} for i in range(275)]
        self.assertTrue(settle.cell_status(answers, margin=6, min_n=60)["all"]["settled"])
        self.assertFalse(settle.cell_status(answers, margin=5.99, min_n=60)["all"]["settled"])
