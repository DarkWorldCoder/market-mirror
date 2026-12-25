"""Owner-configured remote MCP discovery and explicitly enabled read-only tools.

Streamable HTTP (2025-11-25 / 2025-06-18), JSON and SSE responses. Authentication: none, a bearer token, custom
headers, or OAuth sign-in per the MCP authorization spec (`workspace_oauth.py`).
No subprocesses, model sampling or write-tool execution.
"""
import ipaddress
import json
import os
import re
import socket
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import urllib3

from ..config import Config

_LOCK = threading.RLock()
_ID = re.compile(r"^mcp_[a-f0-9]{12}$")
_NAME = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_HEADER_NAME = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,64}$")
_MAX_BYTES = 2 * 1024 * 1024
_MAX_AUTH_BYTES = 256 * 1024
_VERSIONS = ("2025-11-25", "2025-06-18")
_AUTH_TYPES = ("none", "bearer", "oauth")
_FIELDS = {"name", "url", "token", "clear_token", "enabled", "allowed_tools", "protocol_version", "headers", "auth_type",
           "oauth_client_id", "oauth_client_secret", "clear_oauth_client"}
# Hop-by-hop headers (RFC 9110 section 7.6.1), Host, and the headers the MCP transport sets itself.
_REFUSED_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection", "te",
                    "trailer", "trailers", "transfer-encoding", "upgrade", "host", "content-length", "content-type",
                    "accept", "mcp-session-id", "mcp-protocol-version", "cookie", "expect", "forwarded"}
_OAUTH_SECRETS = ("client_secret", "access_token", "refresh_token")
_OAUTH_PUBLIC = ("provider", "issuer", "account", "expires_at", "client_source", "scope")


class ConnectorError(ValueError):
    pass


class ConnectorAuthenticationError(ConnectorError):
    """`code`: None for a plain 401/403; "expired" when the sign-in is gone and needs Reconnect; "rejected" when the
    server refused a token we still hold; "refresh_failed" when the token endpoint could not renew it this time;
    "signed_out" when the sign-in was removed while it was being renewed."""

    def __init__(self, message, status=None, challenge=None, code=None):
        super().__init__(message)
        self.status = status
        self.challenge = challenge or {}
        self.code = code


_EXPIRED = "Sign-in expired. Reconnect to keep using this server."
_REJECTED = "The server did not accept the sign-in. Test again, or reconnect if this keeps happening."
_TOKEN_KEYS = ("access_token", "refresh_token", "expires_at", "account", "token_scope")
_REFRESH_LOCKS = {}
_REFRESH_LOCKS_GUARD = threading.Lock()


def _refresh_lock(connector_id):
    """One token refresh (or sign-out) at a time per connector, so rotated refresh tokens are never spent twice."""
    with _REFRESH_LOCKS_GUARD:
        return _REFRESH_LOCKS.setdefault(connector_id, threading.Lock())


def _has_authorization_header(row):
    return any(name.lower() == "authorization" for name in (row.get("headers") or {}))


def _oauth():
    from . import workspace_oauth
    return workspace_oauth


def _path():
    return Path(Config.UPLOAD_FOLDER) / "workspace_connectors.json"


def _read():
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []


def _write(rows):
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".connectors.", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(rows, handle, ensure_ascii=False)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _secrets(row):
    """Every credential a row holds: the bearer token, custom header values and OAuth tokens and client secret."""
    values = [row.get("token")]
    values += list((row.get("headers") or {}).values())
    values += [(row.get("oauth") or {}).get(key) for key in _OAUTH_SECRETS]
    return [value for value in values if isinstance(value, str) and len(value) >= 4]


def _redact(value, secret):
    secrets_ = [s for s in (secret if isinstance(secret, (list, tuple)) else [secret]) if s]
    if isinstance(value, str):
        for item in sorted(secrets_, key=len, reverse=True):
            value = value.replace(item, "[redacted]")
        return value
    if isinstance(value, dict):
        return {_redact(key, secrets_): _redact(item, secrets_) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item, secrets_) for item in value]
    return value


def _auth_view(row):
    oauth = row.get("oauth") or {}
    view = {"type": row.get("auth_type") or ("bearer" if row.get("token") else "none")}
    if view["type"] == "oauth":
        view.update({key: oauth.get(key) for key in _OAUTH_PUBLIC if oauth.get(key) is not None})
        if oauth.get("issuer"):
            view["issuer_host"] = _oauth().issuer_host(oauth["issuer"])
        view["signed_in"] = bool(oauth.get("access_token"))
        view["client_id_configured"] = bool(oauth.get("client_id")) and oauth.get("client_source") == "manual"
        view["client_secret_configured"] = bool(oauth.get("client_secret")) and oauth.get("client_source") == "manual"
        if oauth.get("client_source") == "manual":
            view["client_id"] = oauth.get("client_id")
    return view


def _public(row):
    """Whitelisted fields for the browser. No token, header value, OAuth token, client secret or verifier."""
    keys = ("id", "name", "url", "enabled", "allowed_tools", "protocol_version", "status", "tools", "tools_truncated", "checked_at", "error")
    out = {key: row.get(key) for key in keys if key in row}
    out["tools"] = out.get("tools") or []
    out["allowed_tools"] = out.get("allowed_tools") or []
    out.update(token_configured=bool(row.get("token")), header_names=sorted((row.get("headers") or {}).keys()), auth=_auth_view(row),
               auth_type=_auth_view(row)["type"])
    return _redact(out, _secrets(row))


