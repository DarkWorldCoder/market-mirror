"""One shared tool layer: the chat agent calls the MCP server's own tool functions in-process.

The MCP server (`plugin/skills/market-mirror/scripts/mcp_server.py`) is loaded once under a private module name, so
there is no second copy of any tool logic. Its spend approval runs through elicitation: the chat context's
``elicit()`` raises the server's ``NeedInput`` carrying the elicitation, the agent saves it as a pending approval,
and the same call is made again with the user's answer.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import run_index_tools  # [run-index]
from . import tools as T

REPO = Path(__file__).resolve().parents[4]
MCP_PATH = REPO / "plugin" / "skills" / "market-mirror" / "scripts" / "mcp_server.py"
_LOCK = threading.Lock()
_MODULE = None


class ApprovalNeeded(Exception):
    """A tool needs the user before it can run (the MCP server's NeedInput, translated)."""

    def __init__(self, key: str, elicitation: Dict[str, Any]):
        super().__init__("approval needed")
        self.key, self.elicitation = key, elicitation


def engine_home() -> str:
    """The engine the app runs on: MARKET_MIRROR_HOME when set, else this checkout."""
    return os.environ.get("MARKET_MIRROR_HOME") or str(REPO)


def engine_python() -> Optional[str]:
    """Point mm.sh at this server's own Python when the engine checkout has no backend/.venv of its own.

    The app already runs the engine's code, so its interpreter has every dependency. Without this, a checkout
    started with `uv run` from elsewhere (or a git worktree) made every in-chat tool fail with "not set up yet".
    """
    if os.environ.get("MARKET_MIRROR_PYTHON"):
        return os.environ["MARKET_MIRROR_PYTHON"]
    venv = Path(engine_home()) / "backend" / ".venv" / "bin" / "python"
    if os.access(venv, os.X_OK) or not sys.executable:
        return None
    os.environ["MARKET_MIRROR_PYTHON"] = sys.executable
    return sys.executable


def mcp():
    """The MCP server module, loaded once. Its home() is the app's engine, and mm.sh subprocesses use the same."""
    global _MODULE
    with _LOCK:
        if _MODULE is None:
            spec = importlib.util.spec_from_file_location("marketmirror_mcp_inprocess", MCP_PATH)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.home = engine_home
            os.environ.setdefault("MARKET_MIRROR_HOME", engine_home())
            engine_python()
            _MODULE = module
        return _MODULE


def chat_ctx(answers: Optional[Dict[str, Any]] = None, owner: Optional[Dict[str, Any]] = None):
    """A request context for in-process calls: it can always elicit, and an unanswered elicitation raises NeedInput.
    `owner` (Autopilot: plan, step, workspace, attempt) is written into the metadata of any background job the call
    starts, so the caller can find exactly its own job again after a restart."""
    m = mcp()

    class ChatCtx(m.Ctx):
        def __init__(self):
            super().__init__(m.Session("workspace-chat"))
            self.answers = dict(answers or {})
            self.job_owner = dict(owner) if owner else None

        def can_elicit(self) -> bool:
            return True

        def tasks(self):
            return None

        def elicit(self, key, params):
            if key in self.answers:
                return self.answers[key]
            raise m.NeedInput({key: {"method": "elicitation/create", "params": params}})

    return ChatCtx()


SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def _safe(name: str, fallback: str) -> str:
    base = SAFE_NAME.sub("_", os.path.basename(str(name or "")))[:100].strip("._")
    return base or fallback


class Executor:
    """Runs tools for the agent loop. Tests replace it with a fake that records calls."""

    def __init__(self):
        self._mcp = None

    @property
    def m(self):
        if self._mcp is None:
            self._mcp = mcp()
        return self._mcp

    @property
    def usd_per_call(self) -> float:
        return float(self.m.USD_PER_CALL)

    # ---- tools ----------------------------------------------------------------
    def call(self, name: str, args: Dict[str, Any], *, answers: Optional[Dict[str, Any]] = None,
             allowed_urls: Optional[List[str]] = None, approval: Optional[str] = None,
             owner: Optional[Dict[str, Any]] = None) -> Any:
        """Run one tool. `approval` is the user's recorded decision for a spend tool (the loop only calls spend tools
        once it is set); market_test's own approval travels in `answers` to the MCP server's elicitation."""
        if name == "open_view":
            return self.open_view(args)
        if name == "read_run_file":
            from .. import workspace_chat
            data, _ = workspace_chat._tool("read_run_file", {k: args[k] for k in ("run", "file", "offset", "limit") if k in args})
            return data
        if name == "browse_page":
            if args.get("url") not in (allowed_urls or []):
                raise ValueError("Choose a page address you gave in this chat.")
            from ..workspace_browser import observe
            return observe({"url": args["url"]})
        if name in run_index_tools.TOOLS:            # [run-index] free reads of the run's local index
            return run_index_tools.execute(name, args)
        if name not in T.MCP_TOOLS:
            raise ValueError(f"unknown tool {name}")
        ctx = chat_ctx(answers, owner)
        token = self.m.JOB_OWNER.set(ctx.job_owner)       # read by the MCP server's job() on this thread
        job_token = self.m.JOB_TOKEN.set((lambda: self._issue_token(owner)) if owner else None)   # minted by job()
        try:
            return self.m.call(name, args, ctx)
        except self.m.NeedInput as need:
            key, request = next(iter(need.requests.items()))
            raise ApprovalNeeded(key, (request or {}).get("params") or {}) from None
        finally:
            self.m.JOB_TOKEN.reset(job_token)
            self.m.JOB_OWNER.reset(token)

    def open_view(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """A read-only view shown inline. Run views check that the run exists (and is visible to this caller); the
        browser then reads the files with the user's own session, so a view never widens what the user can see.
        Workspace views (settings, connectors, spend, projects, skills, dashboard) carry no data here at all."""
        spec = T.normalize_view(args)
        view = spec["view"]
        if view in T.RUN_VIEWS:
            from ...api import runs
            try:
                path = runs._run_dir(spec.get("run"))
            except LookupError:
                raise ValueError(f"There is no saved run named {str(spec.get('run'))[:80]!r}.") from None
            card = runs._card(path)
            return {**spec, "run": path.name, "title": card.get("title"), "files": runs._files(path),
                    "shown": "inline in the chat", "simulated": True}
        if view == "compare":
            from ...api import runs
            names, titles = [], []
            for name in spec.get("runs") or []:
                try:
                    path = runs._run_dir(name)
                except LookupError:
                    raise ValueError(f"There is no saved run named {name[:80]!r}.") from None
                names.append(path.name)
                titles.append(runs._card(path).get("title") or path.name)
            return {**spec, "runs": names, "titles": titles, "shown": "inline in the chat", "simulated": True}
        return {**spec, "shown": "inline in the chat", "simulated": view in T.SIMULATED_VIEWS,
                "note": "The card reads this workspace's saved data in the browser. Describe it only from what the "
                        "user can see; no numbers were sent to you."}

    def tool_schemas(self) -> Dict[str, Dict[str, Any]]:
        """The MCP server's own descriptions and input schemas for the tools the chat may call."""
        out = {}
        for tool in self.m.TOOLS:
            if tool["name"] not in T.MCP_TOOLS:
                continue
            description = tool["description"]
            if tool["name"] == "market_test":
                description += " In this app the user approves spend on a card; never set approve_spend."
            out[tool["name"]] = {"description": description[:1800], "parameters": tool["inputSchema"]}
        return out

    def job_status(self, job_id: str) -> Dict[str, Any]:
        return self.m.job_status(job_id, tail=15)

    @staticmethod
    def _issue_token(owner: Dict[str, Any]) -> Optional[str]:
        """A server-side token for this owner (see app.jobs.owner_token); None when the queue is unavailable."""
        try:
            from ... import jobs
            return jobs.owner_token(owner) or None
        except Exception:  # noqa: BLE001 - without a token the job's backend work is simply untagged
            return None

    @staticmethod
    def revoke_tokens(owner: Dict[str, Any]) -> None:
        """Forget every token issued for this owner (its step's work has ended)."""
        from ... import jobs
        jobs.revoke_owner_tokens(owner)

    def job_pid(self, job_id: str) -> Optional[int]:
        """The process id of a background job this process started (its worker leads its own process group)."""
        proc = (self.m.JOBS.get(job_id) or {}).get("proc")
        return proc.pid if proc is not None else None

    def find_jobs(self, since: float, until: float) -> List[Dict[str, Any]]:
        """Background jobs the MCP server started between two times, read from its job files (they outlive a
        restart): [{id, label, args, started, status}]. Used to reattach a job whose id was never saved."""
        folder = os.path.join(os.path.expanduser("~"), ".market-mirror", "jobs")
        out = []
        try:
            names = [n for n in os.listdir(folder) if re.fullmatch(r"[a-f0-9]{10}\.json", n)]
        except OSError:
            return []
        for name in names:
            try:
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    meta = json.load(f)
            except (OSError, ValueError):
                continue
            started = meta.get("started") if isinstance(meta, dict) else None
            if not isinstance(started, (int, float)) or not since <= started <= until:
                continue
            owner = meta.get("owner") if isinstance(meta.get("owner"), dict) else None
            pid = meta.get("pid") if isinstance(meta.get("pid"), int) else None
            out.append({"id": name[:-5], "label": str(meta.get("label") or ""),
                        "args": [str(a) for a in meta.get("args") or []][:20], "started": float(started),
                        "status": str(meta.get("status") or "running"), "owner": owner, "pid": pid})
        return out

    @staticmethod
    def _meta_path(job_id: str) -> str:
        return os.path.join(os.path.expanduser("~"), ".market-mirror", "jobs", f"{job_id}.json")

    def _meta(self, job_id: str) -> Dict[str, Any]:
        try:
            with open(self._meta_path(job_id), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _command_of(pid: int) -> Optional[str]:
        """The command line of a process: "" when no such process runs, None when it cannot be told."""
        if os.path.isdir("/proc/self"):                      # Linux
            try:
                with open(f"/proc/{int(pid)}/cmdline", "rb") as f:
                    return f.read().decode("utf-8", "replace").replace("\0", " ")
            except FileNotFoundError:
                return ""
            except OSError:
                return None
        if os.name == "nt":                                   # no safe check here: never read as gone
            return None
        try:                                                  # macOS and other Unix: ps
            import subprocess
            out = subprocess.run(["ps", "-o", "command=", "-p", str(int(pid))], capture_output=True, text=True,
                                 timeout=5)
        except (OSError, ValueError, subprocess.SubprocessError):
            out = None
        if out is not None:
            return out.stdout.strip() if out.returncode == 0 else ""
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return ""
        except OSError:
            return None
        return None                                           # it runs, but whose process it is cannot be told

    def job_alive(self, job_id: str, pid: Optional[int] = None) -> Optional[bool]:
        """Whether a background job's worker still runs: True, False (confirmed gone), or None when it cannot be
        told. Callers treat None as still running wherever a cap would be lifted or a step run again."""
        if not isinstance(job_id, str) or not re.fullmatch(r"[a-f0-9]{10}", job_id):
            return False
        proc = (self.m.JOBS.get(job_id) or {}).get("proc")
        if proc is not None:
            return proc.poll() is None
        meta = self._meta(job_id)
        if not pid:
            pid = meta.get("pid")
        # the worker's own last word (done, or failed with its exit code) proves it ended; the app's "cancelled"
        # does not, since the app writes that itself
        finished = meta.get("status") == "done" or (meta.get("status") == "failed" and "exit_code" in meta)
        if not isinstance(pid, int) or pid <= 0:
            return False if finished else None
        cmd = self._command_of(pid)
        if cmd is None:
            return False if finished else None
        if cmd == "":
            return False
        return "job_worker.py" in cmd and job_id in cmd

    def _signal_job(self, job_id: str, pid: Optional[int], sig) -> bool:
        """Signal a job's process group, only while that pid still runs this job's worker."""
        pid = self.job_pid(job_id) or pid
        if not pid or not hasattr(os, "killpg"):
            return False
        cmd = self._command_of(int(pid))
        ours = bool(cmd) and "job_worker.py" in cmd and job_id in cmd
        if cmd is None:
            ours = job_id in self.m.JOBS        # cannot read the command: only a job this process started
        if not ours:
            return False
        try:
            os.killpg(int(pid), sig)
            return True
        except OSError:
            return False

    def cancel_job(self, job_id: str, pid: Optional[int] = None, wait_s: float = 3.0) -> bool:
        """Stop a background job and the engine under it (SIGTERM to its process group). It is recorded as
        cancelled only once its worker is confirmed gone; True then, False while it may still run."""
        import signal
        import time as _time
        if not isinstance(job_id, str) or not re.fullmatch(r"[a-f0-9]{10}", job_id):
            return False
        pid = self.job_pid(job_id) or pid or self._meta(job_id).get("pid")
        self._signal_job(job_id, pid, signal.SIGTERM)
        end = _time.monotonic() + max(0.0, wait_s)
        alive = self.job_alive(job_id, pid)
        while alive is not False and _time.monotonic() < end:
            _time.sleep(0.1)
            alive = self.job_alive(job_id, pid)
        if alive is not False:
            return False
        self._mark_cancelled(job_id)
        return True

    def kill_job(self, job_id: str, pid: Optional[int] = None) -> bool:
        """SIGKILL a job's process group (after SIGTERM did not stop it)."""
        import signal
        return self._signal_job(job_id, pid or self._meta(job_id).get("pid"), getattr(signal, "SIGKILL", signal.SIGTERM))

    def _mark_cancelled(self, job_id: str) -> None:
        import time as _time
        data = self._meta(job_id)
        if data.get("status") == "running":
            data.update(status="cancelled", finished=_time.time(),
                        elapsed_s=round(_time.time() - float(data.get("started") or _time.time()), 2))
            tmp = self._meta_path(job_id) + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                os.replace(tmp, self._meta_path(job_id))
            except OSError:
                pass

    # ---- the backend work a market test's CLI queued ----------------------------------------------
    LIVE_JOB = ("queued", "running")

    @staticmethod
    def _owned_jobs(owner: Optional[Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]]]:
        """(tag, queue jobs tagged with exactly this owner): the CLI an Autopilot step ran sends its token, and the
        queue tags the jobs that CLI queues."""
        from ... import jobs
        tag = jobs.owner_tag(owner)
        return tag, (jobs.store().list(tag=tag, limit=500) if tag else [])

    @staticmethod
    def _simulations_of(rows: List[Dict[str, Any]]) -> List[str]:
        sims = {r.get("subject") for r in rows
                if str(r.get("kind") or "").startswith(("simulation_", "market_", "report_")) and r.get("subject")}
        return sorted(str(x) for x in sims if str(x).startswith("sim_"))

    @staticmethod
    def _run_is_owned(simulation_id: str, tag: str) -> bool:
        """The simulation's current run was started by this owner and may still run (run_state.json and its pid:
        true from any process). A newer run someone else started on the same simulation is never ours."""
        try:
            from ..simulation_runner import SimulationRunner
            return SimulationRunner.run_active_for(simulation_id, tag)
        except Exception:  # noqa: BLE001 - cannot tell: count it as running, so the cap is kept
            return True

    def stop_simulation(self, owner: Optional[Dict[str, Any]]) -> None:
        """Stop the backend work one Autopilot step's job queued: its tagged queue jobs that are still live, and a
        simulation run only while that run was started by this owner. Slow: never call it inside a write."""
        from ... import jobs
        tag, rows = self._owned_jobs(owner)
        for row in rows:
            if row.get("status") in (*self.LIVE_JOB, "needs_approval"):
                try:
                    jobs.cancel(row["job_id"])
                except Exception:  # noqa: BLE001 - one job that cannot be cancelled must not stop the rest
                    pass
        for sim in self._simulations_of(rows):
            if self._run_is_owned(sim, tag):
                try:
                    from ..simulation_runner import SimulationRunner
                    SimulationRunner.stop_run_for(sim, tag)
                except Exception:  # noqa: BLE001
                    pass

    def simulation_busy(self, owner: Optional[Dict[str, Any]]) -> bool:
        """Whether that backend work still runs: a tagged queue job still queued or running, or a run this owner
        started on one of those simulations. Finished jobs and other people's runs never count."""
        tag, rows = self._owned_jobs(owner)
        if any(r.get("status") in self.LIVE_JOB for r in rows):
            return True
        return any(self._run_is_owned(sim, tag) for sim in self._simulations_of(rows))

    # ---- estimates ------------------------------------------------------------
    def runs(self) -> List[Dict[str, Any]]:
        from ...api import runs
        root = runs.runs_root()
        if not root.is_dir():
            return []
        paths = [p for p in root.iterdir() if not p.is_symlink() and p.is_dir() and runs.NAME.fullmatch(p.name)
                 and (runs._plain_file(p / "summary.json") or runs._plain_file(p / "run_manifest.json"))]
        paths.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return [runs._card(p) for p in paths[:40]]

    def simulation_people(self, simulation_id: str) -> Optional[int]:
        for card in self.runs():
            if card.get("simulation_id") == simulation_id:
                return self.m._planned_people({"simulation_id": simulation_id, "name": card["name"]})
        return None

    def spend_plan(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "market_test":
            return self.m.spend_plan(dict(args.get("config") or {}))
        people = self.simulation_people(args["simulation_id"]) if isinstance(args.get("simulation_id"), str) else None
        return T.plan_from(T.estimate_calls(name, args, people), people, self.usd_per_call)

    def fit_check(self, cfg: Dict[str, Any], people: List[Dict[str, Any]], brief: str = "") -> Dict[str, Any]:
        try:
            from claude_cli import fit_check
        except ImportError:
            spec = importlib.util.spec_from_file_location("mm_fit_check", REPO / "backend" / "claude_cli" / "fit_check.py")
            fit_check = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(fit_check)
        return fit_check.check(cfg, people, brief)

    def personas_of(self, cfg: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
        """Planned people of a market_test config from its persona spec (segments), for the fit check before spend."""
        spec = cfg.get("personas")
        if isinstance(spec, str):
            path = spec if os.path.isabs(spec) else os.path.join(engine_home(), spec)
            try:
                with open(path, encoding="utf-8") as f:
                    spec = json.load(f)
            except (OSError, ValueError):
                return None
        if isinstance(spec, dict) and isinstance(spec.get("segments"), list):
            try:
                return T.pseudo_people(T.normalize_segments(spec["segments"]))
            except ValueError:
                return None
        return None

    # ---- files ------------------------------------------------------------------
    def _chat_dir(self, session_id: str, kind: str) -> str:
        path = os.path.join(engine_home(), "scenarios", "_chat", _safe(session_id, "session"), kind)
        os.makedirs(path, mode=0o700, exist_ok=True)
        return path

    def save_upload(self, session_id: str, name: str, text: str) -> str:
        path = os.path.join(self._chat_dir(session_id, "uploads"), _safe(name, "upload_" + uuid.uuid4().hex[:6]))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def save_audience(self, session_id: str, name: str, spec: Dict[str, Any]) -> str:
        path = os.path.join(self._chat_dir(session_id, "audiences"), _safe(name, "audience") + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(spec, f, ensure_ascii=False, indent=2)
        return path

    def product_profile(self) -> Optional[Dict[str, Any]]:
        folder = Path(engine_home()) / "scenarios" / "_profiles"
        try:
            files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            return json.loads(files[0].read_text(encoding="utf-8")) if files else None
        except (OSError, ValueError):
            return None
