"""The guardrail rule (app/services/guardrail_rule.py): a real A/B test that wins on its main metric but fails a
guardrail's non-inferiority margin holds the run's decision below go, on the dashboard, in summary.json, in the market
report's executive summary and in `abtest guardrail-check`."""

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
ROOT = os.path.abspath(os.path.join(CLI_DIR, "..", ".."))


def load(name):
    path = os.path.join(ROOT, "backend", "app", "services", f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"mm_test_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


AB = load("abtest")
RULE = load("guardrail_rule")
ROWS = [{"variant": "A", "visitors": 20000, "conversions": 800, "refunds": 100},
        {"variant": "B", "visitors": 20000, "conversions": 950, "refunds": 135}]
GO = {"decision": "go", "confidence": "medium", "summary": "Signals support a small real-world test.",
      "signals": [{"name": "Buyer survey", "vote": "go", "detail": "simulated", "n": 80}], "fixes": ["Price"]}


class Rule(unittest.TestCase):
    def test_primary_win_with_failed_guardrail_is_not_go(self):
        res = AB.analyze(ROWS, guardrails=["refunds:0.1pp:lower"])
        self.assertEqual(res["verdict"]["decision"], "hold")
        h = RULE.hold(res)
        self.assertEqual(h["variant"], "B")
        self.assertEqual(h["guardrails"], ["refunds"])
        self.assertTrue(h["non_inferiority"])
        self.assertIn("refunds (margin 0.1pp) did not pass non-inferiority", h["line"])
        self.assertNotIn("—", h["line"])
        out = RULE.apply(GO, res)
        self.assertEqual(out["decision"], "iterate")
        self.assertEqual(out["capped_from"], "go")
        self.assertEqual(out["signals"][-1]["name"], RULE.SIGNAL)
        self.assertEqual(out["signals"][-1]["vote"], "iterate")
        self.assertEqual(out["fixes"][0], "Guardrail: refunds")
        self.assertEqual(GO["decision"], "go")                          # the input is not changed
        again = RULE.apply(out, res)                                     # idempotent
        self.assertEqual(len(again["signals"]), len(out["signals"]))
        self.assertEqual(again["fixes"].count("Guardrail: refunds"), 1)

    def test_no_go_stays_no_go_and_gets_the_line(self):
        res = AB.analyze(ROWS, guardrails=["refunds:0.1pp:lower"])
        out = RULE.apply({**GO, "decision": "no-go"}, res)
        self.assertEqual(out["decision"], "no-go")
        self.assertIn("guardrail_hold", out)

    def test_rule_does_not_apply(self):
        ship = AB.analyze(ROWS, guardrails=["refunds:0.5pp:lower"])   # wide margin passes: ship
        self.assertEqual(ship["verdict"]["decision"], "ship")
        self.assertIsNone(RULE.hold(ship))
        self.assertEqual(RULE.apply(GO, ship), GO)
        held = AB.analyze(ROWS, guardrails=["refunds:0.1pp:lower"])
        self.assertIsNone(RULE.hold({**held, "evidence": "simulated"}))
        self.assertIsNone(RULE.apply(None, held))
        self.assertIsNone(RULE.hold(None))

    def test_harm_without_margin_is_named_too(self):
        res = AB.analyze(ROWS, guardrails=["refunds"])
        h = RULE.hold(res)
        self.assertIn("refunds got significantly worse", h["line"])
        self.assertFalse(h["non_inferiority"])

    def test_report_cap(self):
        res = AB.analyze(ROWS, guardrails=["refunds:0.1pp:lower"])
        material = {"decision": RULE.apply(GO, res)}
        sections = {"executive_summary": {"decision": "go", "headline": "x", "bullets": ["a", "b"]}}
        RULE.cap_report(sections, material)
        self.assertEqual(sections["executive_summary"]["decision"], "iterate")
        self.assertEqual(sections["executive_summary"]["bullets"][0], material["decision"]["guardrail_hold"]["line"])
        plain = {"executive_summary": {"decision": "go", "bullets": []}}
        RULE.cap_report(plain, {"decision": GO})
        self.assertEqual(plain["executive_summary"]["decision"], "go")

    def test_market_report_calls_the_rule(self):
        with open(os.path.join(ROOT, "backend", "app", "services", "market_report.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("from .guardrail_rule import cap_report", src)
        self.assertIn("cap_report(sections, material)", src)
        self.assertIn('"guardrail_hold")', src)
        # the fact sheet applies the rule itself, so a report made before the dashboard export still holds
        self.assertIn("from .guardrail_rule import apply as apply_guardrail_rule", src)
        self.assertIn('apply_guardrail_rule(summary.get("decision") or {}, bundle.get("abtest"))', src)


class Export(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.run = os.path.join(self.d, "mirofish_runs", "held")
        shutil.copytree(os.path.join(HERE, "fixtures", "sample_run"), self.run)
        AB.save(AB.analyze(ROWS, guardrails=["refunds:0.1pp:lower"]), os.path.join(self.run, "abtest.json"))

    def test_dashboard_decision_is_capped(self):
        import exporter
        import feed_view
        with mock.patch.object(feed_view, "decision", return_value=dict(GO)):
            exporter.export_run_dir(self.run)
        with open(os.path.join(self.run, "summary.json"), encoding="utf-8") as f:
            d = json.load(f)["decision"]
        self.assertEqual(d["decision"], "iterate")
        self.assertIn("refunds", d["guardrail_hold"]["line"])
        with open(os.path.join(self.run, "dashboard.html"), encoding="utf-8") as f:
            self.assertIn("Real A/B test guardrail", f.read())

    def test_saved_go_report_is_capped_when_republished(self):
        # market_report.json was written (go) before the held abtest.json arrived
        import exporter
        import feed_view
        md = ("# Acme: market test report\n\n> Exploratory simulation.\n\n**Decision: GO.** Launch it.\n\n"
              "- Buyers liked it\n\n## What we tested\n\nAn ad.\n")
        mr = {"sections": {"executive_summary": {"decision": "go", "headline": "Launch it.",
                                                 "bullets": ["Buyers liked it"]}}, "markdown": md, "method": "llm"}
        with open(os.path.join(self.run, "market_report.json"), "w", encoding="utf-8") as f:
            json.dump(mr, f)
        with mock.patch.object(feed_view, "decision", return_value=dict(GO)):
            exporter.export_run_dir(self.run)
        with open(os.path.join(self.run, "market_report.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("**Decision: ITERATE.**", text)
        self.assertNotIn("**Decision: GO.**", text)
        self.assertLess(text.index("Not a go:"), text.index("Buyers liked it"))
        with open(os.path.join(self.run, "dashboard.html"), encoding="utf-8") as f:
            self.assertNotIn("Decision: GO", f.read())
        with open(os.path.join(self.run, "market_report.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), mr)                        # the saved report itself is left as written
        self.assertIs(RULE.cap_saved_report(mr, GO), mr)              # no hold: unchanged
        held = RULE.apply(GO, AB.analyze(ROWS, guardrails=["refunds:0.1pp:lower"]))
        capped = RULE.cap_saved_report(mr, held)
        self.assertEqual(capped["sections"]["executive_summary"]["decision"], "iterate")
        self.assertEqual(RULE.cap_saved_report(capped, held)["markdown"], capped["markdown"])   # idempotent

    def test_report_request_carries_the_abtest_before_any_export(self):
        # summary.json still says go (no export since `abtest analyze`): the report request must carry abtest.json
        # so the backend's fact sheet can apply the rule
        import exporter
        import market_cli
        with open(os.path.join(self.run, "summary.json"), "w", encoding="utf-8") as f:
            json.dump({"decision": GO}, f)
        bundle = exporter.load_run_dir(self.run)
        bundle["_run_dir"] = self.run
        keep = market_cli.compact_material(bundle)
        self.assertEqual(keep["summary"]["decision"]["decision"], "go")
        self.assertEqual(keep["abtest"]["verdict"]["decision"], "hold")
        # what market_report.compact_material does with it (the pytest test runs the real function in CI)
        capped = RULE.apply(keep["summary"]["decision"], keep["abtest"])
        self.assertEqual(capped["decision"], "iterate")
        self.assertIn("refunds", capped["guardrail_hold"]["line"])

    def test_cli_guardrail_check(self):
        with open(os.path.join(self.run, "summary.json"), "w", encoding="utf-8") as f:
            json.dump({"decision": GO}, f)
        p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "abtest", "guardrail-check",
                            "--run-dir", self.run], capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual((out["decision_before"], out["decision_after"]), ("go", "iterate"))
        self.assertEqual(out["hold"]["guardrails"], ["refunds"])
        os.remove(os.path.join(self.run, "abtest.json"))
        p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), "abtest", "guardrail-check",
                            "--run-dir", self.run], capture_output=True, text=True, timeout=120)
        self.assertIsNone(json.loads(p.stdout)["hold"])


class Tools(unittest.TestCase):
    def test_mcp_action(self):
        path = os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py")
        spec = importlib.util.spec_from_file_location("mcp_server_guardrail", path)
        mcp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mcp)
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        os.makedirs(os.path.join(d, "mirofish_runs", "a_run"))
        calls = []

        def fake_sh(args, timeout=120):
            if args == ["home"]:
                return {"ok": True, "stdout": d + "\n", "stderr": ""}
            calls.append(args)
            return {"ok": True, "stdout": json.dumps({"hold": None}), "stderr": ""}
        with mock.patch.object(mcp, "sh", fake_sh):
            mcp.call("ab_test", {"action": "guardrail_check", "run": "a_run"})
            self.assertEqual(calls[-1][:3], ["cli", "abtest", "guardrail-check"])
            with self.assertRaises(ValueError):
                mcp.call("ab_test", {"action": "guardrail_check", "run": "../x"})
        schema = next(t for t in mcp.TOOLS if t["name"] == "ab_test")["inputSchema"]["properties"]["action"]
        self.assertIn("guardrail_check", schema["enum"])

    def test_chat_tool(self):
        path = os.path.join(ROOT, "backend", "app", "services", "chat_agent", "tools.py")
        spec = importlib.util.spec_from_file_location("chat_tools_guardrail", path)
        t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(t)
        self.assertEqual(t.classify("ab_test", {"action": "guardrail_check"})["cost"], t.FREE)
        self.assertEqual(t.classify("cli", {"args": ["abtest", "guardrail-check"]})["cost"], t.FREE)


if __name__ == "__main__":
    unittest.main()
