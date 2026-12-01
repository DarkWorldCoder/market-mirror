"""Variant triage: ranking by the shrunk simulated rate, grouping against the leader, the control, the real-test
sample size (known answer) for half the simulated lift, test length, and the CLI end to end."""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
sys.path.insert(0, CLI_DIR)
import triage  # noqa: E402

RUN = os.path.join(HERE, "fixtures", "triage_run")


class SampleSize(unittest.TestCase):
    def test_known_answer(self):
        # baseline 10%, absolute effect 2 points, alpha 0.05 two-sided, power 0.8: about 3,841 per arm
        self.assertEqual(triage.sample_size(0.10, 0.12), 3841)

    def test_symmetric_and_invalid(self):
        self.assertEqual(triage.sample_size(0.12, 0.10), 3841)
        self.assertIsNone(triage.sample_size(0.1, 0.1))
        self.assertIsNone(triage.sample_size(0.0, 0.1))
        self.assertGreater(triage.sample_size(0.03, 0.033), triage.sample_size(0.03, 0.036))


class SplitTriage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = triage.load(RUN)
        cls.t = triage.triage(cls.data, top=2, baseline=0.03, daily=2000)

    def test_auto_picks_the_split_test(self):
        self.assertEqual(self.data["source"], "split")
        self.assertEqual(self.data["available"], ["split", "feed"])
        self.assertTrue(self.t["simulated"])
        self.assertIn("simulated", self.t["label"])

    def test_ranked_by_shrunk_rate(self):
        ids = [v["id"] for v in self.t["variants"]]
        self.assertEqual(ids, ["#2", "#3", "#4", "#1", "#5", "#6"])
        base = (22 + 30 + 29 + 26 + 8 + 6) / 6
        v2 = self.t["variants"][0]
        self.assertAlmostEqual(v2["shrunk"], round(base + 0.55 * (30 - base), 2))
        self.assertLess(v2["interval"][0], v2["shrunk"])
        self.assertGreater(v2["interval"][1], v2["shrunk"])

    def test_grouping_against_the_leader(self):
        self.assertEqual(self.t["leader"], "#2")
        self.assertEqual(self.t["drop"], ["#5", "#6"])
        self.assertEqual(set(self.t["cannot_separate"]), {"#3", "#4", "#1"})
        leader_lo = self.t["variants"][0]["interval"][0]
        for v in self.t["variants"]:
            if v["group"] == "drop":
                self.assertLess(v["interval"][1], leader_lo)

    def test_top_k_plus_control(self):
        self.assertEqual(self.t["control"]["id"], "#1")
        self.assertEqual(self.t["test_for_real"], ["#1", "#2", "#3"])
        self.assertEqual(len(triage.triage(self.data, top=3)["test_for_real"]), 4)

    def test_plan_uses_half_the_simulated_lift(self):
        p = self.t["plan"]
        c2 = next(c for c in p["per_candidate"] if c["id"] == "#2")
        self.assertAlmostEqual(c2["simulated_relative_lift"], (30 - 22) / 22, places=3)
        self.assertAlmostEqual(c2["planning_relative_lift"], (30 - 22) / 22 / 2, places=3)
        self.assertAlmostEqual(c2["p2"], 0.03 * (1 + (30 - 22) / 22 / 2), places=4)
        self.assertEqual(c2["n_per_arm"], triage.sample_size(0.03, 0.03 * (1 + 4 / 22)))
        self.assertEqual(p["n_per_arm"], max(c["n_per_arm"] for c in p["per_candidate"]))
        self.assertEqual(p["total"], 3 * p["n_per_arm"])
        self.assertEqual(p["days"], math.ceil(p["total"] / 2000))
        self.assertFalse(p["baseline_is_simulated"])

    def test_simulated_baseline_is_flagged(self):
        t = triage.triage(self.data)
        self.assertTrue(t["plan"]["baseline_is_simulated"])
        self.assertAlmostEqual(t["plan"]["baseline"], 0.22)
        self.assertIsNone(t["plan"]["days"])
        self.assertTrue(any("No --baseline" in w for w in t["warnings"]))

    def test_percent_baseline_and_no_lift(self):
        self.assertEqual(triage.triage(self.data, baseline=3)["plan"]["baseline"], 0.03)
        t = triage.triage(self.data, control="#2", baseline=0.03)
        self.assertTrue(all(c["n_per_arm"] is None for c in t["plan"]["per_candidate"]))
        self.assertIn("no simulated lift", t["plan"]["per_candidate"][0]["reason"])
        with self.assertRaises(ValueError):
            triage.triage(self.data, control="#9")

    def test_markdown(self):
        md = triage.markdown(self.t, "triage_run")
        for head in ("## Test these for real", "## Drop these", "## Can't separate in simulation",
                     "## How long the real test takes"):
            self.assertIn(head, md)
        self.assertIn("(simulated ranking)", md)
        self.assertIn("about 33 days at 2,000 a day", md)
        self.assertIn("(p2 - p1)^2", md)
        self.assertNotIn("—", md)


