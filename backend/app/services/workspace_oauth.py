"""OAuth sign-in for remote MCP servers, following the MCP authorization spec (2025-06-18 and 2025-11-25).

Flow: an unauthenticated MCP request gets 401 -> WWW-Authenticate `resource_metadata` (or the RFC 9728 well-known
fallbacks) -> protected resource metadata -> authorization server metadata (RFC 8414, then OpenID discovery) ->
dynamic client registration (RFC 7591) when offered, otherwise a client ID the user pasted -> authorization code with
PKCE S256, `state` and the RFC 8707 `resource` parameter -> a loopback callback on this backend whose path names
the issuer (`callback/<issuer key>`), so a code can only come back to the flow for that issuer -> token exchange.
Tokens are refreshed shortly before they expire and once on a 401; disconnecting revokes them (RFC 7009) where the
server has a revocation endpoint and then deletes them.

Every request goes through the connector transport (`workspace_connectors._fetch`): https only, every DNS answer
public, the checked address pinned, TLS verified against the hostname and redirects refused. Tokens, client secrets,
code verifiers and authorization codes are never logged, never returned to the browser and never put in a URL; the
only URLs that carry anything are the authorization request (state, PKCE challenge) and the callback (code, state),
as the spec requires.
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

FLOW_TTL = 600                  # seconds a started sign-in stays valid
REFRESH_MARGIN = 60             # refresh this many seconds before expiry
_FLOWS = {}
_FLOW_LOCK = threading.Lock()
_MAX_FLOWS = 50
COOKIE_PREFIX = "mm_oauth_"
CALLBACK_PATH = "/api/workspace/connectors/oauth/callback"
# The only paths the provider's redirect may use: the callback plus one issuer key (16 lowercase hex characters).
CALLBACK_RE = re.compile(r"^/api/workspace/connectors/oauth/callback/[0-9a-f]{16}$")
KEY_RE = re.compile(r"^[0-9a-f]{16}$")


class OAuthError(ValueError):
    """A sign-in problem with a plain message that is safe to show (never a token or a response body). `issuer` is
    set when the problem is which sign-in service to trust, so the dialog can show its host and ask."""

    def __init__(self, message, code="oauth_error", issuer=None, previous=None):
        super().__init__(message)
        self.code = code
        self.issuer = issuer
        self.previous = previous


def _svc():
    from . import workspace_connectors
    return workspace_connectors


# ---------------------------------------------------------------- helpers

def parse_challenge(header):
    """Parameters of the Bearer challenge in a WWW-Authenticate header (RFC 6750 section 3, RFC 9728 section 5.1)."""
    if not isinstance(header, str) or len(header) > 4096:
        return {}
    match = re.search(r"(?i)(?:^|,)\s*bearer\b(.*)", header)
    if not match:
        return {}
    params = {}
    for key, quoted, bare in re.findall(r'([A-Za-z_][A-Za-z0-9_-]*)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^\s,"]+))', match.group(1)):
        key = key.lower()
        if key in params:
            continue
        params[key] = (re.sub(r"\\(.)", r"\1", quoted) if quoted or not bare else bare)[:2048]
    return params


def canonical_resource(url):
    """RFC 8707 canonical form: lowercase scheme and host, no fragment, no trailing slash unless it is the whole path."""
    parts = urlsplit(url)
    path = parts.path.rstrip("/") if parts.path not in ("", "/") else ""
    netloc = (parts.hostname or "").lower() + (f":{parts.port}" if parts.port and parts.port != 443 else "")
    return urlunsplit((parts.scheme.lower(), netloc, path, parts.query, ""))


def _covers(resource, server_url):
    """The metadata's resource is this server's URL, or a same-origin parent of it (RFC 9728 section 3.3)."""
    a, b = urlsplit(canonical_resource(resource)), urlsplit(canonical_resource(server_url))
    if (a.scheme, a.netloc) != (b.scheme, b.netloc) or a.query:
        return False
    return not a.path or b.path == a.path or b.path.startswith(a.path.rstrip("/") + "/")


def pkce_pair():
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _https(value, field):
    """An authorization server URL: https with a host, no credentials or fragment. Public addresses are checked when
    the request is made (DNS answers too); a literal private address is refused here."""
    svc = _svc()
    if not isinstance(value, str) or not value or len(value) > 2048 or any(ord(c) < 33 for c in value):
        raise OAuthError(f"The sign-in server sent an invalid {field}.")
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.username is not None or parts.password is not None or parts.fragment:
        raise OAuthError("This server's sign-in page is not on a secure https address, so MarketMirror will not use it.", "insecure_authorization_server")
    try:
        svc.check_public_host(parts.hostname)
    except svc.ConnectorError as exc:
        raise OAuthError("This server's sign-in page is on a private or local address, so MarketMirror will not use it.", "private_authorization_server") from exc
    if not ascii_host(parts.hostname):
        raise OAuthError(f"The sign-in server sent an invalid {field}.", "invalid_host")
    return value


def _get_json(url):
    status, _, data = _svc()._fetch("GET", url, headers={"Accept": "application/json"})
    return status, data


# Display names for sign-in services, by the issuer's registrable domain. Anything else shows its own domain. The
# server's own words (resource_name, client names) are never used, so a server cannot label a look-alike page "Google".
KNOWN_ISSUERS = {"facebook.com": "Facebook", "meta.com": "Meta", "google.com": "Google", "hubspot.com": "HubSpot",
                 "klaviyo.com": "Klaviyo", "posthog.com": "PostHog", "stripe.com": "Stripe", "notion.com": "Notion",
                 "notion.so": "Notion", "linear.app": "Linear"}


# Sign-in services named in each preset server's own protected resource metadata (its `authorization_servers`,
# read 2026-12-07). A preset server that names any other issuer is refused, and a pasted client ID for it is pinned
# to this issuer from the start. Keep in step with MCP_PRESETS in frontend/src/workspace/connections.js.
PINNED_ISSUERS = {
    "https://mcp.facebook.com/ads": "https://www.facebook.com/ads",     # Meta Ads
    "https://mcp.hubspot.com": "https://mcp.hubspot.com",               # HubSpot
    "https://mcp.klaviyo.com/mcp": "https://mcp.klaviyo.com",           # Klaviyo
    "https://mcp.posthog.com/mcp": "https://oauth.posthog.com",         # PostHog
    "https://mcp.stripe.com": "https://access.stripe.com/mcp",          # Stripe
    "https://mcp.notion.com/mcp": "https://mcp.notion.com",             # Notion
    "https://mcp.linear.app/mcp": "https://mcp.linear.app",             # Linear
}


def same_issuer(a, b):
    return isinstance(a, str) and isinstance(b, str) and a.rstrip("/") == b.rstrip("/")


def pinned_issuer(server_url):
    try:
        return PINNED_ISSUERS.get(canonical_resource(server_url))
    except ValueError:
        return None


def ascii_host(host):
    """A hostname as shown to people: lowercase ASCII, with any non-ASCII label in punycode (xn--), so a look-alike
    such as gооgle.com with Cyrillic letters shows as xn--ggle-55da.com. Empty when it has no valid ASCII form."""
    host = (host or "").strip().lower().rstrip(".")
    if not host:
        return ""
    try:
        value = host.encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        return ""
    return value if re.fullmatch(r"[a-z0-9.-]{1,253}", value) else ""


def issuer_host(issuer):
    return ascii_host(urlsplit(issuer or "").hostname or "")


def issuer_display(issuer):
    """The whole issuer as a person should compare it: punycode host, a non-default port, and the path, since one
    host can serve many tenants (login.microsoftonline.com/<tenant>/v2.0). No scheme; the path is percent-encoded
    so nothing in it can pass for another character."""
    parts = urlsplit(issuer or "")
    host = issuer_host(issuer)
    if not host:
        return ""
    try:
        port = parts.port
    except ValueError:
        port = None
    path = quote(parts.path.rstrip("/"), safe="/-._~%!$&'()*+,;=:@")
    query = "?" + quote(parts.query, safe="=&-._~%") if parts.query else ""
    return host + (f":{port}" if port and port != 443 else "") + path + query


_PSL = None


def _suffix_rules():
    """The bundled Public Suffix List (public_suffix_list.dat next to this file; never fetched at runtime)."""
    global _PSL
    if _PSL is None:
        rules, wildcards, exceptions = set(), set(), set()
        path = Path(__file__).resolve().parent / "public_suffix_list.dat"
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("//"):
                continue
            target = exceptions if line.startswith("!") else wildcards if line.startswith("*.") else rules
            rule = line[1:] if line.startswith("!") else line[2:] if line.startswith("*.") else line
            rule = ascii_host(rule)
            if rule:
                target.add(rule)
        _PSL = (rules, wildcards, exceptions)
    return _PSL


def registrable_domain(host):
    """The public suffix plus one label (evil.co.uk, not co.uk), per the Public Suffix List algorithm."""
    host = ascii_host(host)
    labels = host.split(".") if host else []
    if len(labels) < 2:
        return host
    rules, wildcards, exceptions = _suffix_rules()
    suffix_len = 1                                   # the implicit "*" rule
    for i in range(len(labels)):
        candidate = ".".join(labels[i:])
        if candidate in exceptions:
            suffix_len = len(labels) - i - 1
            break
        if candidate in rules or (i + 1 < len(labels) and ".".join(labels[i + 1:]) in wildcards):
            suffix_len = len(labels) - i
            break
    if suffix_len >= len(labels):
        return host                                  # the host is itself a public suffix
    return ".".join(labels[-(suffix_len + 1):])


def provider_name(issuer):
    """The button's name for a verified issuer: a fixed name for known domains, else the issuer's registrable domain."""
    host = issuer_host(issuer)
    for domain, name in KNOWN_ISSUERS.items():
        if host == domain or host.endswith("." + domain):
            return name
    return registrable_domain(host) or host or "the provider"


def issuer_key(issuer):
    """The callback path segment for an issuer (RFC 9207 section 4 mix-up defence by distinct redirect URIs)."""
    return hashlib.sha256((issuer or "").encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- discovery

def discover(server_url, challenge=None):
    """Find how to sign in to an MCP server that answered 401. Returns plain metadata (no secrets)."""
    challenge = challenge or {}
    parts = urlsplit(server_url)
    origin = f"{parts.scheme}://{parts.netloc}"
    candidates = []
    if challenge.get("resource_metadata"):
        candidates.append(_https(challenge["resource_metadata"], "resource metadata address"))
    else:
        path = parts.path.rstrip("/")
        if path:
            candidates.append(f"{origin}/.well-known/oauth-protected-resource{path}")
        candidates.append(f"{origin}/.well-known/oauth-protected-resource")
    prm, prm_url = None, None
    for candidate in candidates:
        status, data = _get_json(candidate)
        if status == 200 and isinstance(data, dict):
            prm, prm_url = data, candidate
            break
    if prm is None:
        raise OAuthError("This server asks for an access token and does not offer a sign-in page.", "no_oauth")
    resource = prm.get("resource")
    if not isinstance(resource, str) or not _covers(resource, server_url):
        raise OAuthError("The server's sign-in details name a different address, so MarketMirror stopped.", "resource_mismatch")
    servers = prm.get("authorization_servers")
    if not isinstance(servers, list) or not servers or not all(isinstance(s, str) for s in servers):
        raise OAuthError("The server does not name a sign-in service.", "no_authorization_server")
    issuer = _https(servers[0], "sign-in service address")
    pinned = pinned_issuer(server_url)
    if pinned and not same_issuer(issuer, pinned):
        raise OAuthError(f"This server sends sign-in to {issuer_display(issuer)}, not to {issuer_display(pinned)} as its maker documents, "
                         "so MarketMirror stopped.", "issuer_not_pinned", issuer, pinned)
    metadata = authorization_server_metadata(issuer)
    scope = challenge.get("scope")
    if not scope and isinstance(prm.get("scopes_supported"), list):
        scope = " ".join(s for s in prm["scopes_supported"] if isinstance(s, str) and re.fullmatch(r"[\x21\x23-\x5b\x5d-\x7e]{1,200}", s))
    return {
        # The metadata's own resource identifier (this server's URL or its same-origin parent), as the TypeScript SDK does.
        "resource": canonical_resource(resource),
        "resource_metadata": prm_url,
        "issuer": metadata["issuer"],
        "authorization_endpoint": metadata["authorization_endpoint"],
        "token_endpoint": metadata["token_endpoint"],
        "registration_endpoint": metadata.get("registration_endpoint"),
        "revocation_endpoint": metadata.get("revocation_endpoint"),
        "token_auth_methods": metadata.get("token_auth_methods") or ["client_secret_basic"],
        "scope": (scope or "")[:2000],
        "iss_required": metadata.get("iss_supported") is True,
        "provider": provider_name(metadata["issuer"]),
        "issuer_host": issuer_host(metadata["issuer"]),
    }


def authorization_server_metadata(issuer):
    """RFC 8414 / OpenID discovery in the order the MCP spec gives, with the issuer checked (RFC 8414 section 3.3)."""
    parts = urlsplit(issuer)
    origin = f"{parts.scheme}://{parts.netloc}"
    path = parts.path.rstrip("/")
    if path:
        urls = [f"{origin}/.well-known/oauth-authorization-server{path}", f"{origin}/.well-known/openid-configuration{path}",
                f"{origin}{path}/.well-known/openid-configuration"]
    else:
        urls = [f"{origin}/.well-known/oauth-authorization-server", f"{origin}/.well-known/openid-configuration"]
    for url in urls:
        status, data = _get_json(url)
        if status != 200 or not isinstance(data, dict):
            continue
        if data.get("issuer") != issuer and data.get("issuer") != issuer.rstrip("/"):
            raise OAuthError("The sign-in service's details do not match its address, so MarketMirror stopped.", "issuer_mismatch")
        methods = data.get("code_challenge_methods_supported")
        if not isinstance(methods, list) or "S256" not in methods:
            # MCP authorization spec: without code_challenge_methods_supported the client MUST refuse to proceed.
            raise OAuthError("The sign-in service does not support PKCE (S256), which MCP requires.", "no_pkce")
        out = {"issuer": data["issuer"],
               "authorization_endpoint": _https(data.get("authorization_endpoint"), "authorization address"),
               "token_endpoint": _https(data.get("token_endpoint"), "token address")}
        for key in ("registration_endpoint", "revocation_endpoint"):
            if data.get(key):
                out[key] = _https(data[key], key.replace("_", " "))
        # RFC 9207: when the server says it sends `iss` in the authorization response, a response without it is refused.
        out["iss_supported"] = data.get("authorization_response_iss_parameter_supported") is True
        if isinstance(data.get("token_endpoint_auth_methods_supported"), list):
            out["token_auth_methods"] = [m for m in data["token_endpoint_auth_methods_supported"] if isinstance(m, str)][:10]
        return out
    raise OAuthError("The sign-in service did not publish its details.", "no_authorization_server_metadata")


# ---------------------------------------------------------------- client registration

def register_client(info, redirect_uri):
    """RFC 7591 dynamic registration as a public client (no secret) for this loopback redirect."""
    body = {"client_name": "MarketMirror", "redirect_uris": [redirect_uri], "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none"}
    if info.get("scope"):
        body["scope"] = info["scope"]
    status, _, data = _svc()._fetch("POST", info["registration_endpoint"], json_body=body, headers={"Accept": "application/json"})
    if status not in (200, 201) or not isinstance(data, dict) or not isinstance(data.get("client_id"), str) or not data["client_id"]:
        raise OAuthError("The sign-in service refused to register MarketMirror. Paste a client ID instead.", "registration_failed")
    secret = data.get("client_secret") if isinstance(data.get("client_secret"), str) else ""
    method = data.get("token_endpoint_auth_method") if isinstance(data.get("token_endpoint_auth_method"), str) else ("client_secret_basic" if secret else "none")
    return {"client_id": data["client_id"][:512], "client_secret": secret[:2048], "client_auth": method,
            "client_source": "dynamic", "client_issuer": info["issuer"], "client_redirect_uri": redirect_uri}


def _client_auth(oauth, form):
    """Add client authentication to a token-endpoint form. Returns extra headers."""
    if not isinstance(oauth.get("client_id"), str) or not oauth["client_id"]:
        raise OAuthError("This server's client ID was removed. Sign in again.", "client_missing")
    secret = oauth.get("client_secret") or ""
    form["client_id"] = oauth["client_id"]
    if not secret:
        return {}
    method = oauth.get("client_auth") or ""
    if method == "client_secret_post" or (not method and "client_secret_post" in (oauth.get("token_auth_methods") or [])
                                            and "client_secret_basic" not in (oauth.get("token_auth_methods") or [])):
        form["client_secret"] = secret
        return {}
    from urllib.parse import quote
    pair = f"{quote(oauth['client_id'], safe='')}:{quote(secret, safe='')}".encode()
    form.pop("client_id", None)
    return {"Authorization": "Basic " + base64.b64encode(pair).decode()}


# ---------------------------------------------------------------- the authorization code flow

def _bind_hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def cookie_name(state):
    return COOKIE_PREFIX + hashlib.sha256(state.encode("utf-8")).hexdigest()[:16]


def redirect_for(base, issuer):
    """This app's callback for one issuer: `<origin>/api/workspace/connectors/oauth/callback/<issuer key>`."""
    return f"{base.rstrip('/')}/{issuer_key(issuer)}"


