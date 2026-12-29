# Changelog

## Unreleased

- Offline dashboard exports keep alphanumeric persona IDs in survey CSVs. A malformed feed session still leaves the dashboard, report and summary available.

## 0.5.0

- Local workspace: one chat where you start tests, open saved runs and talk to the simulated buyers.
  - Every run-page view opens inline.
  - Slash commands are marked Free or Asks first.
  - Plain requests like "show the people in Kenya" open from saved files with no model call.
- The chat agent runs on MarketMirror's own MCP tools. Anything that spends shows its cost and waits for approval.
- Run page:
  - the audience on a real map at the cities in their profiles
  - People: filters, compare, and CSV without contact details
  - filterable buyer responses
  - each analyst's full readout
  - landing page analysis (funnel, why people left, fixes to try first)
- Dashboard: buyers across all runs on a map, intent across runs, recurring objections, spend, and which runs were checked against real people.
- Connections page: add and test MCP servers, choose read-only tools for chat, and copy setup for Claude Desktop, Claude Code, Cursor, VS Code and Codex.
- Accounts (`MM_ACCOUNTS=on`): sign-in, workspaces, roles and invitations, with chats and projects stored in SQLite or Postgres.
- Durable job queue: limits per provider and per workspace, and safe recovery after a restart.
- New tests and tools:
  - focus groups and one-to-one questions after a run
  - MaxDiff, conjoint and Gabor-Granger
  - your own questionnaire
  - PPI++ calibration from a small real sample
  - grounded personas from reviews, transcripts, GA4 and PostHog
  - image and video ads in the feed test
  - ad patterns
  - the emotion layer
  - a herding probe
  - pre-registered forecasts
  - MarketMirror-Bench
  - an opt-in predicted brain response (research only)
- MCP: tasks, spend approval through elicitation, run files as resources, the dashboard as an MCP App, and expiring HTTP sessions.
- Security hardening for the local API, team accounts, the MCP server and the brain-response add-on.
  - New settings: `MM_TRUST_PROXY`, `MM_ALLOWED_HOSTS`, `MM_BOOTSTRAP_TOKEN`, `MM_BRAIN_RESPONSE_MEDIA_DIRS`. See SECURITY.md.
- More than 70 fixes across the workspace, map, reports, accessibility, phone layout, translations and MCP server.

## 0.3.0 (2026-10-18)

- Product understanding (`understand`): one profile every step reads; market map seeded before the graph build.
- No-key gateway over Claude Code / Codex logins (`backend/gateway/local_gateway.py`, `mm.sh gateway`).
- Research-backed persona engine: adaptive interview probes, product questions, BDE card, stereotype guard, population weights, verbalized chances with a dispersion check, test-retest, `calibrate` (overlap, per-audience verdicts, AIPW correction), SSR on pitch replies.
- Speed: agent memory window, concurrent batch interviews, config generator pool, speed knobs; 150 people in 11 minutes instead of 40.
- Email campaign testing; one `test` spec for ad, message, price, offer, positioning, naming, landing, launch, pitch, email, creator post and channel-mix tests.
- Studies (scenarios x seeds, one conclusion), `predict` with a calibration store and a 90-day forecast.
- Research from public keyless sources (Hacker News, App Store reviews, Reddit when reachable, pages) and a voice store that grounds personas, feeds, the report and the ideas; live context into running rounds.
- Report v2: so-what per section, sales rehearsal, email results, real-world check, budget plan, 30-day plan, decision changers, risks, reliability note.
- Dashboard design system (tokens, theme switch, scrollspy, sortable tables, filters).
- API docs and OpenAPI, Python SDK, Dockerfile and compose, CI, contributor files, marketplace packaging.

## 0.2.0 (2026-10-18)

- Interview-grounded personas, brand posts inside the rounds, social feed, plain-language report, sales rehearsal, test ideas, quickstart, MCP server, measured costs.

## 0.1.0

- MarketMirror on the MiroFish engine: persona planner, feed test, buyer survey, pricing, analyst panel, decision card, dashboard, Claude skill.
