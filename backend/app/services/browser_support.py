"""Is browser preview ready on this server, and installing it from the app.

Status is cheap: whether the Playwright package can be imported and whether a Chromium build is on disk are file
checks. The one real check, starting Chromium with its sandbox the way `workspace_browser.observe` does, is cached
for ten minutes and refreshed after an install. Nothing here changes the snapshot's network boundary.

The install runs the two documented steps as a job in the durable queue (`app/jobs`), one at a time, with fixed argv
(no shell, nothing from the request), a reduced environment (no model keys), a time limit and cancellation:

    uv sync --locked --extra browser --inexact --no-dev --no-python-downloads     (in backend/)
    uv run --no-sync python -m playwright install chromium        (skipped when Google Chrome is installed)

--locked refuses a uv.lock that no longer matches pyproject.toml instead of re-locking and upgrading the live
server's packages; --inexact keeps packages other extras added; --no-dev leaves the dev group alone. Each step runs in
its own process group, so cancel and timeout also stop the downloads it started.

Who may start it is decided in `api/workspace_browser.py` (`install_permission`): only this computer with the setup
token, only when the server runs from a writable backend/.venv, and never when MM_ALLOW_BROWSER_INSTALL=0 (the default
with MM_ACCOUNTS=on).
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

BACKEND_DIR = Path(__file__).resolve().parents[2]
JOB_KIND = "browser_install"
LANE = "browser_install"
STATUS_TTL_S = 30.0
PROBE_TTL_S = 600.0
PROBE_MIN_GAP_S = 30.0  # an asked-for refresh launches Chromium at most this often
STEP_TIMEOUT_S = 45 * 60          # slow links: Chromium is about 170 MB and uv prints nothing while it downloads
MAX_LINES = 200
PACKAGE_MB = 45
CHROMIUM_MB = 300      # Chrome for Testing (about 190 MB) and the headless shell Playwright downloads with it

SYNC_ARGV = ("sync", "--locked", "--extra", "browser", "--inexact", "--no-dev", "--no-python-downloads")
CHROMIUM_ARGV = ("run", "--no-sync", "python", "-m", "playwright", "install", "chromium")
MANUAL_COMMAND = ("cd backend && uv sync --locked --extra browser --inexact --no-dev && "
                  "uv run --no-sync python -m playwright install chromium")
READ_LIMIT = 8192

REASONS = {
    "ready": "Browser preview is ready.",
    "package": "The browser add-on (Playwright) is not installed on this server.",
    "chromium": "The Chromium browser that previews pages has not been downloaded yet.",
    "sandbox": ("Chromium is installed but could not start with its security sandbox on this server. On Linux this "
                "usually means unprivileged user namespaces are turned off. Ask whoever runs the server."),
    "launch": "Chromium is installed but did not start. Run the install again, or check the server log.",
}

_ENV_NAMES = {"PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT",
              "LOCALAPPDATA", "APPDATA", "USERPROFILE", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
              "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy"}
_ENV_PREFIXES = ("UV_", "PLAYWRIGHT_", "XDG_")
_ENV_DROP = ("UV_ENV_FILE", "UV_PUBLISH_")     # an env file could load .env keys; publishing is never needed
_CREDENTIALS = re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^/\s@]*@", re.I)
_STALE_LOCK = re.compile(r"lockfile .*needs to be updated|--locked was provided|lock file .*out of date", re.I)
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_PERCENT = re.compile(r"(\d{1,3})%")

_lock = threading.Lock()
_probe_lock = threading.Lock()
_install_lock = threading.Lock()
_status_cache: Dict[str, Any] = {"at": 0.0, "value": None}
_probe_cache: Dict[str, Any] = {"at": 0.0, "key": None, "value": None}


# ---------------------------------------------------------------------------------------------- checks

def package_present() -> bool:
    importlib.invalidate_caches()
    try:
        return importlib.util.find_spec("playwright") is not None and \
            importlib.util.find_spec("playwright.sync_api") is not None
    except (ImportError, ValueError):
        return False


def _browsers_dir() -> Optional[Path]:
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if configured == "0":
        spec = importlib.util.find_spec("playwright")
        return Path(spec.origin).parent / "driver" / "package" / ".local-browsers" if spec and spec.origin else None
    if configured:
        return Path(configured).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ms-playwright"
    return Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "ms-playwright"


def chromium_present() -> bool:
    """A Chromium build Playwright downloaded, or a system Google Chrome (observe() uses that channel when found)."""
    if shutil.which("google-chrome"):
        return True
    root = _browsers_dir()
    try:
        return bool(root and root.is_dir() and any(
            p.is_dir() and (p.name.startswith("chromium-") or p.name.startswith("chromium_headless_shell-"))
            for p in root.iterdir()))
    except OSError:
        return False


def sandbox_probe() -> Optional[str]:
    """Start Chromium with the sandbox exactly as observe() does, then close it. None when it worked, else a reason
    key. This is the expensive check; callers cache it."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return "package"
    from .workspace_browser import _deny_proxy
    try:
        with _deny_proxy() as proxy, sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True, chromium_sandbox=True, channel="chrome" if shutil.which("google-chrome") else None,
                proxy=proxy, args=["--disable-background-networking", "--disable-component-update", "--disable-sync"])
            browser.close()
        return None
    except Exception as error:  # noqa: BLE001 - mapped to a plain reason
        text = str(error).lower()
        if "executable doesn't exist" in text or "browsertype.launch: executable" in text or "please run" in text:
            return "chromium"
        if "sandbox" in text or "namespace" in text:
            return "sandbox"
        return "launch"