def start(connector_id, row, redirect_base):
    """Begin sign-in for a saved connector. Returns the authorization URL, the state and a browser-binding nonce the
    caller sets as an HttpOnly cookie; the callback requires both. `redirect_base` is the callback path on this app's
    origin; the issuer's key is appended so each sign-in service has its own redirect URI."""
    svc = _svc()
    challenge = {}
    try:
        svc.probe({**row, "oauth": {}, "token": ""})   # unauthenticated, to read the server's own challenge
        raise OAuthError("This server answered without signing in, so there is nothing to sign in to.", "no_auth_needed")
    except svc.ConnectorAuthenticationError as exc:
        if exc.status != 401 and not (exc.status == 403 and (exc.challenge or {}).get("error") == "insufficient_scope"):
            raise OAuthError(str(exc), "access_denied") from exc
        challenge = exc.challenge or {}
    info = discover(row["url"], challenge)
    redirect_uri = redirect_for(redirect_base, info["issuer"])
    oauth = dict(row.get("oauth") or {})
    if oauth.get("client_source") == "manual" and oauth.get("client_id"):
        # A pasted client (and its secret) belongs to the sign-in service it was first used with. If the MCP server
        # later names another one, the secret would go to that service's token endpoint, so stop instead.
        trusted = oauth.get("client_issuer") or pinned_issuer(row["url"])
        if not trusted:
            raise OAuthError(f"Sign-in for this server goes to {issuer_display(info['issuer'])}. Trust this sign-in service before your "
                             "client ID and secret are sent to it.", "issuer_trust_required", info["issuer"])
        if not same_issuer(trusted, info["issuer"]):
            raise OAuthError(f"This server now sends sign-in to {issuer_display(info['issuer'])}, not to {issuer_display(trusted)} that "
                             "your client ID was trusted with.", "client_issuer_changed", info["issuer"], trusted)
        client = {key: oauth.get(key) for key in ("client_id", "client_secret", "client_auth", "client_source")}
        client["client_issuer"] = info["issuer"]
    elif (oauth.get("client_source") == "dynamic" and oauth.get("client_id") and oauth.get("client_issuer") == info["issuer"]
          and oauth.get("client_redirect_uri") == redirect_uri):
        client = {key: oauth.get(key) for key in ("client_id", "client_secret", "client_auth", "client_source", "client_issuer", "client_redirect_uri")}
    elif info.get("registration_endpoint"):
        client = register_client(info, redirect_uri)
    else:
        raise OAuthError("This sign-in service needs a client ID. Register MarketMirror with the provider, then paste its client ID.", "client_id_required")
    verifier, code_challenge = pkce_pair()
    state = secrets.token_urlsafe(32)
    binding = secrets.token_urlsafe(32)
    params = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect_uri, "state": state,
              "code_challenge": code_challenge, "code_challenge_method": "S256", "resource": info["resource"]}
    if info.get("scope"):
        params["scope"] = info["scope"]
    endpoint = info["authorization_endpoint"]
    url = endpoint + ("&" if urlsplit(endpoint).query else "?") + urlencode(params)
    now = time.time()
    with _FLOW_LOCK:
        for key in [k for k, flow in _FLOWS.items() if flow["created"] + FLOW_TTL < now]:
            _FLOWS.pop(key, None)
        if len(_FLOWS) >= _MAX_FLOWS:
            _FLOWS.pop(min(_FLOWS, key=lambda k: _FLOWS[k]["created"]))
        _FLOWS[state] = {"connector_id": connector_id, "url": row["url"], "verifier": verifier, "redirect_uri": redirect_uri,
                         "binding": _bind_hash(binding), "created": now, "info": info, "client": client}
    # Remember the discovered endpoints and client now, so the dialog can show the provider before the callback.
    # The connector's auth type changes only when tokens arrive (store_tokens).
    svc.update_oauth(connector_id, row["url"], {**{k: info[k] for k in _INFO_KEYS}, **client})
    return {"authorization_url": url, "state": state, "binding": binding, "provider": info["provider"], "issuer_host": info["issuer_host"],
            "redirect_uri": redirect_uri}


