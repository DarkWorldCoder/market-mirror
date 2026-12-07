"""OAuth sign-in for remote MCP servers against an in-process authorization server and MCP resource server.

Covers discovery through the 401 header and the well-known fallback, dynamic client registration and the pasted
client ID fallback, PKCE S256, the state and browser-binding checks, the RFC 8707 resource parameter, refresh before
expiry and on a 401, revocation on sign-out and delete, custom headers as secrets, and the address policy for
authorization servers. No real service is contacted.
"""
import json
import logging
from urllib.parse import parse_qs, urlsplit

import pytest

from app import create_app
from app.api import setup
from app.config import Config
from app.services import workspace_connectors as mcp
from app.services import workspace_oauth as oauth
from fake_oauth import AUTH, MCP_URL, FakeWorld

H = {"X-Setup-Token": "oauth-test"}
CALLBACK_BASE = "/api/workspace/connectors/oauth/callback"
CALLBACK = "http://localhost" + CALLBACK_BASE + "/" + oauth.issuer_key(AUTH)
PROVIDER = "fake.example"          # from the verified issuer host, never the server's resource_name


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(tmp_path))
    monkeypatch.setattr(setup, "SETUP_TOKEN", "oauth-test")
    monkeypatch.delenv("MM_API_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("API_AUTH_TOKEN", raising=False)
    oauth._FLOWS.clear()
    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client()


@pytest.fixture
def world(monkeypatch):
    fake = FakeWorld()
    monkeypatch.setattr(mcp, "_open", fake.router())
    return fake


def use(monkeypatch, fake):
    monkeypatch.setattr(mcp, "_open", fake.router())
    return fake


class Seen:
    """Every response body the browser received, to prove no secret ever reaches it."""
    def __init__(self):
        self.bodies = []

    def __call__(self, response):
        self.bodies.append(response.get_data(as_text=True))
        return response


def create(client, seen=None, **extra):
    response = client.post("/api/workspace/connectors", headers=H, json={"name": "Ads", "url": MCP_URL, "auth_type": "oauth", **extra})
    assert response.status_code == 201, response.json
    if seen:
        seen(response)
    return response.json["data"]


def start(client, connector_id, seen=None):
    response = client.post(f"/api/workspace/connectors/{connector_id}/oauth/start", headers=H, json={})
    if seen:
        seen(response)
    return response


def sign_in(client, world, connector_id, seen=None):
    response = start(client, connector_id, seen)
    assert response.status_code == 200, response.json
    url = response.json["data"]["authorization_url"]
    params = {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}
    back = urlsplit(world.approve(params))
    callback = client.get(back.path + "?" + back.query)
    if seen:
        seen(callback)
    return params, callback


def stored(tmp_path):
    return json.loads((tmp_path / "workspace_connectors.json").read_text())[0]


def all_secrets(world):
    values = list(world.access) + list(world.refresh) + [c["secret"] for c in world.clients.values() if c["secret"]]
    values += [r["code_verifier"] for r in world.token_requests if r.get("code_verifier")]
    values += [r["code"] for r in world.token_requests if r.get("code")]
    return values


# ---------------------------------------------------------------- discovery

def test_challenge_parser():
    params = oauth.parse_challenge('Bearer resource_metadata="https://x.example/.well-known/oauth-protected-resource", scope="a b", error="insufficient_scope"')
    assert params == {"resource_metadata": "https://x.example/.well-known/oauth-protected-resource", "scope": "a b", "error": "insufficient_scope"}
    assert oauth.parse_challenge('Basic realm="x", Bearer scope=files:read') == {"scope": "files:read"}
    assert oauth.parse_challenge("Basic realm=x") == {}
    assert oauth.canonical_resource("HTTPS://MCP.Example.com/mcp/") == "https://mcp.example.com/mcp"


def test_test_detects_oauth_through_the_401_header(client, world):
    data = client.post("/api/workspace/connectors/test", headers=H, json={"url": MCP_URL}).json["data"]
    assert data["status"] == "auth_required"
    assert data["auth"]["type"] == "oauth" and data["auth"]["usable"] is True
    assert data["auth"]["provider"] == PROVIDER and data["auth"]["issuer_host"] == "auth.fake.example"
    assert data["auth"]["registration"] == "dynamic"
    assert data["auth"]["redirect_uri"] == CALLBACK
    assert data["error"] == f"Sign in with {PROVIDER} to use this server."
    paths = [(host, path) for host, _, path, _, _ in world.requests]
    assert paths == [("mcp.fake.example", "/mcp"), ("mcp.fake.example", "/.well-known/oauth-protected-resource/mcp"),
                     ("auth.fake.example", "/.well-known/oauth-authorization-server")]


def test_well_known_fallback_without_a_header(client, monkeypatch):
    world = use(monkeypatch, FakeWorld(challenge_header=False))
    data = client.post("/api/workspace/connectors/test", headers=H, json={"url": MCP_URL}).json["data"]
    assert data["auth"]["type"] == "oauth"
    assert ("mcp.fake.example", "/.well-known/oauth-protected-resource/mcp") in [(h, p) for h, _, p, _, _ in world.requests]


def test_no_metadata_means_a_token_is_needed(client, monkeypatch):
    world = use(monkeypatch, FakeWorld(challenge_header=False))
    world.mcp_app.view_functions["prm"] = lambda: ("not found", 404)
    data = client.post("/api/workspace/connectors/test", headers=H, json={"url": MCP_URL}).json["data"]
    assert data["auth"] == {"type": "bearer"}
    assert data["error"] == "This server needs an access token."


# ---------------------------------------------------------------- the full flow

def test_sign_in_with_dynamic_registration_pkce_state_and_resource(client, world, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    seen = Seen()
    connector = create(client, seen)
    assert connector["status"] == "auth_required"
    assert connector["auth"]["signed_in"] is False
    response = start(client, connector["id"], seen)
    cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Path=/api/workspace/connectors/oauth/callback" in cookie
    url = response.json["data"]["authorization_url"]
    assert url.startswith(AUTH + "/authorize?")
    params = {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}
    assert params["code_challenge_method"] == "S256" and len(params["code_challenge"]) == 43
    assert params["resource"] == MCP_URL
    assert params["redirect_uri"] == CALLBACK
    assert params["scope"] == "ads.read"
    assert params["client_id"].startswith("dyn-")
    assert len(params["state"]) >= 32
    assert "code_verifier" not in url
    back = urlsplit(world.approve(params))
    callback = seen(client.get(back.path + "?" + back.query))
    assert callback.status_code == 200
    assert "Signed in" in callback.get_data(as_text=True)
    assert "script-src 'nonce-" in callback.headers["Content-Security-Policy"]
    exchange = world.token_requests[-1]
    assert exchange["grant_type"] == "authorization_code"
    assert exchange["resource"] == MCP_URL and exchange["redirect_uri"] == CALLBACK and exchange["code_verifier"]
    listed = seen(client.get("/api/workspace/connectors", headers=H)).json["data"][0]
    assert listed["status"] == "connected"
    assert listed["auth"]["signed_in"] is True and listed["auth"]["account"] == "ada@example.com"
    assert listed["auth"]["provider"] == PROVIDER and listed["auth"]["issuer_host"] == "auth.fake.example"
    assert [tool["name"] for tool in listed["tools"]] == ["ads_report"]
    row = stored(tmp_path)
    assert row["oauth"]["access_token"] in world.access
    assert (tmp_path / "workspace_connectors.json").stat().st_mode & 0o777 == 0o600
    # The tool runs in chat with the signed-in token.
    client.patch(f"/api/workspace/connectors/{connector['id']}", headers=H, json={"enabled": True, "allowed_tools": ["ads_report"]})
    assert "spend 120" in mcp.call_tool(connector["id"], "ads_report", {})["result"]
    secrets_ = all_secrets(world)
    assert secrets_
    for body in seen.bodies:
        for secret in secrets_:
            assert secret not in body
    for secret in secrets_ + [params["state"]]:
        assert secret not in caplog.text


def test_state_mismatch_missing_cookie_and_replay_are_rejected(client, world, tmp_path):
    connector = create(client)
    url = start(client, connector["id"]).json["data"]["authorization_url"]
    params = {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}
    back = urlsplit(world.approve({**params}))
    query = parse_qs(back.query)
    wrong = client.get(f"{back.path}?code={query['code'][0]}&state=not-the-state")
    assert wrong.status_code == 400 and "expired or was already used" in wrong.get_data(as_text=True)
    # The right state from a browser that did not start sign-in (no binding cookie) is refused and does not use it up.
    other = create_app().test_client()
    stranger = other.get(back.path + "?" + back.query, environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert stranger.status_code == 400 and "another browser" in stranger.get_data(as_text=True)
    assert "access_token" not in stored(tmp_path)["oauth"]
    assert not [r for r in world.token_requests if r["grant_type"] == "authorization_code"]
    # The browser that started sign-in still finishes it, once.
    assert client.get(back.path + "?" + back.query).status_code == 200
    replay = client.get(back.path + "?" + back.query)
    assert replay.status_code == 400 and "already used" in replay.get_data(as_text=True)


def test_issuer_mismatch_and_denied_consent(client, world, tmp_path):
    connector = create(client)
    url = start(client, connector["id"]).json["data"]["authorization_url"]
    params = {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}
    back = urlsplit(world.approve(params))
    mixed = client.get(back.path + "?" + back.query.replace("auth.fake.example", "evil.example"))
    assert mixed.status_code == 400 and "different service" in mixed.get_data(as_text=True)
    url = start(client, connector["id"]).json["data"]["authorization_url"]
    state = parse_qs(urlsplit(url).query)["state"][0]
    denied = client.get(f"{CALLBACK_BASE}/{oauth.issuer_key(AUTH)}?error=access_denied&state={state}")
    assert denied.status_code == 400 and "cancelled" in denied.get_data(as_text=True)
    assert "access_token" not in stored(tmp_path)["oauth"]


def test_pasted_client_id_when_registration_is_not_offered(client, monkeypatch, tmp_path):
    world = use(monkeypatch, FakeWorld(dcr=False))
    detected = client.post("/api/workspace/connectors/test", headers=H, json={"url": MCP_URL}).json["data"]["auth"]
    assert detected["registration"] == "manual" and detected["redirect_uri"] == CALLBACK
    connector = create(client)
    refused = start(client, connector["id"])
    assert refused.status_code == 400 and refused.json["code"] == "client_id_required"
    world.preregister("my-meta-app", CALLBACK, secret="app-secret-xyz")
    saved = client.patch(f"/api/workspace/connectors/{connector['id']}", headers=H,
                         json={"oauth_client_id": "my-meta-app", "oauth_client_secret": "app-secret-xyz"})
    assert saved.status_code == 200
    assert "app-secret-xyz" not in saved.get_data(as_text=True)
    assert saved.json["data"]["auth"]["client_id"] == "my-meta-app" and saved.json["data"]["auth"]["client_secret_configured"] is True
    # A pasted client is only used with a sign-in service the person trusted, after seeing its host.
    asked = start(client, connector["id"]).json["data"]["trust_required"]
    assert asked["issuer_host"] == "auth.fake.example" and asked["reason"] == "issuer_trust_required"
    assert not world.token_requests
    assert client.post(f"/api/workspace/connectors/{connector['id']}/oauth/trust", headers=H, json={"issuer": asked["issuer"]}).status_code == 200
    params, callback = sign_in(client, world, connector["id"])
    assert params["client_id"] == "my-meta-app"
    assert callback.status_code == 200
    assert "client_secret" not in world.token_requests[-1]       # sent with HTTP Basic, not in the form
    assert client.get("/api/workspace/connectors", headers=H).json["data"][0]["status"] == "connected"
    assert stored(tmp_path)["oauth"]["client_source"] == "manual"


def test_refresh_before_expiry_and_on_a_401(client, world, tmp_path):
    connector = create(client)
    sign_in(client, world, connector["id"])
    first = stored(tmp_path)["oauth"]["access_token"]
    # Close to expiry: refreshed before the request.
    rows = json.loads((tmp_path / "workspace_connectors.json").read_text())
    rows[0]["oauth"]["expires_at"] = 1
    (tmp_path / "workspace_connectors.json").write_text(json.dumps(rows))
    data = client.post(f"/api/workspace/connectors/{connector['id']}/discover", headers=H).json["data"]
    assert data["status"] == "connected"
    refresh = world.token_requests[-1]
    assert refresh["grant_type"] == "refresh_token" and refresh["resource"] == MCP_URL
    second = stored(tmp_path)["oauth"]["access_token"]
    assert second != first and stored(tmp_path)["oauth"]["refresh_token"] in world.refresh   # rotated
    # The server expires the token early: a 401, one refresh, then the retry succeeds.
    world.expire_all()
    data = client.post(f"/api/workspace/connectors/{connector['id']}/discover", headers=H).json["data"]
    assert data["status"] == "connected"
    assert stored(tmp_path)["oauth"]["access_token"] not in (first, second)


def test_failed_refresh_marks_the_sign_in_expired(client, world, tmp_path):
    connector = create(client)
    sign_in(client, world, connector["id"])
    world.refresh.clear()
    world.expire_all()
    data = client.post(f"/api/workspace/connectors/{connector['id']}/discover", headers=H).json["data"]
    assert data["status"] == "expired"
    assert "Reconnect" in data["error"]
    assert data["auth"]["signed_in"] is False
    assert "access_token" not in stored(tmp_path)["oauth"] and "refresh_token" not in stored(tmp_path)["oauth"]
    # Reconnect: sign in again with the same registered client.
    _, callback = sign_in(client, world, connector["id"])
    assert callback.status_code == 200
    assert client.get("/api/workspace/connectors", headers=H).json["data"][0]["status"] == "connected"


def test_sign_out_and_delete_revoke_then_forget_tokens(client, world, tmp_path):
    connector = create(client)
    sign_in(client, world, connector["id"])
    tokens = stored(tmp_path)["oauth"]
    out = client.post(f"/api/workspace/connectors/{connector['id']}/oauth/sign-out", headers=H, json={}).json["data"]
    assert out["revoked"] is True and out["status"] == "auth_required"
    assert tokens["refresh_token"] in world.revoked and tokens["access_token"] in world.revoked
    assert "access_token" not in stored(tmp_path)["oauth"]
    sign_in(client, world, connector["id"])
    tokens = stored(tmp_path)["oauth"]
    deleted = client.delete(f"/api/workspace/connectors/{connector['id']}", headers=H).json["data"]
    assert deleted["revoked"] is True and tokens["refresh_token"] in world.revoked
    assert json.loads((tmp_path / "workspace_connectors.json").read_text()) == []


def test_changing_the_address_drops_signed_in_tokens(client, world, tmp_path):
    connector = create(client)
    sign_in(client, world, connector["id"])
    client.patch(f"/api/workspace/connectors/{connector['id']}", headers=H, json={"url": "https://other.example.com/mcp"})
    assert "access_token" not in stored(tmp_path)["oauth"]


# ---------------------------------------------------------------- address policy for authorization servers

@pytest.mark.parametrize("server", ["http://auth.fake.example", "https://10.0.0.5", "https://localhost", "https://127.0.0.1:8443", "https://[::1]"])
def test_refuses_non_https_and_non_public_authorization_servers(client, monkeypatch, server):
    world = use(monkeypatch, FakeWorld(authorization_server=server))
    data = client.post("/api/workspace/connectors/test", headers=H, json={"url": MCP_URL}).json["data"]
    assert data["auth"]["type"] == "oauth" and data["auth"]["usable"] is False
    assert "https" in data["auth"]["error"] or "private" in data["auth"]["error"]
    assert all(host == "mcp.fake.example" for host, *_ in world.requests)


def test_authorization_server_resolving_to_a_private_address_is_refused(monkeypatch):
    monkeypatch.setattr(mcp.socket, "getaddrinfo", lambda *args, **kwargs: [(None, None, None, None, ("10.1.2.3", 443))])
    monkeypatch.setattr(mcp.urllib3, "HTTPSConnectionPool", lambda *a, **k: pytest.fail("must not connect"))
    with pytest.raises(oauth.OAuthError, match="public addresses"):
        mcp._fetch("GET", "https://auth.private-dns.example/.well-known/oauth-authorization-server")


def test_without_pkce_support_sign_in_is_refused(client, monkeypatch):
    use(monkeypatch, FakeWorld(pkce=False))
    data = client.post("/api/workspace/connectors/test", headers=H, json={"url": MCP_URL}).json["data"]
    assert data["auth"]["usable"] is False and "PKCE" in data["auth"]["error"]


def test_callback_only_on_this_computer_and_without_the_api_token(client, world, monkeypatch):
    remote = client.get(f"{CALLBACK_BASE}/{'0' * 16}?state=x&code=y", environ_base={"REMOTE_ADDR": "10.0.0.9"})
    assert remote.status_code == 403
    monkeypatch.setenv("MM_API_AUTH_TOKEN", "t" * 40)
    assert client.get("/api/workspace/connectors", headers=H).status_code == 401
    page = client.get(f"{CALLBACK_BASE}/{'0' * 16}?state=unknown&code=y")
    assert page.status_code == 400 and "expired or was already used" in page.get_data(as_text=True)
    assert client.post("/api/workspace/connectors/mcp_000000000000/oauth/start").status_code == 401


# ---------------------------------------------------------------- custom headers

@pytest.fixture
def plain(monkeypatch):
    calls = []

    def http(url, payload, headers):
        calls.append(dict(headers))
        if payload["method"] == "initialize":
            return {"jsonrpc": "2.0", "id": payload["id"], "result": {"protocolVersion": "2025-11-25"}}, {}
        if payload["method"] == "notifications/initialized":
            return {}, {}
        return {"jsonrpc": "2.0", "id": payload["id"], "result": {"tools": []}}, {}

    monkeypatch.setattr(mcp, "_http", http)
    return calls


def test_custom_headers_are_secrets(client, plain, tmp_path):
    response = client.post("/api/workspace/connectors", headers=H, json={"name": "Api", "url": "https://mcp.example.com/mcp",
                                                                        "headers": [{"name": "X-Api-Key", "value": "hdr-secret-123"}]})
    assert response.status_code == 201
    assert "hdr-secret-123" not in response.get_data(as_text=True)
    connector = response.json["data"]
    assert connector["header_names"] == ["X-Api-Key"]
    assert stored(tmp_path)["headers"] == {"X-Api-Key": "hdr-secret-123"}
    client.post(f"/api/workspace/connectors/{connector['id']}/discover", headers=H)
    assert plain[0]["X-Api-Key"] == "hdr-secret-123"
    # A blank value keeps the saved one at the same address.
    kept = client.patch(f"/api/workspace/connectors/{connector['id']}", headers=H, json={"headers": [{"name": "X-Api-Key", "value": ""}]})
    assert kept.status_code == 200 and stored(tmp_path)["headers"] == {"X-Api-Key": "hdr-secret-123"}
    # Draft check reuses saved header values only at the saved address.
    checked = client.post(f"/api/workspace/connectors/test?connector={connector['id']}", headers=H, json={"url": "https://mcp.example.com/mcp"})
    assert checked.json["data"]["status"] == "connected" and plain[-1]["X-Api-Key"] == "hdr-secret-123"
    moved = client.post(f"/api/workspace/connectors/test?connector={connector['id']}", headers=H, json={"url": "https://other.example.com/mcp"})
    assert moved.status_code == 400 and "Saved headers" in moved.json["error"]
    moved = client.patch(f"/api/workspace/connectors/{connector['id']}", headers=H, json={"url": "https://other.example.com/mcp"})
    assert moved.status_code == 400
    blank_move = client.patch(f"/api/workspace/connectors/{connector['id']}", headers=H,
                              json={"url": "https://other.example.com/mcp", "headers": [{"name": "X-Api-Key", "value": ""}]})
    assert blank_move.status_code == 400


@pytest.mark.parametrize("name", ["Host", "host", "Connection", "Keep-Alive", "Transfer-Encoding", "TE", "Trailer", "Upgrade",
                                  "Proxy-Authorization", "Proxy-Connection", "Content-Length", "Mcp-Session-Id", "Bad Name", "X\r\nInjected"])
def test_refused_headers(client, plain, name):
    response = client.post("/api/workspace/connectors", headers=H, json={"name": "Api", "url": "https://mcp.example.com/mcp", "headers": {name: "v"}})
    assert response.status_code == 400
    assert not plain


def test_header_value_injection_and_authorization_conflicts(client, plain):
    bad = client.post("/api/workspace/connectors", headers=H, json={"name": "Api", "url": "https://mcp.example.com/mcp", "headers": {"X-Key": "a\r\nHost: evil"}})
    assert bad.status_code == 400
    both = client.post("/api/workspace/connectors", headers=H, json={"name": "Api", "url": "https://mcp.example.com/mcp", "token": "tok-1234",
                                                                    "headers": {"Authorization": "Basic abc"}})
    assert both.status_code == 400
    ok = client.post("/api/workspace/connectors", headers=H, json={"name": "Api", "url": "https://mcp.example.com/mcp", "headers": {"Authorization": "Basic abcd"}})
    assert ok.status_code == 201
