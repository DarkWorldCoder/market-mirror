#!/usr/bin/env python3
"""
mirofish.py - headless CLI for the MiroFish backend (Flask API on :5001).

Designed for an AI agent (Claude) with a shell: every command prints JSON to
stdout (use --pretty for indentation); progress and logs go to stderr.

Pipeline (mirrors the web UI):
  1. POST /api/graph/ontology/generate   (multipart: files, simulation_requirement, project_name)
  2. POST /api/graph/build               -> task_id; poll GET /api/graph/task/<task_id>
  3. POST /api/simulation/create         {project_id, graph_id, enable_twitter, enable_reddit}
  4. POST /api/simulation/prepare        -> task_id; poll POST /api/simulation/prepare/status
  5. POST /api/simulation/start          {simulation_id, platform, max_rounds, enable_graph_memory_update, force}
     poll GET /api/simulation/<id>/run-status until runner_status in completed|stopped|failed
  6. POST /api/report/generate           -> report_id, task_id; poll POST /api/report/generate/status
     then GET /api/report/<report_id>
  7. POST /api/report/chat / POST /api/simulation/interview (after the run)

Run `python backend/claude_cli/mirofish.py --help` for all commands.
Only the stdlib and `requests` are used (requests is imported lazily, so
`export --run-dir` works on any Python 3.9+).
"""

from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import re
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import exporter  # noqa: E402
import marketing  # noqa: E402
import market_cli  # noqa: E402
import live_view  # noqa: E402
import quota  # noqa: E402
import settle as settle_mod  # noqa: E402
import fit_check  # noqa: E402
import flattery  # noqa: E402

# Interview-based stages (survey, pitch) send this many people per call to the simulation. The simulation answers
# one call at a time and each call waits for its slowest interview, so bigger calls with every provider in them keep
# all gateways busy (40 left them idle at the tail of each call). Each interview has its own deadline
# (MM_INTERVIEW_DEADLINE_S, 540 s), so a call needs a little more than that.
INTERVIEW_BATCH = max(1, int(os.environ.get("MM_INTERVIEW_BATCH") or 120))
INTERVIEW_WAIT_S = max(60, int(os.environ.get("MM_INTERVIEW_WAIT_S") or 720))

DEFAULT_BASE_URL = os.environ.get("MIROFISH_URL", "http://localhost:5001")
TERMINAL_RUN = {"completed", "stopped", "failed"}


class CLIError(RuntimeError):
    pass


DEFAULT_PARALLEL = max(4, min(16, (os.cpu_count() or 4)))   # LLM calls in flight for profiles / feed test


PROGRESS_PATH: Optional[str] = None   # <run dir>/progress.log while a pipeline runs (the live control room tails it)


def log(msg: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", file=sys.stderr, flush=True)
    if PROGRESS_PATH:
        try:
            with open(PROGRESS_PATH, "a", encoding="utf-8") as f:
                f.write(f"[{ts}] {msg}\n")
        except OSError:
            pass


def progress_to(run_dir: Optional[str]) -> None:
    """Also write log lines to <run_dir>/progress.log (None stops it)."""
    global PROGRESS_PATH
    PROGRESS_PATH = os.path.join(run_dir, live_view.PROGRESS_FILE) if run_dir else None


# --------------------------------------------------------------------------
# HTTP client
# --------------------------------------------------------------------------

REPO_ENV_FILE = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".env"))
TOKEN_ENV_KEYS = ("MM_API_AUTH_TOKEN", "API_AUTH_TOKEN")
CLI_ENV_FILE: Optional[str] = None   # --env-file: the settings file this call reads, set in main()


def env_file_candidates(env_file: Optional[str] = None) -> List[str]:
    """The settings files the CLI reads the token from, most specific first.

    An explicit path (the --env-file option or api_token's argument) is used alone: a file the
    caller chose never falls back to another source, so a staging file without a token cannot
    send the production token. Otherwise MIROFISH_ENV_FILE comes before the repository .env,
    the order the backend uses (app/config.py).
    """
    selected = env_file or CLI_ENV_FILE
    if selected:
        return [selected]
    paths: List[str] = []
    for path in (os.environ.get("MIROFISH_ENV_FILE"), REPO_ENV_FILE):
        if path and path not in paths:
            paths.append(path)
    return paths


def dotenv_value(raw: str) -> str:
    """One .env value as python-dotenv reads it: a quoted value ends at its closing quote (backslash escapes
    the quote), an unquoted one at ' #'. A quote that never closes, or text after the closing quote, makes
    python-dotenv skip the line, so the value is empty."""
    raw = raw.strip()
    m = re.fullmatch(r'"((?:\\.|[^"\\])*)"\s*(?:#.*)?', raw)
    if m:
        return re.sub(r"\\(.)", r"\1", m.group(1))
    m = re.fullmatch(r"'((?:\\'|[^'])*)'\s*(?:#.*)?", raw)
    if m:
        return m.group(1).replace("\\'", "'")
    if raw[:1] in ("'", '"'):
        return ""
    return re.split(r"\s+#", raw, maxsplit=1)[0].strip()


def token_from_env_file(path: str) -> str:
    """MM_API_AUTH_TOKEN (or API_AUTH_TOKEN) from one env file, "" when the file has none."""
    found: Dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[len("export "):].strip()
                key, sep, value = line.partition("=")
                if sep and key.strip() in TOKEN_ENV_KEYS:
                    found[key.strip()] = dotenv_value(value)
    except OSError:
        return ""
    for key in TOKEN_ENV_KEYS:
        if found.get(key):
            return found[key]
    return ""


def check_base_url(base_url: str) -> str:
    """The backend URL without a trailing slash; CLIError unless it has an http(s) scheme and a host."""
    url = (base_url or "").strip()
    try:
        parts = urlsplit(url)
        ok = parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:   # e.g. an unclosed IPv6 bracket: http://[::1
        ok = False
    if not ok:
        raise CLIError(f"invalid base URL {url!r}: it needs an http:// or https:// scheme and a host, "
                       f"for example http://localhost:5001 (set with --base-url or MIROFISH_URL)")
    return url.rstrip("/")


def api_token(env_file: Optional[str] = None) -> str:
    """The backend API token: MM_API_AUTH_TOKEN (or API_AUTH_TOKEN) from the environment, else the settings
    file -- --env-file, then MIROFISH_ENV_FILE, then the repo .env.

    The value is only ever placed in the Authorization header; it is never logged or printed.
    """
    for key in TOKEN_ENV_KEYS:
        value = (os.environ.get(key) or "").strip()
        if value:
            return value
    for path in env_file_candidates(env_file):
        value = token_from_env_file(path)
        if value:
            return value
    return ""


MAX_RATE_WAITS = 10          # 429 responses waited out per request before the 429 is reported
MAX_RATE_WAIT_S = 60.0       # longest single wait for Retry-After, in seconds
DEFAULT_RATE_WAIT_S = 5.0    # used when Retry-After is missing or unreadable


def retry_after_seconds(value: Optional[str]) -> float:
    """Seconds to wait for a Retry-After header (delta-seconds or HTTP-date), capped at MAX_RATE_WAIT_S."""
    raw = (value or "").strip()
    try:
        seconds = float(raw)
    except ValueError:
        try:
            from email.utils import parsedate_to_datetime
            when = parsedate_to_datetime(raw)
            seconds = when.timestamp() - time.time()
        except (TypeError, ValueError, IndexError):
            return DEFAULT_RATE_WAIT_S
    if seconds != seconds:   # NaN
        return DEFAULT_RATE_WAIT_S
    return min(max(seconds, 0.0), MAX_RATE_WAIT_S)


class Client:
    def __init__(self, base_url: str, timeout: float = 60, lang: str = "en", token: Optional[str] = None):
        try:
            import requests  # noqa: F401
        except ImportError as e:  # pragma: no cover
            raise CLIError("The 'requests' package is required (run via `cd backend && uv run --no-sync python ...`)") from e
        import requests
        self.requests = requests
        self.base = check_base_url(base_url)
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers["Accept-Language"] = lang
        token = api_token() if token is None else token.strip()
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"
        self.memory_scope = "default"   # behaviour-memory scope the tests read and write ("off" disables; study cells set their own)
        self.emotions = os.environ.get("MM_EMOTIONS") or None   # off | observe | on (None = the server default, observe)

    def __repr__(self) -> str:   # never show the session headers (they carry the token)
        return f"Client(base={self.base!r})"

    def _handle(self, resp, method: str, path: str) -> Any:
        try:
            body = resp.json()
        except ValueError:
            raise CLIError(f"{method} {path} -> HTTP {resp.status_code}: {resp.text[:500]}")
        if resp.status_code >= 400 or (isinstance(body, dict) and body.get("success") is False):
            err = body.get("error") or body.get("message") if isinstance(body, dict) else body
            if resp.status_code == 401:
                err = f"{err} (set MM_API_AUTH_TOKEN in the environment or the repo .env to the backend's token)"
            raise CLIError(f"{method} {path} -> HTTP {resp.status_code}: {err}")
        return body

    def request(self, method: str, path: str, *, retries: int = 3, timeout: Optional[float] = None, **kw) -> Any:
        url = self.base + path
        last: Optional[Exception] = None
        attempt = 0
        rate_waits = 0
        while attempt < retries:
            try:
                resp = self.session.request(method, url, timeout=timeout or self.timeout, **kw)
                if resp.status_code == 429 and rate_waits < MAX_RATE_WAITS:
                    # Rate limited: wait for Retry-After and retry, without using a connection-retry slot.
                    rate_waits += 1
                    wait = retry_after_seconds(resp.headers.get("Retry-After"))
                    if _POLL_DEADLINE is not None and time.time() + wait > _POLL_DEADLINE:
                        raise RatePastDeadline(f"{method} {path}: rate limited (429), Retry-After {wait:g}s "
                                               "runs past the timeout")
                    log(f"{method} {path}: rate limited (429), waiting {wait:g}s before retrying "
                        f"({rate_waits}/{MAX_RATE_WAITS})")
                    time.sleep(wait)
                    continue
                return self._handle(resp, method, path)
            except (self.requests.ConnectionError, self.requests.Timeout) as e:
                last = e
                attempt += 1
                if attempt < retries:
                    time.sleep(2 * attempt)
            except self.requests.RequestException as e:   # bad URL, redirect loop, invalid header: retrying will not help
                raise CLIError(f"{method} {path}: request to {self.base} failed ({e})") from e
        raise CLIError(f"{method} {path}: cannot reach MiroFish backend at {self.base} ({last}). "
                       "Start it with backend/claude_cli/start_server.sh")

    def get(self, path: str, params: Optional[dict] = None, **kw) -> Any:
        return self.request("GET", path, params=params, **kw)

    def post(self, path: str, payload: Optional[dict] = None, **kw) -> Any:
        return self.request("POST", path, json=payload or {}, **kw)

    def data(self, method: str, path: str, **kw) -> Any:
        body = self.request(method, path, **kw)
        return body.get("data") if isinstance(body, dict) else body


class RatePastDeadline(CLIError):
    """A 429 whose Retry-After would wait past the active poll's timeout."""


_POLL_DEADLINE: Optional[float] = None   # set by poll() so a 429 wait cannot run past its timeout


def poll(fetch: Callable[[], Dict[str, Any]], is_done: Callable[[Dict[str, Any]], bool],
         is_failed: Callable[[Dict[str, Any]], bool], describe: Callable[[Dict[str, Any]], str],
         label: str, interval: float, timeout: float, max_errors: int = 10) -> Dict[str, Any]:
    global _POLL_DEADLINE
    previous = _POLL_DEADLINE
    _POLL_DEADLINE = time.time() + timeout
    try:
        return _poll_loop(fetch, is_done, is_failed, describe, label, interval, timeout, max_errors)
    finally:
        _POLL_DEADLINE = previous


def _poll_loop(fetch: Callable[[], Dict[str, Any]], is_done: Callable[[Dict[str, Any]], bool],
               is_failed: Callable[[Dict[str, Any]], bool], describe: Callable[[Dict[str, Any]], str],
               label: str, interval: float, timeout: float, max_errors: int) -> Dict[str, Any]:
    start = time.time()
    last_msg = None
    errors = 0
    while True:
        try:
            state = fetch()
            errors = 0
        except RatePastDeadline as e:
            raise CLIError(f"{label} timed out after {int(timeout)}s ({e}). "
                           "Re-run the step command to keep waiting; work continues server-side.")
        except CLIError as e:
            errors += 1
            log(f"{label}: poll error ({errors}/{max_errors}): {e}")
            if errors >= max_errors:
                raise
            time.sleep(interval)
            continue
        msg = describe(state)
        if msg != last_msg:
            log(f"{label}: {msg}")
            last_msg = msg
        if is_failed(state):
            raise CLIError(f"{label} failed: {state.get('error') or state.get('message') or state}")
        if is_done(state):
            return state
        if time.time() - start > timeout:
            raise CLIError(f"{label} timed out after {int(timeout)}s (last state: {msg}). "
                           "Re-run the step command to keep waiting; work continues server-side.")
        time.sleep(interval)


# --------------------------------------------------------------------------
# Steps
# --------------------------------------------------------------------------

def read_text_arg(v: Optional[str]) -> Optional[str]:
    if v and v.startswith("@"):
        with open(v[1:], "r", encoding="utf-8") as f:
            return f.read().strip()
    return v


TEXT_SEED_EXT = {"md", "txt", "markdown"}


def _seed_text(path: str) -> Tuple[Optional[str], str]:
    """(text, "") for a text seed; (None, reason) for a PDF or other non-text file, or a text file that is not UTF-8."""
    if os.path.splitext(path)[1].lower().lstrip(".") not in TEXT_SEED_EXT:
        return None, "is a PDF or other non-text file"
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read(), ""
    except (OSError, UnicodeDecodeError):
        return None, "is not readable as UTF-8 text"


def seed_warnings(paths: List[str]) -> List[str]:
    """One note per seed with contact details (counts per kind, nothing replaced) or that cannot be scanned."""
    intake = market_cli.load_service("intake")
    notes = []
    for p in paths:
        if not os.path.isfile(p):
            continue
        name = os.path.basename(p)
        text, reason = _seed_text(p)
        if text is None:
            notes.append(f"{name} {reason}, so its contents were not checked for personal data; check it by hand")
            continue
        _, counts = intake.scrub(text)
        found = {k: v for k, v in counts.items() if v}
        if found:
            detail = ", ".join(f"{n} {k}" for k, n in sorted(found.items()))
            notes.append(f"{name} contains personal data ({detail}); the text is sent to the LLM provider. "
                         "Remove it first, or use --scrub-seeds / --no-pii-check")
    return notes


def scrub_seed_copies(paths: List[str], scrub_dir: str) -> List[str]:
    """Write a cleaned copy of each text seed under scrub_dir (same file name). Refuses PDFs and unreadable files:
    they cannot be cleaned, and uploading them unchanged would defeat --scrub-seeds."""
    intake = market_cli.load_service("intake")
    cleaned = []
    for p in paths:
        if not os.path.isfile(p):
            cleaned.append(p)  # reported as not found by the upload loop
            continue
        text, reason = _seed_text(p)
        if text is None:
            raise CLIError(f"--scrub-seeds cannot clean {os.path.basename(p)}: it {reason}. "
                           "Convert it to a text file first, or drop --scrub-seeds")
        clean, _ = intake.scrub(text)
        # keep the original file name: the upload and the project name use it
        sub_dir = tempfile.mkdtemp(dir=scrub_dir)
        dst = os.path.join(sub_dir, os.path.basename(p))
        with open(dst, "w", encoding="utf-8") as f:
            f.write(clean)
        cleaned.append(dst)
    return cleaned


def step_upload(c: Client, seeds: List[str], requirement: str, name: Optional[str],
                context: Optional[str] = None, scrub_seeds: bool = False, pii_check: bool = True) -> Dict[str, Any]:
    """Upload seeds and build the ontology. Before sending, warn about contact details in text seeds
    (emails, phones, handles, links) and about seeds that cannot be scanned (PDFs). scrub_seeds uploads cleaned
    temp copies instead; pii_check=False skips the warnings."""
    scrub_dir = tempfile.mkdtemp(prefix="mm_scrub_") if scrub_seeds else None
    files = []
    handles = []
    try:
        if scrub_dir:
            seeds = scrub_seed_copies(seeds, scrub_dir)
        elif pii_check:
            for note in seed_warnings(seeds):
                log(f"warning: {note}")
        for p in seeds:
            if not os.path.isfile(p):
                raise CLIError(f"seed file not found: {p}")
            ext = os.path.splitext(p)[1].lower().lstrip(".")
            if ext not in {"pdf", "md", "txt", "markdown"}:
                raise CLIError(f"unsupported seed type '{p}' (allowed: pdf, md, txt, markdown)")
            fh = open(p, "rb")
            handles.append(fh)
            files.append(("files", (os.path.basename(p), fh)))
        form = {"simulation_requirement": requirement,
                "project_name": name or os.path.splitext(os.path.basename(seeds[0]))[0]}
        if context:
            form["additional_context"] = context
        log(f"upload: sending {len(files)} file(s); generating ontology with the LLM (can take 1-3 min)")
        data = c.data("POST", "/api/graph/ontology/generate", files=files, data=form, timeout=900, retries=1)
    finally:
        for fh in handles:
            fh.close()
        if scrub_dir:
            shutil.rmtree(scrub_dir, ignore_errors=True)
    log(f"upload: project {data.get('project_id')} - {len((data.get('ontology') or {}).get('entity_types', []))} "
        f"entity types, {len((data.get('ontology') or {}).get('edge_types', []))} relation types")
    return data


def step_build_graph(c: Client, project_id: str, wait: bool = True, timeout: float = 3600,
                     interval: float = 5, force: bool = False, chunk_size: Optional[int] = None,
                     chunk_overlap: Optional[int] = None) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"project_id": project_id}
    if force:
        payload["force"] = True
    if chunk_size:
        payload["chunk_size"] = chunk_size
    if chunk_overlap is not None:
        payload["chunk_overlap"] = chunk_overlap
    data = c.data("POST", "/api/graph/build", json=payload, timeout=120)
    task_id = data.get("task_id")
    if data.get("reused") and data.get("graph_id") and not _project_building(c, project_id):
        log(f"build-graph: reusing existing graph {data.get('graph_id')}")
        return {"project_id": project_id, "graph_id": data.get("graph_id"), "task_id": task_id, "reused": True}
    log(f"build-graph: task {task_id} started")
    if not wait:
        return data
    task = poll(lambda: c.data("GET", f"/api/graph/task/{task_id}"),
                lambda s: s.get("status") == "completed",
                lambda s: s.get("status") == "failed",
                lambda s: f"{s.get('status')} {s.get('progress', 0)}% {s.get('message', '')}",
                "build-graph", interval, timeout)
    result = task.get("result") or {}
    project = c.data("GET", f"/api/graph/project/{project_id}")
    return {"project_id": project_id, "graph_id": result.get("graph_id") or project.get("graph_id"),
            "task_id": task_id, "node_count": result.get("node_count"), "edge_count": result.get("edge_count")}


def _project_building(c: Client, project_id: str) -> bool:
    try:
        return c.data("GET", f"/api/graph/project/{project_id}").get("status") == "graph_building"
    except CLIError:
        return False


def platform_flags(platform: str) -> Dict[str, bool]:
    return {"enable_twitter": platform in ("twitter", "parallel"),
            "enable_reddit": platform in ("reddit", "parallel")}


def step_create_sim(c: Client, project_id: str, graph_id: Optional[str], platform: str) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"project_id": project_id, **platform_flags(platform)}
    if graph_id:
        payload["graph_id"] = graph_id
    data = c.data("POST", "/api/simulation/create", json=payload)
    log(f"create-sim: simulation {data.get('simulation_id')} created ({platform})")
    return data


def step_prepare(c: Client, simulation_id: str, wait: bool = True, timeout: float = 3600, interval: float = 5,
                 parallel: int = 5, entity_types: Optional[List[str]] = None, use_llm: bool = True,
                 force: bool = False, persona_spec: Optional[Dict[str, Any]] = None,
                 resume_only: bool = False) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"simulation_id": simulation_id, "use_llm_for_profiles": use_llm,
                               "parallel_profile_count": parallel, "force_regenerate": force,
                               "resume_only": resume_only}
    if entity_types:
        payload["entity_types"] = entity_types
    if persona_spec:
        payload["persona_spec"] = persona_spec
    data = c.data("POST", "/api/simulation/prepare", json=payload, timeout=300)
    if data.get("already_prepared"):
        log("prepare: already prepared")
        return data
    task_id = data.get("task_id")
    log(f"prepare: task {task_id} started, expecting {data.get('expected_entities_count')} agents "
        f"(types: {', '.join(data.get('entity_types') or [])})")
    if not wait:
        return data

    def describe(s):
        d = s.get("progress_detail") or {}
        extra = f" [{d.get('current_stage_name') or d.get('stage') or ''}]" if d else ""
        return f"{s.get('status')} {s.get('progress', 0)}%{extra} {s.get('message', '')}".strip()

    st = poll(lambda: c.data("POST", "/api/simulation/prepare/status", json={"task_id": task_id, "simulation_id": simulation_id}),
              lambda s: s.get("status") in ("completed", "ready") or bool(s.get("already_prepared")),
              lambda s: s.get("status") == "failed",
              describe, "prepare", interval, timeout)
    return {"simulation_id": simulation_id, "task_id": task_id, "status": "ready", "result": st.get("result")}


def step_start(c: Client, simulation_id: str, platform: str = "parallel", max_rounds: Optional[int] = None,
               graph_memory: bool = True, force: bool = True, wait: bool = True,
               timeout: float = 4 * 3600, interval: float = 5, herding_probe: Any = None) -> Dict[str, Any]:
    """herding_probe: None leaves simulation_config.json as it is; false turns the probe off; true, a share or
    {share, seed} turns it on (changes the run: a neutral account votes early on some posts)."""
    payload: Dict[str, Any] = {"simulation_id": simulation_id, "platform": platform,
                               "enable_graph_memory_update": graph_memory, "force": force}
    if max_rounds:
        payload["max_rounds"] = max_rounds
    if herding_probe is not None:
        payload["herding_probe"] = herding_probe
    data = c.data("POST", "/api/simulation/start", json=payload, timeout=180)
    log(f"start: runner {data.get('runner_status')} pid={data.get('process_pid')} "
        f"max_rounds={data.get('max_rounds_applied')} graph_memory={data.get('graph_memory_update_enabled')}"
        + (f" herding_probe={data.get('herding_probe')}" if "herding_probe" in data else ""))
    if not wait:
        return data
    return wait_run(c, simulation_id, timeout, interval)


def wait_run(c: Client, simulation_id: str, timeout: float, interval: float) -> Dict[str, Any]:
    def describe(s):
        return (f"{s.get('runner_status')} round {s.get('current_round', 0)}/{s.get('total_rounds', 0)} "
                f"({s.get('progress_percent', 0)}%) actions={s.get('total_actions_count', 0)} "
                f"[tw r{s.get('twitter_current_round', 0)} / rd r{s.get('reddit_current_round', 0)}]")
    return poll(lambda: c.data("GET", f"/api/simulation/{simulation_id}/run-status"),
                rounds_done,
                lambda s: s.get("runner_status") == "failed",
                describe, "run", interval, timeout)


def rounds_done(s: Dict[str, Any]) -> bool:
    """Finished when the runner says so, or when every platform logged simulation_end and none is running:
    the process stays up afterwards on purpose (interview mode), so runner_status can stay 'running'."""
    if s.get("runner_status") in ("completed", "stopped"):
        return True
    done = [s.get("twitter_completed"), s.get("reddit_completed")]
    return any(done) and not s.get("twitter_running") and not s.get("reddit_running")


def step_report(c: Client, simulation_id: str, force: bool = False, wait: bool = True,
                timeout: float = 3600, interval: float = 5) -> Dict[str, Any]:
    data = c.data("POST", "/api/report/generate", json={"simulation_id": simulation_id, "force_regenerate": force},
                  timeout=180)
    report_id = data.get("report_id")
    if data.get("already_generated"):
        log(f"report: reusing existing report {report_id} (use --force to regenerate)")
    else:
        task_id = data.get("task_id")
        log(f"report: generating {report_id} (task {task_id})")
        if not wait:
            return data
        # Poll by task_id only: passing simulation_id would short-circuit on an older completed report.
        poll(lambda: c.data("POST", "/api/report/generate/status", json={"task_id": task_id}),
             lambda s: s.get("status") == "completed",
             lambda s: s.get("status") == "failed",
             lambda s: f"{s.get('status')} {s.get('progress', 0)}% {s.get('message', '')}",
             "report", interval, timeout)
    return c.data("GET", f"/api/report/{report_id}")


# --------------------------------------------------------------------------
# Collecting artifacts for export
# --------------------------------------------------------------------------

def read_messages(v: Optional[str]) -> List[str]:
    """Messages/ads to test: text or @file. JSON list, or blocks separated by '---', or one per line."""
    text = read_text_arg(v) if v else None
    if not text:
        return []
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return [str(x).strip() for x in data if str(x).strip()]
    except ValueError:
        pass
    parts = [p.strip() for p in text.split("\n---")] if "\n---" in text else text.splitlines()
    import re as _re
    return [_re.sub(r"^\s*(\d+[.)]|[-*])\s+", "", p).strip() for p in parts if p.strip()]


