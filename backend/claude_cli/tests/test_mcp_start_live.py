"""start_live must report an error when the live server exits during startup (for example, port 5050 is busy)."""

import importlib.util
import os
import shutil
import stat
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MCP = os.path.abspath(os.path.join(HERE, "..", "..", "..", "plugin", "skills", "market-mirror", "scripts", "mcp_server.py"))


def _load_mcp():
    spec = importlib.util.spec_from_file_location("mcp_server_under_test", MCP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class StartLiveBusyPort(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        # Stand-in for mm.sh: `mirofish.py live` exits 1 at once with the same message it prints
        # when port 5050 is taken (see serve_live in mirofish.py: "live: cannot listen on ...").
        self.fake_mm = os.path.join(self.dir, "fake_mm.sh")
        with open(self.fake_mm, "w", encoding="utf-8", newline="\n") as f:
            f.write("#!/bin/bash\n"
                    "echo 'error: live: cannot listen on 127.0.0.1:5050: [Errno 98] Address already in use. "
                    "Choose another port with --port or MIROFISH_LIVE_PORT.' >&2\n"
                    "exit 1\n")
        os.chmod(self.fake_mm, os.stat(self.fake_mm).st_mode | stat.S_IEXEC)
        self.mod = _load_mcp()
        self.mod.MM = self.fake_mm
        self.mod.LIVE.clear()

    def test_failed_start_returns_error_with_reason(self):
        result = self.mod.start_live(None)
        self.assertNotEqual(result.get("status"), "started", result)
        self.assertIn("error", result, result)
        self.assertIn("Address already in use", result["error"], result)


if __name__ == "__main__":
    unittest.main()
