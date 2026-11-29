"""backtest probes /health once with a short timeout, so an offline backtest does not wait on retry sleeps (#865)."""

import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import mirofish  # noqa: E402


class _ConnError(Exception):
    pass


class _Timeout(Exception):
    pass


class _ReqError(Exception):
    pass


class _Resp:
    status_code = 200

    def __init__(self, body):
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


def _fake_init(self, base_url, timeout=60, lang="en", token=None):
    # no real session: the test must not need the requests package installed
    self.base = base_url
    self.timeout = timeout
    self.requests = types.SimpleNamespace(ConnectionError=_ConnError, Timeout=_Timeout, RequestException=_ReqError)
    self.emotions = None
    self.memory_scope = "default"
    self.session = mock.Mock()
    self.session.headers = {}


def _write_run(d):
    with open(os.path.join(d, "feed_test.json"), "w", encoding="utf-8") as f:
        json.dump({"creatives": []}, f)
    actuals = os.path.join(d, "actuals.json")
    with open(actuals, "w", encoding="utf-8") as f:
        json.dump({"observations": []}, f)
    return actuals


class BacktestHealthProbeTests(unittest.TestCase):
    def test_health_probe_is_single_attempt_with_short_timeout(self):
        sleeps = []

        def down(method, url, **kw):
            raise _ConnError("backend down")

        session = mock.Mock()
        session.request.side_effect = down

        def init_with_session(self, *a, **kw):
            _fake_init(self, *a, **kw)
            self.session = session

        with tempfile.TemporaryDirectory() as d:
            actuals = _write_run(d)
            with mock.patch.object(mirofish.Client, "__init__", init_with_session), \
                    mock.patch.object(mirofish.time, "sleep", side_effect=sleeps.append), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                # the real Client.request runs (retries, sleeps, error mapping); only the HTTP session is faked
                mirofish.main(["backtest", "--run-dir", d, "--actuals", actuals])

        health = [c for c in session.request.call_args_list if c.args[1].endswith("/health")]
        self.assertEqual(len(health), 1, "expected exactly one /health probe")
        kw = health[0].kwargs
        self.assertIn("timeout", kw, "health probe must pass an explicit timeout")
        self.assertLessEqual(kw["timeout"], 10, "health probe timeout")
        self.assertEqual(sleeps, [], "offline probe must not sleep between attempts")

    def test_online_backtest_stores_pairs_when_health_answers(self):
        calls = []

        def up(method, url, **kw):
            calls.append((method, url, kw))
            if url.endswith("/health"):
                return _Resp({"success": True, "data": {}})
            return _Resp({"success": True, "data": {"stored": 1}})

        pairs = {"pairs": [{"sim_ctr": 0.1, "real_ctr": 0.2, "creative": "a"}]}
        with tempfile.TemporaryDirectory() as d:
            actuals = _write_run(d)
            with open(actuals, "w", encoding="utf-8") as f:   # plain rows: market_cli.backtest is stubbed below
                json.dump([], f)
            session = mock.Mock()
            session.request.side_effect = up

            def init_with_session(self, *a, **kw):
                _fake_init(self, *a, **kw)
                self.session = session

            out = io.StringIO()
            with mock.patch.object(mirofish.Client, "__init__", init_with_session), \
                    mock.patch.object(mirofish.market_cli, "backtest", return_value=pairs), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                mirofish.main(["backtest", "--run-dir", d, "--actuals", actuals])

        posts = [u for m, u, _ in calls if m == "POST" and u.endswith("/api/simulation/calibration-pairs")]
        self.assertEqual(len(posts), 1, "online backtest must store the pairs once")
        self.assertEqual(json.loads(out.getvalue()).get("stored_pairs"), 1, "stored_pairs not reported")


if __name__ == "__main__":
    unittest.main()