_INFO_KEYS = ("resource", "issuer", "token_endpoint", "revocation_endpoint", "scope", "provider", "token_auth_methods")


def finish(state, code=None, error=None, binding=None, issuer=None, callback_key=None):
    """Complete the callback. Returns the connector id. The state is single use, but only a request from the browser
    that started sign-in (the binding cookie) can use it up."""
    if not isinstance(state, str) or not state or len(state) > 200:
        raise OAuthError("This sign-in link is missing its check value. Start sign-in again.", "state_missing")
    with _FLOW_LOCK:
        flow = _FLOWS.get(state)
        if not flow or flow["created"] + FLOW_TTL < time.time():
            _FLOWS.pop(state, None)
            raise OAuthError("This sign-in has expired or was already used. Start sign-in again.", "state_unknown")
        if not isinstance(binding, str) or not hmac.compare_digest(_bind_hash(binding), flow["binding"]):
            raise OAuthError("This sign-in was started in another browser or tab. Start sign-in again from MarketMirror.", "state_mismatch")
        _FLOWS.pop(state, None)
    info, client = flow["info"], dict(flow["client"])
    mixed = "The sign-in answer came from a different service than expected. Start sign-in again."
    if not isinstance(callback_key, str) or not hmac.compare_digest(callback_key, issuer_key(info["issuer"])):
        # The answer arrived on another issuer's redirect URI: an authorization server mix-up (RFC 9207 section 4).
        raise OAuthError(mixed, "issuer_mismatch")
    if issuer is not None and issuer != info["issuer"]:
        raise OAuthError(mixed, "issuer_mismatch")
    if issuer is None and info.get("iss_required"):
        raise OAuthError(mixed, "issuer_missing")
    if error:
        plain = {"access_denied": "Sign-in was cancelled or access was denied."}.get(error, "The sign-in service reported a problem. Start sign-in again.")
        raise OAuthError(plain, "authorization_denied")
    if not isinstance(code, str) or not code or len(code) > 4096:
        raise OAuthError("The sign-in service did not return a code. Start sign-in again.", "code_missing")
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": flow["redirect_uri"],
            "code_verifier": flow["verifier"], "resource": info["resource"]}
    tokens = _token_request(info["token_endpoint"], form, {**client, "token_auth_methods": info.get("token_auth_methods")})
    if client.get("client_source") == "manual" and not same_issuer(client.get("client_issuer"), info["issuer"]):
        raise OAuthError("The sign-in answer came from a different service than expected. Start sign-in again.", "issuer_mismatch")
    values = {**tokens, **client, **{k: info[k] for k in _INFO_KEYS}}
    try:
        _svc().store_tokens(flow["connector_id"], flow["url"], values)
    except (LookupError, ValueError):
        revoke(values)          # removed or changed while the user was signing in: do not leave live tokens behind
        raise
    return flow["connector_id"]


