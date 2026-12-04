"""Page tests on simulated people (five-second, first-click, preference): spec checks, parsing, recall scoring, the
heat grid, Wilson intervals, the seeded A/B order, the real-panel CSVs, the experiment rows, the CLI path with a fake
backend, the dashboard block, the MCP tool and the chat agent's cost class. Stdlib only (unittest)."""

import csv
import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(CLI_DIR))
FIX = os.path.join(HERE, "fixtures", "page_tests")
sys.path.insert(0, CLI_DIR)

import experiments  # noqa: E402
import market_cli  # noqa: E402
import report_view  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pt = load("mm_page_tests_t", os.path.join(ROOT, "backend", "app", "services", "page_tests.py"))

PEOPLE = [{"agent_id": i, "name": f"P{i}", "segment": "Nurses" if i % 2 else "Students", "country": "IN",
           "persona": "busy"} for i in range(20)]


def uri(name):
    return market_cli._image_data_uri(os.path.join(FIX, name), FIX)


A, B = uri("home_a.png"), uri("home_b.png")


def fake_vision(system, parts):
    """A fake vision model: reads which screenshot it was shown and answers in the requested JSON."""
    text = " ".join(p.get("text", "") for p in parts if p.get("type") == "text")
    images = [p["image_url"]["url"] for p in parts if p.get("type") == "image_url"]
    m = re.search(r"Who you are: P(\d+)", system)
    agent = int(m.group(1)) if m else 0
    if "seconds to look" in text:
        if images[0] == A:
            ans = {"offer": "A seven minute workout app", "for_whom": "nurses who work busy shifts",
                   "next_step": "start the free trial", "remembered": "a phone"}
        else:
            ans = {"offer": "some kind of app, not sure", "for_whom": "", "next_step": "scroll down", "remembered": ""}
        return json.dumps(ans), {"input_tokens": 100, "output_tokens": 20}
    if "Your task:" in text:
        if agent % 5 == 4:
            return "I would probably scroll first", {}            # no JSON: left missing
        region = "Top right" if agent % 3 else "centre"
        return json.dumps({"element": "Start free trial button", "region": region, "why": "it says trial",
                           "confidence": 4}), {}
    if "two versions" in text:
        shown = images.index(A) + 1 if agent % 4 else images.index(B) + 1
        return json.dumps({"choice": shown, "reasons": "clearer headline" if shown == images.index(A) + 1 else "looks calm",
                           "strength": 3}), {}
    raise AssertionError(text)


def spec_of(kind):
    with open(os.path.join(FIX, f"{kind}.json"), encoding="utf-8") as f:
        raw = json.load(f)
    pages = [{**p, "image": uri(p["image"]), "source": p["image"]} for p in raw["variants"]]
    return pt.normalize(kind, {**{k: v for k, v in raw.items() if k != "variants"}, "pages": pages})