def list_connectors():
    with _LOCK:
        return [_public(row) for row in _read()]


def _get(connector_id):
    if not isinstance(connector_id, str) or not _ID.fullmatch(connector_id):
        raise LookupError("Connector not found")
    row = next((row for row in _read() if row["id"] == connector_id), None)
    if not row:
        raise LookupError("Connector not found")
    return row


def get_public(connector_id):
    with _LOCK:
        return _public(_get(connector_id))


def _text(value, field, limit):
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ConnectorError(f"{field} must be a single line of at most {limit} characters")
    return value.strip()


_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


def _is_public(value):
    address = ipaddress.ip_address(value)
    if address.version == 6:
        if getattr(address, "ipv4_mapped", None):
            return _is_public(str(address.ipv4_mapped))
        # NAT64 prefixes translate to IPv4, and Python 3.11-3.12 count them as global (RFC 6052, RFC 8215).
        if any(address in network for network in _NAT64):
            return False
    return (address.is_global and not address.is_multicast and not address.is_reserved
            and not getattr(address, "is_site_local", False)
            and not getattr(address, "sixtofour", None) and not getattr(address, "teredo", None))


def check_public_host(hostname):
    """Refuse local names and literal private addresses before any DNS lookup."""
    host = (hostname or "").lower().strip("[]")
    if not host or host in {"localhost", "metadata.google.internal"} or host.endswith(".localhost"):
        raise ConnectorError("Private and local endpoints are not supported")
    try:
        public = _is_public(host)
    except ValueError:
        return host          # a name; its DNS answers are checked when the request is made
    if not public:
        raise ConnectorError("Private and local endpoints are not supported")
    return host


def _endpoint(value):
    value = _text(value, "url", 2048)
    parsed = urlsplit(value)
    try:
        parsed.port
    except ValueError as exc:
        raise ConnectorError("Invalid endpoint port") from exc
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ConnectorError("Use a public HTTPS MCP endpoint without credentials, query or fragment")
    check_public_host(parsed.hostname)
    return value


def _clean_headers(value, old=None, reuse=False):
    """Custom headers as {name: value}. A blank value keeps the saved value for that name (only when `reuse`)."""
    if isinstance(value, list):
        try:
            value = {item["name"]: item.get("value", "") for item in value}
        except (TypeError, KeyError) as exc:
            raise ConnectorError("headers must be a list of {name, value}") from exc
    if not isinstance(value, dict) or len(value) > 20:
        raise ConnectorError("Use at most 20 custom headers")
    old = {key.lower(): (key, item) for key, item in (old or {}).items()}
    out = {}
    for name, item in value.items():
        if not isinstance(name, str) or not _HEADER_NAME.fullmatch(name.strip()):
            raise ConnectorError("Header names may use letters, digits and - only")
        name = name.strip()
        if name.lower() in _REFUSED_HEADERS or name.lower().startswith(("sec-", "proxy-")):
            raise ConnectorError(f"The {name} header cannot be set here")
        if any(existing.lower() == name.lower() for existing in out):
            raise ConnectorError(f"The {name} header is listed twice")
        item = _text(item if item is not None else "", f"The {name} header value", 4096)
        if not item:
            if reuse and name.lower() in old:
                item = old[name.lower()][1]
            else:
                raise ConnectorError(f"Enter a value for the {name} header")
        out[name] = item
    return out


