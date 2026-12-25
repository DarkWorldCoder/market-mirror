"""An in-process OAuth authorization server and a protected MCP resource server, for tests (no network).

`FakeWorld.router()` replaces `workspace_connectors._open`: requests to the fake hosts are served by Flask test
clients; anything else fails the test. The authorization server checks PKCE S256, the redirect URI, the client and
the RFC 8707 `resource` parameter exactly as a strict server would.
"""
import base64
import hashlib
import json
import secrets
import time
from urllib.parse import urlencode, urlsplit

from flask import Flask, jsonify, redirect, request

AUTH = "https://auth.fake.example"
EVIL_AUTH = "https://evil-auth.example"        # a second authorization server a compromised MCP server could name
MCP = "https://mcp.fake.example"
MCP_URL = MCP + "/mcp"


class FakeResponse:
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self._body = body

    def read1(self, n=4096, decode_content=True):
        chunk, self._body = self._body[:n], self._body[n:]
        return chunk

    def close(self):
        pass


class _Pool:
    def close(self):
        pass


class FakeWorld:
    def __init__(self, dcr=True, pkce=True, client_secret=None, authorize_base=None, expires_in=3600, revocation=True, account="ada@example.com", challenge_header=True, authorization_server=AUTH,
                 iss_supported=False, send_iss=True, resource_name="Fake Ads"):
        self.dcr, self.pkce, self.expires_in, self.revocation, self.account = dcr, pkce, expires_in, revocation, account
        self.client_secret = client_secret
        self.challenge_header, self.authorization_server = challenge_header, authorization_server
        self.iss_supported, self.send_iss, self.resource_name = iss_supported, send_iss, resource_name
        self.issued = []             # (access, refresh) pairs in the order they were issued
        self.on_refresh = None       # called inside the token endpoint before a refresh is answered (race tests)
        self.on_revoke = None        # called inside the revocation endpoint (lock tests)
        self.reject_tokens = False   # the MCP server refuses every token (a 401 that renewing cannot fix)
        self.authorize_base = authorize_base or AUTH
        self.clients = {}            # client_id -> {redirect_uris, secret}
        self.codes = {}              # code -> request params
        self.access = {}             # token -> {expires, resource, client_id}
        self.refresh = {}            # token -> {client_id, resource}
        self.revoked = []
        self.requests = []           # (host, method, path, headers, body text)
        self.token_requests = []
        self.authorize_requests = []
        self.auth_app = self._auth_app()
        self.mcp_app = self._mcp_app()

    # ---------------------------------------------------------- authorization server
    def _auth_app(self):
        app = Flask("fake-auth")
        world = self

        @app.get("/.well-known/oauth-authorization-server")
        def metadata():
            issuer = "https://" + request.host        # the same fake answers for AUTH and EVIL_AUTH, as itself
            authorize = (world.authorize_base if world.authorize_base != AUTH else issuer) + "/authorize"
            data = {"issuer": issuer, "authorization_endpoint": authorize, "token_endpoint": issuer + "/token",
                    "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
                    "token_endpoint_auth_methods_supported": ["none", "client_secret_basic", "client_secret_post"]}
            if world.pkce:
                data["code_challenge_methods_supported"] = ["S256"]
            if world.iss_supported:
                data["authorization_response_iss_parameter_supported"] = True
            if world.dcr:
                data["registration_endpoint"] = issuer + "/register"
            if world.revocation:
                data["revocation_endpoint"] = issuer + "/revoke"
            return jsonify(data)

        @app.post("/register")
        def register():
            body = request.get_json()
            client_id = "dyn-" + secrets.token_hex(4)
            world.clients[client_id] = {"redirect_uris": body["redirect_uris"], "secret": None}
            return jsonify({"client_id": client_id, "redirect_uris": body["redirect_uris"], "token_endpoint_auth_method": "none"}), 201

        @app.get("/authorize")
        def authorize():
            args = request.args.to_dict()
            world.authorize_requests.append(args)
            # A real consent page for the browser test: one button that approves.
            approve = "/authorize/approve?" + urlencode(args)
            deny = "/authorize/approve?" + urlencode({**args, "deny": "1"})
            return (f"<!doctype html><html lang=en><head><meta charset=utf-8><title>Fake sign-in</title></head><body>"
                    f"<main><h1>Fake Ads sign-in</h1><p>MarketMirror wants to read your ads as {world.account}.</p>"
                    f"<a id=allow href=\"{approve}\">Allow</a> <a id=deny href=\"{deny}\">Deny</a></main></body></html>")

        @app.get("/authorize/approve")
        def approve():
            args = request.args.to_dict()
            if args.get("deny"):
                return redirect(args["redirect_uri"] + "?" + urlencode({"error": "access_denied", "state": args["state"], "iss": AUTH}))
            return redirect(world.approve(args))

        @app.post("/token")
        def token():
            form = request.form.to_dict()
            world.token_requests.append(form)
            client_id = form.get("client_id")
            basic = request.headers.get("Authorization", "")
            if basic.startswith("Basic "):
                client_id, _, secret = base64.b64decode(basic[6:]).decode().partition(":")
                if world.clients.get(client_id, {}).get("secret") != secret:
                    return jsonify(error="invalid_client"), 401
            elif world.clients.get(client_id, {}).get("secret") and world.clients[client_id]["secret"] != form.get("client_secret"):
                return jsonify(error="invalid_client"), 401
            if client_id not in world.clients:
                return jsonify(error="invalid_client"), 401
            if form.get("grant_type") == "authorization_code":
                grant = world.codes.pop(form.get("code"), None)
                if not grant or grant["client_id"] != client_id or grant["redirect_uri"] != form.get("redirect_uri"):
                    return jsonify(error="invalid_grant"), 400
                challenge = base64.urlsafe_b64encode(hashlib.sha256(form.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
                if grant["code_challenge_method"] != "S256" or challenge != grant["code_challenge"]:
                    return jsonify(error="invalid_grant", error_description="PKCE failed"), 400
                if form.get("resource") != grant.get("resource"):
                    return jsonify(error="invalid_target"), 400
                return jsonify(world.issue(client_id, form["resource"]))
            if form.get("grant_type") == "refresh_token":
                if world.on_refresh:
                    world.on_refresh(form)
                old = world.refresh.pop(form.get("refresh_token"), None)
                if not old or old["client_id"] != client_id or form.get("resource") != old["resource"]:
                    return jsonify(error="invalid_grant"), 400
                return jsonify(world.issue(client_id, old["resource"]))
            return jsonify(error="unsupported_grant_type"), 400

        @app.post("/revoke")
        def revoke():
            if world.on_revoke:
                world.on_revoke(request.form.get("token"))
            world.revoked.append(request.form.get("token"))
            world.access.pop(request.form.get("token"), None)
            world.refresh.pop(request.form.get("token"), None)
            return "", 200

        return app

    def approve(self, args):
        """What the consent page does: check the request and redirect back with a code."""
        assert args["response_type"] == "code"
        assert args["code_challenge_method"] == "S256"
        client = self.clients[args["client_id"]]
        assert args["redirect_uri"] in client["redirect_uris"]
        code = "code-" + secrets.token_hex(8)
        self.codes[code] = args
        answer = {"code": code, "state": args["state"], **({"iss": AUTH} if self.send_iss else {})}
        return args["redirect_uri"] + "?" + urlencode(answer)

    def issue(self, client_id, resource):
        access, refresh = "at-" + secrets.token_hex(12), "rt-" + secrets.token_hex(12)
        self.issued.append((access, refresh))
        self.access[access] = {"expires": time.time() + self.expires_in, "resource": resource, "client_id": client_id}
        self.refresh[refresh] = {"client_id": client_id, "resource": resource}
        claims = base64.urlsafe_b64encode(json.dumps({"email": self.account}).encode()).rstrip(b"=").decode()
        return {"access_token": access, "token_type": "Bearer", "expires_in": self.expires_in, "refresh_token": refresh,
                "scope": "ads.read", "id_token": f"e30.{claims}.sig"}

    def preregister(self, client_id, redirect_uri, secret=None):
        self.clients[client_id] = {"redirect_uris": [redirect_uri], "secret": secret}

    # ---------------------------------------------------------- MCP resource server
    def _mcp_app(self):
        app = Flask("fake-mcp")
        world = self
        challenge = f'Bearer resource_metadata="{MCP}/.well-known/oauth-protected-resource/mcp", scope="ads.read"'

        @app.get("/.well-known/oauth-protected-resource/mcp")
        def prm():
            return jsonify({"resource": MCP_URL, "authorization_servers": [world.authorization_server], "scopes_supported": ["ads.read"], "resource_name": world.resource_name})

        @app.post("/mcp")
        def mcp():
            header = request.headers.get("Authorization", "")
            grant = world.access.get(header[7:]) if header.startswith("Bearer ") else None
            if world.reject_tokens or not grant or grant["expires"] < time.time() or grant["resource"] != MCP_URL:
                return jsonify(error="unauthorized"), 401, ({"WWW-Authenticate": challenge} if world.challenge_header else {})
            body = request.get_json()
            method = body.get("method")
            if method == "notifications/initialized":
                return "", 202
            if method == "initialize":
                result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake-ads"}}
            elif method == "tools/list":
                result = {"tools": [{"name": "ads_report", "description": "Read ad results", "annotations": {"readOnlyHint": True}}]}
            elif method == "tools/call":
                result = {"content": [{"type": "text", "text": "spend 120 clicks 40"}]}
            else:
                return jsonify(jsonrpc="2.0", id=body.get("id"), error={"code": -32601, "message": "no"})
            return jsonify(jsonrpc="2.0", id=body["id"], result=result)

        return app

    def expire_all(self):
        for grant in self.access.values():
            grant["expires"] = 0

    # ---------------------------------------------------------- transport
    def router(self):
        apps = {"auth.fake.example": self.auth_app.test_client(), "evil-auth.example": self.auth_app.test_client(),
                "mcp.fake.example": self.mcp_app.test_client()}

        def _open(method, url, body, headers, mcp=True):
            parts = urlsplit(url)
            assert parts.scheme == "https", url
            client = apps.get(parts.hostname)
            assert client is not None, f"unexpected host {parts.hostname}"
            sent = {k: v for k, v in headers.items() if k.lower() != "host"}
            self.requests.append((parts.hostname, method, parts.path, dict(sent), (body or b"").decode("utf-8", "replace")))
            path = parts.path + (f"?{parts.query}" if parts.query else "")
            response = client.open(path, base_url=f"https://{parts.hostname}", method=method, data=body, headers=sent)
            return FakeResponse(response.status_code, dict(response.headers), response.get_data()), _Pool()

        return _open
