"""MCP server: run files as resources, the dashboard as an MCP Apps UI resource, recipe prompts, and refusals."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
MCP = os.path.abspath(os.path.join(HERE, "..", "..", "..", "plugin", "skills", "market-mirror", "scripts", "mcp_server.py"))


def call(msgs, home):
    p = subprocess.run([sys.executable, MCP], input="\n".join(json.dumps(m) for m in msgs) + "\n",
                       capture_output=True, text=True, timeout=120, env={**os.environ, "MARKET_MIRROR_HOME": home})
    return {m["id"]: m for m in map(json.loads, p.stdout.splitlines()) if "id" in m}


class Resources(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        run = os.path.join(self.home, "mirofish_runs", "demo")
        os.makedirs(run)
        for f, text in (("dashboard.html", "<html>demo dashboard</html>"), ("summary.json", json.dumps({"decision": {"decision": "iterate"}})),
                        ("market_report.md", "# Report"), ("secret.txt", "nope")):
            with open(os.path.join(run, f), "w", encoding="utf-8") as fh:
                fh.write(text)

    def rpc(self, i, method, params=None):
        return {"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}

    def test_capabilities_resources_and_ui(self):
        out = call([self.rpc(1, "initialize", {"protocolVersion": "2025-06-18"}), self.rpc(2, "resources/list"),
                    self.rpc(3, "resources/read", {"uri": "marketmirror://runs/demo/summary.json"}),
                    self.rpc(4, "resources/read", {"uri": "ui://market-mirror/dashboard"}),
                    self.rpc(5, "resources/read", {"uri": "marketmirror://runs/demo/secret.txt"}),
                    self.rpc(6, "resources/read", {"uri": "marketmirror://runs/../demo/summary.json"}),
                    self.rpc(7, "resources/templates/list"), self.rpc(8, "tools/list")], self.home)
        self.assertEqual(set(out[1]["result"]["capabilities"]), {"tools", "resources", "prompts"})
        uris = [r["uri"] for r in out[2]["result"]["resources"]]
        self.assertIn("ui://market-mirror/dashboard", uris)
        self.assertIn("marketmirror://runs/demo/dashboard.html", uris)
        self.assertNotIn("marketmirror://runs/demo/secret.txt", uris)
        self.assertIn("iterate", out[3]["result"]["contents"][0]["text"])
        ui = out[4]["result"]["contents"][0]
        self.assertEqual(ui["mimeType"], "text/html;profile=mcp-app")
        self.assertIn("demo dashboard", ui["text"])
        self.assertEqual(out[5]["error"]["code"], -32602)
        self.assertEqual(out[6]["error"]["code"], -32602)
        self.assertIn("{run}", out[7]["result"]["resourceTemplates"][0]["uriTemplate"])
        res_tool = next(t for t in out[8]["result"]["tools"] if t["name"] == "results")
        self.assertEqual(res_tool["_meta"]["ui"]["resourceUri"], "ui://market-mirror/dashboard")

    def test_results_links_resources(self):
        out = call([self.rpc(1, "tools/call", {"name": "results", "arguments": {"run": "demo"}})], self.home)
        res = out[1]["result"]["structuredContent"]
        self.assertEqual(res["resources"]["market_report.md"], "marketmirror://runs/demo/market_report.md")

    def test_list_runs_structured_content_is_object(self):
        out = call([self.rpc(1, "tools/call", {"name": "list_runs", "arguments": {}})], self.home)
        result = out[1]["result"]
        self.assertFalse(result["isError"])
        text_runs = json.loads(result["content"][0]["text"])
        self.assertIsInstance(text_runs, list)
        self.assertEqual(len(text_runs), 1)
        self.assertEqual(text_runs[0]["run"], "demo")
        self.assertEqual(text_runs[0]["decision"], "iterate")
        structured = result["structuredContent"]
        self.assertIsInstance(structured, dict)
        self.assertEqual(structured, {"items": text_runs})

        empty_home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty_home, True)
        empty_out = call([self.rpc(1, "tools/call", {"name": "list_runs", "arguments": {}})], empty_home)
        empty_res = empty_out[1]["result"]
        self.assertEqual(json.loads(empty_res["content"][0]["text"]), [])
        self.assertIsInstance(empty_res["structuredContent"], dict)
        self.assertEqual(empty_res["structuredContent"], {"items": []})

    def test_prompts(self):
        out = call([self.rpc(1, "prompts/list"),
                    self.rpc(2, "prompts/get", {"name": "pull_real_results", "arguments": {"source": "meta_ads", "run": "demo"}}),
                    self.rpc(3, "prompts/get", {"name": "test_an_ad", "arguments": {"product": "Fitloop"}}),
                    self.rpc(4, "prompts/get", {"name": "nope"}),
                    self.rpc(5, "prompts/get", {"name": "focus_group_after_run",
                                                "arguments": {"simulation_id": "sim_x", "questions": "Why?", "segment": "Nurses"}})],
                   self.home)
        names = {p["name"] for p in out[1]["result"]["prompts"]}
        self.assertEqual(names, {"test_an_ad", "price_check", "calibrate_with_real_data", "pull_real_results", "focus_group_after_run",
                                 "test_figma_frames", "audience_from_analytics"})
        text = out[2]["result"]["messages"][0]["content"]["text"]
        self.assertIn("meta_ads", text)
        self.assertIn("paused draft", text)
        self.assertIn("actuals_import", text)
        self.assertIn("missing arguments: ads", out[3]["error"]["message"])
        self.assertEqual(out[4]["error"]["code"], -32602)
        self.assertIn("segment Nurses", out[5]["result"]["messages"][0]["content"]["text"])

    def test_figma_frames_prompt(self):
        frames = "Hero v2\nhttps://www.figma.com/design/abc/Ads?node-id=1-2"
        out = call([self.rpc(1, "prompts/list"),
                    self.rpc(2, "prompts/get", {"name": "test_figma_frames",
                                                "arguments": {"frames": frames, "platforms": "instagram, tiktok"}}),
                    self.rpc(3, "prompts/get", {"name": "test_figma_frames", "arguments": {"frames": "Hero v2"}}),
                    self.rpc(4, "prompts/get", {"name": "test_figma_frames", "arguments": {"platforms": "x"}})],
                   self.home)
        prompt = next(p for p in out[1]["result"]["prompts"] if p["name"] == "test_figma_frames")
        self.assertEqual([(a["name"], a["required"]) for a in prompt["arguments"]], [("frames", True), ("platforms", False)])
        text = out[2]["result"]["messages"][0]["content"]["text"]
        self.assertIn(frames, text)
        self.assertIn("(instagram, tiktok)", text)
        self.assertIn("creatives.json", text)
        self.assertIn("`image`", text)
        self.assertIn("Never edit the Figma file", text)
        self.assertIn("never copy them into these fields", text)
        self.assertIn("absolute path of that `creatives.json`", text)
        # Asking before creative_check's vision calls, and creative_check before the market_test is proposed.
        self.assertLess(text.index("wait for my OK"), text.index("then run it"))
        self.assertLess(text.index("creative_check"), text.index("market_test"))
        self.assertIn("the platforms the product's buyers use", out[3]["result"]["messages"][0]["content"]["text"])
        self.assertNotIn("{", out[3]["result"]["messages"][0]["content"]["text"])
        self.assertIn("missing arguments: frames", out[4]["error"]["message"])

    def test_resources_list_pages_with_cursor(self):
        for i in range(25):
            run = os.path.join(self.home, "mirofish_runs", f"run{i:02d}")
            os.makedirs(run)
            with open(os.path.join(run, "summary.json"), "w", encoding="utf-8") as fh:
                fh.write("{}")
        first = call([self.rpc(1, "resources/list")], self.home)[1]["result"]
        self.assertIn("nextCursor", first)
        self.assertIn("ui://market-mirror/dashboard", [r["uri"] for r in first["resources"]])
        # A run changes between the two pages: it must keep its place and nothing may repeat or go missing.
        with open(os.path.join(self.home, "mirofish_runs", "run00", "summary.json"), "w", encoding="utf-8") as fh:
            fh.write('{"changed": true}')
        os.makedirs(os.path.join(self.home, "mirofish_runs", "run99"))
        with open(os.path.join(self.home, "mirofish_runs", "run99", "summary.json"), "w", encoding="utf-8") as fh:
            fh.write("{}")
        out = call([self.rpc(2, "resources/list", {"cursor": first["nextCursor"]}),
                    self.rpc(3, "resources/list", {"cursor": "../x"}), self.rpc(4, "resources/list", {"cursor": 7}),
                    self.rpc(5, "resources/list", {"cursor": "run\\invalid"})],
                   self.home)
        second = out[2]["result"]
        self.assertNotIn("nextCursor", second)
        self.assertNotIn("ui://market-mirror/dashboard", [r["uri"] for r in second["resources"]])
        seen = [r["uri"] for r in first["resources"] + second["resources"] if r["uri"].endswith("/summary.json")]
        self.assertEqual(len(seen), 27)
        self.assertEqual(len(set(seen)), 27)
        self.assertEqual(out[3]["error"]["code"], -32602)
        self.assertEqual(out[4]["error"]["code"], -32602)
        self.assertEqual(out[5]["error"]["code"], -32602)

    @unittest.skipIf(os.name == "nt", "Windows does not allow backslashes in directory names")
    def test_resources_list_skips_run_names_that_cannot_be_cursors(self):
        shutil.rmtree(os.path.join(self.home, "mirofish_runs", "demo"))
        runs = os.path.join(self.home, "mirofish_runs")
        for i in range(20):
            run = os.path.join(runs, f"run{i:02d}")
            os.makedirs(run)
            with open(os.path.join(run, "summary.json"), "w", encoding="utf-8") as fh:
                fh.write("{}")
        invalid = os.path.join(runs, "run20\\invalid")
        os.makedirs(invalid)
        with open(os.path.join(invalid, "summary.json"), "w", encoding="utf-8") as fh:
            fh.write("{}")
        # Empty directories are still eligible page entries, even though they expose no resources.
        os.makedirs(os.path.join(runs, "run21-empty"))
        for i in range(22, 42):
            run = os.path.join(runs, f"run{i:02d}")
            os.makedirs(run)
            with open(os.path.join(run, "summary.json"), "w", encoding="utf-8") as fh:
                fh.write("{}")

        first = call([self.rpc(1, "resources/list")], self.home)[1]["result"]
        second = call([self.rpc(2, "resources/list", {"cursor": first["nextCursor"]})], self.home)[2]["result"]
        third = call([self.rpc(3, "resources/list", {"cursor": second["nextCursor"]})], self.home)[3]["result"]

        self.assertEqual(first["nextCursor"], "run19")
        self.assertEqual(second["nextCursor"], "run40")
        self.assertNotIn("marketmirror://runs/run20\\invalid/summary.json",
                         [resource["uri"] for resource in second["resources"]])
        self.assertEqual([r["uri"] for r in third["resources"] if r["uri"].endswith("/summary.json")],
                         ["marketmirror://runs/run41/summary.json"])


class HomeCache(unittest.TestCase):
    """In-process checks: the CLI is asked at most once, the variables are read on every call, empty answers are kept out."""

    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("mcp_server_under_test", MCP)
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        self.calls = []
        self.answers = ["/engine\n"]
        self.mod.sh = self._fake_sh
        env = {k: v for k, v in os.environ.items() if k not in ("MARKET_MIRROR_HOME", "MIROFISH_HOME")}
        patcher = unittest.mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _fake_sh(self, args, timeout=120):
        self.calls.append(list(args))
        return {"ok": True, "stdout": self.answers.pop(0) if len(self.answers) > 1 else self.answers[0], "stderr": ""}

    def test_cli_asked_once_then_kept(self):
        self.assertEqual(self.mod.home(), "/engine")
        self.assertEqual(self.mod.home(), "/engine")
        self.assertEqual(len(self.calls), 1)

    def test_env_read_each_call_without_shell(self):
        os.environ["MARKET_MIRROR_HOME"] = "/first"
        self.assertEqual(self.mod.home(), "/first")
        os.environ["MARKET_MIRROR_HOME"] = "/second"
        self.assertEqual(self.mod.home(), "/second")
        os.environ.pop("MARKET_MIRROR_HOME")
        os.environ["MIROFISH_HOME"] = "/third"
        self.assertEqual(self.mod.home(), "/third")
        self.assertEqual(self.calls, [])

    def test_empty_answer_not_kept(self):
        self.answers = ["", "/engine\n"]
        self.assertEqual(self.mod.home(), "")
        self.assertEqual(self.mod.home(), "/engine")
        self.assertEqual(self.mod.home(), "/engine")
        self.assertEqual(len(self.calls), 2)

    def test_run_names_filter_cursor_invalid_directories(self):
        with unittest.mock.patch.object(self.mod.os, "listdir", return_value=["valid", "bad\\name", "empty"]), \
                unittest.mock.patch.object(self.mod.os.path, "isdir", return_value=True):
            self.assertEqual(self.mod._run_names("/runs"), ["empty", "valid"])


if __name__ == "__main__":
    unittest.main()