def _probe(key, refresh: bool) -> Optional[str]:
    """The cached launch check. Launches run one at a time under their own lock (never the status lock), and an
    asked-for refresh launches again only when the last launch is at least PROBE_MIN_GAP_S old."""
    def cached():
        age = time.monotonic() - _probe_cache["at"]
        if _probe_cache["key"] != key or age >= PROBE_TTL_S:
            return False
        return not refresh or age < PROBE_MIN_GAP_S
    if cached():
        return _probe_cache["value"]
    with _probe_lock:
        if cached():
            return _probe_cache["value"]
        value = sandbox_probe()
        _probe_cache.update(at=time.monotonic(), key=key, value=value)
        return value


def status(refresh: bool = False) -> Dict[str, Any]:
    """The readiness of browser preview, cached for STATUS_TTL_S (the sandbox launch for PROBE_TTL_S)."""
    with _lock:
        now = time.monotonic()
        if not refresh and _status_cache["value"] is not None and now - _status_cache["at"] < STATUS_TTL_S:
            return dict(_status_cache["value"])
    # the checks run outside the status lock, so a slow launch check never blocks cached reads
    package = package_present()
    chromium = chromium_present()
    sandbox = None
    problem = "package" if not package else "chromium" if not chromium else None
    if problem is None:
        problem = _probe((package, chromium), refresh)
        sandbox = problem is None if problem in (None, "sandbox") else None
        if problem == "package":
            package = False
        if problem == "chromium":
            chromium = False
    value = {
        "ready": problem is None,
        "package": package,
        "chromium": chromium,
        "sandbox": sandbox,
        "problem": problem or "",
        "reason": REASONS[problem or "ready"],
        "command": MANUAL_COMMAND,
        # without the package the Chromium build on disk may not match the version it needs, so count it
        "download_mb": (0 if package else PACKAGE_MB) + (0 if system_chrome() or (package and chromium) else CHROMIUM_MB),
        "checked_at": time.time(),
    }
    with _lock:
        _status_cache.update(at=time.monotonic(), value=value)
    return dict(value)


def forget_status() -> None:
    with _lock:
        _status_cache.update(at=0.0, value=None)
    with _probe_lock:
        _probe_cache.update(at=0.0, key=None, value=None)


# ---------------------------------------------------------------------------------------------- install job

def install_enabled() -> bool:
    """MM_ALLOW_BROWSER_INSTALL decides; unset, it is on in local mode and off in team mode (MM_ACCOUNTS=on)."""
    value = os.environ.get("MM_ALLOW_BROWSER_INSTALL", "").strip().lower()
    if value:
        return value not in {"0", "false", "no", "off"}
    from ..auth import accounts_enabled
    return not accounts_enabled()


def venv_ready() -> Optional[str]:
    """None when this server runs from backend/.venv and can write to it, else why the app cannot install into it
    (a Docker image with a root-owned venv, or another interpreter that uv would not install into)."""
    venv = (BACKEND_DIR / ".venv").resolve()
    try:
        running = Path(sys.prefix).resolve()
    except OSError:
        running = Path(sys.prefix)
    if running != venv:
        return ("This server does not run from backend/.venv, so an install from the app would go somewhere else. "
                "Run the command below where the server's Python lives.")
    site_packages = [*venv.glob("lib/python*/site-packages"), *venv.glob("Lib/site-packages")]
    if not all(os.access(path, os.W_OK) for path in [venv, *site_packages]):
        return "The server cannot write to backend/.venv. Run the command below as the user who owns it."
    return None