def step_survey(c: Client, simulation_id: str, out_dir: str, offer: str = "", goal: str = "",
                messages: Optional[List[str]] = None, split: bool = False, currency: Optional[str] = None,
                platform: Optional[str] = None, batch: int = INTERVIEW_BATCH, wait_s: int = INTERVIEW_WAIT_S,
                limit: Optional[int] = None, ssr: bool = True, retest: int = 0,
                seed: int = 11, ssr_engine: Optional[str] = None, objection_check: bool = False,
                settle: Optional[Dict[str, Any]] = None, estimate: bool = True, benchmark: Any = None,
                flags: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Ask every simulated person the buyer survey through the interview API; save survey.json.
    benchmark: a real yes-or-maybe share (number, or {yes_maybe, source}) for the positivity-lean flag; flags:
    thresholds for the answer flags (flattery.DEFAULTS). Both are saved in survey.json and read at analysis.
    estimate: also ask, per segment, how its answers would spread (two calls per segment, survey_estimate.py), shown
    next to the per-person distribution as a second method and a margin.

    settle: {"margin": 5, "min_n": 60, "cells": "provider"|"segment"|"segment,provider"|"all"}: ask in random
    batches interleaved across cells and stop asking a cell once its would-convert shares are settled (settle.py).

    ssr: map the free-text answers to rating distributions on the backend (falls back to stated numbers).
    ssr_engine: embeddings (default, or the backend's SSR_ENGINE), jev or auto.
    objection_check: have Jev label each main objection and report agreement with the person's own tag."""
    messages = messages or []
    if split and len(messages) < 2:
        raise CLIError("--split needs at least two messages (--messages @file)")
    cfg = _try("config", lambda: c.data("GET", f"/api/simulation/{simulation_id}/config")) or {}
    sim = _try("simulation", lambda: c.data("GET", f"/api/simulation/{simulation_id}")) or {}
    if not platform:
        platform = "reddit" if sim.get("enable_reddit", True) else "twitter"
    prof = _try("profiles", lambda: c.data("GET", f"/api/simulation/{simulation_id}/profiles",
                                           params={"platform": platform})) or {}
    meta = marketing.agent_meta({"config": cfg, f"profiles_{platform}": prof.get("profiles") or []})
    people = marketing.people_ids(meta)
    if limit:
        people = people[:limit]
    if not people:
        raise CLIError("survey: no simulated people found (prepare the simulation first)")
    people = _mix_providers(people, meta)
    assigned = marketing.assign_messages(people, len(messages), seed=seed) if split else {}
    log(f"survey: asking {len(people)} people on {platform}"
        + (f", split test across {len(messages)} messages" if split else "")
        + (f", with price questions in {currency}" if currency else ""))
    responses: List[Dict[str, Any]] = []
    settler = None
    if settle is not None:
        keys = [k.strip() for k in str(settle.get("cells") or "provider").split(",") if k.strip()]
        field = {"provider": "model_provider", "segment": "segment", "country": "country"}

        def cell_of(aid):
            m = meta.get(aid) or {}
            return "|".join(str(m.get(field.get(k, k)) or "?") for k in keys) if keys != ["all"] else "all"
        settler = settle_mod.Settler(people, cell_of, margin=float(settle.get("margin") or 5),
                                     min_n=int(settle.get("min_n") or 60), seed=seed)
        log(f"survey: settle mode, cells by {'+'.join(keys)}: {', '.join(settler.cells)}")

    def chunks():
        if settler is None:
            for start in range(0, len(people), max(1, batch)):
                yield people[start:start + batch]
            return
        while not settler.done:
            nxt = settler.next_batch(max(1, batch))
            if not nxt:
                return
            yield nxt

    def ask(chunk):
        quota.wait_if_paused(log)          # don't spend batches while a model account is paused
        interviews = [{"agent_id": aid, "platform": platform,
                       "prompt": marketing.survey_prompt(offer, goal, messages, assigned.get(aid), currency, variant=aid,
                                                         feel=_wants_feel(c))}
                      for aid in chunk]
        try:
            scope = getattr(c, "memory_scope", None)
            res = c.data("POST", "/api/simulation/interview/batch",
                         json={"simulation_id": simulation_id, "interviews": interviews, "platform": platform,
                               "timeout": wait_s, **({"memory_scope": scope} if scope and scope != "off" else {}),
                               **({"emotions": c.emotions} if getattr(c, "emotions", None) else {})},
                         timeout=wait_s + 90)
            texts = marketing.interview_texts(res)
        except CLIError as e:
            log(f"survey: a batch of {len(chunk)} failed: {e}")
            texts = {}
        return texts

    for chunk in chunks():
        texts = ask(chunk)
        for aid in chunk:
            raw = texts.get(aid)
            responses.append({"agent_id": aid, "name": (meta.get(aid) or {}).get("name"),
                              "assigned_message": assigned.get(aid), "wording": marketing.wording_for(aid), "raw": raw,
                              "answer": marketing.parse_answer(raw, len(messages)) if raw else None})
            if settler is not None and responses[-1]["answer"]:
                settler.record(aid, *marketing.conv_probs(responses[-1]["answer"]))
        _try("partial survey", lambda: save_json(out_dir, "survey_partial", {"responses": responses}))
        ok = sum(1 for r in responses if r["answer"])
        line = f"survey: {len(responses)}/{len(people)} asked, {ok} usable answers"
        if settler is not None:
            st = settler.update()
            line += "; " + ", ".join(f"{c} n={v['n']} +/-{v['half_width']:g}{' settled' if v['settled'] else ''}"
                                     for c, v in sorted(st.items()))
        log(line)
    # one more ask for whoever has no usable answer (a failed batch, a timeout, a provider that was paused)
    missing = [r for r in responses if not r["answer"]]
    if missing and settler is None:
        log(f"survey: asking the {len(missing)} people without a usable answer once more")
        for start in range(0, len(missing), max(1, batch)):
            part = missing[start:start + batch]
            texts = ask([r["agent_id"] for r in part])
            for r in part:
                raw = texts.get(r["agent_id"])
                if raw:
                    r["raw"], r["answer"] = raw, marketing.parse_answer(raw, len(messages))
        log(f"survey: {sum(1 for r in responses if r['answer'])}/{len(people)} usable answers after the second ask")
    ssr_info = step_ssr(c, responses, engine=ssr_engine) if ssr else {"used": False, "reason": "disabled (--no-ssr)"}
    obj_check = step_objection_check(c, responses) if objection_check else None
    retest_info = None
    if retest:
        # test-retest reliability (the figure the persona papers report): re-ask some people "a week later"
        import random as _random
        answered = [r for r in responses if r.get("answer")]
        sample = _random.Random(seed).sample(answered, min(int(retest), len(answered)))
        again = [{"agent_id": r["agent_id"], "platform": platform,
                  "prompt": "A week has passed since a researcher last asked you about this. They ask again; answer afresh "
                            "as you feel today, without trying to remember what you said.\n\n"
                            + marketing.survey_prompt(offer, goal, messages, assigned.get(r["agent_id"]), currency,
                                                      variant=r["agent_id"] + 1, feel=_wants_feel(c))} for r in sample]
        agree = interest_close = 0
        if again:
            try:
                res = c.data("POST", "/api/simulation/interview/batch",
                             json={"simulation_id": simulation_id, "interviews": again, "platform": platform, "timeout": wait_s},
                             timeout=wait_s + 90)
                texts = marketing.interview_texts(res)
            except CLIError as e:
                log(f"survey: retest failed: {e}")
                texts = {}
            for r in sample:
                a2 = marketing.parse_answer(texts.get(r["agent_id"]), len(messages)) if texts.get(r["agent_id"]) else None
                if a2:
                    agree += int(a2.get("would_convert") == r["answer"].get("would_convert"))
                    if a2.get("interest") is not None and r["answer"].get("interest") is not None:
                        interest_close += int(abs(a2["interest"] - r["answer"]["interest"]) <= 2)
                    r["retest_answer"] = a2
        retest_info = {"n": len(sample), "agreement_pct": round(100.0 * agree / len(sample), 1) if sample else None,
                       "interest_within_2_pct": round(100.0 * interest_close / len(sample), 1) if sample else None}
        log(f"survey: retest of {len(sample)} people: {retest_info['agreement_pct']}% gave the same verdict")
    estimate_info = None
    if estimate and any(r.get("answer") for r in responses):
        estimate_info = _try("segment estimate", lambda: c.data(
            "POST", "/api/simulation/survey-estimate",
            json={"simulation_id": simulation_id, "offer": offer, "goal": goal,
                  "message": messages[0] if messages and not split and len(messages) == 1 else ""}, timeout=900))
        if estimate_info:
            log(f"survey: segment estimate for {len(estimate_info.get('by_segment') or {})} segments "
                f"({(estimate_info.get('usage') or {}).get('calls', 0)} calls)")
    scope = getattr(c, "memory_scope", None)
    if scope and scope != "off":
        _try("memory", lambda: c.data("POST", f"/api/simulation/{simulation_id}/memory", json={
            "scope": scope, **({"emotions": c.emotions} if getattr(c, "emotions", None) else {}), "survey": {"offer": offer, "responses": [{"agent_id": r["agent_id"], "answer": r.get("answer")}
                                                                    for r in responses if r.get("answer")]}}))
    say_do_info = _survey_say_do(cfg, responses, offer, seed)
    survey = {"simulation_id": simulation_id, "offer": offer, "goal": goal, "messages": messages,
              "mode": "split" if split else ("pick" if messages else "none"), "currency": currency,
              "platform": platform, "assignment_seed": seed if split else None,
              "asked_at": datetime.now().isoformat(), "ssr": ssr_info, "retest": retest_info,
              **({"settle": settler.summary(len(people))} if settler is not None else {}),
              **({"objection_check": obj_check} if obj_check else {}),
              **({"estimate": estimate_info} if estimate_info else {}),
              **({"say_do": say_do_info} if say_do_info else {}),
              **({"benchmark": benchmark} if benchmark is not None else {}),
              **({"flags": flags} if isinstance(flags, dict) and flags else {}), "responses": responses}
    save_json(out_dir, "survey", survey)
    answered = sum(1 for r in responses if r["answer"])
    if responses and not answered:
        raise RuntimeError("Survey produced no usable answers. Check provider authentication and the interview environment; diagnostic responses were saved for retry.")
    return {"survey": os.path.join(os.path.abspath(out_dir), "survey.json"), "asked": len(responses),
            "answered": answered, "ssr_rated": ssr_info.get("mapped", 0)}


def _mix_providers(people: List[int], meta: Dict[int, Dict[str, Any]]) -> List[int]:
    """People dealt round-robin by the provider that plays them, so each batch has work for every gateway instead of
    one batch waiting on one provider while the others sit idle. Order inside a provider is kept."""
    by: Dict[str, List[int]] = {}
    for aid in people:
        by.setdefault(str((meta.get(aid) or {}).get("model_provider") or ""), []).append(aid)
    if len(by) < 2:
        return people
    queues = list(by.values())
    return [q[i] for i in range(max(len(q) for q in queues)) for q in queues if i < len(q)]


def _add_counts(total: Dict[str, Any], part: Optional[Dict[str, Any]]) -> None:
    for k, v in (part or {}).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            total[k] = round(total.get(k, 0) + v, 6)
        elif isinstance(v, dict):
            _add_counts(total.setdefault(k, {}), v)


def _survey_say_do(cfg: Dict[str, Any], responses: List[Dict[str, Any]], offer: str, seed: int) -> Optional[Dict[str, Any]]:
    """Stated 'would convert' yeses next to what is left after the say-do rules on each person's decision card."""
    people = {r.get("agent_id"): r for r in (cfg or {}).get("persona_index") or [] if isinstance(r, dict)}
    rows = [{"agent_id": r["agent_id"], "stated": (r.get("answer") or {}).get("would_convert")}
            for r in responses if r.get("answer")]
    try:
        return market_cli.load_service("say_do").split(rows, people, offer=offer, seed=int(seed or 7)) or None
    except Exception as e:  # noqa: BLE001 - an extra view, never fails the survey
        log(f"survey: say-do split skipped: {e}")
        return None


def step_ssr(c: Client, responses: List[Dict[str, Any]], batch: int = 1000, engine: Optional[str] = None) -> Dict[str, Any]:
    """Semantic similarity rating (arXiv 2510.08338): the backend maps each free-text answer to a 1-5 distribution,
    by default with the local fastembed model (engine "jev": TypeSafe's Jev decision model; "auto": Jev, embeddings
    for what it did not rate). Attaches answer["ssr"]; never fails the survey. The result records the engine."""
    items = marketing.ssr_items(responses)
    if not items:
        return {"used": False, "reason": "no free-text answers"}
    results: List[Dict[str, Any]] = []
    info: Dict[str, Any] = {}
    counts: Dict[str, Any] = {}
    usage: Dict[str, Any] = {}
    methods: List[str] = []
    try:
        for start in range(0, len(items), batch):
            body = {"items": items[start:start + batch], **({"engine": engine} if engine else {})}
            info = c.data("POST", "/api/simulation/ssr", json=body, timeout=1800 if engine else 600) or {}
            results += info.get("results") or []
            _add_counts(counts, info.get("counts"))
            if isinstance(info.get("usage"), dict):
                _add_counts(usage, {k: v for k, v in info["usage"].items() if k not in ("models", "errors")})
            if info.get("method") and info["method"] not in methods:
                methods.append(info["method"])
    except CLIError as e:
        log(f"survey: free-text rating (SSR) unavailable, using the stated numbers instead: {e}")
        return {"used": False, "reason": str(e)[:300], **({"engine": engine} if engine else {})}
    mapped = marketing.attach_ssr(responses, results)
    feelings = step_affect_ssr(c, responses)
    used_engine = info.get("engine") or "embeddings"
    out = {"used": True, "engine": used_engine, "model": info.get("model"), "anchors_version": info.get("anchors_version"),
           "temperature": info.get("temperature"), "mapped": mapped, "counts": counts or None}
    if feelings:
        out["feelings"] = feelings
    if used_engine == "embeddings":
        out["method"] = "semantic similarity rating, arXiv 2510.08338"
        log(f"survey: mapped {len(results)} free-text answers from {mapped} people to rating distributions "
            f"(SSR, {info.get('model') or 'local embeddings'}; no Claude calls)")
    else:
        out.update(method="; ".join(methods) or used_engine, usage=usage or None)
        if info.get("jev_unavailable"):
            out["jev_unavailable"] = info["jev_unavailable"]
        log(f"survey: mapped {len(results)} free-text answers from {mapped} people to rating distributions "
            f"(SSR, {out['method']}; {counts.get('failed', 0)} answers not rated)")
    return out


def step_affect_ssr(c: Client, responses: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Each feeling_text read on valence and arousal by the same local embeddings (answer["feeling_ssr"]), and how
    often the self-reported pleasantness agrees with those words. None when no one described a feeling."""
    items = []
    for i, r in enumerate(responses):
        ans = r.get("answer") or {}
        if str(ans.get("feeling_text") or "").strip():
            pl = (ans.get("feel") or {}).get("pleasant") if isinstance(ans.get("feel"), dict) else None
            items.append({"id": str(i), "text": ans["feeling_text"],
                          **({"pleasant": float(pl)} if isinstance(pl, (int, float)) else {})})
    if not items:
        return None
    try:
        res = c.data("POST", "/api/simulation/affect-ssr", json={"items": items}, timeout=600) or {}
    except CLIError as e:
        log(f"survey: feelings rating skipped: {e}")
        return {"used": False, "reason": str(e)[:300]}
    for row in res.get("results") or []:
        try:
            ans = responses[int(row["id"])].get("answer")
        except (KeyError, ValueError, IndexError, TypeError):
            continue
        if isinstance(ans, dict):
            ans["feeling_ssr"] = {k: row[k] for k in ("valence", "arousal") if k in row}
    check = res.get("words_check") or {}
    if check.get("n"):
        log(f"survey: feelings: self-reported pleasantness matched the person's own words for "
            f"{round(100 * check.get('sign_agreement', 0))}% of {check['n']} answers (local embeddings)")
    return {"used": True, "anchors_version": res.get("anchors_version"), "words_check": check,
            "rated": len(res.get("results") or [])}


def step_objection_check(c: Client, responses: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Jev labels each person's main objection with the survey's objection types; the backend reports how often it
    agrees with the person's own tag (Wilson 95% range). Never fails the survey."""
    items = [{"id": str(i), "text": (r.get("answer") or {}).get("main_objection"),
              "self_tag": (r.get("answer") or {}).get("objection_type")}
             for i, r in enumerate(responses) if (r.get("answer") or {}).get("main_objection")]
    if not items:
        return None
    try:
        res = c.data("POST", "/api/simulation/objection-check", json={"items": items}, timeout=1800) or {}
    except CLIError as e:
        log(f"survey: objection check skipped: {e}")
        return {"available": False, "reason": str(e)[:300]}
    ag = res.get("agreement") or {}
    if ag.get("n"):
        log(f"survey: objection check: Jev agreed with the person's own tag for {ag.get('pct')}% of {ag.get('n')} "
            f"answers (95% range {ag.get('lo')}-{ag.get('hi')}%), {res.get('failed', 0)} not labelled")
    return {"available": True, **res}


def save_json(out_dir: str, name: str, data: Any) -> None:
    """Write <name>.json atomically (a temporary file, then a rename), so a reader such as the live viewer never
    sees a half-written file."""
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{name}.json")
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _try(label: str, fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except CLIError as e:
        log(f"collect: skipped {label}: {e}")
        return None


def collect(c: Client, out_dir: str, project_id: Optional[str] = None, simulation_id: Optional[str] = None,
            report_id: Optional[str] = None) -> Dict[str, str]:
    """Fetch everything the dashboard needs and save it into out_dir."""
    saved: Dict[str, str] = {}

    def put(name, data):
        if data is not None:
            save_json(out_dir, name, data)
            saved[name] = os.path.join(out_dir, f"{name}.json")

    sim = None
    if simulation_id:
        sim = _try("simulation", lambda: c.data("GET", f"/api/simulation/{simulation_id}"))
        put("simulation", sim)
        if sim and not project_id:
            project_id = sim.get("project_id")
    project = None
    if project_id:
        project = _try("project", lambda: c.data("GET", f"/api/graph/project/{project_id}"))
        put("project", project)
        if project and not simulation_id:
            sims = _try("simulations", lambda: c.data("GET", "/api/simulation/list", params={"project_id": project_id})) or []
            if sims:
                simulation_id = sorted(sims, key=lambda s: s.get("created_at") or "")[-1]["simulation_id"]
                log(f"collect: using latest simulation {simulation_id} of project {project_id}")
                sim = _try("simulation", lambda: c.data("GET", f"/api/simulation/{simulation_id}"))
                put("simulation", sim)
    graph_id = (project or {}).get("graph_id") or (sim or {}).get("graph_id")
    if graph_id:
        log(f"collect: graph {graph_id}")
        put("graph", _try("graph", lambda: c.data("GET", f"/api/graph/data/{graph_id}", timeout=300)))

    if simulation_id:
        sid = simulation_id
        log(f"collect: simulation {sid} config, profiles, actions, posts")
        put("config", _try("config", lambda: c.data("GET", f"/api/simulation/{sid}/config")))
        platforms = [p for p, flag in (("twitter", (sim or {}).get("enable_twitter", True)),
                                       ("reddit", (sim or {}).get("enable_reddit", True))) if flag]
        for plat in platforms:
            prof = _try(f"profiles_{plat}", lambda: c.data("GET", f"/api/simulation/{sid}/profiles", params={"platform": plat}))
            if prof is not None:
                put(f"profiles_{plat}", prof.get("profiles"))
            posts = _try(f"posts_{plat}", lambda: c.data("GET", f"/api/simulation/{sid}/posts",
                                                           params={"platform": plat, "limit": 1000}))
            if posts is not None:
                put(f"posts_{plat}", posts.get("posts"))
            com = _try(f"comments_{plat}", lambda: c.data("GET", f"/api/simulation/{sid}/comments",
                                                            params={"platform": plat, "limit": 2000}))
            if com is not None and com.get("comments"):
                put(f"comments_{plat}", com.get("comments"))
        put("run_status", _try("run_status", lambda: c.data("GET", f"/api/simulation/{sid}/run-status")))
        tl = _try("timeline", lambda: c.data("GET", f"/api/simulation/{sid}/timeline"))
        if tl is not None:
            put("timeline", tl.get("timeline"))
        actions: List[Dict[str, Any]] = []
        offset, page = 0, 1000
        while True:
            chunk = _try("actions", lambda: c.data("GET", f"/api/simulation/{sid}/actions",
                                                     params={"limit": page, "offset": offset}))
            if not chunk:
                break
            acts = chunk.get("actions") or []
            actions.extend(acts)
            if len(acts) < page or offset > 200_000:
                break
            offset += page
        put("actions", actions)
        stats = _try("agent_stats", lambda: c.data("GET", f"/api/simulation/{sid}/agent-stats"))
        if stats is not None:
            put("agent_stats", stats.get("stats"))
        if not report_id:
            rep = _try("report", lambda: c.data("GET", f"/api/report/by-simulation/{sid}"))
            if rep:
                put("report", rep)
    if simulation_id:
        for kind, name in (("feed-test", "feed_test"), ("analyst-panel", "analyst_panel"),
                           ("market-report", "market_report"), ("feed-story", "feed_story"), ("pitch", "pitch"), ("email-test", "email_test")):
            # the feed story grows with every round, so it is always refetched; the others are written once
            if name == "feed_story" or not os.path.exists(os.path.join(out_dir, f"{name}.json")):
                put(name, _try(name, lambda kind=kind: c.data("GET", f"/api/simulation/{simulation_id}/{kind}")))
        # each person's state and memories live in the simulation folder; every test adds to them, so refetch
        state = _try("behavior_state", lambda: c.data("GET", f"/api/simulation/{simulation_id}/memory", params={"raw": 1}))
        if isinstance(state, dict) and state.get("scopes"):
            put("behavior_state", state)
    if report_id:
        put("report", _try("report", lambda: c.data("GET", f"/api/report/{report_id}")))
    return saved


def do_export(run_dir: str, out: Optional[str], title: Optional[str] = None) -> Dict[str, str]:
    paths = exporter.export_run_dir(run_dir, out, title=title)
    log(f"export: wrote {paths['html']}")
    return paths


# --------------------------------------------------------------------------
# Live dashboard (served on localhost so an in-app browser can show it)
# --------------------------------------------------------------------------

LIVE_SCRIPT = """
<div id="mf-live" style="position:fixed;right:12px;bottom:12px;z-index:9999;padding:6px 12px;border-radius:999px;
font:12px/1.4 system-ui,sans-serif;background:rgba(20,20,20,.85);color:#fff;max-width:calc(100vw - 24px)"><span>%s</span>
 · <a href="/live" style="color:#f3d64b;text-decoration:none">Live control room ↗</a></div>
<script>(function(){
var v=%s,ms=%d;
try{var y=sessionStorage.getItem('mf_live_y');if(y){sessionStorage.removeItem('mf_live_y');window.scrollTo(0,+y);}}catch(e){}
function tick(){fetch('/__live/state',{cache:'no-store'}).then(function(r){return r.json();}).then(function(s){
var b=document.querySelector('#mf-live span');if(b)b.textContent=s.label;
if(s.version!==v){try{sessionStorage.setItem('mf_live_y',String(window.scrollY));}catch(e){}location.reload();return;}
setTimeout(tick,ms);}).catch(function(){setTimeout(tick,ms);});}
setTimeout(tick,ms);})();</script>
"""


def read_manifest(run_dir: str) -> Dict[str, Any]:
    try:
        with open(os.path.join(run_dir, "run_manifest.json"), encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def live_stage(manifest: Dict[str, Any], run_status: Optional[Dict[str, Any]] = None) -> str:
    """One-line description of where a run is, from its manifest and run status."""
    if manifest.get("error"):
        return f"Stopped with error: {str(manifest['error'])[:120]}"
    if manifest.get("finished_at"):
        return "Done"
    if manifest.get("report_id"):
        return "Writing the report"
    rs = run_status or {}
    status = rs.get("runner_status")
    if status == "running":             # the live runner wins over what an earlier attempt left in the manifest
        cur, total = rs.get("current_round"), rs.get("total_rounds")
        return f"Simulating round {cur}/{total}" if cur is not None and total else "Simulating"
    if manifest.get("runner_status") or status in TERMINAL_RUN:
        return "Simulation finished; writing the report"
    if manifest.get("simulation_id"):
        return "Preparing agents"
    if manifest.get("graph_id"):
        return "Creating the simulation"
    if manifest.get("project_id"):
        return "Building the knowledge graph"
    return "Waiting for the run to start"


def inject_live(page: str, label: str, version: int, interval_ms: int) -> str:
    snippet = LIVE_SCRIPT % (exporter.esc(label), json.dumps(version), interval_ms)
    i = page.rfind("</body>")
    return page[:i] + snippet + page[i:] if i >= 0 else page + snippet


class LiveDashboard:
    """Re-collects a run from the backend and re-renders its dashboard on a timer."""

    def __init__(self, c: Optional[Client], run_dir: str, title: Optional[str] = None,
                 project_id: Optional[str] = None, simulation_id: Optional[str] = None):
        import threading
        self.c, self.run_dir, self.title = c, run_dir, title
        self.project_id, self.simulation_id = project_id, simulation_id
        self.lock = threading.Lock()
        self.version = 0
        self.label = "Starting"
        self.html = "<!doctype html><html><body><p>Loading the MiroFish dashboard...</p></body></html>"
        self._digest: Optional[str] = None

    def refresh(self) -> None:
        import hashlib
        m = read_manifest(self.run_dir)
        pid = self.project_id or m.get("project_id")
        sid = self.simulation_id or m.get("simulation_id")
        # a finished run is frozen: its simulation may be reused (studies, later tests), and collecting again
        # would overwrite this run's saved actions and status with the newer activity
        if self.c is not None and (pid or sid) and not m.get("finished_at"):
            with _quiet_logs():
                collect(self.c, self.run_dir, pid, sid, m.get("report_id"))
        rs = None
        try:
            with open(os.path.join(self.run_dir, "run_status.json"), encoding="utf-8") as f:
                rs = json.load(f)
        except (OSError, ValueError):
            pass
        os.makedirs(self.run_dir, exist_ok=True)
        bundle = exporter.load_run_dir(self.run_dir)
        label = live_stage(m, rs)
        # Render timestamps also live inside compressed downloads. Hash the
        # saved inputs, not freshly generated HTML, to avoid reload loops.
        stable = json.dumps({"bundle": bundle, "title": self.title}, sort_keys=True, ensure_ascii=False, default=str)
        digest = hashlib.sha1(stable.encode("utf-8")).hexdigest()
        with self.lock:
            if digest == self._digest:
                self.label = label
                return
        page, _md, _summary = exporter.render_dashboard(bundle, title=self.title)
        with self.lock:
            if digest != self._digest:
                self._digest = digest
                self.version += 1
                self.html = page
            self.label = label

    def state(self) -> Dict[str, Any]:
        with self.lock:
            return {"version": self.version, "label": self.label}

    def page(self, interval_ms: int) -> str:
        with self.lock:
            return inject_live(self.html, self.label, self.version, interval_ms)


class _quiet_logs:
    """Silence `log` while the live loop polls, so the terminal isn't flooded."""

    def __enter__(self):
        global log
        self._orig = log
        log = lambda msg: None  # noqa: E731
        return self

    def __exit__(self, *exc):
        global log
        log = self._orig
        return False


def serve_live(live: LiveDashboard, host: str, port: int, interval: float) -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    interval_ms = max(1000, int(interval * 1000))

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body: bytes, ctype: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/__live/state":
                return self._send(json.dumps(live.state()).encode(), "application/json")
            if path == "/__live/feed":
                data = live_view.feed(live.run_dir, live.state().get("label", ""))
                return self._send(json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"), "application/json")
            if path in ("/live", "/live/"):
                return self._send(live_view.CONTROL_HTML.encode("utf-8"), "text/html; charset=utf-8")
            if path in ("/", "/index.html", "/dashboard.html"):
                return self._send(live.page(interval_ms).encode("utf-8"), "text/html; charset=utf-8")
            self.send_error(404)

    stop = threading.Event()

    def loop():
        while not stop.is_set():
            try:
                live.refresh()
            except Exception as e:  # keep serving the last good page
                with live.lock:
                    live.label = f"Refresh failed: {str(e)[:120]}"
            stop.wait(interval)

    try:
        srv = ThreadingHTTPServer((host, port), H)
    except OSError as e:
        raise CLIError(
            f"live: cannot listen on {host}:{port}: {e}. "
            "Choose another port with --port or MIROFISH_LIVE_PORT."
        ) from e
    try:
        threading.Thread(target=loop, daemon=True).start()
        log(f"live: serving {os.path.abspath(live.run_dir)} at http://{host}:{port}/ (refresh every {interval:g}s, Ctrl+C to stop); "
            f"live control room at http://{host}:{port}/live")
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        srv.server_close()


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def cmd_health(c: Client, a) -> Any:
    return c.get("/health", retries=1, timeout=10)


def cmd_seed_check(c: Client, a) -> Any:
    return {"warnings": seed_warnings(a.seed)}


def cmd_upload(c: Client, a) -> Any:
    return step_upload(c, a.seed, read_text_arg(a.requirement), a.name, read_text_arg(a.context),
                       scrub_seeds=a.scrub_seeds, pii_check=not a.no_pii_check)


def cmd_build_graph(c: Client, a) -> Any:
    return step_build_graph(c, a.project, wait=not a.no_wait, timeout=a.timeout, interval=a.interval,
                            force=a.force, chunk_size=a.chunk_size, chunk_overlap=a.chunk_overlap)


def cmd_create_sim(c: Client, a) -> Any:
    return step_create_sim(c, a.project, a.graph, a.platform)


def step_events(c: Client, simulation_id: str, posts: Optional[List[Dict[str, Any]]],
                events: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    """Brand posts at round 0 and scheduled posts in later rounds, inside the simulation."""
    payload: Dict[str, Any] = {"simulation_id": simulation_id}
    if posts is not None:
        payload["posts"] = posts
    if events is not None:
        payload["events"] = events
    data = c.data("PUT", f"/api/simulation/{simulation_id}/events", json=payload, timeout=60)
    log(f"events: {len(data.get('initial_posts') or [])} brand post(s) at round 0, "
        f"{len(data.get('scheduled_events') or [])} scheduled event(s)")
    return data


def load_json_list(v: Optional[str], what: str) -> Optional[List[Dict[str, Any]]]:
    """@file.json or inline JSON list; also accepts {"posts": [...]} / {"events": [...]} wrappers."""
    if not v:
        return None
    raw = market_cli._load_json_arg(v)
    if isinstance(raw, dict):
        raw = raw.get(what) or raw.get("captions") or raw.get("items")
    if not isinstance(raw, list):
        raise CLIError(f"--{what} must be a JSON list (or @file with one)")
    out = []
    for i, x in enumerate(raw):
        if isinstance(x, dict) and x.get("text") and not x.get("content"):
            x = {**x, "content": x["text"]}        # captions.json entries
        if not isinstance(x, dict) or not x.get("content"):
            raise CLIError(f"--{what}[{i}] needs 'content' (or 'text')")
        out.append(x)
    return out


def load_persona_spec(path: Optional[str], auto: Optional[int], lite: bool = False) -> Optional[Dict[str, Any]]:
    """--personas FILE (JSON: segments, communities, ...) and/or --auto-personas N; --personas-lite skips interviews."""
    spec: Optional[Dict[str, Any]] = None
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                spec = json.load(f)
        except (OSError, ValueError) as e:
            raise CLIError(f"cannot read persona spec {path}: {e}")
        if not isinstance(spec, dict):
            raise CLIError(f"persona spec {path} must be a JSON object")
    if auto:
        spec = dict(spec or {})
        spec.setdefault("auto", True)
        spec["auto_total"] = auto
    if lite and spec is not None:
        spec = {**spec, "personas_lite": True}
    return spec


def cmd_prepare(c: Client, a) -> Any:
    if a.resume_only and (a.force or a.personas or a.auto_personas):
        raise CLIError("--resume-only uses the saved persona plan; omit --force, --personas and --auto-personas")
    return step_prepare(c, a.simulation, wait=not a.no_wait, timeout=a.timeout, interval=a.interval,
                        parallel=a.parallel, entity_types=a.entity_types, use_llm=not a.no_llm_profiles,
                        force=a.force or bool(a.personas or a.auto_personas),
                        persona_spec=load_persona_spec(a.personas, a.auto_personas, a.personas_lite),
                        resume_only=a.resume_only)


def cmd_start(c: Client, a) -> Any:
    platform = a.platform
    if platform == "auto":
        state = c.data("GET", f"/api/simulation/{a.simulation}")
        twitter, reddit = bool(state.get("enable_twitter")), bool(state.get("enable_reddit"))
        platform = "parallel" if twitter and reddit else "twitter" if twitter else "reddit" if reddit else ""
        if not platform:
            raise CLIError("simulation has no prepared platform")
    return step_start(c, a.simulation, platform, a.max_rounds, graph_memory=not a.no_graph_memory,
                      force=not a.no_force, wait=not a.no_wait, timeout=a.timeout, interval=a.interval,
                      herding_probe=herding_probe_arg(a))


def herding_probe_arg(a) -> Any:
    """--herding-probe [SHARE] / --herding-probe-seed N -> the start payload value (None when not given; 0 = off)."""
    share = getattr(a, "herding_probe", None)
    seed = getattr(a, "herding_probe_seed", None)
    if share is None:
        if seed is not None:
            raise CLIError("--herding-probe-seed needs --herding-probe")
        return None
    if share == 0:
        return False
    if not 0 < share < 1:
        raise CLIError("--herding-probe SHARE must be between 0 and 1 (the other posts are the controls)")
    return {"share": share, **({"seed": seed} if seed is not None else {})}


def cmd_wait(c: Client, a) -> Any:
    return wait_run(c, a.simulation, a.timeout, a.interval)


def cmd_stop(c: Client, a) -> Any:
    return c.data("POST", "/api/simulation/stop", json={"simulation_id": a.simulation}, timeout=180)


def cmd_close_env(c: Client, a) -> Any:
    return c.data("POST", "/api/simulation/close-env", json={"simulation_id": a.simulation, "timeout": a.wait_s},
                  timeout=a.wait_s + 30)


def cmd_status(c: Client, a) -> Any:
    out: Dict[str, Any] = {}
    if a.simulation:
        out["simulation"] = c.data("GET", f"/api/simulation/{a.simulation}")
        out["run_status"] = c.data("GET", f"/api/simulation/{a.simulation}/run-status")
        out["env"] = _try("env", lambda: c.data("POST", "/api/simulation/env-status", json={"simulation_id": a.simulation}))
        rep = _try("report", lambda: c.data("GET", f"/api/report/check/{a.simulation}"))
        if rep is not None:
            out["report"] = rep
    if a.project:
        out["project"] = c.data("GET", f"/api/graph/project/{a.project}")
    if a.task:
        out["task"] = c.data("GET", f"/api/graph/task/{a.task}")
    if not out:
        raise CLIError("status needs --simulation, --project or --task")
    return out


def cmd_report(c: Client, a) -> Any:
    if a.engine == "market":
        out_dir = a.run_dir or os.path.join("mirofish_runs", a.simulation)
        if not os.path.exists(os.path.join(out_dir, "summary.json")):
            collect(c, out_dir, simulation_id=a.simulation)
            do_export(out_dir, os.path.join(out_dir, "dashboard.html"), a.title)
        try:
            res = market_cli.report(c, a.simulation, out_dir, log, load_bundle=exporter.load_run_dir, brand=a.brand or "")
        except (ValueError, RuntimeError, OSError) as e:
            raise CLIError(str(e))
        if a.out:
            with open(a.out, "w", encoding="utf-8") as f, open(res["market_report"], encoding="utf-8") as src:
                f.write(src.read())
        return _reexport(c, a, out_dir, res)
    rep = step_report(c, a.simulation, force=a.force, wait=not a.no_wait, timeout=a.timeout, interval=a.interval)
    if a.out and isinstance(rep, dict) and rep.get("markdown_content"):
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(rep["markdown_content"])
        log(f"report: markdown saved to {a.out}")
    if a.markdown_only and isinstance(rep, dict):
        return {"report_id": rep.get("report_id"), "status": rep.get("status"),
                "markdown_content": rep.get("markdown_content")}
    return rep


def cmd_chat(c: Client, a) -> Any:
    history = []
    if a.history and os.path.exists(a.history):
        with open(a.history, "r", encoding="utf-8") as f:
            history = json.load(f)
    msg = read_text_arg(a.message)
    data = c.data("POST", "/api/report/chat", json={"simulation_id": a.simulation, "message": msg,
                                                     "chat_history": history}, timeout=600)
    if a.history:
        history += [{"role": "user", "content": msg}, {"role": "assistant", "content": data.get("response", "")}]
        with open(a.history, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, indent=2)
    return data


def cmd_interview(c: Client, a) -> Any:
    prompt = read_text_arg(a.prompt)
    if a.all:
        payload = {"simulation_id": a.simulation, "prompt": prompt, "timeout": a.wait_s}
        if a.platform:
            payload["platform"] = a.platform
        return c.data("POST", "/api/simulation/interview/all", json=payload, timeout=a.wait_s + 60)
    if a.agent is None:
        raise CLIError("interview needs --agent ID (see `profiles`) or --all")
    agents = a.agent
    if len(agents) == 1:
        payload = {"simulation_id": a.simulation, "agent_id": agents[0], "prompt": prompt, "timeout": a.wait_s}
        if a.platform:
            payload["platform"] = a.platform
        return c.data("POST", "/api/simulation/interview", json=payload, timeout=a.wait_s + 60)
    interviews = [{"agent_id": x, "prompt": prompt, **({"platform": a.platform} if a.platform else {})} for x in agents]
    return c.data("POST", "/api/simulation/interview/batch",
                  json={"simulation_id": a.simulation, "interviews": interviews, "timeout": a.wait_s},
                  timeout=a.wait_s + 60)


def cmd_profiles(c: Client, a) -> Any:
    params = {"platform": a.platform} if a.platform else None
    data = c.data("GET", f"/api/simulation/{a.simulation}/profiles", params=params)
    if a.brief:
        return [{"agent_id": p.get("user_id", i), "name": p.get("name"), "username": p.get("username"),
                 "profession": p.get("profession"), "bio": exporter.trunc(p.get("bio"), 120)}
                for i, p in enumerate(data.get("profiles") or [])]
    return data


def cmd_list(c: Client, a) -> Any:
    out: Dict[str, Any] = {}
    what = a.what
    if what in ("all", "projects"):
        projects = c.data("GET", "/api/graph/project/list", params={"limit": a.limit}) or []
        out["projects"] = [{k: p.get(k) for k in ("project_id", "name", "status", "graph_id", "created_at",
                                                     "simulation_requirement")} for p in projects] if not a.full else projects
    if what in ("all", "simulations"):
        sims = c.data("GET", "/api/simulation/history", params={"limit": a.limit}) or []
        keys = ("simulation_id", "project_id", "status", "runner_status", "current_round", "total_rounds",
                "profiles_count", "report_id", "created_at")
        out["simulations"] = sims if a.full else [{k: s.get(k) for k in keys} for s in sims]
    if what in ("all", "reports"):
        reps = c.data("GET", "/api/report/list", params={"limit": a.limit}) or []
        out["reports"] = reps if a.full else [{k: r.get(k) for k in ("report_id", "simulation_id", "status",
                                                                        "created_at", "completed_at")} for r in reps]
    return out


def default_run_dir(prefix: str = "") -> str:
    return os.path.join("mirofish_runs", (prefix + "_" if prefix else "") + datetime.now().strftime("%Y%m%d_%H%M%S"))


def cmd_export(c: Optional[Client], a) -> Any:
    if a.run_dir and not (a.project or a.simulation or a.report):
        run_dir = a.run_dir
    else:
        if c is None:
            raise CLIError("export needs --run-dir, or --project/--simulation/--report with a reachable backend")
        run_dir = a.run_dir or default_run_dir(a.simulation or a.project or a.report or "export")
        saved = collect(c, run_dir, a.project, a.simulation, a.report)
        log(f"export: collected {len(saved)} files into {run_dir}")
    out = a.out or os.path.join(run_dir, "dashboard.html")
    return do_export(run_dir, out, a.title)


def latest_run_dir(root: str = "mirofish_runs") -> Optional[str]:
    """The most recently started run directory under root (by run_manifest.json, else dir mtime)."""
    try:
        dirs = [os.path.join(root, d) for d in os.listdir(root) if os.path.isdir(os.path.join(root, d))]
    except OSError:
        return None

    def started(d):
        mp = os.path.join(d, "run_manifest.json")
        return os.path.getmtime(mp) if os.path.exists(mp) else os.path.getmtime(d)

    dirs = [d for d in dirs if os.path.exists(os.path.join(d, "run_manifest.json")) or os.listdir(d)]
    return max(dirs, key=started) if dirs else None


def cmd_live(c: Optional[Client], a) -> Any:
    run_dir = a.run_dir or latest_run_dir(a.runs_root)
    if not run_dir:
        if not (a.project or a.simulation):
            raise CLIError(f"live: no runs under {a.runs_root}/; pass --run-dir, --project or --simulation")
        run_dir = default_run_dir(a.simulation or a.project)
    live = LiveDashboard(c, run_dir, a.title, a.project, a.simulation)
    serve_live(live, a.host, a.port, a.interval)
    return {"run_dir": os.path.abspath(run_dir), "stopped": True}


def _wants_feel(c) -> bool:
    """Ask survey answers for a feeling unless emotions are off for this client (or MM_EMOTIONS=off)."""
    m = str(getattr(c, "emotions", None) or os.environ.get("MM_EMOTIONS") or "observe").lower()
    return m not in ("off", "false", "0", "no", "none")


def cmd_survey(c: Client, a) -> Any:
    out_dir = a.run_dir or os.path.join("mirofish_runs", a.simulation)
    res = step_survey(c, a.simulation, out_dir, a.offer or "", a.goal or "", read_messages(a.messages),
                      a.split, a.pricing, a.platform, a.batch, a.wait_s, a.limit, not a.no_ssr,
                      retest=a.retest, seed=a.assignment_seed, ssr_engine=a.ssr_engine,
                      objection_check=a.objection_check,
                      settle={"margin": a.settle_margin, "min_n": a.settle_min, "cells": a.settle_cells} if a.settle else None,
                      estimate=not a.no_estimate)
    if not a.no_export:
        collect(c, out_dir, simulation_id=a.simulation)
        res["export"] = do_export(out_dir, os.path.join(out_dir, "dashboard.html"), a.title)
    return res


def _run_dir_for(a) -> str:
    return a.run_dir or os.path.join("mirofish_runs", a.simulation)


def _reexport(c: Optional[Client], a, out_dir: str, res: Dict[str, Any]) -> Dict[str, Any]:
    if not getattr(a, "no_export", False):
        if c is not None:
            collect(c, out_dir, simulation_id=a.simulation)
        res["export"] = do_export(out_dir, os.path.join(out_dir, "dashboard.html"), getattr(a, "title", None))
    return res


def cmd_feedtest(c: Client, a) -> Any:
    out_dir = _run_dir_for(a)
    try:
        res = market_cli.feedtest(c, a.simulation, a.creatives, out_dir, log, a.landing, a.benchmarks, a.waves,
                                  a.organic, a.limit, a.parallel, a.exposures, not a.no_attention_gate, a.seeds,
                                  competitor_arg=a.competitor, generic_baseline=True if a.generic_baseline else None,
                                  vision=a.vision, wearout=_on_or_json(a.wearout), dwell=_on_or_json(a.dwell))
    except (ValueError, RuntimeError, OSError) as e:
        raise CLIError(str(e))
    return _reexport(c, a, out_dir, res)


def cmd_creative_check(c: Client, a) -> Any:
    try:
        return market_cli.creative_check(c, log, a.creatives, a.out)
    except (ValueError, RuntimeError, OSError) as e:
        raise CLIError(str(e))


def cmd_attention_map(c: Optional[Client], a) -> Any:
    """Predicted attention heatmaps and logo / product / CTA shares from the owner's saliency sidecar (offline)."""
    try:
        return market_cli.attention_map(log, a.creatives, a.check, a.out)
    except (ValueError, RuntimeError, OSError) as e:
        raise CLIError(str(e))


def brain_module():
    """app/services/brain_response.py loaded by path: stdlib only, so this works without the Flask app."""
    import importlib.util
    name = "mm_brain_response"
    if name in sys.modules:
        return sys.modules[name]
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "services", "brain_response.py")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def brain_creatives(spec: Any, base_dir: str) -> Tuple[List[Dict[str, Any]], str]:
    """Creatives (and the folder their relative media paths start from) from @file, a JSON list or {creatives}."""
    if isinstance(spec, str):
        if spec.startswith("@"):
            base_dir = os.path.dirname(os.path.abspath(spec[1:]))
        spec = market_cli._load_json_arg(spec)
    if isinstance(spec, dict):
        spec = spec.get("creatives")
    if not isinstance(spec, list):
        raise ValueError("creatives must be a JSON list of ads or {creatives: [...]}")
    return [dict(cr) for cr in spec if isinstance(cr, dict)], base_dir


def cmd_brain_response(c: Optional[Client], a) -> Any:
    """Predicted brain response (Meta TRIBE v2, research model) for each ad, from the owner's own sidecar."""
    br = brain_module()
    cfg = br.settings()
    if not br.enabled(cfg):
        raise CLIError("brain response is off: set MM_BRAIN_RESPONSE_URL (and MM_BRAIN_RESPONSE_TOKEN) in .env; "
                       "see docs/brain-response.md")
    run_dir = os.path.abspath(a.run_dir)
    try:
        if a.creatives:
            creatives, base_dir = brain_creatives(a.creatives, os.getcwd())
        else:
            creatives, base_dir = br.creatives_from_run(run_dir), run_dir
    except (ValueError, OSError) as e:
        raise CLIError(str(e))
    if not creatives:
        raise CLIError("no creatives: pass --creatives @creatives.json or run a feed test in --run-dir first")
    log(f"brain-response: {len(creatives)} creatives to {cfg['url'].split('//')[-1].split('/')[0]} "
        "(TRIBE v2, research model, noncommercial license)")
    result = br.run(creatives, run_dir, base_dir, cfg=cfg, log=log)
    out = {k: v for k, v in result.items() if k != "cache"}
    out["file"] = os.path.join(run_dir, br.FILE)
    if not a.no_export and os.path.exists(os.path.join(run_dir, "dashboard.html")):
        out["export"] = do_export(run_dir, os.path.join(run_dir, "dashboard.html"))
    return out


def cmd_website_test(c: Client, a) -> Any:
    """Drive a real URL with prepared personas and export browser evidence."""
    from app.services import website_test
    from pathlib import Path
    import uuid
    try:
        spec = market_cli._load_json_arg(a.spec) if a.spec else {}
        spec = dict(spec)
        for arg, key in (("url", "url"), ("goal", "goal"), ("task", "task"),
                         ("limit", "max_personas"), ("steps", "max_steps"), ("device", "device"),
                         ("headless", "headless"), ("record_video", "record_video"),
                         ("record_trace", "record_trace"), ("recoveries", "max_recoveries"),
                         ("observation_mode", "observation_mode"), ("observation_text_chars", "observation_text_chars"),
                         ("max_model_calls", "max_model_calls"), ("max_input_tokens", "max_input_tokens"),
                         ("max_elapsed_s", "max_elapsed_s"), ("loop_limit", "loop_limit")):
            value = getattr(a, arg, None)
            if value is not None:
                spec[key] = value
        spec = website_test.normalize(spec)
    except (ValueError, OSError, TypeError) as error:
        raise CLIError(f"website-test: {error}") from error
    started = c.data("POST", "/api/simulation/website-test", json={"simulation_id": a.simulation, "spec": spec})
    try:
        market_cli.wait_task(c, started["task_id"], "website-test", log)
    except RuntimeError as error:
        raise CLIError(str(error)) from error
    result = c.data("GET", f"/api/simulation/{a.simulation}/website-test", params={"run_id": started["run_id"]})
    folder = Path(a.out or os.path.join("mirofish_runs", f"{a.simulation}_website_{uuid.uuid4().hex[:6]}")).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    dashboard = folder / ("website_dashboard.html" if (folder / "dashboard.html").exists() else "dashboard.html")
    dashboard.write_text(website_test.render_report(result), encoding="utf-8")
    result["files"]["exported_dashboard"] = str(dashboard)
    (folder / "website_test.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"status": result["status"], "run_id": started["run_id"], "summary": result["summary"],
            "milestones": result["milestones"], "dashboard": str(dashboard),
            "result_file": str(folder / "website_test.json"), "interpretation": result["interpretation"]}


def cmd_panel(c: Client, a) -> Any:
    if getattr(a, "action", None):
        return _panel_bridge(a)
    if not a.simulation:
        raise CLIError("panel needs --simulation (the analyst panel), or export / import for a real human panel")
    out_dir = _run_dir_for(a)
    try:
        res = market_cli.panel(c, a.simulation, out_dir, log, a.analysts, read_text_arg(a.brief) or "",
                               load_bundle=exporter.load_run_dir)
    except (ValueError, RuntimeError, OSError) as e:
        raise CLIError(str(e))
    return _reexport(c, a, out_dir, res)


def _panel_bridge(a) -> Any:
    """Hybrid human panel, export and import only: the run's real-check questions as a Qualtrics TXT or generic CSV
    survey, and the panel's answers validated into real_answers.csv for calibrate. No connectors, no spend."""
    import panel_bridge as pb
    if not a.run_dir or not os.path.isdir(a.run_dir):
        raise CLIError(f"panel {a.action}: --run-dir must be a run folder")
    try:
        if a.action == "export":
            res = pb.export(a.run_dir, a.format or "qualtrics", a.out)
            log(f"panel: wrote {res['questions']} real-check questions to {res['survey']}")
            return res
        if not a.answers:
            raise ValueError("panel import needs --answers answers.csv")
        mapping = dict(x.split("=", 1) for x in (a.map or []) if "=" in x)
        res = pb.import_answers(a.run_dir, a.answers, mapping, a.out)
    except (ValueError, OSError) as e:
        raise CLIError(f"panel {a.action}: {e}")
    log(f"panel: kept {res['kept']} of {res['rows_read']} real answers; next: {res['calibrate_command']}")
    return res


def cmd_ads_import(c: Optional[Client], a) -> Any:
    try:
        return market_cli.ads_import(a.file, a.out, a.json, a.title or "Past ad results")
    except (ValueError, OSError) as e:
        raise CLIError(str(e))


def cmd_creative_metrics(c: Optional[Client], a) -> Any:
    """Real per-creative hook rate, thumbstop, hold rate, CTR, CPC, CPA and a fatigue flag from Meta, TikTok and
    Google Ads exports. Offline, no connectors, nothing is written to an ad account."""
    import creative_metrics as cmx
    try:
        for p in a.ads:
            if not os.path.isfile(p):
                raise ValueError(f"no export at {p}")
        out_path = a.out or os.path.join(os.path.dirname(os.path.abspath(a.ads[0])), "creative_metrics.json")
        if any(os.path.realpath(p) == os.path.realpath(out_path) for p in a.ads):
            raise ValueError("the output is an input export; pass --out to write elsewhere")
        res = cmx.analyze(a.ads, None if a.platform == "auto" else a.platform, getattr(a, "date_order", None))
        paths = cmx.write(res, out_path)
    except (ValueError, OSError) as e:
        raise CLIError(f"creative-metrics: {e}")
    log("creative-metrics: " + res["reading"])
    keep = ("hook_rate", "thumbstop", "hold_rate", "view_rate", "ctr", "cpc", "cpa")
    return {"reading": res["reading"], "evidence": "real", "fatigued": res["fatigued"], "notes": res["notes"],
            "creatives": [{"creative": x["creative"], "platform": x["platform"], **{k: x[k] for k in keep},
                           "fatigue": (x.get("fatigue") or {}).get("status")} for x in res["creatives"][:50]],
            **paths}


def cmd_backtest(c: Optional[Client], a) -> Any:
    try:
        with open(os.path.join(a.run_dir, "feed_test.json"), encoding="utf-8") as f:
            feed = json.load(f)
        with open(a.actuals, encoding="utf-8") as f:
            actual = json.load(f)
        if isinstance(actual, dict) and "observations" in actual:
            import actuals as actuals_importer
            actual = actuals_importer.ad_backtest_table(actual)
    except (OSError, ValueError) as e:
        raise CLIError(f"backtest: {e}")
    mapping = dict(m.split("=", 1) for m in (a.map or []) if "=" in m)
    res = market_cli.backtest(feed, actual, mapping)
    save_json(a.run_dir, "backtest", res)
    pairs = [{"sim": p.get("sim_ctr"), "real": p.get("real_ctr"), "label": p.get("creative")} for p in res.get("pairs") or []
             if p.get("sim_ctr") is not None and p.get("real_ctr") is not None]
    if pairs and c is not None:
        try:
            c.data("POST", "/api/simulation/calibration-pairs", json={"brand": a.brand or "", "metric": "ctr", "pairs": pairs, "source": "backtest"}, timeout=60)
            res["stored_pairs"] = len(pairs)
        except CLIError as e:
            log(f"backtest: could not store calibration pairs: {e}")
    res["export"] = do_export(a.run_dir, os.path.join(a.run_dir, "dashboard.html"), None)
    return res


def _cfg_path(base: str, v: Any) -> Any:
    """Resolve a config value: '@path' or 'path.json' relative to the config file, else the value itself."""
    if isinstance(v, str):
        raw = v[1:] if v.startswith("@") else v
        cand = raw if os.path.isabs(raw) else os.path.join(base, raw)
        if (v.startswith("@") or raw.endswith((".json", ".md", ".txt", ".pdf", ".csv"))) and os.path.exists(cand):
            return cand
    return v


def _prepare_timeout(persona_spec: Any) -> float:
    """Persona writing and interviews take longer with more people: an hour, or about 6 s per person."""
    segs = (persona_spec or {}).get("segments") if isinstance(persona_spec, dict) else None
    n = sum(int(s.get("count") or 0) for s in segs or [] if isinstance(s, dict))
    return float(max(3600, 6 * n))


def arm_spend_cap(c: Client, limit: Any, label: str) -> Optional[str]:
    """Arm the server's run spend cap (estimated US dollars) for this run and return its cap_id; it is lifted when
    the run ends or the process exits. Refused while another run's cap is armed."""
    if limit in (None, "", 0, False):
        return None
    try:
        usd = float(limit)
    except (TypeError, ValueError):
        raise CLIError("max_spend_usd must be a number of US dollars, e.g. 5")
    try:
        st = c.data("POST", "/api/simulation/spend-cap", json={"max_spend_usd": usd, "label": label})
    except CLIError as e:
        if "HTTP 409" in str(e):
            raise CLIError(f"market-test: {e}. If that run was stopped, lift its cap with: mirofish.py spend-cap --clear")
        raise
    cap_id = (st or {}).get("cap_id")
    atexit.register(disarm_spend_cap, c, cap_id)
    log(f"market-test: spend cap ${usd:.2f} armed (estimated from token usage; no new model call starts once it is "
        "reached, and calls already running finish)")
    return cap_id


def disarm_spend_cap(c: Client, cap_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """Lift this run's spend cap (only that cap: the server compares cap_id under its lock); never raises."""
    if not cap_id:
        return None
    try:
        return c.data("DELETE", "/api/simulation/spend-cap", params={"cap_id": cap_id}, retries=1)
    except Exception:          # the server may already be gone at exit
        return None


def save_spend_cap(c: Client, cap_id: Optional[str], out_dir: str, state: Dict[str, Any]) -> None:
    """Write spend_cap.json (what was spent against this run's cap) into the run folder for the dashboard."""
    if not cap_id:
        return
    try:
        st = c.data("GET", "/api/simulation/spend-cap", retries=1)
    except CLIError as e:
        log(f"spend cap: could not read it ({e})")
        return
    if isinstance(st, dict) and st.get("cap_id") == cap_id:
        state["spend_cap"] = {k: st.get(k) for k in ("limit_usd", "spent_usd", "calls", "reached")}
        save_json(out_dir, "spend_cap", st)
        if st.get("reached"):
            log(f"market-test: spend cap reached (about ${float(st.get('spent_usd') or 0):.2f} of ${float(st['limit_usd']):.2f}); "
                "steps after it kept what they had")


def spend_cap_stopped(e: Exception) -> bool:
    """The error is a reached spend cap (HTTP 409 with spend_cap_reached), not an ordinary failure."""
    return "spend cap reached" in str(e) or "spend_cap_reached" in str(e)


def _on_or_json(v: Optional[str]) -> Any:
    """--wearout / --dwell: None (off), "on", or a JSON object inline or from @file."""
    if v is None or v in ("on", "off"):
        return v
    try:
        return json.loads(read_text_arg(v))
    except ValueError as e:
        raise CLIError(f"expected on, off or a JSON object: {e}")


def cmd_market_test(c: Client, a) -> Any:
    """All-in-one market test from one JSON config (see _market_test). A spend cap the run arms is lifted on every
    exit path, so a failed cell of a study does not leave it armed for the next one."""
    armed: List[str] = []
    try:
        return _market_test(c, a, armed)
    finally:
        for cid in armed:
            disarm_spend_cap(c, cid)


def _market_test(c: Client, a, armed: List[str]) -> Any:
    """All-in-one market test from one JSON config: personas -> feed test -> rounds -> survey -> panel -> dashboard.

    Spend guard: unless the config has "approve_spend": true, it stops after creating the personas and prints
    how to continue (reuse "simulation_id" and set "approve_spend": true)."""
    path = a.config
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        raise CLIError(f"market-test: cannot read {path}: {e}")
    base = os.path.dirname(os.path.abspath(path))
    if cfg.get("memory_scope") is not None:
        c.memory_scope = "off" if cfg["memory_scope"] in (False, "off", "none") else str(cfg["memory_scope"])
    if cfg.get("emotions") is not None:
        c.emotions = ("on" if cfg["emotions"] is True else "off" if cfg["emotions"] is False else str(cfg["emotions"]).lower())
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(cfg.get("name") or "market_test"))
    out_dir = _cfg_path(base, cfg.get("out")) if cfg.get("out") else os.path.join("mirofish_runs", name)
    os.makedirs(out_dir, exist_ok=True)
    progress_to(out_dir)
    state: Dict[str, Any] = {"out_dir": os.path.abspath(out_dir), "title": cfg.get("title") or name,
                             "started_at": datetime.now().isoformat(),
                             "emotions": {"mode": getattr(c, "emotions", None) or os.environ.get("MM_EMOTIONS") or "observe",
                                          "weight": os.environ.get("MM_EMOTION_WEIGHT") or "1.0"}}
    manifest_path = os.path.join(out_dir, "run_manifest.json")
    if os.path.exists(manifest_path):
        try:
            with open(manifest_path, encoding="utf-8") as f:
                state = {**json.load(f), **{k: v for k, v in state.items() if k != "started_at"}}
        except (OSError, ValueError):
            pass

    def checkpoint():
        save_json(out_dir, "run_manifest", state)

    state.pop("finished_at", None)
    state.pop("spend_cap", None)
    record_provenance(c, state, cfg)
    blind = cfg.get("blind_hypothesis", True) is not False
    blinded: List[Dict[str, str]] = list((state.get("blinding") or {}).get("removed") or []) if blind else []

    def note_blinded(removed: List[Dict[str, str]]) -> None:
        for r in removed:
            if r not in blinded:
                blinded.append(r)
        state["blinding"] = flattery.blinding_record(blinded, blind)
        if removed:
            log(f"blinding: removed {len(removed)} hypothesis sentence(s) from what the people see "
                f"({', '.join(sorted({r['source'] for r in removed}))})")

    note_blinded([])
    cap_id = arm_spend_cap(c, cfg.get("max_spend_usd"), state["out_dir"])
    if cap_id:
        armed.append(cap_id)
    sid = cfg.get("simulation_id") or state.get("simulation_id")
    research_ref = cfg.get("research")
    if isinstance(research_ref, str):
        research_path = research_ref if os.path.isabs(research_ref) else os.path.join(base, research_ref)
        research_path = research_path if research_path.endswith("research.json") else os.path.join(os.path.dirname(research_path) if research_path.endswith(".json") else research_path, "research.json")
        if os.path.isfile(research_path):
            with open(research_path, encoding="utf-8") as f:
                save_json(out_dir, "research", json.load(f))
    plan_ref = cfg.get("campaign_plan")
    if isinstance(plan_ref, str):
        plan_path = plan_ref if os.path.isabs(plan_ref) else os.path.join(base, plan_ref)
        if os.path.isfile(plan_path):
            with open(plan_path, encoding="utf-8") as f:
                save_json(out_dir, "campaign_plan", json.load(f))
    persona_spec = cfg.get("personas")
    if isinstance(persona_spec, str):
        with open(_cfg_path(base, persona_spec), encoding="utf-8") as f:
            persona_spec = json.load(f)
    intake_cfg = cfg.get("intake")
    if isinstance(intake_cfg, dict) and intake_cfg.get("files") and not state.get("intake"):
        files = [p if os.path.isabs(p) else os.path.join(base, p.lstrip("@")) for p in intake_cfg["files"]]
        res = market_cli.intake(c, log, files, None, os.path.join(out_dir, "personas_intake.json"), None,
                                str(intake_cfg.get("engine") or "llm"), str(intake_cfg.get("context") or ""),
                                str(intake_cfg.get("id_field") or ""), str(intake_cfg.get("segment_field") or ""),
                                str(intake_cfg.get("text_field") or ""), str(intake_cfg.get("segment") or ""),
                                int(intake_cfg.get("max_people") or 200))
        state["intake"] = {k: res[k] for k in ("intake", "counts", "real_profiles")}
        checkpoint()
    if state.get("intake"):
        with open(os.path.join(out_dir, "personas_intake.json"), encoding="utf-8") as f:
            grounded = json.load(f).get("real_profiles") or []
        persona_spec = {**(persona_spec or {}), "real_profiles": (persona_spec or {}).get("real_profiles", []) + grounded}
    analytics_cfg = cfg.get("analytics")
    if isinstance(analytics_cfg, dict) and (analytics_cfg.get("files") or analytics_cfg.get("rows")) and not state.get("analytics"):
        files = [p if os.path.isabs(p) else os.path.join(base, p.lstrip("@")) for p in analytics_cfg.get("files") or []]
        res = market_cli.analytics_audience(
            log, files, analytics_cfg.get("rows"), os.path.join(out_dir, "personas_analytics.json"), None,
            {str(k): str(v) for k, v in (analytics_cfg.get("map") or {}).items()}, int(analytics_cfg.get("people") or 24),
            str(analytics_cfg.get("segment_by") or "country"), float(analytics_cfg.get("min_share") or 0.05),
            int(analytics_cfg.get("max_segments") or 6), str(analytics_cfg.get("role") or ""),
            str(analytics_cfg.get("period") or ""), False, bool(analytics_cfg.get("population_only")))
        state["analytics"] = {k: res[k] for k in ("report", "source", "segments", "population")}
        checkpoint()
    if state.get("analytics"):
        with open(os.path.join(out_dir, "personas_analytics.json"), encoding="utf-8") as f:
            built = json.load(f)
        persona_spec = market_cli.load_service("analytics_audience").merge_into_spec(
            built, persona_spec, population_only=bool((analytics_cfg or {}).get("population_only")))
    if isinstance(persona_spec, dict) and isinstance(persona_spec.get("population"), dict):
        # target shares and the analytics segment labels only, no records (read by persona_datasheet)
        targets = {"population": persona_spec["population"]}
        an_segs = [str(s["label"]) for s in persona_spec.get("segments") or []
                   if isinstance(s, dict) and s.get("source") == "analytics" and s.get("label")]
        if an_segs or state.get("analytics"):
            targets["analytics"] = {"source": str((state.get("analytics") or {}).get("source") or ""), "segments": an_segs}
        save_json(out_dir, "persona_targets", targets)
    if cfg.get("auto_personas"):
        persona_spec = {**(persona_spec or {}), "auto": True, "auto_total": int(cfg["auto_personas"])}
    if cfg.get("personas_lite") and persona_spec is not None:
        persona_spec = {**persona_spec, "personas_lite": True}
    if not sid:
        seeds = [_cfg_path(base, s) for s in cfg.get("seeds") or []]
        if not seeds:
            raise CLIError("market-test: config needs 'seeds' (documents) or an existing 'simulation_id'")
        req = cfg.get("requirement") or ""
        req_path = _cfg_path(base, req)
        requirement = read_text_arg("@" + req_path) if req_path != req or str(req).startswith("@") else req
        if blind:     # the brand's own notes (the question and the briefing seeds) lose their hypothesis sentences (#923);
            # copy under test (offer, goal, messages, creatives, posts, emails, pitch) is never touched
            requirement, removed = flattery.blind_text(requirement, "requirement")
            seeds, removed_seeds = flattery.blind_files(seeds, out_dir)
            note_blinded(removed + removed_seeds)
        up = step_upload(c, seeds, requirement, cfg.get("title"), None)
        state["project_id"] = up["project_id"]
        save_json(out_dir, "ontology", up)
        checkpoint()
        research_dir = cfg.get("research")
        if research_dir and not os.path.isabs(research_dir):
            research_dir = os.path.normpath(os.path.join(base, research_dir))   # relative to the config file
        if research_dir:
            try:
                vpath = research_dir if research_dir.endswith(".json") else os.path.join(research_dir, "voices.json")
                with open(vpath, encoding="utf-8") as f:
                    voices = json.load(f)
                c.data("PUT", f"/api/graph/project/{up['project_id']}/voices", json={"voices": voices}, timeout=60)
                rpath = os.path.join(os.path.dirname(vpath), "research.json")
                if os.path.exists(rpath):
                    with open(rpath, encoding="utf-8") as f:
                        save_json(out_dir, "research", json.load(f))
                log(f"research: {len(voices)} real voices attached to the project")
            except (OSError, ValueError, CLIError) as e:
                log(f"research skipped: {e}")
        if cfg.get("understand", True):
            try:
                prof = step_profile(c, up["project_id"], cfg.get("url"), None, False, cfg.get("brand"))
                save_json(out_dir, "product_profile", prof)
                state["profile"] = {"name": prof.get("name"), "one_liner": prof.get("one_liner"), "method": prof.get("method")}
            except CLIError as e:
                log(f"understand skipped: {e}")
        g = step_build_graph(c, up["project_id"])
        state["graph_id"] = g.get("graph_id")
        sim = step_create_sim(c, up["project_id"], g.get("graph_id"), cfg.get("platform") or "parallel")
        sid = state["simulation_id"] = sim["simulation_id"]
        checkpoint()
        step_prepare(c, sid, parallel=int(cfg.get("parallel") or DEFAULT_PARALLEL), persona_spec=persona_spec,
                     timeout=_prepare_timeout(persona_spec))
        collect(c, out_dir, state.get("project_id"), sid)
        state["export"] = do_export(out_dir, os.path.join(out_dir, "dashboard.html"), state["title"])
    elif not cfg.get("simulation_id"):
        # resuming this run folder: a simulation that stopped before its people were ready is prepared now
        # (an already prepared one answers at once)
        step_prepare(c, sid, parallel=int(cfg.get("parallel") or DEFAULT_PARALLEL), persona_spec=persona_spec,
                     timeout=_prepare_timeout(persona_spec))
    state["simulation_id"] = sid
    checkpoint()
    # the fit check runs again on every pass, so a config edited after the people were prepared is checked as it is now
    prof = _try("profiles", lambda: c.data("GET", f"/api/simulation/{sid}/profiles", params={"platform": "reddit"})) or {}
    all_people = [p for p in (prof.get("profiles") or []) if isinstance(p, dict)]
    sim_cfg = _try("config", lambda: c.data("GET", f"/api/simulation/{sid}/config")) or {}
    audience = [r for r in (sim_cfg.get("persona_index") or []) if isinstance(r, dict) and r.get("kind", "persona") == "persona"]
    try:      # an advisory check: it never stops the run
        state["fit_check"] = fit_check.check(cfg, audience or all_people, _brief_text(cfg, base),
                                             audience_available=bool(audience or all_people))
    except Exception as e:  # noqa: BLE001
        log(f"fit check skipped: {e}")
        state["fit_check"] = {}
    for line in fit_check.lines(state["fit_check"]) if state["fit_check"] else []:
        log(line)
    if isinstance(persona_spec, dict) and persona_spec.get("traits"):
        try:    # psychometric targets (#924): do the written people carry the asked distribution?
            pt = market_cli.load_service("persona_traits")
            state["trait_check"] = pt.check([r.get("psych_traits") or {} for r in audience],
                                            pt.parse_targets(persona_spec["traits"]))
            log(f"trait check ({state['trait_check']['verdict']}): {state['trait_check']['reading']}")
        except Exception as e:  # noqa: BLE001 - advisory, like the fit check
            log(f"trait check skipped: {e}")
    checkpoint()
    if not cfg.get("approve_spend"):
        people = [{"name": p.get("name"), "age": p.get("age"), "country": p.get("country"), "bio": str(p.get("bio") or "")[:120]}
                  for p in all_people][:60]
        if cfg.get("max_spend_usd"):
            save_spend_cap(c, cap_id, out_dir, state)
            disarm_spend_cap(c, cap_id)
            checkpoint()
        return {"stage": "personas_ready", "simulation_id": sid, "out_dir": state["out_dir"], "people": people,
                "spend_cap": state.get("spend_cap"), "fit_check": state.get("fit_check"),
                **({"trait_check": state["trait_check"]} if state.get("trait_check") else {}),
                "next": f'Review the people, then add "simulation_id": "{sid}" and "approve_spend": true to {path} and run again.'}

    steps = []
    try:   # a reached spend cap stops the steps; what they finished is still collected and exported
        posts = cfg.get("posts")
        events = cfg.get("events")
        if isinstance(posts, str):
            posts = load_json_list("@" + str(_cfg_path(base, posts)), "posts")
        if isinstance(events, str):
            events = load_json_list("@" + str(_cfg_path(base, events)), "events")
        if posts is not None or events is not None:
            step_events(c, sid, posts, events)
            steps.append("events")
        creatives = cfg.get("creatives")
        if creatives:
            if cfg.get("resume_steps") and state.get("feed_test") and market_cli.saved_step_usable(out_dir, "feed_test"):
                log("market-test: reusing completed feed test in this study cell")
            else:
                cpath = _cfg_path(base, creatives)
                if isinstance(creatives, (list, dict)):    # inline creatives: local image/video paths are relative to the config
                    inline = creatives.get("creatives") if isinstance(creatives, dict) else creatives
                    for cr in inline or []:
                        for k in ("image", "video"):
                            v = cr.get(k) if isinstance(cr, dict) else None
                            if isinstance(v, str) and v and not v.startswith(("data:", "https://", "/")):
                                cr[k] = os.path.join(base, v)
                arg = "@" + cpath if isinstance(cpath, str) and os.path.exists(cpath) else json.dumps(creatives)
                state["feed_test"] = quota.guarded("the feed test", lambda: market_cli.feedtest(
                    c, sid, arg, out_dir, log, None, None, int(cfg.get("waves") or 3), int(cfg.get("organic") or 5), None,
                    int(cfg.get("parallel") or DEFAULT_PARALLEL), int(cfg.get("exposures") or 2), True,
                    int(cfg.get("seeds_n") or 1), int(cfg.get("seed") or 5), vision=cfg.get("vision"),
                    wearout=cfg.get("wearout"), dwell=cfg.get("dwell")), log)
            steps.append("feed_test")
            checkpoint()
        if cfg.get("brain_response") and creatives:
            br = brain_module()
            if not br.enabled():
                log("market-test: brain_response is on but MM_BRAIN_RESPONSE_URL is not set; skipped")
            else:
                try:   # a research view next to the feed test; never stops the run, never changes a number
                    cpath = _cfg_path(base, creatives)
                    arg = "@" + cpath if isinstance(cpath, str) and os.path.exists(cpath) else creatives
                    raw, bdir = brain_creatives(arg, base)
                    state["brain_response"] = {k: v for k, v in br.run(raw, out_dir, bdir, log=log).items()
                                               if k in ("ok", "skipped", "attached_to_feed_test")}
                    steps.append("brain_response")
                except Exception as e:  # noqa: BLE001
                    log(f"market-test: brain response skipped: {e}")
                checkpoint()
        fg = cfg.get("focus_group")
        if isinstance(fg, dict) and fg.get("guide") and not (cfg.get("resume_steps") and state.get("focus_group")):
            guide = fg["guide"] if isinstance(fg["guide"], list) else [q for q in str(fg["guide"]).splitlines() if q.strip()]
            survey_cfg = cfg.get("survey") if isinstance(cfg.get("survey"), dict) else {}
            try:   # the offer and goal are copy under test: never blinded
                state["focus_group"] = market_cli.focus_group(
                    c, sid, guide, out_dir, log, int(fg.get("people") or 6), str(fg.get("segment") or ""),
                    str(fg.get("offer") or survey_cfg.get("offer") or ""), str(fg.get("goal") or survey_cfg.get("goal") or ""),
                    int(fg.get("rounds") or 1))
            except CLIError as e:
                if cap_id and spend_cap_stopped(e):
                    raise
                log(f"collect: skipped focus group: {e}")
                state["focus_group"] = None
            steps.append("focus_group")
            checkpoint()
        qcfg = cfg.get("questionnaire")
        if isinstance(qcfg, dict) and qcfg.get("questions") and not (cfg.get("resume_steps") and state.get("questionnaire")):
            try:
                state["questionnaire"] = market_cli.questionnaire(
                    c, sid, qcfg["questions"], out_dir, log, int(qcfg.get("people") or 0), str(qcfg.get("segment") or ""),
                    int(qcfg.get("seed") if qcfg.get("seed") is not None else 7))
            except CLIError as e:
                if cap_id and spend_cap_stopped(e):
                    raise
                log(f"collect: skipped questionnaire: {e}")
                state["questionnaire"] = None
            steps.append("questionnaire")
            checkpoint()
        emails = cfg.get("emails")
        if emails:
            epath = _cfg_path(base, emails)
            earg = "@" + epath if isinstance(epath, str) and os.path.exists(epath) else json.dumps(emails)
            try:
                state["email_test"] = quota.guarded("the email test", lambda: market_cli.emailtest(
                    c, sid, earg, out_dir, log, int(cfg.get("seed") or 5), int(cfg.get("parallel") or DEFAULT_PARALLEL),
                    cfg.get("list_size")), log)
                steps.append("email_test")
            except (ValueError, RuntimeError, CLIError) as e:
                if cap_id and spend_cap_stopped(e):
                    raise                          # the cap stops the run, not just this step
                log(f"email test skipped: {e}")
            checkpoint()
        survey = cfg.get("survey")
        rounds = int(cfg.get("rounds") or 0)
        if survey and rounds < 1:
            rounds = 1                      # the survey interviews a live simulation environment
        if rounds:
            live = _try("environment", lambda: c.data("POST", "/api/simulation/env-status", json={"simulation_id": sid})) if cfg.get("resume_steps") else None
            if cfg.get("resume_steps") and state.get("runner_status") in ("completed", "running") and (live or {}).get("env_alive"):
                log("market-test: reusing live interview environment in this study cell")
            else:
                rs = quota.guarded("the social rounds", lambda: step_start(
                    c, sid, cfg.get("platform") or "parallel", rounds, graph_memory=bool(cfg.get("graph_memory", True)), force=True,
                    herding_probe=cfg.get("herding_probe") or False), log)   # market_test.json decides: absent = off
                state["runner_status"] = rs.get("runner_status")
            steps.append(f"{rounds} rounds")
            checkpoint()
        if survey:
            if cfg.get("resume_steps") and state.get("survey") and market_cli.saved_step_usable(out_dir, "survey"):
                log("market-test: reusing completed survey in this study cell")
            else:
                msgs = survey.get("messages")
                if isinstance(msgs, str):
                    mp = _cfg_path(base, msgs)
                    # Study cells use absolute paths. They still denote files even when
                    # _cfg_path returns the same string, so always read an existing file.
                    msgs = read_messages("@" + mp) if isinstance(mp, str) and os.path.isfile(mp) else read_messages(msgs)
                state["survey"] = quota.guarded("the survey", lambda: step_survey(
                    c, sid, out_dir, survey.get("offer") or "", survey.get("goal") or "", msgs or [], bool(survey.get("split")),
                    survey.get("pricing"), ssr=survey.get("ssr", True) is not False, retest=int(survey.get("retest") or 0),
                    seed=int(cfg.get("seed", 11)), ssr_engine=survey.get("ssr_engine") or None,
                    objection_check=bool(survey.get("objection_check")),
                    settle=(survey.get("settle") if isinstance(survey.get("settle"), dict) else {} if survey.get("settle") else None),
                    estimate=survey.get("estimate", True) is not False, benchmark=survey.get("benchmark"),
                    flags=survey.get("flags") if isinstance(survey.get("flags"), dict) else None), log)
            steps.append("survey")
            checkpoint()
        pitch_cfg = cfg.get("pitch")
        if pitch_cfg:
            script = pitch_cfg.get("script") or ""
            sp = _cfg_path(base, script)
            script = read_text_arg("@" + sp) if isinstance(sp, str) and os.path.isfile(sp) else read_text_arg(script)
            rb = pitch_cfg.get("rebuttals")
            if isinstance(rb, str):
                rp = _cfg_path(base, rb)
                rb = read_text_arg("@" + rp) if isinstance(rp, str) and os.path.isfile(rp) else read_text_arg(rb)
            try:
                state["pitch"] = quota.guarded("the sales pitch", lambda: market_cli.pitch(
                    c, sid, out_dir, log, script or "", rb, str(cfg.get("brand") or ""),
                    str(pitch_cfg.get("channel") or "message"), pitch_cfg.get("segment")), log)
                steps.append("pitch")
            except (ValueError, RuntimeError, CLIError) as e:
                if cap_id and spend_cap_stopped(e):
                    raise                          # the cap stops the run, not just this step
                log(f"pitch skipped: {e}")
            checkpoint()
        panel_cfg = cfg.get("panel")
        if panel_cfg:
            collect(c, out_dir, state.get("project_id"), sid)
            try:
                state["panel"] = quota.guarded("the analyst panel", lambda: market_cli.panel(
                    c, sid, out_dir, log, int(panel_cfg.get("analysts") or 5), str(panel_cfg.get("brief") or ""),
                    load_bundle=exporter.load_run_dir), log)
                steps.append("panel")
            except (ValueError, RuntimeError, CLIError) as e:     # the dashboard and report still follow
                if cap_id and spend_cap_stopped(e):
                    raise                          # the cap stops the run, not just this step
                log(f"panel skipped: {e}")
                state.setdefault("errors", []).append(f"panel: {e}")
        if cfg.get("report") == "upstream" or cfg.get("engine_report"):
            rep = step_report(c, sid)
            state["report_id"] = rep.get("report_id")
            steps.append("engine report")
    except (CLIError, RuntimeError) as e:
        if not (cap_id and spend_cap_stopped(e)):
            raise
        log(f"market-test: spend cap reached during the steps ({e}); exporting what finished")
        state.setdefault("errors", []).append(f"spend cap reached: {e}")
        state["stopped_by_spend_cap"] = True
    collect(c, out_dir, state.get("project_id"), sid, state.get("report_id"))
    if cfg.get("study_cell"):
        market_cli.prune_unrequested_study_artifacts(out_dir, cfg)
    save_spend_cap(c, cap_id, out_dir, state)
    state["export"] = do_export(out_dir, os.path.join(out_dir, "dashboard.html"), state["title"])
    if cfg.get("report", True) and cfg.get("report") != "upstream":
        try:
            state["report"] = quota.guarded("the report", lambda: market_cli.report(
                c, sid, out_dir, log, load_bundle=exporter.load_run_dir, brand=str(cfg.get("brand") or "")), log)
            steps.append("report")
        except (ValueError, RuntimeError, CLIError) as e:     # the data-only dashboard is still written
            log(f"report skipped: {e}")
            state.setdefault("errors", []).append(f"report: {e}")
        collect(c, out_dir, state.get("project_id"), sid, state.get("report_id"))
        save_spend_cap(c, cap_id, out_dir, state)
        state["export"] = do_export(out_dir, os.path.join(out_dir, "dashboard.html"), state["title"])
    disarm_spend_cap(c, cap_id)
    state["finished_at"] = datetime.now().isoformat()
    checkpoint()
    summary = {}
    try:
        with open(state["export"]["summary_json"], encoding="utf-8") as f:
            summary = json.load(f)
    except (OSError, ValueError, KeyError):
        pass
    result = {"stage": "done", "steps": steps, "simulation_id": sid, "dashboard": state["export"]["html"],
              "decision": summary.get("decision"), "verdicts": (summary.get("marketing") or {}).get("verdicts")}
    if state.get("spend_cap"):
        result["spend_cap"] = state["spend_cap"]
    hook = notify_webhook({"event": "market_test.finished", "name": cfg.get("name"), "title": cfg.get("title"), "run_dir": state["out_dir"],
                           "simulation_id": sid, "decision": summary.get("decision"), "steps": steps,
                           "files": {k: v for k, v in (state.get("export") or {}).items() if isinstance(v, str)}},
                          cfg.get("webhook"))
    if hook:
        result["webhook"] = hook
    return result


def cmd_captions(c: Client, a) -> Any:
    brief = read_text_arg(a.brief) or ""
    objections: List[str] = []
    if a.run_dir:
        try:
            with open(os.path.join(a.run_dir, "summary.json"), encoding="utf-8") as f:
                mk = (json.load(f).get("marketing") or {})
            objections = [o.get("label") for o in (mk.get("objections") or []) if o.get("label")][:6]
        except (OSError, ValueError):
            log(f"captions: no summary.json in {a.run_dir}; writing without objections")
    data = c.data("POST", "/api/simulation/captions",
                  json={"brief": brief, "platform": a.platform, "n": a.n, "audience": a.audience,
                        "objections": objections, "tone": a.tone, "language": a.language}, timeout=180)
    caps = data.get("captions") or []
    out = a.out or f"captions_{a.platform}.json"
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"platform": a.platform, "captions": caps,
                   "creatives": [{"id": cp["id"], "platform": a.platform, "format": cp.get("format") or "image",
                                  "page": a.page or "Brand", "text": cp["text"], "headline": cp.get("hook"),
                                  "cta": cp.get("cta"), "media": cp.get("media"), "name": cp.get("angle")} for cp in caps],
                   "posts": [{"agent": a.page or 0, "platform": a.platform if a.platform in ("twitter", "reddit") else "both",
                              "content": cp["text"]} for cp in caps]}, f, ensure_ascii=False, indent=2)
    log(f"captions: wrote {len(caps)} to {out} (use as --creatives, --posts or --messages)")
    return {"file": os.path.abspath(out), "captions": [{"angle": cp["angle"], "hook": cp["hook"]} for cp in caps]}


def cmd_pitch(c: Client, a) -> Any:
    out_dir = _run_dir_for(a)
    script = read_text_arg(a.script) or ""
    rebuttals = read_text_arg(a.rebuttals) if a.rebuttals else None
    try:
        res = market_cli.pitch(c, a.simulation, out_dir, log, script, rebuttals, a.product or "", a.channel,
                               a.segment, a.agents, a.batch)
    except (ValueError, RuntimeError, OSError) as e:
        raise CLIError(str(e))
    return _reexport(c, a, out_dir, res)


def cmd_ideas(c: Client, a) -> Any:
    rows = load_json_list(a.rows, "rows") if a.rows else None
    profile = None
    if a.run_dir:
        try:
            with open(os.path.join(a.run_dir, "product_profile.json"), encoding="utf-8") as f:
                profile = json.load(f)
        except (OSError, ValueError):
            profile = None
    try:
        res = market_cli.ideas(c, a.run_dir, log, a.ads, rows, a.brand or "", read_text_arg(a.brief) or "", a.n, a.out,
                               profile=profile)
    except (ValueError, RuntimeError, OSError) as e:
        raise CLIError(str(e))
    if a.run_dir and os.path.exists(os.path.join(a.run_dir, "run_manifest.json")):
        res["export"] = do_export(a.run_dir, os.path.join(a.run_dir, "dashboard.html"), None)
    return res


def cmd_ad_patterns(c: Optional[Client], a) -> Any:
    try:
        rows = market_cli._load_json_arg(a.rows) if a.rows else None
        if isinstance(rows, dict):
            rows = rows.get("ads") or rows.get("rows") or rows
        if rows is not None and not isinstance(rows, list):
            raise ValueError("--rows must be a JSON list of ad objects (or @file with one)")
        res = market_cli.ad_patterns(c, log, a.ads, rows, a.run_dir, a.out, a.engine, a.brand or "", a.max_ads, a.now,
                                     vision=a.vision)
    except (ValueError, RuntimeError, OSError) as e:
        raise CLIError(str(e))
    if a.run_dir and os.path.exists(os.path.join(a.run_dir, "run_manifest.json")):
        res["export"] = do_export(a.run_dir, os.path.join(a.run_dir, "dashboard.html"), None)
    return res


def cmd_choice_test(c: Client, a) -> Any:
    out_dir = a.run_dir or os.path.join("mirofish_runs", a.simulation)
    try:
        spec = market_cli._load_json_arg(a.spec)
        if not isinstance(spec, dict):
            raise ValueError("--spec must be a JSON object")
        res = market_cli.choice_test(c, a.simulation, a.kind, spec, out_dir, log, a.limit, a.segment or "")
    except (ValueError, RuntimeError, OSError) as e:
        raise CLIError(str(e))
    if a.real:
        if a.kind != "conjoint":
            raise CLIError("choice-test: --real calibrates a conjoint only (use calibrate for rates)")
        try:
            cal = calibrate_conjoint(out_dir, a.real, spec.get("price_attribute"))
        except (ValueError, OSError, KeyError) as e:
            raise CLIError(f"choice-test: the conjoint ran, but calibrating it with {a.real} failed: {e}")
        log("choice-test: " + cal["reading"])
        res["calibrated"] = {"reading": cal["reading"], **cal.pop("_paths")}
    if os.path.exists(os.path.join(out_dir, "run_manifest.json")):
        res["export"] = do_export(out_dir, os.path.join(out_dir, "dashboard.html"), None)
    return res


def cmd_ask(c: Client, a) -> Any:
    history = market_cli._load_json_arg(a.history) if a.history else []
    res = c.data("POST", "/api/simulation/ask", json={"simulation_id": a.simulation, "agent_id": a.person,
                                                       "message": read_text_arg(a.message), "history": history}, timeout=300)
    if a.history and a.history.startswith("@"):       # keep the conversation going with the same file
        path = a.history[1:]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(list(history) + [{"role": "user", "text": read_text_arg(a.message)},
                                       {"role": "person", "text": res.get("reply")}], f, ensure_ascii=False, indent=2)
    return res


def cmd_focus_group(c: Client, a) -> Any:
    out_dir = a.run_dir or os.path.join("mirofish_runs", a.simulation)
    guide = [q for q in read_text_arg(a.guide).splitlines() if q.strip().strip("-* ")]
    guide = [q.strip().lstrip("-* ").strip() for q in guide]
    try:
        res = market_cli.focus_group(c, a.simulation, guide, out_dir, log, a.people, a.segment or "", a.offer or "",
                                     a.goal or "", a.rounds, a.agents)
    except (ValueError, RuntimeError, OSError) as e:
        raise CLIError(str(e))
    if os.path.exists(os.path.join(out_dir, "run_manifest.json")):
        res["export"] = do_export(out_dir, os.path.join(out_dir, "dashboard.html"), None)
    return res


def _brief_text(cfg: Dict[str, Any], base: str) -> str:
    """The market test's question as text: the file's contents when 'requirement' names a file."""
    req = cfg.get("requirement") or ""
    if not isinstance(req, str):
        return ""
    try:
        path = _cfg_path(base, req.lstrip("@"))
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                return f.read()[:20000]
    except (OSError, ValueError, UnicodeDecodeError):
        pass
    return req


def record_provenance(c, state: Dict[str, Any], cfg: Optional[Dict[str, Any]] = None) -> None:
    """What makes a run describable and repeatable: models, engine commit, this CLI's prompt code, seeds, approvals.
    Never fails a run: a backend without the endpoint just leaves the model list empty."""
    try:
        server = c.data("GET", "/api/simulation/provenance", timeout=15) or {}
    except Exception:  # noqa: BLE001 - an older backend
        server = {}
    services = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "services")
    digest, hashed = hashlib.sha256(), 0
    for name in sorted(os.listdir(services)) if os.path.isdir(services) else []:
        if name.endswith(".py"):           # the prompts live in these files: a changed hash means changed prompts
            with open(os.path.join(services, name), "rb") as f:
                digest.update(name.encode() + b"\0" + f.read())
            hashed += 1
    cfg = cfg or {}
    # The backend's own reading of MM_CLAUDE_EFFORT (the server process may differ from this shell). Fall back to this
    # shell's value only for an older backend; same reading as anthropic_native: unset is low, empty is the model default.
    effort = server.get("effort") or os.environ.get("MM_CLAUDE_EFFORT", "low").strip().lower() or "model default"
    state["provenance"] = {
        "models": server.get("models") or [], "engine": server.get("engine") or {}, "effort": effort,
        "services_hash": digest.hexdigest()[:16] if hashed else None,
        "recorded_at": server.get("at") or datetime.now().isoformat(timespec="seconds"),
        "seeds": {k: cfg.get(k) for k in ("seed", "seeds_n") if cfg.get(k) is not None},
        "spend_approved": bool(cfg.get("approve_spend")) if "approve_spend" in cfg else None,
        "max_spend_usd": cfg.get("max_spend_usd"),
    }


def cmd_forecast(c: Optional[Client], a) -> Any:
    import forecast_ledger as fl
    ledger = a.ledger or os.path.join("mirofish_runs", "forecast_ledger.jsonl")
    try:
        if a.action == "lock":
            if not a.run_dir:
                raise ValueError("forecast lock needs --run-dir")
            bundle = exporter.load_run_dir(a.run_dir)
            summary_path = os.path.join(a.run_dir, "summary.json")
            if not bundle.get("summary") and os.path.exists(summary_path):   # written by export; not part of the bundle
                with open(summary_path, encoding="utf-8") as f:
                    bundle["summary"] = json.load(f)
            entry = fl.lock(bundle, a.run_dir, ledger, a.note or "", a.due or "", a.tolerance)
            log(f"forecast: locked {entry['id']} (sha256 {entry['sha256']}). Publish the hash or commit {ledger} "
                "somewhere public for an outside timestamp.")
            return {"locked": entry, "ledger": os.path.abspath(ledger)}
        if a.action == "score":
            if not a.run_dir or not a.actual:
                raise ValueError("forecast score needs --run-dir and --actual @real.json")
            actual = market_cli._load_json_arg(a.actual)
            if not isinstance(actual, dict):
                raise ValueError("--actual must be a JSON object: {rate, segment_rates, message_rates, creative_rates, decision_held}")
            entry = fl.score(a.run_dir, actual, ledger, a.source or "")
            r = entry["result"]
            log(f"forecast: {entry['id']} scored, {r['hits']} of {r['total']} checks hit")
            return {"scored": entry, "ledger": os.path.abspath(ledger)}
        md = fl.table(ledger)
        out = a.out or os.path.splitext(ledger)[0] + ".md"
        with open(out, "w", encoding="utf-8") as f:
            f.write(md)
        return {"table": os.path.abspath(out), "entries": len(fl.read_ledger(ledger))}
    except (ValueError, OSError) as e:
        raise CLIError(f"forecast {a.action}: {e}")


def _split_arg(v: Optional[str]) -> Optional[List[float]]:
    if not v:
        return None
    try:
        parts = [float(x) for x in str(v).replace(":", ",").split(",") if x.strip()]
    except ValueError:
        raise CLIError(f"expected numbers separated by commas, e.g. 50,50 (got {v})")
    return parts or None


def _map_arg(v: Optional[List[str]]) -> Optional[Dict[str, str]]:
    """--map A=#1 --map B=#2 (or A=#1,B=#2): real variant -> simulated arm id or label."""
    if not v:
        return None
    out: Dict[str, str] = {}
    for part in (p for item in v for p in str(item).split(",") if p.strip()):
        real, sep, sim = part.partition("=")
        if not sep or not real.strip() or not sim.strip():
            raise CLIError(f"abtest: --map takes real=simulated pairs like A=#1 (got {part})")
        if real.strip() in out:
            raise CLIError(f"abtest: --map names {real.strip()} twice")
        out[real.strip()] = sim.strip()
    return out


def _guardrail_check(a) -> Dict[str, Any]:
    """Does the run's real abtest.json hold the decision back on a guardrail? The same rule the dashboard's decision
    card and the market report apply (app/services/guardrail_rule.py). Reads only; the decision changes on export."""
    if not a.run_dir:
        raise ValueError("abtest guardrail-check needs --run-dir")
    rule = market_cli.load_service("guardrail_rule")
    path = (a.real[1:] if a.real.startswith("@") else a.real) if a.real else os.path.join(a.run_dir, "abtest.json")
    if not os.path.isfile(path):
        return {"hold": None, "note": f"no real A/B test at {path}, so the guardrail rule does not apply"}
    with open(path, encoding="utf-8") as f:
        res = json.load(f)
    decision = None
    sp = os.path.join(a.run_dir, "summary.json")
    if os.path.isfile(sp):
        with open(sp, encoding="utf-8") as f:
            decision = (json.load(f) or {}).get("decision")
    h = rule.hold(res)
    after = rule.apply(decision, res) if decision else None
    if h:
        log("abtest: " + h["line"])
    return {"hold": h, "abtest": os.path.abspath(path), "evidence": "real",
            "decision_before": (decision or {}).get("capped_from") or (decision or {}).get("decision"),
            "decision_after": (after or {}).get("decision") if after else None,
            "note": (h["line"] if h else "The real A/B test does not hold the decision on a guardrail.")
            + ("" if decision else " The run has no decision yet (export it first).")}


def cmd_abtest(c: Optional[Client], a) -> Any:
    """Real A/B test results: analyze them, plan a test (from a baseline or a run's simulated split), or score a run's
    simulated winner against the real result. Offline, stdlib only, no model calls."""
    ab = market_cli.load_service("abtest")
    try:
        if a.action == "analyze":
            if not a.data:
                raise ValueError("abtest analyze needs --data results.csv or @rows.json")
            data = a.data[1:] if a.data.startswith("@") else a.data
            if not os.path.isfile(data):
                if a.data.strip()[:1] not in "[{":
                    raise ValueError(f"data file not found: {data}")
                data = json.loads(a.data)                       # inline JSON rows
            out = a.out or "abtest.json"
            if isinstance(data, str):                           # never overwrite the rows with the summary
                src = os.path.realpath(data)
                for target in (out, os.path.splitext(out)[0] + ".md"):
                    if os.path.realpath(target) == src:
                        raise ValueError(f"the output {target} is the input data file; pass --out to write elsewhere")
            res = ab.analyze(data, control=a.control, split=_split_arg(a.split), metric=a.metric, exposure=a.exposure,
                             guardrails=a.guardrail or [], sequential=a.sequential, seed=a.seed, alpha=a.alpha,
                             power=a.power, tau=a.tau, min_lift=a.min_lift, correction=a.correction,
                             segment_field=a.segment_field, per_user=a.per_user, covariate=a.covariate,
                             covariate_run=a.covariate_run, look=a.look, looks=a.looks, spending=a.spending,
                             fractions=_split_arg(a.fractions))
            paths = ab.save(res, out)
            v = res["verdict"]
            log(f"abtest: {v['headline']} (real data, {len(res['arms'])} variants, control {res['control']})")
            return {"verdict": v["headline"], "decision": v["decision"], "evidence": "real", **paths}
        if a.action == "plan":
            if a.run_dir:
                res = ab.plan_from_simulation(a.run_dir, baseline=a.baseline, control=a.control, alpha=a.alpha,
                                              power=a.power, daily_traffic=a.daily)
            else:
                if a.baseline is None:
                    raise ValueError("abtest plan needs --baseline (e.g. 0.03) or --run-dir")
                res = ab.plan(a.baseline, mde_abs=a.mde_abs, mde_rel=a.mde_rel, alpha=a.alpha, power=a.power,
                              arms=a.arms, daily_traffic=a.daily, n=a.n, looks=a.looks, spending=a.spending,
                              fractions=_split_arg(a.fractions))
            if a.out:
                os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
                with open(a.out, "w", encoding="utf-8") as f:
                    json.dump(res, f, ensure_ascii=False, indent=2)
                with open(os.path.splitext(a.out)[0] + ".md", "w", encoding="utf-8") as f:
                    f.write(ab.render_plan_markdown(res))
            return res
        if a.action == "guardrail-check":
            return _guardrail_check(a)
        if not a.run_dir or not a.real:
            raise ValueError("abtest score needs --run-dir and --real abtest.json")
        real = market_cli._load_json_arg(a.real if a.real.startswith("@") else "@" + a.real)
        res = ab.score_simulation(a.run_dir, real, ledger=a.ledger, source=a.source or "", control=a.control,
                                  mapping=_map_arg(a.map))
        r = res["result"]
        log(f"abtest: scored the simulated split in {res['run']} against the real test, {r['hits']} of {r['total']} "
            f"checks hit; appended to {res['ledger']}")
        return res
    except (ValueError, OSError) as e:
        raise CLIError(f"abtest {a.action}: {e}")


def cmd_experiment_sync(c: Optional[Client], a) -> Any:
    """Pull a real experiment's per-variant results from GrowthBook or PostHog (read-only GETs; the key comes from
    GROWTHBOOK_API_KEY / POSTHOG_API_KEY and is never saved), analyse them into the run's abtest.json and, with an
    explicit --map, score the run's simulated split test and append the score to the forecast ledger."""
    import experiment_sync as es
    try:
        res = es.pull(a.platform, a.experiment, a.run_dir, base_url=a.api_url, project=a.project, metric=a.metric,
                      mapping=_map_arg(a.map), control=a.control, guardrails=a.guardrail or [], ledger=a.ledger,
                      allow_custom_host=bool(a.allow_custom_host))
    except (ValueError, OSError) as e:
        raise CLIError(f"experiment-sync {a.action}: {e}")
    if res.get("replaced"):
        log("experiment-sync: " + res["replaced"]["note"])
    log(f"experiment-sync: {res['verdict']} (real data from {res['platform']} experiment {res['experiment']})")
    if res.get("score"):
        log(f"experiment-sync: scored the simulated split, {res['score']['hits']} of {res['score']['total']} checks "
            f"hit; appended to {res['score']['ledger']}")
    elif res.get("score_note"):
        log("experiment-sync: " + res["score_note"])
    return res


def cmd_mmm(c: Optional[Client], a) -> Any:
    """MMM bridge: export a real lift test as a Meridian ROI prior, import a team's MMM response curves, and split a
    budget under those curves (greedy marginal return). Offline, stdlib only; nothing here is simulated."""
    import mmm_bridge as mb
    runs = a.runs or "mirofish_runs"
    try:
        if a.action == "export-priors":
            if not a.abtest or a.spend is None:
                raise ValueError("export-priors needs --abtest abtest.json and --spend (the channel's spend in the test)")
            with open(a.abtest[1:] if a.abtest.startswith("@") else a.abtest, encoding="utf-8") as f:
                res = json.load(f)
            entry = mb.export_priors(res, a.channel, a.spend, a.value_per_conversion, a.variant, a.exposed,
                                     a.allow_null, a.start, a.end, source=os.path.abspath(a.abtest.lstrip("@")))
            out = a.out or "priors.json"
            existing = None
            if os.path.isfile(out):
                with open(out, encoding="utf-8") as f:
                    existing = json.load(f)
            doc = mb.merge_priors(existing, entry)
            paths = mb.write(doc, out, mb.priors_markdown(doc))
            r = entry["roi"]
            log(f"mmm: {entry['channel']} ROI {r['value']:.4g} ({r['lo']:.4g} to {r['hi']:.4g}) from the real test; "
                f"LogNormal mu {entry['prior']['mu']:.4f}, sigma {entry['prior']['sigma']:.4f}")
            return {"priors": paths["json"], "markdown": paths["markdown"], "channel": entry["channel"],
                    "evidence": entry["evidence"], "roi": entry["roi"], "prior": entry["prior"],
                    "incremental_conversions": entry["incremental_conversions"], "channels": doc["channel_order"],
                    "meridian_code": doc["meridian_code"]}
        if a.action == "import-curves":
            if not a.file:
                raise ValueError("import-curves needs --file curves.json or curves.csv")
            doc = mb.import_curves(a.file, a.out or os.path.join(runs, mb.CURVES_FILE), a.source or "",
                                   a.period or "week")
            log(f"mmm: imported {len(doc['channels'])} response curves into {doc['saved']}")
            return {"curves": doc["saved"], "evidence": doc["evidence"], "channels": list(doc["channels"]),
                    "described": doc["described"], "note": doc.get("note")}
        if a.total is None:
            raise ValueError("budget needs --total (budget per period)")
        cpath = a.curves or os.path.join(runs, mb.CURVES_FILE)
        if not os.path.isfile(cpath):
            raise ValueError(f"no imported curves at {cpath}: run `mmm import-curves --file curves.json` first")
        with open(cpath, encoding="utf-8") as f:
            doc = json.load(f)
        b = mb.budget(doc, a.total, a.step)
        paths = mb.write(b, a.out or os.path.join(runs, mb.BUDGET_FILE), mb.budget_markdown(b))
        log("mmm: " + b["notes"][0])
        return {**b, "saved": paths["json"], "markdown": paths["markdown"]}
    except (ValueError, OSError) as e:
        raise CLIError(f"mmm {a.action}: {e}")


def cmd_scorecard(c: Optional[Client], a) -> Any:
    """Track record: every simulated-vs-real comparison in the runs folder (ledger, backtests, calibrations, A/B scores)."""
    import scorecard as sc_mod
    runs = a.runs or "mirofish_runs"
    sc = sc_mod.build(runs, a.ledger)
    paths = sc_mod.write(sc, a.out or os.path.join(runs, "scorecard.json"))
    log(f"scorecard: {sc['n_comparisons']} simulated-vs-real comparisons across {sc['n_runs']} runs")
    for line in sc["shows"][:3]:
        log("scorecard: " + line)
    return {"scorecard": paths["json"], "markdown": paths["markdown"], "comparisons": sc["n_comparisons"],
            "runs": sc["n_runs"], "preregistered": sc["preregistered"], "misses": sc["misses"],
            "types": {k: (t["reading"] if not t["judged"] else {"n": t["n"], "winner_hit": t["winner_hit"],
                                                               "median_abs_error_points": t["median_abs_error_points"],
                                                               "median_ratio": t["median_ratio"]})
                      for k, t in sc["types"].items()},
            "bias": {k: b["reading"] for k, b in sc["bias"].items()},
            "shows": sc["shows"], "cannot_show": sc["cannot_show"], "skipped": sc["notes"]}


def run_index_module():
    """[run-index] backend/app/services/run_index loaded by path as a package (stdlib only, no Flask app needed)."""
    import importlib.util
    name = "mm_run_index"
    if name in sys.modules:
        return sys.modules[name]
    folder = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "services", "run_index")
    spec = importlib.util.spec_from_file_location(name, os.path.join(folder, "__init__.py"), submodule_search_locations=[folder])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def _run_folder(a) -> str:
    if not a.run_dir or not os.path.isdir(a.run_dir):
        raise CLIError("--run-dir must be a saved run folder")
    return a.run_dir


def cmd_index(c: Optional[Client], a) -> Any:
    """[run-index] Build (or reuse) the run's local SQLite index and graph; no model call."""
    ri = run_index_module()
    try:
        ix = ri.open_index(_run_folder(a))
    except RuntimeError as e:                        # IndexBusy, IndexBuildFailed
        raise CLIError(str(e))
    meta = ix.meta()
    log(f"index: {'built' if ix.built else 'up to date'} {ix.path}")
    return {"index": str(ix.path), "built": ix.built, "build_ms": meta.get("build_ms"), "build_cpu_ms": meta.get("build_cpu_ms"),
            "counts": meta.get("counts"), "problems": ix.rows("SELECT file, status, note FROM sources WHERE status IN "
                                                             "('corrupt', 'unreadable', 'too_large')")}


def cmd_query(c: Optional[Client], a) -> Any:
    """[run-index] Ask the run's index: a question_spec (--spec), a plain request (--ask), a search (--search), a graph
    walk (--graph) or the results summary (--results). Offline and free."""
    ri = run_index_module()
    run = _run_folder(a)
    try:
        if a.spec:
            spec = json.loads(read_text_arg(a.spec) or "")
            return ri.query(run, spec)
        if a.ask:
            out = ri.answer(run, a.ask)
            if not out:
                raise CLIError("not a request the index answers without a model; try --spec, --search or --results")
            log(out["message"])
            return out
        if a.search:
            return ri.search(run, a.search, json.loads(a.filters) if a.filters else None, limit=a.limit)
        if a.graph:
            spec = json.loads(read_text_arg(a.graph) or "{}")
            allowed = {"start", "relation", "depth", "pattern", "direction", "verdict", "objection", "target", "limit"}
            if not isinstance(spec, dict) or set(spec) - allowed:
                raise CLIError("--graph takes an object with: " + ", ".join(sorted(allowed)))
            return ri.graph(run, **spec)
        return ri.results_summary(run)
    except (ValueError, RuntimeError) as e:          # QueryError, bad JSON, IndexBusy, IndexBuildFailed
        raise CLIError(str(e))


def cmd_library(c: Optional[Client], a) -> Any:
    """Experiment library: index every run, real A/B test and ledger row in the runs folder; search it offline; win
    rates with n and Wilson intervals. index and stats write library.json/.md into the runs folder."""
    import library as lb
    runs = a.runs or "mirofish_runs"
    lib = lb.index(runs)
    if a.action == "search":
        if not (a.q or "").strip():
            raise CLIError("library search needs --q \"words to find\"")
        hits = lb.search(lib, a.q, a.limit)
        log(f"library: {len(hits)} of {len(lib['entries'])} entries match '{a.q}'")
        return {"query": a.q, "matches": hits, "entries": len(lib["entries"]), "markdown": lb.search_markdown(a.q, hits)}
    st = lb.stats(lib, runs, a.ledger)
    paths = lb.write(lib, st, runs)
    n = lib["counts"]
    log(f"library: {n['runs']} simulated runs, {n['real_tests']} real A/B tests, {n['ledger_rows']} ledger rows; "
        f"wrote {paths['json']}")
    if a.action == "index":
        return {"library": paths["json"], "markdown": paths["markdown"], **n, "skipped": lib["notes"]}
    return {"library": paths["json"], "markdown": paths["markdown"], **n,
            "win_rates": [r["reading"] for r in st["win_rates"]],
            "simulated_vs_real": st["simulated_vs_real"]["reading"],
            "top_audiences": st["top_audiences"], "top_messages": st["top_messages"]}


def cmd_geo(c: Optional[Client], a) -> Any:
    """Geo-holdout test: plan (test and control markets, power, minimum detectable lift, weeks) from real market history,
    or analyze a finished test with a synthetic control and a placebo interval. Offline, stdlib only."""
    import geo as gm
    try:
        if not os.path.isfile(a.history):
            raise ValueError(f"no history file at {a.history}")
        anchor = gm._parse_date(a.start) if a.action == "analyze" and a.start else None
        hist = gm.read_history(a.history, kpi=a.kpi, date_col=a.date_col, market_col=a.market_col, anchor=anchor)
        treated = [x.strip() for x in (a.treated or "").split(",") if x.strip()] or None
        if a.action == "plan":
            lift, info = a.lift, None
            if a.run_dir:
                if a.lift is not None:
                    raise ValueError("pass --lift or --run-dir, not both")
                info = gm.simulated_lift(a.run_dir)
                lift = info["planning_lift"]
            if lift is not None and not (0 < lift < 1):
                raise ValueError("--lift must be a relative lift above 0 and below 1, e.g. 0.05")
            res = gm.plan(hist, treat=a.treat, weeks=a.weeks, lift=lift, sims=a.sims, seed=a.seed, treated=treated,
                          controls=a.controls, lift_info=info)
            default = os.path.join(a.run_dir, "geo_plan.json") if a.run_dir else \
                os.path.join(os.path.dirname(os.path.abspath(a.history)), "geo_plan.json")
        else:
            if not treated or not a.start:
                raise ValueError("geo analyze needs --treated A,B and --start 2026-11-01")
            res = gm.analyze(hist, treated, a.start, a.end, controls=a.controls)
            default = os.path.join(os.path.dirname(os.path.abspath(a.history)), "geo_analysis.json")
        out = a.out or default
        if not out.lower().endswith(".json"):
            raise ValueError("the output must be a .json file; the Markdown report is written beside it")
        md = os.path.splitext(out)[0] + ".md"
        if os.path.realpath(a.history) in (os.path.realpath(out), os.path.realpath(md)):
            raise ValueError("the output is the history file; pass --out to write elsewhere")
        paths = gm.write(res, out)
    except (ValueError, OSError) as e:
        raise CLIError(f"geo {a.action}: {e}")
    log(f"geo {a.action}: {res['reading']}")
    keys = (("treated", "power", "mde", "weeks_needed", "planning_lift", "planning_lift_info", "evidence")
            if a.action == "plan" else ("treated", "lift", "ci", "incremental", "incremental_ci", "interval_basis",
                                        "significant", "evidence"))
    return {"reading": res["reading"], **{k: res.get(k) for k in keys}, **paths}


def cmd_norms(c: Optional[Client], a) -> Any:
    """Category norms from saved runs (simulated) and imported real results (real), kept apart. build writes
    <runs>/norms.json/.md; show writes <run>/norms_position.json/.md with percentile badges for the dashboard."""
    import norms as nm
    if a.run_dir and not os.path.isdir(a.run_dir):
        raise CLIError(f"norms: no run folder at {a.run_dir}")
    runs = a.runs or (os.path.dirname(os.path.abspath(a.run_dir)) if a.run_dir else "mirofish_runs")
    store = nm.build(runs, a.real or [])
    if a.action == "build":
        paths = nm.write(store, os.path.join(runs, "norms.json"), nm.markdown(store))
        shown = sum(1 for g in store["simulated"].values() if g["shown"])
        log(f"norms: {store['n_runs']} runs, {store['n_real_sources']} real sources; {shown} simulated norms with "
            f"{nm.MIN_RUNS}+ runs")
        return {"norms": paths["json"], "markdown": paths["markdown"], "runs": store["n_runs"],
                "real_sources": store["n_real_sources"], "simulated_norms_shown": shown,
                "real_norms_shown": sum(1 for g in store["real"].values() if g["shown"]), "skipped": store["notes"]}
    if not a.run_dir:
        raise CLIError("norms show needs --run-dir")
    pos = nm.show(store, a.run_dir, a.category, a.platform, a.market)
    paths = nm.write(pos, os.path.join(a.run_dir, "norms_position.json"), nm.position_markdown(pos))
    shown = [r for r in pos["rows"] if r["shown"]]
    log(f"norms: {len(shown)} of {len(pos['rows'])} simulated scores have a norm ({nm.MIN_RUNS}+ earlier runs)")
    return {"position": paths["json"], "markdown": paths["markdown"], "simulated": True, "dims": pos["dims"],
            "rows": [{k: r.get(k) for k in ("metric", "platform", "value", "percentile", "n", "group", "note", "real_norm")}
                     for r in pos["rows"]]}


def cmd_bass(c: Optional[Client], a) -> Any:
    """Bass diffusion launch curve fitted to the simulated adoption over the social rounds (simulated), projected over
    --periods and locked into the forecast ledger; --score checks a locked curve against real sales."""
    import bass as bs
    if not os.path.isdir(a.run_dir):
        raise CLIError(f"bass: no run folder at {a.run_dir}")
    ledger = a.ledger or os.path.join(os.path.dirname(os.path.abspath(a.run_dir)), "forecast_ledger.jsonl")
    try:
        if a.score:
            actual = market_cli._load_json_arg(a.score if a.score.startswith("@") else "@" + a.score)
            res = bs.score(a.run_dir, actual, ledger, a.source or "")
            r = res["result"]
            log(f"bass: scored the locked curve over {r['periods']} periods; cumulative MAPE {r['mape_cumulative']}%")
            return res
        series = _split_arg(a.series) if a.series else None
        res = bs.analyze(a.run_dir, series=series, market_size=a.market_size, periods=a.periods, reps=a.bootstrap,
                         seed=a.seed)
        if a.no_lock:
            pass
        elif os.path.exists(os.path.join(a.run_dir, "bass_lock.json")):
            res["lock_note"] = "already locked: bass_lock.json exists, so this fit was not locked again"
        elif res["projection"]["unit"] == bs.SIM_UNIT and not a.lock:
            # a lock is once per run, so by default it is kept for a curve that real sales can score
            res["lock_note"] = ("not locked: the curve is in simulated people"
                                + (" (the panel size is unknown, so --market-size could not scale it)" if a.market_size
                                   else "") + ". Give --market-size to lock a curve that can be scored against real "
                                "sales, or --lock to lock it anyway (it cannot be scored)")
        else:
            res["lock"] = bs.lock(res, a.run_dir, ledger, a.note or "", a.due or "")
    except ValueError as e:
        raise CLIError(f"bass: {e}")
    paths = bs.write(res, a.run_dir, a.out)
    f = res["fit"]
    log(f"bass: simulated p {f['p']:.3g}, q {f['q']:.3g}, m {f['m']:.3g} simulated people"
        + (f"; locked as {res['lock']['id']}" if res.get("lock") else ""))
    return {"bass": paths["json"], "markdown": paths["markdown"], "evidence": "simulated", "fit": f,
            "ultimate_adopters": res["projection"]["ultimate_adopters"], "unit": res["projection"]["unit"],
            "lock": res.get("lock"), "lock_note": res.get("lock_note"), "label": res["label"]}


def cmd_triage(c: Optional[Client], a) -> Any:
    """Narrow many simulated variants to the few worth a real test, and size that test."""
    import triage as tr
    if not os.path.isdir(a.run_dir):
        raise CLIError(f"triage: no run folder at {a.run_dir}")
    try:
        data = tr.load(a.run_dir, a.source)
        t = tr.triage(data, top=a.top, baseline=a.baseline, daily=a.daily, control=a.control)
        paths = tr.write(t, a.run_dir, a.out)
    except ValueError as e:
        raise CLIError(str(e))
    p = t["plan"]
    log(f"triage: {t['source']} test, {len(t['variants'])} variants; test {', '.join(t['test_for_real'])} for real, "
        f"drop {len(t['drop'])}" + (f"; {p['n_per_arm']:,} per arm" if p["n_per_arm"] else "")
        + (f", about {p['days']} days" if p["days"] else ""))
    return {"triage": paths["json"], "markdown": paths["markdown"], "simulated": True, "source": t["source"],
            "leader": t["leader"], "test_for_real": t["test_for_real"], "control": t["control"],
            "cannot_separate": t["cannot_separate"], "drop": t["drop"], "n_per_arm": p["n_per_arm"],
            "total": p["total"], "days": p["days"], "baseline": p["baseline"],
            "baseline_is_simulated": p["baseline_is_simulated"], "warnings": t["warnings"]}


def _advisor_module():
    """backend/app/services/advisor.py by path (stdlib; no Flask needed)."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "services", "advisor.py")
    spec = importlib.util.spec_from_file_location("mm_cli_advisor", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cmd_advise(c: Optional[Client], a) -> Any:
    """The advice card from saved files: what worked, what did not, the best next step, other ideas, what to check
    with real people and how far to trust it. Offline and free; --explain adds one model call through the backend."""
    adv = _advisor_module()
    runs = a.runs or "mirofish_runs"
    run = None
    if a.run_dir:
        if not os.path.isdir(a.run_dir):
            raise CLIError(f"advise: no run folder at {a.run_dir}")
        runs = os.path.dirname(os.path.abspath(a.run_dir))
        run = os.path.basename(os.path.abspath(a.run_dir))
    try:
        out = adv.advise(runs, run, scope=a.scope, allowed=adv._tools().refusal)   # never suggest what the chat refuses
    except ValueError as e:
        raise CLIError(str(e))
    if a.explain:
        if not a.approve_spend:
            raise CLIError("advise --explain makes one model call; add --approve-spend to allow it")
        cl = c or Client(a.base_url, lang=a.lang or "en")
        res = cl.data("POST", "/api/advisor/explain", json={"run": run, "scope": a.scope, "approve_spend": True}, timeout=180)
        out["explanation"] = res.get("explanation")
        out["model_calls"] = res.get("model_calls", 1)
    best = out.get("best_next") or {}
    log(f"advise: {out['kind']}; best next step: {best.get('title') or 'none'} ({best.get('cost_label') or '-'}); "
        f"{len(out.get('ideas') or [])} other ideas")
    return out

def cmd_questionnaire(c: Client, a) -> Any:
    out_dir = a.run_dir or os.path.join("mirofish_runs", a.simulation)
    raw = read_text_arg(a.questions) or ""
    try:
        questions = json.loads(raw) if raw.strip()[:1] in "[{" else raw
    except ValueError as e:
        raise CLIError(f"questionnaire: --questions is not valid JSON: {e}")
    if isinstance(questions, dict):
        questions = questions.get("questions") or []
    try:
        return market_cli.questionnaire(c, a.simulation, questions, out_dir, log, a.people, a.segment or "", a.seed,
                                        a.agents)
    except (ValueError, RuntimeError, OSError) as e:
        raise CLIError(str(e))


def _bench_complete():
    """complete(system, user) on the configured model, in this process (no backend server needed)."""
    from app.config import Config
    from app.utils.openai_chat_compat import create_chat_completion, extract_chat_completion_text
    pool = Config.get_model_pool()

    def complete(system, user):
        resp = create_chat_completion(pool, model=Config.LLM_MODEL_NAME, temperature=0, max_tokens=2000,
                                      messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        u = getattr(resp, "usage", None)
        return extract_chat_completion_text(resp), {"input_tokens": getattr(u, "prompt_tokens", 0) or 0,
                                                    "output_tokens": getattr(u, "completion_tokens", 0) or 0}
    complete.model = Config.LLM_MODEL_NAME
    return complete


def cmd_bench(c: Optional[Client], a) -> Any:
    import bench
    out_dir = a.out or os.path.join("benchmarks", "bench", "results")
    cache = a.cache or os.path.join("benchmarks", "bench", "cache")
    complete = _bench_complete() if a.approve_spend else None
    data = None
    try:
        if a.suite == "upworthy":
            if not a.data or not os.path.isfile(a.data):
                raise ValueError("bench upworthy: --data <packages CSV from https://osf.io/jd64p/> is required")
            data = bench.upworthy_data(a.data)
            people = []
            if a.run_dir:
                people = [p for p in marketing._profiles(exporter.load_run_dir(a.run_dir)) if p.get("persona") or p.get("bio")]
            methods = a.methods or ["generic_reader", "persona_panel"]
            if not people and any(m.startswith("persona_panel") for m in methods):
                log("warning: bench upworthy: panel method requested without people; pass --run-dir of a prepared run")
            res = bench.run_upworthy(a.data, a.n, complete, methods, people, a.panel_size, a.approve_spend)
        elif a.suite == "mind":
            if not a.data or not os.path.isdir(a.data):
                raise ValueError("bench mind: --data <MIND directory with news.tsv and behaviors.tsv> is required")
            methods = a.methods or ["popularity", "no_persona", "history_reader"]
            res = bench.run_mind(a.data, a.n, complete, methods, a.approve_spend)
        else:
            files = [os.path.join(cache, f) for f in sorted(os.listdir(cache))] if os.path.isdir(cache) else []
            files = [f for f in files if os.path.basename(f).startswith("twin_") and f.endswith(".json")]
            if a.fetch and len(files) < a.pool:
                files = bench.fetch_twin(cache, a.pool, log)
            if not files:
                raise ValueError(f"bench twin2k: no rows in {cache}; add --fetch to download them (public, no key)")
            data = bench.twin_data(files)
            rows = []
            for f in files:
                try:
                    with open(f, encoding="utf-8") as fh:
                        rows.append(json.load(fh))
                except (OSError, ValueError) as e:
                    raise CLIError(
                        f"bench twin2k: cannot read cache file {os.path.basename(f)} ({e}); "
                        f"delete that file, then re-run with --fetch"
                    ) from e
            methods = a.methods or ["no_persona", "demographics_only", "twin"]
            res = bench.run_twin(rows, a.n, complete, methods, a.items, a.blocks, a.approve_spend, cache)
    except (ValueError, OSError) as e:
        raise CLIError(str(e))
    res.update({"version": bench.VERSION, "model": getattr(complete, "model", None),
                "at": datetime.now().isoformat(timespec="seconds")})
    if data:
        res["data"] = data
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.join(out_dir, f"bench_{a.suite}")
    with open(stem + ".json", "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    with open(stem + ".md", "w", encoding="utf-8") as f:
        f.write(bench.render_markdown(res))
    log(("bench: dry run, nothing spent; " if res.get("dry_run") else "bench: ")
        + f"estimate {res.get('estimate')} -> {stem}.json")
    gate = _bench_gate(out_dir)
    return {"bench": os.path.abspath(stem + ".json"), "markdown": os.path.abspath(stem + ".md"),
            "dry_run": bool(res.get("dry_run")), "estimate": res.get("estimate"), "methods": res.get("methods"),
            **({"emotion_gate": gate} if gate else {})}


def _bench_gate(out_dir: str) -> Optional[Dict[str, Any]]:
    """When both suites have real (not dry-run) results with an emotion method, check the default-flip gate and
    write bench_emotion_gate.json/.md next to them."""
    import bench
    got = {}
    for suite in ("upworthy", "twin2k"):
        try:
            with open(os.path.join(out_dir, f"bench_{suite}.json"), encoding="utf-8") as f:
                got[suite] = json.load(f)
        except (OSError, ValueError):
            got[suite] = None
    emo_methods = {"persona_panel_feel", "persona_panel_mood", "twin_affect"}
    if not any(r and not r.get("dry_run") and emo_methods & set(r.get("methods") or {}) for r in got.values()):
        return None
    gate = bench.flip_gate(got["upworthy"], got["twin2k"])
    stem = os.path.join(out_dir, "bench_emotion_gate")
    with open(stem + ".json", "w", encoding="utf-8") as f:
        json.dump(gate, f, ensure_ascii=False, indent=2)
    with open(stem + ".md", "w", encoding="utf-8") as f:
        f.write(bench.render_gate(gate))
    log(f"bench: emotion default-flip gate {'passed' if gate['pass'] else 'not passed'} -> {stem}.md")
    return {"pass": gate["pass"], "eligible_default": gate["eligible_default"], "file": os.path.abspath(stem + ".md")}


def cmd_analytics_audience(c: Optional[Client], a) -> Any:
    try:
        rows = market_cli._load_json_arg(a.rows) if a.rows else None
        field_map = dict(p.split("=", 1) for p in (a.map or []) if "=" in p)
        return market_cli.analytics_audience(log, a.files, rows, a.out, a.base, field_map, a.people, a.segment_by,
                                             a.min_share, a.max_segments, a.role or "", a.period or "", a.replace,
                                             a.population_only)
    except (ValueError, OSError) as e:
        raise CLIError(str(e))


def cmd_intake(c: Optional[Client], a) -> Any:
    try:
        rows = market_cli._load_json_arg(a.rows) if a.rows else None
        if isinstance(rows, dict):
            rows = rows.get("rows") or rows.get("data") or [rows]
        if rows is not None and not isinstance(rows, list):
            raise ValueError("--rows must be a JSON list of rows (or @file with one)")
        if a.twins or a.holdout_questions or a.holdout is not None:
            if a.engine == "supplied":
                raise ValueError("intake --twins: the twins answer through the model, so --engine supplied does not apply")
            held = [q for part in (a.holdout_questions or []) for q in str(part).split(",") if q.strip()]
            return market_cli.intake_twins(c, log, a.files, rows, a.out, a.base, held or None, a.holdout, a.seed,
                                           a.id_field or "", a.segment_field or "", a.max_people, a.simulation or "",
                                           a.plain_people if a.simulation else 0, a.segment or "", a.replace)
        context = read_text_arg(a.context) if a.context else ""
        return market_cli.intake(c, log, a.files, rows, a.out, a.base, a.engine, context, a.id_field or "",
                                 a.segment_field or "", a.text_field or "", a.segment or "", a.max_people, a.replace)
    except (ValueError, RuntimeError, OSError) as e:
        raise CLIError(str(e))


def _quickstart_lang(a) -> Optional[str]:
    """`--lang es` (global flag, default en) picks the question language; plain en falls back to LANG."""
    # An explicit `--lang en` stays English; only an omitted flag falls back to LANG.
    return getattr(a, "lang", None) or None


def cmd_quickstart(c: Optional[Client], a) -> Any:
    import quickstart
    try:
        prefill: Dict[str, Any] = {}
        if (a.from_docs or a.url) and c is not None:
            text = read_docs_text(a.from_docs or [])
            prof = c.data("POST", "/api/graph/profile", json={"text": text, "url": a.url or "", "name": ""}, timeout=300)
            prefill = {k: v for k, v in (prof.get("quickstart_answers") or {}).items() if v}
            log(f"quickstart: understood {prof.get('name') or 'the product'}: {prof.get('one_liner') or ''}"[:160])
            if a.from_docs:
                prefill["docs"] = ", ".join(a.from_docs)
        answers = quickstart.load_answers(a.answers) if a.answers else quickstart.ask(sys.stdin, sys.stderr, prefill, _quickstart_lang(a))
        answers = {**prefill, **{k: v for k, v in answers.items() if str(v).strip()}}
        root = a.out or os.path.join("scenarios", quickstart.slug(answers.get("brand") or answers.get("product") or "my_test"))
        res = quickstart.build_scenario(answers, root, ads_import=market_cli.ads_import)
    except (ValueError, OSError) as e:
        raise CLIError(f"quickstart: {e}")
    if a.answers is None:
        quickstart.ensure_env(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), sys.stdin, sys.stderr)
    res["next"] = f"python backend/claude_cli/mirofish.py market-test {res['config']}"
    if a.no_run or c is None:
        return res
    try:
        c.get("/health")
    except CLIError:
        res["note"] = "backend not running: start it with backend/claude_cli/start_server.sh, then run the next command"
        return res
    log("quickstart: creating the simulated people (stops before any paid rounds)")
    run_ns = argparse.Namespace(config=res["config"])
    res["stage_one"] = cmd_market_test(c, run_ns)
    return res


def read_docs_text(paths: List[str], limit: int = 60000) -> str:
    """Local documents (md/txt; pdf via the backend's parser is not available offline) -> one text."""
    out = []
    for path in paths:
        if not os.path.isfile(path):
            raise CLIError(f"document not found: {path}")
        if path.lower().endswith(".pdf"):
            raise CLIError(f"{path}: upload PDFs through a project (understand --project) so the backend can parse them")
        with open(path, encoding="utf-8", errors="replace") as f:
            out.append(f"# {os.path.basename(path)}\n" + f.read())
    return "\n\n".join(out)[:limit]


def step_profile(c: Client, project_id: str, url: Optional[str] = None, ads_summary: Optional[Dict[str, Any]] = None,
                 refresh: bool = False, name: Optional[str] = None) -> Dict[str, Any]:
    """Create (or reuse) the project's product profile; before the graph build it also seeds the market map."""
    body: Dict[str, Any] = {"refresh": bool(refresh)}
    if url:
        body["url"] = url
    if ads_summary:
        body["ads_summary"] = ads_summary
    if name:
        body["name"] = name
    prof = c.data("POST", f"/api/graph/project/{project_id}/profile", json=body, timeout=300)
    log(f"understand: {prof.get('name') or '?'} - {prof.get('one_liner') or ''}"[:160]
        + (f" ({prof.get('method')})" if prof.get("method") else ""))
    return prof


def cmd_understand(c: Client, a) -> Any:
    ads_summary = None
    if a.ads:
        try:
            ads_summary = market_cli.summarize_ads(market_cli.read_ads(a.ads))
        except (OSError, ValueError) as e:
            raise CLIError(f"understand: cannot read ads export: {e}")
    if a.project:
        prof = step_profile(c, a.project, a.url, ads_summary, a.refresh, a.name)
    else:
        text = read_docs_text(a.docs or [])
        if not text and not a.url:
            raise CLIError("understand: give --project, --docs or --url")
        prof = c.data("POST", "/api/graph/profile", json={"text": text, "url": a.url or "", "ads_summary": ads_summary,
                                                          "name": a.name or ""}, timeout=300)
    out = a.out or "product_profile.json"
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(prof, f, ensure_ascii=False, indent=2)
    return {"file": os.path.abspath(out), "name": prof.get("name"), "one_liner": prof.get("one_liner"),
            "for_whom": [x.get("segment") for x in prof.get("for_whom") or []], "pricing": prof.get("pricing"),
            "likely_objections": [o.get("text") for o in prof.get("likely_objections") or []],
            "unknowns": prof.get("unknowns"), "method": prof.get("method")}


def cmd_campaign_plan(c: Optional[Client], a) -> Any:
    import campaign_flow
    if a.project:
        if c is None:
            c = Client(a.base_url, lang=a.lang or "en")
        profile = c.data("GET", f"/api/graph/project/{a.project}/profile")
    elif a.profile:
        with open(a.profile, encoding="utf-8") as f:
            profile = json.load(f)
    else:
        raise CLIError("campaign-plan: supply --profile or --project")
    research = None
    if a.research:
        with open(a.research, encoding="utf-8") as f:
            research = json.load(f)
    elif a.project:
        try:
            research = c.data("GET", f"/api/graph/project/{a.project}/voices").get("voices")
        except CLIError:
            pass
    try:
        plan = campaign_flow.build(profile, a.goal, {"amount": a.budget, "currency": a.currency,
                                                      "period": a.period}, a.channels, research, a.project or "")
    except ValueError as e:
        raise CLIError(str(e)) from e
    path = campaign_flow.save(plan, a.out or "campaign_plan.json")
    return {"file": path, "plan": plan}


def cmd_actuals_import(c: Optional[Client], a) -> Any:
    import actuals
    try:
        mapping = dict(pair.split("=", 1) for pair in (a.map or []))
        result = actuals.normalize(a.file, a.source_type, mapping, a.source or "", a.market or "",
                                   a.date or "", a.quality or "")
    except (OSError, ValueError) as e:
        raise CLIError(f"actuals-import: {e}") from e
    path = actuals.save(result, a.out or os.path.splitext(a.file)[0] + ".normalized.json")
    return {"file": path, **result}


def cmd_holdout_backtest(c: Optional[Client], a) -> Any:
    from app.services import predict as prediction
    with open(a.pairs, encoding="utf-8") as f:
        data = json.load(f)
    pairs = data.get("pairs") if isinstance(data, dict) else data
    if not isinstance(pairs, list):
        raise CLIError("holdout-backtest: JSON must be an array or {pairs: [...]} ")
    result = prediction.holdout_backtest(pairs)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        result["file"] = os.path.abspath(a.out)
    return result


def cmd_spend_cap(c: Client, a) -> Any:
    """The armed run spend cap (estimated US dollars), or lift it with --clear."""
    if a.clear:
        return {"cleared": c.data("DELETE", "/api/simulation/spend-cap")}
    return {"spend_cap": c.data("GET", "/api/simulation/spend-cap")}


def _survey_synthetic(bundle: Dict[str, Any], field: str) -> List[Dict[str, Any]]:
    """The run's survey answers on `field` as 0-1 rows with each person's audience columns and raking weight."""
    meta = marketing.agent_meta(bundle)
    synthetic = []
    for r in (bundle.get("survey") or {}).get("responses") or []:
        ans = r.get("answer") or {}
        if not ans:
            continue
        m = meta.get(int(r.get("agent_id", -1)), {})
        v = ans.get(field)
        y = {"yes": 1.0, "maybe": 0.5, "no": 0.0}.get(v) if isinstance(v, str) else (float(v) / 10 if isinstance(v, (int, float)) else None)
        if y is None:
            continue
        synthetic.append({"segment": m.get("segment"), "country": m.get("country"), "gender": m.get("gender"), "age": m.get("age"),
                          "weight": m.get("weight") or 1.0, "y": y})
    return synthetic


def _real_answers(raw_rows: List[Dict[str, Any]], mapping: Dict[str, str], field: str) -> List[Dict[str, Any]]:
    """Real CSV rows as 0-1 answers (yes / maybe / no, 1 / 0, true / false, or a 0-10 score) with audience columns."""
    real = []
    for row in raw_rows:
        def col(k):
            return row.get(mapping.get(k, k))
        v = str(col("y") or col(field) or "").strip().lower()
        y = {"yes": 1.0, "maybe": 0.5, "no": 0.0, "1": 1.0, "0": 0.0, "true": 1.0, "false": 0.0}.get(v)
        if y is None:
            try:
                y = float(v)
                y = y / 10 if y > 1 else y
            except ValueError:
                continue
        real.append({"segment": col("segment"), "country": col("country"), "gender": col("gender"), "age": col("age"), "y": y})
    return real


def calibrate_conjoint(run_dir: str, real_path: str, price_attribute: Optional[str] = None,
                       choice_path: Optional[str] = None, out: Optional[str] = None) -> Dict[str, Any]:
    """PPI++ part-worths for the run's conjoint from real choices; writes calibration_conjoint.json/.md."""
    import csv
    pr = market_cli.load_service("ppi_regression")
    path = choice_path or os.path.join(run_dir, "choice_conjoint.json")
    try:
        with open(path, encoding="utf-8") as f:
            choice = json.load(f)
    except (OSError, ValueError) as e:
        raise ValueError(f"no readable conjoint at {path} ({e}); run choice-test --kind conjoint first")
    out = out or os.path.join(run_dir, "calibration_conjoint.json")
    _check_ppi_outputs(out, [real_path, path])                 # before any work, so nothing is read in vain
    with open(real_path, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    tasks, shape = pr.real_conjoint_tasks(rows, choice)
    who = shape.pop("respondents", None)
    res = pr.conjoint(choice, tasks, price_attribute=price_attribute, respondents=who)
    res["real_file"] = os.path.abspath(real_path)
    res["real_shape"] = shape
    res["evidence"] = "real answers, made more precise by the simulated panel"
    return _write_ppi_regression(res, out, pr, [real_path, path])


def _check_ppi_outputs(out: str, inputs: Sequence[Optional[str]]) -> None:
    """The JSON and its Markdown twin must be two new paths, neither of them an input (the real CSV, the conjoint)."""
    md = os.path.splitext(out)[0] + ".md"
    if os.path.realpath(md) == os.path.realpath(out):
        raise ValueError(f"--out {out} must be a .json path; the Markdown report is written next to it")
    for target in (out, md):
        for src in inputs:
            if src and os.path.realpath(target) == os.path.realpath(src):
                raise ValueError(f"refusing to write {target}: it is an input ({src}); choose another --out")


def _write_ppi_regression(res: Dict[str, Any], out: str, pr, inputs: Sequence[Optional[str]] = ()) -> Dict[str, Any]:
    _check_ppi_outputs(out, inputs)
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    md = os.path.splitext(out)[0] + ".md"
    with open(md, "w", encoding="utf-8") as f:
        f.write(pr.markdown(res))
    res["_paths"] = {"json": os.path.abspath(out), "markdown": os.path.abspath(md)}
    return res


def cmd_calibrate_regression(c: Optional[Client], a) -> Any:
    """PPI++ regression coefficients from real answers plus the simulated panel: logistic coefficients on the survey
    answer by audience, or the conjoint part-worths and price sensitivity. Offline, no model calls."""
    import csv
    pr = market_cli.load_service("ppi_regression")
    if not os.path.isdir(a.run_dir):
        raise CLIError(f"calibrate-regression: no run folder at {a.run_dir}")
    try:
        if a.model == "conjoint":
            res = calibrate_conjoint(a.run_dir, a.real, a.price_attribute, a.choice, a.out)
        else:
            out = a.out or os.path.join(a.run_dir, "calibration_logistic.json")
            _check_ppi_outputs(out, [a.real, getattr(a, "split", None)])
            cal = market_cli.load_service("calibration")
            bundle = exporter.load_run_dir(a.run_dir)
            synthetic = _survey_synthetic(bundle, a.field)
            with open(a.real, encoding="utf-8-sig") as f:
                raw_rows = list(csv.DictReader(f))
            raw_rows, holdout = _holdout_check(a, a.run_dir, raw_rows)
            mapping = dict(x.split("=", 1) for x in (a.map or []) if "=" in x)
            real = _real_answers(raw_rows, mapping, a.field)
            if not synthetic or not real:
                raise ValueError("need survey answers in the run and rows in the real CSV")
            res = pr.logistic(real, synthetic, cal.panel_predictor(synthetic), by=a.by or ["segment"])
            res.update({"field": a.field, "holdout": holdout, "real_file": os.path.abspath(a.real),
                        "evidence": "real answers, made more precise by the simulated panel"})
            res = _write_ppi_regression(res, out, pr, [a.real, getattr(a, "split", None)])
    except (ValueError, OSError, KeyError) as e:
        raise CLIError(f"calibrate-regression: {e}")
    log("calibrate-regression: " + res["reading"])
    paths = res.pop("_paths")
    return {"model": res["model"], "reading": res["reading"], "lambda": res["lambda"], "n_real": res["n_real"],
            "effective_n": res["effective_n"], "worth_extra_real": res["worth_extra_real"],
            "coefficients": {r["name"]: {"estimate": r["estimate"], "ci": r["ci"]} for r in res["coefficients"]},
            "price": res.get("price"), "evidence": res["evidence"], **paths}


def cmd_calibrate(c: Client, a) -> Any:
    """Check the run's survey against real answers (CSV) and write calibration.json with the verdict + corrected rate."""
    import csv
    out_dir = a.run_dir
    bundle = exporter.load_run_dir(out_dir)
    field = a.field
    synthetic = _survey_synthetic(bundle, field)
    mapping = dict(x.split("=", 1) for x in (a.map or []) if "=" in x)
    try:
        with open(a.real, encoding="utf-8-sig") as f:
            raw_rows = list(csv.DictReader(f))
    except OSError as e:
        raise CLIError(f"calibrate: cannot read {a.real}: {e}")
    raw_rows, holdout = _holdout_check(a, out_dir, raw_rows)
    real = _real_answers(raw_rows, mapping, field)
    if not synthetic or not real:
        raise CLIError("calibrate: need survey answers in the run and rows in the real CSV")
    log(f"calibrate: {len(synthetic)} simulated vs {len(real)} real answers on '{field}'")
    res = c.data("POST", "/api/simulation/calibrate", json={"synthetic": synthetic, "real": real, "key": a.by, "field": field,
                                                             "halfwidth": a.halfwidth, "budget": a.budget}, timeout=300)
    res["holdout"] = holdout
    save_json(out_dir, "calibration", res)
    ppi = res.get("ppi") or {}
    if ppi.get("reading"):
        log("calibrate: " + ppi["reading"])
    alloc = ppi.get("allocation") or {}
    if alloc.get("reading"):
        log("calibrate: " + alloc["reading"])
    spread = res.get("spread") or {}
    if spread.get("reading"):
        log(f"calibrate: spread {spread.get('verdict')}: {spread['reading']}")
    if os.path.exists(os.path.join(out_dir, "run_manifest.json")):
        _try("dashboard", lambda: do_export(out_dir, os.path.join(out_dir, "dashboard.html"), None))
    return {"calibration": os.path.join(os.path.abspath(out_dir), "calibration.json"), "verdict": res.get("verdict"),
            "reading": res.get("reading"), "overlap": res.get("overlap"), "corrected": res.get("corrected"),
            "ppi": {k: (ppi.get("overall") or {}).get(k) for k in ("estimate", "ci", "lambda", "effective_n", "worth_extra_real")},
            "plan": ppi.get("plan"), "ppi_reading": ppi.get("reading"),
            "allocation": {"reading": alloc.get("reading"), "extra": alloc.get("extra"),
                           "by_stratum": {r["stratum"]: r["add"] for r in alloc.get("by_stratum") or []}} if alloc else None,
            "spread": {"verdict": spread.get("verdict"), "reading": spread.get("reading"),
                       "answers_ratio": (spread.get("answers") or {}).get("sd_ratio"),
                       "audiences_ratio": (spread.get("audiences") or {}).get("sd_ratio")} if spread else None,
            "by_group": {k: v.get("verdict") for k, v in (res.get("calibration") or {}).get("by_group", {}).items()},
            "holdout": holdout}


def _sha256(path: str) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _holdout_check(a, out_dir: str, rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Keep the check on answers the panel never saw: drop the people a real-split manifest put on the persona-building
    side (--split, or real_split.json next to --real), refuse that side's file itself, and flag a real file that also
    built the run's grounded personas."""
    cal = market_cli.load_service("calibration")
    path = getattr(a, "split", None) or os.path.join(os.path.dirname(os.path.abspath(a.real)), "real_split.json")
    manifest = None
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            manifest = json.load(f)
        if (manifest.get("files") or {}).get("conditioning_sha256") == _sha256(a.real):
            raise CLIError(f"calibrate: {a.real} is the persona-building side of the split ({path}); check with the "
                           "holdout file instead, since the panel has already seen these answers")
    elif getattr(a, "split", None):
        raise CLIError(f"calibrate: no split manifest at {path}")
    rows, info = cal.holdout_guard(rows, manifest)
    if manifest:
        info["manifest"] = os.path.abspath(path)
    if info.get("removed"):
        log(f"calibrate: left out {info['removed']} answers from people who built the personas (real-split); "
            f"{info['kept']} held-out answers remain")
    sources = set()
    intake_path = os.path.join(out_dir, "personas_intake.json")
    if os.path.isfile(intake_path):
        with open(intake_path, encoding="utf-8") as f:
            for r in (json.load(f).get("real_profiles") or []):
                sources |= {os.path.basename(str(x)) for x in ((r.get("intake") or {}).get("sources") or [])}
    if os.path.basename(a.real) in sources:
        info["same_file_as_personas"] = True
        info["warning"] = (f"{os.path.basename(a.real)} also built this run's grounded personas, so the panel has seen "
                           "these answers and the corrected rate and PPI++ interval are not valid on them. Split the file "
                           "with real-split and calibrate on the holdout side.")
        log("calibrate: WARNING " + info["warning"])
    return rows, info


def cmd_real_split(c: Optional[Client], a) -> Any:
    """Split a fixed set of real answers between building personas (intake) and the held-out check (calibrate)."""
    import csv
    cal = market_cli.load_service("calibration")
    try:
        with open(a.real, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            header = list(reader.fieldnames or [])
            rows = list(reader)
    except OSError as e:
        raise CLIError(f"real-split: cannot read {a.real}: {e}")
    if not rows:
        raise CLIError(f"real-split: {a.real} has no rows")
    prior = None
    if a.run_dir and os.path.isfile(os.path.join(a.run_dir, "calibration.json")):
        with open(os.path.join(a.run_dir, "calibration.json"), encoding="utf-8") as f:
            prior = ((json.load(f).get("ppi") or {}).get("overall")) or None
    col = cal.id_column(rows, a.id_field or "")
    people = len({str(r.get(col) or "").strip().lower() or f"row{i}" for i, r in enumerate(rows)}) if col else len(rows)
    plan = cal.split_plan(people, prior, a.halfwidth)
    share = plan["recommended"]["conditioning_share"] if a.share == "auto" else float(a.share)
    if not 0 <= share < 1:
        raise CLIError("real-split: --share must be auto or a number from 0 to below 1")
    conditioning, holdout, manifest = cal.split_rows(rows, share, col, a.segment_field or "", a.seed)
    out_dir = a.out_dir or os.path.dirname(os.path.abspath(a.real))
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(a.real))[0]
    paths = {"conditioning": os.path.join(out_dir, f"{stem}_conditioning.csv"), "holdout": os.path.join(out_dir, f"{stem}_holdout.csv")}
    for side, part in (("conditioning", conditioning), ("holdout", holdout)):
        with open(paths[side], "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
            w.writeheader()
            w.writerows(part)
    manifest["files"] = {"source": os.path.basename(a.real), "conditioning": os.path.basename(paths["conditioning"]),
                         "holdout": os.path.basename(paths["holdout"]), "conditioning_sha256": _sha256(paths["conditioning"]),
                         "holdout_sha256": _sha256(paths["holdout"])}
    manifest["plan"] = plan
    save_json(out_dir, "real_split", manifest)
    md = _render_real_split(manifest, a.real)
    with open(os.path.join(out_dir, "real_split.md"), "w", encoding="utf-8") as f:
        f.write(md)
    rec = plan["recommended"]
    log(f"real-split: {manifest['counts']['conditioning']} people build personas, {manifest['counts']['holdout']} are held out "
        f"for the check -> {out_dir}")
    return {"conditioning": paths["conditioning"], "holdout": paths["holdout"], "manifest": os.path.join(out_dir, "real_split.json"),
            "markdown": os.path.join(out_dir, "real_split.md"), "share": share, "counts": manifest["counts"],
            "by_segment": manifest["by_segment"], "recommended": rec, "basis": plan["basis"],
            "next": [f"intake --files {paths['conditioning']} ...", f"calibrate --run-dir <run> --real {paths['holdout']}"]}


def _render_real_split(m: Dict[str, Any], source: str) -> str:
    p = m["plan"]
    rec = p["recommended"]
    lines = ["# Real-answer split", "",
             f"{m['people']} people ({m['rows']} rows) from `{os.path.basename(source)}`: {m['counts']['conditioning']} build the "
             f"personas (`{m['files']['conditioning']}`), {m['counts']['holdout']} are held out for the check "
             f"(`{m['files']['holdout']}`).", "",
             f"Recommended: {round(100 * rec['conditioning_share'])}% to persona building. {rec['reason'][:1].upper()}{rec['reason'][1:]}.", "",
             f"Interval width at each split (target +-{p['halfwidth_target']:g}; basis: {p['basis']}):", "",
             "| to personas | people | held out | +- with the panel | +- real answers alone |", "|---|---|---|---|---|"]
    for r in p["table"]:
        lines.append(f"| {round(100 * r['conditioning_share'])}% | {r['conditioning']} | {r['holdout']} | "
                     f"{r['halfwidth_with_panel']} | {r['halfwidth_alone']} |")
    if rec.get("more_real_needed"):
        lines += ["", f"To reach +-{p['halfwidth_target']:g} at this split, collect about {rec['more_real_needed']} more real answers."]
    if len(m["by_segment"]) > 1:
        lines += ["", "| segment | to personas | held out |", "|---|---|---|"]
        lines += [f"| {k} | {v['conditioning']} | {v['holdout']} |" for k, v in m["by_segment"].items()]
    lines += ["", f"Rule: {p['rule']} `calibrate` reads `real_split.json` next to the file it checks and leaves out anyone "
                  "on the persona-building side.", "",
              f"Ids are stored as salted hashes (column `{m['id_field']}`)." if m["id_field"] else m["note"].capitalize() + ".",
              "", f"Source for the split: {p['source']}. One study, so treat the share as a starting point."]
    return "\n".join(lines) + "\n"


def cmd_emailtest(c: Client, a) -> Any:
    out_dir = _run_dir_for(a)
    try:
        res = market_cli.emailtest(c, a.simulation, a.emails, out_dir, log, a.seed, a.parallel, a.list_size, a.limit)
    except (ValueError, RuntimeError, OSError) as e:
        raise CLIError(str(e))
    return _reexport(c, a, out_dir, res)


def cmd_test(c: Client, a) -> Any:
    """One spec, any test type: ad, message, price, offer, positioning, naming, landing, launch, pitch, email, creator_post,
    channel_mix, maxdiff, conjoint, gabor_granger, and the page tests five_second, first_click, preference (screenshot
    paths in the spec are read relative to the spec file)."""
    import experiments
    spec = market_cli._load_json_arg(a.spec)
    try:
        exp = experiments.normalize(spec)
    except ValueError as e:
        raise CLIError(f"test: {e}")
    out_dir = a.run_dir or os.path.join("mirofish_runs", f"{a.simulation}_{re.sub(r'[^A-Za-z0-9._-]+', '_', exp['name'])}")
    spec_dir = os.path.dirname(os.path.abspath(a.spec[1:])) if str(a.spec).startswith("@") else os.getcwd()
    engines = {
        "feedtest": lambda c_, sid, spec_arg, run_dir, log_, seeds=1: market_cli.feedtest(
            c_, sid, spec_arg, run_dir, log_, None, None, 3, 5, a.limit, a.parallel, 2, True, seeds),
        "survey": lambda c_, sid, run_dir, offer, goal, msgs, split, currency: step_survey(
            c_, sid, run_dir, offer, goal, msgs, split, currency, None, a.batch, 600, a.limit, True),
        "events": step_events,
        "start": lambda c_, sid, max_rounds=6: step_start(c_, sid, "parallel", max_rounds, graph_memory=True, force=True),
        "pitch": lambda c_, sid, run_dir, log_, script, rebuttals, product, channel: market_cli.pitch(
            c_, sid, run_dir, log_, script, rebuttals, product, channel),
        "emailtest": lambda c_, sid, spec_arg, run_dir, log_: market_cli.emailtest(c_, sid, spec_arg, run_dir, log_, 5, a.parallel, None, a.limit),
        "collect": collect, "load_bundle": exporter.load_run_dir,
        "choice": lambda c_, sid, kind, spec, run_dir, log_: market_cli.choice_test(c_, sid, kind, spec, run_dir, log_, a.limit),
        "page": lambda c_, sid, kind, spec, run_dir, log_: market_cli.page_test(
            c_, sid, kind, spec, run_dir, log_, a.limit, base_dir=spec_dir),
    }
    try:
        res = experiments.run(c, exp, a.simulation, out_dir, log, engines, brand=a.brand or "")
    except (ValueError, RuntimeError, OSError) as e:
        raise CLIError(f"test: {e}")
    log(f"test: {res['verdict']}")
    notify_webhook({"event": "test.finished", "name": exp["name"], "type": exp["type"], "run_dir": os.path.abspath(out_dir),
                    "winner": res.get("winner"), "lift": res.get("lift"), "clear_winner": res.get("clear_winner"), "verdict": res.get("verdict")},
                   exp["extra"].get("webhook"))
    if not a.no_export and os.path.exists(os.path.join(out_dir, "run_manifest.json")):
        res["export"] = do_export(out_dir, os.path.join(out_dir, "dashboard.html"), None)
    return {k: v for k, v in res.items() if k != "variants"} | {"variants": [{k: r.get(k) for k in ("id", "value", "margin", "n", "unit")} for r in res["variants"]],
                                                              "result_file": os.path.join(os.path.abspath(out_dir), "experiment_result.json")}


def cmd_study(c: Client, a) -> Any:
    """Several scenarios x seeds on the same people -> study_summary.json, study_report.md, study.html."""
    import study as study_mod
    try:
        with open(a.spec, encoding="utf-8") as f:
            spec = json.load(f)
        st = study_mod.normalize(spec, os.path.dirname(os.path.abspath(a.spec)))
    except (OSError, ValueError) as e:
        raise CLIError(f"study: {e}")
    root = a.out or os.path.join("mirofish_runs", st["name"])

    def run_cell(cfg: Dict[str, Any], cfg_path: str) -> Any:
        # keep relative paths (creatives.json, messages.txt...) resolvable: they live next to the base config
        for key in ("creatives", "personas", "requirement", "posts", "events", "emails"):
            v = cfg.get(key)
            if isinstance(v, str) and not os.path.isabs(v) and os.path.exists(os.path.join(st["base_root"], v)):
                cfg[key] = os.path.join(st["base_root"], v)
        sv = cfg.get("survey")
        if isinstance(sv, dict) and isinstance(sv.get("messages"), str) and not os.path.isabs(sv["messages"]):
            cand = os.path.join(st["base_root"], sv["messages"])
            if os.path.exists(cand):
                sv["messages"] = cand
        pt = cfg.get("pitch")
        if isinstance(pt, dict):
            for key in ("script", "rebuttals"):
                v = pt.get(key)
                if isinstance(v, str) and not os.path.isabs(v) and os.path.exists(os.path.join(st["base_root"], v)):
                    pt[key] = os.path.join(st["base_root"], v)
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return cmd_market_test(c, argparse.Namespace(config=cfg_path))

    summary = study_mod.run(st, root, run_cell, log)
    md = None
    if st.get("report") and not a.no_report:
        try:
            data = c.data("POST", "/api/simulation/study-report", json={"summary": summary, "brand": st.get("brand") or ""}, timeout=300)
            md = data.get("markdown")
            if len((md or "").strip()) < 400:          # the guard removed most of it: the data-only report says more
                log("study: the written report came back nearly empty; using the data-only report")
                md = None
            else:
                log(f"study: report written ({data.get('method')})")
        except CLIError as e:
            log(f"study: report call failed, using the data-only report: {e}")
    md = ("**Evidence status: exploratory simulation.** Seed agreement does not establish real-world lift or a success probability.\n\n" + md) \
        if md else study_mod.render_markdown(summary, st.get("brand") or "")
    with open(os.path.join(root, "study_report.md"), "w", encoding="utf-8") as f:
        f.write(md)
    links = {f"{x['scenario']} seed {x['seed']}": os.path.join(os.path.relpath(x["path"], root), "dashboard.html") for x in summary["cells"]}
    with open(os.path.join(root, "study.html"), "w", encoding="utf-8") as f:
        f.write(study_mod.render_html(summary, exporter.markdown_to_html, exporter.CSS, st.get("brand") or "", links))
    conc = summary.get("conclusion") or {}
    notify_webhook({"event": "study.finished", "name": st["name"], "study_dir": os.path.abspath(root), "conclusion": conc,
                    "cells": len(summary.get("cells") or [])}, spec.get("webhook"))
    return {"study": os.path.abspath(root), "summary": os.path.join(os.path.abspath(root), "study_summary.json"),
            "report": os.path.join(os.path.abspath(root), "study_report.md"), "html": os.path.join(os.path.abspath(root), "study.html"),
            "cells": len(summary.get("cells") or []), "conclusion": conc}


def cmd_predict(c: Client, a) -> Any:
    """Predictions with intervals for a run's headline numbers, scaled by the calibration store; plus a 90-day forecast."""
    bundle = exporter.load_run_dir(a.run_dir)
    summary = {}
    try:
        with open(os.path.join(a.run_dir, "summary.json"), encoding="utf-8") as f:
            summary = json.load(f)
    except (OSError, ValueError):
        pass
    targets = dict(x.split("=", 1) for x in (a.target or []) if "=" in x)
    brand = a.brand or (bundle.get("run_manifest") or {}).get("brand") or ""
    res = c.data("POST", "/api/simulation/predict", json={"brand": brand, "summary": summary, "feed_test": bundle.get("feed_test") or {},
                                                        "email_test": bundle.get("email_test") or {}, "targets": targets}, timeout=120)
    save_json(a.run_dir, "predictions", res)
    out = {"predictions": os.path.join(os.path.abspath(a.run_dir), "predictions.json"), "calibrated": res.get("calibrated"),
           "rows": [{k: p.get(k) for k in ("what", "simulated", "predicted", "low", "high", "p_success", "basis")} for p in res.get("predictions") or []][:12]}
    if bundle.get("feed_test"):
        try:
            fc = c.data("POST", "/api/simulation/forecast", json={"feed_test": bundle["feed_test"], "feed_story": bundle.get("feed_story") or {},
                                                                 "spend": a.spend, "days": a.days}, timeout=120)
            save_json(a.run_dir, "forecast", fc)
            out["forecast"] = {k: fc.get(k) for k in ("creative", "customers_total", "active_at_end", "cac", "k_factor", "spend_total", "currency")}
        except CLIError as e:
            out["forecast"] = f"not available: {e}"
    return out


def cmd_research(c: Optional[Client], a) -> Any:
    """What real people say (Hacker News, App Store reviews, Reddit when reachable, pages) -> research.md + voices.json."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    try:
        from app.services import research
    except Exception as e:  # noqa: BLE001
        raise CLIError(f"research needs the backend package importable (run from the repo with its venv): {e}")
    out_dir = a.out or os.path.join("scenarios", re.sub(r"[^A-Za-z0-9._-]+", "_", a.query)[:40], "research")
    labeler = None
    try:
        from app.services import jev_labels
        if jev_labels.enabled():
            labeler = jev_labels.sentiment_labeler(os.path.join(out_dir, jev_labels.CACHE_FILE))
    except Exception:  # noqa: BLE001 - the word list still labels every quote
        labeler = None
    os.makedirs(out_dir, exist_ok=True)
    res = research.run(a.query, [s.strip().lower() for s in a.sources.split(",")], out_dir, a.country, a.subreddit, a.url,
                       a.limit, log=log, labeler=labeler)
    summ = res["summary"]
    return {"files": res["files"], "quotes": summ["quotes"], "by_source": summ["by_source"], "sentiment": summ["sentiment"],
            "avg_rating": summ.get("avg_rating"), "themes": [f"{t['theme']} ({t['mentions']})" for t in summ.get("themes") or []],
            "voices": res["voices"], "notes": summ.get("notes"), "next": f"add {res['files']['md']} to the scenario seeds; voices.json grounds the personas and feeds"}


def cmd_context(c: Client, a) -> Any:
    """Push what people are saying today (news, a competitor move, a real thread) into a running simulation."""
    if a.text is None and not a.list:
        raise CLIError("context: give --text or --list")
    if a.list:
        return c.data("GET", f"/api/simulation/{a.simulation}/context")
    body: Dict[str, Any] = {"text": read_text_arg(a.text) or ""}
    if a.round is not None:
        body["round"] = a.round
    if a.source:
        body["source"] = a.source
    res = c.data("PUT", f"/api/simulation/{a.simulation}/context", json=body, timeout=60)
    log(f"context: {len(res.get('context_updates') or [])} update(s) on file; simulation {'running' if res.get('running') else 'not running'}")
    return res


def notify_webhook(payload: Dict[str, Any], url: Optional[str] = None, retries: int = 3) -> Optional[Dict[str, Any]]:
    """POST a JSON summary to MIROFISH_WEBHOOK_URL (or `url`) when a run, study or test finishes; 3 tries, never raises."""
    target = url or os.environ.get("MIROFISH_WEBHOOK_URL")
    if not target:
        return None
    try:
        import requests
    except ImportError:
        return {"url": target, "sent": False, "error": "requests not installed"}
    body = {"event": payload.get("event") or "finished", "sent_at": datetime.now().isoformat(), **payload}
    last = ""
    for attempt in range(retries):
        try:
            r = requests.post(target, json=body, timeout=20, headers={"User-Agent": "MarketMirror/0.3 webhook"})
            if r.status_code < 300:
                log(f"webhook: delivered to {target} ({r.status_code})")
                return {"url": target, "sent": True, "status": r.status_code}
            last = f"HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            last = str(e)[:120]
        time.sleep(1.5 * (attempt + 1))
    log(f"webhook: not delivered to {target}: {last}")
    return {"url": target, "sent": False, "error": last}


def cmd_run(c: Client, a) -> Any:
    requirement = read_text_arg(a.requirement)
    load_persona_spec(a.personas, a.auto_personas, a.personas_lite)  # fail fast on a bad spec file
    load_json_list(a.posts, "posts"); load_json_list(a.events, "events")
    if a.split and len(read_messages(a.messages)) < 2:
        raise CLIError("--split needs at least two messages (--messages @file)")
    out_dir = a.out or default_run_dir()
    os.makedirs(out_dir, exist_ok=True)
    log(f"run: artifacts -> {os.path.abspath(out_dir)}")
    state: Dict[str, Any] = {"out_dir": os.path.abspath(out_dir), "started_at": datetime.now().isoformat(),
                             **({"title": a.title} if a.title else {})}

    def checkpoint():
        save_json(out_dir, "run_manifest", state)

    try:
        c.get("/health", retries=2, timeout=10)
        record_provenance(c, state, {"seed": getattr(a, "seed_n", None)})
        up = step_upload(c, a.seed, requirement, a.name, read_text_arg(a.context),
                         scrub_seeds=a.scrub_seeds, pii_check=not a.no_pii_check)
        state["project_id"] = up["project_id"]
        save_json(out_dir, "ontology", up)
        checkpoint()

        g = step_build_graph(c, up["project_id"], timeout=a.timeout, interval=a.interval)
        state["graph_id"] = g.get("graph_id")
        checkpoint()

        sim = step_create_sim(c, up["project_id"], g.get("graph_id"), a.platform)
        state["simulation_id"] = sim["simulation_id"]
        checkpoint()

        step_prepare(c, sim["simulation_id"], timeout=a.timeout, interval=a.interval, parallel=a.parallel,
                     entity_types=a.entity_types,
                     persona_spec=load_persona_spec(a.personas, a.auto_personas, a.personas_lite))
        posts, events = load_json_list(a.posts, "posts"), load_json_list(a.events, "events")
        if posts is not None or events is not None:
            step_events(c, sim["simulation_id"], posts, events)
        if a.stop_after == "prepare":
            log("run: --stop-after prepare; not starting the simulation")
        else:
            rs = step_start(c, sim["simulation_id"], a.platform, a.max_rounds, graph_memory=not a.no_graph_memory,
                            force=True, timeout=a.run_timeout, interval=a.interval, herding_probe=herding_probe_arg(a))
            state["runner_status"] = rs.get("runner_status")
            checkpoint()
            if a.survey or a.offer or a.goal or a.messages or a.pricing:
                state["survey"] = step_survey(c, sim["simulation_id"], out_dir, a.offer or "", a.goal or "",
                                              read_messages(a.messages), a.split, a.pricing)
                checkpoint()
            if a.stop_after != "simulate" and not a.no_report:
                rep = step_report(c, sim["simulation_id"], timeout=a.timeout, interval=a.interval)
                state["report_id"] = rep.get("report_id")
                checkpoint()
    except (CLIError, KeyboardInterrupt) as e:
        state["error"] = str(e) or type(e).__name__
        checkpoint()
        log(f"run: stopped with error: {state['error']}")
        log("run: collecting whatever exists so far")
        if state.get("project_id") or state.get("simulation_id"):
            try:
                collect(c, out_dir, state.get("project_id"), state.get("simulation_id"), state.get("report_id"))
                state["export"] = do_export(out_dir, os.path.join(out_dir, "dashboard.html"), a.title)
            except Exception as ex:  # pragma: no cover
                log(f"run: partial export failed: {ex}")
        checkpoint()
        raise CLIError(state["error"])

    collect(c, out_dir, state.get("project_id"), state.get("simulation_id"), state.get("report_id"))
    state["export"] = do_export(out_dir, os.path.join(out_dir, "dashboard.html"), a.title)
    state["finished_at"] = datetime.now().isoformat()
    checkpoint()
    if a.close_env and state.get("simulation_id"):
        _try("close-env", lambda: c.data("POST", "/api/simulation/close-env",
                                          json={"simulation_id": state["simulation_id"], "timeout": 30}, timeout=60))
    return state


# --------------------------------------------------------------------------
# argparse
# --------------------------------------------------------------------------

def cli_version() -> str:
    """Backend version from backend/pyproject.toml, then package metadata, then a fallback."""
    pyproject = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pyproject.toml")
    try:
        with open(pyproject, encoding="utf-8") as fh:
            m = re.search(r'^version\s*=\s*"([^"]+)"', fh.read(), re.M)
        if m:
            return m.group(1)
    except OSError:
        pass
    try:
        from importlib import metadata
        return metadata.version("mirofish-backend")
    except Exception:
        return "unknown"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mirofish", description="MarketMirror: test ads, messages, prices, launches and sales pitches on simulated buyers (MiroFish engine). Start with: quickstart.")
    p.add_argument("--version", action="version", version=f"%(prog)s {cli_version()}")
    p.add_argument("--base-url", default=DEFAULT_BASE_URL, help="backend URL (default %(default)s, env MIROFISH_URL)")
    p.add_argument("--pretty", action="store_true", help="indent JSON output")
    p.add_argument("--env-file", default=None, metavar="FILE",
                   help="settings file to read the API token from (default MIROFISH_ENV_FILE, then the repo .env)")
    p.add_argument("--lang", default=None, help="Accept-Language sent to the backend (en/zh), default en")
    p.add_argument("--emotions", choices=["off", "observe", "on"], default=None,
                   help="simulated feelings: observe (default) records them, on also lets them steer behaviour, off "
                        "leaves them out (env MM_EMOTIONS)")
    # Same global flags accepted after the subcommand too (e.g. `list --pretty`).
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--base-url", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--pretty", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--env-file", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--lang", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--emotions", choices=["off", "observe", "on"], default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd", required=True)
    _add = sub.add_parser
    sub.add_parser = lambda *a, **k: _add(*a, parents=[common], **k)  # type: ignore[assignment]

    def waitopts(sp, timeout=3600):
        sp.add_argument("--no-wait", action="store_true", help="return right after starting the async task")
        sp.add_argument("--timeout", type=float, default=timeout, help="max seconds to wait (default %(default)s)")
        sp.add_argument("--interval", type=float, default=5, help="poll interval seconds")

    def probe_opts(sp):
        sp.add_argument("--herding-probe", type=float, nargs="?", const=0.5, metavar="SHARE",
                        help="randomized herding probe (changes the run): a neutral account gives SHARE of each round's "
                             "persona posts one early vote (default 0.5; 0 turns it off); see feed_story.json herding.probe")
        sp.add_argument("--herding-probe-seed", type=int, metavar="N", help="seed for the probe's assignment")

    sub.add_parser("health", help="check the backend is up")

    s = sub.add_parser("run", help="whole pipeline: upload -> graph -> simulate -> report -> export")
    s.add_argument("--seed", nargs="+", required=True, help="seed files (pdf/md/txt)")
    s.add_argument("--requirement", required=True, help="prediction question; text or @file")
    s.add_argument("--context", help="optional additional context; text or @file")
    s.add_argument("--platform", choices=["twitter", "reddit", "parallel"], default="parallel")
    s.add_argument("--max-rounds", type=int, default=10, help="cap simulation rounds (default %(default)s; cost!)")
    s.add_argument("--name", help="project name")
    s.add_argument("--scrub-seeds", action="store_true",
                   help="upload a copy of the text seeds with emails, phones, handles and links replaced")
    s.add_argument("--no-pii-check", action="store_true", help="skip the warning about personal data in seeds")
    s.add_argument("--out", help="output dir (default ./mirofish_runs/<timestamp>)")
    s.add_argument("--title", help="dashboard title")
    s.add_argument("--parallel", type=int, default=DEFAULT_PARALLEL, help="parallel profile generation (default: CPU count)")
    s.add_argument("--entity-types", nargs="+", help="only turn these entity types into agents (fewer agents = cheaper)")
    s.add_argument("--personas", help="persona spec JSON: audience segments (country, ages, role, count) and "
                                      "communities; see docs/personas.md")
    s.add_argument("--auto-personas", type=int, metavar="N",
                   help="let Claude plan about N personas (and their communities) from the requirement")
    s.add_argument("--personas-lite", action="store_true", help="skip the life interviews (cheaper, shallower people)")
    s.add_argument("--no-graph-memory", action="store_true", help="don't write agent activity back into the graph")
    s.add_argument("--no-report", action="store_true", help="skip report generation")
    s.add_argument("--stop-after", choices=["prepare", "simulate"], help="stop the pipeline early")
    s.add_argument("--posts", help="brand posts at round 0: @posts.json [{agent, platform?, content}] (captions.json works)")
    s.add_argument("--events", help="scheduled posts: @events.json [{round, agent, platform?, content, label?}]")
    s.add_argument("--survey", action="store_true", help="after the rounds, ask everyone the buyer survey")
    s.add_argument("--offer", help="what is being sold or promoted, e.g. 'Acme free practice test'")
    s.add_argument("--goal", help="the conversion you care about, e.g. 'sign up for the free practice test'")
    s.add_argument("--messages", help="ads/messages to test: text or @file (JSON list, '---' blocks, or one per line)")
    s.add_argument("--split", action="store_true", help="split test: each person sees one message (needs 2+)")
    s.add_argument("--pricing", metavar="CURRENCY", help="add price-sensitivity questions in this currency")
    s.add_argument("--close-env", action="store_true", help="close the simulation env at the end (disables interviews)")
    probe_opts(s)
    s.add_argument("--timeout", type=float, default=3600, help="timeout per async step (s)")
    s.add_argument("--run-timeout", type=float, default=4 * 3600, help="timeout for the simulation run (s)")
    s.add_argument("--interval", type=float, default=5)

    s = sub.add_parser("upload", help="upload seed files + requirement; generates the ontology (creates a project)")
    s.add_argument("--seed", nargs="+", required=True)
    s.add_argument("--requirement", required=True, help="text or @file")
    s.add_argument("--context", help="text or @file")
    s.add_argument("--name")
    s.add_argument("--scrub-seeds", action="store_true",
                   help="upload a copy of the text seeds with emails, phones, handles and links replaced")
    s.add_argument("--no-pii-check", action="store_true", help="skip the warning about personal data in seeds")

    s = sub.add_parser("seed-check", help="warn about contact details in seed files before upload (offline, nothing sent)")
    s.add_argument("--seed", nargs="+", required=True, help="seed file paths")

    s = sub.add_parser("build-graph", help="build the knowledge graph for a project")
    s.add_argument("--project", required=True)
    s.add_argument("--force", action="store_true", help="rebuild even if a graph exists")
    s.add_argument("--chunk-size", type=int)
    s.add_argument("--chunk-overlap", type=int)
    waitopts(s)

    s = sub.add_parser("create-sim", help="create a simulation for a project")
    s.add_argument("--project", required=True)
    s.add_argument("--graph", help="graph id (default: the project's)")
    s.add_argument("--platform", choices=["twitter", "reddit", "parallel"], default="parallel")

    s = sub.add_parser("prepare", help="generate agent profiles + simulation config")
    s.add_argument("--simulation", required=True)
    s.add_argument("--parallel", type=int, default=DEFAULT_PARALLEL)
    s.add_argument("--entity-types", nargs="+")
    s.add_argument("--no-llm-profiles", action="store_true", help="rule-based profiles (cheaper, lower quality)")
    s.add_argument("--personas", help="persona spec JSON: audience segments (country, ages, role, count) and "
                                      "communities; see docs/personas.md")
    s.add_argument("--auto-personas", type=int, metavar="N",
                   help="let Claude plan about N personas (and their communities) from the requirement")
    s.add_argument("--personas-lite", action="store_true", help="skip the life interviews (cheaper, shallower people)")
    s.add_argument("--force", action="store_true", help="regenerate even if prepared")
    s.add_argument("--resume-only", action="store_true", help="finish from complete saved profiles; never regenerate profiles")
    waitopts(s)

    s = sub.add_parser("start", help="start the simulation (and wait for it by default)")
    s.add_argument("--simulation", required=True)
    s.add_argument("--platform", choices=["auto", "twitter", "reddit", "parallel"], default="auto")
    s.add_argument("--max-rounds", type=int)
    s.add_argument("--no-graph-memory", action="store_true")
    s.add_argument("--no-force", action="store_true", help="don't restart/clean an already-run simulation")
    probe_opts(s)
    waitopts(s, 4 * 3600)

    s = sub.add_parser("wait", help="wait for a running simulation to finish")
    s.add_argument("--simulation", required=True)
    s.add_argument("--timeout", type=float, default=4 * 3600)
    s.add_argument("--interval", type=float, default=5)

    s = sub.add_parser("stop", help="force-stop a running simulation")
    s.add_argument("--simulation", required=True)

    s = sub.add_parser("close-env", help="gracefully close the simulation env (ends interview mode)")
    s.add_argument("--simulation", required=True)
    s.add_argument("--wait-s", type=int, default=30)

    s = sub.add_parser("status", help="show simulation / project / task status")
    s.add_argument("--simulation")
    s.add_argument("--project")
    s.add_argument("--task")

    s = sub.add_parser("report", help="plain-language market report (default) or the engine's narrative report")
    s.add_argument("--simulation", required=True)
    s.add_argument("--engine", choices=["market", "upstream"], default="market",
                   help="market = plain-language report from every test in the run; upstream = MiroFish ReportAgent")
    s.add_argument("--brand", help="brand name for the report title")
    s.add_argument("--run-dir", help="run folder (default mirofish_runs/<simulation>)")
    s.add_argument("--no-export", action="store_true", help="don't re-export the dashboard")
    s.add_argument("--title")
    s.add_argument("--force", action="store_true", help="upstream: regenerate")
    s.add_argument("--out", help="also write markdown here")
    s.add_argument("--markdown-only", action="store_true")
    waitopts(s)

    s = sub.add_parser("chat", help="ask the ReportAgent a question about a simulation")
    s.add_argument("--simulation", required=True)
    s.add_argument("--message", required=True, help="text or @file")
    s.add_argument("--history", help="JSON file to load/save chat history (multi-turn)")

    s = sub.add_parser("interview", help="interview one/several/all simulated agents (env must still be alive)")
    s.add_argument("--simulation", required=True)
    s.add_argument("--agent", type=int, nargs="+", help="agent id(s) (user_id from `profiles`)")
    s.add_argument("--all", action="store_true", help="ask every agent")
    s.add_argument("--prompt", required=True, help="text or @file")
    s.add_argument("--platform", choices=["twitter", "reddit"])
    s.add_argument("--wait-s", type=int, default=120, help="server-side interview timeout (s)")

    s = sub.add_parser("profiles", help="list agent profiles of a simulation")
    s.add_argument("--simulation", required=True)
    s.add_argument("--platform", choices=["twitter", "reddit"])
    s.add_argument("--brief", action="store_true")

    s = sub.add_parser("list", help="list projects / simulations / reports")
    s.add_argument("what", nargs="?", default="all", choices=["all", "projects", "simulations", "reports"])
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--full", action="store_true")

    s = sub.add_parser("export", help="build the self-contained HTML dashboard (+ report.md, summary.json)")
    s.add_argument("--run-dir", help="existing run dir to render offline, or where to save fetched JSON")
    s.add_argument("--project")
    s.add_argument("--simulation")
    s.add_argument("--report")
    s.add_argument("--out", help="output HTML path (default <run-dir>/dashboard.html)")
    s.add_argument("--title")

    s = sub.add_parser("survey", help="buyer survey of every simulated person: intent, objections, best message, price")
    s.add_argument("--simulation", required=True)
    s.add_argument("--offer", help="what is being sold or promoted, e.g. 'Acme free practice test'")
    s.add_argument("--goal", help="the conversion you care about, e.g. 'sign up for the free practice test'")
    s.add_argument("--messages", help="ads/messages to test: text or @file (JSON list, '---' blocks, or one per line)")
    s.add_argument("--split", action="store_true", help="split test: each person sees one message (needs 2+)")
    s.add_argument("--pricing", metavar="CURRENCY", help="add price-sensitivity questions in this currency")
    s.add_argument("--platform", choices=["twitter", "reddit"], help="which platform's agents to ask (default reddit)")
    s.add_argument("--batch", type=int, default=INTERVIEW_BATCH, help="people per interview call (default %(default)s)")
    s.add_argument("--wait-s", type=int, default=INTERVIEW_WAIT_S, help="server-side timeout per batch (s)")
    s.add_argument("--limit", type=int, help="only ask the first N people (quick, cheap check)")
    s.add_argument("--retest", type=int, default=0, help="re-ask N people a week later (simulated) and report agreement")
    s.add_argument("--settle", action="store_true", help="stop asking once the would-convert shares are settled (settle.py)")
    s.add_argument("--settle-margin", type=float, default=5.0, help="settle: target +/- points per cell (default 5)")
    s.add_argument("--settle-min", type=int, default=60, help="settle: minimum answers per cell (default 60)")
    s.add_argument("--settle-cells", default="provider", help="settle: provider, segment, segment,provider or all")
    s.add_argument("--assignment-seed", type=int, default=11,
                   help="reproducible split-message assignment and retest sample (default %(default)s)")
    s.add_argument("--no-estimate", action="store_true",
                   help="skip the segment-level described distributions (two calls per segment) shown next to SSR")
    s.add_argument("--no-ssr", action="store_true",
                   help="skip mapping free-text answers to rating distributions (use the stated numbers only)")
    s.add_argument("--ssr-engine", choices=["embeddings", "jev", "auto"],
                   help="what maps free text to ratings: local embeddings (default, or the backend's SSR_ENGINE), "
                        "jev (TypeSafe's decision model, needs a key) or auto (Jev, embeddings for what it did not rate)")
    s.add_argument("--objection-check", action="store_true",
                   help="have Jev label each main objection and report agreement with the person's own tag (needs a Jev key)")
    s.add_argument("--run-dir", help="where survey.json and the dashboard go (default mirofish_runs/<simulation>)")
    s.add_argument("--no-export", action="store_true", help="don't re-collect and re-export the dashboard")
    s.add_argument("--title")

    s = sub.add_parser("feedtest", help="put ads into simulated Facebook/Instagram/Reddit/TikTok/LinkedIn/X feeds")
    s.add_argument("--simulation", required=True)
    s.add_argument("--creatives", required=True, help="@ads.json: list of ads, or {creatives, landing, benchmarks}")
    s.add_argument("--landing", help="@landing.json: page model {load_seconds, language, shows, form_fields, price}")
    s.add_argument("--benchmarks", help="@past_ads.json from ads-import, or {platform: {cpm, ctr, budget, currency}}")
    s.add_argument("--waves", type=int, default=3, help="later waves see earlier reactions and comments (default %(default)s)")
    s.add_argument("--organic", type=int, default=5, help="organic posts around each ad (default %(default)s)")
    s.add_argument("--exposures", type=int, default=2, help="times each person scrolls past the ad, with wear-out (default %(default)s)")
    s.add_argument("--no-attention-gate", action="store_true",
                   help="ask about every exposure instead of deciding in code whether the ad is noticed")
    s.add_argument("--limit", type=int, help="only the first N personas (quick, cheap check)")
    s.add_argument("--seeds", type=int, default=1,
                   help="repeat with N different seeds and report each creative's range (N x the cost; default %(default)s)")
    s.add_argument("--competitor", help="@competitor.json or JSON {name, offer|text|headline, price?}: a rival "
                                         "counter-offer / price shock shown in the same feeds (summary.competitor_shock)")
    s.add_argument("--vision", choices=["describe", "direct", "off"],
                   help="creatives with image / video / frames: describe (default) = one vision call per creative writes "
                        "what it shows and a pre-flight checklist, then every buyer reads that; direct = every buyer's "
                        "scroll call also carries the picture (API providers; cached per creative); off = text only")
    s.add_argument("--wearout", nargs="?", const="on", default=None,
                   help="per-creative wear-out (build-up, decay, recovery): bare = documented defaults, or JSON / @file "
                        "{build_up, peak, decay, recovery, gap_days}; off by default")
    s.add_argument("--dwell", nargs="?", const="on", default=None,
                   help="Weibull dwell times on the feed and landing page: bare = defaults, or JSON / @file "
                        "{feed: {shape, scale}, landing: {shape, scale}}; off by default")
    s.add_argument("--generic-baseline", action="store_true",
                   help="also rank the ads with one zero-persona generic reader (summary.generic_baseline; one extra call)")
    s.add_argument("--parallel", type=int, default=DEFAULT_PARALLEL)
    s.add_argument("--run-dir", help="default mirofish_runs/<simulation>")
    s.add_argument("--no-export", action="store_true")
    s.add_argument("--title")

    s = sub.add_parser("website-test", help="prepared personas browse a real product URL; record actions, screenshots and DOM-verified goals")
    s.add_argument("--simulation", required=True)
    s.add_argument("--url", help="real product or landing-page URL")
    s.add_argument("--goal", choices=("explore_product", "add_to_cart", "reach_signup", "complete_signup", "reach_checkout", "custom"))
    s.add_argument("--task", help="the visitor's specific task and constraints")
    s.add_argument("--spec", help="@website_test.json with outcome checks and optional supplied test data")
    s.add_argument("--limit", type=int, help="synthetic visitors, 1–20; default 3")
    s.add_argument("--steps", type=int, help="actions per visitor, 1–30; default 12")
    s.add_argument("--device", choices=("mobile", "desktop"))
    s.add_argument("--headed", action="store_const", const=False, default=None, dest="headless", help="show the Chromium window (requires a graphical session)")
    s.add_argument("--record-video", action="store_true", default=None, help="save visitor tab recordings; use disposable test data")
    s.add_argument("--record-trace", action="store_true", default=None, help="save Playwright traces; traces may contain unredacted test data")
    s.add_argument("--recoveries", type=int, help="fresh-observation recoveries per visitor, 0–5; default 2")
    s.add_argument("--observation-mode", choices=("compact", "full"), help="compact model context (default) or full observations for comparison")
    s.add_argument("--observation-text-chars", type=int, help="compact page text limit, 1000–10000; default 4000")
    s.add_argument("--max-model-calls", type=int, help="whole-run model call limit, including failures")
    s.add_argument("--max-input-tokens", type=int, help="whole-run reported input-token threshold, including cached tokens; checked between calls")
    s.add_argument("--max-elapsed-s", type=float, help="whole-run time threshold; cannot interrupt an in-flight operation")
    s.add_argument("--loop-limit", type=int, help="stop before this repeated action on equivalent state, 2–10; default 3")
    s.add_argument("--out", help="export folder; default a separate website run")

    s = sub.add_parser("panel", help="independent, anonymized analyst panel over posts, comments, feed test and survey; "
                                     "`panel export|import` fields the run's real-check questions with a human panel")
    s.add_argument("action", nargs="?", choices=["export", "import"],
                   help="human panel: export the real-check questions as a survey file, or import the answers "
                        "(no connectors, no spend); leave out for the simulated analyst panel")
    s.add_argument("--simulation", help="analyst panel: the simulation")
    s.add_argument("--format", choices=["qualtrics", "csv"], help="export: Qualtrics TXT (Advanced format, default) "
                                                                  "or a generic CSV of questions")
    s.add_argument("--answers", help="import: the provider's answer CSV (a Qualtrics export or one row per person)")
    s.add_argument("--map", action="append", help="import: column=answer column when the names differ (y=Q1)")
    s.add_argument("--out", help="export: survey file (default <run>/panel_survey.txt|csv); import: default "
                                 "<run>/real_answers.csv")
    s.add_argument("--analysts", type=int, default=5, help="2-9 analysts, each with a different lens")
    s.add_argument("--brief", help="what you want to decide (text or @file)")
    s.add_argument("--run-dir", help="default mirofish_runs/<simulation>")
    s.add_argument("--no-export", action="store_true")
    s.add_argument("--title")

    s = sub.add_parser("ads-import", help="turn a Meta/Google Ads export (CSV/JSON) into a seed file + benchmarks")
    s.add_argument("file", help="ads export: CSV from Ads Manager / Google Ads, or JSON rows")
    s.add_argument("--out", required=True, help="seed markdown to write, e.g. scenarios/x/past_ads.md")
    s.add_argument("--json", help="summary + benchmarks JSON (default next to --out)")
    s.add_argument("--title")

    s = sub.add_parser("creative-metrics", help="real per-creative hook rate, thumbstop, hold rate, CTR, CPC, CPA and a "
                                                "fatigue flag from Meta, TikTok and Google Ads exports (offline)")
    s.add_argument("--ads", nargs="+", required=True, help="one or more CSV / JSON exports (one platform per file)")
    s.add_argument("--platform", choices=["auto", "meta", "tiktok", "google"], default="auto",
                   help="the exports' platform (default: told from the column names)")
    s.add_argument("--out", help="JSON path (default creative_metrics.json next to the first export); Markdown next to it")
    s.add_argument("--date-order", choices=["dmy", "mdy"], help="day-first or month-first, needed only when every "
                                                                "date in a column could be either (e.g. 03/04/2026)")

    s = sub.add_parser("actuals-import", help="normalize ads, email, website, CRM or survey export with provenance and validation errors")
    s.add_argument("file", help="CSV or JSON export")
    s.add_argument("--source-type", required=True, choices=["ads", "email", "website", "crm", "survey"])
    s.add_argument("--map", nargs="*", help="normalized_field=export_column pairs")
    s.add_argument("--source", help="human-readable export source")
    s.add_argument("--market", help="market when absent in export")
    s.add_argument("--date", help="YYYY-MM-DD when absent in export")
    s.add_argument("--quality", help="quality label, default user_export_unverified")
    s.add_argument("--out", help="normalized JSON output path")

    s = sub.add_parser("campaign-plan", help="turn a product profile and cited research into a saved campaign plan and runnable test specs")
    s.add_argument("--profile", help="product_profile.json")
    s.add_argument("--project", help="existing project id")
    s.add_argument("--research", help="research.json or voices.json")
    s.add_argument("--goal", required=True, help="business conversion goal")
    s.add_argument("--budget", required=True, type=float)
    s.add_argument("--currency", default="USD")
    s.add_argument("--period", default="test period")
    s.add_argument("--channels", nargs="*", help="search organic paid_social email sales referral")
    s.add_argument("--out", help="campaign_plan.json path")

    s = sub.add_parser("holdout-backtest", help="compare persona estimates against a training-mean no-persona baseline on held-out real experiments")
    s.add_argument("--pairs", required=True, help="JSON rows with sim, real and split=train|holdout")
    s.add_argument("--out", help="save backtest JSON")

    s = sub.add_parser("backtest", help="compare simulated creative rankings with real ad results (stores real-vs-simulated CTR pairs for predict)")
    s.add_argument("--brand", help="brand name for the calibration store")
    s.add_argument("--run-dir", required=True, help="run folder with feed_test.json")
    s.add_argument("--actuals", required=True, help="JSON written by actuals-import or ads-import")
    s.add_argument("--map", nargs="*", help="creative_id=Real ad name pairs (or set 'real_ad' on each creative)")

    s = sub.add_parser("captions", help="write platform-native post/ad captions from a brief (and a run's objections)")
    s.add_argument("--brief", required=True, help="text or @brief.md")
    s.add_argument("--platform", default="instagram", choices=["instagram", "facebook", "tiktok", "reddit", "linkedin", "x", "twitter"])
    s.add_argument("--n", type=int, default=6)
    s.add_argument("--audience", help="who the captions are for")
    s.add_argument("--language", help="e.g. 'Hinglish', 'Taglish', 'Bahasa Indonesia'")
    s.add_argument("--tone")
    s.add_argument("--page", help="brand/page name used in creatives and posts")
    s.add_argument("--run-dir", help="fold in the top objections from this run's summary.json")
    s.add_argument("--out", help="output JSON (default captions_<platform>.json)")

    s = sub.add_parser("market-test", help="all-in-one: personas -> feed test -> rounds -> survey -> panel -> dashboard")
    s.add_argument("config", help="JSON config: name, title, seeds, requirement, personas, creatives, rounds, seeds_n "
                                  "(feed-test repeats), survey, panel, approve_spend, max_spend_usd (see README)")

    s = sub.add_parser("pitch", help="sales rehearsal: pitch every simulated buyer, answer their objections with rebuttals")
    s.add_argument("--simulation", required=True)
    s.add_argument("--script", required=True, help="the pitch text or @file.md")
    s.add_argument("--rebuttals", help="@file.md with '## price' / '## trust' / '## any' sections, or JSON {type: text}")
    s.add_argument("--product", help="what is being sold (one line)")
    s.add_argument("--channel", default="message", choices=["message", "call", "demo", "email", "dm"])
    s.add_argument("--segment", help="only this audience")
    s.add_argument("--agents", type=int, nargs="*", help="only these agent ids")
    s.add_argument("--batch", type=int, default=INTERVIEW_BATCH, help="people per interview call (default %(default)s)")
    s.add_argument("--run-dir", help="run folder to update (default: mirofish_runs/<simulation>)")
    s.add_argument("--no-export", action="store_true")

    s = sub.add_parser("ideas", help="next test ideas from real ad results (export or connected ads tool rows) and a run")
    s.add_argument("--ads", help="Meta/Google Ads export (CSV/JSON)")
    s.add_argument("--rows", help="@file.json with ad rows (e.g. fetched from an ads API by an agent)")
    s.add_argument("--run-dir", help="run folder with summary.json (objections, audiences, decision)")
    s.add_argument("--brand")
    s.add_argument("--brief", help="text or @file")
    s.add_argument("--n", type=int, default=8)
    s.add_argument("--out", help="ideas.json path (default: <run-dir>/ideas.json)")

    s = sub.add_parser("ad-patterns", help="label real ads (yours or competitors') on 7 creative dimensions; find the patterns that last")
    s.add_argument("--ads", help="CSV/JSON of ads: Meta Ad Library / scraper JSON, an ad-account export or a sheet")
    s.add_argument("--rows", help="@file.json or inline JSON list of ad rows (e.g. fetched by an agent)")
    s.add_argument("--run-dir", help="run folder: its feed-test creatives get the same labels (simulated, shown apart); "
                                     "ad_patterns.json lands here and the dashboard is refreshed")
    s.add_argument("--engine", default="auto", choices=["auto", "llm", "jev", "supplied"],
                   help="auto = Jev when configured, else the chat model; supplied = labels already in the rows (offline)")
    s.add_argument("--brand")
    s.add_argument("--now", help="collection date (YYYY-MM-DD) for rows without collected_at (default today)")
    s.add_argument("--max-ads", type=int, default=300)
    s.add_argument("--vision", action="store_true", help="describe each row's image / video (image, image_url, "
                                                         "thumbnail_url or video) first, so labels read the picture (backend)")
    s.add_argument("--out", help="ad_patterns.json path (default: <run-dir>/ad_patterns.json or ./ad_patterns.json)")

    s = sub.add_parser("choice-test", help="MaxDiff (rank claims/features), choice-based conjoint (what drives choice) or "
                                           "Gabor-Granger (demand at each price) on the simulated people")
    s.add_argument("--simulation", required=True)
    s.add_argument("--kind", required=True, choices=["maxdiff", "conjoint", "gabor_granger"])
    s.add_argument("--spec", required=True, help="@spec.json: maxdiff {items, topic}; conjoint {attributes: {name: [levels]}, "
                                                 "price_attribute?, held_fixed?, tasks?, topic}; gabor_granger {prices, topic}")
    s.add_argument("--limit", type=int, help="ask at most this many people")
    s.add_argument("--segment", help="only this segment")
    s.add_argument("--run-dir", help="where choice_<kind>.json lands (default mirofish_runs/<simulation>)")
    s.add_argument("--real", help="conjoint: real choices CSV; adds PPI++ part-worths with intervals "
                                  "(calibration_conjoint.json, see calibrate-regression)")

    s = sub.add_parser("ask", help="talk to one saved simulated person after the run (no live environment needed)")
    s.add_argument("--simulation", required=True)
    s.add_argument("--person", type=int, required=True, help="agent id (see `profiles --brief`)")
    s.add_argument("message", help="what to ask, or @file")
    s.add_argument("--history", help="@chat.json: earlier turns; the reply is appended so the next ask continues")

    s = sub.add_parser("focus-group", help="moderated focus group of saved personas: private verdict, discussion, "
                                           "private verdict, themes, and how much the group moved them")
    s.add_argument("--simulation", required=True)
    s.add_argument("--guide", required=True, help="questions, one per line: text or @guide.md")
    s.add_argument("--people", type=int, default=6, help="2-8 participants, taken in turn from each segment")
    s.add_argument("--segment", help="only this segment")
    s.add_argument("--agents", type=int, nargs="+", help="explicit agent ids instead")
    s.add_argument("--offer")
    s.add_argument("--goal")
    s.add_argument("--rounds", type=int, default=1, help="passes per question (2 adds 'did anything change your mind?')")
    s.add_argument("--run-dir", help="where focus_group.json lands (default mirofish_runs/<simulation>)")

    s = sub.add_parser("forecast", help="pre-registered forecasts: lock a run's predictions (hashed) before the real "
                                        "result exists, score them later, publish hits and misses")
    s.add_argument("action", choices=["lock", "score", "table"])
    s.add_argument("--run-dir", help="the run to lock or score")
    s.add_argument("--ledger", help="append-only ledger (default mirofish_runs/forecast_ledger.jsonl)")
    s.add_argument("--note", help="lock: what this forecast is for")
    s.add_argument("--due", help="lock: when the real result is expected (e.g. 2026-12-15)")
    s.add_argument("--tolerance", type=float, help="lock: hit window for the rate, in points (default 5; locked with the forecast)")
    s.add_argument("--actual", help="score: @real.json {rate, segment_rates, message_rates, creative_rates, decision_held}")
    s.add_argument("--source", help="score: where the real numbers come from")
    s.add_argument("--out", help="table: Markdown path (default next to the ledger)")

    s = sub.add_parser("abtest", help="real A/B test results: analyze (lift, intervals, SRM, sequential, CUPED, "
                                      "guardrails, verdict), plan a test, or score a run's simulated winner (offline)")
    s.add_argument("action", choices=["analyze", "plan", "score", "guardrail-check"])
    s.add_argument("--data", help="analyze: results.csv / rows.json (or @rows.json): aggregate rows {variant, visitors, "
                                  "conversions}, per-user rows {variant, converted, value?, pre_value?} or per-user "
                                  "ratio rows {variant, numerator, denominator} / {variant, user_id, clicks, impressions}")
    s.add_argument("--control", help="control variant (default: the first one)")
    s.add_argument("--split", help="analyze: planned split for the sample ratio check, e.g. 50,50 (default equal)")
    s.add_argument("--metric", help="analyze: outcome column (default conversions, signups, clicks ... in that order)")
    s.add_argument("--exposure", help="analyze: exposure column (default visitors, users, sends, impressions ...)")
    s.add_argument("--guardrail", action="append", help="analyze: a guardrail column; a significant move the wrong way "
                                                       "blocks shipping (refunds:lower / retention:higher; repeatable)")
    s.add_argument("--sequential", action="store_true", help="analyze: always-valid p-values (mSPRT) for peeking")
    s.add_argument("--covariate", help="analyze: CUPAC covariate, a per-user column (e.g. pred_rate) or a JSON map "
                                       "{segment: rate} joined by the segment column")
    s.add_argument("--covariate-run", help="analyze: the simulation run the covariate came from (named in the output); "
                                           "without --covariate its per-segment simulated rates are used")
    s.add_argument("--look", type=int, help="analyze: which planned look this is (group sequential), with --of")
    s.add_argument("--looks", "--of", dest="looks", type=int,
                   help="plan / analyze: number of planned looks for a group sequential design")
    s.add_argument("--spending", choices=["obf", "pocock", "ld-obf", "ld-pocock"], default="obf",
                   help="group sequential boundaries: classical O'Brien-Fleming or Pocock, or Lan-DeMets spending of "
                        "either type (ld-*, for looks that drift from the plan; default obf)")
    s.add_argument("--fractions", help="group sequential: information fraction at each look, e.g. 0.3,0.6,1 "
                                       "(default equal spacing)")
    s.add_argument("--per-user", action="store_true", help="analyze: read rows with a user id next to exposure and "
                                                          "metric columns as per-user ratio rows (default: only when "
                                                          "the ids vary within an arm)")
    s.add_argument("--tau", type=float, help="analyze: mSPRT mixing SD on the difference (default 10%% of the pooled "
                                             "rate at the first look, fixed before later looks)")
    s.add_argument("--correction", choices=["holm", "bh"], default="holm",
                   help="analyze: multiple-comparison correction across arms and segments (default holm)")
    s.add_argument("--segment-field", help="analyze: column to break results down by, exploratory (default: segment, "
                                           "when present)")
    s.add_argument("--min-lift", type=float, default=0.05, help="analyze: smallest relative lift worth finding (0.05)")
    s.add_argument("--seed", type=int, default=7, help="analyze: seed for the Bayesian draws")
    s.add_argument("--alpha", type=float, default=0.05)
    s.add_argument("--power", type=float, default=0.8)
    s.add_argument("--baseline", type=float, help="plan: real baseline rate (0.03 = 3%%)")
    s.add_argument("--mde-abs", type=float, help="plan: smallest absolute lift to detect (0.005 = half a point)")
    s.add_argument("--mde-rel", type=float, help="plan: smallest relative lift to detect (0.1 = 10%%)")
    s.add_argument("--arms", type=int, default=2, help="plan: number of arms including the control")
    s.add_argument("--daily", type=float, help="plan: daily traffic across all arms, for days and MDE by duration")
    s.add_argument("--n", type=float, help="plan: fixed people per arm, gives the smallest detectable lift")
    s.add_argument("--run-dir", help="plan / score: a run with a simulated split test")
    s.add_argument("--real", help="score: abtest.json from abtest analyze")
    s.add_argument("--ledger", help="score: ledger to append to, created when missing (default: the runs folder's "
                                    "forecast_ledger.jsonl, or abtest_scores.jsonl there when it does not exist)")
    s.add_argument("--source", help="score: where the real result comes from")
    s.add_argument("--map", action="append", help="score: real=simulated arm pairs (A=#1,B=#2; repeatable) when names "
                                                  "or positions don't match the arms one to one")
    s.add_argument("--out", help="analyze: abtest.json path (abtest.md is written next to it); plan: optional JSON path")
    s = sub.add_parser("experiment-sync", help="pull a real experiment's results from GrowthBook or PostHog (read-only), "
                                               "analyse them into the run's abtest.json and score the simulated split")
    s.add_argument("action", choices=["pull"])
    s.add_argument("--platform", required=True, choices=["growthbook", "posthog"])
    s.add_argument("--experiment", required=True, help="the experiment id on that platform")
    s.add_argument("--run-dir", required=True, help="the run with the simulated split test; abtest.json lands here")
    s.add_argument("--api-url", help="the platform's API host (default GROWTHBOOK_API_URL / POSTHOG_HOST, else "
                                     "https://api.growthbook.io/api or https://us.posthog.com). The key is sent only "
                                     "to the platform's own hosts or the one set in that environment variable; https "
                                     "only, except localhost. --base-url stays the MarketMirror backend URL")
    s.add_argument("--allow-custom-host", action="store_true",
                   help="send the key to an --api-url that is neither the platform's own host nor the configured "
                        "one (a person at a terminal only; the MCP tool and the chat cannot set this)")
    s.add_argument("--project", help="posthog: project id (default POSTHOG_PROJECT_ID)")
    s.add_argument("--metric", help="metric id, uuid or name (default: the experiment's first metric)")
    s.add_argument("--guardrail", action="append", help="a guardrail metric id or name, optionally with a "
                                                       "non-inferiority margin (refunds:0.5pp:lower; repeatable)")
    s.add_argument("--control", help="control variant name (default: the platform's first variant)")
    s.add_argument("--map", action="append", help="real=simulated arm pairs (A=#1,B=#2; repeatable); without it the "
                                                  "result is analysed but not scored")
    s.add_argument("--ledger", help="ledger to append the score to (default: the runs folder's forecast_ledger.jsonl)")
    s = sub.add_parser("mmm", help="MMM bridge: real lift test -> Meridian ROI prior; import MMM response curves; "
                                   "split a budget under them (offline, not simulated)")
    s.add_argument("action", choices=["export-priors", "import-curves", "budget"])
    s.add_argument("--abtest", help="export-priors: abtest.json from abtest analyze (a real test)")
    s.add_argument("--channel", default="media", help="export-priors: the media channel the test measured")
    s.add_argument("--spend", type=float, help="export-priors: spend on the channel for the variant arm during the test")
    s.add_argument("--value-per-conversion", type=float, help="export-priors: revenue per conversion, for revenue ROI "
                                                              "(default: ROI in conversions per unit of spend)")
    s.add_argument("--variant", help="export-priors: which variant (default the verdict's winner)")
    s.add_argument("--exposed", type=float, help="export-priors: people the lift applies to (default the variant arm)")
    s.add_argument("--allow-null", action="store_true", help="export-priors: export a test that was not significant")
    s.add_argument("--start", help="export-priors: test start date (for CalibrationBuilder)")
    s.add_argument("--end", help="export-priors: test end date")
    s.add_argument("--file", help="import-curves: curves.json ({channels: {name: {ec, slope, max_response, decay} or "
                                  "{points: [[spend, response], ...]}}}) or curves.csv (channel,spend,response or "
                                  "channel,ec,slope,max_response,decay)")
    s.add_argument("--source", help="import-curves: which model the curves come from (e.g. Meridian 2026-11)")
    s.add_argument("--period", help="import-curves: the period one curve covers (default week)")
    s.add_argument("--total", type=float, help="budget: total budget per period to split")
    s.add_argument("--step", type=float, help="budget: allocation step (default total / 1000)")
    s.add_argument("--curves", help="budget: curves file (default <runs>/mmm_curves.json)")
    s.add_argument("--runs", help="runs folder (default mirofish_runs)")
    s.add_argument("--out", help="export-priors: priors.json (merged per channel); import-curves: default "
                                 "<runs>/mmm_curves.json; budget: default <runs>/mmm_budget.json")
    s = sub.add_parser("scorecard", help="track record: how simulated results compared with real ones across runs "
                                         "(forecast ledger, backtests, calibrations, A/B scores), misses included (offline)")
    s.add_argument("--runs", help="runs folder (default mirofish_runs)")
    s.add_argument("--ledger", help="forecast ledger (default <runs>/forecast_ledger.jsonl)")
    s.add_argument("--out", help="scorecard JSON path (default <runs>/scorecard.json; Markdown next to it)")

    # [run-index] the run's local SQLite index and graph (backend/app/services/run_index)
    s = sub.add_parser("index", help="build or reuse a run's local index: people, answers, objections, posts, feed, "
                                     "reports and a graph in one SQLite file (offline, no model call)")
    s.add_argument("--run-dir", required=True, help="saved run folder")
    s = sub.add_parser("query", help="ask a run's index: --spec @q.json, --ask \"who said no and why\", --search "
                                     "price, --graph '{\"pattern\": \"influencers\"}', or the results summary (offline)")
    s.add_argument("--run-dir", required=True, help="saved run folder")
    s.add_argument("--spec", help="question_spec JSON or @file: {source, group_by, metric, field, filters, top, quotes}")
    s.add_argument("--ask", help="a plain request answered with no model call")
    s.add_argument("--search", help="words to find in everything the people said")
    s.add_argument("--filters", help="search filters as JSON, e.g. '{\"segment\": {\"contains\": \"parent\"}}'")
    s.add_argument("--limit", type=int, default=20, help="search: most hits (default 20)")
    s.add_argument("--graph", help="graph walk JSON or @file: {pattern, start, relation, depth, verdict, objection, target}")

    s = sub.add_parser("library", help="experiment library: index every run, real A/B test and ledger row; search it "
                                       "by keyword; win rates with n and 95%% intervals (offline)")
    s.add_argument("action", choices=["index", "search", "stats"])
    s.add_argument("--runs", help="runs folder (default mirofish_runs)")
    s.add_argument("--q", help="search: words to find in names, briefs, questions, messages, variants and audiences")
    s.add_argument("--limit", type=int, default=20, help="search: most matches to return (default 20)")
    s.add_argument("--ledger", help="stats: forecast ledger for the simulated-vs-real check (default <runs>/forecast_ledger.jsonl)")

    s = sub.add_parser("norms", help="category norms: simulated scores (CTR, would buy, intent, landing conversion) "
                                     "by category, platform and market from saved runs, real norms kept apart; show "
                                     "places a run as percentiles (offline)")
    s.add_argument("action", choices=["build", "show"])
    s.add_argument("--run-dir", help="show: the run to place (build: its parent is the runs folder)")
    s.add_argument("--runs", help="runs folder (default: the parent of --run-dir, else mirofish_runs)")
    s.add_argument("--category", help="show: compare with this category instead of the run's own")
    s.add_argument("--platform", help="show: only this platform's scores")
    s.add_argument("--market", help="show: compare with this market instead of the run's own")
    s.add_argument("--real", action="append", help="extra real results: an ads-import JSON, normalized actuals or "
                                                   "abtest.json (repeatable)")

    s = sub.add_parser("geo", help="geo-holdout test from real market history: plan (test and control markets, power, "
                                   "minimum detectable lift, weeks) or analyze (synthetic control lift with a placebo "
                                   "interval) (offline)")
    s.add_argument("action", choices=["plan", "analyze"])
    s.add_argument("--history", required=True, help="CSV / JSON of a KPI per market per week (date, market, kpi) or a "
                                                    "wide CSV (date + one column per market); daily rows are summed into weeks")
    s.add_argument("--kpi", help="KPI column (default sales, revenue, conversions ... or the first numeric column)")
    s.add_argument("--date-col", default="date")
    s.add_argument("--market-col", default="market")
    s.add_argument("--treat", type=int, default=3, help="plan: number of test markets to pick (default 3)")
    s.add_argument("--treated", help="plan: fix the test markets; analyze: the markets that were treated (A,B)")
    s.add_argument("--weeks", type=int, default=4, help="plan: test length in weeks (default 4)")
    s.add_argument("--lift", type=float, help="plan: planning lift, relative (0.05 = 5%%)")
    s.add_argument("--run-dir", help="plan: take the planning lift from this run's simulated lift, halved and labelled "
                                     "simulated")
    s.add_argument("--sims", type=int, default=500, help="plan: placebo draws for power (default 500)")
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--controls", type=int, default=10, help="most-correlated control markets the weights use (default 10)")
    s.add_argument("--start", help="analyze: first day of the test, e.g. 2026-11-01")
    s.add_argument("--end", help="analyze: last day of the test (default: the end of the history)")
    s.add_argument("--out", help="JSON path (default geo_plan.json / geo_analysis.json next to the history, or in --run-dir); "
                                 "Markdown next to it")

    s = sub.add_parser("bass", help="Bass diffusion launch curve from the simulated adoption over the social rounds "
                                    "(simulated), with a bootstrap band, locked into the forecast ledger when "
                                    "--market-size or --lock is given (offline)")
    s.add_argument("--run-dir", required=True)
    s.add_argument("--market-size", type=float, help="people in the real market; scales the simulated adoption share")
    s.add_argument("--periods", type=int, default=52, help="periods to project (one round = one period; default 52)")
    s.add_argument("--series", help="new adopters per round instead of reading the run, e.g. 2,5,9,6,3")
    s.add_argument("--bootstrap", type=int, default=200, help="bootstrap refits for the intervals (default 200)")
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--lock", action="store_true", help="lock even without --market-size (the lock stays in simulated "
                                                        "people and cannot be scored against real sales)")
    s.add_argument("--no-lock", action="store_true", help="do not lock the curve (default when --market-size is not set)")
    s.add_argument("--ledger", help="forecast ledger (default <runs>/forecast_ledger.jsonl)")
    s.add_argument("--note", help="lock: a note stored with the locked curve")
    s.add_argument("--due", help="lock: when real sales are expected (e.g. 2027-03-01)")
    s.add_argument("--score", help="@real.json {cumulative: [...]} or {per_period: [...]}: score the locked curve")
    s.add_argument("--source", help="score: where the real numbers come from")
    s.add_argument("--out", help="bass JSON path (default <run-dir>/bass.json; Markdown next to it)")

    s = sub.add_parser("triage", help="rank a run's simulated variants (split or feed test), drop the clear losers, pick the "
                                      "top k plus the control for a real test and size it (offline)")
    s.add_argument("--run-dir", required=True, help="the run with the split test, feed test or experiment_result.json")
    s.add_argument("--top", type=int, default=2, help="how many variants besides the control to test for real (default 2)")
    s.add_argument("--baseline", type=float, help="the control's real rate, e.g. 0.03 (default: its simulated rate)")
    s.add_argument("--daily", type=float, help="visitors or impressions per day across the whole real test")
    s.add_argument("--control", help="variant id of the current control (default: the first variant listed)")
    s.add_argument("--source", choices=["auto", "split", "feed", "experiment"], default="auto")
    s.add_argument("--out", help="triage JSON path (default <run-dir>/triage.json; Markdown next to it)")

    s = sub.add_parser("advise", help="advice from saved files: what worked, what did not, the best next step, other "
                                      "ideas with their cost, what to check with real people and how far to trust it "
                                      "(offline, no model call; --explain adds one)")
    s.add_argument("--run-dir", help="one run (default: the newest run, or every run with --scope workspace)")
    s.add_argument("--runs", help="the runs folder (default mirofish_runs)")
    s.add_argument("--scope", choices=["auto", "run", "workspace"], default="auto",
                   help="run: one run; workspace: what keeps winning or losing across every run")
    s.add_argument("--explain", action="store_true", help="also explain it in plain words (one model call, via the backend)")
    s.add_argument("--approve-spend", action="store_true", help="allow the one model call --explain makes")

    s = sub.add_parser("questionnaire", help="your own questions (scale, nps, choice, multi, open) answered by the "
                                             "saved personas, with option order shuffled per person")
    s.add_argument("--simulation", required=True)
    s.add_argument("--questions", required=True, help="@questions.json ({questions: [{id, text, type, options, low, "
                                                     "high}]}) or @questions.md (one per line; end with [1-5], "
                                                     "{A | B | C}, {A | B}+ or [nps])")
    s.add_argument("--people", type=int, default=0, help="how many people (default: everyone)")
    s.add_argument("--segment", help="only this segment")
    s.add_argument("--agents", type=int, nargs="+", help="explicit agent ids instead")
    s.add_argument("--seed", type=int, default=7, help="seed for the option order")
    s.add_argument("--run-dir", help="where questionnaire.json/.csv/.md land (default mirofish_runs/<simulation>)")

    s = sub.add_parser("bench", help="MarketMirror-Bench: score simulated answers against open human data (Upworthy "
                                     "headline tests, Twin-2K-500, MIND news clicks) next to simpler comparators; dry run unless --approve-spend")
    s.add_argument("--suite", required=True, choices=["upworthy", "twin2k", "mind"])
    s.add_argument("--data", help="upworthy: the packages CSV from https://osf.io/jd64p/; mind: directory with news.tsv and behaviors.tsv")
    s.add_argument("--run-dir", help="upworthy persona_panel: a prepared run whose people vote")
    s.add_argument("--panel-size", type=int, default=10)
    s.add_argument("--methods", nargs="+", help="upworthy: generic_reader persona_panel persona_panel_feel "
                                                "persona_panel_mood; twin2k: no_persona demographics_only twin twin_affect")
    s.add_argument("--n", type=int, default=50, help="tests (upworthy) or people (twin2k) in the fixed sample")
    s.add_argument("--items", type=int, default=20, help="twin2k: questions per person")
    s.add_argument("--blocks", default="pricing", choices=["pricing", "all"], help="twin2k: which questions")
    s.add_argument("--fetch", action="store_true", help="twin2k: download rows from Hugging Face into --cache")
    s.add_argument("--pool", type=int, default=200, help="twin2k: rows to download and sample from")
    s.add_argument("--cache", help="twin2k cache folder (default benchmarks/bench/cache, gitignored)")
    s.add_argument("--out", help="results folder (default benchmarks/bench/results)")
    s.add_argument("--approve-spend", action="store_true", help="call the configured model; without it only an estimate")

    s = sub.add_parser("brain-response", help="predicted brain response of an average viewer to each ad (Meta TRIBE v2 "
                                              "research model, noncommercial) from your own sidecar (MM_BRAIN_RESPONSE_URL)")
    s.add_argument("--run-dir", required=True, help="run folder; writes brain_response.json there")
    s.add_argument("--creatives", help="@creatives.json with local video / audio paths (default: the run's feed test)")
    s.add_argument("--no-export", action="store_true", help="do not re-render dashboard.html")

    s = sub.add_parser("attention-map", help="predicted attention heatmap per ad image from your own saliency sidecar "
                                             "(UNISAL or TranSalNet, off unless MM_SALIENCY_URL is set) and the share of "
                                             "attention on the logo, product and CTA boxes; predicts gaze, not buying")
    s.add_argument("--creatives", required=True, help="@creatives.json: [{id, image (path), aoi?: {logo: [x, y, w, h], ...}}]")
    s.add_argument("--check", help="an earlier creative_check.json whose vision boxes to use when a creative has no aoi")
    s.add_argument("--out", help="attention_map.json path (default ./attention_map.json; heatmaps next to it)")

    s = sub.add_parser("creative-check", help="pre-flight look at real ad images / videos: what they show, words on "
                                              "them, brand and CTA visibility, platform checks, measured aspect ratio")
    s.add_argument("--creatives", required=True, help="@creatives.json (each with image, video or frames, plus platform)")
    s.add_argument("--out", help="creative_check.json path (default ./creative_check.json)")

    s = sub.add_parser("intake", help="turn your customer material (call transcripts, reviews, NPS/survey verbatims, CRM notes) "
                                      "into grounded personas (personas.json real_profiles); contact details are removed first")
    s.add_argument("--files", nargs="+", help="CSV/TSV/JSON/JSONL exports and txt/md/vtt/srt transcripts (one person per transcript)")
    s.add_argument("--rows", help="@file.json or inline JSON list of rows (e.g. fetched by an agent from a CRM)")
    s.add_argument("--out", help="persona spec to write (default ./personas.json; records are added to it when it exists)")
    s.add_argument("--base", help="persona spec to start from (segments, communities); --out is written")
    s.add_argument("--engine", default="llm", choices=["llm", "supplied"],
                   help="llm = the chat model writes structured records from the words (backend); "
                        "supplied = columns + the person's own sentences, no model (offline)")
    s.add_argument("--context", help="product context for the model, text or @file")
    s.add_argument("--id-field", help="column that identifies a customer (default: customer_id, author, email, name ...)")
    s.add_argument("--segment-field", help="column to use as the audience segment (e.g. plan)")
    s.add_argument("--text-field", help="column with the customer's words (default: text, review, transcript, notes ...)")
    s.add_argument("--segment", help="segment label for rows without one")
    s.add_argument("--max-people", type=int, default=200)
    s.add_argument("--replace", action="store_true", help="replace earlier intake records in the spec instead of adding")
    s.add_argument("--twins", action="store_true", help="twin mode: one simulated twin per real respondent row, grounded "
                                                        "only in that row's other answers; scores them on held-out questions "
                                                        "(writes twins.json, twins.md, twins_split.json)")
    s.add_argument("--holdout-questions", nargs="+", help="twins: questions to hold out, e.g. Q3,Q7 (column names or their "
                                                          "leading label)")
    s.add_argument("--holdout", type=float, help="twins: share of the scorable questions to hold out at random, e.g. 0.3")
    s.add_argument("--seed", type=int, default=7, help="twins: seed for the random hold-out and the bootstrap")
    s.add_argument("--simulation", help="twins: a prepared simulation whose plain personas answer the same questions, "
                                        "for comparison")
    s.add_argument("--plain-people", type=int, default=30, help="twins: how many plain personas to ask (with --simulation)")

    s = sub.add_parser("analytics-audience", help="build the simulated audience from your Google Analytics 4 or PostHog data: "
                                                  "segments sized by share of users (country or channel) and age/gender "
                                                  "shares for weighting, merged into personas.json (offline, no model)")
    s.add_argument("--files", nargs="+", help="GA4 exports (UI CSV, Data API runReport JSON) or PostHog exports (HogQL "
                                              "results JSON, persons/events CSV or JSON)")
    s.add_argument("--rows", help="@file.json or inline JSON: rows an agent pulled through a GA4 or PostHog MCP server "
                                  "(a list of rows, a GA4 runReport response or a PostHog {columns, results})")
    s.add_argument("--out", help="persona spec to write (default ./personas.json; merged when it exists)")
    s.add_argument("--base", help="persona spec to start from (your own segments, communities); --out is written")
    s.add_argument("--map", nargs="*", help="field=column pairs for renamed columns, e.g. country=Market age='Age group' "
                                            "(fields: country city age gender device channel returning language interest "
                                            "users sessions count conversions revenue)")
    s.add_argument("--people", type=int, default=24, help="simulated people to split over the segments (default 24)")
    s.add_argument("--segment-by", default="country", choices=["country", "channel"])
    s.add_argument("--min-share", type=float, default=0.05, help="leave out groups below this share of users (default 0.05)")
    s.add_argument("--max-segments", type=int, default=6)
    s.add_argument("--role", help="who they are, e.g. 'shoppers' or 'founders' (default: visitors)")
    s.add_argument("--period", help="the date range the data covers, if the export does not say")
    s.add_argument("--population-only", action="store_true", help="only add the age/gender shares for weighting; keep your segments")
    s.add_argument("--replace", action="store_true", help="overwrite population shares the spec already gives for a country")

    s = sub.add_parser("context", help="push live context (news, what people say today, a competitor move) into a running simulation's persona cards")
    s.add_argument("--simulation", required=True)
    s.add_argument("--text", help="the update, or @file")
    s.add_argument("--round", type=int, help="from which round (default: the next one)")
    s.add_argument("--source", help="where it comes from, e.g. 'r/fitness today'")
    s.add_argument("--list", action="store_true", help="list the updates on file")

    s = sub.add_parser("research", help="what real people say: Hacker News, App Store reviews, Reddit (when reachable), pages -> research.md + voices.json")
    s.add_argument("--query", required=True, help="product, category or competitor, e.g. 'home workout app'")
    s.add_argument("--sources", default="hn,appstore,reddit", help="comma list: hn, appstore, reddit")
    s.add_argument("--country", default="us", help="App Store storefront, e.g. in, ph, ke")
    s.add_argument("--subreddit", nargs="*", help="subreddits to search (default: all)")
    s.add_argument("--url", nargs="*", help="pages to read (landing page, review page, thread)")
    s.add_argument("--limit", type=int, default=30)
    s.add_argument("--out", help="folder (default scenarios/<query>/research)")

    s = sub.add_parser("predict", help="predictions with intervals (scaled by real results seen so far) and a 90-day adoption forecast for a run")
    s.add_argument("--run-dir", required=True)
    s.add_argument("--brand")
    s.add_argument("--target", nargs="*", help="targets to score, e.g. ctr=2 cpl=10 would_convert=15")
    s.add_argument("--spend", type=float, help="monthly spend for the forecast (default: the benchmark budget)")
    s.add_argument("--days", type=int, default=90)

    s = sub.add_parser("study", help="same people, several scenarios x seeds -> one defended conclusion (study_summary.json, study_report.md, study.html)")
    s.add_argument("--spec", required=True, help="study.json: {name, base: market_test.json, simulation_id, scenarios:[{name, overrides}], seeds:[..], steps:[..]}")
    s.add_argument("--out", help="study folder (default mirofish_runs/<name>)")
    s.add_argument("--no-report", action="store_true", help="skip the one-call study report")

    s = sub.add_parser("test", help="test anything from one spec: ad, message, price, offer, positioning, naming, landing, launch, pitch, email, "
                                    "creator_post, channel_mix, maxdiff, conjoint, gabor_granger, and page tests on screenshots: "
                                    "five_second, first_click, preference")
    s.add_argument("--simulation", required=True)
    s.add_argument("--spec", required=True, help="@experiment.json: {type, name, variants[], audience{segments,countries}, metric, budget, rounds, ...}")
    s.add_argument("--brand", help="brand name (poster of launch posts, product in pitches)")
    s.add_argument("--run-dir", help="where results go (default mirofish_runs/<simulation>_<name>)")
    s.add_argument("--parallel", type=int, default=DEFAULT_PARALLEL)
    s.add_argument("--batch", type=int, default=40)
    s.add_argument("--limit", type=int, help="only the first N people")
    s.add_argument("--no-export", action="store_true")

    s = sub.add_parser("emailtest", help="email campaign test: subject lines, senders, send times, sequences in simulated inboxes")
    s.add_argument("--simulation", required=True)
    s.add_argument("--emails", required=True, help="@emails.json: {emails:[{id, from_name, subject, preheader, body, cta, send_time, sequence:[...]}], list_size, benchmarks}")
    s.add_argument("--seed", type=int, default=5)
    s.add_argument("--parallel", type=int, default=DEFAULT_PARALLEL)
    s.add_argument("--list-size", type=int, help="real list size for the projection (opens, clicks, leads)")
    s.add_argument("--limit", type=int, help="only the first N people (quick check)")
    s.add_argument("--run-dir", help="run folder (default mirofish_runs/<simulation>)")
    s.add_argument("--no-export", action="store_true")
    s.add_argument("--title")

    s = sub.add_parser("calibrate", help="compare the run's survey with real answers (CSV): trust / correct / walk-away, a corrected "
                                         "rate, and whether the simulated answers are as varied as the real ones")
    s.add_argument("--run-dir", required=True)
    s.add_argument("--real", required=True, help="CSV with columns segment,country,gender,age,y (yes/maybe/no or 0-1)")
    s.add_argument("--map", nargs="*", help="column mapping, e.g. segment=Audience y=Converted")
    s.add_argument("--field", default="would_convert", help="survey field to compare (default %(default)s)")
    s.add_argument("--by", default="segment", help="subgroup key for the per-group verdicts (segment|country)")
    s.add_argument("--halfwidth", type=float, default=0.05,
                   help="target interval half-width for the sample planner (0.05 = +-5 points)")
    s.add_argument("--split", help="real_split.json from real-split (default: one next to --real, if any): people on its "
                                   "persona-building side are left out of the check")
    s.add_argument("--budget", type=int, help="how many more real answers you can collect; the plan says which audiences "
                                              "they should come from (default: what the +-halfwidth target needs)")

    s = sub.add_parser("calibrate-regression", help="PPI++ regression coefficients from real answers plus the simulated "
                                                    "panel: logistic coefficients by audience, or conjoint part-worths "
                                                    "and price sensitivity, with valid intervals (offline)")
    s.add_argument("--run-dir", required=True)
    s.add_argument("--real", required=True, help="logistic: CSV like calibrate's (segment,country,gender,age,y); conjoint: "
                                                 "{respondent, task, choice} (task 1-based into the run's design, choice 0 "
                                                 "= none) or one row per option shown with the attribute columns and chosen")
    s.add_argument("--model", choices=["logistic", "conjoint"], default="logistic")
    s.add_argument("--by", nargs="*", help="logistic: audience columns to regress on (default segment)")
    s.add_argument("--field", default="would_convert", help="logistic: survey field (default %(default)s)")
    s.add_argument("--map", nargs="*", help="logistic: column mapping, e.g. segment=Audience y=Converted")
    s.add_argument("--split", help="logistic: real_split.json (default: one next to --real, if any)")
    s.add_argument("--choice", help="conjoint: choice_conjoint.json (default <run-dir>/choice_conjoint.json)")
    s.add_argument("--price-attribute", help="conjoint: the price attribute (default: the one in the spec)")
    s.add_argument("--out", help="JSON path (default calibration_logistic.json / calibration_conjoint.json in the run); "
                                 "Markdown next to it")

    s = sub.add_parser("real-split", help="split a fixed set of real answers between building personas (intake) and the "
                                          "held-out check (calibrate), with the interval width at each split (offline)")
    s.add_argument("--real", required=True, help="CSV of real answers or customer records")
    s.add_argument("--share", default="auto", help="share of people for persona building: auto (planner) or 0-0.9")
    s.add_argument("--id-field", help="column that identifies a person (default: respondent_id, customer_id, id, email ...)")
    s.add_argument("--segment-field", help="column to stratify by, so both sides cover every audience")
    s.add_argument("--run-dir", help="a run with calibration.json: its panel correlation sharpens the plan")
    s.add_argument("--halfwidth", type=float, default=0.05, help="target half-width of the check (0.05 = +-5 points)")
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--out-dir", help="where to write the two CSVs and real_split.json/.md (default: next to --real)")

    s = sub.add_parser("spend-cap", help="show the server's run spend cap, or lift it (--clear) after a capped run was stopped")
    s.add_argument("--clear", action="store_true", help="lift whatever cap is armed")

    s = sub.add_parser("understand", help="read your documents / landing page / ads export into one product profile")
    s.add_argument("--project", help="an existing project id (uses its uploaded documents)")
    s.add_argument("--docs", nargs="*", help="local .md/.txt files (no project needed)")
    s.add_argument("--url", help="landing page or app-store page")
    s.add_argument("--ads", help="Meta/Google Ads export (CSV/JSON) to fold in")
    s.add_argument("--name", help="brand name hint")
    s.add_argument("--refresh", action="store_true", help="rebuild even if the project already has a profile")
    s.add_argument("--out", help="where to write product_profile.json")

    s = sub.add_parser("quickstart", help="answer a few questions, get a ready scenario folder and the simulated people")
    s.add_argument("--answers", help="@answers.json (for agents; otherwise asks on the terminal)")
    s.add_argument("--from-docs", nargs="*", help="documents to read first; the answers are prefilled from them")
    s.add_argument("--url", help="landing page to read first")
    s.add_argument("--out", help="scenario folder (default: scenarios/<brand>)")
    s.add_argument("--no-run", action="store_true", help="only write the files")

    s = sub.add_parser("live", help="serve a self-refreshing dashboard on localhost while a run progresses")
    s.add_argument("--run-dir", help="run dir to watch (default: the newest run under --runs-root)")
    s.add_argument("--runs-root", default="mirofish_runs", help="where runs live (default %(default)s)")
    s.add_argument("--project", help="watch this project instead of the run dir's manifest")
    s.add_argument("--simulation", help="watch this simulation instead of the run dir's manifest")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=int(os.environ.get("MIROFISH_LIVE_PORT", "5050")))
    s.add_argument("--interval", type=float, default=10, help="seconds between refreshes (default %(default)s)")
    s.add_argument("--offline", action="store_true", help="only re-render the saved JSON; never call the backend")
    s.add_argument("--title")

    def gtm_args(s, sim_required=True):
        s.add_argument("--simulation", required=sim_required)
        s.add_argument("--run-dir", help="run folder (default mirofish_runs/<simulation>)")
        s.add_argument("--offer", help="offer text or @offer.json ({name, headline, text, price, cta}); default: the product profile")
        s.add_argument("--cohort", type=int, help="how many simulated people to ask")
        s.add_argument("--parallel", type=int, default=DEFAULT_PARALLEL)
        s.add_argument("--seed", type=int)
        s.add_argument("--no-export", action="store_true")
        s.add_argument("--title")
        s.add_argument("--wait-s", type=int, default=7200)

    s = sub.add_parser("compare", help="the same market test run by different providers, side by side (comparison.html)")
    s.add_argument("--run", action="append", required=True, metavar="LABEL=RUN_DIR", help="a run folder and its label, e.g. Claude=mirofish_runs/x (repeat)")
    s.add_argument("--out", required=True, help="folder for comparison.json and comparison.html")
    s.add_argument("--title", default="Provider comparison")

    s = sub.add_parser("jev", help="check the optional Jev decision model (TypeSafe): key, route and model; --ping calls it once")
    s.add_argument("action", nargs="?", choices=["check"], default="check")
    s.add_argument("--check", action="store_true", help="same as the default action")
    s.add_argument("--ping", action="store_true", help="send one tiny request to confirm the key works (billed)")

    s = sub.add_parser("setup", help="open the provider settings page in your browser (choose a login or an API key, start gateways)")
    s.add_argument("--no-open", action="store_true", help="only print the link")

    s = sub.add_parser("gtm", help="marketing and sales tests answered by the simulated people: committee, creative, battlecard, "
                                    "journey, pricing, competitors, teardown, roleplay, whatif, personalize, thoughts, geo, voc, cascade")
    s.add_argument("tests", nargs="+", help="one or more of: committee creative battlecard journey pricing competitors teardown roleplay whatif personalize thoughts geo voc cascade")
    gtm_args(s)
    s.add_argument("--creative", help="ad text or @creative.json for creative/personalize (default: the offer)")
    s.add_argument("--generations", type=int, help="creative: rewrite rounds (1-5)")
    s.add_argument("--competitors", nargs="*", help="competitor names, or @competitors.json [{name, description}]")
    s.add_argument("--move", action="append", dest="moves", help="competitors: a competitor move to test, e.g. 'X cuts its price by 30%%' (repeatable)")
    s.add_argument("--tiers", help="pricing: @tiers.json [{name, price, billing, includes, terms}] (default: proposed from the offer)")
    s.add_argument("--currency")
    s.add_argument("--touches", help="journey: @touches.json [{name, channel, day, text}] (default: written from the offer)")
    s.add_argument("--spend", type=float, help="journey: ad spend, to turn the sign-up rate into cost per sign-up")
    s.add_argument("--audience", type=int, help="journey: people the spend reaches")
    s.add_argument("--price", type=float, help="journey: monthly price for the revenue projection")
    s.add_argument("--mode", choices=["auto", "b2b", "household"], default="auto", help="committee: kind of purchase")
    s.add_argument("--url", help="teardown / voc: public page URL")
    s.add_argument("--page", help="teardown: page text or @page.txt instead of a URL")
    s.add_argument("--reviews", help="voc: @reviews.json list of customer quotes, or @reviews.txt with one per line")
    s.add_argument("--classifier", choices=["model", "jev"], help="voc: label real and simulated text with the model prompt (default) or the Jev decision model")
    s.add_argument("--need", help="geo: the need people have, without the product's name (default: the product profile)")
    s.add_argument("--message", action="append", dest="messages", help="roleplay: rep message (repeat for follow-ups)")
    s.add_argument("--attributes", help="whatif: @attributes.json {name: [levels]} (default: proposed from the offer)")
    s.add_argument("--rounds", type=int, help="whatif: choices per person (2-6)")
    s.add_argument("--segments", type=int, help="personalize: how many audiences")
    s.add_argument("--stimulus", help="thoughts: what people see (text or @json); default: the offer")

    s = sub.add_parser("thoughts", help="what the simulated people thought, said and posted in the run; with --stimulus, ask them now")
    gtm_args(s)
    s.add_argument("--stimulus", help="text or @stimulus.json; omit to collect what the run already produced")
    s.add_argument("--limit", type=int, dest="cohort", help=argparse.SUPPRESS)
    for name, test in (("gtm-suite", "all"), ("competitor-analysis", "competitors"), ("teardown", "teardown"),
                       ("roleplay", "roleplay"), ("personalize", "personalize"), ("geo-audit", "geo"),
                       ("voc-grounding", "voc"), ("dark-social", "cascade")):
        s = sub.add_parser(name, help=f"same as `gtm {test if test != 'all' else 'committee creative battlecard journey pricing competitors'}`")
        gtm_args(s)
        s.add_argument("--competitors", nargs="*")
        s.add_argument("--move", action="append", dest="moves")
        s.add_argument("--url")
        s.add_argument("--reviews")
        s.add_argument("--classifier", choices=["model", "jev"])
        s.add_argument("--need")
        s.add_argument("--message", action="append", dest="messages")
        s.set_defaults(gtm_alias=test)

    s = sub.add_parser("search", help="BM25 + buyer-concern synonym search across a run's people, survey answers, thoughts, posts, tests and research quotes")
    s.add_argument("--run-dir", help="run folder to search offline (e.g. mirofish_runs/fitloop)")
    s.add_argument("--simulation", help="simulation id (when searching or asking via the backend)")
    s.add_argument("--query", "-q", default="", help="search query in plain language")
    s.add_argument("--type", dest="doc_type", help="filter by source type (persona, survey, thought, feed, pitch, post, test, research)")
    s.add_argument("--concept", help="filter by topic (price, trust, authority, habit, competitor, unclear, relevance)")
    s.add_argument("--top-k", type=int, default=12, help="how many records to return (1-100)")
    s.add_argument("--ask", action="store_true", help="ask the backend to write a cited answer over the top matches")
    return p


def cmd_compare(c: Optional[Client], a) -> Any:
    import compare
    runs = []
    for item in a.run:
        label, sep, path = item.partition("=")
        if not sep or not os.path.isdir(path):
            raise CLIError(f"--run must be LABEL=RUN_DIR with an existing folder: {item}")
        runs.append((label.strip(), path.strip()))
    if len(runs) < 2:
        raise CLIError("compare needs at least two runs")
    return compare.write(runs, a.out, a.title)


def cmd_setup(c: Client, a) -> Any:
    """Open the settings page with this backend's setup token (kept after # so it never reaches server logs)."""
    c.get("/health", retries=1, timeout=10)
    tok_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs", "setup.token")
    try:
        with open(tok_file, encoding="utf-8") as f:
            tok = f.read().strip()
    except OSError:
        raise CLIError("no setup token yet: start the backend with ./mm start, then run this again")
    url = f"{c.base}/setup#t={tok}"
    if not a.no_open:
        import webbrowser
        webbrowser.open(url)
    log("setup: the settings page is open in your browser (the link works on this computer only)")
    return {"url": url}


GTM_TESTS = ("committee", "creative", "battlecard", "journey", "pricing", "competitors", "teardown", "roleplay",
             "whatif", "personalize", "thoughts", "geo", "voc", "cascade")
GTM_FILES = {"committee": "buying_committee.json", "creative": "creative_optimizer.json", "battlecard": "sales_battlecard.json",
             "journey": "journey_sim.json", "pricing": "pricing_conjoint.json", "competitors": "competitor_intel.json",
             "teardown": "landing_teardown.json", "roleplay": "sales_roleplay.json", "whatif": "causal_whatif.json",
             "personalize": "segment_personalization.json", "thoughts": "thought_stream.json",
             "geo": "geo_visibility.json", "voc": "voc_grounding.json", "cascade": "dark_social.json"}


def _json_or_text(v: Optional[str]) -> Any:
    if v is None:
        return None
    if v.startswith("@"):
        txt = read_text_arg(v)
        try:
            return json.loads(txt)
        except ValueError:
            return txt
    try:
        return json.loads(v) if v.strip()[:1] in "[{" else v
    except ValueError:
        return v


def _gtm_body(a, out_dir: str) -> Dict[str, Any]:
    body: Dict[str, Any] = {"simulation_id": a.simulation, "parallel": a.parallel}
    for key in ("cohort", "seed", "generations", "spend", "audience", "price", "currency", "rounds", "segments", "url", "need",
                "classifier"):
        if getattr(a, key, None) is not None:
            body[key] = getattr(a, key)
    for key in ("offer", "creative", "tiers", "touches", "attributes", "stimulus", "page", "reviews"):
        v = _json_or_text(getattr(a, key, None))
        if v is not None:
            body[key] = v
    if getattr(a, "mode", None):
        body["mode"] = a.mode
    comps = getattr(a, "competitors", None)
    if comps:
        body["competitors"] = _json_or_text(comps[0]) if len(comps) == 1 and comps[0].startswith("@") else comps
    if getattr(a, "moves", None):
        body["moves"] = a.moves
    if getattr(a, "messages", None):
        body["messages"] = a.messages
    try:
        with open(os.path.join(out_dir, "survey.json"), encoding="utf-8") as f:
            sv = json.load(f)
        body["survey"] = {"responses": [{"agent_id": r.get("agent_id"), "answer": {k: (r.get("answer") or {}).get(k)
                          for k in ("main_objection", "objection_type", "would_convert")}}
                          for r in sv.get("responses") or [] if r.get("answer")]}
    except (OSError, ValueError):
        pass
    try:  # research quotes (from `research`, copied into the run folder) for voc
        with open(os.path.join(out_dir, "research.json"), encoding="utf-8") as f:
            quotes = json.load(f).get("quotes")
        if isinstance(quotes, list) and quotes:
            body["research"] = {"quotes": [{k: q.get(k) for k in ("text", "source", "url", "kind")}
                                           for q in quotes[:300] if isinstance(q, dict) and q.get("text")]}
    except (OSError, ValueError, AttributeError):
        pass
    return body


def cmd_gtm(c: Client, a) -> Any:
    """Run marketing and sales tests on the backend (each asks the simulated people) and save them in the run folder."""
    alias = getattr(a, "gtm_alias", None)
    tests = (["committee", "creative", "battlecard", "journey", "pricing", "competitors"] if alias == "all"
             else [alias] if alias else list(getattr(a, "tests", None) or []))
    if a.cmd == "thoughts":
        tests = ["thoughts"] if a.stimulus else []
    bad = [t for t in tests if t not in GTM_TESTS]
    if bad:
        raise CLIError(f"unknown test(s): {', '.join(bad)}; choose from {', '.join(GTM_TESTS)}")
    out_dir = _run_dir_for(a)
    os.makedirs(out_dir, exist_ok=True)
    body = _gtm_body(a, out_dir)
    if "thoughts" in tests and "stimulus" not in body and "offer" in body:
        body["stimulus"] = body["offer"]
    results: Dict[str, Any] = {}
    for t in tests:
        started = c.data("POST", f"/api/simulation/gtm/{t}", json=body, timeout=120)
        log(f"gtm: {t} started (task {started.get('task_id')})")
        market_cli.wait_task(c, started["task_id"], f"gtm {t}", log, timeout=a.wait_s)
        res = c.data("GET", f"/api/simulation/{a.simulation}/gtm/{t}")
        with open(os.path.join(out_dir, GTM_FILES[t]), "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        results[t] = {"file": os.path.join(out_dir, GTM_FILES[t]), "asked": res.get("asked"), "answered": res.get("answered"),
                      "failed": res.get("failed")}
    if a.cmd == "thoughts" and not tests:
        res = c.data("GET", f"/api/simulation/{a.simulation}/thought-stream")
        with open(os.path.join(out_dir, "thought_harvest.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        results["harvest"] = {"file": os.path.join(out_dir, "thought_harvest.json"), "total": res.get("total")}
    if not a.no_export:
        results["export"] = do_export(out_dir, os.path.join(out_dir, "dashboard.html"), a.title)
    return results


def cmd_search(c: Optional[Client], a) -> Any:
    """Search a run folder offline with BM25 + buyer-concern synonyms, or query the backend when --simulation is passed."""
    try:
        import run_search  # type: ignore
    except ImportError:
        from . import run_search  # type: ignore
    if not 1 <= a.top_k <= 100:
        raise CLIError("--top-k must be between 1 and 100")
    if a.simulation and c is not None and (a.ask or not a.run_dir):
        bundle = exporter.load_run_dir(a.run_dir) if a.run_dir and os.path.isdir(a.run_dir) else None
        return c.data("POST", "/api/simulation/search", json={
            "simulation_id": a.simulation, "query": a.query, "type": a.doc_type, "concept": a.concept,
            "top_k": a.top_k, "ask": bool(a.ask), "bundle": bundle,
        })
    run_dir = a.run_dir or (os.path.join("mirofish_runs", a.simulation) if a.simulation else "")
    if not run_dir or not os.path.isdir(run_dir):
        raise CLIError("pass --run-dir <folder> (or --simulation <id>)")
    bundle = exporter.load_run_dir(run_dir)
    docs = run_search.build_docs(bundle)
    res = run_search.search(a.query, docs, top_k=a.top_k, doc_type=a.doc_type, concept=a.concept)
    return {"run_dir": os.path.abspath(run_dir), "indexed_records": len(docs), **res}


def _load_jev():
    """backend/app/services/jev.py by path (stdlib + requests only), so the check works without the backend's packages."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "services", "jev.py")
    spec = importlib.util.spec_from_file_location("mm_jev", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def _load_jev_labels():
    """backend/app/services/jev_labels.py by path, like _load_jev: the services directory stands in as a throwaway
    package so the module's `from . import jev` resolves to the sibling file, without importing the backend's
    packages (app/__init__ pulls in the web framework)."""
    import importlib.util
    import types
    services = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "services")
    if "mm_services" not in sys.modules:
        pkg = types.ModuleType("mm_services")
        pkg.__path__ = [services]  # type: ignore[attr-defined]
        sys.modules["mm_services"] = pkg
    spec = importlib.util.spec_from_file_location("mm_services.jev_labels", os.path.join(services, "jev_labels.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["mm_services.jev_labels"] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def cmd_jev(c: Optional[Client], a) -> Any:
    """Whether a Jev key is configured and which route and model would be used. Calls the API only with --ping."""
    jv = _load_jev()
    cfg = jv.settings()
    out: Dict[str, Any] = {
        "configured": cfg["configured"], "route": cfg["route"], "endpoint": cfg["endpoint"], "model": cfg["model"],
        "key": f"{cfg['key_env']} is set" if cfg["configured"] else cfg["reason"],
        "ssr_engine": cfg["ssr_engine"], "parallel": cfg["parallel"],
        "jev_labels_mode": _load_jev_labels().mode(),
        "used_for": ["survey rating distributions (SSR_ENGINE=jev or survey --ssr-engine jev)",
                     "real vs simulated concerns (gtm voc --classifier jev)",
                     "survey objection check (survey --objection-check)",
                     "post and reply sentiment in the social feed (jev_labels)",
                     "research voice sentiment (jev_labels)",
                     "landing-page drop causes, grouped into ranked causes (jev_labels)",
                     "battlecard ad comments with no objection type (jev_labels)",
                     "pitch objection check, against the person's own tag (jev_labels)"]}
    if not a.ping:
        return out
    if not cfg["configured"]:
        raise CLIError(f"Jev is not configured: {cfg['reason']}")
    t0 = time.time()
    try:
        res = jv.ask("I would definitely sign up for this.",
                     {"check": jv.noul_question("Does the person say they would sign up?")})
        out["ping"] = {"ok": True, "model": res["model"], "answer": res["answers"]["check"], "usage": res["usage"],
                       "seconds": round(time.time() - t0, 2)}
    except jv.JevError as e:
        out["ping"] = {"ok": False, "error": str(e)}
    return out


COMMANDS = {
    "jev": cmd_jev,
    "health": cmd_health, "run": cmd_run, "upload": cmd_upload, "build-graph": cmd_build_graph,
    "create-sim": cmd_create_sim, "prepare": cmd_prepare, "start": cmd_start, "wait": cmd_wait,
    "stop": cmd_stop, "close-env": cmd_close_env, "status": cmd_status, "report": cmd_report,
    "chat": cmd_chat, "interview": cmd_interview, "profiles": cmd_profiles, "list": cmd_list,
    "export": cmd_export, "live": cmd_live, "survey": cmd_survey, "feedtest": cmd_feedtest,
    "panel": cmd_panel, "ads-import": cmd_ads_import, "creative-metrics": cmd_creative_metrics, "actuals-import": cmd_actuals_import,
    "campaign-plan": cmd_campaign_plan, "holdout-backtest": cmd_holdout_backtest, "website-test": cmd_website_test,
    "backtest": cmd_backtest, "market-test": cmd_market_test, "seed-check": cmd_seed_check,
    "captions": cmd_captions, "pitch": cmd_pitch, "ideas": cmd_ideas, "ad-patterns": cmd_ad_patterns, "choice-test": cmd_choice_test, "ask": cmd_ask, "focus-group": cmd_focus_group, "questionnaire": cmd_questionnaire, "forecast": cmd_forecast, "bench": cmd_bench, "creative-check": cmd_creative_check, "attention-map": cmd_attention_map, "brain-response": cmd_brain_response, "intake": cmd_intake, "analytics-audience": cmd_analytics_audience, "real-split": cmd_real_split, "abtest": cmd_abtest, "experiment-sync": cmd_experiment_sync, "mmm": cmd_mmm, "scorecard": cmd_scorecard, "triage": cmd_triage, "advise": cmd_advise, "library": cmd_library, "index": cmd_index, "query": cmd_query, "norms": cmd_norms, "bass": cmd_bass, "quickstart": cmd_quickstart, "geo": cmd_geo,
    "understand": cmd_understand, "calibrate": cmd_calibrate, "spend-cap": cmd_spend_cap, "emailtest": cmd_emailtest, "test": cmd_test, "study": cmd_study, "predict": cmd_predict, "research": cmd_research, "context": cmd_context, "calibrate-regression": cmd_calibrate_regression,
    "setup": cmd_setup, "compare": cmd_compare, "gtm": cmd_gtm, "thoughts": cmd_gtm, "gtm-suite": cmd_gtm, "competitor-analysis": cmd_gtm,
    "teardown": cmd_gtm, "roleplay": cmd_gtm, "personalize": cmd_gtm,
    "geo-audit": cmd_gtm, "voc-grounding": cmd_gtm, "dark-social": cmd_gtm, "search": cmd_search,
}


def main(argv: Optional[List[str]] = None) -> int:
    global CLI_ENV_FILE
    a = build_parser().parse_args(argv)
    CLI_ENV_FILE = os.path.expanduser(a.env_file) if getattr(a, "env_file", None) else None
    try:
        offline_export = a.cmd == "export" and a.run_dir and not (a.project or a.simulation or a.report)
        offline_live = a.cmd == "live" and a.offline
        offline_search = a.cmd == "search" and bool(a.run_dir) and not a.ask
        offline_panel = a.cmd == "panel" and bool(getattr(a, "action", None))   # human panel export / import
        offline = offline_export or offline_live or offline_search or offline_panel or a.cmd in ("bench", "ads-import", "actuals-import", "holdout-backtest", "research", "compare", "jev", "analytics-audience", "real-split", "seed-check", "forecast", "abtest", "experiment-sync", "mmm", "scorecard", "triage", "advise", "brain-response", "attention-map", "library", "norms", "bass", "geo", "calibrate-regression", "creative-metrics", "index", "query") or \
            (a.cmd == "campaign-plan" and not a.project) or (a.cmd == "quickstart" and a.no_run) or \
            (a.cmd == "ad-patterns" and a.engine == "supplied" and not a.vision) or (a.cmd == "intake" and a.engine == "supplied")
        if a.cmd == "backtest":
            try:
                Client(a.base_url, lang=a.lang or "en").get("/health", retries=1, timeout=10)
            except Exception:  # noqa: BLE001 - backtest works offline; pairs are stored only when the backend is up
                offline = True
        c = None if offline else Client(a.base_url, lang=a.lang or "en")
        if c is not None and getattr(a, "emotions", None):
            c.emotions = a.emotions
        result = COMMANDS[a.cmd](c, a)
    except CLIError as e:
        print(json.dumps({"success": False, "error": str(e)}, ensure_ascii=False), flush=True)
        log(f"error: {e}")
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2 if a.pretty else None, default=str), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
