"""A 429 with Retry-After is waited out (honouring the header) and retried, also while polling, without using an error slot."""

import http.server
import io
import contextlib
import json
import os
import sys
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import mirofish  # noqa: E402


class FakeBackend(http.server.BaseHTTPRequestHandler):
    hits = 0

    def do_GET(self):
        type(self).hits += 1
        if type(self).hits == 1:
            body = json.dumps({"success": False, "error": "rate limited"}).encode()
            self.send_response(429)
            self.send_header("Retry-After", "7")
        else:
            body = json.dumps({"success": True, "data": {"status": "completed"}}).encode()
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):   # keep test output quiet
        pass


class RateLimitRetryTests(unittest.TestCase):
    def test_poll_waits_for_retry_after_on_429_and_continues(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeBackend)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        FakeBackend.hits = 0
        client = mirofish.Client(f"http://127.0.0.1:{server.server_address[1]}", token="")

        sleeps = []
        err = io.StringIO()
        with mock.patch.object(mirofish.time, "sleep", side_effect=sleeps.append), \
                contextlib.redirect_stderr(err):
            state = mirofish.poll(
                fetch=lambda: client.data("GET", "/api/sim/x"),
                is_done=lambda s: s.get("status") == "completed",
                is_failed=lambda s: False,
                describe=lambda s: str(s.get("status")),
                label="test", interval=0.01, timeout=30, max_errors=1)

        self.assertEqual(state, {"status": "completed"})
        self.assertEqual(FakeBackend.hits, 2)
        self.assertIn(7.0, sleeps)                      # waited the Retry-After value
        self.assertIn("rate limited (429)", err.getvalue())   # one progress line while waiting
        self.assertNotIn("poll error", err.getvalue())         # no error slot used

    def test_poll_does_not_wait_past_its_timeout_on_429(self):
        class AlwaysLimited(FakeBackend):
            hits = 0

            def do_GET(self):
                type(self).hits += 1
                body = json.dumps({"success": False, "error": "rate limited"}).encode()
                self.send_response(429)
                self.send_header("Retry-After", "60")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), AlwaysLimited)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        client = mirofish.Client(f"http://127.0.0.1:{server.server_address[1]}", token="")

        sleeps = []
        with mock.patch.object(mirofish.time, "sleep", side_effect=sleeps.append), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(mirofish.CLIError) as ctx:
                mirofish.poll(
                    fetch=lambda: client.data("GET", "/api/sim/x"),
                    is_done=lambda s: False,
                    is_failed=lambda s: False,
                    describe=lambda s: "running",
                    label="test", interval=0.01, timeout=5, max_errors=10)

        self.assertIn("timed out", str(ctx.exception))
        self.assertNotIn(60.0, sleeps)                  # did not sleep past the timeout
        self.assertEqual(AlwaysLimited.hits, 1)

    def test_retry_after_parsing_and_cap(self):
        self.assertEqual(mirofish.retry_after_seconds("7"), 7.0)
        self.assertEqual(mirofish.retry_after_seconds("100000"), mirofish.MAX_RATE_WAIT_S)
        self.assertEqual(mirofish.retry_after_seconds(None), mirofish.DEFAULT_RATE_WAIT_S)
        self.assertEqual(mirofish.retry_after_seconds("soon"), mirofish.DEFAULT_RATE_WAIT_S)


if __name__ == "__main__":
    unittest.main()
