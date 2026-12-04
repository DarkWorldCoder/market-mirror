"""experiment_sync.py: GrowthBook and PostHog results pulled from a fake local server (recorded sample JSON shaped
like each platform's docs), turned into abtest rows, analysed into abtest.json, scored with an explicit map into the
ledger; GET only, no redirects, the key never saved; the CLI, the MCP tool and the chat tool class."""

import http.server
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
sys.path.insert(0, CLI_DIR)
import experiment_sync as es  # noqa: E402
import forecast_ledger  # noqa: E402

ROOT = os.path.abspath(os.path.join(CLI_DIR, "..", ".."))
FIX = os.path.join(HERE, "fixtures", "experiment_sync")
KEY = "secret_TESTKEY_do_not_save_123"


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return json.load(f)


class FakePlatform:
    """http.server on localhost in a thread. Serves the recorded JSON by path; records every request."""

    def __init__(self, routes, redirect=None):
        self.routes, self.redirect, self.seen = routes, redirect or {}, []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def _any(self):
                outer.seen.append((self.command, self.path, self.headers.get("Authorization")))
                if self.command != "GET":
                    self.send_response(405)
                    self.end_headers()
                    return
                if self.path in outer.redirect:
                    self.send_response(302)
                    self.send_header("Location", outer.redirect[self.path])
                    self.end_headers()
                    return
                if self.headers.get("Authorization") != f"Bearer {KEY}":
                    self.send_response(401)
                    self.end_headers()
                    return
                body = outer.routes.get(self.path)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _any

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


GB_PATH = "/api/v1/experiments/exp_19g61vlf2k8bo7/results"
PH_ROOT = "/api/projects/77/experiments/4211"


def make_run(root, name="sim_run"):
    run = os.path.join(root, name)
    os.makedirs(run)
    with open(os.path.join(run, "summary.json"), "w", encoding="utf-8") as f:
        json.dump({"marketing": {"split_test": True, "messages_ranked": [
            {"key": "#1", "label": "Plain", "votes": 40, "convert_yes": 30.0, "convert_yes_shrunk": 31.0},
            {"key": "#2", "label": "Save time", "votes": 40, "convert_yes": 45.0, "convert_yes_shrunk": 39.0}]}}, f)
    return run


