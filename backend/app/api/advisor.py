"""The advisor (app/services/advisor.py): advice from a run's saved files, or across every run.

    GET  /api/advisor?run=<name>&scope=auto|run|workspace   free: reads saved files, no model call
    POST /api/advisor/explain {run?, scope?, approve_spend}   spend: one model call that explains the advice in plain
                                                              words; without approve_spend it answers 409 with the
                                                              estimate and runs nothing

In team mode a member sees advice only for the runs in their workspace's run index; the track record across runs
(scorecard, library) scans the whole runs folder, so it is left out there.
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from .. import auth
from ..services import advisor
from ..services.chat_agent import tools as chat_tools
from ..utils.logger import get_logger
from .runs import runs_root

advisor_bp = Blueprint("advisor", __name__)
logger = get_logger("mirofish.api.advisor")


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
    from ..utils.llm_client import LLMClient
    try:
        text = LLMClient().chat(advisor.explain_messages(advice), temperature=0.3, max_tokens=700)
    except Exception as e:  # noqa: BLE001 - the provider's message never reaches the user verbatim
        logger.warning("advisor explain failed: %s", type(e).__name__)
        return fail("Your model could not explain the advice right now. The advice card itself is unchanged.", 502)
    return ok({"explanation": str(text or "").strip()[:4000], "model_calls": 1, "estimate": est,
               "run": advice.get("run"), "kind": advice.get("kind")})
