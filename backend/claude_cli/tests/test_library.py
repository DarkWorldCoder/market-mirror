"""Experiment library (claude_cli/library.py): indexing runs, real A/B tests and ledger rows, offline keyword search,
win rates with n and Wilson intervals, the simulated-vs-real match from the scorecard, the files it writes, the CLI,
the MCP tool and the chat tool list. Stdlib only."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
sys.path.insert(0, CLI_DIR)
import library  # noqa: E402
import market_cli  # noqa: E402

ab = market_cli.load_service("abtest")
ROOT = os.path.abspath(os.path.join(CLI_DIR, "..", ".."))


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def make_run(runs, name, product, decision, segments, messages, category="Fitness app", creatives=(), brief=""):
    d = os.path.join(runs, name)
    write(os.path.join(d, "summary.json"), {
        "generated_at": "2026-11-20T10:00:00", "project_name": product, "simulation_requirement": brief,
        "decision": {"decision": decision, "confidence": "low"},
        "marketing": {"offer": f"{product} trial", "overall": {"n": 30, "convert_yes": 20.0},
                      "split_test": len(messages) > 1,
                      "by_segment": [{"key": s, "n": 10, "convert_yes": r} for s, r in segments],
                      "messages_ranked": [{"key": f"#{i + 1}", "label": m, "votes": 10, "convert_yes": 30.0 - 5 * i}
                                          for i, m in enumerate(messages)]}})
    write(os.path.join(d, "product_profile.json"), {"name": product, "category": category})
    if creatives:
        write(os.path.join(d, "feed_test.json"), {"creatives": [{"id": c, "platform": "instagram"} for c in creatives],
                                                  "summary": {"ranked": list(creatives)}})
    return d


class Library(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        cls.runs = os.path.join(cls.d, "mirofish_runs")
        make_run(cls.runs, "fitloop_launch", "Fitloop", "go", [("India parents", 30.0), ("Students", 10.0)],
                 ["15-minute home workouts, no gym", "Costs less than one gym visit"],
                 creatives=("ig_price", "tt_challenge"), brief="How will busy parents react to the Fitloop launch?")
        make_run(cls.runs, "fitloop_price", "Fitloop", "iterate", [("India parents", 20.0)],
                 ["$4.99 a month after a 7 day trial", "Free for a week"])
        make_run(cls.runs, "beanbox_coffee", "BeanBox", "no-go", [("Remote workers", 12.0)],
                 ["Fresh beans at your door every week"], category="Coffee subscription")
        for i in range(3):
            make_run(cls.runs, f"filler_{i}", f"Product {i}", "go" if i == 0 else "iterate",
                     [("India parents", 15.0)], ["Message A", "Message B"])
        os.makedirs(os.path.join(cls.runs, "not_a_run"))
        real = ab.analyze([{"variant": "#1", "visitors": 1000, "conversions": 200},
                           {"variant": "#2", "visitors": 1000, "conversions": 240}])
        ab.save(real, os.path.join(cls.runs, "fitloop_price", "abtest.json"))
        ab.save(real, os.path.join(cls.runs, "abtests", "abtest_checkout.json"))
        ab.score_simulation(os.path.join(cls.runs, "fitloop_price"), real)       # appends to abtest_scores.jsonl
        cls.lib = library.index(cls.runs)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, True)

    def test_index_covers_runs_real_tests_and_ledger_rows(self):
        c = self.lib["counts"]
        self.assertEqual(c["runs"], 6)
        self.assertEqual(c["real_tests"], 2)
        self.assertEqual(c["ledger_rows"], 1)
        run = next(e for e in self.lib["entries"] if e["name"] == "fitloop_launch")
        self.assertEqual(run["evidence"], "simulated")
        self.assertEqual(run["product"], "Fitloop")
        self.assertEqual(run["decision"], "go")
        self.assertEqual(run["top_variant"], "15-minute home workouts, no gym")
        self.assertEqual(run["top_audience"], "India parents")
        self.assertIn("feed_test", run["test_types"])
        self.assertIn("split_test", run["test_types"])
        self.assertIn("ig_price", run["variants"])
        real = [e for e in self.lib["entries"] if e["kind"] == "real_test"]
        self.assertTrue(all(e["evidence"] == "real" and e["winner"] == "#2" for e in real))
        self.assertEqual({e["run"] for e in real}, {"fitloop_price", None})
        self.assertIn("real_abtest", next(e for e in self.lib["entries"] if e["name"] == "fitloop_price")["test_types"])
        ledger = next(e for e in self.lib["entries"] if e["kind"] == "ledger")
        self.assertEqual(ledger["ledger_kind"], "abtest_score")
        self.assertFalse(ledger["winner_hit"])            # simulated #1 led, the real test shipped #2: a miss, kept

    def test_bass_rows_are_labelled(self):
        ledger = os.path.join(self.d, "bass_ledger", "forecast_ledger.jsonl")
        os.makedirs(os.path.dirname(ledger))
        with open(ledger, "w", encoding="utf-8") as f:
            f.write(json.dumps({"kind": "bass_lock", "id": "abc", "run": "x", "locked_at": "2026-11-20T10:00:00",
                                "prediction": {"p": 0.03, "q": 0.38, "unit": "people in the market"}}) + "\n")
            f.write(json.dumps({"kind": "bass_score", "id": "abc", "run": "x", "scored_at": "2026-12-01T10:00:00",
                                "result": {"periods": 3, "mape_cumulative": 12.5}}) + "\n")
        rows = library.ledger_entries(ledger, self.d, [])
        self.assertEqual([(r["ledger_kind"], r["evidence"]) for r in rows],
                         [("bass_lock", "simulated"), ("bass_score", "real")])
        self.assertEqual(rows[1]["what"], "launch curve scored against real sales")
        self.assertEqual(rows[0]["what"], "launch curve locked")

    def test_search_is_offline_and_ranked(self):
        hits = library.search(self.lib, "fitloop parents")
        self.assertEqual(hits[0]["name"], "fitloop_launch")              # both words, in name, brand and audience
        self.assertEqual(hits[0]["terms_found"], 2)
        self.assertNotIn("beanbox_coffee", [h["name"] for h in hits])
        price = [h["name"] for h in library.search(self.lib, "trial")]
        self.assertIn("fitloop_price", price)
        self.assertEqual(library.search(self.lib, "coffee")[0]["name"], "beanbox_coffee")
        self.assertIn("fitloop_launch", [h["name"] for h in library.search(self.lib, "ig_price")])
        self.assertEqual(library.search(self.lib, "zzzz"), [])
        self.assertEqual(library.search(self.lib, "   "), [])
        real = [h for h in library.search(self.lib, "conversions") if h["kind"] == "real_test"]
        self.assertEqual(len(real), 2)

    def test_stats_carry_n_and_wilson_intervals(self):
        st = library.stats(self.lib, self.runs)
        survey = {r["test_type"]: r for r in st["win_rates"]}
        split = survey["split_test"]                       # 5 runs with two messages: fitloop x2, filler x3
        self.assertEqual((split["k"], split["n"]), (2, 5))
        self.assertTrue(split["judged"])
        self.assertEqual(split["evidence"], "simulated")
        self.assertAlmostEqual(split["lo"], 11.8, delta=0.2)          # Wilson 2 of 5
        self.assertAlmostEqual(split["hi"], 76.9, delta=0.2)
        self.assertIn("2 of 5", split["reading"])
        feed = survey["feed_test"]
        self.assertFalse(feed["judged"])
        self.assertIn("too few to judge", feed["reading"])
        real = survey["real_abtest"]
        self.assertEqual((real["k"], real["n"], real["evidence"]), (2, 2, "real"))
        self.assertEqual(st["simulated_vs_real"]["n"], 1)
        self.assertIn("0 of 1", st["simulated_vs_real"]["reading"])
        self.assertIn("too few to judge", st["simulated_vs_real"]["reading"])
        self.assertEqual(st["top_audiences"][0], {"audience": "India parents", "runs": 5})

    def test_write_and_markdown(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        runs = os.path.join(d, "runs")
        shutil.copytree(self.runs, runs)
        lib = library.index(runs)
        paths = library.write(lib, library.stats(lib, runs), runs)
        self.assertEqual(paths["json"], os.path.join(os.path.abspath(runs), "library.json"))
        with open(paths["markdown"], encoding="utf-8") as f:
            md = f.read()
        self.assertTrue(md.startswith("# Experiment library"))
        self.assertIn("2 of 5", md)
        self.assertNotIn("—", md)
        with open(paths["json"], encoding="utf-8") as f:
            self.assertIn("stats", json.load(f))

    def test_empty_or_missing_folder(self):
        lib = library.index(os.path.join(self.d, "nope"))
        self.assertEqual(lib["counts"], {"runs": 0, "real_tests": 0, "ledger_rows": 0})
        self.assertTrue(lib["notes"])
        self.assertEqual(library.stats(lib, os.path.join(self.d, "nope"))["win_rates"], [])

    def test_cli(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        runs = os.path.join(d, "runs")
        shutil.copytree(self.runs, runs)

        def run(*args):
            p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "library", *args, "--runs", runs],
                               capture_output=True, text=True, timeout=120)
            return p.returncode, json.loads(p.stdout)
        code, out = run("search", "--q", "coffee beans")
        self.assertEqual(code, 0)
        self.assertEqual(out["matches"][0]["name"], "beanbox_coffee")
        self.assertFalse(os.path.exists(os.path.join(runs, "library.json")))        # search writes nothing
        code, out = run("stats")
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(os.path.join(runs, "library.md")))
        self.assertTrue(any("2 of 5" in r for r in out["win_rates"]))
        code, out = run("index")
        self.assertEqual((code, out["runs"], out["real_tests"]), (0, 6, 2))
        code, out = run("search")
        self.assertEqual(code, 1)


class Tools(unittest.TestCase):
    def setUp(self):
        path = os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py")
        spec = importlib.util.spec_from_file_location("mcp_server_library", path)
        self.mcp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mcp)
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "mirofish_runs"))
        self.calls = []

        def fake_sh(args, timeout=120):
            if args == ["home"]:
                return {"ok": True, "stdout": self.d + "\n", "stderr": ""}
            self.calls.append(args)
            return {"ok": True, "stdout": json.dumps({"ok": True}), "stderr": ""}
        p = mock.patch.object(self.mcp, "sh", fake_sh)
        p.start()
        self.addCleanup(p.stop)

    def test_mcp_tool(self):
        self.assertIn("library", [t["name"] for t in self.mcp.TOOLS])
        self.mcp.call("library", {"action": "search", "q": "fitloop"})
        self.assertEqual(self.calls[-1][:3], ["cli", "library", "search"])
        self.assertEqual(self.calls[-1][self.calls[-1].index("--q") + 1], "fitloop")
        n = len(self.calls)
        self.assertIn("error", self.mcp.call("library", {"action": "search"}))
        self.assertIn("error", self.mcp.call("library", {"action": "stats", "runs": self.d}))
        self.assertIn("error", self.mcp.call("library", {"action": "drop"}))
        self.assertEqual(len(self.calls), n)

    def test_chat_tool_is_free_and_phased(self):
        path = os.path.join(ROOT, "backend", "app", "services", "chat_agent", "tools.py")
        spec = importlib.util.spec_from_file_location("chat_tools_library", path)
        t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(t)
        self.assertIn("library", t.MCP_TOOLS)
        self.assertEqual(t.classify("library", {"action": "stats"})["cost"], t.FREE)
        self.assertIn("library", t.phase_tools("review"))
        self.assertIn("library", t.LABELS)
        self.assertEqual(t.classify("cli", {"args": ["library", "stats"]})["cost"], t.FREE)


if __name__ == "__main__":
    unittest.main()
