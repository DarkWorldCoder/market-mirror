"""Keep the benchmark sample selection stable at its filtering boundaries."""
import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench import load_upworthy


class UpworthyBoundaryTests(unittest.TestCase):
    def load_rows(self, rows, **kwargs):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "packages.csv"
            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["clickability_test_id", "headline", "impressions", "clicks"])
                writer.writerows(rows)
            return load_upworthy(str(path), **kwargs)

    def test_impression_floor_keeps_exact_minimum_and_drops_smaller_arm(self):
        result = self.load_rows([("t", "winner", 1000, 200), ("t", "runner-up", 1000, 50),
                                 ("t", "too small", 999, 900)])
        self.assertEqual(len(result), 1)
        self.assertEqual([arm["headline"] for arm in result[0]["arms"]], ["winner", "runner-up"])

    def test_arm_limit_applies_after_headline_pooling(self):
        rows = [("t", "winner", 1000, 200)] + [("t", f"runner {i}", 1000, 50) for i in range(1, 5)]
        self.assertEqual(self.load_rows(rows, max_arms=4), [])
        result = self.load_rows(rows, max_arms=5)
        self.assertEqual(len(result[0]["arms"]), 5)

    def test_z_cutoff_rejects_just_below_and_keeps_just_above(self):
        # At n=1000 per arm, 100 vs 68 clicks gives z≈2.57957;
        # 100 vs 67 gives z≈2.66741. The default cutoff is 2.58.
        below = [("below", "A", 1000, 100), ("below", "B", 1000, 68)]
        above = [("above", "A", 1000, 100), ("above", "B", 1000, 67)]
        self.assertEqual(self.load_rows(below), [])
        self.assertEqual([row["id"] for row in self.load_rows(above)], ["above"])
        self.assertEqual([row["id"] for row in self.load_rows(below, z_min=2.57)], ["below"])

    def test_blank_test_id_is_ignored(self):
        rows = [("", "A", 1000, 200), (" ", "B", 1000, 50),
                ("valid", "A", 1000, 200), ("valid", "B", 1000, 50)]
        self.assertEqual([row["id"] for row in self.load_rows(rows)], ["valid"])
