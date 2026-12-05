"""Persona datasheet: counts, sources, target vs actual, weights and names kept out (#484).

Run:  python -m unittest discover -s backend/claude_cli/tests -v
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
FIXTURE = os.path.join(HERE, "fixtures", "sample_run")
sys.path.insert(0, CLI_DIR)

import exporter  # noqa: E402
import persona_datasheet  # noqa: E402


def _bundle():
    index = [
        {"agent_id": 0, "kind": "persona", "name": "Alice Example", "country": "United States", "age": 22,
         "gender": "female", "model_provider": "grounded", "model_name": "real_intake", "weight": 1.5,
         "provenance": {"demographics": "real_intake: observed", "profile": "real_intake: customer_excerpts"},
         "phone": "+1 555 0100"},
        {"agent_id": 1, "kind": "persona", "name": "Bob Sample", "country": "United States", "age": 30,
         "gender": "male", "model_provider": "anthropic", "model_name": "m", "weight": 0.5,
         "provenance": {"demographics": "synthetic: planner"}},
        {"agent_id": 2, "kind": "persona", "name": "Cara Sample", "country": "United States", "age": 70,
         "gender": "female", "model_provider": "anthropic", "model_name": "m", "weight": 1.0,
         "provenance": {"demographics": "synthetic: planner"}},
        {"agent_id": 3, "kind": "persona", "name": "Dan Sample", "country": "Brazil", "age": 40,
         "gender": "female", "model_provider": "anthropic", "model_name": "m",
         "provenance": {"demographics": "synthetic: planner"}},
        {"agent_id": 4, "kind": "community", "name": "Forum", "country": "United States"},
    ]
    return {
        "config": {"persona_index": index},
        "persona_targets": {"population": {"United States": {
            "age": {"18-24": 0.5, "25-34": 0.5},
            "gender": {"female": 0.5, "male": 0.5}}}},
    }


class PersonaDatasheetTests(unittest.TestCase):
    def setUp(self):
        self.ds = persona_datasheet.build(_bundle())

    def test_counts_and_sources(self):
        c = self.ds["counts"]
        self.assertEqual((c["people"], c["grounded"], c["derived"]), (4, 1, 3))
        self.assertEqual(c["grounded_pct"], 25.0)
        self.assertEqual(self.ds["sources"], [{"source": "customer records (intake, real_intake)", "people": 1}])

    def test_target_against_actual(self):
        rows = {(r["dimension"], r["category"]): r for r in self.ds["targets"]["rows"] if r["country"] == "United States"}
        self.assertEqual(set(rows), {("age", "18-24"), ("age", "25-34"), ("age", "65+"),
                                     ("gender", "female"), ("gender", "male")})
        female = rows[("gender", "female")]
        self.assertEqual((female["target_pct"], female["actual_pct"]), (50.0, 66.7))
        self.assertEqual(female["gap_points"], 16.7)
        self.assertTrue(female["flag"])
        self.assertEqual(female["weighted_pct"], 83.3)          # (1.5 + 1.0) / 3.0
        self.assertEqual(rows[("age", "65+")]["target_pct"], 0.0)
        self.assertEqual(self.ds["targets"]["flagged"], 5)
        self.assertFalse(any(r["country"] == "Brazil" for r in self.ds["targets"]["rows"]))

    def test_weights_summary(self):
        # the summary covers all 4 people; Dan has no weight and counts as 1.0, as in the target table
        w = self.ds["weights"]
        self.assertEqual((w["people"], w["with_weight"], w["default_weight"]), (4, 3, 1))
        self.assertEqual((w["min"], w["max"], w["mean"]), (0.5, 1.5, 1.0))
        self.assertEqual(w["effective_people"], 3.6)

    def test_analytics_source_counts_people_in_its_segments(self):
        bundle = _bundle()
        bundle["config"]["persona_index"][1]["segment"] = "Web visitors (GA4)"
        bundle["persona_targets"]["analytics"] = {"source": "ga4", "segments": ["Web visitors (GA4)"]}
        ds = persona_datasheet.build(bundle)
        self.assertIn({"source": "web analytics (ga4 segments)", "people": 1}, ds["sources"])

    def test_no_names_or_contacts_written(self):
        blob = json.dumps(self.ds) + persona_datasheet.markdown(self.ds)
        for secret in ("Alice Example", "Bob Sample", "Cara Sample", "Dan Sample", "555 0100"):
            self.assertNotIn(secret, blob)

    def test_no_persona_index_means_no_datasheet(self):
        self.assertIsNone(persona_datasheet.build({"config": {}}))

    def test_markdown_has_target_table(self):
        md = persona_datasheet.markdown(self.ds)
        self.assertIn("# Persona datasheet", md)
        self.assertIn("| United States | gender | female | 50% | 66.7% | 83.3% | +16.7 | off target |", md)


class PersonaDatasheetExportTests(unittest.TestCase):
    def test_export_run_dir_writes_both_files(self):
        tmp = tempfile.mkdtemp()
        run = os.path.join(tmp, "run")
        shutil.copytree(FIXTURE, run)
        with open(os.path.join(run, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        cfg["data"]["persona_index"] = _bundle()["config"]["persona_index"]
        with open(os.path.join(run, "config.json"), "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        with open(os.path.join(run, "persona_targets.json"), "w", encoding="utf-8") as f:
            json.dump(_bundle()["persona_targets"], f)
        exporter.export_run_dir(run, os.path.join(run, "dashboard.html"))
        with open(os.path.join(run, "persona_datasheet.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["counts"]["people"], 4)
        rows = {(r["dimension"], r["category"]): r for r in data["targets"]["rows"] if r["country"] == "United States"}
        female = rows[("gender", "female")]
        self.assertEqual((female["target_pct"], female["actual_pct"], female["weighted_pct"]), (50.0, 66.7, 83.3))
        self.assertTrue(female["flag"])
        self.assertEqual(data["targets"]["flagged"], 5)
        self.assertTrue(os.path.getsize(os.path.join(run, "persona_datasheet.md")) > 0)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