def install_env() -> Dict[str, str]:
    """What the installer sees: enough to find uv, its cache and Playwright's browser folder. No model keys."""
    env = {k: v for k, v in os.environ.items()
           if (k in _ENV_NAMES or k.startswith(_ENV_PREFIXES)) and not k.startswith(_ENV_DROP)}
    env.pop("VIRTUAL_ENV", None)
    env["PYTHONUNBUFFERED"] = "1"
    env["NO_COLOR"] = "1"
    return env


def system_chrome() -> bool:
    """observe() drives an installed Google Chrome when there is one, so no Chromium download is needed."""
    return bool(shutil.which("google-chrome"))


def steps() -> List[Dict[str, Any]]:
    uv = shutil.which("uv")
    if not uv:
        raise RuntimeError("uv was not found on this server. Install uv (https://docs.astral.sh/uv/) or run the "
                           "command below yourself.")
    sync = {"label": "Installing the browser add-on", "argv": [uv, *SYNC_ARGV]}
    if system_chrome():
        return [{**sync, "share": (2, 95)}]
    return [{**sync, "share": (2, 40)},
            {"label": "Downloading Chromium", "argv": [uv, *CHROMIUM_ARGV], "share": (40, 95)}]


def run_command(argv: List[str], cwd: str, env: Dict[str, str], on_line: Callable[[str], None],
                should_stop: Callable[[], bool], timeout_s: float = STEP_TIMEOUT_S) -> int:
    """Run one fixed argv (never a shell), hand each output line to on_line, stop on cancel or timeout. The step gets
    its own process group (a new session on Unix), and stopping it ends the whole group: the Playwright download and
    any build hook uv started go with it."""
    group = {"start_new_session": True} if os.name != "nt" else {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, errors="replace", bufsize=1, shell=False, **group)
    lines: "queue.Queue[Optional[str]]" = queue.Queue(maxsize=1000)

    def pump():
        try:
            for raw in iter(lambda: process.stdout.readline(READ_LIMIT), ""):
                for part in raw.replace("\r", "\n").split("\n"):
                    if part.strip():
                        lines.put(part)
        finally:
            lines.put(None)

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout_s
    try:
        while True:
            if should_stop():
                raise InterruptedError("cancelled")
            if time.monotonic() > deadline:
                raise TimeoutError(f"the step took longer than {int(timeout_s // 60)} minutes")
            try:
                line = lines.get(timeout=0.5)
            except queue.Empty:
                continue
            if line is None:
                break
            on_line(line)
        return process.wait(timeout=30)
    finally:
        kill_tree(process)
        reader.join(timeout=2)


def kill_tree(process: subprocess.Popen) -> None:
    """End the step's whole process group, also when uv itself has exited but left children behind."""
    if os.name == "nt":
        if process.poll() is None:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    if process.poll() is None:
        process.kill()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def clean_line(line: str) -> str:
    """Colour codes out, credentials in URLs (an index URL with user:pass@) out, at most 300 characters."""
    return _CREDENTIALS.sub(r"\1", _ANSI.sub("", line)).strip()[:300]