def _token_request(endpoint, form, oauth):
    headers = {"Accept": "application/json", **_client_auth(oauth, form)}
    status, _, data = _svc()._fetch("POST", endpoint, form=form, headers=headers)
    if status != 200 or not isinstance(data, dict):
        error = data.get("error") if isinstance(data, dict) and isinstance(data.get("error"), str) else ""
        if error == "invalid_grant":
            raise OAuthError("The sign-in has expired or was revoked. Sign in again.", "invalid_grant")
        if error == "invalid_client":
            raise OAuthError("The sign-in service did not accept the client ID or secret.", "invalid_client")
        raise OAuthError(f"The sign-in service refused the request (HTTP {status}).", "token_error")
    access = data.get("access_token")
    kind = str(data.get("token_type") or "").lower()
    if not isinstance(access, str) or not access or len(access) > 16384 or kind != "bearer":
        raise OAuthError("The sign-in service returned a token MarketMirror cannot use (it needs a Bearer token).", "token_unusable")
    expires = data.get("expires_in")
    out = {"access_token": access, "token_scope": str(data.get("scope") or "")[:2000],
           "expires_at": time.time() + float(expires) if isinstance(expires, (int, float)) and 0 < expires < 10 ** 8 else None}
    if isinstance(data.get("refresh_token"), str) and data["refresh_token"]:
        out["refresh_token"] = data["refresh_token"][:16384]
    account = account_label(data)
    if account:
        out["account"] = account
    return out


