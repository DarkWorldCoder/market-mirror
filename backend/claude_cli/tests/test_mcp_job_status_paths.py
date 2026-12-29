"""The MCP job_status tool reads only its own job files: ids are checked and the log / result paths are fixed by
the id, whatever a meta file says. No subprocess, model or network call."""
import importlib.util
import json
import os
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))


def load_mcp(directory="plugin"):
    path = os.path.join(ROOT, directory, "skills", "market-mirror", "scripts", "mcp_server.py")
    spec = importlib.util.spec_from_file_location("mcp_server_job_paths", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class JobStatusPaths(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        patcher = mock.patch.dict(os.environ, {"HOME": self.home.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.mcp = load_mcp()
        self.jobs = os.path.join(self.home.name, ".market-mirror", "jobs")
        os.makedirs(self.jobs)
        self.secret = os.path.join(self.home.name, "secret.txt")
        with open(self.secret, "w", encoding="utf-8") as f:
            f.write("PRIVATE-CONTENT")

    def test_job_finds_worker_through_codex_symlink(self):
        mcp = load_mcp("codex")
        with mock.patch.object(mcp.subprocess, "Popen") as popen:
            mcp.job(["market-test"], "test")
        worker = popen.call_args.args[0][1]
        self.assertEqual(os.path.basename(worker), "job_worker.py")
        self.assertTrue(os.path.isfile(worker), worker)

    def write_meta(self, job_id, **meta):
        with open(os.path.join(self.jobs, job_id + ".json"), "w", encoding="utf-8") as f:
            json.dump({"id": job_id, "label": "t", "started": 1.0, "status": "done", **meta}, f)

    def test_ids_with_dots_slashes_or_other_shapes_are_refused(self):
        outside = os.path.join(self.home.name, "evil.json")
        with open(outside, "w", encoding="utf-8") as f:
            json.dump({"label": "x", "log": self.secret, "out": self.secret, "started": 1, "status": "done"}, f)
        for bad in ("../evil", "../../evil", "a/b", "ABCDEF0123", "abc", "0123456789a", "", "..", "/etc/passwd"):
            result = self.mcp.job_status(bad)
            self.assertIn("error", result, bad)
            self.assertNotIn("PRIVATE-CONTENT", json.dumps(result))

    def test_meta_paths_outside_the_jobs_folder_are_not_read(self):
        self.write_meta("abcdef0123", log=self.secret, out=self.secret)
        result = self.mcp.job_status("abcdef0123")
        self.assertNotIn("PRIVATE-CONTENT", json.dumps(result))
        self.assertEqual(result["log_tail"], [])
        self.assertEqual(os.path.dirname(result["log_path"]), os.path.realpath(self.jobs))

    def test_a_real_job_still_reports_its_log_and_result(self):
        self.write_meta("0123456789", log=os.path.join(self.jobs, "0123456789.log"),
                        out=os.path.join(self.jobs, "0123456789.out"))
        with open(os.path.join(self.jobs, "0123456789.log"), "w", encoding="utf-8") as f:
            f.write("step 1\nstep 2\n")
        with open(os.path.join(self.jobs, "0123456789.out"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"run": "x"}) + "\n")
        result = self.mcp.job_status("0123456789")
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["log_tail"], ["step 1", "step 2"])
        self.assertEqual(result["result"], {"run": "x"})


class RunPaths(unittest.TestCase):
    """results and start_live read only run folders directly inside <home>/mirofish_runs."""

    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.mcp = load_mcp()
        self.mcp.home = lambda: self.home.name
        self.runs = os.path.join(self.home.name, "mirofish_runs")
        os.makedirs(os.path.join(self.runs, "acme"))
        with open(os.path.join(self.runs, "acme", "summary.json"), "w", encoding="utf-8") as f:
            json.dump({"decision": {"decision": "go"}}, f)
        self.outside = os.path.join(self.home.name, "private")
        os.makedirs(self.outside)
        with open(os.path.join(self.outside, "summary.json"), "w", encoding="utf-8") as f:
            json.dump({"decision": {"decision": "PRIVATE-CONTENT"}}, f)

    def test_results_refuses_names_and_paths_outside_the_runs_folder(self):
        os.symlink(self.outside, os.path.join(self.runs, "linked"))
        for bad in ("../private", "acme/../../private", self.outside, os.path.join(self.runs, "..", "private"),
                    "linked", os.path.join(self.runs, "linked"), "", "..", ".", "a\\b", self.runs):
            out = self.mcp.results(bad)
            self.assertIn("error", out, bad)
            self.assertNotIn("PRIVATE-CONTENT", json.dumps(out))

    def test_results_still_reads_a_run_by_name_or_absolute_path(self):
        self.assertEqual(self.mcp.results("acme")["decision"], {"decision": "go"})
        self.assertEqual(self.mcp.results(os.path.join(self.runs, "acme"))["decision"], {"decision": "go"})
        out = self.mcp.call("results", {"run": "acme"})
        self.assertEqual(self.mcp.LAST_RUN["run"], "acme")
        self.assertNotIn("error", out)

    def test_start_live_checks_the_run_name_before_starting(self):
        started = []

        class Proc:
            def poll(self):
                return None

        with mock.patch.object(self.mcp.subprocess, "Popen", lambda args, **k: started.append(args) or Proc()), \
                mock.patch.object(self.mcp.time, "sleep", lambda s: None):
            for bad in ("../private", self.outside, "acme/../../private"):
                self.assertIn("error", self.mcp.start_live(bad))
            self.assertEqual(started, [])
            self.assertEqual(self.mcp.start_live("acme")["status"], "started")
        self.assertEqual(started[0][-2:], ["--run-dir", os.path.realpath(os.path.join(self.runs, "acme"))])


if __name__ == "__main__":
    unittest.main()