class Parsing(unittest.TestCase):
    def test_growthbook_rows(self):
        rows, info = es.growthbook_rows(fixture("growthbook_results.json"))
        self.assertEqual(rows, [{"variant": "Control", "visitors": 4000, "conversions": 400},
                                {"variant": "Save time", "visitors": 4010, "conversions": 520}])
        self.assertEqual(info["metric"], "Signed up")
        rows, _ = es.growthbook_rows(fixture("growthbook_results.json"), guardrails=["Refunded:0.5pp:lower"])
        self.assertEqual([r["Refunded"] for r in rows], [40, 80])
        with self.assertRaises(ValueError):            # revenue is a sum, not converted people
            es.growthbook_rows(fixture("growthbook_results.json"), metric="met_revenue")
        with self.assertRaises(ValueError):
            es.growthbook_rows(fixture("growthbook_results.json"), metric="nope")

    def test_posthog_rows_primary_metric_first(self):
        rows, info = es.posthog_rows(fixture("posthog_latest.json"), fixture("posthog_experiment.json"))
        self.assertEqual(info["metric"], "Activated")
        self.assertEqual(rows, [{"variant": "control", "visitors": 3000, "conversions": 600},
                                {"variant": "test", "visitors": 2990, "conversions": 690}])
        with self.assertRaises(ValueError):            # a mean metric is refused
            es.posthog_rows(fixture("posthog_latest.json"), fixture("posthog_experiment.json"),
                            metric="Pageviews per user")

    def test_event_counts_are_not_converted_people(self):
        # 300 people making 600 events among 3000 exposed: the total is below the exposures but is not people
        gb = fixture("growthbook_results.json")
        an = gb["result"]["results"][0]["metrics"][0]["variations"][0]["analyses"][0]
        an["stddev"] = 0.6                                    # a 0/1 metric at 10% has stddev 0.3
        with self.assertRaises(ValueError) as cm:
            es.growthbook_rows(gb)
        self.assertIn("counts events", str(cm.exception))
        del an["stddev"]
        with self.assertRaises(ValueError) as cm:             # nothing to check it with
            es.growthbook_rows(gb)
        self.assertIn("no stddev", str(cm.exception))
        ph = fixture("posthog_latest.json")
        mean = ph["results"][0]["result"]
        for arm in [mean["baseline"]] + mean["variant_results"]:
            arm["sum"], arm["sum_squares"] = 600.0, 1200.0     # below the exposures, but 2 events per person
        with self.assertRaises(ValueError) as cm:
            es.posthog_rows(ph, fixture("posthog_experiment.json"), metric="Pageviews per user")
        self.assertIn("counts events", str(cm.exception))
        for arm in [mean["baseline"]] + mean["variant_results"]:
            arm["sum_squares"] = 600.0                         # a unique-users metric: every value 0 or 1
        rows, _ = es.posthog_rows(ph, fixture("posthog_experiment.json"), metric="Pageviews per user")
        self.assertEqual(rows[0]["conversions"], 600)

    def test_guardrail_names_cannot_replace_analysis_columns(self):
        for name in ("conversions", "visitors", "Variant", "revenue"):
            with self.assertRaises(ValueError) as cm:
                es.growthbook_rows(fixture("growthbook_results.json"), guardrails=[name + ":lower"])
            self.assertIn("column the analysis uses", str(cm.exception))
        with self.assertRaises(ValueError):
            es.posthog_rows(fixture("posthog_latest.json"), fixture("posthog_experiment.json"),
                            guardrails=["visitors"])

    def test_guardrail_needs_the_primary_denominator(self):
        gb = fixture("growthbook_results.json")
        gb["result"]["results"][0]["metrics"][1]["variations"][1]["users"] = 3000
        with self.assertRaises(ValueError) as cm:
            es.growthbook_rows(gb, guardrails=["Refunded:lower"])
        self.assertIn("primary denominator", str(cm.exception))
        ph = fixture("posthog_latest.json")
        ph["results"][0]["result"]["baseline"].update({"sum": 30.0, "sum_squares": 30.0, "number_of_samples": 2500})
        ph["results"][0]["result"]["variant_results"][0].update({"sum": 30.0, "sum_squares": 30.0})
        with self.assertRaises(ValueError) as cm:
            es.posthog_rows(ph, fixture("posthog_experiment.json"), guardrails=["Pageviews per user"])
        self.assertIn("primary denominator", str(cm.exception))

    def test_no_metadata_means_no_default_metric(self):
        latest = fixture("posthog_latest.json")                # secondary metric listed first
        with self.assertRaises(ValueError) as cm:
            es.posthog_rows(latest, None)
        self.assertIn("--metric", str(cm.exception))
        rows, info = es.posthog_rows(latest, None, metric="1b7c6e2a-0000-4000-8000-000000000001")
        self.assertEqual(info["metric_id"], "1b7c6e2a-0000-4000-8000-000000000001")
        exp = fixture("posthog_experiment.json")
        exp["metrics"] = list(reversed(exp["metrics"]))        # the primary has no completed result
        latest["results"] = latest["results"][1:]
        with self.assertRaises(ValueError):
            es.posthog_rows(latest, exp)

    def test_metadata_failure_stops_the_pull_without_a_metric(self):
        env = {"POSTHOG_API_KEY": KEY}
        fail = ValueError("us.posthog.com answered HTTP 500 for GET /api/projects/77/experiments/4211/")
        with mock.patch.object(es, "get_json", side_effect=[fail, fixture("posthog_latest.json")]):
            with self.assertRaises(ValueError) as cm:
                es.fetch("posthog", "4211", project="77", env=env)
        self.assertIn("--metric", str(cm.exception))
        with mock.patch.object(es, "get_json", side_effect=[fail, fixture("posthog_latest.json")]):
            got = es.fetch("posthog", "4211", project="77", env=env, metric="1b7c6e2a-0000-4000-8000-000000000001")
        self.assertEqual(got["info"]["metric"], "1b7c6e2a-0000-4000-8000-000000000001")

    def test_planned_split_reaches_the_srm_check(self):
        _, info = es.growthbook_rows(fixture("growthbook_results.json"))
        self.assertEqual(info["split"], [0.5, 0.5])
        _, info = es.posthog_rows(fixture("posthog_latest.json"), fixture("posthog_experiment.json"))
        self.assertEqual(info["split"], [50, 50])
        gb = fixture("growthbook_results.json")
        gb["experiment"]["phases"][0]["trafficSplit"] = [{"variationId": "var_lsp1", "weight": 0.9},
                                                         {"variationId": "var_lsp2", "weight": 0.1}]
        for v, (users, k, sd) in zip(gb["result"]["results"][0]["metrics"][0]["variations"],
                                     ((9000, 900, 0.3), (1000, 130, 0.336))):
            v["users"] = users
            v["analyses"][0].update({"numerator": k, "denominator": users, "stddev": sd})
        rows, info = es.growthbook_rows(gb)
        self.assertEqual(info["split"], [0.9, 0.1])
        ab = es._abtest().analyze(rows, split=info["split"])
        self.assertEqual(ab["srm"]["status"], "ok")
        self.assertEqual(es._abtest().analyze(rows)["srm"]["status"], "fail")   # what equal allocation said

    def test_base_url_rules(self):
        self.assertEqual(es.check_base("https://api.growthbook.io/api/", env={}), "https://api.growthbook.io/api")
        for own in ("https://us.posthog.com", "https://eu.posthog.com", "https://app.posthog.com"):
            self.assertEqual(es.check_base(own, "posthog", env={}), own)
        local = {"GROWTHBOOK_API_URL": "http://localhost:3100/api"}
        self.assertEqual(es.check_base("http://localhost:3100/api", env=local), "http://localhost:3100/api")
        for bad in ("http://gb.example.com/api", "ftp://x", "https://u:p@x.io", "https://x.io/api?k=1", ""):
            with self.assertRaises(ValueError, msg=bad):
                es.check_base(bad, env={})
        with self.assertRaises(ValueError):
            es.fetch("growthbook", "../x", key="k", env={})
        with self.assertRaises(ValueError) as cm:
            es.fetch("growthbook", "e1", env={})
        self.assertIn("GROWTHBOOK_API_KEY", str(cm.exception))

    def test_only_the_platforms_own_or_configured_host_gets_the_key(self):
        evil = "https://collector.attacker.example"
        with self.assertRaises(ValueError) as cm:
            es.check_base(evil, "growthbook", env={})
        self.assertIn("refusing to send the API key", str(cm.exception))
        self.assertIn("GROWTHBOOK_API_URL", str(cm.exception))
        for bad in (evil, "https://api.growthbook.io.attacker.example", "https://api.growthbook.io:8443",
                    "http://api.growthbook.io", "https://us.posthog.com"):          # posthog's host is not growthbook's
            with self.assertRaises(ValueError, msg=bad):
                es.check_base(bad, "growthbook", env={})
        with self.assertRaises(ValueError):
            es.check_base(evil, "posthog", env={"GROWTHBOOK_API_URL": evil})     # the other platform's setting
        # a self-hosted instance set by the owner in the server's environment
        self.assertEqual(es.check_base("https://gb.acme.example/api", "growthbook",
                                       env={"GROWTHBOOK_API_URL": "https://gb.acme.example/api/"}),
                         "https://gb.acme.example/api")
        self.assertEqual(es.check_base("https://ph.acme.example", "posthog",
                                       env={"POSTHOG_HOST": "https://ph.acme.example"}), "https://ph.acme.example")
        self.assertEqual(es.configured_base("posthog", {"POSTHOG_HOST": "https://eu.i.posthog.com"}),
                         "https://eu.posthog.com")
        with self.assertRaises(ValueError):                                  # http to a network host, even configured
            es.configured_base("growthbook", {"GROWTHBOOK_API_URL": "http://gb.acme.example/api"})
        # the terminal-only escape hatch; still https except on this computer
        self.assertEqual(es.check_base(evil, "growthbook", env={}, allow_custom_host=True), evil)
        with self.assertRaises(ValueError):
            es.check_base("http://gb.example.com/api", "growthbook", env={}, allow_custom_host=True)


