"""Optional attention heatmaps: area-of-interest maths, boxes, the 3x3 grid, the PNG writer, the client against a
fake sidecar on localhost (the real server script with a fake predictor, plus a broken one), creative-check and
attention-map end to end, the vision step's boxes, the MCP tool and the chat agent's cost class. Stdlib only."""

import base64
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(CLI_DIR))
IMG = os.path.join(HERE, "fixtures", "page_tests", "home_a.png")        # a 40x30 PNG
sys.path.insert(0, CLI_DIR)

import market_cli  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sal = load("mm_saliency_t", os.path.join(ROOT, "backend", "app", "services", "saliency.py"))
srv_mod = load("mm_saliency_server_t", os.path.join(ROOT, "backend", "saliency_sidecar", "saliency_server.py"))
cv = load("mm_creative_vision_t", os.path.join(ROOT, "backend", "app", "services", "creative_vision.py"))
URI = market_cli._image_data_uri(IMG, HERE)


def hot_top_right(data):
    """Fake model: 30 x 40 map with all the weight in the top-right corner (x 30-39, y 0-9) and a little elsewhere."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return [[(10.0 if (x >= 30 and y < 10) else 0.1) for x in range(40)] for y in range(30)]


def serve(token="", predictor=hot_top_right):
    httpd = srv_mod.make_server("127.0.0.1", 0, predictor, "transalnet", token=token, grid=20)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


class Maths(unittest.TestCase):
    def test_aoi_shares(self):
        uniform = [[1 / 16] * 4 for _ in range(4)]
        out = sal.aoi_shares(uniform, {"logo": {"box": [0, 0, 0.5, 0.5], "from": "supplied"},
                                       "cta": {"box": [0, 0, 0.125, 0.25], "from": "supplied"}})
        self.assertAlmostEqual(out["logo"]["share"], 0.25)
        self.assertEqual(out["logo"]["lift"], 1.0)
        self.assertAlmostEqual(out["cta"]["share"], 1 / 32, places=3)            # half of one cell
        self.assertAlmostEqual(out["_all_boxes"]["share"], 0.25)                 # overlap counted once
        peak = [[0, 0, 0, 1.0], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]]
        out = sal.aoi_shares(peak, {"logo": {"box": [0.75, 0, 0.25, 0.25], "from": "vision model"}})
        self.assertEqual((out["logo"]["share"], out["logo"]["lift"]), (1.0, 16.0))

    def test_boxes(self):
        self.assertEqual(sal.parse_box([10, 0, 20, 15], (40, 30)), [0.25, 0.0, 0.5, 0.5])
        self.assertEqual(sal.parse_box({"x": 0.5, "y": 0.5, "w": 0.9, "h": 0.2}), [0.5, 0.5, 0.5, 0.2])   # clipped
        for bad in ([10, 0, 20, 15], [0, 0, 0, 0.2], "logo", [1, 2]):
            self.assertIsNone(sal.parse_box(bad))
        b = sal.boxes_for({"aoi": {"logo": [0, 0, 0.1, 0.1]}},
                          {"boxes": {"logo": [0.5, 0.5, 0.1, 0.1], "cta": [0.7, 0.8, 0.2, 0.1]}})
        self.assertEqual(b["logo"], {"box": [0, 0, 0.1, 0.1], "from": "supplied"})
        self.assertEqual(b["cta"]["from"], "vision model")
        self.assertNotIn("product", b)

    def test_grid_and_png(self):
        m = sal.validate_map(hot_top_right(b"\x89PNG\r\n\x1a\n"))
        g = sal.grid_shares(m)
        self.assertAlmostEqual(sum(sum(r) for r in g["shares"]), 1.0, places=3)
        self.assertEqual(g["peak"], "top-right")
        png = sal.heatmap_png(m, width=160)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(cv.dimensions("data:image/png;base64," + base64.b64encode(png).decode()), (160, 120))
        with self.assertRaises(sal.SidecarError):
            sal.validate_map([[1, 2], [3]])
        with self.assertRaises(sal.SidecarError):
            sal.validate_map([[0, 0]])

    def test_server_shaping_and_settings(self):
        m = srv_mod.shrink(srv_mod.to_rows([[hot_top_right(b"\x89PNG\r\n\x1a\n")]]), 20)
        self.assertEqual((len(m), len(m[0])), (15, 20))
        self.assertAlmostEqual(sum(sum(r) for r in m), 1.0, places=3)
        with self.assertRaises(ValueError):
            srv_mod.make_server("0.0.0.0", 0, hot_top_right, "unisal", token="")
        with self.assertRaises(ValueError):
            srv_mod.make_server("127.0.0.1", 0, hot_top_right, "spaceship")
        self.assertEqual(sal.settings({"MM_SALIENCY_URL": "http://h:1/"})["url"], "http://h:1")
        self.assertFalse(sal.enabled(sal.settings({})))
        self.assertTrue(sal.is_local("http://127.0.0.1:7861") and sal.is_local("http://app.localhost:1"))
        self.assertFalse(sal.is_local("https://my-gpu.example.com"))


class Sidecar(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_client_against_fake_sidecar(self):
        httpd, url = serve()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        cfg = sal.settings({"MM_SALIENCY_URL": url})
        self.assertEqual(sal.health(cfg)["license"], "MIT")
        res = sal.run([{"id": "a", "image": URI, "aoi": {"logo": [0.75, 0, 0.25, 0.34], "cta": [0, 0.7, 0.3, 0.3]}},
                       {"id": "b", "image": "https://example.com/x.png"}],
                      self.d, cfg, dims_of=cv.dimensions)
        self.assertEqual((res["checked"], res["skipped"], res["model"], res["license"], res["local"]),
                         (1, 1, "TranSalNet", "MIT", True))
        s = res["creatives"][0]["saliency"]
        self.assertGreater(s["aoi"]["logo"]["share"], 0.8)
        self.assertGreater(s["aoi"]["logo"]["lift"], 5)
        self.assertLess(s["aoi"]["cta"]["share"], 0.05)
        self.assertEqual(s["aoi_missing"], ["product"])
        self.assertEqual(s["grid"]["peak"], "top-right")
        self.assertTrue(os.path.isfile(s["heatmap"]))
        self.assertIn("not measure", s["label"])

    def test_browser_pages_are_refused(self):
        """A page the user visits cannot make the sidecar run the model: other origins, cross-site fetches and
        non-JSON bodies (a text/plain 'simple request') are refused before the body is read."""
        import urllib.error
        import urllib.request
        httpd, url = serve()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        body = json.dumps({"image_b64": "aGVsbG8="}).encode()

        def post(headers):
            req = urllib.request.Request(url + "/saliency", data=body, method="POST", headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code
        host = url.split("//", 1)[1]
        self.assertEqual(post({"Content-Type": "application/json", "Origin": "https://evil.example"}), 403)
        self.assertEqual(post({"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"}), 403)
        self.assertEqual(post({"Content-Type": "text/plain"}), 415)
        self.assertEqual(post({}), 415)
        # its own origin and plain JSON pass the checks (then fail on the tiny non-image body, not on origin)
        self.assertNotIn(post({"Content-Type": "application/json", "Origin": f"http://{host}"}), (403, 415))

    def test_token_and_failures(self):
        httpd, url = serve(token="secret")
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        bad = sal.run([{"id": "a", "image": URI}], self.d, sal.settings({"MM_SALIENCY_URL": url, "MM_SALIENCY_TOKEN": "nope"}))
        self.assertIn("token", bad["creatives"][0]["skipped"])
        ok = sal.run([{"id": "a", "image": URI}], self.d, sal.settings({"MM_SALIENCY_URL": url, "MM_SALIENCY_TOKEN": "secret"}))
        self.assertEqual(ok["checked"], 1)

        class Junk(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"<html>proxy</html>")

            def log_message(self, *a):
                pass
        junk = ThreadingHTTPServer(("127.0.0.1", 0), Junk)
        threading.Thread(target=junk.serve_forever, daemon=True).start()
        self.addCleanup(junk.server_close)
        self.addCleanup(junk.shutdown)
        res = sal.run([{"id": "a", "image": URI}], self.d, sal.settings({"MM_SALIENCY_URL": f"http://127.0.0.1:{junk.server_address[1]}"}))
        self.assertIn("not JSON", res["creatives"][0]["skipped"])
        down = sal.run([{"id": "a", "image": URI}], self.d, sal.settings({"MM_SALIENCY_URL": "http://127.0.0.1:9"}))
        self.assertIn("not reachable", down["creatives"][0]["skipped"])
        with self.assertRaises(sal.SidecarError):
            sal.run([], self.d, sal.settings({}))

    def test_vision_boxes(self):
        text = json.dumps({"description": "A phone", "boxes": {"logo": [0.8, 0.02, 0.15, 0.1], "product": None,
                                                                "cta": ["0.1", "0.85", 0.5, 0.5]}, "checks": {}})
        v = cv.parse(text, {"platform": "instagram", "image": URI})
        self.assertEqual(v["boxes"], {"logo": [0.8, 0.02, 0.15, 0.1], "cta": [0.1, 0.85, 0.5, 0.15]})
        self.assertNotIn("boxes", cv.parse(json.dumps({"description": "x"}), {"platform": "x", "image": URI}))
        self.assertIn('"boxes"', cv.describe_prompt({"platform": "instagram", "image": URI})[1][0]["text"])

    def test_creative_check_and_attention_map(self):
        httpd, url = serve()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        env = os.path.join(self.d, "no.env")
        open(env, "w").close()
        creatives = os.path.join(self.d, "creatives.json")
        shutil.copy(IMG, os.path.join(self.d, "ad.png"))
        with open(creatives, "w") as f:
            json.dump({"creatives": [{"id": "ad1", "platform": "instagram", "image": "ad.png"}]}, f)

        class Backend:
            def data(self, method, path, json=None, timeout=None):
                assert path == "/api/simulation/creative-check"
                return {"creatives": [{"id": "ad1", "platform": "instagram",
                                       "visual": {"description": "x", "boxes": {"logo": [0.75, 0, 0.25, 0.34]}}}],
                        "described": 1}
        with mock.patch.dict(os.environ, {"MM_SALIENCY_URL": url, "MIROFISH_ENV_FILE": env}):
            out = os.path.join(self.d, "creative_check.json")
            res = market_cli.creative_check(Backend(), lambda m: None, "@" + creatives, out)
            self.assertGreater(res["creatives"]["ad1"]["attention"]["logo"], 0.8)
            with open(out) as f:
                saved = json.load(f)
            self.assertEqual(saved["saliency"]["license"], "MIT")
            self.assertEqual(saved["creatives"][0]["saliency"]["aoi"]["logo"]["from"], "vision model")
            self.assertTrue(saved["creatives"][0]["image"].startswith("data:image/png"))
            am = market_cli.attention_map(lambda m: None, "@" + creatives, out, os.path.join(self.d, "am.json"))
            self.assertEqual((am["checked"], am["license"]), (1, "MIT"))
            self.assertGreater(am["creatives"]["ad1"]["logo"], 0.8)                # boxes reused from creative_check.json
            self.assertTrue(os.path.isdir(os.path.join(self.d, "am_heatmaps")))
        with mock.patch.dict(os.environ, {"MM_SALIENCY_URL": "", "MIROFISH_ENV_FILE": env}):
            res = market_cli.creative_check(Backend(), lambda m: None, "@" + creatives, os.path.join(self.d, "cc2.json"))
            self.assertNotIn("saliency", res)                                     # off unless the URL is set
            with self.assertRaises(ValueError):
                market_cli.attention_map(lambda m: None, "@" + creatives)


class Tools(unittest.TestCase):
    def setUp(self):
        self.mcp = load("mcp_server_sal", os.path.join(ROOT, "plugin", "skills", "market-mirror", "scripts", "mcp_server.py"))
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
        self.assertIn("attention_map", [t["name"] for t in self.mcp.TOOLS])
        self.mcp.call("attention_map", {"creatives": [{"id": "x", "image": IMG, "aoi": {"logo": [0, 0, 0.2, 0.2]}}], "run": "a_run"})
        args = self.calls[-1]
        self.assertEqual(args[:2], ["cli", "attention-map"])
        run = os.path.realpath(os.path.join(self.d, "mirofish_runs", "a_run"))
        self.assertEqual(args[args.index("--out") + 1], os.path.join(run, "attention_map.json"))
        with open(args[args.index("--creatives") + 1][1:]) as f:
            self.assertEqual(json.load(f)["creatives"][0]["image"], os.path.realpath(IMG))
        self.mcp.call("attention_map", {"creatives": [{"image": IMG}]})
        self.assertTrue(self.calls[-1][self.calls[-1].index("--out") + 1].startswith(
            os.path.realpath(os.path.join(self.d, "mirofish_runs", "attention_maps"))))
        n = len(self.calls)
        for bad in ({"creatives": [{"image": "https://x.test/a.png"}]}, {"creatives": [{"image": "rel.png"}]},
                    {"creatives": []}, {"creatives": [{"image": IMG}], "out": "/etc/a.json"},
                    {"creatives": [{"image": IMG}], "check": "rel.json"}):
            self.assertIn("error", self.mcp.call("attention_map", bad), bad)
        self.assertEqual(len(self.calls), n)

    def test_chat_tool(self):
        t = load("chat_tools_sal", os.path.join(ROOT, "backend", "app", "services", "chat_agent", "tools.py"))
        self.assertIn("attention_map", t.MCP_TOOLS)
        self.assertIn("attention_map", t.LABELS)
        self.assertTrue(any("attention_map" in t.phase_tools(p) for p in t.PHASES))
        with mock.patch.dict(os.environ, {"MM_SALIENCY_URL": "http://127.0.0.1:7861"}):
            self.assertEqual(t.classify("attention_map", {})["cost"], t.FREE)
            self.assertEqual(t.classify("cli", {"args": ["attention-map"]})["cost"], t.FREE)
            self.assertEqual(t.classify("creative_check", {"creatives": [{"image": "/a.png"}]})["notes"], [])
        with mock.patch.dict(os.environ, {"MM_SALIENCY_URL": "https://gpu.example.com"}):
            self.assertEqual(t.classify("attention_map", {})["cost"], t.OUTSIDE)
            self.assertEqual(t.classify("cli", {"args": ["attention-map"]})["cost"], t.OUTSIDE)
            cc = t.classify("creative_check", {"creatives": [{"image": "/a.png"}]})
            self.assertEqual(cc["cost"], t.SPEND)
            self.assertTrue(any("saliency" in n for n in cc["notes"]))


if __name__ == "__main__":
    unittest.main()
