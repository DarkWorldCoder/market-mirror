"""Autopilot endpoints of the chat agent: draft a plan from one goal, fill its inputs, approve it once (cap and outside
contact), then pause, resume, stop or change it while the server runs it. The browser polls the plan.

Every route resolves the caller with app/auth.py (the local token, or a signed-in member in team mode) and only
sees plans of the caller's workspace. Writes need an editor; reads a member.
"""
import re

from flask import Blueprint, jsonify, request

from .. import auth
from ..services.chat_agent import autopilot as A

chat_autopilot_bp = Blueprint("chat_autopilot", __name__)
BASE = "/api/workspace/autopilot/plans"


@chat_autopilot_bp.before_request
def protect():
    write = request.method not in ("GET", "HEAD", "OPTIONS")
    return auth.require("editor" if write else "viewer", write=write)


def ok(value, status=200):
    response = jsonify(success=True, data=value)
    response.headers["Cache-Control"] = "no-store"
    return response, status


def fail(error: A.PlanError):
    return jsonify(success=False, error=str(error)), getattr(error, "status", 400)


def _body():
    if request.content_length is not None and request.content_length > 200_000:
        raise A.PlanError("This request is too large.", 413)
    value = request.get_json(silent=True)
    return value if isinstance(value, dict) else {}


@chat_autopilot_bp.get(BASE)
def list_plans():
    session_id = request.args.get("session_id") or None
    if session_id is not None and not A.SESSION_ID.fullmatch(session_id):
        return jsonify(success=False, error="Send the chat's session id."), 400
    plans = A.service().list(auth.workspace_id(), session_id)
    return ok({"plans": [A.view(p) for p in plans]})


@chat_autopilot_bp.post(BASE)
def create():
    from . import chat_agent
    try:
        value = _body()
    except A.PlanError as e:
        return fail(e)
    if not chat_agent._take_slot():
        response = jsonify(success=False, error="Too many agent requests are running. Wait for one to finish, then try again.")
        response.headers["Retry-After"] = "5"
        return response, 429
    try:
        plan = A.service().create(value, workspace=auth.workspace_id(), user=auth.user_id())
    except A.PlanError as e:
        return fail(e)
    finally:
        chat_agent._free_slot()
    return ok(A.view(plan), 201)


@chat_autopilot_bp.get(BASE + "/<plan_id>")
def get(plan_id):
    try:
        plan = A.service().get(plan_id, auth.workspace_id())
    except A.PlanError as e:
        return fail(e)
    since = request.args.get("since")
    if since and re.fullmatch(r"\d{1,9}", since) and int(since) == plan["revision"]:
        return ok({"changed": False, "revision": plan["revision"], "status": plan["status"]})
    return ok(A.view(plan))


def _action(plan_id, fn):
    try:
        value = _body()
        return ok(A.view(fn(plan_id, value)))
    except A.PlanError as e:
        return fail(e)


@chat_autopilot_bp.post(BASE + "/<plan_id>/inputs")
def inputs(plan_id):
    return _action(plan_id, lambda pid, v: A.service().submit_inputs(pid, v.get("values"), workspace=auth.workspace_id()))


@chat_autopilot_bp.post(BASE + "/<plan_id>/approve")
def approve(plan_id):
    return _action(plan_id, lambda pid, v: A.service().approve(pid, v, workspace=auth.workspace_id(), user=auth.user_id()))


@chat_autopilot_bp.post(BASE + "/<plan_id>/pause")
def pause(plan_id):
    return _action(plan_id, lambda pid, v: A.service().pause(pid, workspace=auth.workspace_id()))


@chat_autopilot_bp.post(BASE + "/<plan_id>/resume")
def resume(plan_id):
    return _action(plan_id, lambda pid, v: A.service().resume(pid, v, workspace=auth.workspace_id(), user=auth.user_id()))


@chat_autopilot_bp.post(BASE + "/<plan_id>/stop")
def stop(plan_id):
    return _action(plan_id, lambda pid, v: A.service().stop(pid, workspace=auth.workspace_id()))


@chat_autopilot_bp.post(BASE + "/<plan_id>/change")
def change(plan_id):
    return _action(plan_id, lambda pid, v: A.service().change(pid, v, workspace=auth.workspace_id(), user=auth.user_id()))


@chat_autopilot_bp.post(BASE + "/<plan_id>/lift-cap")
def lift_cap(plan_id):
    """An editor lifts the spending cap a stopped plan still holds (the app asks to confirm first)."""
    return _action(plan_id, lambda pid, v: A.service().lift_cap(pid, workspace=auth.workspace_id(), user=auth.user_id()))
