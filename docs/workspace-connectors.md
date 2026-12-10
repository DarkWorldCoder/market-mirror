# Remote MCP connections

The chat workspace can save remote Streamable HTTP MCP endpoints and discover their actual tool catalogs. Open **Connections → MCP servers**, choose a quick start or enter your own public HTTPS endpoint, then press **Test connection**. The test tells the dialog what the server needs: **Sign in with <provider>** for servers that use OAuth, a token field for servers that want a bearer token, or nothing. Saving alone makes no remote request and does not mark an account connected.

## Quick starts

Each quick start fills in the address and the expected sign-in. The URL and the sign-in method come from the vendor's own documentation (also cited next to `MCP_PRESETS` in `frontend/src/workspace/connections.js`).

| Server | Address | Sign-in | Vendor doc |
|---|---|---|---|
| Meta Ads | `https://mcp.facebook.com/ads` | Facebook sign-in with your Meta app ID as the client ID, or a user / system-user access token (`ads_mcp_management` plus `ads_read` or `ads_management`) | [Meta](https://developers.facebook.com/documentation/ads-commerce/ads-ai-connectors/ads-mcp-server/ads-mcp-server-get-started) |
| Google Analytics | none hosted | Google publishes a server you run yourself (`pipx run analytics-mcp`); put it behind your own https address | [Google](https://developers.google.com/analytics/devguides/MCP) |
| HubSpot | `https://mcp.hubspot.com` | OAuth with PKCE through an app you create in HubSpot (client ID and secret) | [HubSpot](https://developers.hubspot.com/docs/apps/developer-platform/build-apps/create-a-custom-mcp-connector) |
| Klaviyo | `https://mcp.klaviyo.com/mcp` | OAuth with dynamic client registration; Owner, Admin or Manager role | [Klaviyo](https://developers.klaviyo.com/en/docs/connect_to_the_klaviyo_mcp_server) |
| PostHog | `https://mcp.posthog.com/mcp` | OAuth, or a personal API key made with the MCP Server preset | [PostHog](https://posthog.com/docs/model-context-protocol/faq) |
| Stripe | `https://mcp.stripe.com` | OAuth, or an agent API key | [Stripe](https://docs.stripe.com/mcp) |
| Notion | `https://mcp.notion.com/mcp` | OAuth | [Notion](https://developers.notion.com/guides/mcp/get-started-with-mcp) |
| Linear | `https://mcp.linear.app/mcp` | OAuth 2.1 with dynamic client registration, or an API key | [Linear](https://linear.app/docs/mcp) |

Provider account eligibility, permissions, billing and rate limits still apply. CSV/JSON/PDF/text exports remain available through the chat attachment flow.

## Signing in (OAuth)

MarketMirror follows the [MCP authorization spec](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization) (2025-06-18 and 2025-11-25):

1. An MCP request without credentials gets `401`. The client reads `resource_metadata` (and `scope`) from `WWW-Authenticate`; without it, it tries `/.well-known/oauth-protected-resource/<path>` and then `/.well-known/oauth-protected-resource` (RFC 9728). The metadata's `resource` must be the server's address or a same-origin parent of it.
2. It fetches the authorization server's metadata from `/.well-known/oauth-authorization-server`, then OpenID discovery, in the order the spec gives for issuers with and without a path (RFC 8414). The `issuer` must match, and the server must list `S256` in `code_challenge_methods_supported`, or sign-in stops. The button's name comes from that verified issuer: a fixed name for known services (Facebook, Google, HubSpot, Klaviyo, PostHog, Stripe, Notion, Linear), otherwise the issuer's registrable domain from a bundled copy of the [Public Suffix List](https://publicsuffix.org/) (`backend/app/services/public_suffix_list.dat`, refreshed by hand with `backend/scripts/update_public_suffix_list.py`, never fetched at runtime), so `login.evil.co.uk` shows as `evil.co.uk`. The dialog shows the issuer's host next to it. Hosts are shown in their ASCII form: a non-ASCII look-alike such as `gооgle.com` written with Cyrillic letters shows as `xn--ggle-55da.com`. The MCP server's own words (such as `resource_name`) are never used, so a server cannot label a look-alike page "Google".
3. If the server offers `registration_endpoint`, MarketMirror registers itself as a public client for the loopback redirect (RFC 7591). Otherwise the dialog asks for a **Client ID** (and secret, if the app has one) and, after **Test connection**, shows the **Redirect address** to add to your app. A pasted client ID (and secret) is pinned to one sign-in service before anything is sent. For the quick-start servers the pin is the issuer the server's own metadata names (Meta `https://www.facebook.com/ads`, HubSpot `https://mcp.hubspot.com`, Klaviyo `https://mcp.klaviyo.com`, PostHog `https://oauth.posthog.com`, Stripe `https://access.stripe.com/mcp`, Notion `https://mcp.notion.com`, Linear `https://mcp.linear.app`), and a quick-start server that names any other issuer is refused for every kind of client. For other servers, the first **Sign in** shows the whole sign-in service address (host and path, since one host can serve many tenants, as in `login.microsoftonline.com/<tenant>/v2.0`) and asks **Trust this sign-in service**, with a confirm step, before the client ID goes anywhere. If the server later names a different service, sign-in stops and asks again, naming the new and the old address, and says so when only the path changed on the same host. Saving the client ID or a new secret never changes the pin; only that confirmed trust action does (`POST /api/workspace/connectors/<id>/oauth/trust`), and trusting a new service revokes the old service's tokens.
4. **Sign in** opens a popup with an authorization code request: PKCE S256, a random `state`, and `resource` set to the server's canonical URI (RFC 8707), plus the challenged or advertised scopes.
5. The provider redirects to `/api/workspace/connectors/oauth/callback/<issuer key>` on the origin the app is open on (for example `http://127.0.0.1:5001/...` or `http://localhost:3000/...` in development). The issuer key is the first 16 hex characters of the issuer's SHA-256, so each sign-in service has its own redirect URI and a code can only complete the flow for the service it came from (RFC 9207 section 4). The callback checks that the `state` is live and unused and that the browser holds the HttpOnly cookie set when sign-in started (a request without that cookie is refused and does not use the state up), checks the issuer key, refuses an `iss` that names a different issuer and requires `iss` when the metadata sets `authorization_response_iss_parameter_supported` (RFC 9207). It then exchanges the code with the verifier and `resource`, lists the server's tools, and reports back to the dialog through `BroadcastChannel` before closing. The message carries only this app's own wording; the account name is read from the API.
6. Tokens are refreshed 60 seconds before they expire and once more when the server answers `401`. One refresh runs at a time per server, and a refresh writes its tokens only if nothing (a sign-out, an expiry or another refresh) changed them meanwhile; otherwise it revokes what it received. Only an `invalid_grant` answer from the token endpoint for the stored refresh token deletes the sign-in and shows **Sign-in expired** with **Reconnect**. A server that still refuses a freshly renewed token shows **Not accepted** with **Reconnect**, and the refresh token is kept. **Sign out** and **Remove** delete the tokens first and then revoke them where the server has a `revocation_endpoint` (RFC 7009); revocation runs after the server's lock is released, so a slow provider never holds up its other requests. Tokens dropped because the address changed, the server moved to another sign-in service, or the client ID was changed or removed are revoked the same way, with the client they were issued to.

Changing a server's address drops its tokens, since they were issued for the old address. The dialog shows "Signed in as <account>" when the token response names the account (an OpenID `id_token` email or a common account field). That label is display only and is never used to decide access.

Client ID metadata documents (the 2025-11-25 preferred registration) need a public https URL for MarketMirror's client metadata, which a local app does not have, so they are not used. Step-up on `403 insufficient_scope` is not automatic: sign in again to grant the new scopes.

## Tokens and custom headers

The **Access token** field sends `Authorization: Bearer <token>`. **Advanced → Custom headers** adds headers such as an API key header. Header values are secrets like the token: write-only, never returned, and only sent to the address they were saved for (a different address needs them typed again). `Host`, hop-by-hop headers (`Connection`, `Keep-Alive`, `TE`, `Trailer`, `Transfer-Encoding`, `Upgrade`, `Proxy-*`), `Content-Length`, `Content-Type`, `Accept`, `Cookie`, `Expect`, `Forwarded`, `Sec-*` and the MCP session headers are refused. An `Authorization` header cannot be combined with the token field or with sign-in.

## Supported protocol and tools

This client supports Streamable HTTP versions `2025-11-25` and `2025-06-18`, with initialization, session headers, paginated `tools/list`, JSON and request-scoped SSE responses. It does not launch local stdio commands, execute server-side sampling, or support endpoints requiring only newer protocol revisions. Use a compatible remote bridge where necessary.

Discovery reads at most three pages or 100 tools. A successful check stores a timestamp and catalog; it does not guarantee continued account access. Other transport and protocol errors are displayed without echoing response bodies or credentials.

Chat execution requires all of the following:

- The connector is enabled by the user.
- The user has explicitly selected the tool in its allowlist.
- A fresh discovery still declares the tool's `readOnlyHint` as `true`.

Tools without that annotation, including unknown and write tools, cannot run through this client. A remote server's annotation is a declaration by that server, so only configure servers you trust. Tool schemas, descriptions and outputs remain external data. Calls are bounded to 16,000 characters of arguments and 20,000 characters of returned text.

## Configuration and transport

- `GET /api/workspace/connectors`: saved configuration and status. Each connector has `auth` (`type`, `signed_in`, `account`, `provider`) and `header_names`; no secret is ever included.
- `POST /api/workspace/connectors`: create `{name,url,token?,headers?,auth_type?,oauth_client_id?,oauth_client_secret?,enabled?,allowed_tools?,protocol_version?}`.
- `PATCH /api/workspace/connectors/<id>`: update supported fields. A blank token or header value keeps the saved one at the same address; `clear_token: true` and `clear_oauth_client: true` remove them.
- `DELETE /api/workspace/connectors/<id>`: revoke OAuth tokens where possible, then remove the configuration and its stored credentials.
- `POST /api/workspace/connectors/test`: check a server without saving. On a `401` the reply's `auth` says `oauth` (with `provider`, `registration` `dynamic` or `manual`, and `redirect_uri`) or `bearer`.
- `POST /api/workspace/connectors/<id>/discover`: contact the server and refresh its catalog.
- `POST /api/workspace/connectors/<id>/oauth/start`: begin sign-in; returns `authorization_url` for the popup.
- `GET /api/workspace/connectors/oauth/callback/<issuer key>`: the redirect target described above.
- `POST /api/workspace/connectors/<id>/oauth/trust`: pin a pasted client ID to the sign-in service `{issuer}` the person confirmed. `oauth/start` answers `{trust_required: {issuer, issuer_host, provider, reason, message}}` instead of an authorization URL until then.
- `POST /api/workspace/connectors/<id>/oauth/sign-out`: revoke and delete the tokens; the connector stays.

These routes use the local workspace guard (this computer plus the setup token). The callback cannot carry the setup token or the API token because it is a browser redirect from the provider, so it is accepted only from this computer and only with a live single-use `state` and its HttpOnly cookie. Chat's backend uses the bounded `call_tool(id,name,arguments)` helper; there is no unrestricted HTTP proxy or public tool-call endpoint.

Configuration is saved atomically with owner-only (0600) permissions under the instance's upload directory in `workspace_connectors.json`. Bearer tokens, header values, OAuth access and refresh tokens and client secrets are kept there in plain JSON, protected by those file permissions (not encrypted). They are never returned in API responses, never logged, and redacted if a remote server echoes them. PKCE verifiers and sign-in state live only in the server's memory for ten minutes. Keep the upload directory private and outside version control. Independent hosted workers must have separate upload directories and account-level routing; this module does not provide hosted authentication itself.

Only public HTTPS targets are supported, for MCP servers and for every authorization server request (metadata, registration, token and revocation). NAT64 addresses (`64:ff9b::/96`, `64:ff9b:1::/48`) and IPv4-mapped IPv6 addresses of private IPv4 ranges count as private. The transport validates all DNS answers, pins a validated public address while verifying the original hostname and TLS certificate, and refuses redirects. Local/private networks, URL-embedded credentials and URL query tokens are rejected. Response sizes and request times are bounded.

Protocol references: [MCP Streamable HTTP 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports), [MCP authorization](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization) and [MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools).
