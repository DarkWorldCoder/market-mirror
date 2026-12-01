"""Track-record scorecard: mixed sources (ledger, backtest, calibration, A/B scores), the positivity-lean sign,
"too few to judge", missing and broken files, the largest misses, the CLI end to end and the dashboard block."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
sys.path.insert(0, CLI_DIR)
import scorecard  # noqa: E402

RUNS = os.path.join(HERE, "fixtures", "scorecard_runs")
SAMPLE_RUN = os.path.join(HERE, "fixtures", "sample_run")


class MixedSources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sc = scorecard.build(RUNS)

    def test_every_source_is_read(self):
        self.assertEqual(self.sc["sources"], {"ledger_scores": 4, "backtests": 1, "calibrations": 2, "abtests": 3})
        self.assertEqual(self.sc["n_comparisons"], 22)
        self.assertEqual(self.sc["pending_forecasts"], 1)
        self.assertEqual(self.sc["preregistered"], 14)
        by_source = {c["source"].split(" (")[0] for c in self.sc["comparisons"]}
        self.assertEqual(by_source, {"forecast ledger", "backtest.json", "calibration.json", "A/B test score"})

    def test_type_summaries_carry_n(self):
        t = self.sc["types"]
        self.assertTrue(t["survey_rate"]["judged"])
        self.assertEqual(t["survey_rate"]["n"], 6)
        self.assertEqual(t["survey_rate"]["misses"]["k"], 3)           # pricing_c +13, launch_a +7 twice
        self.assertEqual(t["survey_rate"]["median_abs_error_points"], 5.0)
        w = t["split_winner"]["winner_hit"]
        self.assertEqual((w["k"], w["n"]), (3, 6))
        self.assertLess(w["lo"], 50)
        self.assertGreater(w["hi"], 50)
        self.assertIn("6 comparisons", t["split_winner"]["reading"])

    def test_too_few_to_judge(self):
        for kind in ("price", "ctr_ranking", "decision"):
            t = self.sc["types"][kind]
            self.assertFalse(t["judged"])
            self.assertTrue(t["reading"].startswith("too few to judge"), t["reading"])
            self.assertIsNone(t["winner_hit"])
            self.assertIsNone(t["misses"])
        self.assertFalse(self.sc["bias"]["too_alike"]["judged"])
        self.assertEqual(self.sc["bias"]["too_alike"]["too_alike"], 1)
        md = scorecard.markdown(self.sc)
        self.assertIn("Too few to judge: Price test", md)

    def test_positivity_lean_is_positive_and_flagged(self):
        lean = self.sc["bias"]["positivity_lean"]
        self.assertTrue(lean["judged"])
        self.assertGreater(lean["mean"], 0)
        self.assertGreater(lean["ci95"][0], 0)
        self.assertTrue(lean["flag"])
        self.assertIn("more positive", lean["reading"])

    def test_subgroup_gap_ratio(self):
        gap = self.sc["bias"]["subgroup_gap"]
        self.assertTrue(gap["judged"])
        self.assertGreater(gap["median_ratio"], 1)
        self.assertIn("exaggerates", gap["reading"])

    def test_misses_kept_and_largest_listed(self):
        misses = [c for c in self.sc["comparisons"] if c.get("miss")]
        self.assertEqual(len(misses), self.sc["misses"]["k"])
        top = self.sc["largest_misses"]
        self.assertLessEqual(len(top), 10)
        self.assertEqual(len(top), len(misses))                          # 9 misses, all listed
        self.assertEqual((top[0]["run"], top[0]["type"], top[0]["error_points"]), ("pricing_c", "survey_rate", 13.0))
        self.assertTrue(all(m["run"] for m in top))

    def test_bad_files_are_skipped_with_a_note(self):
        notes = "\n".join(self.sc["notes"])
        self.assertIn("not JSON", notes)
        self.assertIn("kind 'mystery'", notes)
        self.assertIn("broken_g", notes)
        self.assertIn("launch_b/backtest.json: fewer than 2", notes)
        self.assertIn("unknown shape", notes)

    def test_markdown_leads_with_the_record(self):
        md = scorecard.markdown(self.sc)
        self.assertLess(md.index("## What the record shows"), md.index("## What it can't show yet"))
        self.assertLess(md.index("## What it can't show yet"), md.index("## By test type"))
        self.assertIn("were not locked before the real result", md)
        self.assertNotIn("—", md)
        self.assertNotIn("accuracy", md.replace("never as general accuracy", ""))


class Signs(unittest.TestCase):
    def comp(self, sim, real):
        return scorecard._comparison("survey_rate", "r", "test", False, "rate", simulated=sim, real=real)

    def test_negative_lean_when_panel_is_lower(self):
        lean = scorecard.positivity_lean([self.comp(10 + i, 20 + i) for i in range(6)])
        self.assertEqual(lean["mean"], -10.0)
        self.assertTrue(lean["flag"])
        self.assertIn("less positive", lean["reading"])

    def test_mixed_errors_are_not_flagged(self):
        lean = scorecard.positivity_lean([self.comp(20 + d, 20) for d in (-3, 3, -2, 2, -1, 1)])
        self.assertFalse(lean["flag"])
        self.assertIn("no clear lean", lean["reading"])

    def test_four_comparisons_are_too_few(self):
        lean = scorecard.positivity_lean([self.comp(30, 20)] * 4)
        self.assertFalse(lean["judged"])
        self.assertIsNone(lean["mean"])


class Missing(unittest.TestCase):
    def test_empty_and_absent_folders(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for runs in (d, os.path.join(d, "nope")):
            sc = scorecard.build(runs)
            self.assertEqual(sc["n_comparisons"], 0)
            self.assertIsNone(sc["misses"])
            self.assertTrue(any("no forecast ledger" in n for n in sc["notes"]))
            self.assertIn("Nothing yet", sc["shows"][0])
            self.assertIn("No misses recorded yet.", scorecard.markdown(sc))


class RealAbtestScoreRows(unittest.TestCase):
    """Rows in the exact shape abtest.score_simulation appends (kind abtest_score, winner as an object)."""

    def _row(self, match, lock=None):
        return {"kind": "abtest_score", "version": 1, "run": "fitloop", "scored_at": "2026-12-01T00:00:00+00:00",
                "source": "", "lock_sha256": lock,
                "actual": {"evidence": "real", "control": "A", "arms": [{"variant": "A", "n": 1000, "rate": 0.2},
                                                                        {"variant": "B", "n": 1000, "rate": 0.24}],
                           "decision": "ship"},
                "result": {"winner": {"simulated": "B", "simulated_as_real_name": "B", "real": "B" if match else "A",
                                      "match": match, "real_winner_significant": True},
                           "checks": [{"check": "winner", "hit": match}], "hits": int(match), "total": 1,
                           "matched_by": "name"},
                "id": "abc", "sha256": "f" * 64}

    def test_ledger_rows_are_read(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "forecast_ledger.jsonl"), "w") as f:
            f.write(json.dumps(self._row(True)) + "\n" + json.dumps(self._row(False, lock="a" * 64)) + "\n")
        sc = scorecard.build(d)
        self.assertEqual(sc["n_comparisons"], 2)
        self.assertFalse(any("unknown shape" in n for n in sc["notes"]))

    def test_ledger_hash_is_not_a_lock(self):
        out, _ = scorecard.from_abtest(self._row(True), "", [], "x")
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0]["winner_hit"] if "winner_hit" in out[0] else True)
        self.assertNotIn("locked before", out[0].get("source", ""))
        locked, _ = scorecard.from_abtest(self._row(False, lock="a" * 64), "", [], "x")
        self.assertIn("locked before", locked[0].get("source", ""))


class CLI(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), *args],
                              capture_output=True, text=True, timeout=120)

    def test_scorecard_end_to_end(self):
        out = os.path.join(self.d, "scorecard.json")
        p = self.run_cli("scorecard", "--runs", RUNS, "--out", out)
        self.assertEqual(p.returncode, 0, p.stderr)
        res = json.loads(p.stdout)
        self.assertEqual(res["comparisons"], 22)
        self.assertEqual(res["types"]["price"], "too few to judge (1 comparison; 5 needed)")
        self.assertTrue(os.path.isfile(out))
        with open(os.path.join(self.d, "scorecard.md"), encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("# Track record: simulated vs real"))
        self.assertFalse(os.path.exists(os.path.join(RUNS, "scorecard.json")))

    def test_dashboard_track_record_block(self):
        run = os.path.join(self.d, "run")
        shutil.copytree(SAMPLE_RUN, run)
        scorecard.write(scorecard.build(RUNS), os.path.join(run, "scorecard.json"))
        p = self.run_cli("export", "--run-dir", run, "--out", os.path.join(run, "dashboard.html"))
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(os.path.join(run, "dashboard.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn("Track record</h2>", page)
        self.assertIn("too few to judge", page)


if __name__ == "__main__":
    unittest.main()