def account_label(data):
    """Who signed in, when the token response says (an OpenID id_token or common provider fields). Display only:
    the id_token is not verified, so it is never used to decide anything."""
    def pick(obj, *keys):
        for key in keys:
            value = obj.get(key) if isinstance(obj, dict) else None
            if isinstance(value, str) and value.strip():
                return value.strip()[:120]
        return ""
    token = data.get("id_token")
    if isinstance(token, str) and token.count(".") == 2 and len(token) < 16384:
        try:
            payload = token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            label = pick(claims, "email", "preferred_username", "name")
            if label:
                return label
        except (ValueError, TypeError):
            pass
    label = pick(data, "email", "username", "account_name", "workspace_name")
    if label:
        return label
    for key in ("user", "account", "owner"):
        nested = data.get(key)
        label = pick(nested, "email", "name", "username")
        if not label and isinstance(nested, dict):
            label = pick(nested.get("user") if isinstance(nested.get("user"), dict) else {}, "email", "name")
        if label:
            return label
    return ""


def refresh(oauth):
    """New tokens from the refresh token. Raises OAuthError("invalid_grant") when the sign-in is gone."""
    if not oauth.get("refresh_token"):
        raise OAuthError("The sign-in has expired. Sign in again.", "invalid_grant")
    form = {"grant_type": "refresh_token", "refresh_token": oauth["refresh_token"], "resource": oauth["resource"]}
    tokens = _token_request(oauth["token_endpoint"], form, oauth)
    tokens.setdefault("refresh_token", oauth["refresh_token"])
    if not tokens.get("account") and oauth.get("account"):
        tokens["account"] = oauth["account"]
    return tokens


