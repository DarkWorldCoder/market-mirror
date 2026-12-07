"""[run-index] The CLI's index and query commands and the MCP run_query tool. Stdlib only: the run index package is
loaded by path, like the CLI does."""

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
ROOT = os.path.abspath(os.path.join(CLI_DIR, "..", ".."))


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def make_run(d, n=36):
    people = [{"agent_id": i, "name": f"P{i}", "kind": "persona", "segment": "Parents" if i % 2 else "Students",
               "country": "Kenya" if i % 3 else "India"} for i in range(1, n + 1)]
    write(os.path.join(d, "run_manifest.json"), {"title": "CLI test run"})
    write(os.path.join(d, "config.json"), {"persona_index": people})
    write(os.path.join(d, "survey.json"), {"responses": [
        {"agent_id": i, "answer": {"would_convert": "no" if i % 2 else "maybe", "objection_type": "price",
                                   "main_objection": "Too expensive for us.", "texts": {"purchase": "No, too expensive."}}}
        for i in range(1, n + 1)]})


class CliTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.run_dir = os.path.join(self.d, "runs", "cli_run")
        make_run(self.run_dir)
        self.env = {**os.environ, "MM_RUN_INDEX_DIR": os.path.join(self.d, "index")}

    def cli(self, *args):
        p = subprocess.run([sys.executable, os.path.join(CLI_DIR, "mirofish.py"), *args], capture_output=True, text=True,
                           env=self.env, timeout=120)
        return p.returncode, (json.loads(p.stdout) if p.stdout.strip().startswith("{") else p.stdout), p.stderr

    def test_index_then_reuse(self):
        code, out, _ = self.cli("index", "--run-dir", self.run_dir)
        self.assertEqual(code, 0)
        self.assertTrue(out["built"])
        self.assertEqual(out["counts"]["survey"], 36)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, ".run_index.sqlite")))
        code, out, _ = self.cli("index", "--run-dir", self.run_dir)
        self.assertFalse(out["built"])

    def test_query_spec_ask_search_and_summary(self):
        code, out, _ = self.cli("query", "--run-dir", self.run_dir, "--spec",
                                json.dumps({"source": "survey", "group_by": ["segment", "verdict"], "metric": "share"}))
        self.assertEqual(code, 0)
        self.assertEqual(out["chart"]["type"], "stacked_bar")
        code, out, _ = self.cli("query", "--run-dir", self.run_dir, "--ask", "who said no and why")
        self.assertIn("said **no**", out["message"])
        code, out, _ = self.cli("query", "--run-dir", self.run_dir, "--search", "expensive")
        self.assertTrue(out["hits"])
        code, out, _ = self.cli("query", "--run-dir", self.run_dir)
        self.assertEqual(out["verdicts"]["overall"]["n"], 36)

    def test_bad_spec_fails_cleanly(self):
        code, out, err = self.cli("query", "--run-dir", self.run_dir, "--spec", json.dumps({"source": "survey; DROP TABLE people"}))
        self.assertNotEqual(code, 0)
        self.assertIn("source must be one of", err + json.dumps(out))
        code, out, err = self.cli("query", "--run-dir", self.run_dir, "--graph", json.dumps({"pattern": "influencers", "bogus": 1}))
        self.assertNotEqual(code, 0)
        self.assertIn("--graph takes an object with", err + json.dumps(out))
        self.assertNotIn("Traceback", err)


class McpTest(unittest.TestCase):
    def setUp(self):
        path = os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py")
        spec = importlib.util.spec_from_file_location("mcp_server_run_index", path)
        self.mcp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mcp)
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "mirofish_runs", "r1"))
        self.calls = []

        def fake_sh(args, timeout=120):
            if args == ["home"]:
                return {"ok": True, "stdout": self.d + "\n", "stderr": ""}
            self.calls.append(args)
            return {"ok": True, "stdout": json.dumps({"ok": True}), "stderr": ""}
        p = mock.patch.object(self.mcp, "sh", fake_sh)
        p.start()
        self.addCleanup(p.stop)

    def test_run_query_tool(self):
        self.assertIn("run_query", [t["name"] for t in self.mcp.TOOLS])
        self.mcp.call("run_query", {"run": "r1", "ask": "who said no and why"})
        self.assertEqual(self.calls[-1][:2], ["cli", "query"])
        self.assertIn("--ask", self.calls[-1])
        self.mcp.call("run_query", {"run": "r1", "spec": {"source": "survey"}})
        self.assertEqual(json.loads(self.calls[-1][self.calls[-1].index("--spec") + 1]), {"source": "survey"})
        n = len(self.calls)
        self.assertIn("error", self.mcp.call("run_query", {"run": "r1", "ask": "x", "search": "y"}))
        self.assertIn("error", self.mcp.call("run_query", {"run": "r1", "spec": "SELECT 1"}))
        self.assertIn("error", self.mcp.call("run_query", {"run": "../../etc"}))
        self.assertEqual(len(self.calls), n)


if __name__ == "__main__":
    unittest.main()