class FeedTriage(unittest.TestCase):
    def test_feed_source_with_control(self):
        t = triage.triage(triage.load(RUN, "feed"), control="control_ad", baseline=0.012, daily=50000)
        self.assertEqual(t["source"], "feed")
        self.assertEqual(t["leader"], "hero")
        self.assertEqual(t["test_for_real"], ["control_ad", "hero", "ugc"])
        self.assertEqual(t["control"]["basis"], "--control")
        self.assertIn("CTR", t["metric"])

    def test_missing_sources(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        with self.assertRaises(ValueError):
            triage.load(d)
        with self.assertRaises(ValueError):
            triage.load(RUN, "experiment")


class CLI(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), *args],
                              capture_output=True, text=True, timeout=120)

    def test_triage_end_to_end(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        run = os.path.join(d, "run")
        shutil.copytree(RUN, run)
        p = self.run_cli("triage", "--run-dir", run, "--top", "2", "--baseline", "0.03", "--daily", "2000")
        self.assertEqual(p.returncode, 0, p.stderr)
        res = json.loads(p.stdout)
        self.assertEqual(res["test_for_real"], ["#1", "#2", "#3"])
        self.assertEqual(res["drop"], ["#5", "#6"])
        self.assertEqual(res["days"], 33)
        self.assertTrue(os.path.isfile(os.path.join(run, "triage.json")))
        self.assertTrue(os.path.isfile(os.path.join(run, "triage.md")))

    def test_bad_run_dir_fails_cleanly(self):
        p = self.run_cli("triage", "--run-dir", os.path.join(RUN, "nope"))
        self.assertEqual(p.returncode, 1)
        self.assertFalse(json.loads(p.stdout.strip().splitlines()[-1])["success"])



class ReviewRoundTwo(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def data(self, *rates, n=200):
        return {"source": "split", "metric": "would convert (%)", "shrink": 0.55,
                "variants": [{"id": f"v{i}", "label": f"v{i}", "rate": r, "n": n, "order": i} for i, r in enumerate(rates)]}

    def test_warning_reports_the_alpha_used(self):
        t = triage.triage(self.data(20.0, 30.0), baseline=0.03, alpha=0.01)
        self.assertIn("alpha 0.01 each", " ".join(t["warnings"]))
        self.assertNotIn("alpha 0.05", " ".join(t["warnings"]))

    def test_limits_are_labelled_as_shrunk(self):
        md = triage.markdown(triage.triage(self.data(20.0, 30.0), baseline=0.03))
        self.assertIn("95% Wilson limits shrunk the same way", md)
        self.assertIn("95% Wilson limits, shrunk", md)

    def test_bad_baseline_and_daily_are_refused(self):
        for kw in ({"baseline": 0}, {"baseline": 100}, {"baseline": float("nan")}, {"daily": -5},
                   {"daily": 0}, {"daily": float("inf")}):
            with self.assertRaises(ValueError, msg=kw):
                triage.triage(self.data(20.0, 30.0), **kw)

    def test_unsized_candidate_has_a_reason(self):
        t = triage.triage(self.data(20.0, 30.0), baseline=0.999)      # p2 is capped at 0.999 = p1
        c = t["plan"]["per_candidate"][0]
        self.assertIsNone(c["n_per_arm"])
        self.assertIn("can't size it", c["reason"])
        self.assertIn("can't size it", triage.markdown(t))

    def test_ranking_uses_unrounded_values(self):
        t = triage.triage(self.data(10.000, 10.004))
        self.assertEqual(t["variants"][0]["shrunk"], t["variants"][1]["shrunk"])   # equal once rounded
        self.assertEqual(t["leader"], "v1")                                          # but v1 is ahead unrounded

    def test_a_broken_file_does_not_block_another_source(self):
        with open(os.path.join(self.d, "summary.json"), "w", encoding="utf-8") as f:
            json.dump({"marketing": ["not", "an", "object"]}, f)
        shutil.copy(os.path.join(RUN, "feed_test.json"), os.path.join(self.d, "feed_test.json"))
        data = triage.load(self.d)
        self.assertEqual(data["source"], "feed")
        self.assertIn("split", data["read_errors"])
        with self.assertRaises(ValueError) as e:
            triage.load(self.d, "split")
        self.assertIn("summary.json could not be read", str(e.exception))

    def test_md_output_is_refused(self):
        t = triage.triage(self.data(20.0, 30.0), baseline=0.03)
        with self.assertRaises(ValueError):
            triage.write(t, self.d, os.path.join(self.d, "triage.md"))
        self.assertFalse(os.path.exists(os.path.join(self.d, "triage.md")))

if __name__ == "__main__":
    unittest.main()
