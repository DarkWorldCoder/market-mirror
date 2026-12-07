"""The advisor (app/services/advisor.py): advice from a run's saved files, or across every run.

    GET  /api/advisor?run=<name>&scope=auto|run|workspace   free: reads saved files, no model call
    POST /api/advisor/explain {run?, scope?, approve_spend}   spend: one model call that explains the advice in plain
                                                              words; without approve_spend it answers 409 with the
                                                              estimate and runs nothing

In team mode a member sees advice only for the runs in their workspace's run index; the track record across runs
(scorecard, library, norms) scans the whole runs folder, so it is left out there.

/explain is throttled per workspace (EXPLAIN_LIMIT calls per EXPLAIN_WINDOW_S seconds, one at a time) and answers 429
with retry_after when the limit is reached; nothing is called then.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from typing import Deque, Dict

from flask import Blueprint, jsonify, request

from .. import auth
from ..services import advisor
from ..services.chat_agent import tools as chat_tools
from ..utils.logger import get_logger
from .runs import runs_root

advisor_bp = Blueprint("advisor", __name__)
logger = get_logger("mirofish.api.advisor")

def _setting(name: str, default: float, cast=int):
    """A number from the environment; anything unreadable falls back to the default instead of stopping the app at
    import (like chat_agent._turn_limit)."""
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = cast(raw)
    except ValueError:
        logger.warning("%s=%r is not a number; using %s", name, raw, default)
        return default
    if cast is float and (value != value or value in (float("inf"), float("-inf"))):
        logger.warning("%s=%r is not a finite number; using %s", name, raw, default)
        return default
    return value


# 0 or less turns explanations off (every request gets a clean 429); the window is at least one second
EXPLAIN_LIMIT = _setting("MM_ADVISOR_EXPLAIN_LIMIT", 6)
EXPLAIN_WINDOW_S = max(1.0, _setting("MM_ADVISOR_EXPLAIN_WINDOW_S", 600.0, float))
_EXPLAIN_LOCK = threading.Lock()
_EXPLAIN_CALLS: Dict[str, Deque[float]] = {}
_EXPLAIN_BUSY: set = set()


def _take_slot(workspace: str, now: float):
    """(ok, retry_after_s): one explain per workspace at a time, EXPLAIN_LIMIT per EXPLAIN_WINDOW_S."""
    if EXPLAIN_LIMIT <= 0:
        return False, None                     # explanations are switched off on this server
    with _EXPLAIN_LOCK:
        calls = _EXPLAIN_CALLS.setdefault(workspace, deque())
        while calls and now - calls[0] >= EXPLAIN_WINDOW_S:
            calls.popleft()
        if workspace in _EXPLAIN_BUSY:
            return False, 5
        if len(calls) >= EXPLAIN_LIMIT:
            return False, max(1, int(EXPLAIN_WINDOW_S - (now - calls[0])) + 1)
        calls.append(now)
        _EXPLAIN_BUSY.add(workspace)
        return True, 0


def _release_slot(workspace: str) -> None:
    with _EXPLAIN_LOCK:
        _EXPLAIN_BUSY.discard(workspace)


@advisor_bp.before_request
def protect():
    if request.path.startswith("/api/advisor"):
        return auth.require("editor" if request.method == "POST" else "viewer")


def ok(value, status: int = 200):
    response = jsonify(success=True, data=value)
    response.headers["Cache-Control"] = "no-store"
    return response, status


def fail(message: str, status: int = 400, **extra):
    return jsonify(success=False, error=message, **extra), status


def _advice(run, scope):
    scope_obj = auth.current_scope()
    limited = scope_obj is not None and scope_obj.runs is not None
    return advisor.advise(str(runs_root()), run or None, scope=scope or "auto",
                          allowed_run=auth.run_allowed if limited else None, allowed=chat_tools.refusal)


@advisor_bp.get("/api/advisor")
def get_advice():
    run, scope = request.args.get("run") or None, request.args.get("scope") or "auto"
    try:
        return ok(_advice(run, scope))
    except ValueError as e:
        return fail(str(e), 404 if "no saved run" in str(e) else 400)


@advisor_bp.post("/api/advisor/explain")
def explain():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return fail("Send a JSON object.")
    try:
        advice = _advice(body.get("run"), body.get("scope") or "auto")
    except ValueError as e:
        return fail(str(e), 404 if "no saved run" in str(e) else 400)
    est = advisor.estimate(advisor.EXPLAIN_CALLS, advisor.usd_per_call())
    if body.get("approve_spend") is not True:
        return fail("Explaining the advice makes one model call. Approve the spend first.", 409,
                    code="approval_needed", estimate=est)
    workspace = auth.workspace_id()
    allowed, retry = _take_slot(workspace, time.monotonic())
    if not allowed and retry is None:
        return fail("Plain-words explanations are switched off on this server (MM_ADVISOR_EXPLAIN_LIMIT). The advice "
                    "card itself is unchanged.", 429, code="explain_off")
    if not allowed:
        return fail(f"Explanations are limited to {EXPLAIN_LIMIT} every {max(1, int(EXPLAIN_WINDOW_S // 60))} minutes "
                    f"per workspace, one at a time. Try again in {retry} s.", 429, code="rate_limited", retry_after=retry)
    try:
        from ..utils.llm_client import LLMClient     # inside the try: a failed import still frees the slot
        text = LLMClient().chat(advisor.explain_messages(advice), temperature=0.3, max_tokens=700)
    except Exception as e:  # noqa: BLE001 - the provider's message never reaches the user verbatim
        logger.warning("advisor explain failed: %s", type(e).__name__)
        return fail("Your model could not explain the advice right now. The advice card itself is unchanged.", 502)
    finally:
        _release_slot(workspace)
    return ok({"explanation": str(text or "").strip()[:4000], "model_calls": 1, "estimate": est,
               "run": advice.get("run"), "kind": advice.get("kind")})