class Spec(unittest.TestCase):
    def test_normalize(self):
        s = spec_of("five_second")
        self.assertEqual([p["id"] for p in s["pages"]], ["home_a", "home_b"])
        self.assertEqual(len(s["pages"][0]["key_points"]), 3)
        self.assertEqual(pt.normalize("five_second", {"pages": [{"image": A}], "brief": "Fast. For nurses."})["pages"][0]["key_points"],
                         ["Fast.", "For nurses."])
        for kind, bad in (("five_second", {"pages": [{"image": A}]}),                     # no key points
                          ("first_click", {"pages": [{"image": A}]}),                     # no task
                          ("first_click", {"pages": [{"image": A}], "task": "x", "target": "nowhere"}),
                          ("preference", {"pages": [{"image": A}]}),                      # needs two
                          ("five_second", {"pages": [{"image": "file.png"}], "key_points": ["x"]}),  # not an image
                          ("spaceship", {"pages": [{"image": A}]})):
            with self.assertRaises(ValueError, msg=bad):
                pt.normalize(kind, bad)
        self.assertNotIn("image", pt.public_spec(s)["pages"][0])

    def test_region_and_parse(self):
        self.assertEqual(pt.region("Top Right"), "top-right")
        self.assertEqual(pt.region("centre"), "center")
        self.assertEqual(pt.region("upper_left"), "top-left")
        self.assertIsNone(pt.region("somewhere"))
        got = pt.parse_first_click('```json\n{"element": "Buy", "region": "the moon"}\n```')
        self.assertEqual((got["element"], got["region"]), ("Buy", None))           # kept, region not coerced
        self.assertIsNone(pt.parse_first_click("no json"))
        pages = [{"id": "a"}, {"id": "b"}]
        self.assertEqual(pt.parse_preference('{"choice": 2}', [1, 0], pages)["choice"], "a")
        self.assertEqual(pt.parse_preference('{"choice": "Design 1"}', [1, 0], pages)["choice"], "b")
        self.assertIsNone(pt.parse_preference('{"choice": 3}', [0, 1], pages))

    def test_scoring_helpers(self):
        r = pt.recall({"offer": "a 7 minute workout app", "for_whom": "busy nurses"},
                      ["A seven-minute daily workout app", "Made for busy nurses", "Start a free trial"])
        self.assertEqual([x["hit"] for x in r["points"]], [True, True, False])
        self.assertAlmostEqual(r["recall"], 0.667, places=3)
        sim = lambda a, b: 0.9 if "trial" in b else 0.1
        self.assertEqual(pt.recall({"offer": "try it free"}, ["Start a free trial"], sim)["points"][0]["hit"], True)
        lo, hi = pt.wilson(8, 10)
        self.assertEqual([lo, hi], [0.49, 0.943])
        self.assertIsNone(pt.wilson(0, 0))
        g = pt.heat_grid(["top-right", "top-right", "center", None])
        self.assertEqual((g["counts"][0][2], g["counts"][1][1], g["n"], g["no_region"], g["top_cell"]), (2, 1, 3, 1, "top-right"))
        self.assertEqual(pt.preference_order(5), pt.preference_order(5))


class Run(unittest.TestCase):
    def test_five_second(self):
        res = pt.run("five_second", PEOPLE, spec_of("five_second"), fake_vision)
        self.assertEqual((res["answered"], res["simulated"]), (20, True))
        by = {p["id"]: p for p in res["pages"]}
        self.assertEqual(by["home_a"]["n"] + by["home_b"]["n"], 20)
        self.assertEqual(abs(by["home_a"]["n"] - by["home_b"]["n"]), 0)           # balanced split
        self.assertGreater(by["home_a"]["recall_mean"], by["home_b"]["recall_mean"])
        self.assertEqual(res["usage"]["calls"], 20)
        self.assertIn("word overlap", res["recall_method"])

    def test_first_click(self):
        res = pt.run("first_click", PEOPLE, spec_of("first_click"), fake_vision)
        page = res["pages"][0]
        self.assertEqual(res["answered"], 16)                                      # 4 answers without JSON: missing
        self.assertEqual(page["grid"]["top_cell"], "top-right")
        self.assertEqual(page["target"]["cells"], ["top-right"])
        self.assertEqual(page["target"]["k"] + page["grid"]["counts"][1][1], 16)
        self.assertTrue(0 < page["target"]["share"] < 1 and page["target"]["ci"][0] < page["target"]["share"])

    def test_preference_order_saved_and_shares(self):
        res = pt.run("preference", PEOPLE, spec_of("preference"), fake_vision)
        orders = {tuple(r["order"]) for r in res["responses"]}
        self.assertEqual(orders, {("home_a", "home_b"), ("home_b", "home_a")})     # both orders used and saved
        self.assertEqual(res["shares"]["home_a"]["k"], 15)
        self.assertEqual(res["leader"], "home_a")
        self.assertTrue(res["clear"])
        self.assertIn("order_effect", res["position"])
        again = pt.run("preference", PEOPLE, spec_of("preference"), fake_vision)
        self.assertEqual([r["order"] for r in res["responses"]], [r["order"] for r in again["responses"]])

    def test_panel_csvs(self):
        res = pt.run("preference", PEOPLE, spec_of("preference"), fake_vision)
        plan = list(csv.reader(io.StringIO(pt.panel_plan_csv("preference", spec_of("preference")))))
        self.assertEqual(plan[0][:3], ["block", "block_type", "image_file"])
        self.assertEqual(plan[1][1:4], ["preference_test", "home_a.png", "home_b.png"])
        ans = list(csv.DictReader(io.StringIO(pt.answers_csv(res))))
        self.assertEqual(len(ans), 20)
        self.assertEqual({r["source"] for r in ans}, {"simulated"})
        fs = pt.run("five_second", PEOPLE, spec_of("five_second"), fake_vision)
        self.assertIn("recall", list(csv.DictReader(io.StringIO(pt.answers_csv(fs))))[0])


