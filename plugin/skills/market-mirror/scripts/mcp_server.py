#!/usr/bin/env python3
"""
MarketMirror MCP server (stdio or authenticated loopback HTTP, stdlib only).

Exposes MarketMirror as tools for any MCP client. It wraps mm.sh,
so it works before the engine is installed: call `setup` first. Long work (setup, market tests,
surveys, feed tests) runs as background jobs; poll `job_status`, or, for clients that negotiate tasks
(MCP 2025-11-25 tasks, or the 2026-07-28 Tasks extension), poll the task. A market test without
approve_spend asks the user through elicitation when the client supports it.

Register (Claude Code):  claude mcp add market-mirror -- python3 /path/to/mcp_server.py
The plugin registers it automatically.
"""

from __future__ import annotations

import json
import argparse
import contextvars
import hmac
import itertools
import math
import os
import queue
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.realpath(__file__))
MM = os.path.join(HERE, "mm.sh")
PROTOCOL = "2025-03-26"
SUPPORTED_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
STATELESS_PROTOCOLS = {"2026-07-28"}          # per-request _meta, server/discover, no initialize
JOBS: Dict[str, Dict[str, Any]] = {}
# Who started a job, written into its metadata (the in-app chat's Autopilot sets it: plan, step, workspace,
# attempt), so a caller can find its own job again after a restart and never another caller's.
JOB_OWNER: "contextvars.ContextVar[Optional[Dict[str, Any]]]" = contextvars.ContextVar("mm_job_owner", default=None)
# Issues a token for that owner, called only when job() really starts a background job. The job hands the token
# to the CLI it runs (MM_JOB_TOKEN), never the owner itself, and the backend maps it back, so no caller can tag work
# with an owner it was not given.
JOB_TOKEN: "contextvars.ContextVar[Optional[Any]]" = contextvars.ContextVar("mm_job_token", default=None)
LIVE: Dict[str, Any] = {}


def sh(args: List[str], timeout: float = 120) -> Dict[str, Any]:
    try:
        p = subprocess.run(["bash", MM, *args], capture_output=True, text=True, timeout=timeout)
        return {"ok": p.returncode == 0, "stdout": p.stdout[-20000:], "stderr": p.stderr[-6000:]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "stdout": "", "stderr": f"timed out after {timeout}s"}


def _cli_result(result: Dict[str, Any]) -> Dict[str, Any]:
    try:
        data = json.loads(result.get("stdout") or "{}")
    except ValueError:
        data = {"message": (result.get("stdout") or "")[-4000:]}
    if not result["ok"]:
        raise ValueError(data.get("error") or result.get("stderr") or "CLI command failed")
    return data


_SHELL_HOME: Optional[str] = None   # the CLI's answer, kept once it is non-empty


def home() -> str:
    """The MarketMirror home. The variables are read on every call and resolved the way mm.sh does it (the first
    one that is non-empty), so a change takes effect at once. Only when neither is set is the CLI asked, once per
    process; an empty answer is not kept."""
    global _SHELL_HOME
    h = os.environ.get("MARKET_MIRROR_HOME") or os.environ.get("MIROFISH_HOME") or ""
    if h:
        return h
    if _SHELL_HOME is None:
        answer = sh(["home"])["stdout"].strip()
        if not answer:
            return ""
        _SHELL_HOME = answer
    return _SHELL_HOME


def job(args: List[str], label: str) -> Dict[str, Any]:
    jid = uuid.uuid4().hex[:10]
    logdir = os.path.join(os.path.expanduser("~"), ".market-mirror", "jobs")
    os.makedirs(logdir, exist_ok=True)
    log_path = os.path.join(logdir, f"{jid}.log")
    out_path = os.path.join(logdir, f"{jid}.out")
    meta_path = os.path.join(logdir, f"{jid}.json")
    started = time.time()
    meta = {"id": jid, "label": label, "args": args, "log": log_path, "out": out_path,
            "started": started, "status": "running"}
    owner = JOB_OWNER.get()
    if isinstance(owner, dict):
        meta["owner"] = {k: str(v)[:120] for k, v in owner.items()}
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f)
    # own process group, so a cancelled task can stop the worker and the engine under it together
    env = None
    minter = JOB_TOKEN.get() if "owner" in meta else None
    token = minter() if callable(minter) else minter
    if "owner" in meta and token:    # the CLI sends it with every request (X-MM-Job-Token); the backend tags its jobs
        env = {**os.environ, "MM_JOB_TOKEN": str(token)}
        env.pop("MM_JOB_OWNER", None)
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, "job_worker.py"), MM, meta_path, out_path, log_path, *args],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, env=env)
    JOBS[jid] = {"id": jid, "label": label, "args": args, "proc": proc, "log": log_path, "out": out_path,
                 "started": started, "meta": meta_path}
    return {"job_id": jid, "label": label, "status": "running",
            "log_path": log_path, "result_path": out_path,
            "hint": "Poll job_status with this job_id. Progress lines appear in the log tail."}


_HOST_FLAGS = ("--api-url", "--allow-custom-host")


def custom_host_flag(argv: Any) -> Optional[str]:
    """The experiment-sync host flag in a `cli` call, or None. Those flags decide where a platform key is sent, so
    only a person at a terminal sets them. argparse also accepts any unique prefix (--api, --allow), so prefixes
    count."""
    toks = [str(x) for x in argv] if isinstance(argv, list) else []
    if "experiment-sync" not in toks:
        return None
    for t in toks:
        opt = t.split("=", 1)[0]
        if opt.startswith("--") and len(opt) > 2 and any(f.startswith(opt) for f in _HOST_FLAGS):
            return opt
    return None


JOB_RETENTION_DAYS = 30.0


def job_retention_days() -> float:
    """MARKET_MIRROR_JOB_RETENTION_DAYS, or 30 when unset or not a non-negative number."""
    raw = os.environ.get("MARKET_MIRROR_JOB_RETENTION_DAYS", "").strip()
    try:
        days = float(raw) if raw else JOB_RETENTION_DAYS
    except ValueError:
        return JOB_RETENTION_DAYS
    return days if days >= 0 and days == days else JOB_RETENTION_DAYS


def prune_jobs(days: Optional[float] = None, now: Optional[float] = None) -> List[str]:
    """Delete finished job files (meta, log, output) older than the retention period. Running jobs are never
    touched. Returns the removed job ids."""
    keep_for = job_retention_days() if days is None else days
    cutoff = (time.time() if now is None else now) - keep_for * 86400
    jobs_dir = _jobs_dir()
    removed: List[str] = []
    try:
        names = os.listdir(jobs_dir)
    except OSError:
        return removed
    for name in names:
        if not name.endswith(".json") or not JOB_ID.fullmatch(name[:-5]):
            continue
        jid = name[:-5]
        meta_path = os.path.join(jobs_dir, name)
        try:
            with open(meta_path, encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict) or meta.get("status") not in ("done", "failed"):
            continue
        live = JOBS.get(jid)
        if live and live.get("proc") is not None and live["proc"].poll() is None:
            continue
        ts = meta.get("finished", meta.get("started"))
        if not isinstance(ts, (int, float)) or ts > cutoff:
            continue
        for path in (meta_path, os.path.join(jobs_dir, jid + ".log"), os.path.join(jobs_dir, jid + ".out")):
            try:
                os.remove(path)
            except OSError:
                pass
        removed.append(jid)
    return removed


JOB_ID = re.compile(r"^[a-f0-9]{10}$")


