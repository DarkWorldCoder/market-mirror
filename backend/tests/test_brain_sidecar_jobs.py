"""The sidecar's async job queue is bounded: a burst gets refused instead of piling up threads."""
import importlib.util
import json
import os
import threading
import time
import urllib.error
import urllib.request

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIDECAR = os.path.join(BACKEND, "brain_sidecar")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ts = _load("tribe_server_jobs_under_test", os.path.join(SIDECAR, "tribe_server.py"))


def _wait_for(predicate, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_queued_async_jobs_are_capped_and_the_next_one_is_refused():
    gate = threading.Event()

    def blocked():
        gate.wait(5)
        return {}

    jobs = ts.Jobs()
    rejected = 0
    try:
        for _ in range(20):
            try:
                jobs.submit(blocked)
            except ts.JobsFull:
                rejected += 1
        assert rejected > 0
    finally:
        gate.set()


def test_running_job_is_never_evicted_and_finished_jobs_are_trimmed():
    gate = threading.Event()

    def blocked():
        gate.wait(5)
        return {}

    jobs = ts.Jobs(keep=1, workers=2, max_queued=8)
    try:
        running = jobs.submit(blocked)
        assert _wait_for(lambda: (jobs.get(running) or {}).get("status") == "running")
        quick = [jobs.submit(lambda: {}) for _ in range(3)]
        assert _wait_for(lambda: (jobs.get(quick[-1]) or {}).get("status") == "done")
        assert jobs.get(running) == {"status": "running"}
        assert jobs.get(quick[0]) is None  # finished and past keep=1
    finally:
        gate.set()


def test_a_job_that_raises_a_base_exception_does_not_kill_the_worker():
    jobs = ts.Jobs(workers=1, max_queued=8)

    def exits():
        raise SystemExit("boom")

    first = jobs.submit(exits)
    assert _wait_for(lambda: (jobs.get(first) or {}).get("status") == "failed")
    second = jobs.submit(lambda: {"ok": 1})
    assert _wait_for(lambda: (jobs.get(second) or {}).get("status") == "done")


def test_get_evicts_finished_jobs_after_their_ttl():
    jobs = ts.Jobs(workers=1, ttl=60)
    job_id = jobs.submit(lambda: {})
    assert _wait_for(lambda: (jobs.get(job_id) or {}).get("status") == "done")

    with jobs._lock:
        jobs._finished[job_id] = time.time() - 61

    assert jobs.get(job_id) is None


class _BlockingPredictor:
    model_id = "fake"
    loaded = True

    def __init__(self, gate):
        self.gate = gate

    def device(self):
        return "cpu"

    def predict(self, kind, path):
        self.gate.wait(5)
        raise ValueError("fake predictor")


def test_http_async_predict_returns_429_when_the_queue_is_full():
    gate = threading.Event()
    server = ts.make_server("127.0.0.1", 0, predictor=_BlockingPredictor(gate),
                            atlas=lambda: ([], [], []), token="")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/predict"
    statuses = []
    try:
        for _ in range(30):
            req = urllib.request.Request(
                url, data=json.dumps({"kind": "text", "text": "hi", "async": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    statuses.append(resp.status)
            except urllib.error.HTTPError as e:
                statuses.append(e.code)
        assert 429 in statuses
        assert statuses[0] == 202
    finally:
        gate.set()
        server.shutdown()
        server.server_close()