def save(data, connector_id=None):
    if not isinstance(data, dict) or set(data) - _FIELDS:
        raise ConnectorError("Use name, url, token, headers, auth_type, enabled, allowed_tools or protocol_version")
    dropped = None
    with _LOCK:
        rows = _read()
        old = _get(connector_id) if connector_id else None
        if not old and len(rows) >= 30:
            raise ConnectorError("Use at most 30 remote connectors")
        row = json.loads(json.dumps(old)) if old else {"id": "mcp_" + uuid.uuid4().hex[:12], "name": "", "url": "", "token": "", "enabled": False,
                                                      "allowed_tools": [], "protocol_version": _VERSIONS[0], "status": "not_tested", "tools": [],
                                                      "checked_at": None, "error": None, "headers": {}, "auth_type": "none", "oauth": {}}
        row.setdefault("headers", {})
        row.setdefault("oauth", {})
        new_token = False
        new_headers = False
        client_changed = False
        if "url" in data:
            row["url"] = _endpoint(data["url"])
        moved = bool(old) and row["url"] != old["url"]
        for key, value in data.items():
            if key == "name":
                row[key] = _text(value, key, 100)
            elif key == "token":
                value = _text(value, key, 8192)
                if value:
                    row[key] = value
                    new_token = True
            elif key == "clear_token":
                if type(value) is not bool:
                    raise ConnectorError("clear_token must be true or false")
                if value:
                    row["token"] = ""
                    new_token = True
            elif key == "headers":
                row["headers"] = _clean_headers(value, row.get("headers"), reuse=not moved)
                new_headers = True
            elif key == "auth_type":
                if value not in _AUTH_TYPES:
                    raise ConnectorError("auth_type must be none, bearer or oauth")
                row[key] = value
            elif key == "oauth_client_id":
                value = _text(value, "Client ID", 512)
                if value:
                    if row["oauth"].get("client_id") != value or row["oauth"].get("client_source") != "manual":
                        # A different client: drop the old one's secret and settings (its tokens go below). The
                        # trusted sign-in service stays; only trust_issuer (an explicit, confirmed action) changes it.
                        client_changed = client_changed or bool(row["oauth"].get("client_id"))
                        pin = row["oauth"].get("client_issuer") if row["oauth"].get("client_source") == "manual" else None
                        row["oauth"] = {k: v for k, v in row["oauth"].items() if not k.startswith("client_")}
                        if pin:
                            row["oauth"]["client_issuer"] = pin
                    row["oauth"].update(client_id=value, client_source="manual")
            elif key == "oauth_client_secret":
                value = _text(value, "Client secret", 2048)
                if value:
                    row["oauth"]["client_secret"] = value
            elif key == "clear_oauth_client":
                if type(value) is not bool:
                    raise ConnectorError("clear_oauth_client must be true or false")
                if value:
                    client_changed = client_changed or bool(row["oauth"].get("client_id"))
                    row["oauth"] = {k: v for k, v in row["oauth"].items() if not k.startswith("client_")}
            elif key == "enabled":
                if type(value) is not bool:
                    raise ConnectorError("enabled must be true or false")
                row[key] = value
            elif key == "protocol_version":
                if value not in _VERSIONS:
                    raise ConnectorError("Select a supported Streamable HTTP protocol version")
                row[key] = value
            elif key == "allowed_tools":
                if not isinstance(value, list) or len(value) > 100 or any(not isinstance(v, str) or not _NAME.fullmatch(v) for v in value):
                    raise ConnectorError("allowed_tools must contain at most 100 tool names")
                row[key] = list(dict.fromkeys(value))
        if "auth_type" not in data and row.get("auth_type") != "oauth":
            row["auth_type"] = "bearer" if row.get("token") else "none"
        if "oauth_client_secret" in data and data["oauth_client_secret"] and row["oauth"].get("client_source") != "manual":
            raise ConnectorError("Enter the client ID together with the client secret")
        if not row["name"] or not row["url"]:
            raise ConnectorError("Give the connector a name and HTTPS MCP endpoint")
        if moved and old.get("token") and not new_token:
            # Same rule as test_draft: a new address needs a new token (or clear_token), never the saved one.
            raise ConnectorError("Enter the token again, or remove it, to save a different address. The saved token is only sent to the saved address.")
        if moved and old.get("headers") and not new_headers:
            raise ConnectorError("Enter the header values again, or remove them, to save a different address. Saved headers are only sent to the saved address.")
        if row["token"] and any(name.lower() == "authorization" for name in row["headers"]):
            raise ConnectorError("Use either the access token or an Authorization header, not both")
        if row.get("auth_type") == "oauth" and any(name.lower() == "authorization" for name in row["headers"]):
            raise ConnectorError("An Authorization header cannot be combined with sign-in")
        old_oauth = dict((old or {}).get("oauth") or {})
        switched = bool(old) and old.get("auth_type") == "oauth" and row.get("auth_type") != "oauth"
        if moved or switched or client_changed:
            # Signed-in tokens belong to the old address (their audience) and to the client they were issued to;
            # never send them anywhere else. They are revoked below, with the old record's client and endpoints.
            if old_oauth.get("access_token") or old_oauth.get("refresh_token"):
                dropped = old_oauth
            if moved or switched:
                kept = {k: v for k, v in row["oauth"].items() if k.startswith("client_") and row["oauth"].get("client_source") == "manual"}
            else:
                kept = {k: v for k, v in row["oauth"].items() if k not in _TOKEN_KEYS}
            row["oauth"] = {**kept, "token_gen": max(int(old_oauth.get("token_gen") or 0), int(row["oauth"].get("token_gen") or 0)) + 1}
        if old and (any(row.get(key) != old.get(key) for key in ("url", "token", "protocol_version", "headers", "auth_type"))
                    or row["oauth"].get("access_token") != (old.get("oauth") or {}).get("access_token")):
            row.update(status="not_tested", tools=[], checked_at=None, error=None, allowed_tools=[])
        if row.get("auth_type") == "oauth" and not row["oauth"].get("access_token") and row["status"] == "not_tested":
            row["status"] = "auth_required"
        if old:
            rows = [row if item["id"] == row["id"] else item for item in rows]
        else:
            rows.append(row)
        _write(rows)
        public = _public(row)
    if dropped:
        _revoke_quietly({"oauth": dropped})
    return public


def remove(connector_id):
    # Delete under the refresh lock (no refresh can be in flight), revoke after releasing it so a slow provider
    # never blocks this connector's other requests.
    with _refresh_lock(connector_id):
        with _LOCK:
            row = dict(_get(connector_id))
            _write([item for item in _read() if item["id"] != connector_id])
    revoked = _revoke_quietly(row)
    return {"id": connector_id, "deleted": True, "revoked": revoked}