def job_status(job_id: str, tail: int = 25) -> Dict[str, Any]:
    if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id):
        return {"error": "unknown job"}
    jobs_dir = os.path.realpath(os.path.join(os.path.expanduser("~"), ".market-mirror", "jobs"))
    j = JOBS.get(job_id)
    if not j:
        meta = os.path.join(jobs_dir, f"{job_id}.json")
        try:
            with open(meta, encoding="utf-8") as f:
                j = json.load(f)
            if not isinstance(j, dict):
                raise ValueError("job meta must be an object")
        except (OSError, ValueError):
            return {"error": f"unknown job {job_id}"}
    else:
        try:
            with open(j["meta"], encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                j = {**j, **loaded}
        except (OSError, ValueError):
            pass
    # the log and result paths are fixed by the job id; a meta file never points the tool at another file
    j = {**j, "log": os.path.join(jobs_dir, job_id + ".log"), "out": os.path.join(jobs_dir, job_id + ".out"),
         "label": str(j.get("label") or ""), "started": j.get("started") if isinstance(j.get("started"), (int, float)) else time.time()}
    status = j.get("status", "running")
    if status == "running" and j.get("proc") is not None and j["proc"].poll() is not None:
        status = "done" if j["proc"].returncode == 0 else "failed"
    try:
        with open(j["log"], encoding="utf-8", errors="replace") as f:
            log = f.read().splitlines()[-tail:]
    except OSError:
        log = []
    res: Dict[str, Any] = {"job_id": job_id, "label": j["label"], "elapsed_s": j.get("elapsed_s", round(time.time() - j["started"])),
                           "status": status, "log_tail": log, "log_path": j["log"], "result_path": j["out"]}
    if status != "running":
        try:
            with open(j["out"], encoding="utf-8", errors="replace") as f:
                out = f.read().strip()
        except OSError:
            out = ""
        try:
            res["result"] = json.loads(out.splitlines()[-1]) if out else None
        except (ValueError, IndexError):
            res["result"] = out[-4000:]
    return res


RUN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")


def _contained_run(run: Any) -> str:
    """The real path of a run folder directly inside mirofish_runs: a plain run name, or an absolute path that
    resolves to one. Anything else (.., separators, links out of the folder) is refused before a file is read."""
    if not isinstance(run, str) or not run.strip():
        raise ValueError("not a run name")
    run = run.strip()
    root = os.path.realpath(os.path.join(home(), "mirofish_runs"))
    if os.path.isabs(run):
        path = os.path.realpath(run)
    elif RUN_NAME.fullmatch(run) and ".." not in run:
        path = os.path.realpath(os.path.join(root, run))
    else:
        raise ValueError(f"not a run name: {run!r}")
    if os.path.dirname(path) != root or not RUN_NAME.fullmatch(os.path.basename(path)):
        raise ValueError(f"not a run folder under mirofish_runs: {run!r}")
    if not os.path.isdir(path):
        raise ValueError(f"no run named {os.path.basename(path)!r}")
    return path


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _contained_write(path: Any, suffix: str = ".json") -> str:
    """A file the server may write: an absolute path that resolves (links followed) to a place inside mirofish_runs,
    with the given suffix, and not itself a link. Its .md sibling must not be a link either."""
    if not isinstance(path, str) or not path.strip() or not os.path.isabs(path.strip()):
        raise ValueError("an output path must be absolute")
    path = path.strip()
    if not path.endswith(suffix):
        raise ValueError(f"an output path must end in {suffix}")
    root = os.path.realpath(_runs_root())
    parent = os.path.realpath(os.path.dirname(path))
    if not _inside(parent, root):
        raise ValueError(f"outputs are written inside {root} only: {path!r}")
    target = os.path.join(parent, os.path.basename(path))
    for p in (target, os.path.splitext(target)[0] + ".md"):
        if os.path.islink(p):
            raise ValueError(f"refusing to write through a link: {p!r}")
    return target


def _contained_dir(path: Any) -> str:
    """A folder the server may write into: mirofish_runs itself or a folder inside it (links resolved)."""
    if not isinstance(path, str) or not path.strip() or not os.path.isabs(path.strip()):
        raise ValueError("a folder path must be absolute")
    root = os.path.realpath(_runs_root())
    real = os.path.realpath(path.strip())
    if not _inside(real, root):
        raise ValueError(f"only mirofish_runs ({root}) or a folder inside it: {path!r}")
    if not os.path.isdir(real):
        raise ValueError(f"no folder at {path!r}")
    return real


def _regular_file(path: Any, what: str) -> str:
    """An absolute path to an existing regular file (links followed); folders, devices and pipes are refused."""
    if not isinstance(path, str) or not path.strip() or not os.path.isabs(path.strip()):
        raise ValueError(f"{what} must be an absolute path")
    real = os.path.realpath(path.strip())
    try:
        st = os.stat(real)
    except OSError:
        raise ValueError(f"{what} not found: {path!r}")
    import stat as _stat
    if not _stat.S_ISREG(st.st_mode):
        raise ValueError(f"{what} must be a regular file: {path!r}")
    return real


def results(run: str) -> Dict[str, Any]:
    try:
        run_dir = _contained_run(run)
    except ValueError as e:
        return {"error": str(e)}
    website = os.path.join(run_dir, "website_test.json")
    if os.path.exists(website) and not os.path.exists(os.path.join(run_dir, "summary.json")):
        with open(website, encoding="utf-8") as source:
            data = json.load(source)
        return {k: data.get(k) for k in ("status", "url", "goal", "summary", "milestones", "files", "interpretation", "limits")}
    path = os.path.join(run_dir, "summary.json")
    if not os.path.exists(path):
        return {"error": f"no summary.json in {run_dir} yet"}
    s = json.load(open(path, encoding="utf-8"))
    mk = s.get("marketing") or {}
    out = {"dashboard": os.path.join(run_dir, "dashboard.html"), "decision": s.get("decision"),
           "report_md": os.path.join(run_dir, "market_report.md") if os.path.exists(os.path.join(run_dir, "market_report.md")) else None,
           "action_plan": (json.load(open(os.path.join(run_dir, "market_report.json"), encoding="utf-8")).get("action_plan")
                           if os.path.exists(os.path.join(run_dir, "market_report.json")) else None),
           "verdicts": mk.get("verdicts"), "overall": mk.get("overall"), "playbook": mk.get("playbook"),
           "by_segment": mk.get("by_segment"), "objections": mk.get("objections"),
           "messages": mk.get("messages_ranked"), "pricing": mk.get("pricing"),
           "files": sorted(f for f in os.listdir(run_dir) if f.endswith((".csv", ".json", ".md", ".html")))}
    if os.path.exists(website):
        with open(website, encoding="utf-8") as source:
            data = json.load(source)
        out["website_test"] = {k: data.get(k) for k in ("status", "summary", "milestones", "files", "interpretation")}
    ft = os.path.join(run_dir, "feed_test.json")
    if os.path.exists(ft):
        ftj = json.load(open(ft, encoding="utf-8"))
        summ = ftj.get("summary") or {}
        ms = ftj.get("multi_seed") or {}
        if ms:
            out["feed_test_seeds"] = {"n": ms.get("n"), "winner_agreement": ms.get("winner_agreement"),
                                      "usage": ms.get("usage"), "spread": ms.get("spread")}
        out["feed_test"] = {cid: {k: v for k, v in m.items() if k in (
            "impressions", "noticed", "thumb_stop", "ctr", "expected_ctr", "engagement_rate", "hide_rate", "landing", "projection")}
            for cid, m in (summ.get("per_creative") or {}).items()}
        out["feed_test_ranked"] = summ.get("ranked")
    pj = os.path.join(run_dir, "pitch.json")
    if os.path.exists(pj):
        pt = json.load(open(pj, encoding="utf-8"))
        out["pitch"] = {k: pt.get(k) for k in ("answered", "pitch_score", "verdict_before", "verdict_after", "fixes", "hot_leads")}
        out["pitch"]["objections"] = [{k: o.get(k) for k in ("type", "share", "rebuttal_success")} for o in pt.get("objections") or []]
    ij = os.path.join(run_dir, "ideas.json")
    if os.path.exists(ij):
        it = json.load(open(ij, encoding="utf-8"))
        out["ideas"] = [{k: i.get(k) for k in ("title", "type", "priority", "hypothesis", "metric", "how_to_test")} for i in it.get("ideas") or []]
        out["ideas_md"] = os.path.join(run_dir, "ideas.md")
    apj = os.path.join(run_dir, "ad_patterns.json")
    if os.path.exists(apj):
        apd = json.load(open(apj, encoding="utf-8"))
        out["ad_patterns"] = {"counts": apd.get("counts"), "engine": apd.get("engine"),
                              "findings": [{k: f.get(k) for k in ("kind", "dimension", "value", "heading", "observation", "simulated_note", "next_test")}
                                           for f in apd.get("findings") or []],
                              "note": "real_longevity is observational (still running after 60+ days), not performance; simulated is simulated."}
    return out


# --------------------------------------------------------------------------
# resources: run files, and the dashboard as an MCP Apps UI resource
# --------------------------------------------------------------------------

RUN_RESOURCES = {"dashboard.html": "text/html", "summary.json": "application/json", "market_report.md": "text/markdown",
                 "report.md": "text/markdown", "calibration.json": "application/json", "focus_group.json": "application/json",
                 "ideas.md": "text/markdown", "ad_patterns.md": "text/markdown", "intake.md": "text/markdown",
                 "analytics_audience.md": "text/markdown"}
UI_URI = "ui://market-mirror/dashboard"
UI_MIME = "text/html;profile=mcp-app"          # MCP Apps (ext-apps): hosts render this resource inline
LAST_RUN: Dict[str, str] = {}


def _runs_root() -> str:
    return os.path.join(home(), "mirofish_runs")


def _run_dir(name: str) -> str:
    """A run folder by name; refuses anything that is not a plain folder name under mirofish_runs."""
    if not name or name != os.path.basename(name) or name in (".", "..") or "\\" in name:
        raise ValueError(f"not a run name: {name!r}")
    path = os.path.join(_runs_root(), name)
    if not os.path.isdir(path):
        raise ValueError(f"no run named {name!r}")
    return path


FORECAST_URI = "marketmirror://forecast/ledger"


def _forecast_ledger_path() -> str:
    return os.path.join(_runs_root(), "forecast_ledger.jsonl")


RESOURCE_PAGE_RUNS = 20   # run folders per resources/list page


def _plain_run_name(name: Any) -> bool:
    """Whether a directory name can round-trip as a resources/list cursor."""
    return (
        isinstance(name, str)
        and name not in ("", ".", "..")
        and name == os.path.basename(name)
        and "\\" not in name
    )


def list_resources(cursor: Optional[str] = None) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """One page of resources and the cursor for the next page (None on the last page). Runs are paged in name
    order; the cursor is the name of the last run on the page, so a run that is written or modified between
    pages keeps its place and is neither skipped nor listed twice. The dashboard entry comes on the first page."""
    after = None
    if cursor not in (None, ""):
        if not _plain_run_name(cursor):
            raise ValueError(f"bad cursor: {cursor!r}")
        after = cursor
    out: List[Dict[str, Any]] = []
    if after is None:
        out.append({"uri": UI_URI, "name": "MarketMirror dashboard", "mimeType": UI_MIME,
                    "description": "The dashboard of the run last opened with `results` (else the newest run), as an MCP App."})
        if os.path.isfile(_forecast_ledger_path()):
            out.append({"uri": FORECAST_URI, "name": "forecast_ledger", "mimeType": "text/markdown",
                        "description": "Pre-registered forecasts: every lock and score, misses included (Markdown table)."})
    root = _runs_root()
    names = _run_names(root)
    if after is not None:
        names = [n for n in names if n > after]
    page = names[:RESOURCE_PAGE_RUNS]
    for name in page:
        for f, mime in RUN_RESOURCES.items():
            if os.path.isfile(os.path.join(root, name, f)):
                out.append({"uri": f"marketmirror://runs/{name}/{f}", "name": f"{name}/{f}", "mimeType": mime,
                            "description": f"{f} of run {name} (simulated results)"})
    more = len(names) > len(page)
    return out, (page[-1] if more and page else None)


def _run_names(root: str) -> List[str]:
    if not os.path.isdir(root):
        return []
    return sorted(
        n for n in os.listdir(root)
        if _plain_run_name(n) and os.path.isdir(os.path.join(root, n))
    )


def _newest_run() -> Optional[str]:
    root = _runs_root()
    runs = [n for n in os.listdir(root) if os.path.isfile(os.path.join(root, n, "dashboard.html"))] if os.path.isdir(root) else []
    return max(runs, key=lambda n: os.path.getmtime(os.path.join(root, n, "dashboard.html"))) if runs else None


def read_resource(uri: str) -> Dict[str, Any]:
    if uri == UI_URI:
        run = LAST_RUN.get("run") or _newest_run()
        if not run:
            text = "<!doctype html><meta charset=utf-8><p>No MarketMirror run with a dashboard yet.</p>"
        else:
            with open(os.path.join(_run_dir(run), "dashboard.html"), encoding="utf-8") as f:
                text = f.read()
        return {"contents": [{"uri": uri, "mimeType": UI_MIME, "text": text}]}
    if uri == FORECAST_URI:
        fd, tmp = tempfile.mkstemp(suffix=".md", prefix="forecast_table_")
        os.close(fd)
        try:
            _cli_result(sh(["cli", "forecast", "table", "--ledger", _forecast_ledger_path(), "--out", tmp], timeout=60))
            with open(tmp, encoding="utf-8") as fh:
                text = fh.read()
        finally:
            os.remove(tmp)
        return {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": text}]}
    prefix = "marketmirror://runs/"
    if not uri.startswith(prefix) or uri.count("/") != 4:
        raise ValueError(f"unknown resource: {uri}")
    run, f = uri[len(prefix):].split("/", 1)
    if f not in RUN_RESOURCES:
        raise ValueError(f"not an exposed run file: {f}")
    path = os.path.join(_run_dir(run), f)
    if not os.path.isfile(path):
        raise ValueError(f"{f} does not exist in run {run}")
    with open(path, encoding="utf-8") as fh:
        return {"contents": [{"uri": uri, "mimeType": RUN_RESOURCES[f], "text": fh.read()}]}


# --------------------------------------------------------------------------
# prompts: recipes an agent (or a user's slash menu) can start from
# --------------------------------------------------------------------------

def _arg(name: str, description: str, required: bool = True) -> Dict[str, Any]:
    return {"name": name, "description": description, "required": required}


PROMPTS: Dict[str, Dict[str, Any]] = {
    "test_an_ad": {
        "description": "Test ad copy (and its image or video) on simulated buyers before spending on media.",
        "arguments": [_arg("product", "what is sold, one line"), _arg("ads", "the ad texts, and image/video paths if any"),
                      _arg("audience", "who should see it", False)],
        "text": ("Use MarketMirror to test these ads for {product}.\nAds: {ads}\nAudience: {audience}\n\nRun `doctor`; "
                 "if needed `quickstart` with these answers. Give each creative its real image or video path so the buyers "
                 "see the picture (`creative_check` first for a pre-flight look). Show me the planned personas and the "
                 "estimated cost before any paid step, then run `market_test` with a feed test (seeds 3) and a survey. "
                 "Report each ad's simulated thumb-stop and CTR as directions with their seed ranges, the top objections, "
                 "and the next small real test to run.")},
    "price_check": {
        "description": "Compare price points on simulated buyers, with what is held fixed stated.",
        "arguments": [_arg("product", "what is sold"), _arg("prices", "the price points, e.g. USD 4.99, 7.99, 9.99"),
                      _arg("held_fixed", "what stays the same across prices", False)],
        "text": ("Run a MarketMirror price test for {product} at {prices} with `run_test` (type price, held_fixed: "
                 "{held_fixed}). Before paying, show me the personas and the cost estimate. Report the share who would "
                 "convert at each price as simulated directions (and the shrunk differences), the price objections, and "
                 "say plainly that stated willingness to pay runs optimistic.")},
    "calibrate_with_real_data": {
        "description": "Check a run against real survey answers and get a valid interval and a sample plan.",
        "arguments": [_arg("run", "run name"), _arg("real_csv", "absolute path to real answers (segment, country, gender, age, y)")],
        "text": ("Calibrate MarketMirror run {run} with the real answers in {real_csv} using the `calibrate` tool. Report "
                 "the verdict (trust / correct / walk-away), the PPI++ interval for the audience rate with its "
                 "assumption, what the panel is worth in real answers, and how many more real answers a +-5 point "
                 "interval needs.")},
    "pull_real_results": {
        "description": "Fetch real campaign results from a connected ads, analytics or CRM server and use them as evidence.",
        "arguments": [_arg("source", "meta_ads | google_ads | ga4 | tiktok_ads | hubspot | klaviyo | shopify"),
                      _arg("run", "the MarketMirror run to compare with", False),
                      _arg("period", "date range, e.g. last 30 days", False)],
        "text": ("Using the {source} tools this host already has connected (do not ask me for keys; if none are "
                 "connected, say so and ask me for an export instead), fetch real results for {period}: per ad or campaign "
                 "the impressions, clicks, conversions, spend and currency, with the date range and market. Save them as a "
                 "CSV and normalise it with MarketMirror `actuals_import`, keeping the source. Then compare with run {run} "
                 "through `backtest` (ads) or `holdout_backtest` (independent experiments). Never change the ad account: "
                 "if a winning variant should go live, prepare it as a paused draft only after I approve it explicitly.")},
    "audience_from_analytics": {
        "description": "Build the simulated audience from a connected Google Analytics 4 or PostHog server, then propose a market test.",
        "arguments": [_arg("source", "ga4 | posthog"), _arg("period", "date range, e.g. last 90 days", False)],
        "text": ("Using the {source} tools this host already has connected (do not ask me for keys or tokens; if none is "
                 "connected, say so and ask me for an export instead), read aggregate audience data for {period}. Read "
                 "only: never change the property, project or its settings. For GA4, run one report per breakdown with "
                 "the metrics activeUsers and keyEvents: country and city; country and userAgeBracket; country and "
                 "userGender; country, deviceCategory and sessionDefaultChannelGroup; newVsReturning. For PostHog, run "
                 "HogQL that counts distinct persons by properties.$geoip_country_name, properties.$geoip_city_name, "
                 "properties.$device_type and person.properties.$initial_utm_source over that period. Pass the raw "
                 "responses to MarketMirror `analytics_audience` as `reports` (one per breakdown) with the period. Show me "
                 "analytics_audience.md: the segments, the age and gender shares used for weighting and the caveats (GA4 "
                 "age and gender cover only part of the users; these are visitors, not the whole market). Only then "
                 "propose a `market_test` whose `personas` is the absolute path of the persona spec it wrote, and show me "
                 "the planned people and the estimated cost before any paid step.")},
    "test_figma_frames": {
        "description": "Turn Figma frames into feed-test creatives through a connected Figma server, check them, then propose a market test.",
        "arguments": [_arg("frames", "the Figma frames to test: names or links, one per line"),
                      _arg("platforms", "facebook, instagram, reddit, tiktok, linkedin and/or x", False)],
        "text": ("Using the Figma tools this host already has connected (do not ask me for a Figma token; if no Figma server "
                 "is connected, say so and ask me to export the frames as PNG instead), fetch each of these frames as an "
                 "image (PNG, at most 4 MB):\n{frames}\n\nSave the images in a new scenario folder under the MarketMirror "
                 "home (`scenarios/<name>/`) and write `creatives.json` there with one creative per frame and platform "
                 "({platforms}): id, platform, the image's absolute path as `image`, and the copy that runs around the "
                 "frame in the post as `text`, `headline` and `cta`. Ask me for that copy: the words on the frame stay in "
                 "the image, so never copy them into these fields and never invent copy (each creative needs a text or a "
                 "headline). Never edit the Figma file. `creative_check` makes one vision-model call per creative, so tell "
                 "me how many it will make and wait for my OK, then run it and show me what it found for each frame. Only "
                 "then propose a `market_test` whose `creatives` is the absolute path of that `creatives.json` (seeds 3), "
                 "and show me the planned personas and the estimated cost before any paid step.")},
    "focus_group_after_run": {
        "description": "Hold a moderated focus group with the simulated buyers of a run.",
        "arguments": [_arg("simulation_id", "the run's simulation id"), _arg("questions", "the discussion guide, one per line"),
                      _arg("segment", "only this segment", False)],
        "text": ("Hold a MarketMirror focus group with `ask_buyers` (action focus_group) on simulation {simulation_id}"
                 "{segment_clause}, guide:\n{questions}\n\nReport the themes with their quotes, each person's private "
                 "verdict before and after, and the conformity flag. Present it as qualitative exploration of simulated "
                 "people, and trust the private first answers over the group's apparent agreement.")},
}


def list_prompts() -> List[Dict[str, Any]]:
    return [{"name": n, "description": p["description"], "arguments": p["arguments"]} for n, p in PROMPTS.items()]


def get_prompt(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name not in PROMPTS:
        raise ValueError(f"unknown prompt: {name}")
    p = PROMPTS[name]
    missing = [a["name"] for a in p["arguments"] if a["required"] and not str(args.get(a["name"]) or "").strip()]
    if missing:
        raise ValueError(f"missing arguments: {', '.join(missing)}")
    vals = {a["name"]: str(args.get(a["name"]) or "").strip() for a in p["arguments"]}
    defaults = {"audience": "infer it from the product", "held_fixed": "the product, features, brand and terms",
                "run": "(the newest run)", "period": "the last 30 days", "segment": "",
                "platforms": "the platforms the product's buyers use"}
    vals = {k: v or defaults.get(k, "") for k, v in vals.items()}
    vals["segment_clause"] = f", segment {vals['segment']}" if vals.get("segment") else ""
    return {"description": p["description"],
            "messages": [{"role": "user", "content": {"type": "text", "text": p["text"].format(**vals)}}]}


def list_runs() -> List[Dict[str, Any]]:
    root = os.path.join(home(), "mirofish_runs")
    out = []
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        p = os.path.join(root, name, "summary.json")
        if os.path.exists(p):
            s = json.load(open(p, encoding="utf-8"))
            out.append({"run": name, "title": (s.get("project_name") or name), "decision": (s.get("decision") or {}).get("decision"),
                        "agents": s.get("agents"), "generated_at": s.get("generated_at")})
    return out


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _read_json(path: str) -> Any:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _compare_side(name: str) -> Dict[str, Any]:
    run_dir = _run_dir(name)
    summary = _read_json(os.path.join(run_dir, "summary.json"))
    if not isinstance(summary, dict):
        raise ValueError(f"run {name!r} has no readable summary.json yet")
    mk = summary.get("marketing") if isinstance(summary.get("marketing"), dict) else {}
    overall = mk.get("overall") if isinstance(mk.get("overall"), dict) else {}
    config = _read_json(os.path.join(run_dir, "config.json"))
    people = [p for p in (config or {}).get("persona_index") or [] if isinstance(p, dict) and (p.get("kind") or "persona") == "persona"] \
        if isinstance(config, dict) else []
    rate = lambda s: _num(s.get("expected_convert_yes")) if _num(s.get("expected_convert_yes")) is not None else (_num(s.get("convert_yes")) or 0.0)
    segs = sorted([s for s in mk.get("by_segment") or [] if isinstance(s, dict)], key=rate, reverse=True)
    objections = [o for o in mk.get("objections") or [] if isinstance(o, dict)]
    feed = _read_json(os.path.join(run_dir, "feed_test.json"))
    best_ad = None
    if isinstance(feed, dict):
        per = (feed.get("summary") or {}).get("per_creative") or {}
        names = {c.get("id"): c.get("name") or c.get("id") for c in feed.get("creatives") or [] if isinstance(c, dict)}
        scored = [(k, _num((v or {}).get("expected_ctr"))) for k, v in per.items()]
        scored = [s for s in scored if s[1] is not None]
        if scored:
            cid, ctr = max(scored, key=lambda s: s[1])
            best_ad = {"id": cid, "name": names.get(cid) or cid, "expected_ctr": ctr}
    return {"run": name, "title": summary.get("project_name") or name,
            "decision": (summary.get("decision") or {}).get("decision") if isinstance(summary.get("decision"), dict) else None,
            "people": len(people) or _num(mk.get("people")) or _num(summary.get("agents")),
            "answered": _num(overall.get("n")),
            "would_buy": _num(overall.get("convert_yes")), "maybe": _num(overall.get("convert_maybe")),
            "strongest_audience": {"segment": segs[0].get("key"), "would_buy": rate(segs[0]), "n": segs[0].get("n")} if segs else None,
            "top_objection": {"label": objections[0].get("label"), "share": objections[0].get("share")} if objections else None,
            "best_ad": best_ad}


def compare_runs(runs: List[str]) -> Dict[str, Any]:
    """Two saved runs side by side from their saved files (no model call): decision, people, would buy, maybe,
    strongest audience, top objection, best ad, which side is higher and whether the gap is too close to call."""
    if not isinstance(runs, list) or len(runs) != 2 or not all(isinstance(r, str) and r for r in runs):
        raise ValueError("runs must name exactly two saved runs")
    if runs[0] == runs[1]:
        raise ValueError("choose two different runs")
    a, b = (_compare_side(r) for r in runs)

    def higher(x, y):
        return None if x is None or y is None or x == y else ("a" if x > y else "b")

    ad = lambda s: (s.get("best_ad") or {}).get("expected_ctr")
    gap = None
    if a["would_buy"] is not None and b["would_buy"] is not None:
        diff = abs(a["would_buy"] - b["would_buy"])
        small = int(min(a["answered"] or 0, b["answered"] or 0))
        close = diff < 5 or small < 30
        gap = {"points": round(diff, 1), "smaller_n": small, "too_close_to_call": close,
               "note": (f"The would-buy gap is {diff:.1f} points with {small or 'few'} people in the smaller run: too close "
                        "to call. Check with real people before choosing.") if close else
                       (f"The would-buy gap is {diff:.1f} points. Simulated gaps tend to be larger than real ones, so treat "
                        "it as which way to lean, not by how much.")}
    return {"a": a, "b": b, "higher": {"would_buy": higher(a["would_buy"], b["would_buy"]), "best_ad": higher(ad(a), ad(b))},
            "gap": gap, "simulated": True,
            "note": "Every number is simulated: read which way a difference points, not its size."}


def start_live(run: Optional[str]) -> Dict[str, Any]:
    p = LIVE.get("proc")
    if p and p.poll() is None:
        return {"url": "http://127.0.0.1:5050/", "status": "already running"}
    if run:
        try:
            run_dir = _contained_run(run)
        except ValueError as e:
            return {"error": str(e)}
    args = ["live"] + (["--run-dir", run_dir] if run else [])
    errlog = tempfile.TemporaryFile()
    LIVE["proc"] = subprocess.Popen(["bash", MM, *args], stdout=subprocess.DEVNULL, stderr=errlog)
    time.sleep(1.5)
    if LIVE["proc"].poll() is not None:
        errlog.seek(0)
        detail = errlog.read().decode("utf-8", "replace").strip()[-800:]
        errlog.close()
        return {"error": f"live server exited with code {LIVE['proc'].returncode}" + (f": {detail}" if detail else ""),
                "hint": "Check that port 5050 is free, or stop the process using it, then try again."}
    errlog.close()
    return {"url": "http://127.0.0.1:5050/", "status": "started",
            "hint": "Open the URL in a browser (in the Claude desktop app, the browser pane)."}


def write_config(cfg: Dict[str, Any]) -> str:
    name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(cfg.get("name") or "market_test"))
    d = os.path.join(home(), "scenarios", name)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "market_test.json")
    json.dump(cfg, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return path


TOOLS = [
    {"name": "website_test", "description": "Run prepared synthetic visitors on a real website URL. Actions and screenshots are observed; only supplied DOM checks verify goals. Cart changes are enabled by cart/checkout goals; signup submission requires explicit test data and opt-in. No payments/orders. Background job: poll job_status.",
     "inputSchema": {"type": "object", "properties": {"simulation_id": {"type": "string"},
        "spec": {"type": "object", "properties": {"url": {"type": "string"}, "goal": {"type": "string"},
                 "task": {"type": "string"}, "checks": {"type": "array", "items": {"type": "object"}},
                 "goal_check": {"type": "string"}, "max_personas": {"type": "integer", "minimum": 1, "maximum": 20},
                 "max_steps": {"type": "integer", "minimum": 1, "maximum": 30},
                 "device": {"type": "string", "enum": ["mobile", "desktop"]},
                 "headless": {"type": "boolean"}, "record_video": {"type": "boolean"},
                 "record_trace": {"type": "boolean", "description": "Opt-in raw trace may contain test credentials and network data"},
                 "max_recoveries": {"type": "integer", "minimum": 0, "maximum": 5},
                 "observation_mode": {"type": "string", "enum": ["compact", "full"]},
                 "observation_text_chars": {"type": "integer", "minimum": 1000, "maximum": 10000},
                 "max_model_calls": {"type": "integer", "minimum": 1, "maximum": 600},
                 "max_input_tokens": {"type": "integer", "minimum": 1, "maximum": 100000000},
                 "max_elapsed_s": {"type": "number", "exclusiveMinimum": 0, "maximum": 86400},
                 "loop_limit": {"type": "integer", "minimum": 2, "maximum": 10},
                 "allow_cart": {"type": "boolean"}, "allow_signup_submit": {"type": "boolean"},
                 "test_data": {"type": "object", "description": "Owned test identity only. Multiple signup visitors need an email template containing {visitor}. Never provider API keys."}}, "required": ["url"]},
        "out": {"type": "string"}}, "required": ["simulation_id", "spec"]}},
    {"name": "provider_setup", "description": "List provider choices and official key guides, inspect masked local settings, configure a local model or an existing key environment variable, or discover available models. Never paste an API key into tool arguments. ChatGPT/CLI login choices return local login commands.",
     "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["list", "status", "configure", "check"]},
                       "provider": {"type": "string", "enum": ["ollama", "lmstudio", "anthropic", "openai", "compatible", "siwc", "codex", "claude"]},
                       "model": {"type": "string"}, "base_url": {"type": "string"}, "key_env": {"type": "string", "description": "Environment variable NAME only; never the key itself"}}, "required": ["action"]}},
    {"name": "doctor", "description": "Check MarketMirror: engine installed, Python deps, API key configured (never shown), backend running.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "setup", "description": "Install or update the MarketMirror engine (git clone + uv sync). Background job; poll job_status. Needs git and uv.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "start_backend", "description": "Start the MarketMirror backend (port 5001). Configure an API-key, eligible ChatGPT sign-in, local CLI gateway, or local-model provider first.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "market_test", "description": (
        "All-in-one market test. Config keys: name, title, seeds (absolute paths to documents), requirement (text), "
        "personas (persona spec object or absolute path) or auto_personas (int), analytics {files (absolute paths) or rows, "
        "people, segment_by, population_only} (build the audience from GA4 / PostHog data, see analytics_audience), creatives (feed-test object with creatives, "
        "landing, benchmarks), seeds_n (int, repeat the feed test with N seeds and report ranges), rounds (int), herding_probe {share, seed} "
        "(opt-in; it changes the run: a neutral account gives a random share of each round's persona posts one early vote, "
        "so the Social feed can measure pile-ons), survey {offer, goal, messages (list), split, pricing}, panel {analysts, brief}, "
        "report (bool), simulation_id (reuse), approve_spend (bool), max_spend_usd (number: a hard cap in US dollars, "
        "estimated from token usage; no new model call starts once it is reached and partial results are kept). Without approve_spend it stops after creating the "
        "personas so you can show them to the user; then call again with simulation_id and approve_spend true. When the "
        "client supports elicitation, the user is asked instead (planned people and a rough cost) and the answer decides. "
        "Background job (a task for clients that negotiate tasks)."),
     "inputSchema": {"type": "object", "properties": {"config": {"type": "object"}}, "required": ["config"]}},
    {"name": "job_status", "description": "Status, log tail and final result of a background job.",
     "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]}},
    {"name": "results", "_meta": {"ui": {"resourceUri": UI_URI}, "ui/resourceUri": UI_URI},
     "description": "Key results of a run: decision, verdicts, segments, objections, messages, pricing, feed-test metrics, ROI projections, files. Hosts with MCP Apps also show the run's dashboard inline (resource ui://market-mirror/dashboard).",
     "inputSchema": {"type": "object", "properties": {"run": {"type": "string", "description": "run name under mirofish_runs (or the absolute path of a run folder there)"}}, "required": ["run"]}},
    {"name": "list_runs", "description": "List previous runs with their decision.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "compare_runs", "description": "Two saved runs side by side from their saved files, no model call: decision, simulated people, would buy, maybe, strongest audience, top objection, best ad, which side is higher and whether the would-buy gap is too close to call. Every number is simulated.",
     "inputSchema": {"type": "object", "properties": {"runs": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 2,
                                                               "description": "two run names under mirofish_runs"}}, "required": ["runs"]}},
    {"name": "start_live", "description": "Serve the live dashboard at http://127.0.0.1:5050/ (newest run, or a given run).",
     "inputSchema": {"type": "object", "properties": {"run": {"type": "string"}}}},
    {"name": "ads_import", "description": "Turn a Meta/Google Ads export (CSV or JSON, absolute path) into a seed Markdown file plus benchmarks JSON.",
     "inputSchema": {"type": "object", "properties": {"file": {"type": "string"}, "out": {"type": "string", "description": "absolute path of the seed .md to write"}}, "required": ["file", "out"]}},
    {"name": "campaign_plan", "description": "Save an evidence-led campaign plan and runnable test specs from a profile or existing project. No campaign is sent.",
     "inputSchema": {"type": "object", "properties": {"profile": {"type": "object"}, "profile_file": {"type": "string"},
                     "project": {"type": "string"}, "research": {"type": "object"}, "research_file": {"type": "string"},
                     "goal": {"type": "string"}, "budget": {"type": "object"}, "channels": {"type": "array", "items": {"type": "string"}},
                     "out": {"type": "string"}}, "required": ["goal", "budget"]}},
    {"name": "actuals_import", "description": "Normalize a local ads, email, website, CRM or survey CSV/JSON export, retaining provenance and row-level validation errors.",
     "inputSchema": {"type": "object", "properties": {"file": {"type": "string"}, "source_type": {"type": "string", "enum": ["ads", "email", "website", "crm", "survey"]},
                     "mapping": {"type": "object", "additionalProperties": {"type": "string"}}, "source": {"type": "string"},
                     "market": {"type": "string"}, "date": {"type": "string"}, "quality": {"type": "string"},
                     "out": {"type": "string"}}, "required": ["file", "source_type"]}},
    {"name": "holdout_backtest", "description": "Evaluate independent held-out real experiments against a training-mean no-persona baseline.",
     "inputSchema": {"type": "object", "properties": {"pairs": {"type": "array", "items": {"type": "object"}},
                     "out": {"type": "string"}}, "required": ["pairs"]}},
    {"name": "backtest", "description": "Score a run's feed test against real ad results (from ads_import): rank correlation, winner match, calibration.",
     "inputSchema": {"type": "object", "properties": {"run": {"type": "string"}, "actuals": {"type": "string"}, "map": {"type": "array", "items": {"type": "string"}}}, "required": ["run", "actuals"]}},
    {"name": "understand", "description": (
        "Step one for any product: read the user's documents (absolute paths to .md/.txt), a landing page URL and/or an ads "
        "export into one product profile (what it is, for whom, pricing, offer, proofs, differentiators, competitors, channels, "
        "likely objections, brand voice, KPIs, unknowns). Every later step uses it. Synchronous, one Claude call. Writes "
        "product_profile.json; pass `project` instead of docs to profile an existing project (also seeds the market map before "
        "the graph build)."),
     "inputSchema": {"type": "object", "properties": {"docs": {"type": "array", "items": {"type": "string"}}, "url": {"type": "string"},
                                                      "ads_file": {"type": "string"}, "project": {"type": "string"}, "name": {"type": "string"},
                                                      "out": {"type": "string"}}}},
    {"name": "quickstart", "description": (
        "Easiest start. Answer a few questions and get a ready scenario folder (brief, personas, two template captions per "
        "platform, messages, launch calendar, pitch) plus the simulated people (stops before any paid rounds). Keys: brand, "
        "product (what, for whom, price), buyers (who and where), platforms (comma list), tests (ads, messages, price, launch, "
        "pitch), budget ('300 USD'), size (small|medium|large), past_ads (absolute path, optional), docs (paths, optional). "
        "Background job; poll job_status. The result names the files to edit and the exact next command."),
     "inputSchema": {"type": "object", "properties": {"answers": {"type": "object"}, "no_run": {"type": "boolean"},
                                                      "from_docs": {"type": "array", "items": {"type": "string"}, "description": "documents to understand first; prefills the answers"},
                                                      "url": {"type": "string"}}, "required": ["answers"]}},
    {"name": "pitch", "description": (
        "Sales rehearsal: pitch a script to every simulated buyer of a simulation (its environment must be alive: run market_test "
        "with rounds first, or start it), collect objections and the questions they ask back, then answer with rebuttals "
        "({objection_type: text, '*': generic}). Scores the pitch, each rebuttal, and every person (lead score). Background job."),
     "inputSchema": {"type": "object", "properties": {"simulation_id": {"type": "string"}, "run": {"type": "string"},
                                                      "script": {"type": "string"}, "rebuttals": {"type": "object"},
                                                      "product": {"type": "string"}, "channel": {"type": "string"},
                                                      "segment": {"type": "string"}}, "required": ["simulation_id", "script"]}},
    {"name": "ideas", "description": (
        "Next test ideas from real data: pass ad rows you fetched from a connected ads tool (Meta/Google/TikTok: name, campaign, "
        "spend, impressions, clicks, conversions, country...) and/or an export file path, plus a previous run (its objections, "
        "audiences and decision). Returns prioritised experiments, each citing its evidence, with the MarketMirror config to "
        "simulate it first. Writes ideas.json/.md into the run folder and adds a 'Test ideas' section to the dashboard."),
     "inputSchema": {"type": "object", "properties": {"rows": {"type": "array", "items": {"type": "object"}}, "ads_file": {"type": "string"},
                                                      "run": {"type": "string"}, "brand": {"type": "string"}, "brief": {"type": "string"},
                                                      "n": {"type": "integer"}}}},
    {"name": "ad_patterns", "description": (
        "Label a library of real ads (yours or competitors': Meta Ad Library / scraper JSON, an ad-account export, a sheet, "
        "or rows you fetched) on seven creative dimensions (format, hook, angle, offer, proof, objection, CTA) and find "
        "the patterns: which labels stay in market 60+ days (observational, NOT performance), real CTR/CPA per label when "
        "the rows carry metrics, and, with a run, the run's feed-test creatives on the same labels (marked simulated). "
        "engine: auto (Jev when configured, else the chat model), llm, jev, or supplied (labels already in the rows; "
        "offline, no backend). Writes ad_patterns.json/.md/.csv and adds an 'Ad patterns' dashboard section. Background job. "
        "Use real ad data only with the owner's permission."),
     "inputSchema": {"type": "object", "properties": {"ads_file": {"type": "string", "description": "absolute path to CSV/JSON of ads"},
                                                      "rows": {"type": "array", "items": {"type": "object"}},
                                                      "run": {"type": "string"}, "engine": {"type": "string", "enum": ["auto", "llm", "jev", "supplied"]},
                                                      "brand": {"type": "string"}, "now": {"type": "string", "description": "collection date YYYY-MM-DD"},
                                                      "max_ads": {"type": "integer"}, "out": {"type": "string"},
                                                      "vision": {"type": "boolean", "description": "describe rows' image/video first (backend)"}}}},
    {"name": "creative_check", "description": (
        "Pre-flight look at real ad creatives before any simulated buyer sees them: what each image or video (keyframes via "
        "ffmpeg) shows, the words on it, whether brand and call to action are visible, what a one-second scroller takes away, "
        "platform checks (text density, brand early, legibility, safe zones, captions) and the measured aspect ratio. "
        "creatives: [{id, platform, image|video (absolute path or https URL), text?, headline?, cta?}]. Needs the backend and a "
        "vision-capable model. A model's reading plus measured facts, not an attention or recall score. In market_test, "
        "creatives with image/video are seen by the buyers too ('vision': describe|direct|off). Background job."),
     "inputSchema": {"type": "object", "properties": {"creatives": {"type": "array", "items": {"type": "object"}},
                                                      "out": {"type": "string"}}, "required": ["creatives"]}},
    {"name": "attention_map", "description": (
        "Optional add-on, off unless the owner set MM_SALIENCY_URL (their own saliency sidecar running UNISAL, Apache-2.0, "
        "or TranSalNet, MIT; backend/saliency_sidecar/README.md). Sends each ad image to that sidecar and saves a "
        "predicted attention heatmap PNG per ad, the share of predicted attention inside the logo, product and CTA boxes "
        "(from each creative's aoi {logo: [x, y, w, h], ...} as fractions of the image, or from an earlier "
        "creative_check.json's vision boxes), each box's area and lift, and a 3x3 grid with the peak. Writes "
        "attention_map.json (model and license named) inside mirofish_runs. It predicts where eyes land in the first "
        "seconds: never report it as attention over time, liking or buying. creative_check adds the same block "
        "automatically when the sidecar is set. No model-provider calls; images leave this computer only when the "
        "sidecar URL is not local."),
     "inputSchema": {"type": "object", "properties": {
         "creatives": {"type": "array", "minItems": 1, "maxItems": 20, "items": {"type": "object"},
                       "description": "[{id, image (absolute path), aoi?}]"},
         "check": {"type": "string", "description": "absolute path of an earlier creative_check.json (vision boxes)"},
         "run": {"type": "string", "description": "run under mirofish_runs to write into"},
         "out": {"type": "string", "description": "absolute .json path inside mirofish_runs"}},
         "required": ["creatives"]}},
    {"name": "brain_response", "description": (
        "Opt-in research view, off unless the owner set MM_BRAIN_RESPONSE_URL (their own TRIBE v2 sidecar: free Colab "
        "T4, local GPU or private Hugging Face Space; docs/brain-response.md). Sends each ad's video, audio or caption "
        "to that sidecar and saves the predicted brain response of an average viewer, second by second (visual, "
        "hearing and language areas, whole cortex, z-scored within the clip) as brain_response.json, with one plain "
        "line per ad and a dashboard chart under the feed test. Image-only ads are skipped (TRIBE has no image input). "
        "Meta's TRIBE v2 is a research model under a noncommercial license (CC BY-NC 4.0). It predicts brain activity, "
        "not attention, feelings, memory or buying, and is not validated for ads: never report it as a score, and it "
        "never changes the simulated numbers. creatives: [{id, video|audio (absolute local path), text?, headline?}] "
        "(default: the run's feed-test ads). market_test runs it after the feed test with 'brain_response': true. "
        "Sends the media to the owner's sidecar; no model-provider calls. Background job."),
     "inputSchema": {"type": "object", "properties": {
         "run": {"type": "string", "description": "run name under mirofish_runs/ or an absolute run folder"},
         "creatives": {"type": "array", "items": {"type": "object"}}}, "required": ["run"]}},
    {"name": "analytics_audience", "description": (
        "Build the simulated audience from the owner's web analytics: Google Analytics 4 or PostHog. Give absolute paths "
        "to exports (GA4 UI CSV or Data API runReport JSON; PostHog HogQL results, persons or events export), or the rows "
        "or report responses you fetched through the host's GA4 or PostHog MCP server (read-only). Writes a persona spec "
        "with one segment per top country (or channel) sized by share of users, with real cities, age range, share of "
        "women and what the visitors did in its notes, plus per-country age/gender shares that weight the people; and "
        "analytics_audience.md. Only known aggregate columns are read (emails or names in an export are ignored), "
        "nothing missing is invented, offline and no model call. Show the owner analytics_audience.md, then use the spec "
        "as market_test personas."),
     "inputSchema": {"type": "object", "properties": {
         "files": {"type": "array", "items": {"type": "string"}},
         "rows": {"type": "array", "items": {"type": "object"}, "description": "aggregate or per-person rows"},
         "reports": {"type": "array", "items": {"type": "object"},
                     "description": "raw GA4 runReport responses or PostHog {columns, results} query results, one per breakdown"},
         "out": {"type": "string", "description": "persona spec path to write (absolute)"},
         "base": {"type": "string", "description": "persona spec to start from (the owner's own segments)"},
         "people": {"type": "integer"}, "segment_by": {"type": "string", "enum": ["country", "channel"]},
         "min_share": {"type": "number"}, "max_segments": {"type": "integer"}, "role": {"type": "string"},
         "period": {"type": "string"}, "map": {"type": "object", "additionalProperties": {"type": "string"}},
         "population_only": {"type": "boolean"}, "replace": {"type": "boolean"}}}},
    {"name": "intake", "description": (
        "Turn the owner's own customer material into grounded personas: call or interview transcripts, review exports, NPS / survey "
        "verbatims, CRM or support notes (absolute paths: CSV, TSV, JSON, JSONL, txt, md, vtt, srt), or rows you fetched from a "
        "connected CRM. Emails, phone and card numbers, links, @handles and names from name columns are removed before any model "
        "call; quotes stay verbatim (a quote not in the source is dropped) and nothing unstated is invented. Writes a persona spec "
        "with real_profiles (marked 'Grounded' in the dashboard) that market_test takes as its personas; synthetic people fill the "
        "rest of the audience. engine: llm (backend) or supplied (offline, no model). Use customer data only with the owner's "
        "permission and show them intake.md before running. Background job."),
     "inputSchema": {"type": "object", "properties": {"files": {"type": "array", "items": {"type": "string"}},
                                                      "rows": {"type": "array", "items": {"type": "object"}},
                                                      "out": {"type": "string", "description": "persona spec path to write (absolute)"},
                                                      "base": {"type": "string", "description": "persona spec to start from"},
                                                      "engine": {"type": "string", "enum": ["llm", "supplied"]},
                                                      "context": {"type": "string"}, "segment_field": {"type": "string"},
                                                      "id_field": {"type": "string"}, "text_field": {"type": "string"},
                                                      "segment": {"type": "string"}, "max_people": {"type": "integer"}}}},
    {"name": "twins", "description": (
        "One simulated twin per real customer, with held-out accuracy (twin mode of intake). Give a survey or CRM export "
        "with one row per person (absolute path: CSV, TSV, JSON or JSONL). Hold back some questions (holdout_questions, "
        "e.g. ['Q3', 'Q7'], or a random share with holdout, e.g. 0.3): each row becomes one persona grounded only in "
        "that person's other answers, and the twin answers the held-back questions. The held-back answers never go to "
        "the model. Reports per person and overall: exact match for choices, mean absolute error for scales, a 95% "
        "bootstrap interval over people, the n, the real-majority baseline and every miss; with simulation_id, plain "
        "personas from that run answer the same questions for comparison. Writes twins.json, twins.md, "
        "twins_split.json and a persona spec with the twins (real_profiles) inside mirofish_runs. Contact details are "
        "removed first. Model calls: one per twin (and per plain persona). Use customer data only with the owner's "
        "permission. Background job."),
     "inputSchema": {"type": "object", "properties": {
         "files": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 5},
         "holdout_questions": {"type": "array", "items": {"type": "string"}},
         "holdout": {"type": "number", "description": "share of scorable questions to hold out at random (0-1)"},
         "seed": {"type": "integer"}, "id_field": {"type": "string"}, "segment_field": {"type": "string"},
         "max_people": {"type": "integer"},
         "simulation_id": {"type": "string", "description": "a prepared run whose plain personas answer too"},
         "plain_people": {"type": "integer"}, "segment": {"type": "string"},
         "base": {"type": "string", "description": "persona spec to start from (absolute path)"},
         "out": {"type": "string", "description": "persona spec to write (absolute .json inside mirofish_runs)"}},
         "required": ["files"]}},
    {"name": "ask_buyers", "description": (
        "Talk to the simulated buyers after a run, no live simulation needed. action 'ask': one person (agent_id from "
        "results/profiles) answers a message, with optional history. action 'focus_group': 2-8 saved people (taken in turn "
        "from each segment, or one segment, or agent_ids) give a private verdict, discuss the guide questions with a "
        "moderator, then give a private verdict again; returns themes with checked quotes, the before/after shift and a "
        "conformity flag, saves focus_group.json and adds a dashboard section (background job). Simulated people: "
        "qualitative exploration, not real buyers."),
     "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["ask", "focus_group"]},
                                                      "simulation_id": {"type": "string"}, "agent_id": {"type": "integer"},
                                                      "message": {"type": "string"},
                                                      "history": {"type": "array", "items": {"type": "object"}},
                                                      "guide": {"type": "array", "items": {"type": "string"}},
                                                      "people": {"type": "integer"}, "segment": {"type": "string"},
                                                      "offer": {"type": "string"}, "goal": {"type": "string"},
                                                      "run": {"type": "string"}},
                     "required": ["action", "simulation_id"]}},
    {"name": "push_context", "description": (
        "While a simulation is running (or before it starts), push what people are saying today into every persona card from the next "
        "round on: a news item, a competitor's move, a real thread you just read with your browser, a price change. Each update is "
        "one or two sentences; the runner re-reads the file every round. Use it to ground the rounds in live reality."),
     "inputSchema": {"type": "object", "properties": {"simulation_id": {"type": "string"}, "text": {"type": "string"}, "round": {"type": "integer"},
                                                      "source": {"type": "string"}}, "required": ["simulation_id", "text"]}},
    {"name": "research", "description": (
        "What real people say about a product, category or competitor, from public keyless sources: Hacker News stories and "
        "comments, App Store listings and recent reviews for a country storefront (in, ph, ke, us...), Reddit public search when "
        "it answers (it often blocks non-browser clients; the result says so, then use your own browser tools and add what you find "
        "as seed files), and any page URLs. Writes research.md (themes with quotes and links), research.json and voices.json (short "
        "real quotes the personas and feeds draw on) under scenarios/<query>/research. Run it before planning personas."),
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "sources": {"type": "string"}, "country": {"type": "string"},
                                                      "subreddits": {"type": "array", "items": {"type": "string"}}, "urls": {"type": "array", "items": {"type": "string"}},
                                                      "out": {"type": "string"}}, "required": ["query"]}},
    {"name": "predict", "description": (
        "Predictions with intervals for a run: CTR per ad, cost per lead, would-convert overall and per audience, email click rates, "
        "each scaled by the real-vs-simulated results stored so far (from backtest and calibrate) and labelled with its basis "
        "('calibrated on N real results' or 'uncalibrated prior'); optional targets (e.g. {ctr: 2, cpl: 10}) give a probability of "
        "success. Also a 30/60/90-day adoption forecast from the best ad, its landing conversion and the word of mouth seen in the rounds."),
     "inputSchema": {"type": "object", "properties": {"run": {"type": "string"}, "brand": {"type": "string"}, "targets": {"type": "object"},
                                                      "spend": {"type": "number"}, "days": {"type": "integer"}}, "required": ["run"]}},
    {"name": "study", "description": (
        "Several scenarios x several seeds on the same simulated people, one defended conclusion. spec: {name, base (a market_test "
        "config object: creatives, survey, pitch, emails, rounds...), simulation_id (the people to reuse), scenarios: [{name, overrides}], "
        "seeds: [1,2,3], steps: [feed_test, rounds, survey, pitch, email_test]}. Writes study_summary.json (per-scenario mean, spread and "
        "95% interval of every metric, deltas, winner stability, decision agreement matrix, conclusion with confidence), study_report.md "
        "and study.html under mirofish_runs/<name>/. Finished cells are reused on rerun. Background job."),
     "inputSchema": {"type": "object", "properties": {"spec": {"type": "object"}, "out": {"type": "string"}}, "required": ["spec"]}},
    {"name": "run_test", "description": (
        "Test anything from one spec on a prepared simulation: type = ad | message | price | offer | positioning | naming | landing | "
        "launch | pitch | email | creator_post | channel_mix | maxdiff (variants = claims or features to rank) | conjoint "
        "(attributes {name: [levels]}, price_attribute?, held_fixed?) | gabor_granger (variants = prices) | five_second | "
        "first_click | preference (variants = page screenshots; page_test explains them); variants = the things to compare (ad creatives, message lines, prices, "
        "offer wordings, names, landing pages, launch posts with rounds, pitch scripts, emails); audience {segments, countries}; "
        "metric (default per type); budget {amount, cpm, currency}; rounds (launch). Returns one result shape for every type: each "
        "variant's metric with a 95% margin, the winner, the lift, whether it is clear or a tie, and how to read it. Background job."),
     "inputSchema": {"type": "object", "properties": {"simulation_id": {"type": "string"}, "spec": {"type": "object"}, "brand": {"type": "string"},
                                                      "run": {"type": "string"}}, "required": ["simulation_id", "spec"]}},
    {"name": "page_test", "description": (
        "Page tests on simulated people, from page screenshots (one vision-model call per person, so it costs money: "
        "show the owner the plan first). kind five_second: each person sees one page 'for five seconds', then says from "
        "memory what it offers, who it is for and what to do next; recall is scored against key_points (or the brief). "
        "kind first_click: each person names where they would click first for `task`, as an element and a region of a "
        "3x3 grid; answers add up to a heat grid, and a page with target cells gets the share that hit them. kind "
        "preference: exactly two pages, shown in a random order per person (saved), a pick with reasons and a Wilson "
        "interval, plus an order check. pages: [{id, name, image (absolute path or https URL), key_points?, target?}]. "
        "Writes experiment_result.json, page_<kind>.json, page_<kind>_plan.csv (the same test block by block to set "
        "up in Lyssna or Maze) and page_<kind>_answers.csv into the run folder, and a dashboard block. Every result is "
        "simulated: a cheap screen before a real panel. Needs a prepared simulation and a vision-capable API model. "
        "Background job."),
     "inputSchema": {"type": "object", "properties": {
         "simulation_id": {"type": "string"},
         "kind": {"type": "string", "enum": ["five_second", "first_click", "preference"]},
         "pages": {"type": "array", "minItems": 1, "maxItems": 6, "items": {"type": "object"}},
         "task": {"type": "string", "description": "first_click: what people try to do"},
         "question": {"type": "string", "description": "preference: the question asked (default: which would you rather use)"},
         "key_points": {"type": "array", "items": {"type": "string"}, "description": "five_second: what the page must get across"},
         "brief": {"type": "string", "description": "five_second: brief whose sentences become key points when key_points is missing"},
         "target": {"type": "array", "items": {"type": "string"}, "description": "first_click: target cells, e.g. top-right"},
         "seconds": {"type": "integer"}, "people": {"type": "integer"}, "name": {"type": "string"},
         "run": {"type": "string", "description": "run folder under mirofish_runs to write into (default mirofish_runs/page_tests/...)"}},
         "required": ["simulation_id", "kind", "pages"]}},
    {"name": "email_test", "description": (
        "Email campaign test on the simulated people's inboxes: pass emails [{id, from_name, subject, preheader, body, cta, "
        "send_time (morning|midday|evening|night), segments?, sequence?: [{delay_days, subject, body}]}] plus optional list_size and "
        "benchmarks {cost_per_send, lead_value, close_rate, deal_value}. Each person gets a realistic inbox for the day; an "
        "attention gate decides opens, Claude decides skim/read/click/reply/unsubscribe/spam with honest odds. Returns open, click, "
        "click-to-open, unsubscribe and spam rates per variant and audience, subject-line ranking, sequence funnel, projection from "
        "list size to leads and revenue, spam-word warnings. Needs a prepared simulation (simulation_id). Background job."),
     "inputSchema": {"type": "object", "properties": {"simulation_id": {"type": "string"}, "run": {"type": "string"},
                                                      "emails": {"type": "array", "items": {"type": "object"}}, "list_size": {"type": "integer"},
                                                      "benchmarks": {"type": "object"}}, "required": ["simulation_id", "emails"]}},
    {"name": "calibrate", "description": (
        "Check a run's simulated survey against real answers (absolute path to a CSV with segment,country,gender,age,y where y is "
        "yes/maybe/no or 0-1; 50-300 rows is enough): covariate overlap, per-audience calibration, a trust / correct / walk-away "
        "verdict, an AIPW-corrected rate, a PPI++ interval and a spread check: are the simulated answers, and the gaps between "
        "audiences, as varied as the real ones? When it says 'too alike', report differences between simulated people and "
        "audiences as understated. Answers that built the personas never count: people on the persona-building side of a "
        "real_split (real_split.json next to the CSV, or `split`) are left out, that side's own file is refused, and a CSV that "
        "also built the run's grounded personas is flagged. It also plans where to collect the next real answers (`budget`, "
        "default: what a +-5 point interval needs): more where the panel predicts least. Writes calibration.json into "
        "the run folder."),
     "inputSchema": {"type": "object", "properties": {"run": {"type": "string"}, "real_csv": {"type": "string"},
                                                      "field": {"type": "string"}, "by": {"type": "string"},
                                                      "map": {"type": "array", "items": {"type": "string"}},
                                                      "budget": {"type": "integer", "minimum": 0,
                                                                 "description": "how many more real answers can be collected; the result says which audiences they should come from"},
                                                      "split": {"type": "string", "description": "absolute path of real_split.json"}},
                     "required": ["run", "real_csv"]}},
    {"name": "real_split", "description": (
        "Before using real answers or customer records, decide how many build personas (intake) and how many are held out to "
        "check the panel (calibrate): real answers cannot do both, because the check needs answers the panel never saw. Shows "
        "the check's interval width at each split (sharper with `run`, a run that already has calibration.json), recommends "
        "one (20% to personas by default, all of them when there are too few), and splits the CSV by person and segment into "
        "<name>_conditioning.csv and <name>_holdout.csv plus real_split.json (ids stored as salted hashes) and real_split.md. "
        "Offline, no model. Pass the conditioning file to intake and the holdout file to calibrate."),
     "inputSchema": {"type": "object", "properties": {
         "real_csv": {"type": "string", "description": "absolute path of the CSV"},
         "share": {"type": "string", "description": "auto (default) or a share of people for persona building, 0-0.9"},
         "id_field": {"type": "string"}, "segment_field": {"type": "string"},
         "run": {"type": "string", "description": "a run with calibration.json, to use its panel correlation"},
         "halfwidth": {"type": "number"}, "out_dir": {"type": "string"}}, "required": ["real_csv"]}},
    {"name": "ab_test", "description": (
        "Real A/B tests (offline, no model calls). action=analyze reads the owner's real results (absolute path to a CSV "
        "or JSON: aggregate rows {variant, visitors, conversions}, per-user rows {variant, converted, value?, pre_value?} "
        "or per-user ratio rows {variant, user_id, clicks, impressions}) and writes abtest.json and abtest.md: rates with "
        "intervals, lift, p-values corrected across arms (holm or bh), P(beats control) and expected loss, a sample "
        "ratio check (p < 0.001: can't trust the result), optional always-valid sequential p-values for peeking, Welch "
        "and CUPED on revenue per user, guardrails, exploratory segments, and a verdict (ship / keep running, need about "
        "N more per arm / inconclusive / no real difference) with what the result does not show. action=plan sizes a test from a "
        "baseline and a lift, or from a run's simulated split test (`run`): the shrunk simulated lift and half of it "
        "(simulated gaps run 2-4x larger than real ones); call that effect simulated and a planning assumption. "
        "action=score checks a run's simulated winner against a real abtest.json and appends the score to the forecast "
        "ledger; pass map when the real names don't match the simulated arms one to one. Report analyze results as real; report plan-from-run and score inputs as simulated. "
        "Options: `covariate` (a per-user column such as pred_rate, or the absolute path of a {segment: rate} map) and "
        "`covariate_run` (the run it came from; alone, its simulated rate per segment is joined by segment) apply CUPAC "
        "and report the variance cut; say the covariate is simulated. `looks` with `look` reads the test against a "
        "group sequential boundary (spending obf or pocock, or ld-obf / ld-pocock when looks drift); `looks` on plan "
        "gives the boundaries per look and the inflated maximum sample size. Guardrails take a non-inferiority margin: "
        "refunds:0.5pp:lower or retention:-2%:higher; the verdict ships only when the primary metric wins and every "
        "guardrail passes. action=guardrail_check (`run`) reads the run's real abtest.json and says whether a failed "
        "guardrail holds the run's go / iterate / no-go decision back; when it does, the dashboard and the market "
        "report never say go and name the guardrail."),
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["analyze", "plan", "score", "guardrail_check"]},
         "data": {"type": "string", "description": "analyze: absolute path of the results CSV or JSON"},
         "control": {"type": "string"}, "split": {"type": "string", "description": "analyze: planned split, e.g. 50,50"},
         "metric": {"type": "string"}, "exposure": {"type": "string"},
         "guardrails": {"type": "array", "items": {"type": "string"}, "description": "e.g. refunds, retention:higher"},
         "sequential": {"type": "boolean"}, "correction": {"type": "string", "enum": ["holm", "bh"]},
         "segment_field": {"type": "string"}, "seed": {"type": "integer"},
         "covariate": {"type": "string", "description": "analyze: CUPAC covariate column, or absolute path of a {segment: rate} map"},
         "covariate_run": {"type": "string", "description": "analyze: run name the covariate came from"},
         "look": {"type": "integer", "minimum": 1}, "looks": {"type": "integer", "minimum": 2, "maximum": 10},
         "spending": {"type": "string", "enum": ["obf", "pocock", "ld-obf", "ld-pocock"]},
         "fractions": {"type": "string", "description": "information fraction per look, e.g. 0.3,0.6,1"},
         "baseline": {"type": "number", "description": "plan: real baseline rate, 0.03 = 3%"},
         "mde_rel": {"type": "number"}, "mde_abs": {"type": "number"}, "arms": {"type": "integer"},
         "daily": {"type": "number", "description": "plan: daily traffic across all arms"},
         "run": {"type": "string", "description": "plan / score: a run with a simulated split test"},
         "real": {"type": "string", "description": "score: absolute path of abtest.json"},
         "map": {"type": "string", "description": "score: real=simulated arm pairs, e.g. A=#1,B=#2"},
         "out": {"type": "string", "description": "analyze: absolute path for abtest.json (default next to data, or in run)"}},
         "required": ["action"]}},
    {"name": "experiment_sync", "description": (
        "Close the sim-to-real loop with a real experiment platform. Pulls one GrowthBook or PostHog experiment's "
        "per-variant exposures and conversions with read-only GETs (GrowthBook GET /v1/experiments/{id}/results; "
        "PostHog GET /api/projects/{project}/experiments/{id}/metrics_recalculation/latest/), analyses them like "
        "ab_test analyze into the run's abtest.json and abtest.md, and with `map` (real=simulated arm pairs, e.g. "
        "control=#1,test=#2) scores the run's simulated split test and appends the score to the forecast ledger, "
        "naming the platform and experiment. Writes experiment_sync.json (map, rows, where they came from) into the "
        "run. The key comes from GROWTHBOOK_API_KEY or POSTHOG_API_KEY in the server's environment, never from the "
        "arguments, and is never saved. It is sent only to the platform's own API host, or to a self-hosted host the "
        "owner set on the server (GROWTHBOOK_API_URL, POSTHOG_HOST); the host is not a tool argument. No write call "
        "is made to either platform. Report the numbers as real and the split it is scored against as simulated."),
     "inputSchema": {"type": "object", "properties": {
         "platform": {"type": "string", "enum": ["growthbook", "posthog"]},
         "experiment": {"type": "string", "description": "the experiment id on that platform"},
         "run": {"type": "string", "description": "run name under mirofish_runs (or its absolute path)"},
         "project": {"type": "string", "description": "posthog: project id (default POSTHOG_PROJECT_ID)"},
         "metric": {"type": "string", "description": "metric id, uuid or name (default the first metric)"},
         "guardrails": {"type": "array", "items": {"type": "string"},
                        "description": "guardrail metric ids or names, optionally with a margin: refunds:0.5pp:lower"},
         "control": {"type": "string"},
         "map": {"type": "string", "description": "real=simulated arm pairs, e.g. control=#1,test=#2"}},
         "required": ["platform", "experiment", "run"]}},
    {"name": "mmm", "description": (
        "MMM bridge (offline, no model calls, nothing simulated). action=export_priors turns a verified real lift test "
        "(absolute path of an abtest.json from ab_test analyze) into a Google Meridian ROI prior for one channel: "
        "incremental conversions with a 95% interval, ROI = incremental value / spend, and a LogNormal (mu, sigma) "
        "fitted like Meridian's lognormal_dist_from_range; it refuses an untrusted test and a non-significant one "
        "unless allow_null. Writes priors.json/.md (one entry per channel, with the Meridian code) next to the "
        "abtest.json when that is inside mirofish_runs, else into mirofish_runs. action=import_curves reads the team's "
        "MMM response curves (absolute path of a JSON or CSV: Hill ec, slope, max_response with geometric adstock "
        "decay, or spend -> response points per channel) into mirofish_runs/mmm_curves.json. action=budget splits "
        "`total` per period across those channels by greedy marginal return and writes mmm_budget.json/.md. Say the "
        "budget comes from the imported MMM, not the simulation, and quote the prior's interval."),
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["export_priors", "import_curves", "budget"]},
         "abtest": {"type": "string", "description": "export_priors: absolute path of abtest.json"},
         "channel": {"type": "string"}, "spend": {"type": "number"},
         "value_per_conversion": {"type": "number"}, "variant": {"type": "string"},
         "allow_null": {"type": "boolean"},
         "file": {"type": "string", "description": "import_curves: absolute path of curves.json or curves.csv"},
         "source": {"type": "string", "description": "import_curves: which model the curves come from"},
         "total": {"type": "number", "description": "budget: total budget per period"},
         "step": {"type": "number"}},
         "required": ["action"]}},
    {"name": "human_panel", "description": (
        "Hybrid human panel, export and import only (offline, no connectors, no spend). action=export writes the run's "
        "real-check questions (the few that decided its verdict, from real_check.md / real_check.csv) as a survey "
        "file a panel provider can import: Qualtrics TXT in the Advanced format (default) or a generic CSV of "
        "questions, plus short audience, country, gender and age questions; the simulated answers are never in it. "
        "Fielding and paying happen in the provider's own tool. action=import reads the provider's answer CSV "
        "(absolute path; a Qualtrics export or one row per person), drops previews, unfinished and duplicate "
        "responses, checks answers against the choices, removes contact details from free text, writes "
        "real_answers.csv, panel_import.json and panel_import.md into the run and returns the exact calibrate "
        "command. Call the imported answers real."),
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["export", "import"]},
         "run": {"type": "string", "description": "run name under mirofish_runs (or its absolute path)"},
         "format": {"type": "string", "enum": ["qualtrics", "csv"]},
         "answers": {"type": "string", "description": "import: absolute path of the answer CSV"},
         "map": {"type": "array", "items": {"type": "string"},
                 "description": "import: column=answer column when the names differ, e.g. y=Q1"}},
         "required": ["action", "run"]}},
    {"name": "scorecard", "description": (
        "Track record: how simulated results compared with real ones across every run. Reads the forecast ledger (scored "
        "forecasts locked before the real result), backtest.json and calibration.json in each run, and A/B test scores. "
        "Per test type (survey rate, split or creative winner, price, CTR ranking, top audience, decision): n, how often "
        "the simulated winner was the real winner with a 95% interval, median error in points, median simulated/real "
        "ratio, rank correlation and misses; under 5 comparisons it says 'too few to judge'. Bias checks across runs: "
        "positivity lean (mean simulated minus real), share of calibrations that found answers too alike, and how much "
        "the panel stretches or squeezes gaps between audiences. Lists the 10 largest misses by run. Writes "
        "scorecard.json and scorecard.md into the runs folder and changes nothing else. Offline, no model calls. "
        "Quote every rate with its n."),
     "inputSchema": {"type": "object", "properties": {
         "runs": {"type": "string", "description": "absolute path of the runs folder (default mirofish_runs)"},
         "ledger": {"type": "string", "description": "forecast ledger (default <runs>/forecast_ledger.jsonl)"}}}},
    {"name": "library", "description": (
        "Experiment library (offline, no model calls). action=search finds past simulated runs, real A/B tests and "
        "forecast-ledger rows by keyword (`q`: product, audience, message, variant, outcome). action=stats gives the "
        "share of simulated runs called go per test type and the share of real A/B tests that shipped a variant, each "
        "with n and a 95% interval, how often simulated winners matched real ones (from the scorecard) and the most "
        "tested audiences and messages. action=index lists what is indexed. index and stats write library.json and "
        "library.md into the runs folder. Say which rows are simulated and which are real, and quote every rate with "
        "its n."),
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["index", "search", "stats"]},
         "q": {"type": "string", "description": "search: words to find"},
         "runs": {"type": "string", "description": "absolute path of the runs folder (default mirofish_runs)"}},
         "required": ["action"]}},
    # [run-index] the run's local SQLite index and graph, read-only and free
    {"name": "run_query", "description": (
        "Ask one saved run's local index (offline, free, no model calls). Give exactly one of: `ask` a plain request "
        "('who said no and why', 'objections by country', 'what did parents say about price', 'who influenced the "
        "no-voters'); `spec` a question_spec {source: people | survey | objections | posts | comments | reactions | "
        "feed | landing | pitch | focus_group | rounds, group_by: up to 2 fields, metric: count | share | rate | mean "
        "| sum, field, filters, top, quotes}; `search` words to find in everything the people said; `graph` "
        "{pattern: influencers | objection_spread | brand_replies | path | neighbourhood, ...}; or none of them for "
        "the results summary (verdicts with 95% intervals, objections, what is missing). No raw SQL is accepted. "
        "Report shares with their intervals; the people are simulated."),
     "inputSchema": {"type": "object", "properties": {
         "run": {"type": "string", "description": "run folder name or absolute path"},
         "ask": {"type": "string"}, "spec": {"type": "object"}, "search": {"type": "string"},
         "filters": {"type": "object", "description": "search filters, e.g. {\"segment\": {\"contains\": \"parent\"}}"},
         "graph": {"type": "object"}}, "required": ["run"]}},
    {"name": "norms", "description": (
        "Category norms (offline, no model calls). action=show places a run's simulated scores (expected CTR per "
        "platform, would-buy share, purchase intent mean, landing conversion after a click) as percentiles among other "
        "saved runs' simulated scores in the same category, platform and market, widening the group until it has at "
        "least 5 runs; under 5 it shows no norm. Real norms from imported results (ads-import, actuals, backtests, real "
        "A/B tests) sit beside them for reference and are never mixed with simulated ones. Writes "
        "norms_position.json/.md into the run (the dashboard shows them as badges). action=build writes norms.json/.md "
        "for the whole runs folder. Call every percentile simulated and give its n."),
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["build", "show"]},
         "run": {"type": "string", "description": "show: run name under mirofish_runs or an absolute path"},
         "category": {"type": "string"}, "platform": {"type": "string"}, "market": {"type": "string"}},
         "required": ["action"]}},
    {"name": "geo_holdout", "description": (
        "Geo-holdout test from real market history (offline, no model calls). plan: picks test markets and a weighted "
        "synthetic control from a CSV of a KPI per market per week, then estimates power by injecting the planning lift "
        "into placebo windows of the real history; returns power, the smallest lift with 80% power and the weeks needed. "
        "With run, the planning lift is that run's simulated lift halved and labelled simulated. analyze: reads a "
        "finished test (treated markets and start date) with a synthetic control and a 95% placebo interval, as real "
        "incrementality. Writes geo_plan.json/.md or geo_analysis.json/.md into the run folder or mirofish_runs/geo."),
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["plan", "analyze"]},
         "history": {"type": "string", "description": "absolute path of the market history CSV or JSON"},
         "kpi": {"type": "string"}, "date_col": {"type": "string"}, "market_col": {"type": "string"},
         "treat": {"type": "integer", "minimum": 1, "maximum": 50},
         "treated": {"type": "string", "description": "comma-separated markets (analyze: required; plan: fixes them)"},
         "weeks": {"type": "integer", "minimum": 1, "maximum": 52},
         "lift": {"type": "number", "description": "plan: relative planning lift, e.g. 0.05"},
         "run": {"type": "string", "description": "plan: run under mirofish_runs whose simulated lift (halved) is the planning lift"},
         "sims": {"type": "integer", "minimum": 50, "maximum": 5000}, "seed": {"type": "integer"},
         "start": {"type": "string", "description": "analyze: first day of the test, e.g. 2026-11-01"},
         "end": {"type": "string"}, "out": {"type": "string", "description": "absolute .json path inside mirofish_runs"}},
         "required": ["action", "history"]}},
    {"name": "calibrate_regression", "description": (
        "PPI++ regression coefficients (offline, no model calls): real answers plus the simulated panel give coefficients "
        "with intervals that stay valid however good or bad the panel is (Angelopoulos et al. 2023). model=logistic: "
        "log-odds of the survey answer by audience (real_csv like calibrate's). model=conjoint: the run's conjoint "
        "part-worths and price sensitivity from real choices (real_csv with respondent, task, choice, task 1-based into "
        "the run's design and choice 0 for none; or one row per option shown with the attribute columns and chosen). "
        "Reports lambda, the real-only interval next to the calibrated one and how many real answers the panel is worth. "
        "Writes calibration_logistic.json or calibration_conjoint.json into the run; the dashboard's Choice tests "
        "section shows the calibrated conjoint."),
     "inputSchema": {"type": "object", "properties": {
         "run": {"type": "string", "description": "run name under mirofish_runs or an absolute path"},
         "real_csv": {"type": "string", "description": "absolute path of the real answers CSV"},
         "model": {"type": "string", "enum": ["logistic", "conjoint"]},
         "by": {"type": "array", "items": {"type": "string"}, "description": "logistic: audience columns (default segment)"},
         "field": {"type": "string"}, "map": {"type": "array", "items": {"type": "string"}},
         "price_attribute": {"type": "string"}},
         "required": ["run", "real_csv", "model"]}},
    {"name": "creative_metrics", "description": (
        "Real per-creative metrics from Meta, TikTok and Google Ads exports (offline, read-only: no connector, nothing is "
        "written to an ad account). Hook rate (3-second plays / impressions, Meta), thumbstop (the platform's own "
        "early-view column / impressions: Meta 3-second plays, TikTok 2-second views), hold rate (Meta ThruPlays / "
        "3-second plays; TikTok 6-second / 2-second views), Google view rate, CTR, CPC, CPA, and a fatigue flag (CTR "
        "falling while frequency rises over 5+ dated rows, Mann-Kendall). A metric whose columns are missing stays "
        "empty, never 0. Writes creative_metrics.json/.md into the run folder or mirofish_runs/creative_metrics."),
     "inputSchema": {"type": "object", "properties": {
         "ads": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 10,
                 "description": "absolute paths of the CSV / JSON exports (one platform per file)"},
         "platform": {"type": "string", "enum": ["auto", "meta", "tiktok", "google"]},
         "date_order": {"type": "string", "enum": ["dmy", "mdy"],
                        "description": "only when every date could be day-first or month-first (e.g. 03/04/2026)"},
         "run": {"type": "string", "description": "optional run under mirofish_runs to write into"},
         "out": {"type": "string", "description": "absolute .json path inside mirofish_runs"}},
         "required": ["ads"]}},
    {"name": "bass", "description": (
        "Simulated launch curve (offline, no model calls). Counts new simulated adopters per social round (first "
        "positive post, comment, like or repost of a brand post per person), fits a Bass diffusion model (p outside "
        "influence, q word of mouth, m adopters) by least squares with a grid and Nelder-Mead, gives 95% bootstrap "
        "intervals over rounds, and projects the curve over `periods` (one round read as one period) scaled to "
        "`market_size` by the simulated adoption share. Writes bass.json and bass.md into the run. lock=true also locks "
        "the curve into the forecast ledger once (only a curve with market_size can be scored against real sales); score (absolute path of {cumulative: [...]} or {per_period: [...]} "
        "real sales) scores a locked curve. Say the curve is simulated and a planning shape, not a sales forecast."),
     "inputSchema": {"type": "object", "properties": {
         "run": {"type": "string", "description": "run name under mirofish_runs or an absolute path"},
         "market_size": {"type": "number"}, "periods": {"type": "integer", "minimum": 4, "maximum": 520},
         "lock": {"type": "boolean", "description": "lock the curve into the forecast ledger (default false)"},
         "score": {"type": "string", "description": "absolute path of the real sales JSON to score a locked curve"}},
         "required": ["run"]}},
    {"name": "forecast_lock", "description": (
        "Pre-register a run's predictions before the real result exists: writes forecast_lock.json (decision, overall "
        "rate, segment / message / creative order) hashed with SHA-256 and appends the hash to the append-only forecast "
        "ledger. Locking happens once per run: a second lock of the same run is refused. Call it right after the run, "
        "before any real numbers are seen. Offline, no model. The ledger is published as the marketmirror://forecast/ledger "
        "resource (Markdown)."),
     "inputSchema": {"type": "object", "properties": {
         "run": {"type": "string", "description": "run name under mirofish_runs or an absolute path"},
         "note": {"type": "string", "description": "what this forecast is for"},
         "due": {"type": "string", "description": "when the real result is expected, e.g. 2026-12-15"}},
         "required": ["run"]}},
    {"name": "forecast_score", "description": (
        "Score a locked forecast against real results. actual is an object {rate, segment_rates, message_rates, "
        "creative_rates, decision_held}; only the parts present on both sides are scored. Refuses if forecast_lock.json "
        "no longer matches its hash. Records hits and misses (kept, not hidden) in the ledger. Offline, no model. Real "
        "numbers come from the user's own data; the result is shown next to the locked prediction, never instead of it."),
     "inputSchema": {"type": "object", "properties": {
         "run": {"type": "string", "description": "run name under mirofish_runs or an absolute path"},
         "actual": {"type": "object", "description": "{rate, segment_rates, message_rates, creative_rates, decision_held}"},
         "source": {"type": "string", "description": "where the real numbers come from"}},
         "required": ["run", "actual"]}},
    {"name": "triage", "description": (
        "Narrow many variants from a run's simulated split test or feed test to the few worth a real test. Ranks them by "
        "the simulated rate shrunk toward the average, with 95% intervals; drops variants clearly below the leader; "
        "groups the ones the simulation cannot separate from the leader; recommends the top `top` plus the current "
        "control. Sizes the real test per arm (two-proportion formula, alpha 0.05, power 0.8) for half the simulated "
        "lift, since simulated gaps run 2-4x larger than real ones, and gives the days needed at `daily` traffic. "
        "Writes triage.json and triage.md into the run. Offline, no model calls. The ranking is simulated: say so."),
     "inputSchema": {"type": "object", "properties": {
         "run": {"type": "string", "description": "run name under mirofish_runs or an absolute path"},
         "top": {"type": "integer", "minimum": 1, "description": "variants besides the control to test for real (default 2)"},
         "baseline": {"type": "number", "description": "the control's real rate, e.g. 0.03 (default: its simulated rate)"},
         "daily": {"type": "number", "description": "visitors or impressions per day across the whole real test"},
         "control": {"type": "string", "description": "variant id of the current control (default: the first listed)"},
         "source": {"type": "string", "enum": ["auto", "split", "feed", "experiment"]}}, "required": ["run"]}},
    {"name": "cli", "description": "Advanced: run any MarketMirror CLI command as a background job, e.g. ['survey','--simulation','sim_x','--offer','...']. See CLAUDE.md in the engine.",
     "inputSchema": {"type": "object", "properties": {"args": {"type": "array", "items": {"type": "string"}}}, "required": ["args"]}},
]