class FakeBackend:
    """The three backend calls page_test makes, answered by page_tests.run with the fake vision model."""

    def __init__(self):
        self.posted = None
        self.result = None

    def data(self, method, path, json=None, timeout=None):
        if path == "/api/simulation/page-test":
            self.posted = json
            spec = pt.normalize(json["kind"], json["spec"])
            people = PEOPLE[: json.get("max_personas") or len(PEOPLE)]
            self.result = pt.run(json["kind"], people, spec, fake_vision)
            return {"task_id": "t1", "people": len(people)}
        if path == "/api/simulation/market-task/status":
            return {"status": "completed", "progress": 100}
        if path.endswith("/page-test"):
            return self.result
        raise AssertionError(path)


class CliAndExperiment(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_experiment_runs_each_fixture_through_the_cli_engine(self):
        for kind in ("five_second", "first_click", "preference"):
            with open(os.path.join(FIX, f"{kind}.json"), encoding="utf-8") as f:
                exp = experiments.normalize(json.load(f))
            backend = FakeBackend()
            out = os.path.join(self.d, kind)
            engine = lambda c, sid, k, spec, run_dir, log: market_cli.page_test(c, sid, k, spec, run_dir, log, base_dir=FIX)
            res = experiments.run(backend, exp, "sim_x", out, lambda m: None, {"page": engine})
            self.assertTrue(backend.posted["spec"]["pages"][0]["image"].startswith("data:image/png;base64,"))
            self.assertEqual(backend.posted["spec"]["pages"][0]["source"], "home_a.png")
            self.assertTrue(res["simulated"] and res["variants"], kind)
            for name in (f"page_{kind}.json", f"page_{kind}_plan.csv", f"page_{kind}_answers.csv", "experiment_result.json"):
                self.assertTrue(os.path.isfile(os.path.join(out, name)), name)
            with open(os.path.join(out, f"page_{kind}_plan.csv"), encoding="utf-8") as f:
                self.assertIn("home_a.png", f.read())
            if kind == "preference":
                self.assertEqual(res["winner"], "home_a")
                self.assertTrue(all(r["margin"] for r in res["variants"]))
            if kind == "first_click":
                self.assertEqual(res["variants"][0]["basis"], "target top-right")

    def test_spec_errors(self):
        with self.assertRaises(ValueError):
            experiments.normalize({"type": "preference", "variants": [{"image": "a.png"}]})
        with self.assertRaises(ValueError):
            experiments.normalize({"type": "first_click", "variants": [{"image": "a.png"}]})
        self.assertEqual(experiments.normalize({"type": "five_second", "variants": [{"image": "a.png"}]})["metric"], "recall")
        with self.assertRaises(ValueError):
            market_cli.page_test(FakeBackend(), "s", "five_second", {"pages": [{"image": "missing.png"}], "key_points": ["x"]},
                                 self.d, lambda m: None, base_dir=FIX)

    def test_dashboard_block(self):
        bundle = {f"page_{k}": pt.run(k, PEOPLE, spec_of(k), fake_vision) for k in ("five_second", "first_click", "preference")}
        sec = report_view.page_tests_section(bundle)
        self.assertEqual(sec[0], "pagetests")
        html = sec[2]
        for text in ("Page tests (simulated)", "Five-second test", "First click", "Preference test", "Wilson", "Order check"):
            self.assertIn(text, html)
        self.assertIsNone(report_view.page_tests_section({}))


class Tools(unittest.TestCase):
    def setUp(self):
        self.mcp = load("mcp_server_pt", os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py"))
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "mirofish_runs", "a_run"))
        self.jobs = []
        p1 = mock.patch.object(self.mcp, "sh", lambda args, timeout=120: {"ok": True, "stdout": self.d + "\n", "stderr": ""})
        p2 = mock.patch.object(self.mcp, "job", lambda args, label: self.jobs.append(args) or {"job_id": "x", "result_path": "y"})
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)

    def test_mcp_tool(self):
        img = os.path.join(FIX, "home_a.png")
        self.assertIn("page_test", [t["name"] for t in self.mcp.TOOLS])
        self.assertIn("page_test", self.mcp.LONG_TOOLS)
        self.mcp.call("page_test", {"simulation_id": "sim_x", "kind": "first_click", "task": "Find the trial",
                                    "pages": [{"id": "a", "image": img, "target": ["top-right"]}], "run": "a_run", "people": 8})
        args = self.jobs[-1]
        self.assertEqual(args[:2], ["cli", "test"])
        run_dir = os.path.realpath(os.path.join(self.d, "mirofish_runs", "a_run"))
        self.assertEqual(args[args.index("--run-dir") + 1], run_dir)
        self.assertEqual(args[args.index("--limit") + 1], "8")
        with open(args[args.index("--spec") + 1][1:], encoding="utf-8") as f:
            spec = json.load(f)
        self.assertEqual((spec["type"], spec["variants"][0]["image"], spec["task"]), ("first_click", os.path.realpath(img), "Find the trial"))
        self.mcp.call("page_test", {"simulation_id": "s", "kind": "preference",
                                    "pages": [{"image": img}, {"image": "https://example.com/b.png"}]})
        out = self.jobs[-1][self.jobs[-1].index("--run-dir") + 1]
        self.assertTrue(out.startswith(os.path.realpath(os.path.join(self.d, "mirofish_runs", "page_tests"))))
        n = len(self.jobs)
        for bad in ({"simulation_id": "s", "kind": "nope", "pages": [{"image": img}]},
                    {"simulation_id": "s", "kind": "five_second", "pages": [{"image": "rel.png"}]},
                    {"simulation_id": "s", "kind": "five_second", "pages": [{"image": FIX}]},
                    {"simulation_id": "s", "kind": "five_second", "pages": [{"image": img}], "run": "../etc"},
                    {"simulation_id": "s", "kind": "five_second", "pages": []}):
            self.assertIn("error", self.mcp.call("page_test", bad), bad)
        self.assertEqual(len(self.jobs), n)

    def test_chat_tool(self):
        t = load("chat_tools_pt", os.path.join(ROOT, "backend", "app", "services", "chat_agent", "tools.py"))
        self.assertIn("page_test", t.MCP_TOOLS)
        self.assertEqual(t.classify("page_test", {"pages": [{"image": "/a.png"}]})["cost"], t.SPEND)
        c = t.classify("page_test", {"pages": [{"image": "https://x.test/a.png"}]})
        self.assertEqual(c["cost"], t.SPEND)
        self.assertTrue(c["notes"])
        self.assertEqual(t.estimate_calls("page_test", {"people": 12}, None), {"page_test": 12})
        self.assertIn("page_test", t.LABELS)
        self.assertIn("page_test", t.SIMULATED)
        self.assertTrue(any("page_test" in t.phase_tools(p) for p in t.PHASES))


if __name__ == "__main__":
    unittest.main()
