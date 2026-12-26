"""Pre-registered forecasts: lock once, hash check, scoring hits and misses, the published table, the CLI."""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import forecast_ledger as fl  # noqa: E402
import mirofish  # noqa: E402

BUNDLE = {
    "summary": {"simulation_id": "sim_x", "decision": {"decision": "iterate"},
                "marketing": {"overall": {"expected_convert_yes": 18.0, "convert_yes": 10.0},
                              "by_segment": [{"key": "Nurses", "expected_convert_yes": 25.0},
                                             {"key": "Students", "expected_convert_yes": 12.0},
                                             {"key": "Retirees", "expected_convert_yes": 15.0}],
                              "messages_ranked": [{"key": "#1", "convert_yes": 20.0}, {"key": "#2", "convert_yes": 30.0}]}},
    "feed_test": {"summary": {"ranked": ["ad_b", "ad_a"], "per_creative": {"ad_a": {"expected_ctr": 1.1}, "ad_b": {"expected_ctr": 2.2}}}},
    "run_manifest": {"provenance": {"engine": {"commit": "abc"}}},
}


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run = os.path.join(self.tmp.name, "run1")
        os.makedirs(self.run)
        self.ledger = os.path.join(self.tmp.name, "ledger.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def test_verify_flags_an_edited_lock_and_exits_nonzero(self):
        fl.lock(BUNDLE, self.run, self.ledger)
        res = fl.verify_locks(self.ledger)
        self.assertTrue(res["ok"])
        self.assertEqual([r["status"] for r in res["entries"]], ["ok"])
        path = os.path.join(self.run, "forecast_lock.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        data["prediction"]["rate"] = 99.0
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        res = fl.verify_locks(self.ledger)
        self.assertFalse(res["ok"])
        self.assertEqual([r["status"] for r in res["entries"]], ["changed"])
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            code = mirofish.main(["forecast", "verify", "--ledger", self.ledger])
        self.assertEqual(code, 1)

    def test_predictions_cover_what_the_run_measured(self):
        p = fl.predictions(BUNDLE)
        self.assertEqual(p["rate"], 18.0)
        self.assertEqual(p["segment_order"], ["Nurses", "Retirees", "Students"])
        self.assertEqual(p["message_order"], ["#2", "#1"])
        self.assertEqual(p["creative_order"], ["ad_b", "ad_a"])
        self.assertEqual(p["decision"], "iterate")
        self.assertEqual(fl.predictions({}), {})

    def test_shrunk_segment_rates_and_grade_are_locked_and_scored(self):
        shrunk = copy.deepcopy(BUNDLE)
        shrunk["summary"]["marketing"]["by_segment"] = [
            {"key": "Nurses", "expected_convert_yes": 25.0, "convert_yes": 25.0, "convert_yes_shrunk": 21.0},
            {"key": "Students", "expected_convert_yes": 12.0, "convert_yes": 12.0, "convert_yes_shrunk": 15.0},
            {"key": "Retirees", "expected_convert_yes": 15.0, "convert_yes": 15.0, "convert_yes_shrunk": 16.0}]
        p = fl.predictions(shrunk)
        self.assertEqual(p["segment_rates"], {"Nurses": 25.0, "Students": 12.0, "Retirees": 15.0})
        self.assertEqual(p["segment_rates_base"], {"Nurses": 25.0, "Students": 12.0, "Retirees": 15.0})
        self.assertEqual(p["segment_rates_shrunk"], {"Nurses": 21.0, "Students": 15.0, "Retirees": 16.0})
        self.assertIn(p["evidence"]["grade"], ["A", "B", "C", "D"])
        self.assertIsInstance(p["evidence"]["points"], int)
        # the shrunk rates sit closer to these real rates on average, so they are reported as closer
        res = fl.score_one(p, {"segment_rates": {"Nurses": 20.0, "Students": 14.0, "Retirees": 16.0}})
        self.assertEqual(res["segment_rate_closer"]["closer"], "shrunk")
        self.assertLess(res["segment_rate_closer"]["shrunk_mae"], res["segment_rate_closer"]["raw_mae"])
        # older locks, without shrunk rates or a grade, still score
        old = fl.score_one(fl.predictions(BUNDLE), {"segment_rates": {"Nurses": 9, "Students": 4, "Retirees": 5}})
        self.assertNotIn("segment_rate_closer", old)
        self.assertNotIn("segment_rates_shrunk", fl.predictions(BUNDLE))

    def test_table_shows_raw_and_shrunk_segment_error_and_grade(self):
        import copy
        shrunk = copy.deepcopy(BUNDLE)
        shrunk["summary"]["marketing"]["by_segment"] = [
            {"key": "Nurses", "expected_convert_yes": 25.0, "convert_yes": 25.0, "convert_yes_shrunk": 21.0},
            {"key": "Students", "expected_convert_yes": 12.0, "convert_yes": 12.0, "convert_yes_shrunk": 15.0},
            {"key": "Retirees", "expected_convert_yes": 15.0, "convert_yes": 15.0, "convert_yes_shrunk": 16.0}]
        fl.lock(shrunk, self.run, self.ledger, outcome_due="2026-12-15")
        fl.score(self.run, {"segment_rates": {"Nurses": 20.0, "Students": 14.0, "Retirees": 16.0}}, self.ledger)
        md = fl.table(self.ledger)
        self.assertIn("segment rates off by 2.67 pts raw, 0.67 pts shrunk (shrunk closer)", md)
        self.assertIn("evidence", md)
        self.assertNotIn("not scored yet", md)

    def test_predictions_survive_an_unreadable_bundle(self):
        class Broken:
            @staticmethod
            def grade(bundle):
                raise KeyError("points")
        real = fl._evidence_module
        fl._evidence_module = lambda: Broken()
        try:
            p = fl.predictions(BUNDLE)
        finally:
            fl._evidence_module = real
        self.assertEqual(p["rate"], 18.0)
        self.assertNotIn("evidence", p)

    def test_lock_once_then_score_hits_and_misses(self):
        entry = fl.lock(BUNDLE, self.run, self.ledger, "launch test", "2026-12-15")
        self.assertEqual(len(entry["id"]), 12)
        with self.assertRaises(ValueError):
            fl.lock(BUNDLE, self.run, self.ledger)
        scored = fl.score(self.run, {"rate": 6.0, "segment_rates": {"Nurses": 9, "Students": 4, "Retirees": 5},
                                     "message_rates": {"#1": 3, "#2": 2}, "decision_held": True}, self.ledger, "Meta export")
        r = scored["result"]
        self.assertEqual(r["rate"]["error_points"], 12.0)
        self.assertEqual(r["rate"]["ratio"], 3.0)
        self.assertTrue(r["segment_order"]["top_hit"])
        self.assertEqual(r["segment_order"]["spearman"], 1.0)
        self.assertFalse(r["message_order"]["top_hit"])
        self.assertEqual((r["hits"], r["total"]), (2, 4))      # rate miss, segment hit, message miss, decision held
        md = fl.table(self.ledger)
        self.assertIn(entry["id"], md)
        self.assertIn("2 of 4", md)
        self.assertIn("1 of 1 forecasts scored", md)

    def test_a_changed_lock_cannot_be_scored(self):
        fl.lock(BUNDLE, self.run, self.ledger)
        path = os.path.join(self.run, "forecast_lock.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        data["prediction"]["rate"] = 6.0
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        with self.assertRaises(ValueError):
            fl.score(self.run, {"rate": 6.0}, self.ledger)

    def test_tolerance_sets_the_rate_window(self):
        locked = fl.score_one({"rate": 10.0, "tolerance_points": 1.0}, {"rate": 8.5})
        self.assertEqual(locked["checks"][0]["hit"], False)              # a 1.5-point miss with tolerance 1
        self.assertEqual(locked["rate"]["tolerance_points"], 1.0)
        old = fl.score_one({"rate": 10.0}, {"rate": 8.5})            # locks without the field keep 5 points
        self.assertEqual(old["checks"][0]["hit"], True)
        self.assertEqual(old["rate"]["tolerance_points"], 5.0)

    def test_tolerance_compares_unrounded_error(self):
        exact_boundary = fl.score_one({"rate": 18.0, "tolerance_points": 0.375}, {"rate": 17.625})
        self.assertEqual(exact_boundary["rate"]["error_points"], 0.38)
        self.assertTrue(exact_boundary["checks"][0]["hit"])

        rounded_under_boundary = fl.score_one({"rate": 18.0, "tolerance_points": 0.12}, {"rate": 17.875})
        self.assertEqual(rounded_under_boundary["rate"]["error_points"], 0.12)
        self.assertFalse(rounded_under_boundary["checks"][0]["hit"])

    def test_tolerance_is_locked_with_the_forecast(self):
        fl.lock(BUNDLE, self.run, self.ledger, tolerance_points=1.0)   # rate 18.0 predicted
        with open(os.path.join(self.run, "forecast_lock.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["prediction"]["tolerance_points"], 1.0)
        scored = fl.score(self.run, {"rate": 16.5}, self.ledger)       # a 1.5-point miss
        self.assertEqual(scored["result"]["rate"]["tolerance_points"], 1.0)
        self.assertEqual(scored["result"]["checks"][0]["hit"], False)

    def test_cli_tolerance_reaches_the_lock(self):
        with open(os.path.join(self.run, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(BUNDLE["summary"], f)
        self.assertEqual(mirofish.main(["forecast", "lock", "--run-dir", self.run, "--ledger", self.ledger,
                                        "--tolerance", "1"]), 0)
        with open(os.path.join(self.run, "forecast_lock.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["prediction"]["tolerance_points"], 1.0)

    def test_bad_tolerance_is_refused(self):
        for i, bad in enumerate([0, -1, True, float("nan"), "5"]):
            run = os.path.join(self.tmp.name, f"bad{i}")
            os.makedirs(run)
            with self.assertRaises(ValueError):
                fl.lock(BUNDLE, run, self.ledger, tolerance_points=bad)
            self.assertFalse(os.path.exists(os.path.join(run, "forecast_lock.json")))

    def test_unscored_locks_show_as_pending(self):
        fl.lock(BUNDLE, self.run, self.ledger, outcome_due="2026-12-15")
        self.assertIn("not scored yet (due 2026-12-15)", fl.table(self.ledger))

    def test_cli_lock_and_table(self):
        with open(os.path.join(self.run, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(BUNDLE["summary"], f)
        out = mirofish.main(["forecast", "lock", "--run-dir", self.run, "--ledger", self.ledger])
        self.assertEqual(out, 0)
        self.assertTrue(os.path.exists(os.path.join(self.run, "forecast_lock.json")))
        self.assertEqual(mirofish.main(["forecast", "table", "--ledger", self.ledger]), 0)
        self.assertTrue(os.path.exists(os.path.splitext(self.ledger)[0] + ".md"))
        self.assertEqual(mirofish.main(["forecast", "score", "--run-dir", self.run, "--ledger", self.ledger]), 1)

    def test_verify_reports_first_broken_line(self):
        with open(self.ledger, "w", encoding="utf-8") as f:           # an old row written before the chain existed
            f.write(fl.canonical({"kind": "lock", "id": "old"}) + "\n")
        fl._append(self.ledger, {"kind": "lock", "id": "a"})
        fl._append(self.ledger, {"kind": "lock", "id": "b"})
        self.assertTrue(fl.verify(self.ledger)["ok"])
        with open(self.ledger, encoding="utf-8") as f:
            lines = f.readlines()
        del lines[1]                                                   # delete the middle line
        with open(self.ledger, "w", encoding="utf-8") as f:
            f.writelines(lines)
        result = fl.verify(self.ledger)
        self.assertFalse(result["ok"])
        self.assertEqual(result["first_broken_line"], 2)

    def test_verify_reports_non_object_lines_instead_of_raising(self):
        for bad in ("5", "null", "[1]"):
            with open(self.ledger, "w", encoding="utf-8") as f:
                f.write(bad + "\n")
            result = fl.verify(self.ledger)
            self.assertFalse(result["ok"])
            self.assertEqual(result["first_broken_line"], 1)

    def test_append_chains_after_blank_trailing_lines(self):
        with open(self.ledger, "w", encoding="utf-8") as f:
            f.write(fl.canonical({"kind": "lock", "id": "old"}) + "\n\n\n")
        fl._append(self.ledger, {"kind": "lock", "id": "a"})
        self.assertTrue(fl.verify(self.ledger)["ok"])
        self.assertIn("prev", fl.read_ledger(self.ledger)[1])

    def test_append_preserves_trailing_spaces_in_previous_row(self):
        previous = fl.canonical({"kind": "lock", "id": "old"}) + " \t"
        with open(self.ledger, "w", encoding="utf-8", newline="") as f:
            f.write(previous + "\r\n\r\n\t \r\n")

        fl._append(self.ledger, {"kind": "lock", "id": "new"})

        rows = fl.read_ledger(self.ledger)
        self.assertEqual(rows[1]["prev"], fl._line_hash(previous))
        self.assertTrue(fl.verify(self.ledger)["ok"])

    def test_verify_reports_physical_line_number_after_blank_lines(self):
        with open(self.ledger, "w", encoding="utf-8") as f:
            f.write("\n{}\n\n5\n")

        result = fl.verify(self.ledger)

        self.assertFalse(result["ok"])
        self.assertEqual(result["first_broken_line"], 4)

    def test_concurrent_appends_keep_a_valid_chain(self):
        module_dir = os.path.dirname(HERE)
        script = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "import forecast_ledger; "
            "forecast_ledger._append(sys.argv[2], {'kind': 'lock', 'id': sys.argv[3]})"
        )
        processes = [
            subprocess.Popen([sys.executable, "-c", script, module_dir, self.ledger, str(i)])
            for i in range(8)
        ]
        for process in processes:
            self.assertEqual(process.wait(timeout=30), 0)

        self.assertTrue(fl.verify(self.ledger)["ok"])
        self.assertEqual(len(fl.read_ledger(self.ledger)), len(processes))


if __name__ == "__main__":
    unittest.main()
