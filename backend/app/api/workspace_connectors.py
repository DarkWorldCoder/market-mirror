"""Authenticated owner-managed remote MCP configuration, and OAuth sign-in for those servers."""
import html
import json
import logging
import secrets
from urllib.parse import urlsplit

from flask import Blueprint, Response, jsonify, request
from .setup import _guard, _loopback
from ..services import workspace_connectors as service
from ..services import workspace_oauth as oauth

workspace_connectors_bp = Blueprint("workspace_connectors", __name__)
logger = logging.getLogger(__name__)
_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


@workspace_connectors_bp.before_request
def protect():
    if request.method == "GET" and oauth.CALLBACK_RE.fullmatch(request.path):
        # The provider's redirect is a top-level navigation and cannot carry the setup token. It is accepted only on
        # this computer, and only with a live single-use state plus the HttpOnly cookie set when sign-in started.
        if not _loopback():
            return jsonify(success=False, error="settings are only available on this computer"), 403
        return None
    denied = _guard(write=request.method != "GET")
    if denied:
        return denied
    if request.content_length and request.content_length > 30000:
        return jsonify(success=False, error="Connector settings are too large"), 413


@workspace_connectors_bp.after_request
def private(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@workspace_connectors_bp.errorhandler(ValueError)
def invalid(error):
    return jsonify(success=False, error=str(error), code=getattr(error, "code", None)), 400


@workspace_connectors_bp.errorhandler(LookupError)
def missing(error):
    return jsonify(success=False, error=str(error)), 404


def _redirect_uri():
    """The callback base on the origin the app is open on (the spec allows http only for localhost). Each sign-in
    service gets its own path under it: `<base>/<issuer key>`."""
    parts = urlsplit(request.host_url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" and host not in _LOOPBACK_HOSTS and not host.endswith(".localhost"):
        return None
    return request.host_url.rstrip("/") + oauth.CALLBACK_PATH


@workspace_connectors_bp.route("/api/workspace/connectors", methods=["GET", "POST"])
def connectors():
    if request.method == "GET":
        return jsonify(success=True, data=service.list_connectors())
    return jsonify(success=True, data=service.save(request.get_json(silent=True))), 201


@workspace_connectors_bp.route("/api/workspace/connectors/<connector_id>", methods=["PATCH", "DELETE"])
def connector(connector_id):
    if request.method == "DELETE":
        return jsonify(success=True, data=service.remove(connector_id))
    return jsonify(success=True, data=service.save(request.get_json(silent=True), connector_id))


@workspace_connectors_bp.post("/api/workspace/connectors/test")
def test_draft():
    """Check a server before saving it. With ?connector=<id>, blank secrets reuse that connector's saved ones."""
    return jsonify(success=True, data=service.test_draft(request.get_json(silent=True), request.args.get("connector") or None, _redirect_uri()))


@workspace_connectors_bp.get("/api/workspace/mcp-setup")
def mcp_setup():
    """Copy-ready settings for adding MarketMirror's own MCP server to other AI apps. Paths only, no secrets."""
    from ..services.workspace_mcp_setup import snippets
    return jsonify(success=True, data=snippets())


@workspace_connectors_bp.post("/api/workspace/connectors/<connector_id>/discover")
def discover(connector_id):
    return jsonify(success=True, data=service.discover(connector_id, _redirect_uri()))


@workspace_connectors_bp.post("/api/workspace/connectors/<connector_id>/oauth/start")
def oauth_start(connector_id):
    """Begin sign-in. Returns the provider's authorization URL for a popup and sets a short-lived HttpOnly cookie that
    binds the callback to this browser."""
    redirect_uri = _redirect_uri()
    if not redirect_uri:
        raise oauth.OAuthError("Open MarketMirror on localhost or over https to sign in.", "redirect_unavailable")
    row = service._get(connector_id)
    try:
        started = oauth.start(connector_id, dict(row), redirect_uri)
    except oauth.OAuthError as exc:
        if exc.code not in ("issuer_trust_required", "client_issuer_changed"):
            raise
        # A pasted client ID needs the person to trust this sign-in service first: say which one, send nothing.
        trust = {"issuer": exc.issuer, "issuer_host": oauth.issuer_host(exc.issuer), "issuer_display": oauth.issuer_display(exc.issuer),
                 "provider": oauth.provider_name(exc.issuer), "reason": exc.code, "message": str(exc)}
        if exc.previous:
            trust.update(previous_display=oauth.issuer_display(exc.previous),
                         same_host=oauth.issuer_host(exc.previous) == oauth.issuer_host(exc.issuer))
        return jsonify(success=True, data={"trust_required": trust})
    response = jsonify(success=True, data={"authorization_url": started["authorization_url"], "provider": started["provider"],
                                           "issuer_host": started["issuer_host"], "redirect_uri": started["redirect_uri"]})
    response.set_cookie(oauth.cookie_name(started["state"]), started["binding"], max_age=oauth.FLOW_TTL, httponly=True, samesite="Lax",
                        secure=request.is_secure, path=oauth.CALLBACK_PATH)
    return response


@workspace_connectors_bp.post("/api/workspace/connectors/<connector_id>/oauth/trust")
def oauth_trust(connector_id):
    """Pin a pasted client ID to the sign-in service the person confirmed (body: {issuer}). The dialog shows the
    service's host and asks for confirmation before calling this."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or set(body) != {"issuer"} or not isinstance(body["issuer"], str):
        raise service.ConnectorError("Send the sign-in service to trust as {issuer}")
    return jsonify(success=True, data=service.trust_issuer(connector_id, body["issuer"]))


@workspace_connectors_bp.post("/api/workspace/connectors/<connector_id>/oauth/sign-out")
def oauth_sign_out(connector_id):
    return jsonify(success=True, data=service.sign_out(connector_id))


_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark"><title>{title}</title>
<style>body{{font:15px/1.5 system-ui,sans-serif;margin:0;min-height:100vh;display:grid;place-items:center;background:Canvas;color:CanvasText}}
main{{max-width:360px;padding:24px;text-align:center}}h1{{font-size:18px;margin:0 0 8px}}p{{margin:0;opacity:.8}}</style></head>
<body><main><h1>{title}</h1><p>{body}</p></main>
<script nonce="{nonce}">(function(){{var m={message};try{{var c=new BroadcastChannel("mm-oauth");c.postMessage(m);c.close()}}catch(e){{}}
try{{if(window.opener)window.opener.postMessage(m,window.location.origin)}}catch(e){{}}setTimeout(function(){{window.close()}},{delay})}})();</script></body></html>"""


def _script_json(value):
    """JSON that is safe inside an inline <script>: <, > and & never appear literally (so no </script> or <!--)."""
    return json.dumps(value).replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def _page(connector_id, ok, text):
    """`text` is one of this app's own sentences; names from the provider or server (accounts, services) stay out,
    and the dialog reads those from the API instead."""
    nonce = secrets.token_urlsafe(16)
    message = _script_json({"type": "mm-oauth", "connector": connector_id, "status": "connected" if ok else "failed", "message": text})
    title = "Signed in" if ok else "Sign-in did not finish"
    body = "You can close this window. MarketMirror has your sign-in." if ok else html.escape(text) + " You can close this window."
    page = _PAGE.format(title=title, body=body, nonce=nonce, message=message, delay=400 if ok else 4000)
    response = Response(page, status=200 if ok else 400, mimetype="text/html")
    response.headers["Content-Security-Policy"] = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
                                                   "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@workspace_connectors_bp.get(oauth.CALLBACK_PATH + "/<string(length=16):issuer_key>")
def oauth_callback(issuer_key):
    if not oauth.KEY_RE.fullmatch(issuer_key):
        return jsonify(success=False, error="Not found"), 404
    state = request.args.get("state")
    binding = request.cookies.get(oauth.cookie_name(state)) if isinstance(state, str) and state else None
    connector_id = None
    try:
        connector_id = oauth.finish(state, request.args.get("code"), request.args.get("error"), binding, request.args.get("iss"), issuer_key)
        result = service.discover(connector_id, _redirect_uri())
        ok = result.get("status") == "connected"
        response = _page(connector_id, ok, "Signed in." if ok else "Signed in, but the server did not answer. Test it from MarketMirror.")
    except (oauth.OAuthError, service.ConnectorError, LookupError) as exc:
        # Log the reason code only: never the code, state, cookie or a token.
        logger.info("MCP sign-in did not finish: %s", getattr(exc, "code", type(exc).__name__))
        text = str(exc) if isinstance(exc, oauth.OAuthError) else "Sign-in did not finish. Start sign-in again."
        response = _page(connector_id, False, text)
    if isinstance(state, str) and state:
        response.delete_cookie(oauth.cookie_name(state), path=oauth.CALLBACK_PATH)
    return response