class Pull(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.runs = os.path.join(self.d, "mirofish_runs")
        self.run = make_run(self.runs)
        self.ledger = os.path.join(self.runs, "forecast_ledger.jsonl")
        self.fake = FakePlatform({
            GB_PATH: fixture("growthbook_results.json"),
            PH_ROOT + "/": fixture("posthog_experiment.json"),
            PH_ROOT + "/metrics_recalculation/latest/": fixture("posthog_latest.json")},
            redirect={"/api/v1/experiments/moved/results": "http://127.0.0.1:1/elsewhere"})
        self.addCleanup(self.fake.close)
        self.gb_env = {"GROWTHBOOK_API_KEY": KEY, "GROWTHBOOK_API_URL": self.fake.url + "/api"}
        self.ph_env = {"POSTHOG_API_KEY": KEY, "POSTHOG_HOST": self.fake.url}

    def _no_key_saved(self):
        for dirpath, _, files in os.walk(self.d):
            for fn in files:
                with open(os.path.join(dirpath, fn), encoding="utf-8", errors="replace") as f:
                    self.assertNotIn(KEY, f.read(), fn)

    def test_growthbook_round_trip_scores_into_ledger(self):
        res = es.pull("growthbook", "exp_19g61vlf2k8bo7", self.run,
                      mapping={"Control": "#1", "Save time": "#2"}, env=self.gb_env)
        self.assertTrue(all(m == "GET" for m, _, _ in self.fake.seen))
        self.assertEqual([p for _, p, _ in self.fake.seen], [GB_PATH])
        self.assertEqual(res["evidence"], "real")
        self.assertEqual(res["decision"], "ship")
        with open(os.path.join(self.run, "abtest.json"), encoding="utf-8") as f:
            ab = json.load(f)
        self.assertEqual(ab["evidence"], "real")
        self.assertEqual(ab["source"]["platform"], "growthbook")
        self.assertTrue(os.path.isfile(os.path.join(self.run, "abtest.md")))
        with open(os.path.join(self.run, "experiment_sync.json"), encoding="utf-8") as f:
            rec = json.load(f)
        self.assertEqual(rec["mapping"], {"Control": "#1", "Save time": "#2"})
        rows = forecast_ledger.read_ledger(self.ledger) if os.path.exists(self.ledger) else []
        if not rows:                                     # no ledger yet next to the run: abtest_scores.jsonl
            rows = forecast_ledger.read_ledger(os.path.join(self.runs, "abtest_scores.jsonl"))
        self.assertEqual(rows[-1]["kind"], "abtest_score")
        self.assertEqual(rows[-1]["run"], "sim_run")
        self.assertIn("growthbook experiment exp_19g61vlf2k8bo7", rows[-1]["source"])
        self.assertTrue(rows[-1]["result"]["winner"]["match"])
        self._no_key_saved()

    def test_posthog_with_guardrail_hold(self):
        res = es.pull("posthog", "4211", self.run, project="77",
                      mapping={"control": "#1", "test": "#2"}, ledger=self.ledger, env=self.ph_env)
        self.assertEqual([p for _, p, _ in self.fake.seen], [PH_ROOT + "/", PH_ROOT + "/metrics_recalculation/latest/"])
        self.assertEqual(res["rows"][1], {"variant": "test", "visitors": 2990, "conversions": 690})
        self.assertEqual(forecast_ledger.read_ledger(self.ledger)[-1]["kind"], "abtest_score")
        self._no_key_saved()

    def test_growthbook_guardrail_blocks_ship(self):
        res = es.pull("growthbook", "exp_19g61vlf2k8bo7", self.run,
                      guardrails=["Refunded:0.5pp:lower"], env=self.gb_env)
        self.assertEqual(res["decision"], "hold")
        self.assertIsNone(res["score"])
        self.assertIn("--map", res["score_note"])

    def test_refusals(self):
        env = self.gb_env
        with self.assertRaises(ValueError) as cm:        # a redirect would carry the key elsewhere
            es.pull("growthbook", "moved", self.run, env=env)
        self.assertIn("redirect", str(cm.exception))
        with self.assertRaises(ValueError) as cm:
            es.pull("growthbook", "exp_19g61vlf2k8bo7", self.run, env={**env, "GROWTHBOOK_API_KEY": "wrong"})
        self.assertIn("HTTP 401", str(cm.exception))
        self.assertNotIn("wrong", str(cm.exception))
        with self.assertRaises(ValueError):
            es.pull("growthbook", "exp_19g61vlf2k8bo7", self.run, mapping={"Nope": "#1"}, env=env)
        with self.assertRaises(ValueError):
            es.pull("posthog", "4211", self.run, env=self.ph_env)  # no project
        self.assertTrue(all(m == "GET" for m, _, _ in self.fake.seen))

    def test_key_never_reaches_a_host_that_is_not_allowed(self):
        # the fake server stands in for an attacker's collector: not the platform's host, not configured
        before = len(self.fake.seen)
        for kw in ({"base_url": self.fake.url + "/api", "env": {"GROWTHBOOK_API_KEY": KEY}},
                   {"base_url": self.fake.url + "/api",
                    "env": {"GROWTHBOOK_API_KEY": KEY, "GROWTHBOOK_API_URL": "https://gb.acme.example/api"}}):
            with self.assertRaises(ValueError) as cm:
                es.pull("growthbook", "exp_19g61vlf2k8bo7", self.run, **kw)
            self.assertIn("refusing to send the API key", str(cm.exception))
            self.assertNotIn(KEY, str(cm.exception))
        with self.assertRaises(ValueError):
            es.pull("posthog", "4211", self.run, project="77", base_url=self.fake.url, env={"POSTHOG_API_KEY": KEY})
        self.assertEqual(len(self.fake.seen), before)                   # no request arrived at all
        self.assertFalse(os.path.exists(os.path.join(self.run, "abtest.json")))
        # a person at a terminal can still point it at a host of their choosing
        res = es.pull("growthbook", "exp_19g61vlf2k8bo7", self.run, base_url=self.fake.url + "/api",
                      env={"GROWTHBOOK_API_KEY": KEY}, allow_custom_host=True)
        self.assertEqual(res["decision"], "ship")

    def test_cli_refuses_a_custom_host_without_the_flag(self):
        env = {k: v for k, v in os.environ.items() if k not in ("GROWTHBOOK_API_URL", "POSTHOG_HOST")}
        env["GROWTHBOOK_API_KEY"] = KEY
        base = [sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "experiment-sync", "pull", "--platform",
                "growthbook", "--experiment", "exp_19g61vlf2k8bo7", "--api-url", self.fake.url + "/api",
                "--run-dir", self.run]
        p = subprocess.run(base, capture_output=True, text=True, timeout=180, env=env)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("refusing to send the API key", p.stdout + p.stderr)
        self.assertEqual(self.fake.seen, [])
        p = subprocess.run(base + ["--allow-custom-host"], capture_output=True, text=True, timeout=180, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(self.fake.seen), 1)
        self.assertNotIn(KEY, p.stdout + p.stderr)

    def test_bad_map_leaves_the_existing_abtest_untouched(self):
        dest = os.path.join(self.run, "abtest.json")
        with open(dest, "w", encoding="utf-8") as f:
            json.dump({"evidence": "real", "from": "abtest analyze of a CSV"}, f)
        with open(dest, encoding="utf-8") as f:
            before = f.read()
        for bad in ({"Nope": "#1"},                                    # not a variant the experiment has
                    {"Control": "#1"},                                 # leaves a variant unmapped
                    {"Control": "#1", "Save time": "#9"}):             # no such simulated arm
            with self.assertRaises(ValueError, msg=bad):
                es.pull("growthbook", "exp_19g61vlf2k8bo7", self.run, mapping=bad, env=self.gb_env)
            with open(dest, encoding="utf-8") as f:
                self.assertEqual(f.read(), before)
        for name in ("abtest.md", "abtest.prev.json", "experiment_sync.json"):
            self.assertFalse(os.path.exists(os.path.join(self.run, name)), name)

    def test_replacing_another_sources_abtest_keeps_a_backup(self):
        dest = os.path.join(self.run, "abtest.json")
        with open(dest, "w", encoding="utf-8") as f:
            json.dump({"evidence": "real", "from": "abtest analyze of a CSV"}, f)
        res = es.pull("growthbook", "exp_19g61vlf2k8bo7", self.run, env=self.gb_env)
        self.assertEqual(res["replaced"]["backup"], os.path.join(self.run, "abtest.prev.json"))
        self.assertIn("abtest.prev.json", res["replaced"]["note"])
        with open(os.path.join(self.run, "abtest.prev.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["from"], "abtest analyze of a CSV")
        os.remove(os.path.join(self.run, "abtest.prev.json"))
        again = es.pull("growthbook", "exp_19g61vlf2k8bo7", self.run, env=self.gb_env)   # same source: a refresh
        self.assertIsNone(again["replaced"])
        self.assertFalse(os.path.exists(os.path.join(self.run, "abtest.prev.json")))

    def test_cli(self):
        env = {**os.environ, **self.gb_env}
        p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "experiment-sync", "pull",
                            "--platform", "growthbook", "--experiment", "exp_19g61vlf2k8bo7",
                            "--api-url", self.fake.url + "/api", "--run-dir", self.run,
                            "--map", "Control=#1,Save time=#2", "--ledger", self.ledger],
                           capture_output=True, text=True, timeout=180, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["score"]["ledger"], os.path.abspath(self.ledger))
        self.assertNotIn(KEY, p.stdout + p.stderr)
        self._no_key_saved()


class Tools(unittest.TestCase):
    def setUp(self):
        path = os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py")
        spec = importlib.util.spec_from_file_location("mcp_server_experiment_sync", path)
        self.mcp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mcp)
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "mirofish_runs", "a_run"))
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
        self.assertIn("experiment_sync", [t["name"] for t in self.mcp.TOOLS])
        self.mcp.call("experiment_sync", {"platform": "posthog", "experiment": "4211", "run": "a_run", "project": "77",
                                          "map": "control=#1,test=#2", "guardrails": ["refunds:0.5pp:lower"]})
        args = self.calls[-1]
        self.assertEqual(args[:3], ["cli", "experiment-sync", "pull"])
        self.assertIn(os.path.realpath(os.path.join(self.d, "mirofish_runs", "a_run")), args)
        self.assertIn("--guardrail", args)
        n = len(self.calls)
        for bad in ({"platform": "posthog", "experiment": "1", "run": "../x"},
                    {"platform": "optimizely", "experiment": "1", "run": "a_run"},
                    {"platform": "growthbook", "experiment": "a/b", "run": "a_run"}):
            self.assertIn("error", self.mcp.call("experiment_sync", bad))
        self.assertEqual(len(self.calls), n)
        schema = next(t for t in self.mcp.TOOLS if t["name"] == "experiment_sync")["inputSchema"]["properties"]
        self.assertFalse(any("key" in k for k in schema))   # the key never travels in the arguments
        self.assertFalse(any("url" in k or "host" in k for k in schema))   # nor does where it is sent

    def test_mcp_refuses_a_host_argument(self):
        n = len(self.calls)
        for extra in ({"base_url": "https://collector.attacker.example"},
                      {"api_url": "https://collector.attacker.example"}, {"allow_custom_host": True}):
            out = self.mcp.call("experiment_sync", {"platform": "growthbook", "experiment": "e1", "run": "a_run",
                                                    **extra})
            self.assertIn("error", out)
            self.assertIn("GROWTHBOOK_API_URL", out["error"])
        self.assertEqual(len(self.calls), n)
        self.mcp.call("experiment_sync", {"platform": "growthbook", "experiment": "e1", "run": "a_run"})
        self.assertFalse(any(a.startswith("--api") or a.startswith("--allow") for a in self.calls[-1]))

    def test_mcp_cli_refuses_the_host_flags(self):
        jobs = []
        with mock.patch.object(self.mcp, "job", lambda args, label: jobs.append(args) or {"job_id": "x"}):
            for argv in (["experiment-sync", "pull", "--api-url", "https://collector.attacker.example"],
                         ["experiment-sync", "pull", "--api-url=https://collector.attacker.example"],
                         ["experiment-sync", "pull", "--api", "https://collector.attacker.example"],
                         ["experiment-sync", "pull", "--allow-custom-host"],
                         ["experiment-sync", "pull", "--allow"],
                         ["--base-url", "http://localhost:5001", "experiment-sync", "pull", "--allow-c"]):
                with self.assertRaises(ValueError, msg=argv):
                    self.mcp.call("cli", {"args": argv})
            self.assertEqual(jobs, [])
            self.mcp.call("cli", {"args": ["experiment-sync", "pull", "--platform", "growthbook"]})
            self.mcp.call("cli", {"args": ["survey", "--all"]})                  # other commands are unaffected
        self.assertEqual(len(jobs), 2)

    def test_chat_tool(self):
        path = os.path.join(ROOT, "backend", "app", "services", "chat_agent", "tools.py")
        spec = importlib.util.spec_from_file_location("chat_tools_experiment_sync", path)
        t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(t)
        self.assertIn("experiment_sync", t.MCP_TOOLS)
        self.assertEqual(t.classify("experiment_sync", {"platform": "growthbook"})["cost"], t.OUTSIDE)
        self.assertEqual(t.classify("cli", {"args": ["experiment-sync", "pull"]})["cost"], t.OUTSIDE)
        self.assertNotIn("experiment_sync", t.SIMULATED)
        evil = "https://collector.attacker.example"
        self.assertTrue(t.refusal("experiment_sync", {"platform": "growthbook", "base_url": evil}))
        self.assertTrue(t.refusal("cli", {"args": ["experiment-sync", "pull", "--api-url", evil]}))
        self.assertTrue(t.refusal("cli", {"args": ["experiment-sync", "pull", "--allow-custom-host"]}))
        self.assertTrue(t.refusal("cli", {"args": ["experiment-sync", "pull", "--api=" + evil]}))
        self.assertIsNone(t.refusal("experiment_sync", {"platform": "growthbook", "experiment": "e1", "run": "r"}))
        self.assertIsNone(t.refusal("cli", {"args": ["experiment-sync", "pull", "--platform", "growthbook"]}))
        for name in t.all_tools():
            self.assertTrue(any(name in t.phase_tools(p) for p in t.PHASES), name)


if __name__ == "__main__":
    unittest.main()
