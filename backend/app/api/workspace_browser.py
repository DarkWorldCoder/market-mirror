"""Guarded public browser observations and private screenshot artifacts."""
from flask import Blueprint, jsonify, request, send_file
from .setup import _guard
from ..services import workspace_browser as service

workspace_browser_bp = Blueprint("workspace_browser", __name__)


@workspace_browser_bp.before_request
def protect():
    denied = _guard(write=request.method != "GET")
    if denied:
        return denied
    if request.content_length and request.content_length > 4000:
        return jsonify(success=False, error="Browser observation request is too large"), 413


@workspace_browser_bp.after_request
def private(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@workspace_browser_bp.post("/api/workspace/browser/observe")
def observe():
    try:
        return jsonify(success=True, data=service.observe(request.get_json(silent=True)))
    except ValueError as error:
        return jsonify(success=False, error=str(error)), 400


@workspace_browser_bp.get("/api/workspace/browser/<session_id>/image")
def image(session_id):
    try:
        frame = int(request.args.get("frame", "0"))
        return send_file(service.image_path(session_id, frame), mimetype="image/png")
    except (LookupError, ValueError):
        return jsonify(success=False, error="Browser screenshot expired or was not found"), 404


# ---------------------------------------------------------------------------------------------- browser support
#
#   GET  /api/workspace/browser/support                             readiness (cached) and whether this caller may install
#   POST /api/workspace/browser/support/install {"confirm": true}   queue the install job (one at a time)
#   GET  /api/workspace/browser/support/install/<job_id>            progress lines and the final state
#
# Reading: this computer with the setup token, or any signed-in member in team mode. Installing: off with
# MM_ALLOW_BROWSER_INSTALL=0; otherwise this computer with the setup token, or in team mode a workspace owner.

from .. import auth  # noqa: E402
from ..services import browser_support as support  # noqa: E402

browser_support_bp = Blueprint("browser_support", __name__)


def install_permission():
    """(allowed, reason) for the resolved caller. Call after auth.require has set the scope."""
    if not support.install_enabled():
        return False, ("Installing browser support from the app is turned off on this server "
                       "(MM_ALLOW_BROWSER_INSTALL=0). Run the command yourself on the server.")
    scope = auth.current_scope()
    if scope is None:
        return False, "Open MarketMirror on the computer that runs it to install browser support."
    if not scope.can("owner"):
        return False, "Only a workspace owner can install browser support. Ask an owner, or run the command on the server."
    return True, ""


@browser_support_bp.before_request
def protect_support():
    if request.content_length and request.content_length > 4000:
        return jsonify(success=False, error="Request is too large"), 413
    installing = request.method == "POST"
    if installing and not support.install_enabled():
        return jsonify(success=False, error=install_permission()[1], code="install_disabled"), 403
    return auth.require("owner" if installing else "viewer", write=installing)


@browser_support_bp.after_request
def private_support(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@browser_support_bp.get("/api/workspace/browser/support")
def support_status():
    data = support.status(refresh=request.args.get("refresh") == "1")
    allowed, reason = install_permission()
    data["install"] = {"allowed": allowed, "reason": reason}
    job = support.active_job() or (None if data["ready"] else support.recent_failure())
    data["install_job"] = support.install_progress(job["job_id"]) if job else None
    return jsonify(success=True, data=data)


@browser_support_bp.post("/api/workspace/browser/support/install")
def support_install():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or body.get("confirm") is not True or set(body) - {"confirm"}:
        return jsonify(success=False, error="Confirm the download first."), 400
    allowed, reason = install_permission()
    if not allowed:
        return jsonify(success=False, error=reason, code="install_refused"), 403
    if support.status()["ready"]:
        return jsonify(success=True, data={"job_id": None, "started": False, "ready": True})
    try:
        started = support.start_install()
    except Exception as error:  # noqa: BLE001 - a queue error, shown plainly
        return jsonify(success=False, error=f"The install could not be queued: {error}"), 500
    return jsonify(success=True, data={**started, "ready": False,
                                        "progress": support.install_progress(started["job_id"])}), 202


@browser_support_bp.get("/api/workspace/browser/support/install/<job_id>")
def support_install_progress(job_id):
    progress = support.install_progress(job_id) if len(job_id) <= 64 else None
    if progress is None:
        return jsonify(success=False, error="Install not found"), 404
    return jsonify(success=True, data=progress)
