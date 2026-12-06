"""MCP forecast tools: forecast_lock and forecast_score appear in tools/list with input schemas, refuse bad input
before any CLI call, and a locked fixture run can be read from the ledger resource and scored."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_mcp_resources import call  # noqa: E402


class ForecastTools(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        os.makedirs(os.path.join(self.home, "mirofish_runs", "demo"))

    def rpc(self, i, method, params=None):
        return {"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}

    def test_tools_listed_with_schemas_and_refusals(self):
        out = call([self.rpc(1, "tools/list"),
                    self.rpc(2, "tools/call", {"name": "forecast_lock", "arguments": {"run": "../demo"}}),
                    self.rpc(3, "tools/call", {"name": "forecast_score", "arguments": {"run": "demo", "actual": "0.3"}})],
                   self.home)
        tools = {t["name"]: t for t in out[1]["result"]["tools"]}
        self.assertIn("forecast_lock", tools, "'forecast_lock' not found in tools/list")
        self.assertIn("forecast_score", tools, "'forecast_score' not found in tools/list")
        self.assertEqual(tools["forecast_lock"]["inputSchema"]["required"], ["run"])
        self.assertEqual(tools["forecast_score"]["inputSchema"]["required"], ["run", "actual"])
        self.assertIn("once", tools["forecast_lock"]["description"])
        self.assertIn("error", out[2]["result"]["structuredContent"], "a run outside mirofish_runs must be refused")
        self.assertIn("error", out[3]["result"]["structuredContent"], "a non-object actual must be refused")


MCP = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..",
                                   "plugin", "skills", "market-mirror", "scripts", "mcp_server.py"))
CLI = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mirofish.py"))


class ForecastRoundTrip(unittest.TestCase):
    """Lock a fixture run, read the ledger resource, score the lock: the MCP handlers call the real offline CLI
    (stdlib only, no engine setup); only the `home` and `cli` shell calls are redirected to a temp folder."""

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        run = os.path.join(self.home, "mirofish_runs", "demo")
        os.makedirs(run)
        with open(os.path.join(run, "summary.json"), "w", encoding="utf-8") as f:
            json.dump({"decision": {"decision": "iterate"},
                       "marketing": {"overall": {"expected_convert_yes": 0.04},
                                     "by_segment": [{"key": "A", "expected_convert_yes": 0.05},
                                                    {"key": "B", "expected_convert_yes": 0.02}]}}, f)
        spec = importlib.util.spec_from_file_location("mcp_server_under_test", MCP)
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        real_sh = self.mod.sh

        def fake_sh(args, timeout=120):
            if args[:1] == ["home"]:
                return {"ok": True, "stdout": self.home, "stderr": ""}
            if args[:1] == ["cli"]:
                p = subprocess.run([sys.executable, CLI, *args[1:]], capture_output=True, text=True,
                                   timeout=timeout, cwd=self.home)
                return {"ok": p.returncode == 0, "stdout": p.stdout[-20000:], "stderr": p.stderr[-6000:]}
            return real_sh(args, timeout)

        patch = mock.patch.object(self.mod, "sh", fake_sh)
        patch.start()
        self.addCleanup(patch.stop)

    def test_lock_resource_and_score(self):
        locked = self.mod.call("forecast_lock", {"run": "demo", "note": "fixture", "due": "2026-12-15"})
        self.assertEqual(locked["locked"]["run"], "demo")
        self.assertTrue(os.path.exists(os.path.join(self.home, "mirofish_runs", "demo", "forecast_lock.json")))
        with self.assertRaisesRegex(ValueError, "locked once"):
            self.mod.call("forecast_lock", {"run": "demo"})

        uris = [r["uri"] for r in self.mod.list_resources()[0]]
        self.assertIn(self.mod.FORECAST_URI, uris)
        text = self.mod.read_resource(self.mod.FORECAST_URI)["contents"][0]["text"]
        self.assertIn(locked["locked"]["id"], text)

        scored = self.mod.call("forecast_score", {"run": "demo", "source": "fixture",
                                                  "actual": {"rate": 0.03, "segment_rates": {"A": 0.06, "B": 0.01},
                                                              "decision_held": True}})
        result = scored["scored"]["result"]
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["hits"], 3)
        self.assertEqual(scored["scored"]["kind"], "score")


if __name__ == "__main__":
    unittest.main()
