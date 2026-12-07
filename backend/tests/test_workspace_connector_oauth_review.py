"""Review findings on MCP sign-in (PR #964), one or more tests each: refresh races with sign-out and with each other,
pasted clients bound to their issuer, authorization server mix-up, server-chosen provider names, keeping the refresh
token on a plain 401, the Authorization header rule, state burning, the callback page's inline JSON and NAT64.
Everything runs against the in-process fakes in fake_oauth.py; no real service is contacted.
"""
import json
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from app import create_app
from app.api import setup
from app.api import workspace_connectors as api
from app.config import Config
from app.services import workspace_connectors as mcp
from app.services import workspace_oauth as oauth
from fake_oauth import AUTH, EVIL_AUTH, MCP_URL, FakeWorld

H = {"X-Setup-Token": "oauth-review"}
BASE = "/api/workspace/connectors/oauth/callback"
CALLBACK = "http://localhost" + BASE + "/" + oauth.issuer_key(AUTH)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(tmp_path))
    monkeypatch.setattr(setup, "SETUP_TOKEN", "oauth-review")
    monkeypatch.delenv("MM_API_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("API_AUTH_TOKEN", raising=False)
    oauth._FLOWS.clear()
    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client()


def use(monkeypatch, world):
    monkeypatch.setattr(mcp, "_open", world.router())
    return world


@pytest.fixture
def world(monkeypatch):
    return use(monkeypatch, FakeWorld())


def create(client, **extra):
    response = client.post("/api/workspace/connectors", headers=H, json={"name": "Ads", "url": MCP_URL, "auth_type": "oauth", **extra})
    assert response.status_code == 201, response.json
    return response.json["data"]


def params_of(url):
    return {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}


def sign_in(client, world, connector_id):
    response = client.post(f"/api/workspace/connectors/{connector_id}/oauth/start", headers=H, json={})
    assert response.status_code == 200, response.json
    back = urlsplit(world.approve(params_of(response.json["data"]["authorization_url"])))
    callback = client.get(back.path + "?" + back.query)
    assert callback.status_code == 200, callback.get_data(as_text=True)
    return callback


def stored(tmp_path):
    return json.loads((tmp_path / "workspace_connectors.json").read_text())[0]


def set_stored(tmp_path, **oauth_values):
    rows = json.loads((tmp_path / "workspace_connectors.json").read_text())
    rows[0]["oauth"].update(oauth_values)
    (tmp_path / "workspace_connectors.json").write_text(json.dumps(rows))


# ---------------------------------------------------------------- 1. a refresh that finishes after sign-out

def test_sign_out_during_a_refresh_wins_and_the_new_tokens_are_revoked(client, world, tmp_path):
    connector = create(client)
    sign_in(client, world, connector["id"])
    set_stored(tmp_path, expires_at=1)
    out = {}

    def sign_out_meanwhile(form):
        # Sign out from another request while the token endpoint is answering the refresh.
        thread = threading.Thread(target=lambda: out.update(mcp.sign_out(connector["id"])))
        thread.start()
        out["thread"] = thread
        time.sleep(0.3)
    world.on_refresh = sign_out_meanwhile
    mcp.discover(connector["id"])
    world.on_refresh = None
    out["thread"].join(5)
    row = stored(tmp_path)
    assert "access_token" not in row["oauth"] and "refresh_token" not in row["oauth"]
    assert row["status"] == "auth_required"
    renewed = world.token_requests[-1]
    assert renewed["grant_type"] == "refresh_token"
    # The tokens the refresh received were revoked by the sign-out that waited for it.
    access, refresh = world.issued[-1]
    assert access not in world.access and refresh not in world.refresh


def test_a_refresh_that_lost_the_race_stores_nothing_and_revokes_what_it_got(client, world, tmp_path):
    connector = create(client)
    sign_in(client, world, connector["id"])
    set_stored(tmp_path, expires_at=1)

    def signed_out_elsewhere(form):
        # What another process's sign-out leaves behind: tokens gone and the generation moved on.
        rows = json.loads((tmp_path / "workspace_connectors.json").read_text())
        oauth_row = rows[0]["oauth"]
        for key in ("access_token", "refresh_token", "expires_at"):
            oauth_row.pop(key, None)
        oauth_row["token_gen"] = int(oauth_row.get("token_gen") or 0) + 1
        (tmp_path / "workspace_connectors.json").write_text(json.dumps(rows))
    world.on_refresh = signed_out_elsewhere
    with pytest.raises(mcp.ConnectorAuthenticationError) as caught:
        mcp._Client(dict(stored(tmp_path)), connector["id"])
    assert caught.value.code == "signed_out"
    assert "access_token" not in stored(tmp_path)["oauth"]
    issued = world.token_requests[-1]
    assert issued["grant_type"] == "refresh_token"
    access, refresh = world.issued[-1]
    assert access not in world.access and refresh not in world.refresh, "the tokens the refresh received were revoked"


# ---------------------------------------------------------------- 2. two refreshes at once with rotating refresh tokens

def test_concurrent_refreshes_spend_the_rotating_refresh_token_once(client, world, tmp_path):
    connector = create(client)
    sign_in(client, world, connector["id"])
    set_stored(tmp_path, expires_at=1)
    world.on_refresh = lambda form: time.sleep(0.3)
    results = []
    threads = [threading.Thread(target=lambda: results.append(mcp.discover(connector["id"])["status"])) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert results == ["connected", "connected"]
    assert sum(r["grant_type"] == "refresh_token" for r in world.token_requests) == 1
    assert stored(tmp_path)["oauth"]["refresh_token"] in world.refresh


def test_expire_only_clears_the_refresh_token_that_failed(client, world, tmp_path):
    connector = create(client)
    sign_in(client, world, connector["id"])
    before = stored(tmp_path)
    mcp._expire(connector["id"], MCP_URL, "Sign-in expired.", failed_refresh="rt-an-older-one")
    assert stored(tmp_path)["oauth"]["refresh_token"] == before["oauth"]["refresh_token"]
    assert stored(tmp_path)["status"] == before["status"]
    mcp._expire(connector["id"], MCP_URL, "Sign-in expired.", failed_refresh=before["oauth"]["refresh_token"])
    assert "refresh_token" not in stored(tmp_path)["oauth"] and stored(tmp_path)["status"] == "expired"


# ---------------------------------------------------------------- 3. a pasted client is bound to its issuer

def trust(client, connector_id, issuer):
    return client.post(f"/api/workspace/connectors/{connector_id}/oauth/trust", headers=H, json={"issuer": issuer})


def test_pasted_client_needs_trust_first_and_is_refused_for_another_issuer(client, monkeypatch, tmp_path):
    world = use(monkeypatch, FakeWorld(dcr=False))
    connector = create(client, oauth_client_id="my-app", oauth_client_secret="app-secret-123")
    world.preregister("my-app", CALLBACK, secret="app-secret-123")
    # First use: nothing is sent until the person trusts the service the server names (shown by host).
    first = client.post(f"/api/workspace/connectors/{connector['id']}/oauth/start", headers=H, json={}).json["data"]["trust_required"]
    assert first == {"issuer": AUTH, "issuer_host": "auth.fake.example", "issuer_display": "auth.fake.example", "provider": "fake.example",
                     "reason": "issuer_trust_required", "message": first["message"]}
    assert "auth.fake.example" in first["message"]
    assert not world.token_requests and not world.authorize_requests
    assert trust(client, connector["id"], AUTH).status_code == 200
    sign_in(client, world, connector["id"])
    assert stored(tmp_path)["oauth"]["client_issuer"] == AUTH
    # The MCP server now names another authorization server: refused, and the message names its host.
    world.authorization_server = EVIL_AUTH
    world.requests.clear()
    changed = client.post(f"/api/workspace/connectors/{connector['id']}/oauth/start", headers=H, json={}).json["data"]["trust_required"]
    assert changed["reason"] == "client_issuer_changed" and changed["issuer_host"] == "evil-auth.example"
    assert "evil-auth.example" in changed["message"] and "auth.fake.example" in changed["message"]
    assert not [r for r in world.requests if r[0] == "evil-auth.example" and r[2] in ("/token", "/authorize")]
    assert all("app-secret-123" not in json.dumps(r[3]) + r[4] for r in world.requests), "the secret never left"


def test_saving_the_client_id_or_a_new_secret_never_unpins_the_issuer(client, monkeypatch, tmp_path):
    world = use(monkeypatch, FakeWorld(dcr=False))
    connector = create(client, oauth_client_id="my-app", oauth_client_secret="app-secret-123")
    assert trust(client, connector["id"], AUTH).status_code == 200
    # The edit dialog resends the saved ID with a rotated secret; a different ID is a new client for the same service.
    for body in ({"oauth_client_id": "my-app", "oauth_client_secret": "rotated-secret-456"}, {"oauth_client_id": "my-app"}, {"oauth_client_id": "other-app"}):
        assert client.patch(f"/api/workspace/connectors/{connector['id']}", headers=H, json=body).status_code == 200
        assert stored(tmp_path)["oauth"]["client_issuer"] == AUTH, body
    # Only the trust action moves the pin, and it needs a valid https sign-in address.
    assert trust(client, connector["id"], "http://evil-auth.example").status_code == 400
    assert trust(client, connector["id"], EVIL_AUTH).status_code == 200
    assert stored(tmp_path)["oauth"]["client_issuer"] == EVIL_AUTH


def test_trusting_a_new_issuer_revokes_the_old_issuers_tokens(client, monkeypatch, tmp_path):
    world = use(monkeypatch, FakeWorld(dcr=False))
    connector = create(client, oauth_client_id="my-app", oauth_client_secret="app-secret-123")
    world.preregister("my-app", CALLBACK, secret="app-secret-123")
    trust(client, connector["id"], AUTH)
    sign_in(client, world, connector["id"])
    access, refresh = world.issued[-1]
    assert trust(client, connector["id"], EVIL_AUTH).status_code == 200
    assert "access_token" not in stored(tmp_path)["oauth"]
    assert access not in world.access and refresh not in world.refresh


def test_preset_servers_are_pinned_to_their_documented_issuer(client, monkeypatch, tmp_path):
    assert oauth.pinned_issuer("https://mcp.facebook.com/ads") == "https://www.facebook.com/ads"
    assert oauth.pinned_issuer("HTTPS://MCP.HubSpot.com/") == "https://mcp.hubspot.com"
    assert oauth.pinned_issuer(MCP_URL) is None
    # A preset server naming another sign-in service is refused at discovery, for every kind of client.
    monkeypatch.setitem(oauth.PINNED_ISSUERS, MCP_URL, AUTH)
    world = use(monkeypatch, FakeWorld(dcr=False, authorization_server=EVIL_AUTH))
    detected = client.post("/api/workspace/connectors/test", headers=H, json={"url": MCP_URL}).json["data"]["auth"]
    assert detected["usable"] is False and "evil-auth.example" in detected["error"] and "auth.fake.example" in detected["error"]
    assert not [r for r in world.requests if r[0] == "evil-auth.example"]
    # A pasted client for a preset server is pinned from the start: no trust question, and no other issuer accepted.
    world.authorization_server = AUTH
    connector = create(client, oauth_client_id="my-app", oauth_client_secret="app-secret-123")
    world.preregister("my-app", CALLBACK, secret="app-secret-123")
    sign_in(client, world, connector["id"])
    assert stored(tmp_path)["oauth"]["client_issuer"] == AUTH
    assert trust(client, connector["id"], EVIL_AUTH).status_code == 400


# ---------------------------------------------------------------- 4. authorization server mix-up

def test_each_issuer_has_its_own_callback_and_a_code_on_another_issuers_path_is_refused(client, world, tmp_path):
    connector = create(client)
    started = client.post(f"/api/workspace/connectors/{connector['id']}/oauth/start", headers=H, json={}).json["data"]
    assert started["redirect_uri"] == CALLBACK
    assert params_of(started["authorization_url"])["redirect_uri"] == CALLBACK
    assert oauth.issuer_key(AUTH) != oauth.issuer_key(EVIL_AUTH)
    back = urlsplit(world.approve(params_of(started["authorization_url"])))
    wrong_path = back.path.replace(oauth.issuer_key(AUTH), oauth.issuer_key(EVIL_AUTH))
    mixed = client.get(wrong_path + "?" + back.query)
    assert mixed.status_code == 400 and "different service" in mixed.get_data(as_text=True)
    assert not [r for r in world.token_requests if r["grant_type"] == "authorization_code"], "the code was never exchanged"
    assert "access_token" not in stored(tmp_path)["oauth"]


def test_iss_is_required_when_the_server_says_it_sends_it(client, monkeypatch, tmp_path):
    world = use(monkeypatch, FakeWorld(iss_supported=True, send_iss=False))
    connector = create(client)
    started = client.post(f"/api/workspace/connectors/{connector['id']}/oauth/start", headers=H, json={}).json["data"]
    back = urlsplit(world.approve(params_of(started["authorization_url"])))
    missing = client.get(back.path + "?" + back.query)
    assert missing.status_code == 400
    assert not [r for r in world.token_requests if r["grant_type"] == "authorization_code"]
    # With iss present, the same server signs in.
    world.send_iss = True
    sign_in(client, world, connector["id"])
    assert stored(tmp_path)["oauth"]["access_token"]


# ---------------------------------------------------------------- 5. the provider name comes from the verified issuer

def test_a_server_cannot_name_its_sign_in_page(client, monkeypatch):
    use(monkeypatch, FakeWorld(resource_name="Google"))
    detected = client.post("/api/workspace/connectors/test", headers=H, json={"url": MCP_URL}).json["data"]["auth"]
    assert detected["provider"] == "fake.example" and detected["issuer_host"] == "auth.fake.example"
    assert "Google" not in json.dumps(detected)
    assert oauth.provider_name("https://www.facebook.com") == "Facebook"
    assert oauth.provider_name("https://accounts.google.com") == "Google"
    assert oauth.provider_name("https://accounts.google.com.evil.example") == "evil.example"
    assert oauth.provider_name("https://notgoogle.com") == "notgoogle.com"


# ---------------------------------------------------------------- 6. a plain 401 keeps the refresh token

def test_a_401_after_renewing_keeps_the_refresh_token(client, world, tmp_path):
    connector = create(client)
    sign_in(client, world, connector["id"])
    world.reject_tokens = True
    data = client.post(f"/api/workspace/connectors/{connector['id']}/discover", headers=H).json["data"]
    assert data["status"] == "auth_required"
    row = stored(tmp_path)
    assert row["oauth"]["refresh_token"] in world.refresh, "the (rotated) refresh token is kept"
    assert row["oauth"]["access_token"]
    # The server accepts tokens again: no new sign-in needed.
    world.reject_tokens = False
    assert client.post(f"/api/workspace/connectors/{connector['id']}/discover", headers=H).json["data"]["status"] == "connected"


def test_decisions_use_error_codes_not_message_text():
    assert mcp._status_for(mcp.ConnectorAuthenticationError("anything at all", status=401, code="expired")) == "expired"
    assert mcp._status_for(mcp.ConnectorAuthenticationError("Sign-in expired, words only", status=401)) == "auth_required"
    assert mcp._status_for(mcp.ConnectorAuthenticationError("x", status=401, code="rejected")) == "auth_required"


# ---------------------------------------------------------------- 7. one Authorization header at most; no early auth switch

def test_tokens_are_not_stored_next_to_an_authorization_header(client, plain_http, tmp_path):
    saved = client.post("/api/workspace/connectors", headers=H, json={"name": "Api", "url": MCP_URL, "headers": {"authorization": "Basic abcd"}})
    assert saved.status_code == 201
    with pytest.raises(mcp.ConnectorError, match="Authorization header"):
        mcp.store_tokens(saved.json["data"]["id"], MCP_URL, {"access_token": "at-x", "issuer": AUTH})
    assert stored(tmp_path)["auth_type"] == "none" and "access_token" not in stored(tmp_path)["oauth"]


def test_starting_sign_in_does_not_switch_a_token_connector(client, world, tmp_path):
    saved = client.post("/api/workspace/connectors", headers=H, json={"name": "Ads", "url": MCP_URL, "token": "bearer-1234"}).json["data"]
    assert client.post(f"/api/workspace/connectors/{saved['id']}/oauth/start", headers=H, json={}).status_code == 200
    row = stored(tmp_path)
    assert row["auth_type"] == "bearer" and row["token"] == "bearer-1234"


@pytest.fixture
def plain_http(monkeypatch):
    monkeypatch.setattr(mcp, "_http", lambda *a: pytest.fail("no network in this test"))


# ---------------------------------------------------------------- 9. the callback page's inline JSON

def test_callback_page_escapes_its_inline_json():
    page = api._page("mcp_0123456789ab", False, "x</script><!--<b>&amp;").get_data(as_text=True)
    script = page[page.index("<script"):]
    inline = script[script.index(">") + 1:script.index("</script>")]
    assert "<" not in inline and ">" not in inline and "&" not in inline
    assert "\\u003c/script\\u003e\\u003c!--" in inline
    assert "&lt;/script&gt;&lt;!--" in page
    ok = api._page("mcp_0123456789ab", True, "Signed in.").get_data(as_text=True)
    assert "Signed in as" not in ok


def test_callback_message_carries_no_account_name(client, world):
    connector = create(client)
    page = sign_in(client, world, connector["id"]).get_data(as_text=True)
    assert "ada@example.com" not in page


# ---------------------------------------------------------------- 10. NAT64 and IPv4-mapped addresses

@pytest.mark.parametrize("address", ["64:ff9b::7f00:1", "64:ff9b::a00:1", "64:ff9b:1::a00:1", "64:ff9b::808:808", "::ffff:127.0.0.1", "::ffff:10.0.0.1"])
def test_nat64_and_mapped_private_addresses_are_not_public(address):
    assert mcp._is_public(address) is False


def test_mapped_public_address_stays_public_and_nat64_is_refused_everywhere(client, monkeypatch):
    assert mcp._is_public("::ffff:8.8.8.8") is True
    assert client.post("/api/workspace/connectors", headers=H, json={"name": "N", "url": "https://[64:ff9b::7f00:1]/mcp"}).status_code == 400
    monkeypatch.setattr(mcp.socket, "getaddrinfo", lambda *a, **k: [(None, None, None, None, ("64:ff9b::7f00:1", 443, 0, 0))])
    with pytest.raises(mcp.ConnectorError, match="public addresses"):
        mcp._resolve("https://nat64.example/mcp")
    with pytest.raises(oauth.OAuthError):
        mcp._fetch("GET", "https://nat64.example/.well-known/oauth-authorization-server")


# ---------------------------------------------------------------- recheck: 7. discover never changes the auth type

def test_a_401_offering_sign_in_does_not_turn_a_token_connector_into_oauth(client, world, tmp_path):
    saved = client.post("/api/workspace/connectors", headers=H, json={"name": "Ads", "url": MCP_URL, "token": "bearer-1234"}).json["data"]
    data = client.post(f"/api/workspace/connectors/{saved['id']}/discover", headers=H).json["data"]
    assert data["status"] == "auth_required" and data["auth"]["detected"]["type"] == "oauth"
    assert stored(tmp_path)["auth_type"] == "bearer"
    world.requests.clear()
    client.post(f"/api/workspace/connectors/{saved['id']}/discover", headers=H)
    first = next(r for r in world.requests if r[2] == "/mcp")
    assert first[3]["Authorization"] == "Bearer bearer-1234", "the token is still sent after the 401"


def test_a_401_does_not_turn_a_custom_authorization_header_into_oauth(client, world, tmp_path):
    saved = client.post("/api/workspace/connectors", headers=H, json={"name": "Api", "url": MCP_URL, "headers": {"Authorization": "Basic abcd"}}).json["data"]
    client.post(f"/api/workspace/connectors/{saved['id']}/discover", headers=H)
    assert stored(tmp_path)["auth_type"] == "none"
    # The connector can still be edited and saved as before.
    assert client.patch(f"/api/workspace/connectors/{saved['id']}", headers=H, json={"name": "Api 2", "headers": {"Authorization": ""}}).status_code == 200


# ---------------------------------------------------------------- recheck: B. hosts shown as ASCII, names from the PSL

def test_look_alike_hosts_show_as_punycode_and_names_use_the_public_suffix_list():
    cyrillic = "https://accounts.g\u043e\u043egle.com"
    assert oauth.issuer_host(cyrillic) == "accounts.xn--ggle-55da.com"
    assert oauth.provider_name(cyrillic) == "xn--ggle-55da.com"
    assert oauth.provider_name("https://login.evil.co.uk") == "evil.co.uk"
    assert oauth.provider_name("https://auth.tenant.github.io") == "tenant.github.io"
    assert oauth.provider_name("https://sso.example.com.au") == "example.com.au"
    assert oauth.registrable_domain("www.ck") == "www.ck" and oauth.registrable_domain("a.b.ck") == "a.b.ck"
    assert oauth.provider_name("https://www.facebook.com/ads") == "Facebook"


def test_the_bundled_suffix_list_is_read_from_disk_only(monkeypatch):
    monkeypatch.setattr(oauth, "_PSL", None)
    monkeypatch.setattr(mcp, "_open", lambda *a, **k: pytest.fail("the list is never fetched"))
    assert oauth.registrable_domain("x.y.example.co.uk") == "example.co.uk"


def test_a_look_alike_issuer_is_shown_by_its_punycode_host(client, monkeypatch):
    world = use(monkeypatch, FakeWorld(authorization_server="https://accounts.g\u043e\u043egle.com"))
    detected = client.post("/api/workspace/connectors/test", headers=H, json={"url": MCP_URL}).json["data"]["auth"]
    assert "Google" not in json.dumps(detected) and "\u043e" not in json.dumps(detected, ensure_ascii=False)


# ---------------------------------------------------------------- recheck: C. revocation runs outside the lock

def test_sign_out_and_remove_revoke_after_releasing_the_connector_lock(client, world):
    connector = create(client)
    sign_in(client, world, connector["id"])
    held = []
    world.on_revoke = lambda token: held.append(mcp._refresh_lock(connector["id"]).locked())
    client.post(f"/api/workspace/connectors/{connector['id']}/oauth/sign-out", headers=H, json={})
    sign_in(client, world, connector["id"])
    client.delete(f"/api/workspace/connectors/{connector['id']}", headers=H)
    assert held and not any(held), "no revocation request ran while the lock was held"


def test_a_refresh_that_lost_the_race_revokes_outside_the_lock(client, world, tmp_path):
    connector = create(client)
    sign_in(client, world, connector["id"])
    set_stored(tmp_path, expires_at=1)
    held = []
    world.on_revoke = lambda token: held.append(mcp._refresh_lock(connector["id"]).locked())

    def signed_out_elsewhere(form):
        rows = json.loads((tmp_path / "workspace_connectors.json").read_text())
        rows[0]["oauth"]["token_gen"] = int(rows[0]["oauth"].get("token_gen") or 0) + 1
        (tmp_path / "workspace_connectors.json").write_text(json.dumps(rows))
    world.on_refresh = signed_out_elsewhere
    with pytest.raises(mcp.ConnectorAuthenticationError):
        mcp._Client(dict(stored(tmp_path)), connector["id"])
    assert held and not any(held)


# ---------------------------------------------------------------- recheck: D. the callback exemption is exact

@pytest.mark.parametrize("path", [BASE + "/" + "0" * 16 + "/more", BASE + "/" + "A" * 16, BASE + "/" + "0" * 15, BASE + "/" + "0" * 17, BASE])
def test_only_the_exact_callback_path_skips_the_tokens(client, monkeypatch, path):
    monkeypatch.setenv("MM_API_AUTH_TOKEN", "t" * 40)
    assert client.get(path).status_code == 401
    assert api.oauth.CALLBACK_RE.fullmatch(path) is None


def test_the_exact_callback_path_still_skips_them(client, monkeypatch):
    monkeypatch.setenv("MM_API_AUTH_TOKEN", "t" * 40)
    assert client.get(BASE + "/" + "0" * 16 + "?state=x&code=y").status_code == 400


# ---------------------------------------------------------------- recheck: E. dropped tokens are revoked

def test_moving_the_address_revokes_the_dropped_tokens(client, world, tmp_path):
    connector = create(client)
    sign_in(client, world, connector["id"])
    access, refresh = world.issued[-1]
    assert client.patch(f"/api/workspace/connectors/{connector['id']}", headers=H, json={"url": "https://other.example.com/mcp"}).status_code == 200
    assert "access_token" not in stored(tmp_path)["oauth"]
    assert access not in world.access and refresh not in world.refresh


def test_a_new_issuer_at_sign_in_revokes_the_old_issuers_tokens(client, world, tmp_path):
    connector = create(client)
    sign_in(client, world, connector["id"])
    access, refresh = world.issued[-1]
    world.authorization_server = EVIL_AUTH          # the server moved to another sign-in service (dynamic client)
    assert client.post(f"/api/workspace/connectors/{connector['id']}/oauth/start", headers=H, json={}).status_code == 200
    assert "access_token" not in stored(tmp_path)["oauth"]
    assert access not in world.access and refresh not in world.refresh


# ---------------------------------------------------------------- recheck 2: a client change drops and revokes tokens

@pytest.mark.parametrize("change", [{"oauth_client_id": "another-app"}, {"clear_oauth_client": True}])
def test_changing_or_clearing_the_client_revokes_its_tokens(client, monkeypatch, tmp_path, change):
    world = use(monkeypatch, FakeWorld(dcr=False))
    connector = create(client, oauth_client_id="my-app", oauth_client_secret="app-secret-123")
    world.preregister("my-app", CALLBACK, secret="app-secret-123")
    trust(client, connector["id"], AUTH)
    sign_in(client, world, connector["id"])
    access, refresh = world.issued[-1]
    generation = stored(tmp_path)["oauth"]["token_gen"]
    assert client.patch(f"/api/workspace/connectors/{connector['id']}", headers=H, json=change).status_code == 200
    row = stored(tmp_path)
    assert "access_token" not in row["oauth"] and "refresh_token" not in row["oauth"]
    assert row["oauth"]["token_gen"] > generation
    assert row["oauth"].get("client_issuer") == (AUTH if "oauth_client_id" in change else None)
    # Revoked with the old client (HTTP Basic as my-app), which is the client the tokens were issued to.
    assert access not in world.access and refresh not in world.refresh


def test_the_same_client_id_with_a_new_secret_keeps_the_sign_in(client, monkeypatch, tmp_path):
    world = use(monkeypatch, FakeWorld(dcr=False))
    connector = create(client, oauth_client_id="my-app", oauth_client_secret="app-secret-123")
    world.preregister("my-app", CALLBACK, secret="app-secret-123")
    trust(client, connector["id"], AUTH)
    sign_in(client, world, connector["id"])
    access, _ = world.issued[-1]
    client.patch(f"/api/workspace/connectors/{connector['id']}", headers=H, json={"oauth_client_id": "my-app", "oauth_client_secret": "app-secret-123"})
    assert stored(tmp_path)["oauth"]["access_token"] == access and access in world.access


def test_a_refresh_without_a_client_asks_for_sign_in_instead_of_failing(client, monkeypatch, tmp_path):
    world = use(monkeypatch, FakeWorld(dcr=False))
    connector = create(client, oauth_client_id="my-app", oauth_client_secret="app-secret-123")
    world.preregister("my-app", CALLBACK, secret="app-secret-123")
    trust(client, connector["id"], AUTH)
    sign_in(client, world, connector["id"])
    # A record left without a client (as an older version could leave it): the refresh must not crash.
    rows = json.loads((tmp_path / "workspace_connectors.json").read_text())
    rows[0]["oauth"] = {k: v for k, v in rows[0]["oauth"].items() if not k.startswith("client_")}
    rows[0]["oauth"]["expires_at"] = 1
    (tmp_path / "workspace_connectors.json").write_text(json.dumps(rows))
    response = client.post(f"/api/workspace/connectors/{connector['id']}/discover", headers=H)
    assert response.status_code == 200
    assert response.json["data"]["status"] == "expired"
    assert not [r for r in world.token_requests if r["grant_type"] == "refresh_token"]
    with pytest.raises(oauth.OAuthError) as caught:
        oauth._client_auth({}, {})
    assert caught.value.code == "client_missing"


# ---------------------------------------------------------------- recheck 3: one save that moves and changes the client

def test_a_move_and_a_client_change_in_one_save_revoke_with_the_old_client(client, monkeypatch, tmp_path):
    world = use(monkeypatch, FakeWorld(dcr=False))
    connector = create(client, oauth_client_id="my-app", oauth_client_secret="app-secret-123")
    world.preregister("my-app", CALLBACK, secret="app-secret-123")
    trust(client, connector["id"], AUTH)
    sign_in(client, world, connector["id"])
    access, refresh = world.issued[-1]
    seen = []
    world.on_revoke = lambda token: seen.append(token)
    changed = client.patch(f"/api/workspace/connectors/{connector['id']}", headers=H,
                           json={"url": "https://other.example.com/mcp", "oauth_client_id": "new-app", "oauth_client_secret": "new-secret-9"})
    assert changed.status_code == 200
    assert set(seen) == {access, refresh}
    assert access not in world.access and refresh not in world.refresh
    assert stored(tmp_path)["oauth"]["client_id"] == "new-app" and "access_token" not in stored(tmp_path)["oauth"]


# ---------------------------------------------------------------- recheck 2: the trust prompt shows the whole issuer

def test_issuer_display_keeps_the_path_and_port():
    assert oauth.issuer_display("https://login.microsoftonline.com/tenant-a/v2.0") == "login.microsoftonline.com/tenant-a/v2.0"
    assert oauth.issuer_display("https://login.microsoftonline.com/tenant-a/v2.0/") == "login.microsoftonline.com/tenant-a/v2.0"
    assert oauth.issuer_display("https://auth.example.com:8443/t") == "auth.example.com:8443/t"
    assert oauth.issuer_display("https://accounts.g\u043e\u043egle.com/x y") == "accounts.xn--ggle-55da.com/x%20y"
    assert oauth.issuer_display(AUTH) == "auth.fake.example"


def test_a_tenant_switch_on_the_same_host_is_shown_by_its_path(client, monkeypatch, tmp_path):
    tenant_a, tenant_b = AUTH + "/tenant-a", AUTH + "/tenant-b"
    world = use(monkeypatch, FakeWorld(dcr=False, authorization_server=tenant_a))
    connector = create(client, oauth_client_id="my-app", oauth_client_secret="app-secret-123")
    assert trust(client, connector["id"], tenant_a).status_code == 200
    world.authorization_server = tenant_b
    monkeypatch.setattr(oauth, "authorization_server_metadata", lambda issuer: {
        "issuer": issuer, "authorization_endpoint": issuer + "/authorize", "token_endpoint": issuer + "/token", "iss_supported": False})
    asked = client.post(f"/api/workspace/connectors/{connector['id']}/oauth/start", headers=H, json={}).json["data"]["trust_required"]
    assert asked["reason"] == "client_issuer_changed"
    assert asked["issuer_display"] == "auth.fake.example/tenant-b" and asked["previous_display"] == "auth.fake.example/tenant-a"
    assert asked["same_host"] is True
    assert "auth.fake.example/tenant-b" in asked["message"] and "auth.fake.example/tenant-a" in asked["message"]
    assert not world.token_requests


def test_a_sign_out_during_a_check_is_not_reported_connected(client, world, tmp_path, monkeypatch):
    connector = create(client)
    sign_in(client, world, connector["id"])
    original = mcp._Client.tools

    def tools_then_sign_out(self):
        listed = original(self)
        mcp.sign_out(connector["id"])          # another request signs out while this check is finishing
        return listed
    monkeypatch.setattr(mcp._Client, "tools", tools_then_sign_out)
    data = client.post(f"/api/workspace/connectors/{connector['id']}/discover", headers=H).json["data"]
    assert data["status"] == "auth_required" and data["tools"] == []
    assert "access_token" not in stored(tmp_path)["oauth"]