def _revoke_quietly(row):
    oauth = row.get("oauth") or {}
    if not (oauth.get("access_token") or oauth.get("refresh_token")):
        return False
    try:
        return _oauth().revoke(oauth)
    except Exception:  # noqa: BLE001 - deleting the stored tokens never depends on the provider answering
        return False


def sign_out(connector_id):
    """Delete this connector's OAuth tokens, then revoke them where possible. The connector and its client ID stay.
    Clears them under the connector's refresh lock and bumps the token generation, so a refresh cannot write fresh
    tokens back afterwards; revocation runs after the lock is released."""
    with _refresh_lock(connector_id):
        with _LOCK:
            current = _get(connector_id)
            old = dict(current.get("oauth") or {})
            oauth = {k: v for k, v in old.items() if k not in _TOKEN_KEYS}
            oauth["token_gen"] = int(old.get("token_gen") or 0) + 1
            current["oauth"] = oauth
            current.update(status="auth_required" if current.get("auth_type") == "oauth" else "not_tested", tools=[], allowed_tools=[], error=None)
            _write([current if item["id"] == connector_id else item for item in _read()])
            public = _public(current)
    # The generation moved on under the lock, so a later refresh finds no tokens; revoking can now take its time.
    revoked = _revoke_quietly({"oauth": old})
    return {**public, "revoked": revoked}


def trust_issuer(connector_id, issuer):
    """Pin a pasted client ID to the sign-in service a person confirmed in the dialog (the host is shown to them).
    The only way to change the pin; a preset server only accepts its documented issuer."""
    dropped = None
    with _LOCK:
        current = _get(connector_id)
        oauth = dict(current.get("oauth") or {})
        if oauth.get("client_source") != "manual" or not oauth.get("client_id"):
            raise ConnectorError("Only a pasted client ID is pinned to a sign-in service")
        issuer = _oauth().check_trust(current["url"], issuer)
        if oauth.get("issuer") and not _oauth().same_issuer(oauth["issuer"], issuer) and (oauth.get("access_token") or oauth.get("refresh_token")):
            dropped = dict(oauth)
            for key in _TOKEN_KEYS:
                oauth.pop(key, None)
            oauth["token_gen"] = int(oauth.get("token_gen") or 0) + 1
        oauth["client_issuer"] = issuer
        current["oauth"] = oauth
        _write([current if item["id"] == connector_id else item for item in _read()])
        public = _public(current)
    if dropped:
        _revoke_quietly({"oauth": dropped})
    return public


# ---------------------------------------------------------------- transport

def _resolve_host(parsed):
    check_public_host(parsed.hostname)
    try:
        addresses = list(dict.fromkeys(info[4][0] for info in socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)))
    except OSError as exc:
        raise ConnectorError("The hostname could not be resolved") from exc
    if not addresses or any(not _is_public(address) for address in addresses):
        raise ConnectorError("The MCP hostname must resolve only to public addresses")
    return addresses[0]


def _resolve(url):
    parsed = urlsplit(_endpoint(url))
    return parsed, _resolve_host(parsed)