def _install(task_id: str) -> Dict[str, Any]:
    from ..jobs import context as job_context
    from ..models.task import TaskManager, TaskStatus
    tm = TaskManager()
    log: "deque[str]" = deque(maxlen=MAX_LINES)
    state = {"step": 0, "steps": 2, "label": "", "progress": 1}
    last_write = [0.0]

    def write(force: bool = False):
        now = time.monotonic()
        if not force and now - last_write[0] < 0.4:
            return
        last_write[0] = now
        tm.update_task(task_id, status=TaskStatus.PROCESSING, progress=state["progress"], message=state["label"],
                       progress_detail={"step": state["step"], "steps": state["steps"], "label": state["label"],
                                        "lines": list(log)})

    def stop_requested() -> bool:
        ctx = job_context.current()
        return bool(ctx and ctx.cancel.is_set())

    if not _install_lock.acquire(blocking=False):
        raise RuntimeError("Another browser install is already running.")
    try:
        plan = steps()
        env = install_env()
        state["steps"] = len(plan)
        if len(plan) == 1:
            log.append("Google Chrome is installed on this server, so browser preview uses it and no Chromium download is needed.")
        for index, step in enumerate(plan, start=1):
            low, high = step["share"]
            state.update(step=index, label=step["label"], progress=low)
            log.append(f"$ {' '.join(['uv', *step['argv'][1:]])}")
            write(force=True)

            def on_line(line, low=low, high=high):
                text = clean_line(line)
                if not text:
                    return
                log.append(text)
                match = _PERCENT.search(text) if "playwright" in step["argv"] else None
                if match:
                    state["progress"] = max(state["progress"], low + (high - low) * min(100, int(match.group(1))) // 100)
                write()

            try:
                code = run_command(step["argv"], str(BACKEND_DIR), env, on_line, stop_requested)
            except InterruptedError:
                raise job_context.JobCancelled("cancelled") from None
            if code != 0:
                write(force=True)
                if step["argv"][1] == "sync" and any(_STALE_LOCK.search(line) for line in log):
                    raise RuntimeError("backend/uv.lock does not match pyproject.toml, so the app will not change the "
                                       "server's packages. Update the lock, then run: " + MANUAL_COMMAND)
                if code < 0:
                    raise RuntimeError(f"{step['label']} was stopped before it finished. Try the install again.")
                raise RuntimeError(f"{step['label']} failed (exit code {code}). The install output has the details.")
            state["progress"] = high
            write(force=True)
        forget_status()
        state.update(label="Checking that Chromium starts", progress=97)
        write(force=True)
        result = status(refresh=True)
        log.append(result["reason"])
        state.update(label="Ready" if result["ready"] else "Installed, but not ready", progress=100)
        write(force=True)
        if not result["ready"]:
            raise RuntimeError(result["reason"])
        return {"status": result, "lines": list(log)}
    finally:
        _install_lock.release()


def cancel_install(job_id: str) -> Optional[Dict[str, Any]]:
    """Cancel a queued or running install; the running step's process group is ended within a second."""
    from .. import jobs
    job = jobs.get(job_id)
    if not job or job.get("kind") != JOB_KIND:
        return None
    jobs.cancel(job_id)
    return install_progress(job_id)


def _gate(running: Dict[str, Dict[str, int]]) -> bool:
    return running.get("lane", {}).get(LANE, 0) < 1


def recent_failure(within_s: float = 3600.0) -> Optional[Dict[str, Any]]:
    """The newest install when it ended without success in the last hour, so a reloaded page can say why."""
    from .. import jobs
    from ..jobs.store import CANCELLED, FAILED, NEEDS_APPROVAL
    latest = next(iter(jobs.store().list(kind=JOB_KIND, limit=1)), None)
    if latest and latest["status"] in (FAILED, CANCELLED, NEEDS_APPROVAL) and \
            time.time() - float(latest.get("updated_at") or 0) < within_s:
        return latest
    return None


def active_job() -> Optional[Dict[str, Any]]:
    from .. import jobs
    from ..jobs.store import ACTIVE
    for job in jobs.store().list(kind=JOB_KIND, limit=5):
        if job["status"] in ACTIVE:
            return job
    return None


def start_install() -> Dict[str, Any]:
    """Queue the install job, or return the one already queued or running (one at a time)."""
    from .. import jobs
    from ..models.task import TaskManager
    jobs.register_gate(LANE, _gate)
    with _lock:
        current = active_job()
        if current is not None:
            return {"job_id": current["job_id"], "started": False}
        task_id = TaskManager().create_task(JOB_KIND, metadata={"what": "browser preview"})
        jobs.submit(task_id, lambda: _install(task_id), kind=JOB_KIND, subject="browser_support", lane=LANE,
                    spends=False, provider="", max_attempts_=1)
        return {"job_id": task_id, "started": True}


def _plain_error(text: Optional[str]) -> str:
    return re.sub(r"^\w+(?:Error|Exception|Cancelled): ", "", str(text or "")).strip()[:500]


def install_progress(job_id: str, detailed: bool = True) -> Optional[Dict[str, Any]]:
    """The install's state. Output lines and the error text (paths, user names, index hosts) only when `detailed`,
    which the API sets for callers who may install."""
    from .. import jobs
    from ..models.task import TaskManager
    job = jobs.get(job_id)
    if not job or job.get("kind") != JOB_KIND:
        return None
    task = TaskManager().get_task(job_id)
    detail = (task.progress_detail if task else {}) or {}
    # the job row holds the result as soon as the job ends; the task copy is written a moment later
    result = next((r for r in (job.get("result"), task.result if task else None) if isinstance(r, dict) and r), {})
    state = {"queued": "queued", "running": "running", "succeeded": "succeeded", "failed": "failed",
             "cancelled": "cancelled", "needs_approval": "failed"}.get(job["status"], job["status"])
    return {
        "job_id": job_id,
        "state": state,
        "progress": 100 if state == "succeeded" else int(task.progress if task else 0),
        "step": detail.get("step", 0),
        "steps": detail.get("steps", 2),
        "label": detail.get("label") or (task.message if task else "") or "Waiting to start",
        "lines": (result.get("lines") or detail.get("lines") or [])[-MAX_LINES:] if detailed else [],
        "error": (_plain_error(task.error if task and task.error else job.get("error")) if detailed
                  else "The install did not finish.") if state in ("failed", "cancelled") else "",
        "status": result.get("status") if state == "succeeded" else None,
    }
