"""Old finished MCP job files are pruned at start; running jobs keep their files."""

import importlib.util
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SERVER = Path(__file__).resolve().parent.parent / "plugin/skills/market-mirror/scripts/mcp_server.py"


def _load_server():
    spec = importlib.util.spec_from_file_location("mcp_server_under_test", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class JobRetentionTest(unittest.TestCase):
    def setUp(self):
        self.server = _load_server()
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"HOME": self.tmp.name}, clear=False)
        self.env.start()
        self.jobs = Path(self.tmp.name) / ".market-mirror" / "jobs"
        self.jobs.mkdir(parents=True)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _job(self, jid, status, finished):
        meta = {"id": jid, "status": status, "started": finished - 1, "finished": finished}
        (self.jobs / f"{jid}.json").write_text(json.dumps(meta), encoding="utf-8")
        for ext in ("log", "out"):
            (self.jobs / f"{jid}.{ext}").write_text("x", encoding="utf-8")

    def _exists(self, jid):
        return (self.jobs / f"{jid}.json").exists()

    def test_prunes_only_old_finished_jobs(self):
        now = time.time()
        old = now - 31 * 86400
        self._job("aaaaaaaaaa", "done", old)
        self._job("bbbbbbbbbb", "failed", old)
        self._job("cccccccccc", "running", old)
        self._job("dddddddddd", "done", now - 86400)
        removed = self.server.prune_jobs(days=30, now=now)
        self.assertEqual(sorted(removed), ["aaaaaaaaaa", "bbbbbbbbbb"])
        self.assertFalse(self._exists("aaaaaaaaaa"))
        self.assertFalse((self.jobs / "aaaaaaaaaa.log").exists())
        self.assertFalse((self.jobs / "aaaaaaaaaa.out").exists())
        self.assertTrue(self._exists("cccccccccc"))
        self.assertTrue((self.jobs / "cccccccccc.log").exists())
        self.assertTrue(self._exists("dddddddddd"))

    def test_retention_setting_is_read_from_env(self):
        now = time.time()
        self._job("eeeeeeeeee", "done", now - 2 * 86400)
        with mock.patch.dict(os.environ, {"MARKET_MIRROR_JOB_RETENTION_DAYS": "1"}):
            self.assertEqual(self.server.prune_jobs(now=now), ["eeeeeeeeee"])

    def test_invalid_setting_falls_back_to_default(self):
        with mock.patch.dict(os.environ, {"MARKET_MIRROR_JOB_RETENTION_DAYS": "soon"}):
            self.assertEqual(self.server.job_retention_days(), 30.0)


if __name__ == "__main__":
    unittest.main()