def needs_refresh(oauth, now=None):
    expires = oauth.get("expires_at")
    return bool(expires) and (now or time.time()) >= float(expires) - REFRESH_MARGIN


def revoke(oauth):
    """RFC 7009 revocation of the refresh and access tokens. Returns True when the server confirmed it."""
    endpoint = oauth.get("revocation_endpoint")
    if not endpoint or not oauth.get("client_id"):
        return False
    ok = True
    for hint in ("refresh_token", "access_token"):
        if not oauth.get(hint):
            continue
        form = {"token": oauth[hint], "token_type_hint": hint}
        headers = _client_auth(oauth, form)
        try:
            status, _, _ = _svc()._fetch("POST", endpoint, form=form, headers=headers)
            ok = ok and status == 200
        except Exception:  # noqa: BLE001 - a failed revocation still deletes the tokens; the message never carries one
            ok = False
    return ok


def check_trust(server_url, issuer):
    """The issuer a person chose to trust for a pasted client ID: a valid https sign-in address, and the documented
    one for a preset server."""
    issuer = _https(issuer, "sign-in service address")
    pinned = pinned_issuer(server_url)
    if pinned and not same_issuer(issuer, pinned):
        raise OAuthError(f"This server's maker documents {issuer_display(pinned)} as its sign-in service.", "issuer_not_pinned", issuer, pinned)
    return issuer


def flow_count():
    with _FLOW_LOCK:
        return len(_FLOWS)