def _resolve_any(url):
    """An authorization server URL: https, public, no credentials or fragment (a query is allowed)."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise ConnectorError("Sign-in addresses must use https")
    return parsed, _resolve_host(parsed)


def _open(method, url, body, headers, mcp=True):
    """Send one request to a checked, pinned public address with TLS verified against the hostname. No redirects."""
    parsed, address = _resolve(url) if mcp else _resolve_any(url)
    host = parsed.hostname
    pool = urllib3.HTTPSConnectionPool(address, port=parsed.port or 443, server_hostname=host, assert_hostname=host,
                                       cert_reqs="CERT_REQUIRED", timeout=urllib3.Timeout(connect=5, read=10), retries=False)
    target = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    try:
        response = pool.urlopen(method, target, body=body, headers={**headers, "Host": parsed.netloc}, redirect=False, preload_content=False)
    except Exception:
        pool.close()
        raise
    return response, pool


def _read_limited(response, limit, deadline):
    raw = bytearray()
    while len(raw) <= limit:
        if time.monotonic() >= deadline:
            raise ConnectorError("The response exceeded its time limit")
        chunk = response.read1(4096, decode_content=True)
        if not chunk:
            break
        raw.extend(chunk)
    if len(raw) > limit:
        raise ConnectorError("The response is too large")
    return bytes(raw)


def _fetch(method, url, form=None, json_body=None, headers=None):
    """One OAuth request (metadata, registration, token, revocation). Returns (status, headers, JSON or None).
    Never follows redirects; never reflects the body or a credential in an error."""
    headers = dict(headers or {})
    body = None
    if form is not None:
        body = urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif json_body is not None:
        body = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json"
    headers.setdefault("User-Agent", "MarketMirror")
    response = pool = None
    try:
        response, pool = _open(method, url, body, headers, mcp=False)
        raw = _read_limited(response, _MAX_AUTH_BYTES, time.monotonic() + 15) if 200 <= response.status < 300 or response.status in (400, 401) else b""
        try:
            data = json.loads(raw) if raw else None
        except ValueError:
            data = None
        return response.status, dict(response.headers), data
    except ConnectorError as exc:
        raise _oauth().OAuthError(f"The sign-in service could not be reached safely: {exc}") from exc
    except Exception as exc:
        raise _oauth().OAuthError("The sign-in service could not be reached. Check your connection and try again.") from exc
    finally:
        if response is not None and hasattr(response, "close"):
            response.close()
        if pool is not None:
            pool.close()


def _http(url, payload, headers):
    """Pin a checked address while retaining TLS SNI/hostname verification. Never follow redirects."""
    response = pool = None
    try:
        deadline = time.monotonic() + 20
        response, pool = _open("POST", url, json.dumps(payload).encode(), headers)
        if response.status in (401, 403):
            header = next((value for key, value in dict(response.headers).items() if key.lower() == "www-authenticate"), "")
            challenge = _oauth().parse_challenge(header)
            message = ("Sign-in needed, or the saved credentials were not accepted." if response.status == 401
                       else "The server refused access. Check the account's permissions.")
            raise ConnectorAuthenticationError(message, status=response.status, challenge=challenge)
        if response.status not in (200, 202):
            raise ConnectorError(f"MCP endpoint returned HTTP {response.status}. Check its URL and credentials.")
        raw = bytearray()
        result = None
        while len(raw) <= _MAX_BYTES:
            if time.monotonic() >= deadline:
                raise ConnectorError("MCP response exceeded its time limit")
            chunk = response.read1(4096, decode_content=True)
            if not chunk:
                break
            raw.extend(chunk)
            if "text/event-stream" in response.headers.get("Content-Type", ""):
                # Stop on the response for this request instead of waiting on a persistent SSE stream.
                for event in bytes(raw).decode("utf-8", errors="replace").replace("\r\n", "\n").split("\n\n")[:-1]:
                    parts = [line[5:].lstrip() for line in event.splitlines() if line.startswith("data:")]
                    if parts:
                        try:
                            candidate = json.loads("\n".join(parts))
                            if isinstance(candidate, dict) and candidate.get("id") == payload.get("id") and ("result" in candidate or "error" in candidate):
                                result = candidate
                        except ValueError:
                            continue
                if result is not None:
                    break
        if len(raw) > _MAX_BYTES:
            raise ConnectorError("MCP response exceeds the 2 MB limit")
        if response.status == 202 and "id" not in payload:
            return {}, dict(response.headers)
        if result is None:
            try:
                result = json.loads(raw)
            except ValueError as exc:
                raise ConnectorError("MCP endpoint did not return a valid JSON-RPC response") from exc
        return result, dict(response.headers)
    except ConnectorError:
        raise
    except Exception as exc:
        # Never reflect a response body, Authorization header or transport exception containing secrets.
        raise ConnectorError("MCP connection failed. Check the endpoint, TLS certificate and server availability.") from exc
    finally:
        if response is not None and hasattr(response, "close"):
            response.close()
        if pool is not None:
            pool.close()


# ---------------------------------------------------------------- OAuth token storage (called by workspace_oauth)

_OAUTH_META = ("resource", "issuer", "token_endpoint", "revocation_endpoint", "scope", "provider", "token_auth_methods",
               "client_id", "client_secret", "client_auth", "client_source", "client_issuer", "client_redirect_uri")


def update_oauth(connector_id, url, values):
    """Save discovered endpoints and the client for a connector, unless its address changed meanwhile. The auth type
    is not changed here: a working token connector stays one until sign-in really finishes (store_tokens)."""
    dropped = None
    with _LOCK:
        current = _get(connector_id)
        if current["url"] != url:
            raise ConnectorError("Connector changed during sign-in. Start again.")
        oauth = dict(current.get("oauth") or {})
        if oauth.get("issuer") and values.get("issuer") and oauth["issuer"] != values["issuer"]:
            # A different sign-in service: tokens from the old one are never sent again, and are revoked below.
            if oauth.get("access_token") or oauth.get("refresh_token"):
                dropped = dict(oauth)
            for key in _TOKEN_KEYS:
                oauth.pop(key, None)
            oauth["token_gen"] = int(oauth.get("token_gen") or 0) + 1
        oauth.update({key: values[key] for key in _OAUTH_META if key in values and values[key] is not None})
        current["oauth"] = oauth
        _write([current if item["id"] == connector_id else item for item in _read()])
    if dropped:
        _revoke_quietly({"oauth": dropped})


def store_tokens(connector_id, url, values, expect_gen=None):
    """Write tokens and make the connector an OAuth one. With `expect_gen` (a refresh), write only when no sign-out,
    expiry or other refresh changed the tokens since the refresh read them; returns the stored OAuth record, or
    None when that check fails (the caller then revokes the new tokens)."""
    with _LOCK:
        current = _get(connector_id)
        if current["url"] != url:
            raise ConnectorError("Connector changed during sign-in. Start again.")
        if _has_authorization_header(current):
            raise ConnectorError("Remove the Authorization header to sign in. It cannot be combined with sign-in.")
        oauth = dict(current.get("oauth") or {})
        if expect_gen is not None and int(oauth.get("token_gen") or 0) != int(expect_gen):
            return None
        oauth.update({key: values[key] for key in _OAUTH_META if key in values and values[key] is not None})
        for key in _TOKEN_KEYS:
            if key in values:
                oauth[key] = values[key]
            elif key != "refresh_token":
                oauth.pop(key, None)
        oauth["token_gen"] = int(oauth.get("token_gen") or 0) + 1
        current.update(oauth=oauth, auth_type="oauth", status="not_tested", error=None)
        _write([current if item["id"] == connector_id else item for item in _read()])
        return dict(oauth)


def _expire(connector_id, url, message, failed_refresh):
    """The token endpoint said invalid_grant for `failed_refresh`: delete the tokens, but only if that is still the
    stored refresh token (another request may already have renewed it)."""
    with _LOCK:
        try:
            current = _get(connector_id)
        except LookupError:
            return
        old = current.get("oauth") or {}
        if current["url"] != url or not failed_refresh or old.get("refresh_token") != failed_refresh:
            return
        oauth = {k: v for k, v in old.items() if k not in _TOKEN_KEYS}
        oauth["token_gen"] = int(old.get("token_gen") or 0) + 1
        current.update(oauth=oauth, status="expired", error=message, checked_at=time.time())
        _write([current if item["id"] == connector_id else item for item in _read()])


def _mark(connector_id, url, status, message):
    """Record a sign-in problem without touching the stored tokens."""
    with _LOCK:
        try:
            current = _get(connector_id)
        except LookupError:
            return
        if current["url"] != url:
            return
        current.update(status=status, error=message, checked_at=time.time())
        _write([current if item["id"] == connector_id else item for item in _read()])


# ---------------------------------------------------------------- MCP client

class _Client:
    def __init__(self, row, connector_id=None):
        self.row = row
        self.connector_id = connector_id
        self.counter = 0
        self.refreshed = False
        self.headers = {}
        self._fresh()
        self.headers.update({"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
        result = self.rpc("initialize", {"protocolVersion": row["protocol_version"], "capabilities": {},
                                          "clientInfo": {"name": "MarketMirror", "version": "0.4.0"}})
        version = result.get("protocolVersion")
        if version not in _VERSIONS:
            raise ConnectorError("This server negotiated an unsupported MCP version")
        self.headers["MCP-Protocol-Version"] = version
        self.rpc("notifications/initialized", notification=True)

    def _auth_headers(self):
        headers = dict(self.row.get("headers") or {})
        oauth = self.row.get("oauth") or {}
        if self.row.get("auth_type") == "oauth":
            if oauth.get("access_token"):
                headers["Authorization"] = "Bearer " + oauth["access_token"]
        elif self.row.get("token"):
            headers["Authorization"] = "Bearer " + self.row["token"]
        return headers

    def _fresh(self, force=False):
        oauth = self.row.get("oauth") or {}
        if self.row.get("auth_type") == "oauth" and oauth.get("access_token") and (force or _oauth().needs_refresh(oauth)):
            self._refresh()
        for key in [k for k in self.headers if k.lower() == "authorization" or k in (self.row.get("headers") or {})]:
            self.headers.pop(key, None)
        self.headers.update(self._auth_headers())

    def _renew(self, oauth):
        try:
            return _oauth().refresh(oauth)
        except _oauth().OAuthError as exc:
            if exc.code in ("invalid_grant", "client_missing"):
                if self.connector_id:
                    _expire(self.connector_id, self.row["url"], _EXPIRED, oauth.get("refresh_token"))
                raise ConnectorAuthenticationError(_EXPIRED, status=401, code="expired") from exc
            raise ConnectorAuthenticationError("The sign-in could not be renewed just now. Try again.", status=401, code="refresh_failed") from exc

    def _refresh(self):
        self.refreshed = True
        mine = self.row.get("oauth") or {}
        if not self.connector_id:
            self.row = {**self.row, "oauth": {**mine, **self._renew(mine)}}
            return
        with _refresh_lock(self.connector_id):
            # Re-read under the lock: another request may have renewed (or signed out) while this one waited.
            with _LOCK:
                try:
                    stored = dict(_get(self.connector_id).get("oauth") or {})
                except LookupError as exc:
                    raise ConnectorAuthenticationError("This server was removed.", status=401, code="signed_out") from exc
            if not stored.get("access_token"):
                raise ConnectorAuthenticationError("Signed out. Sign in again to use this server.", status=401, code="signed_out")
            if stored.get("access_token") != mine.get("access_token") and not _oauth().needs_refresh(stored):
                self.row = {**self.row, "oauth": stored}
                return
            if not stored.get("refresh_token"):
                raise ConnectorAuthenticationError(_EXPIRED, status=401, code="expired")
            tokens = self._renew(stored)
            fresh = {**stored, **tokens}
            try:
                saved = store_tokens(self.connector_id, self.row["url"], fresh, expect_gen=int(stored.get("token_gen") or 0))
            except (LookupError, ConnectorError):
                saved = None
            if saved is not None:
                self.row = {**self.row, "oauth": saved}
                return
        # Signed out, removed or changed while renewing: never keep or use these tokens. Revoked outside the lock.
        _revoke_quietly({"oauth": fresh})
        raise ConnectorAuthenticationError("Signed out while the sign-in was being renewed.", status=401, code="signed_out")

    def rpc(self, method, params=None, notification=False):
        self.counter += 1
        payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notification:
            payload["id"] = self.counter
        try:
            result, headers = _http(self.row["url"], payload, self.headers)
        except ConnectorAuthenticationError as exc:
            oauth = self.row.get("oauth") or {}
            if exc.status != 401 or self.row.get("auth_type") != "oauth" or not oauth.get("access_token"):
                raise
            if not oauth.get("refresh_token"):
                # Refused, and nothing to renew it with: Reconnect is needed. The stored tokens stay as they are.
                if self.connector_id:
                    _mark(self.connector_id, self.row["url"], "expired", _EXPIRED)
                raise ConnectorAuthenticationError(_EXPIRED, status=401, challenge=exc.challenge, code="expired") from exc
            if self.refreshed:
                if self.connector_id:
                    _mark(self.connector_id, self.row["url"], "auth_required", _REJECTED)
                raise ConnectorAuthenticationError(_REJECTED, status=401, challenge=exc.challenge, code="rejected") from exc
            # A 401 with a token we hold: renew once and retry (the server may have expired it early).
            self._fresh(force=True)
            try:
                result, headers = _http(self.row["url"], payload, self.headers)
            except ConnectorAuthenticationError as again:
                if again.status != 401:
                    raise
                # Refused again right after renewing: keep the refresh token; only invalid_grant deletes it.
                if self.connector_id:
                    _mark(self.connector_id, self.row["url"], "auth_required", _REJECTED)
                raise ConnectorAuthenticationError(_REJECTED, status=401, challenge=again.challenge, code="rejected") from again
        session = next((value for key, value in headers.items() if key.lower() == "mcp-session-id"), None)
        if session:
            if len(session) > 1024 or any(ord(c) < 33 or ord(c) > 126 for c in session):
                raise ConnectorError("Invalid MCP session identifier")
            self.headers["Mcp-Session-Id"] = session
        if notification:
            return {}
        if not isinstance(result, dict) or result.get("id") != payload["id"] or "error" in result or not isinstance(result.get("result"), dict):
            raise ConnectorError("MCP request failed. Check server permissions and protocol support.")
        return result["result"]

    def tools(self):
        tools = []
        seen = set()
        cursor = None
        for _ in range(3):
            page = self.rpc("tools/list", {"cursor": cursor} if cursor else {})
            if not isinstance(page.get("tools"), list):
                raise ConnectorError("MCP server returned an invalid tools list")
            for item in page["tools"]:
                if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not _NAME.fullmatch(item["name"]):
                    continue
                if item["name"] in seen:
                    continue
                seen.add(item["name"])
                annotations = item.get("annotations") if isinstance(item.get("annotations"), dict) else {}
                tools.append({"name": item["name"], "description": str(item.get("description") or "")[:1000],
                              "inputSchema": item.get("inputSchema") if isinstance(item.get("inputSchema"), dict) else {"type": "object"},
                              "read_only": annotations.get("readOnlyHint") is True,
                              # Hints the server declares, shown as plain labels; absent means "not declared".
                              "destructive": annotations.get("destructiveHint") is True,
                              "open_world": annotations.get("openWorldHint") is True})
                if len(tools) >= 100:
                    return tools, True
            cursor = page.get("nextCursor")
            if not cursor:
                return tools, False
        return tools, True


def probe(row):
    """Initialize only (used by sign-in to read the 401 challenge)."""
    return _Client(row)


def detect_auth(row, exc, redirect_uri=None):
    """What a 401 asks for: OAuth sign-in when the server publishes protected resource metadata, otherwise a token."""
    if not isinstance(exc, ConnectorAuthenticationError) or exc.status != 401:
        return None
    oauth = _oauth()
    try:
        info = oauth.discover(row["url"], exc.challenge)
    except oauth.OAuthError as error:
        if error.code == "no_oauth":
            return {"type": "bearer"}
        return {"type": "oauth", "error": str(error), "usable": False}
    manual = (row.get("oauth") or {}).get("client_source") == "manual"
    return {"type": "oauth", "usable": True, "provider": info["provider"], "issuer": info["issuer"], "issuer_host": info["issuer_host"],
            "registration": "dynamic" if info.get("registration_endpoint") else "manual",
            "client_id_configured": manual, "scope": info.get("scope") or "",
            "redirect_uri": oauth.redirect_for(redirect_uri, info["issuer"]) if redirect_uri else None}


def _status_for(exc):
    if isinstance(exc, ConnectorAuthenticationError):
        return "expired" if exc.code == "expired" else "auth_required"
    return "error"


def discover(connector_id, redirect_uri=None):
    with _LOCK:
        row = dict(_get(connector_id))
    auth = None
    used = None
    try:
        client = _Client(row, connector_id)
        tools, truncated = client.tools()
        used = (client.row.get("oauth") or {}).get("access_token") if client.row.get("auth_type") == "oauth" else None
        changes = {"status": "connected", "tools": tools, "tools_truncated": truncated, "error": None, "checked_at": time.time()}
    except ConnectorError as exc:
        changes = {"status": _status_for(exc), "tools": [], "error": str(exc), "checked_at": time.time()}
        if row.get("auth_type") != "oauth" or not (row.get("oauth") or {}).get("access_token"):
            auth = detect_auth(row, exc, redirect_uri)
        if auth and auth.get("type") == "oauth" and auth.get("usable"):
            changes["error"] = f"Sign in with {auth['provider']} to use this server."
    with _LOCK:
        current = _get(connector_id)
        if any(row.get(key) != current.get(key) for key in ("url", "token", "protocol_version", "headers")):
            raise ConnectorError("Connector changed during discovery. Check it again.")
        if auth and auth.get("type") == "oauth" and auth.get("usable"):
            current.setdefault("oauth", {})["provider"] = auth["provider"]
        if used and not (current.get("oauth") or {}).get("access_token"):
            # Signed out (or the sign-in was dropped) while this check ran: do not report it connected.
            changes = {"status": "auth_required", "tools": [], "error": None, "checked_at": time.time()}
        current.update(changes)
        rows = [current if item["id"] == connector_id else item for item in _read()]
        _write(rows)
        result = _public(current)
    if auth:
        result["auth"] = {**result["auth"], "detected": auth}
    return result


def test_draft(data, connector_id=None, redirect_uri=None):
    """Connect to a server that is not saved yet (or a saved one with edits) and list its tools. Saves nothing.

    Blank secrets reuse the saved ones only for the saved address, so a saved credential is never sent to a new host.
    On a 401 the reply says how the server wants you to sign in (`auth.type`: oauth, bearer).
    """
    if not isinstance(data, dict) or set(data) - {"url", "token", "protocol_version", "headers"}:
        raise ConnectorError("Use url, token, headers or protocol_version")
    row = {"url": _endpoint(data.get("url", "")), "token": "", "protocol_version": data.get("protocol_version", _VERSIONS[0]), "headers": {}, "auth_type": "none", "oauth": {}}
    if row["protocol_version"] not in _VERSIONS:
        raise ConnectorError("Select a supported Streamable HTTP protocol version")
    token = _text(data.get("token", ""), "token", 8192)
    saved = None
    if connector_id:
        with _LOCK:
            saved = dict(_get(connector_id))
    same = bool(saved) and saved["url"] == row["url"]
    if "headers" in data:
        row["headers"] = _clean_headers(data["headers"], (saved or {}).get("headers"), reuse=same)
    elif saved and saved.get("headers"):
        if not same:
            raise ConnectorError("Enter the header values again to check a different address. Saved headers are only sent to the saved address.")
        row["headers"] = dict(saved["headers"])
    if token:
        row["token"] = token
        row["auth_type"] = "bearer"
    elif saved and saved.get("token"):
        if not same:
            raise ConnectorError("Enter the token again to check a different address. The saved token is only sent to the saved address.")
        row["token"] = saved["token"]
        row["auth_type"] = "bearer"
    elif saved and same and saved.get("auth_type") == "oauth":
        row["auth_type"] = "oauth"
        row["oauth"] = dict(saved.get("oauth") or {})
    try:
        client = _Client(row, connector_id if row["auth_type"] == "oauth" else None)
        tools, truncated = client.tools()
    except ConnectorError as exc:
        secrets_ = _secrets(row)
        auth = None
        if row["auth_type"] != "oauth" or not row["oauth"].get("access_token"):
            if saved and same:
                row["oauth"] = dict(saved.get("oauth") or {})
            auth = detect_auth(row, exc, redirect_uri)
        result = {"status": _status_for(exc), "error": _redact(str(exc), secrets_), "tools": [], "tools_truncated": False, "checked_at": time.time()}
        if auth:
            result["auth"] = auth
            if auth.get("type") == "oauth" and auth.get("usable") and not token:
                result["error"] = f"Sign in with {auth['provider']} to use this server."
            elif auth.get("type") == "bearer" and not token and not row["headers"]:
                result["error"] = "This server needs an access token."
        return result
    auth_type = row["auth_type"] if row["auth_type"] != "none" or not row["headers"] else "none"
    out = {"status": "connected", "error": None, "checked_at": time.time(), "tools_truncated": truncated, "auth": {"type": auth_type},
           "tools": _redact([{key: tool[key] for key in ("name", "description", "read_only", "destructive", "open_world")} for tool in tools], _secrets(row))}
    if auth_type == "oauth":
        out["auth"].update({key: row["oauth"].get(key) for key in ("provider", "account") if row["oauth"].get(key)})
        out["auth"]["signed_in"] = True
    return out


def call_tool(connector_id, name, arguments):
    with _LOCK:
        row = dict(_get(connector_id))
    if not row.get("enabled") or name not in row.get("allowed_tools", []):
        raise ConnectorError("Enable this connector and explicitly allow the tool before using it in chat")
    if not isinstance(arguments, dict) or len(json.dumps(arguments)) > 16000:
        raise ConnectorError("Tool arguments must be an object of at most 16000 characters")
    client = _Client(row, connector_id)
    tools, _ = client.tools()
    tool = next((tool for tool in tools if tool["name"] == name and tool["read_only"]), None)
    if tool is None:
        raise ConnectorError("Only discovered tools declaring readOnlyHint=true can run in chat")
    result = client.rpc("tools/call", {"name": name, "arguments": arguments})
    if result.get("isError"):
        raise ConnectorError("The MCP tool reported an error. Check its arguments and account permissions.")
    secrets_ = _secrets(client.row) + _secrets(row)
    text = json.dumps(_redact(result, secrets_), ensure_ascii=False)
    return {"connector_id": connector_id, "connector": _redact(row["name"], secrets_), "tool": name,
            "result": text[:20000], "truncated": len(text) > 20000}