# --------------------------------------------------------------------------
# spend approval: what a market test is about to cost, asked through elicitation
# --------------------------------------------------------------------------

def _env_float(name: str, default: float) -> float:
    """Read a float from the environment; a bad value warns on stderr and uses the default (never stops the server)."""
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        print(f"market-mirror: ignoring {name}={raw!r} (not a number); using {default}", file=sys.stderr, flush=True)
        return default


USD_PER_CALL = _env_float("MARKET_MIRROR_USD_PER_CALL", 0.005)   # ~ one claude-haiku-4-5 call


def _planned_people(cfg: Dict[str, Any]) -> Optional[int]:
    """People the run will simulate: auto_personas, the persona spec's segment counts, or an earlier run's profiles."""
    if cfg.get("auto_personas"):
        return int(cfg["auto_personas"])
    spec = cfg.get("personas")
    if isinstance(spec, str):
        try:
            with open(spec if os.path.isabs(spec) else os.path.join(home(), spec), encoding="utf-8") as f:
                spec = json.load(f)
        except (OSError, ValueError):
            spec = None
    if isinstance(spec, dict):
        if spec.get("segments"):
            return sum(max(1, int(seg.get("count") or 5)) for seg in spec["segments"] if isinstance(seg, dict))
        if spec.get("auto"):
            return int(spec.get("auto_total") or 24)
    if cfg.get("simulation_id"):
        name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(cfg.get("name") or "market_test"))
        run = os.path.join(_runs_root(), name)
        for f in sorted(os.listdir(run)) if os.path.isdir(run) else []:
            if f.startswith("profiles_") and f.endswith(".json"):
                try:
                    with open(os.path.join(run, f), encoding="utf-8") as fh:
                        rows = json.load(fh)
                    rows = rows.get("profiles") if isinstance(rows, dict) else rows
                    if isinstance(rows, list) and rows:
                        return len(rows)
                except (OSError, ValueError):
                    pass
    return None


