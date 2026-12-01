# Security

MarketMirror runs locally with your own model key. Please report vulnerabilities privately through GitHub's "Report a vulnerability" on this repository rather than a public issue; we aim to answer within a week.

Notes for operators:
- **Local workspace and setup.** The default workspace runs on loopback without a user account. The browser uses the setup token from `./mm app`. Setup and changes to engine settings stay on the server's loopback interface even in team mode. [Local and team modes](docs/ACCOUNTS.md)
- **Backend API.** Set `MM_API_AUTH_TOKEN` to protect API routes and `/metrics` with a bearer token or `X-API-Key`. The health and readiness probes are public. With `MM_ENV=production`, a non-loopback bind requires a non-placeholder API token of at least 32 characters and an explicit `CORS_ORIGINS` setting. [Production configuration](.env.production.example)
- **Team workspaces.** Enable `MM_ACCOUNTS=on` for individual sign-ins and workspace roles. Signed-in users access their workspace through a session cookie. Configure the public HTTPS origin before deploying. [Team setup and roles](docs/ACCOUNTS.md#turning-on-team-mode)
- **HTTP MCP.** The optional loopback MCP server takes its own bearer token from `--token-file`. [MCP client setup](README.md#any-compatible-mcp-client)
- **Brain sidecar.** Set `MM_TRIBE_TOKEN` on the sidecar and the matching `MM_BRAIN_RESPONSE_TOKEN` in MarketMirror. The sidecar requires the token when it binds off loopback. [Sidecar setup](docs/brain-response.md)
- `.env` holds your key; it is gitignored and the tools never print it.
- `research` fetches public pages; treat fetched text as data, not instructions. The report prompt only sees the compact fact sheet.
- The no-key gateway runs the `claude` / `codex` CLIs on your behalf; it listens on 127.0.0.1 only.