def spend_plan(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Planned people and a rough model-call count and cost for a market_test config (shown before spending)."""
    people = _planned_people(cfg)
    calls: Dict[str, int] = {}
    if people:
        if not cfg.get("simulation_id"):
            # persona planner: 5 people per call, a life interview each, one follow-up call per 4 people
            calls["people"] = math.ceil(people / 5) + (0 if cfg.get("personas_lite") else people + math.ceil(people / 4))
        if cfg.get("rounds"):
            calls["rounds"] = people * int(cfg["rounds"])
        if cfg.get("creatives"):
            calls["feed_test"] = people * max(1, int(cfg.get("seeds_n") or 1))
        if cfg.get("survey"):
            survey = cfg["survey"] if isinstance(cfg["survey"], dict) else {}
            calls["survey"] = people * (2 if survey.get("split") and survey.get("messages") else 1)
        if cfg.get("pitch"):
            calls["pitch"] = people * 2
        if cfg.get("emails"):
            emails = cfg["emails"].get("emails") if isinstance(cfg["emails"], dict) else cfg["emails"]
            calls["email_test"] = people * max(1, len(emails) if isinstance(emails, list) else 1)
    if cfg.get("panel"):
        calls["panel"] = int((cfg["panel"] if isinstance(cfg["panel"], dict) else {}).get("analysts") or 5)
    if cfg.get("report", True):
        calls["report"] = 12
    total = sum(calls.values())
    return {"people": people, "model_calls": calls, "total_calls": total if people else None,
            "usd_estimate": round(total * USD_PER_CALL, 2) if people else None, "usd_per_call": USD_PER_CALL}


def spend_question(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """elicitation/create params (form mode) for approving a market test's spend."""
    plan = spend_plan(cfg)
    reuse = bool(cfg.get("simulation_id"))
    people = (f"{plan['people']} simulated people" + (" (already created)" if reuse else "")) if plan["people"] else \
        ("the people of simulation " + str(cfg["simulation_id"]) if reuse else "as many people as the documents name")
    cost = (f"about ${plan['usd_estimate']:.2f} (~{plan['total_calls']} model calls at ${USD_PER_CALL} each; "
            "the real cost depends on the model and prompt lengths)") if plan["usd_estimate"] is not None else \
        "unknown until the people exist"
    steps = ", ".join(f"{k} {v}" for k, v in plan["model_calls"].items()) or "none"
    options = [{"const": "run", "title": "Run everything now (spends on model calls)"}]
    options.append({"const": "stop", "title": "Stop, run nothing"} if reuse else
                   {"const": "people_first", "title": "Create the people only, so I can review them first"})
    return {"mode": "form",
            "message": (f"MarketMirror market test '{cfg.get('name') or 'market_test'}' wants to spend.\n"
                        f"People: {people}.\nRough cost: {cost}.\nModel calls by step: {steps}.\n"
                        "Results will be simulated directions, not measurements."),
            "requestedSchema": {"type": "object", "properties": {"decision": {
                "type": "string", "title": "What should MarketMirror do?", "oneOf": options,
                "default": options[1]["const"]}}, "required": ["decision"]},
            "_plan": plan}


def seed_warnings(cfg: Dict[str, Any]) -> List[str]:
    """Contact details in the config's seed files (cli seed-check, offline). Nothing is replaced or sent."""
    seeds = [s for s in cfg.get("seeds") or [] if isinstance(s, str) and s]
    if not seeds:
        return []
    r = sh(["cli", "seed-check", "--seed", *seeds], timeout=60)
    if not r["ok"]:
        return ["could not check the seed files for personal data: " + (r["stderr"] or "")[-300:].strip()]
    try:
        return list(json.loads(r["stdout"] or "{}").get("warnings") or [])
    except ValueError:
        return ["could not read the personal-data check for the seed files"]


def market_test(cfg: Dict[str, Any], ctx: Optional["Ctx"] = None) -> Dict[str, Any]:
    """Start a market test. Unapproved spend asks the user first when the client can elicit; otherwise today's guard.
    Seed files with contact details come back as a `warnings` list."""
    warnings = seed_warnings(cfg)
    approval = None
    if not cfg.get("approve_spend") and ctx is not None and ctx.can_elicit():
        q = spend_question(cfg)
        plan = q.pop("_plan")
        answer = ctx.elicit("approve_spend", q)
        decision = (answer.get("content") or {}).get("decision") if answer.get("action") == "accept" else None
        allowed = {o["const"] for o in q["requestedSchema"]["properties"]["decision"]["oneOf"]}
        decision = decision if decision in allowed else None
        approval = {"action": answer.get("action"), "decision": decision or "stop", "plan": plan}
        if decision == "run":
            cfg = {**cfg, "approve_spend": True}
        elif decision != "people_first":
            path = write_config(cfg)
            return {"stage": "stopped", "approved": False, "approval": approval, "config": path, "warnings": warnings,
                    "next": "Nothing was started. Call market_test again when ready (approve_spend true skips the question)."}
    path = write_config(cfg)
    out = {**job(["cli", "market-test", path], "market-test"), "config": path}
    if approval:
        out["approval"] = approval
    if warnings:
        out["warnings"] = warnings
    return out


def call(name: str, a: Dict[str, Any], ctx: Optional["Ctx"] = None) -> Any:
    if name == "website_test":
        directory = os.path.join(home(), "scenarios", "_website_tests")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, uuid.uuid4().hex[:12] + ".json")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(a["spec"], output, ensure_ascii=False)
        args = ["cli", "website-test", "--simulation", a["simulation_id"], "--spec", "@" + path]
        if a.get("out"):
            args += ["--out", str(a["out"])]
        return job(args, "website-test")
    if name == "provider_setup":
        args = ["provider", a["action"]]
        for key in ("provider", "model", "base_url", "key_env"):
            if a.get(key):
                args += ["--" + key.replace("_", "-"), str(a[key])]
        return _cli_result(sh(args, timeout=30))
    if name == "doctor":
        r = sh(["doctor"])
        return {"ok": r["ok"], "diagnostics": (r["stderr"] + r["stdout"]).strip()}
    if name == "setup":
        return job(["setup"], "setup")
    if name == "start_backend":
        r = sh(["start"], timeout=300)
        return _cli_result(r)
    if name == "market_test":
        return market_test(dict(a["config"]), ctx)
    if name == "job_status":
        return job_status(a["job_id"])
    if name == "results":
        out = results(a["run"])
        run = os.path.basename(os.path.dirname(out.get("dashboard") or "")) if isinstance(out, dict) else ""
        if isinstance(out, dict) and "error" not in out:
            LAST_RUN["run"] = run
            out["resources"] = {f: f"marketmirror://runs/{run}/{f}" for f in RUN_RESOURCES
                                if os.path.isfile(os.path.join(os.path.dirname(out.get("dashboard") or ""), f))}
        return out
    if name == "list_runs":
        return list_runs()
    if name == "compare_runs":
        return compare_runs(a.get("runs"))
    if name == "start_live":
        return start_live(a.get("run"))
    if name == "ads_import":
        r = sh(["cli", "ads-import", a["file"], "--out", a["out"]], timeout=300)
        return _cli_result(r)
    if name == "campaign_plan":
        if not (a.get("profile") or a.get("profile_file") or a.get("project")):
            raise ValueError("profile, profile_file, or project is required")
        d = os.path.join(home(), "scenarios", "_plans")
        os.makedirs(d, exist_ok=True)
        args = ["cli", "campaign-plan", "--goal", str(a["goal"]), "--budget", str(a["budget"]["amount"]),
                "--currency", str(a["budget"].get("currency") or "USD")]
        if a.get("profile"):
            p = os.path.join(d, f"profile_{uuid.uuid4().hex[:8]}.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(a["profile"], f, ensure_ascii=False)
            args += ["--profile", p]
        elif a.get("profile_file"):
            args += ["--profile", str(a["profile_file"])]
        else:
            args += ["--project", str(a["project"])]
        if a.get("research"):
            p = os.path.join(d, f"research_{uuid.uuid4().hex[:8]}.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(a["research"], f, ensure_ascii=False)
            args += ["--research", p]
        elif a.get("research_file"):
            args += ["--research", str(a["research_file"])]
        if a.get("channels"):
            args += ["--channels", *[str(c) for c in a["channels"]]]
        if a["budget"].get("period"):
            args += ["--period", str(a["budget"]["period"])]
        args += ["--out", str(a.get("out") or os.path.join(d, "campaign_plan.json"))]
        r = sh(args, timeout=300)
        return _cli_result(r)
    if name == "actuals_import":
        args = ["cli", "actuals-import", str(a["file"]), "--source-type", str(a["source_type"])]
        if a.get("mapping"):
            args += ["--map", *[f"{k}={v}" for k, v in a["mapping"].items()]]
        for key in ("source", "market", "date", "quality", "out"):
            if a.get(key):
                args += ["--" + key, str(a[key])]
        return _cli_result(sh(args, timeout=300))
    if name == "holdout_backtest":
        d = os.path.join(home(), "scenarios", "_backtests")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"pairs_{uuid.uuid4().hex[:8]}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(a["pairs"], f, ensure_ascii=False)
        args = ["cli", "holdout-backtest", "--pairs", path]
        if a.get("out"):
            args += ["--out", str(a["out"])]
        return _cli_result(sh(args, timeout=60))
    if name == "backtest":
        run_dir = a["run"] if os.path.isabs(a["run"]) else os.path.join("mirofish_runs", a["run"])
        r = sh(["cli", "backtest", "--run-dir", run_dir, "--actuals", a["actuals"], *(["--map", *a["map"]] if a.get("map") else [])], timeout=300)
        return _cli_result(r)
    if name == "understand":
        d = os.path.join(home(), "scenarios", "_profiles")
        os.makedirs(d, exist_ok=True)
        out = a.get("out") or os.path.join(d, f"profile_{uuid.uuid4().hex[:6]}.json")
        args = ["cli", "understand", "--out", out]
        if a.get("project"):
            args += ["--project", a["project"]]
        if a.get("docs"):
            args += ["--docs", *[str(x) for x in a["docs"]]]
        for k in ("url", "name"):
            if a.get(k):
                args += ["--" + k, str(a[k])]
        if a.get("ads_file"):
            args += ["--ads", a["ads_file"]]
        r = sh(args, timeout=400)
        return _cli_result(r)
    if name == "quickstart":
        d = os.path.join(home(), "scenarios", "_quickstart")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"answers_{uuid.uuid4().hex[:6]}.json")
        json.dump(a["answers"], open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        args = ["cli", "quickstart", "--answers", "@" + path] + (["--no-run"] if a.get("no_run") else [])
        if a.get("from_docs"):
            args += ["--from-docs", *[str(x) for x in a["from_docs"]]]
        if a.get("url"):
            args += ["--url", str(a["url"])]
        return {**job(args, "quickstart"), "answers": path}
    if name == "pitch":
        run_dir = a.get("run")
        run_dir = (run_dir if os.path.isabs(run_dir) else os.path.join("mirofish_runs", run_dir)) if run_dir else None
        d = os.path.join(home(), "scenarios", "_pitch")
        os.makedirs(d, exist_ok=True)
        sp = os.path.join(d, f"pitch_{uuid.uuid4().hex[:6]}.md")
        open(sp, "w", encoding="utf-8").write(a["script"])
        args = ["cli", "pitch", "--simulation", a["simulation_id"], "--script", "@" + sp]
        if a.get("rebuttals"):
            rp = sp.replace("pitch_", "rebuttals_").replace(".md", ".json")
            json.dump(a["rebuttals"], open(rp, "w", encoding="utf-8"), ensure_ascii=False)
            args += ["--rebuttals", "@" + rp]
        for k in ("product", "channel", "segment"):
            if a.get(k):
                args += ["--" + k, str(a[k])]
        if run_dir:
            args += ["--run-dir", run_dir]
        return job(args, "pitch")
    if name == "ideas":
        run_dir = a.get("run")
        run_dir = (run_dir if os.path.isabs(run_dir) else os.path.join("mirofish_runs", run_dir)) if run_dir else None
        args = ["cli", "ideas"]
        if a.get("rows"):
            d = os.path.join(home(), "scenarios", "_ideas")
            os.makedirs(d, exist_ok=True)
            rp = os.path.join(d, f"rows_{uuid.uuid4().hex[:6]}.json")
            json.dump(a["rows"], open(rp, "w", encoding="utf-8"), ensure_ascii=False)
            args += ["--rows", "@" + rp]
        if a.get("ads_file"):
            args += ["--ads", a["ads_file"]]
        if run_dir:
            args += ["--run-dir", run_dir]
        for k in ("brand", "brief"):
            if a.get(k):
                args += ["--" + k, str(a[k])]
        if a.get("n"):
            args += ["--n", str(int(a["n"]))]
        r = sh(args, timeout=400)
        return _cli_result(r)
    if name == "ad_patterns":
        if not (a.get("rows") or a.get("ads_file")):
            raise ValueError("ads_file or rows is required")
        run_dir = a.get("run")
        run_dir = (run_dir if os.path.isabs(run_dir) else os.path.join("mirofish_runs", run_dir)) if run_dir else None
        args = ["cli", "ad-patterns", "--engine", str(a.get("engine") or "auto")]
        if a.get("rows"):
            d = os.path.join(home(), "scenarios", "_ad_patterns")
            os.makedirs(d, exist_ok=True)
            rp = os.path.join(d, f"rows_{uuid.uuid4().hex[:6]}.json")
            json.dump(a["rows"], open(rp, "w", encoding="utf-8"), ensure_ascii=False)
            args += ["--rows", "@" + rp]
        if a.get("ads_file"):
            args += ["--ads", a["ads_file"]]
        if run_dir:
            args += ["--run-dir", run_dir]
        elif not a.get("out"):
            args += ["--out", os.path.join(home(), "scenarios", "_ad_patterns", f"ad_patterns_{uuid.uuid4().hex[:6]}.json")]
        for k in ("brand", "now", "out"):
            if a.get(k):
                args += ["--" + k, str(a[k])]
        if a.get("max_ads"):
            args += ["--max-ads", str(int(a["max_ads"]))]
        if a.get("vision"):
            args.append("--vision")
        return job(args, "ad_patterns")
    if name == "ask_buyers":
        if a.get("action") == "ask":
            if a.get("agent_id") is None or not a.get("message"):
                raise ValueError("ask needs agent_id and message")
            d = os.path.join(home(), "scenarios", "_ask")
            os.makedirs(d, exist_ok=True)
            hp = os.path.join(d, f"chat_{a['simulation_id']}_{int(a['agent_id'])}.json")
            if a.get("history") is not None:
                json.dump(a["history"], open(hp, "w", encoding="utf-8"), ensure_ascii=False)
            elif not os.path.exists(hp):
                json.dump([], open(hp, "w", encoding="utf-8"))
            return _cli_result(sh(["cli", "ask", "--simulation", a["simulation_id"], "--person", str(int(a["agent_id"])),
                                   "--history", "@" + hp, a["message"]], timeout=400))
        if not a.get("guide"):
            raise ValueError("focus_group needs guide (a list of questions)")
        d = os.path.join(home(), "scenarios", "_focus_groups")
        os.makedirs(d, exist_ok=True)
        gp = os.path.join(d, f"guide_{uuid.uuid4().hex[:6]}.md")
        open(gp, "w", encoding="utf-8").write("\n".join(str(q) for q in a["guide"]))
        args = ["cli", "focus-group", "--simulation", a["simulation_id"], "--guide", "@" + gp]
        for k in ("people",):
            if a.get(k):
                args += ["--" + k, str(int(a[k]))]
        for k in ("segment", "offer", "goal"):
            if a.get(k):
                args += ["--" + k, str(a[k])]
        if a.get("run"):
            run_dir = a["run"] if os.path.isabs(a["run"]) else os.path.join("mirofish_runs", a["run"])
            args += ["--run-dir", run_dir]
        return job(args, "focus_group")
    if name == "creative_check":
        d = os.path.join(home(), "scenarios", "_creative_check")
        os.makedirs(d, exist_ok=True)
        tag = uuid.uuid4().hex[:6]
        cp = os.path.join(d, f"creatives_{tag}.json")
        json.dump({"creatives": a["creatives"]}, open(cp, "w", encoding="utf-8"), ensure_ascii=False)
        return job(["cli", "creative-check", "--creatives", "@" + cp,
                    "--out", a.get("out") or os.path.join(d, f"creative_check_{tag}.json")], "creative_check")
    if name == "attention_map":
        items = a.get("creatives")
        if not isinstance(items, list) or not items or len(items) > 20:
            return {"error": "creatives must list 1 to 20 ads with an image"}
        try:
            clean = []
            for i, cr in enumerate(items):
                if not isinstance(cr, dict):
                    raise ValueError("each creative must be an object with an image")
                clean.append({"id": str(cr.get("id") or f"ad{i + 1}")[:60], "image": _regular_file(cr.get("image"), "image"),
                              **({"aoi": cr["aoi"]} if isinstance(cr.get("aoi"), dict) else {})})
            check = _regular_file(a["check"], "check") if a.get("check") else None
            tag = uuid.uuid4().hex[:6]
            if a.get("out"):
                out = _contained_write(a["out"])
            elif a.get("run"):
                out = _contained_write(os.path.join(_contained_run(a["run"]), "attention_map.json"))
            else:
                os.makedirs(os.path.join(_runs_root(), "attention_maps"), exist_ok=True)
                out = _contained_write(os.path.join(_contained_dir(os.path.join(_runs_root(), "attention_maps")),
                                                    f"attention_map_{tag}.json"))
            cp = _contained_write(os.path.join(os.path.dirname(out), f"attention_creatives_{tag}.json"))
        except ValueError as e:
            return {"error": str(e)}
        with open(cp, "w", encoding="utf-8") as f:
            json.dump({"creatives": clean}, f, ensure_ascii=False)
        args = ["cli", "attention-map", "--creatives", "@" + cp, "--out", out] + (["--check", check] if check else [])
        return _cli_result(sh(args, timeout=900))
    if name == "brain_response":
        run_dir = a["run"] if os.path.isabs(a["run"]) else os.path.join(home(), "mirofish_runs", a["run"])
        args = ["cli", "brain-response", "--run-dir", run_dir]
        if a.get("creatives"):
            d = os.path.join(home(), "scenarios", "_brain_response")
            os.makedirs(d, exist_ok=True)
            cp = os.path.join(d, f"creatives_{uuid.uuid4().hex[:6]}.json")
            with open(cp, "w", encoding="utf-8") as f:
                json.dump({"creatives": a["creatives"]}, f, ensure_ascii=False)
            args += ["--creatives", "@" + cp]
        return job(args, "brain_response")
    if name == "analytics_audience":
        if not (a.get("rows") or a.get("files") or a.get("reports")):
            raise ValueError("files, rows or reports is required")
        d = os.path.join(home(), "scenarios", "_analytics")
        os.makedirs(d, exist_ok=True)
        args = ["cli", "analytics-audience", "--out", a.get("out") or os.path.join(d, f"personas_{uuid.uuid4().hex[:6]}.json")]
        if a.get("files"):
            args += ["--files", *[str(f) for f in a["files"]]]
        if a.get("rows") or a.get("reports"):
            rp = os.path.join(d, f"rows_{uuid.uuid4().hex[:6]}.json")
            payload = {"reports": list(a.get("reports") or []) + ([{"rows": a["rows"]}] if a.get("rows") else [])}
            with open(rp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            args += ["--rows", "@" + rp]
        for k in ("base", "role", "period"):
            if a.get(k):
                args += ["--" + k, str(a[k])]
        for k, flag in (("people", "--people"), ("max_segments", "--max-segments")):
            if a.get(k):
                args += [flag, str(int(a[k]))]
        if a.get("min_share") is not None:
            args += ["--min-share", str(float(a["min_share"]))]
        if a.get("segment_by"):
            args += ["--segment-by", str(a["segment_by"])]
        if a.get("map"):
            args += ["--map", *[f"{k}={v}" for k, v in a["map"].items()]]
        if a.get("population_only"):
            args.append("--population-only")
        if a.get("replace"):
            args.append("--replace")
        return _cli_result(sh(args, timeout=300))
    if name == "intake":
        if not (a.get("rows") or a.get("files")):
            raise ValueError("files or rows is required")
        d = os.path.join(home(), "scenarios", "_intake")
        os.makedirs(d, exist_ok=True)
        args = ["cli", "intake", "--engine", str(a.get("engine") or "llm"),
                "--out", a.get("out") or os.path.join(d, f"personas_{uuid.uuid4().hex[:6]}.json")]
        if a.get("files"):
            args += ["--files", *[str(f) for f in a["files"]]]
        if a.get("rows"):
            rp = os.path.join(d, f"rows_{uuid.uuid4().hex[:6]}.json")
            json.dump(a["rows"], open(rp, "w", encoding="utf-8"), ensure_ascii=False)
            args += ["--rows", "@" + rp]
        for k in ("base", "context", "segment"):
            if a.get(k):
                args += ["--" + k, str(a[k])]
        for k in ("id_field", "segment_field", "text_field"):
            if a.get(k):
                args += ["--" + k.replace("_", "-"), str(a[k])]
        if a.get("max_people"):
            args += ["--max-people", str(int(a["max_people"]))]
        return job(args, "intake")
    if name == "twins":
        files = a.get("files")
        if isinstance(files, str):
            files = [files]
        if not isinstance(files, list) or not files or len(files) > 5:
            return {"error": "files must list 1 to 5 absolute export paths"}
        if not a.get("holdout_questions") and a.get("holdout") is None:
            return {"error": "give holdout_questions (e.g. ['Q3', 'Q7']) or holdout (a share, e.g. 0.3)"}
        try:
            paths = [_regular_file(f, "files") for f in files]          # reads may sit outside mirofish_runs
            base = _regular_file(a["base"], "base") if a.get("base") else None
            if a.get("out"):
                out = _contained_write(a["out"])
            else:
                stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.splitext(os.path.basename(paths[0]))[0])[:60] or "twins"
                os.makedirs(os.path.join(_runs_root(), "twins", stem), exist_ok=True)
                out = _contained_write(os.path.join(_contained_dir(os.path.join(_runs_root(), "twins", stem)), "personas.json"))
            for sibling in ("twins.json", "twins_split.json"):
                _contained_write(os.path.join(os.path.dirname(out), sibling))
            holdout = float(a["holdout"]) if a.get("holdout") is not None else None
        except (ValueError, TypeError) as e:
            return {"error": str(e)}
        args = ["cli", "intake", "--twins", "--files", *paths, "--out", out]
        if a.get("holdout_questions"):
            args += ["--holdout-questions", ",".join(str(q) for q in a["holdout_questions"])]
        if holdout is not None:
            args += ["--holdout", str(holdout)]
        if base:
            args += ["--base", base]
        for k in ("id_field", "segment_field", "segment"):
            if a.get(k):
                args += ["--" + k.replace("_", "-"), str(a[k])]
        for k in ("seed", "max_people", "plain_people"):
            if a.get(k) is not None:
                args += ["--" + k.replace("_", "-"), str(int(a[k]))]
        if a.get("simulation_id"):
            args += ["--simulation", str(a["simulation_id"])]
        return job(args, "twins")
    if name == "push_context":
        args = ["cli", "context", "--simulation", a["simulation_id"], "--text", a["text"]]
        if a.get("round") is not None:
            args += ["--round", str(int(a["round"]))]
        if a.get("source"):
            args += ["--source", str(a["source"])]
        r = sh(args, timeout=60)
        return _cli_result(r)
    if name == "research":
        args = ["cli", "research", "--query", a["query"]]
        if a.get("sources"):
            args += ["--sources", str(a["sources"])]
        if a.get("country"):
            args += ["--country", str(a["country"])]
        if a.get("subreddits"):
            args += ["--subreddit", *[str(x) for x in a["subreddits"]]]
        if a.get("urls"):
            args += ["--url", *[str(x) for x in a["urls"]]]
        if a.get("out"):
            args += ["--out", str(a["out"])]
        r = sh(args, timeout=400)
        return _cli_result(r)
    if name == "predict":
        run_dir = a["run"] if os.path.isabs(a["run"]) else os.path.join("mirofish_runs", a["run"])
        args = ["cli", "predict", "--run-dir", run_dir]
        if a.get("brand"):
            args += ["--brand", str(a["brand"])]
        if a.get("targets"):
            args += ["--target", *[f"{k}={v}" for k, v in a["targets"].items()]]
        if a.get("spend"):
            args += ["--spend", str(a["spend"])]
        if a.get("days"):
            args += ["--days", str(int(a["days"]))]
        r = sh(args, timeout=300)
        return _cli_result(r)
    if name == "study":
        d = os.path.join(home(), "scenarios", "_studies")
        os.makedirs(d, exist_ok=True)
        sp = os.path.join(d, f"study_{uuid.uuid4().hex[:6]}.json")
        json.dump(a["spec"], open(sp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        args = ["cli", "study", "--spec", sp]
        if a.get("out"):
            args += ["--out", a["out"]]
        return job(args, "study")
    if name == "run_test":
        run_dir = a.get("run")
        run_dir = (run_dir if os.path.isabs(run_dir) else os.path.join("mirofish_runs", run_dir)) if run_dir else None
        d = os.path.join(home(), "scenarios", "_tests")
        os.makedirs(d, exist_ok=True)
        sp = os.path.join(d, f"test_{uuid.uuid4().hex[:6]}.json")
        json.dump(a["spec"], open(sp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        args = ["cli", "test", "--simulation", a["simulation_id"], "--spec", "@" + sp]
        if a.get("brand"):
            args += ["--brand", str(a["brand"])]
        if run_dir:
            args += ["--run-dir", run_dir]
        return job(args, f"test {a['spec'].get('type', '')}")
    if name == "page_test":
        kind = a.get("kind")
        if kind not in ("five_second", "first_click", "preference"):
            return {"error": "kind must be five_second, first_click or preference"}
        pages = a.get("pages")
        if not isinstance(pages, list) or not pages or len(pages) > 6:
            return {"error": "pages must list 1 to 6 screenshots"}
        try:
            clean = []
            for p in pages:
                if not isinstance(p, dict):
                    raise ValueError("each page must be an object with an image")
                img = p.get("image")
                if not (isinstance(img, str) and img.startswith("https://")):
                    img = _regular_file(img, "page image")              # reads may sit outside mirofish_runs
                clean.append({**{k: p[k] for k in ("id", "name", "key_points", "target") if p.get(k) is not None},
                              "image": img})
            if a.get("run"):
                run_dir = _contained_run(a["run"])
            else:
                os.makedirs(os.path.join(_runs_root(), "page_tests"), exist_ok=True)
                run_dir = os.path.join(_contained_dir(os.path.join(_runs_root(), "page_tests")),
                                       f"{kind}_{uuid.uuid4().hex[:8]}")
                os.makedirs(run_dir, exist_ok=True)
            spec_path = _contained_write(os.path.join(run_dir, "page_test_spec.json"))
        except ValueError as e:
            return {"error": str(e)}
        spec = {"type": kind, "name": str(a.get("name") or f"page_{kind}")[:80], "variants": clean,
                **{k: a[k] for k in ("task", "question", "key_points", "brief", "seconds", "target") if a.get(k) is not None}}
        with open(spec_path, "w", encoding="utf-8") as f:
            json.dump(spec, f, ensure_ascii=False, indent=2)
        args = ["cli", "test", "--simulation", str(a["simulation_id"]), "--spec", "@" + spec_path, "--run-dir", run_dir]
        if a.get("people"):
            args += ["--limit", str(int(a["people"]))]
        return job(args, f"page test {kind}")
    if name == "email_test":
        run_dir = a.get("run")
        run_dir = (run_dir if os.path.isabs(run_dir) else os.path.join("mirofish_runs", run_dir)) if run_dir else None
        d = os.path.join(home(), "scenarios", "_emails")
        os.makedirs(d, exist_ok=True)
        ep = os.path.join(d, f"emails_{uuid.uuid4().hex[:6]}.json")
        json.dump({"emails": a["emails"], "list_size": a.get("list_size"), "benchmarks": a.get("benchmarks")}, open(ep, "w", encoding="utf-8"), ensure_ascii=False)
        args = ["cli", "emailtest", "--simulation", a["simulation_id"], "--emails", "@" + ep]
        if a.get("list_size"):
            args += ["--list-size", str(int(a["list_size"]))]
        if run_dir:
            args += ["--run-dir", run_dir]
        return job(args, "email-test")
    if name == "calibrate":
        run_dir = a["run"] if os.path.isabs(a["run"]) else os.path.join("mirofish_runs", a["run"])
        args = ["cli", "calibrate", "--run-dir", run_dir, "--real", a["real_csv"]]
        for k in ("field", "by", "budget"):
            if a.get(k) not in (None, ""):
                args += ["--" + k, str(a[k])]
        if a.get("map"):
            args += ["--map", *[str(x) for x in a["map"]]]
        if a.get("split"):
            args += ["--split", str(a["split"])]
        r = sh(args, timeout=300)
        return _cli_result(r)
    if name == "real_split":
        args = ["cli", "real-split", "--real", str(a["real_csv"]), "--share", str(a.get("share") or "auto")]
        for k in ("id_field", "segment_field", "out_dir"):
            if a.get(k):
                args += ["--" + k.replace("_", "-"), str(a[k])]
        if a.get("run"):
            args += ["--run-dir", a["run"] if os.path.isabs(a["run"]) else os.path.join("mirofish_runs", a["run"])]
        if a.get("halfwidth"):
            args += ["--halfwidth", str(float(a["halfwidth"]))]
        return _cli_result(sh(args, timeout=300))
    if name == "ab_test":
        action = a.get("action")
        if action not in ("analyze", "plan", "score", "guardrail_check"):
            raise ValueError("action must be analyze, plan, score or guardrail_check")
        if action == "guardrail_check":
            return _cli_result(sh(["cli", "abtest", "guardrail-check", "--run-dir", _contained_run(a.get("run"))],
                                  timeout=120))
        args = ["cli", "abtest", action]
        run_dir = _contained_run(a["run"]) if a.get("run") else None
        for key in ("data", "real", "out"):
            if a.get(key) and not os.path.isabs(str(a[key])):
                raise ValueError(f"{key} must be an absolute path")
        if action == "analyze":
            if not a.get("data"):
                raise ValueError("analyze needs data: the absolute path of the results CSV or JSON")
            data = _regular_file(a["data"], "data")              # reads may sit outside mirofish_runs
            if a.get("out"):
                out = _contained_write(a["out"])
            elif run_dir:
                out = _contained_write(os.path.join(run_dir, "abtest.json"))
            elif _inside(os.path.dirname(data), os.path.realpath(_runs_root())):
                out = _contained_write(os.path.join(os.path.dirname(data), "abtest.json"))
            else:                                                 # data outside: the result lands in mirofish_runs
                stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.splitext(os.path.basename(data))[0])[:60] or "data"
                os.makedirs(os.path.join(_runs_root(), "abtests"), exist_ok=True)
                out = _contained_write(os.path.join(_runs_root(), "abtests", f"abtest_{stem}.json"))
            args += ["--data", data, "--out", out]
            for g in a.get("guardrails") or []:
                args += ["--guardrail", str(g)]
            if a.get("sequential"):
                args.append("--sequential")
            for k in ("control", "split", "metric", "exposure", "correction", "segment_field", "seed", "look", "looks",
                      "spending", "fractions"):
                if a.get(k) not in (None, ""):
                    args += ["--" + k.replace("_", "-"), str(a[k])]
            if a.get("covariate"):
                cov = str(a["covariate"])
                # anything that looks like a path is a file: absolute and regular, never a relative ../ walk
                if os.path.isabs(cov) or "/" in cov or "\\" in cov or cov.lower().endswith((".json", ".csv")):
                    cov = _regular_file(cov, "covariate")
                args += ["--covariate", cov]
            if a.get("covariate_run"):
                args += ["--covariate-run", _contained_run(a["covariate_run"])]
        elif action == "plan":
            if run_dir:
                args += ["--run-dir", run_dir]
            elif a.get("baseline") is None:
                raise ValueError("plan needs baseline (e.g. 0.03) or run")
            for k in ("baseline", "mde_rel", "mde_abs", "arms", "daily", "control", "looks", "spending", "fractions"):
                if a.get(k) not in (None, ""):
                    args += ["--" + k.replace("_", "-"), str(a[k])]
        else:
            if not run_dir or not a.get("real"):
                raise ValueError("score needs run and real (absolute path of abtest.json)")
            args += ["--run-dir", run_dir, "--real", _regular_file(a["real"], "real")]
            if a.get("control"):
                args += ["--control", str(a["control"])]
            if a.get("map"):
                args += ["--map", str(a["map"])]
        return _cli_result(sh(args, timeout=300))
    if name == "experiment_sync":
        try:
            if any(a.get(k) for k in ("base_url", "api_url", "allow_custom_host")):
                raise ValueError("the API host is not a tool argument (the key would go wherever it points); a "
                                 "self-hosted instance is set on the server with GROWTHBOOK_API_URL or POSTHOG_HOST")
            run_dir = _contained_run(a.get("run"))
            platform = a.get("platform")
            if platform not in ("growthbook", "posthog"):
                raise ValueError("platform must be growthbook or posthog")
            exp = str(a.get("experiment") or "").strip()
            if not exp or len(exp) > 200 or any(ch in exp for ch in "/?#\\"):
                raise ValueError("experiment must be a plain id")
            if any(os.path.islink(os.path.join(run_dir, f)) for f in
                   ("abtest.json", "abtest.prev.json", "experiment_sync.json")):
                raise ValueError("refusing to write through a link in the run folder")
            _contained_write(os.path.join(run_dir, "abtest.json"))
        except ValueError as e:
            return {"error": str(e)}
        args = ["cli", "experiment-sync", "pull", "--platform", platform, "--experiment", exp, "--run-dir", run_dir]
        for k, flag in (("project", "--project"), ("metric", "--metric"), ("control", "--control"), ("map", "--map")):
            if a.get(k):
                args += [flag, str(a[k])[:300]]
        for g in a.get("guardrails") or []:
            args += ["--guardrail", str(g)[:200]]
        return _cli_result(sh(args, timeout=300))
    if name == "mmm":
        action = a.get("action")
        try:
            runs = os.path.realpath(_runs_root())
            if action == "export_priors":
                ab = _regular_file(a.get("abtest"), "abtest")
                if a.get("spend") in (None, ""):
                    raise ValueError("export_priors needs spend")
                folder = os.path.dirname(ab) if _inside(os.path.dirname(ab), runs) else runs
                os.makedirs(folder, exist_ok=True)
                out = _contained_write(os.path.join(folder, "priors.json"))
                args = ["cli", "mmm", "export-priors", "--abtest", ab, "--spend", str(float(a["spend"])), "--out", out]
                for k in ("channel", "variant"):
                    if a.get(k):
                        args += ["--" + k, str(a[k])[:120]]
                if a.get("value_per_conversion") not in (None, ""):
                    args += ["--value-per-conversion", str(float(a["value_per_conversion"]))]
                if a.get("allow_null"):
                    args.append("--allow-null")
            elif action == "import_curves":
                src = _regular_file(a.get("file"), "file")
                os.makedirs(runs, exist_ok=True)
                out = _contained_write(os.path.join(runs, "mmm_curves.json"))
                args = ["cli", "mmm", "import-curves", "--file", src, "--out", out]
                if a.get("source"):
                    args += ["--source", str(a["source"])[:200]]
            elif action == "budget":
                if a.get("total") in (None, ""):
                    raise ValueError("budget needs total")
                out = _contained_write(os.path.join(runs, "mmm_budget.json"))
                args = ["cli", "mmm", "budget", "--total", str(float(a["total"])), "--runs", runs, "--out", out]
                if a.get("step") not in (None, ""):
                    args += ["--step", str(float(a["step"]))]
            else:
                raise ValueError("action must be export_priors, import_curves or budget")
        except (ValueError, TypeError) as e:
            return {"error": str(e)}
        return _cli_result(sh(args, timeout=300))
    if name == "human_panel":
        action = a.get("action")
        try:
            if action not in ("export", "import"):
                raise ValueError("action must be export or import")
            run_dir = _contained_run(a.get("run"))
            args = ["cli", "panel", action, "--run-dir", run_dir]
            if action == "export":
                fmt = a.get("format") or "qualtrics"
                if fmt not in ("qualtrics", "csv"):
                    raise ValueError("format must be qualtrics or csv")
                out = _contained_write(os.path.join(run_dir, "panel_survey.txt" if fmt == "qualtrics"
                                                    else "panel_survey.csv"), suffix=".txt" if fmt == "qualtrics"
                                       else ".csv")
                _contained_write(os.path.join(run_dir, "panel_export.json"))   # the manifest written beside it
                args += ["--format", fmt, "--out", out]
            else:
                answers = _regular_file(a.get("answers"), "answers")
                out = _contained_write(os.path.join(run_dir, "real_answers.csv"), suffix=".csv")
                _contained_write(os.path.join(run_dir, "panel_import.json"))
                args += ["--answers", answers, "--out", out]
                for m in a.get("map") or []:
                    if "=" not in str(m):
                        raise ValueError("map entries look like y=Q1")
                    args += ["--map", str(m)[:200]]
        except ValueError as e:
            return {"error": str(e)}
        return _cli_result(sh(args, timeout=300))
    if name == "scorecard":
        try:
            if a.get("runs"):
                runs = _contained_dir(str(a["runs"]))         # scorecard.json/.md are written here
            else:
                runs = os.path.realpath(_runs_root())
                if not os.path.isdir(runs):
                    return {"error": f"no runs folder at {runs}"}
            ledger = _regular_file(a["ledger"], "ledger") if a.get("ledger") else None
        except ValueError as e:
            return {"error": str(e)}
        args = ["cli", "scorecard", "--runs", runs, "--out", os.path.join(runs, "scorecard.json")]
        if ledger:
            args += ["--ledger", ledger]
        return _cli_result(sh(args, timeout=300))
    if name == "geo_holdout":
        action = a.get("action")
        if action not in ("plan", "analyze"):
            return {"error": "action must be plan or analyze"}
        try:
            hist = _regular_file(a.get("history"), "history")      # reads may sit outside mirofish_runs
            run_dir = _contained_run(a["run"]) if a.get("run") else None
            if a.get("out"):
                out = _contained_write(a["out"])
            elif run_dir and action == "plan":
                out = _contained_write(os.path.join(run_dir, "geo_plan.json"))
            else:
                stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.splitext(os.path.basename(hist))[0])[:60] or "history"
                os.makedirs(os.path.join(_runs_root(), "geo"), exist_ok=True)
                out = _contained_write(os.path.join(_contained_dir(os.path.join(_runs_root(), "geo")),
                                                    f"geo_{action}_{stem}.json"))
        except ValueError as e:
            return {"error": str(e)}
        if action == "analyze" and not (a.get("treated") and a.get("start")):
            return {"error": "analyze needs treated (A,B) and start (e.g. 2026-11-01)"}
        args = ["cli", "geo", action, "--history", hist, "--out", out]
        if run_dir and action == "plan":
            args += ["--run-dir", run_dir]
        for k in ("kpi", "date_col", "market_col", "treat", "treated", "weeks", "lift", "sims", "seed", "start", "end"):
            if a.get(k) not in (None, ""):
                args += ["--" + k.replace("_", "-"), str(a[k])]
        return _cli_result(sh(args, timeout=600))
    if name == "calibrate_regression":
        model = a.get("model")
        if model not in ("logistic", "conjoint"):
            return {"error": "model must be logistic or conjoint"}
        try:
            run_dir = _contained_run(a.get("run"))
            real = _regular_file(a.get("real_csv"), "real_csv")
            out = _contained_write(os.path.join(run_dir, f"calibration_{model}.json"))
        except ValueError as e:
            return {"error": str(e)}
        args = ["cli", "calibrate-regression", "--run-dir", run_dir, "--real", real, "--model", model, "--out", out]
        if model == "logistic":
            if a.get("by"):
                args += ["--by", *[str(x) for x in a["by"]]]
            if a.get("field"):
                args += ["--field", str(a["field"])]
            if a.get("map"):
                args += ["--map", *[str(x) for x in a["map"]]]
        elif a.get("price_attribute"):
            args += ["--price-attribute", str(a["price_attribute"])]
        return _cli_result(sh(args, timeout=600))
    if name == "creative_metrics":
        files = a.get("ads")
        if isinstance(files, str):
            files = [files]
        if not isinstance(files, list) or not files or len(files) > 10:
            return {"error": "ads must list 1 to 10 absolute export paths"}
        try:
            ads = [_regular_file(f, "ads") for f in files]          # reads may sit outside mirofish_runs
            if a.get("out"):
                out = _contained_write(a["out"])
            elif a.get("run"):
                out = _contained_write(os.path.join(_contained_run(a["run"]), "creative_metrics.json"))
            else:
                stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.splitext(os.path.basename(ads[0]))[0])[:60] or "ads"
                os.makedirs(os.path.join(_runs_root(), "creative_metrics"), exist_ok=True)
                out = _contained_write(os.path.join(_contained_dir(os.path.join(_runs_root(), "creative_metrics")),
                                                    f"creative_metrics_{stem}.json"))
        except ValueError as e:
            return {"error": str(e)}
        platform = a.get("platform") or "auto"
        if platform not in ("auto", "meta", "tiktok", "google"):
            return {"error": "platform must be auto, meta, tiktok or google"}
        order = a.get("date_order")
        if order not in (None, "", "dmy", "mdy"):
            return {"error": "date_order must be dmy or mdy"}
        return _cli_result(sh(["cli", "creative-metrics", "--ads", *ads, "--platform", platform, "--out", out]
                              + (["--date-order", order] if order else []), timeout=300))
    if name == "bass":
        try:
            run_dir = _contained_run(a.get("run"))
            real = _regular_file(a["score"], "score") if a.get("score") else None
        except ValueError as e:
            return {"error": str(e)}
        args = ["cli", "bass", "--run-dir", run_dir]
        if real:
            return _cli_result(sh(args + ["--score", real], timeout=300))
        if a.get("market_size") not in (None, ""):
            args += ["--market-size", str(float(a["market_size"]))]
        if a.get("periods"):
            args += ["--periods", str(max(4, min(520, int(a["periods"]))))]
        args.append("--lock" if a.get("lock") else "--no-lock")
        return _cli_result(sh(args, timeout=300))
    if name in ("forecast_lock", "forecast_score"):
        try:
            run_dir = _contained_run(a.get("run"))
        except ValueError as e:
            return {"error": str(e)}
        ledger = _forecast_ledger_path()
        args = ["cli", "forecast", "lock" if name == "forecast_lock" else "score", "--run-dir", run_dir, "--ledger", ledger]
        if name == "forecast_lock":
            if a.get("note"):
                args += ["--note", str(a["note"])]
            if a.get("due"):
                args += ["--due", str(a["due"])]
            return _cli_result(sh(args, timeout=120))
        if not isinstance(a.get("actual"), dict):
            return {"error": "actual must be an object: {rate, segment_rates, message_rates, creative_rates, decision_held}"}
        if a.get("source"):
            args += ["--source", str(a["source"])]
        fd, tmp = tempfile.mkstemp(suffix=".json", prefix="forecast_actual_")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(a["actual"], fh)
            return _cli_result(sh(args + ["--actual", "@" + tmp], timeout=120))
        finally:
            os.remove(tmp)
    if name == "norms":
        action = a.get("action")
        if action not in ("build", "show"):
            return {"error": "action must be build or show"}
        runs = os.path.realpath(_runs_root())
        if action == "build":
            if not os.path.isdir(runs):
                return {"error": f"no runs folder at {runs}"}
            return _cli_result(sh(["cli", "norms", "build", "--runs", runs], timeout=300))
        try:
            run_dir = _contained_run(a.get("run"))
        except ValueError as e:
            return {"error": str(e)}
        args = ["cli", "norms", "show", "--run-dir", run_dir, "--runs", runs]
        for k in ("category", "platform", "market"):
            if a.get(k):
                args += ["--" + k, str(a[k])[:120]]
        return _cli_result(sh(args, timeout=300))
    if name == "run_query":                       # [run-index]
        try:
            run_dir = _contained_run(a.get("run"))
        except ValueError as e:
            return {"error": str(e)}
        given = [k for k in ("ask", "spec", "search", "graph") if a.get(k)]
        if len(given) > 1:
            return {"error": "give one of ask, spec, search or graph (or none for the results summary)"}
        args = ["cli", "query", "--run-dir", run_dir]
        if a.get("ask"):
            args += ["--ask", str(a["ask"])[:400]]
        elif a.get("spec"):
            if not isinstance(a["spec"], dict):
                return {"error": "spec must be an object"}
            args += ["--spec", json.dumps(a["spec"])[:4000]]
        elif a.get("search"):
            args += ["--search", str(a["search"])[:400]]
            if isinstance(a.get("filters"), dict):
                args += ["--filters", json.dumps(a["filters"])[:2000]]
        elif a.get("graph"):
            if not isinstance(a["graph"], dict):
                return {"error": "graph must be an object"}
            args += ["--graph", json.dumps(a["graph"])[:2000]]
        return _cli_result(sh(args, timeout=300))
    if name == "library":
        action = a.get("action")
        if action not in ("index", "search", "stats"):
            return {"error": "action must be index, search or stats"}
        try:
            runs = _contained_dir(str(a["runs"])) if a.get("runs") else os.path.realpath(_runs_root())
        except ValueError as e:
            return {"error": str(e)}
        if not os.path.isdir(runs):
            return {"error": f"no runs folder at {runs}"}
        args = ["cli", "library", action, "--runs", runs]
        if action == "search":
            if not str(a.get("q") or "").strip():
                return {"error": "search needs q: the words to find"}
            args += ["--q", str(a["q"])[:300]]
        return _cli_result(sh(args, timeout=300))
    if name == "triage":
        try:
            run_dir = _contained_run(a.get("run"))
        except ValueError as e:
            return {"error": str(e)}
        args = ["cli", "triage", "--run-dir", run_dir]
        if a.get("top"):
            args += ["--top", str(int(a["top"]))]
        for k in ("baseline", "daily"):
            if a.get(k) not in (None, ""):
                args += ["--" + k, str(float(a[k]))]
        for k in ("control", "source"):
            if a.get(k):
                args += ["--" + k, str(a[k])]
        return _cli_result(sh(args, timeout=300))
    if name == "cli":
        bad = custom_host_flag(a.get("args"))
        if bad:
            raise ValueError(f"{bad} is not available here: the experiment platform's key goes only to its own host "
                             "or the one set on the server (GROWTHBOOK_API_URL, POSTHOG_HOST)")
        return job(["cli", *[str(x) for x in a["args"]]], "cli " + " ".join(map(str, a["args"][:2])))
    raise ValueError(f"unknown tool {name}")


# --------------------------------------------------------------------------
# protocol: sessions, requests to the client (elicitation), tasks
# --------------------------------------------------------------------------
#
# Two protocol eras are served:
# * handshake (initialize; 2024-11-05 .. 2025-11-25): client capabilities come from initialize. Elicitation is a
#   server-to-client `elicitation/create` request (2025-06-18+), awaited on its own thread so the loop keeps reading.
#   Tasks are the 2025-11-25 tasks utility: `capabilities.tasks.requests.tools.call`, `params.task`, tasks/get,
#   tasks/result, tasks/cancel.
# * stateless (2026-07-28): capabilities ride on each request's _meta. Elicitation is a multi round-trip request
#   (an InputRequiredResult, retried with inputResponses). Tasks are the Tasks extension `io.modelcontextprotocol/tasks`
#   (ext-tasks v0.2.2): resultType "task", tasks/get carries the result, tasks/update, tasks/cancel.
# Spend approval is settled on the original tools/call, before a task exists (the extension's rule for input a server
# needs "before returning a CreateTaskResult"), so MarketMirror tasks never sit in input_required.

TASKS_EXT = "io.modelcontextprotocol/tasks"
META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CAPS = "io.modelcontextprotocol/clientCapabilities"
RELATED_TASK = "io.modelcontextprotocol/related-task"
# tools that start a background job(); choice tests join when their job-backed tools land
# (backend/claude_cli/tests/test_mcp_long_tools.py checks every job-backed tool is listed here).
# A listed tool may still answer synchronously (ask_buyers action "ask", a declined spend): call_tool returns
# the plain result when no job_id comes back, so task clients get no task for those calls.
LONG_TOOLS = {"market_test", "study", "run_test", "pitch", "email_test", "website_test", "ad_patterns", "quickstart",
              "setup", "cli", "creative_check", "brain_response", "intake", "ask_buyers", "page_test", "twins"}
TASK_TTL_MS, TASK_MAX_TTL_MS, POLL_MS = 24 * 3600 * 1000, 7 * 24 * 3600 * 1000, 5000
ELICIT_TIMEOUT = _env_float("MARKET_MIRROR_ELICIT_TIMEOUT", 600)
SERVER_INFO = {"name": "market-mirror", "version": "0.5.0"}
INSTRUCTIONS = ("MarketMirror tests marketing and sales decisions on simulated buyers. Start with doctor; run setup if "
                "the engine is missing; use market_test for everything; show the user the personas before approving "
                "spend; report results as simulated directions with their margins.")


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code, self.data = code, data

    def body(self) -> Dict[str, Any]:
        return {"code": self.code, "message": str(self), **({"data": self.data} if self.data is not None else {})}


class NeedInput(Exception):
    """Raised inside a stateless-era request that needs the user: answered with an InputRequiredResult."""

    def __init__(self, requests: Dict[str, Any]):
        super().__init__("input required")
        self.requests = requests


class Session:
    """What one client negotiated in initialize (stdio has one; HTTP one per Mcp-Session-Id)."""

    def __init__(self, sid: str = "anonymous"):
        self.id, self.caps, self.protocol = sid, {}, None
        self.last_used = time.monotonic()


class Ctx:
    """One incoming request: its session, how to reach the client (None: the transport cannot), and its era."""

    def __init__(self, session: Optional[Session] = None, send=None):
        self.session, self.send = session or Session(), send
        self.meta: Dict[str, Any] = {}
        self.responses: Dict[str, Any] = {}

    def bind(self, params: Dict[str, Any]) -> "Ctx":
        self.meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        self.responses = params.get("inputResponses") if isinstance(params.get("inputResponses"), dict) else {}
        return self

    @property
    def stateless(self) -> bool:
        return META_VERSION in self.meta or META_CAPS in self.meta

    @property
    def caps(self) -> Dict[str, Any]:
        caps = self.meta.get(META_CAPS) if self.stateless else self.session.caps
        return caps if isinstance(caps, dict) else {}

    @property
    def owner(self) -> str:
        return "stateless" if self.stateless else self.session.id

    def can_elicit(self) -> bool:
        e = self.caps.get("elicitation")
        if not isinstance(e, dict) or (e and "form" not in e):       # {} means form mode only
            return False
        return self.stateless or self.send is not None

    def tasks(self) -> Optional[str]:
        """'v2' (Tasks extension, per request), 'v1' (2025-11-25 tasks, from initialize) or None."""
        if self.stateless:
            return "v2" if TASKS_EXT in (self.caps.get("extensions") or {}) else None
        declared = isinstance(self.caps.get("tasks"), dict) or TASKS_EXT in (self.caps.get("extensions") or {})
        return "v1" if declared and self.session.protocol == "2025-11-25" else None

    def elicit(self, key: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if self.stateless:
            answer = self.responses.get(key)
            if isinstance(answer, dict):
                return answer
            raise NeedInput({key: {"method": "elicitation/create", "params": params}})
        return ask_client(self.send, "elicitation/create", params)


PENDING: Dict[str, Dict[str, Any]] = {}
_request_ids = itertools.count(1)


def ask_client(send, method: str, params: Dict[str, Any], timeout: Optional[float] = None) -> Dict[str, Any]:
    """Send a request to the client and wait for its response on this thread only (others keep being served)."""
    rid = f"mm-{next(_request_ids)}"
    slot: Dict[str, Any] = {"done": threading.Event(), "msg": None}
    PENDING[rid] = slot
    try:
        send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        if not slot["done"].wait(ELICIT_TIMEOUT if timeout is None else timeout):
            return {"action": "cancel", "reason": "no answer from the client"}
    finally:
        PENDING.pop(rid, None)
    msg = slot["msg"] or {}
    if "error" in msg:
        return {"action": "cancel", "reason": (msg.get("error") or {}).get("message") or "client error"}
    return msg.get("result") if isinstance(msg.get("result"), dict) else {}


def route_response(msg: Dict[str, Any]) -> bool:
    slot = PENDING.get(str(msg.get("id")))
    if slot is None:
        return False
    slot["msg"] = msg
    slot["done"].set()
    return True


def drop_pending(reason: str) -> None:
    for slot in list(PENDING.values()):
        slot["msg"] = {"error": {"code": -32000, "message": reason}}
        slot["done"].set()


def tool_result(res: Any, is_error: bool = False) -> Dict[str, Any]:
    text = res if isinstance(res, str) else json.dumps(res, ensure_ascii=False, indent=2, default=str)
    out: Dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": is_error}
    if isinstance(res, dict):
        out["structuredContent"] = res
    elif isinstance(res, list):
        out["structuredContent"] = {"items": res}
    return out


# ---- tasks: a durable handle over a job() ----------------------------------

TASKS: Dict[str, Dict[str, Any]] = {}
TASK_LOCK = threading.Lock()
CLOSED = threading.Event()
TERMINAL = {"completed", "failed", "cancelled"}


def _jobs_dir() -> str:
    return os.path.join(os.path.expanduser("~"), ".market-mirror", "jobs")


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _write_json(path: str, data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _save_task(t: Dict[str, Any]) -> None:
    _write_json(os.path.join(_jobs_dir(), "tasks", t["taskId"] + ".json"), t)


def create_task(era: str, owner: str, ttl_ms: int, job_id: Optional[str] = None,
                final: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    now = time.time()
    proc = (JOBS.get(job_id) or {}).get("proc") if job_id else None
    t = {"taskId": secrets.token_urlsafe(18), "era": era, "owner": owner, "created": now, "updated": now,
         "ttl_ms": ttl_ms, "job_id": job_id, "pid": proc.pid if proc else None, "final": final,
         "cancelled": False, "status": "working"}
    with TASK_LOCK:
        TASKS[t["taskId"]] = t
    _save_task(t)        # durable before the CreateTaskResult goes out
    return t


def get_task(task_id: Any, ctx: Ctx) -> Dict[str, Any]:
    t = TASKS.get(str(task_id or ""))
    if t is None and str(task_id or "").replace("-", "").replace("_", "").isalnum():
        try:
            with open(os.path.join(_jobs_dir(), "tasks", f"{task_id}.json"), encoding="utf-8") as f:
                t = TASKS.setdefault(str(task_id), json.load(f))      # a task from before a server restart
        except (OSError, ValueError):
            t = None
    if t is None or t.get("owner") != ctx.owner:
        raise RpcError(-32602, "Failed to retrieve task: Task not found")
    if t["ttl_ms"] is not None and time.time() > t["created"] + t["ttl_ms"] / 1000:
        raise RpcError(-32602, "Failed to retrieve task: Task has expired")
    return t


def task_state(t: Dict[str, Any]) -> tuple:
    """(status, CallToolResult or None, statusMessage) of a task, read from its job."""
    if t["cancelled"]:
        return "cancelled", None, "The task was cancelled by request."
    res = t["final"]
    if res is None:
        js = job_status(t["job_id"])
        if js.get("status") == "running":
            tail = js.get("log_tail") or []
            return "working", None, (tail[-1] if tail else f"{js.get('label')} is running")[-300:]
        if js.get("status") == "cancelled":
            return "cancelled", None, "The job was cancelled."
        res = tool_result(js, is_error=js.get("status") != "done")
    # 2025-11-25: a tool result with isError fails the task; the extension keeps it completed (failed = JSON-RPC errors)
    status = "failed" if res.get("isError") and t["era"] == "v1" else "completed"
    return status, res, ("The tool reported an error; see the result." if res.get("isError") else "Finished.")


def task_view(t: Dict[str, Any]) -> tuple:
    status, res, message = task_state(t)
    with TASK_LOCK:
        if status != t["status"]:
            t["status"], t["updated"] = status, time.time()
            if status in TERMINAL and res is not None:
                t["final"] = res
            _save_task(t)
    view: Dict[str, Any] = {"taskId": t["taskId"], "status": status, "statusMessage": message,
                            "createdAt": _iso(t["created"]), "lastUpdatedAt": _iso(t["updated"])}
    if t["era"] == "v1":
        view.update(ttl=t["ttl_ms"], pollInterval=POLL_MS)
    else:
        view.update(ttlMs=t["ttl_ms"], pollIntervalMs=POLL_MS)
        if status == "completed":
            view["result"] = res
    return view, res


def cancel_task(t: Dict[str, Any]) -> None:
    proc = (JOBS.get(t["job_id"]) or {}).get("proc") if t["job_id"] else None
    pid = proc.pid if proc else t.get("pid")
    if pid and hasattr(os, "killpg"):
        try:
            os.killpg(pid, signal.SIGTERM)         # the worker leads its own process group (see job())
        except OSError:
            pass
    if t["job_id"]:
        meta = os.path.join(_jobs_dir(), f"{t['job_id']}.json")
        try:
            with open(meta, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("status") == "running":
                data.update(status="cancelled", finished=time.time(), elapsed_s=round(time.time() - data["started"], 2))
                _write_json(meta, data)
        except (OSError, ValueError, KeyError):
            pass
    with TASK_LOCK:
        t["cancelled"], t["status"], t["updated"] = True, "cancelled", time.time()
        _save_task(t)


def tasks_method(method: str, p: Dict[str, Any], ctx: Ctx) -> Dict[str, Any]:
    era = ctx.tasks()
    if era is None and ctx.stateless:
        raise RpcError(-32021, "Missing required client capability",
                       {"requiredCapabilities": {"extensions": {TASKS_EXT: {}}}})
    if era is None or (era == "v1" and method == "tasks/update") or (era == "v2" and method == "tasks/result"):
        raise RpcError(-32601, f"method not found: {method}")
    t = get_task(p.get("taskId"), ctx)
    if method == "tasks/get":
        return task_view(t)[0]
    if method == "tasks/update":
        return {}                     # MarketMirror tasks never ask for input mid-flight; stray responses are ignored
    if method == "tasks/cancel":
        view, _ = task_view(t)
        if view["status"] in TERMINAL:
            if era == "v1":
                raise RpcError(-32602, f"Cannot cancel task: already in terminal status '{view['status']}'")
            return {}
        cancel_task(t)
        return task_view(t)[0] if era == "v1" else {}
    # tasks/result (2025-11-25): block this request's thread until the task is terminal
    while True:
        view, res = task_view(t)
        if view["status"] in TERMINAL:
            res = res or tool_result({"status": "cancelled", "taskId": t["taskId"]}, is_error=True)
            return {**res, "_meta": {RELATED_TASK: {"taskId": t["taskId"]}}}
        if CLOSED.wait(1.0):
            raise RpcError(-32603, "server shutting down")
        get_task(t["taskId"], ctx)        # raises once the task expires


def call_tool(p: Dict[str, Any], ctx: Ctx) -> Dict[str, Any]:
    name, args = p.get("name"), p.get("arguments") or {}
    era = ctx.tasks()
    if era == "v1" and p.get("task") is not None and name not in LONG_TOOLS:
        raise RpcError(-32601, f"tool {name} does not support task-augmented calls")
    as_task = (era == "v1" and isinstance(p.get("task"), dict)) or (era == "v2" and name in LONG_TOOLS)
    try:
        res, err = call(name, args, ctx), False
    except NeedInput:
        raise
    except Exception as e:  # noqa: BLE001 - surfaced to the client as a tool error
        res, err = {"error": str(e), "error_type": type(e).__name__}, True
    job_id = res.get("job_id") if isinstance(res, dict) and not err and "result_path" in res else None
    if not as_task or (era == "v2" and not job_id):
        # the extension lets the server answer synchronously; nothing ran in the background (e.g. spend declined)
        out = tool_result(res, err)
        if err:
            out["content"][0]["text"] = f"{res['error_type']}: {res['error']}"
        return out
    ttl = TASK_TTL_MS
    if era == "v1" and isinstance(p["task"].get("ttl"), (int, float)):
        ttl = int(min(max(p["task"]["ttl"], 60_000), TASK_MAX_TTL_MS))
    t = create_task(era, ctx.owner, ttl, job_id=job_id, final=None if job_id else tool_result(res, err))
    view, _ = task_view(t)
    if era == "v1":
        return {"task": view, "_meta": {"io.modelcontextprotocol/model-immediate-response":
                                         f"{name} is running as task {t['taskId']}; its result comes from tasks/result."}}
    return {**view, "resultType": "task"}


def _route(method: str, p: Dict[str, Any], ctx: Ctx) -> Dict[str, Any]:
    if method == "initialize":
        requested = p.get("protocolVersion")
        ctx.session.protocol = requested if requested in SUPPORTED_PROTOCOLS else PROTOCOL
        ctx.session.caps = p.get("capabilities") if isinstance(p.get("capabilities"), dict) else {}
        caps: Dict[str, Any] = {"tools": {}, "resources": {}, "prompts": {}}
        if ctx.tasks() == "v1":           # only to clients that declared tasks on a protocol that has them
            caps["tasks"] = {"cancel": {}, "requests": {"tools": {"call": {}}}}
        return {"protocolVersion": ctx.session.protocol, "capabilities": caps, "serverInfo": SERVER_INFO,
                "instructions": INSTRUCTIONS}
    if method == "server/discover":
        return {"supportedVersions": sorted(SUPPORTED_PROTOCOLS | STATELESS_PROTOCOLS),
                "capabilities": {"tools": {}, "resources": {}, "prompts": {}, "extensions": {TASKS_EXT: {}}},
                "_meta": {"io.modelcontextprotocol/serverInfo": SERVER_INFO}, "instructions": INSTRUCTIONS}
    if method == "ping":
        return {}
    if method == "tools/list":
        if ctx.tasks() != "v1":
            return {"tools": TOOLS}
        return {"tools": [{**t, "execution": {"taskSupport": "optional"}} if t["name"] in LONG_TOOLS else t for t in TOOLS]}
    if method in ("resources/list", "resources/read", "resources/templates/list", "prompts/list", "prompts/get"):
        try:
            if method == "resources/list":
                resources, nxt = list_resources(p.get("cursor"))
                return {"resources": resources, **({"nextCursor": nxt} if nxt else {})}
            if method == "resources/templates/list":
                return {"resourceTemplates": [{"uriTemplate": "marketmirror://runs/{run}/{file}", "name": "Run file",
                                               "description": "A file of a MarketMirror run: " + ", ".join(RUN_RESOURCES)}]}
            if method == "resources/read":
                return read_resource(str(p.get("uri") or ""))
            if method == "prompts/list":
                return {"prompts": list_prompts()}
            return get_prompt(str(p.get("name") or ""), p.get("arguments") or {})
        except (ValueError, OSError) as e:
            raise RpcError(-32602, str(e))
    if method == "tools/call":
        return call_tool(p, ctx)
    if method in ("tasks/get", "tasks/result", "tasks/cancel", "tasks/update"):
        return tasks_method(method, p, ctx)
    raise RpcError(-32601, f"method not found: {method}")


def dispatch(msg: Dict[str, Any], ctx: Optional[Ctx] = None) -> Optional[Dict[str, Any]]:
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return None  # notification
    p = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    ctx = (ctx or Ctx()).bind(p)
    try:
        result = _route(method, p, ctx)
    except RpcError as e:
        return {"jsonrpc": "2.0", "id": mid, "error": e.body()}
    except NeedInput as e:
        result = {"resultType": "input_required", "inputRequests": e.requests}
    if ctx.stateless and isinstance(result, dict):
        result.setdefault("resultType", "complete")
    return {"jsonrpc": "2.0", "id": mid, "result": result}


# ---- stdio ------------------------------------------------------------------

STDIO = Session("stdio")
_stdout_lock = threading.Lock()
THREADED = {"tools/call", "tasks/result"}     # may wait on the user or a job; everything else answers inline


def write_out(msg: Dict[str, Any]) -> None:
    with _stdout_lock:
        sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def reply(msg_id: Any, result: Any = None, error: Optional[Dict[str, Any]] = None) -> None:
    write_out({"jsonrpc": "2.0", "id": msg_id, **({"error": error} if error else {"result": result})})


def handle(msg: Dict[str, Any]) -> None:
    if "method" not in msg and "id" in msg:      # the client's answer to one of our requests
        route_response(msg)
        return
    out = dispatch(msg, Ctx(STDIO, write_out))
    if out is not None:
        write_out(out)


# ---- loopback HTTP ------------------------------------------------------------

SESSIONS: Dict[str, Session] = {}
_sessions_lock = threading.Lock()
DEFAULT_SESSION_TTL = 3600.0


def _session_ttl() -> float:
    raw = os.environ.get("MARKET_MIRROR_SESSION_TTL")
    if not raw:
        return DEFAULT_SESSION_TTL
    try:
        val = float(raw)
        if math.isfinite(val) and val > 0:
            return val
    except ValueError:
        pass
    print(f"invalid MARKET_MIRROR_SESSION_TTL={raw!r}; using {DEFAULT_SESSION_TTL}s", file=sys.stderr)
    return DEFAULT_SESSION_TTL


def _prune_sessions(ttl: float, now: Optional[float] = None) -> int:
    if ttl <= 0:
        return 0
    cutoff = (time.monotonic() if now is None else now) - ttl
    expired = [sid for sid, sess in SESSIONS.items() if sess.last_used <= cutoff]
    for sid in expired:
        SESSIONS.pop(sid, None)
    return len(expired)


def serve_http(port: int, token: str, session_ttl: Optional[float] = None) -> None:
    """MCP Streamable HTTP on authenticated loopback only. A request that needs the user is answered as an SSE
    stream carrying our elicitation/create first; the client POSTs its answer, then the result follows."""
    if not token or len(token) < 24:
        raise ValueError("MCP bearer token must contain at least 24 characters")
    ttl = _session_ttl() if session_ttl is None else session_ttl

    class Handler(BaseHTTPRequestHandler):
        def _authorize(self) -> bool:
            if self.path != "/mcp":
                self.send_error(404)
                return False
            given = self.headers.get("Authorization", "")
            if not hmac.compare_digest(given, "Bearer " + token):
                self.send_response(401)
                self.send_header("WWW-Authenticate", "Bearer")
                self.end_headers()
                return False
            origin = self.headers.get("Origin", "")
            if origin and not (origin.startswith("http://127.0.0.1:") or origin.startswith("http://localhost:")):
                self.send_error(403)
                return False
            return True

        def do_POST(self):
            if not self._authorize():
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if size <= 0 or size > 1_000_000:
                    raise ValueError("invalid request size")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError("JSON-RPC request must be an object")
            except (ValueError, UnicodeDecodeError) as e:
                self.send_error(400, str(e))
                return
            initialize = body.get("method") == "initialize"
            sid = self.headers.get("Mcp-Session-Id")
            proto_hdr = self.headers.get("MCP-Protocol-Version")
            with _sessions_lock:
                _prune_sessions(ttl)
                existing = SESSIONS.get(sid) if sid else None
                if sid and existing is None:
                    self.send_error(404, "unknown session")
                    return
                if existing is not None:
                    if proto_hdr and existing.protocol and proto_hdr != existing.protocol:
                        self.send_error(400, f"protocol version mismatch: expected {existing.protocol}")
                        return
                    existing.last_used = time.monotonic()
                elif proto_hdr and not initialize and proto_hdr not in (SUPPORTED_PROTOCOLS | STATELESS_PROTOCOLS):
                    self.send_error(400, f"unsupported protocol version: {proto_hdr}")
                    return
            if "method" not in body:
                if route_response(body):
                    self.send_response(202)
                    self.end_headers()
                else:
                    self.send_error(400, "no pending request with this id")
                return
            session = Session(secrets.token_urlsafe(24)) if initialize else (existing or Session())
            if body.get("id") is None:
                dispatch(body, Ctx(session))
                self.send_response(202)
                self.end_headers()
                return
            outbox: "queue.Queue[tuple]" = queue.Queue()
            sse_ok = "text/event-stream" in self.headers.get("Accept", "")
            ctx = Ctx(session, (lambda m: outbox.put(("msg", m))) if sse_ok else None)

            def work():
                try:
                    out = dispatch(body, ctx)
                except Exception as e:  # noqa: BLE001 - reported as a JSON-RPC internal error
                    out = {"jsonrpc": "2.0", "id": body.get("id"), "error": {"code": -32603, "message": str(e)}}
                outbox.put(("final", out))

            threading.Thread(target=work, daemon=True).start()
            kind, item = outbox.get()
            if kind == "final":
                payload = json.dumps(item, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                if initialize and "result" in item:
                    with _sessions_lock:
                        _prune_sessions(ttl)
                        session.last_used = time.monotonic()
                        SESSIONS[session.id] = session
                    self.send_header("Mcp-Session-Id", session.id)
                self.end_headers()
                self.wfile.write(payload)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            while True:
                self.wfile.write(b"event: message\ndata: " + json.dumps(item, ensure_ascii=False).encode("utf-8") + b"\n\n")
                self.wfile.flush()
                if kind == "final":
                    return
                kind, item = outbox.get()

        def do_DELETE(self):
            if not self._authorize():
                return
            sid = self.headers.get("Mcp-Session-Id")
            if not sid:
                self.send_error(400, "Mcp-Session-Id header required")
                return
            proto_hdr = self.headers.get("MCP-Protocol-Version")
            with _sessions_lock:
                _prune_sessions(ttl)
                existing = SESSIONS.get(sid)
                if existing is None:
                    self.send_error(404, "unknown session")
                    return
                if proto_hdr and existing.protocol and proto_hdr != existing.protocol:
                    self.send_error(400, f"protocol version mismatch: expected {existing.protocol}")
                    return
                SESSIONS.pop(sid, None)
            self.send_response(204)
            self.end_headers()

        def do_GET(self):
            self.send_error(405)

        def log_message(self, fmt, *args):
            print(fmt % args, file=sys.stderr)

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="MarketMirror MCP server")
    parser.add_argument("--http", action="store_true", help="serve authenticated MCP over loopback HTTP")
    parser.add_argument("--port", type=int, default=5061)
    parser.add_argument("--token-file", help="file containing a bearer token (required for --http)")
    opts = parser.parse_args()
    try:
        prune_jobs()
    except Exception:
        pass   # cleanup must never stop the server from starting
    if opts.http:
        if not opts.token_file:
            parser.error("--http requires --token-file")
        with open(opts.token_file, encoding="utf-8") as f:
            token = f.read().strip()
        serve_http(opts.port, token)
        return
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError as e:
            print(f"mcp: invalid JSON on stdin: {e}", file=sys.stderr)
            reply(None, error={"code": -32700, "message": "parse error"})
            continue
        if not isinstance(msg, dict):
            print("mcp: stdin message is not a JSON object", file=sys.stderr)
            reply(None, error={"code": -32600, "message": "invalid request"})
            continue
        if msg.get("method") in THREADED and msg.get("id") is not None:
            threading.Thread(target=handle, args=(msg,)).start()   # waits on the user or a job off the read loop
        else:
            handle(msg)
    CLOSED.set()                       # stdin closed: release waiters; finished calls still write their answers
    drop_pending("client closed the connection")


if __name__ == "__main__":
    main()
