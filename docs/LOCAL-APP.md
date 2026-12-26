# MarketMirror local decision workspace

The app helps a founder or marketer compare two ads/headlines, review fictional
buyer reactions, and write a test to run with real people. It reuses the existing
persona, creative, landing-page, email and buying-committee engines. It does not
send emails, buy ads, publish content or establish demand.

## First visit and return visits

Install the engine using the README instructions, then run:

```bash
./mm app
```

The launcher builds the Vue interface once, starts the local backend and opens a
private browser session. The initial build needs Node.js 20.19+ or 22.12+ and npm;
Python dependencies must already be installed. A provider is **not** required to
open the app, save drafts or explore the saved demo. Use the same command to return.
After changing frontend sources, run `./mm app --build`. A separate instance can
use `./mm app --port 5011`; stop it with `./mm stop --port 5011`.

The token in the initial URL fragment stays in tab session storage and is removed
from the address bar. Do not share it or publish the app through a tunnel. All
workflow API operations require that token and a loopback connection. Production
API authentication, when configured, still applies; this launcher is intended for
the local development configuration, not an Internet-hosted service.

1. Choose **Compare two ideas** (or a task recipe).
2. Paste the actual product details. Optionally read a public URL or a PDF,
   Markdown or text document up to 5 MB. Extraction makes no model calls; fetching
   a URL contacts the website. Review and correct all imported text.
3. Add two variants, an audience, country and language. Defaults are 20 simulated
   buyers, compact profiles, one seed, and no social rounds or analyst panel.
4. Open **Model settings**, select a provider and use its existing connection
   check. A connection check itself can make a small provider call, as labelled
   in that page. Return and refresh connection status.
5. Review and approve preparation. This stage creates the fictional profiles and
   stops. Review them, then separately approve the comparison.
6. Read the comparison, objections and evidence. Edit/download the real-test
   worksheet. The existing [worked example](guides/first-real-test/) explains how
   to move from a simulated objection to real customer research.

The beginner workflow uses the first configured model provider, without pool
failover or SDK retries. Advanced multi-provider studies remain in the existing
CLI/MCP toolkit. Each attempt is reserved against the approved stage call limit
before dispatch. Cost is labelled unavailable rather than assuming a per-call
dollar rate. A call limit is **not** a dollar cap; upstream gateways/providers may
have internal processing or billing. Advertising budget is planning context only.

## Your data and teammates

Chats, projects, pinned runs and the list of saved runs are kept in a local database
(`backend/uploads/marketmirror.db`). The first time the app opens after this change it
uploads the chats your browser kept in `localStorage` once, and reads them from the
database after that. The local app still needs no account. To share a workspace with
teammates, run MarketMirror on a server with team accounts on; see
[ACCOUNTS.md](ACCOUNTS.md).

## Recovery and evidence

- Drafts and immutable executed comparisons live under the instance's upload
  folder in `workflows/`. Credentials are not copied into workflow records.
- Closing the browser does not stop an approved backend job. Reopening only reads
  its status. A backend restart marks unfinished work interrupted; it never
  automatically makes more calls.
- A retry requires an updated total call limit and explicit approval. Completed
  profiles and exposures are preserved. Failed exposures are excluded from scores.
- Changed inputs after execution create a new revision. Changed provider settings
  invalidate approval and require a new comparison/audience.
- Both variants see the same saved people in independent exposures. No behaviour
  history is passed between versions. These are simulated responses, not measured
  clicks or testimonials. The descriptive five-point highlight is not a test of
  statistical significance or real-world prediction accuracy.
- **Explore the evidence** opens escaped offline HTML with inputs, stage/task
  references, usage, profiles and raw saved results. The worksheet's observed-results
  field is user-entered real-test documentation, separate from simulated scores.
- Local events record connection confirmations, starts/completions, failures,
  retries and visible editing time (idle cutoff: 60 seconds, excluding running
  jobs). No external analytics service receives these events. Inspect aggregate
  counts through authenticated `GET /api/workflows/metrics`.

## CLI and API

Existing `./mm cli ...` commands and MCP contracts are preserved. The optional
workflow client uses the same API and execution service as the browser:

```bash
./mm workflow create --inputs my-product.json
./mm workflow estimate wf_ID --phase prepare
# Review the estimate, then supply its exact digest and chosen total call limit:
./mm workflow approve wf_ID --phase prepare --digest DIGEST --call-limit 12 --approve-calls
./mm workflow status wf_ID
# After reviewing the audience, repeat estimate/approve for --phase test.
./mm workflow results wf_ID
```

Use the complete `wf_...` ID returned by `create`, not the illustrative `wf_ID`.
Failed/interrupted stages additionally require `--retry` on approval. Inputs use
the request example in [API.md](API.md); `parent_id` creates a new revision. The
API and OpenAPI document the token header, digest approval, upload and HTML routes.

## Write a recipe

A recipe is a two-variant comparison that uses the existing workflow approvals,
audience preparation and test engine. The fundraising appeal recipe (`appeal`)
is a worked example. To add a recipe with its own prompt and outcome:

1. **Register it.** In [workflows.py](../backend/app/services/workflows.py), add an
   entry to `RECIPES` with a unique `id`, a user-facing `name`, a `question`
   and a `hint`. The `appeal` entry asks which appeal moves people to give and
   tells the user to put the organisation in the name field. The allowed recipe
   IDs are derived from this list.
2. **Validate inputs.** In the same file, review `validate_ready`. Every recipe
   requires a name, product, audience, country and two different nonempty
   variants; retain the claim-evidence check. Add only recipe-specific rules
   that are necessary (for example, `naming` has length and line checks).
   `appeal` uses the shared checks without an extra rule.
3. **Define the prompt and answer reader.** In
   [idea_tests.py](../backend/app/services/idea_tests.py), follow
   `appeal_prompt(person, appeal, organisation)` and `read_appeal(answer)`.
   Show the person just the variant they are evaluating. Ask for a JSON score
   and qualitative reaction; the appeal asks for `p_give`, `feeling`,
   `moved_by` and `doubt`. Validate the score using `_prob` and return
   `score`, `reaction`, `objection` and any recipe-specific fields.
   An invalid score must fail the exposure, not become a zero vote.
4. **Dispatch the recipe.** In
   [workflow_engine.py](../backend/app/services/workflow_engine.py), update
   `test_one`. The appeal shares the concept/statement/job branch: add the ID
   to its condition, select the corresponding prompt, and map the answer
   through its reader. Preserve the existing model failure path and recorded
   raw answer/provider/model metadata.
5. **Describe the result.** In `workflows.result`, add the metric and comparison
   wording so readers understand what the score measures. Appeal uses
   "Mean simulated chance of giving" and aggregates the `moved_by` responses
   separately. Include recipe-specific aggregates only when recorded; do not
   present simulated scores as measured customer behavior.
6. **Expose it in the UI.** In [Home.vue](../frontend/src/views/Home.vue), add the
   ID to `symbols`, the initial `recipes` list (used before
   `/api/workflows/meta` responds), and `groupOf`. Match the backend ID, name
   and question. Appeal uses a heart symbol in "Announcements, hiring and
   fundraising".
7. **Test the whole path without a live provider.** In
   [test_idea_tests.py](../backend/tests/test_idea_tests.py), test the prompt,
   parsed score and rejected invalid scores; follow the appeal examples.
   In [test_workflows.py](../backend/tests/test_workflows.py), extend the
   fake-model response, the recipe parameter lists in the full workflow and
   invalid-answer tests, and the result wording test. Verify both approval
   phases still apply, and that rejected answers do not count as votes.

With backend dependencies installed, run:

```bash
cd backend
uv run --no-sync python -m pytest tests/test_idea_tests.py tests/test_workflows.py -q
```

These tests use synthetic responses and require no provider key or paid model
calls.

## Usability validation protocol (not yet conducted)

Recruit five founders or marketers unfamiliar with the implementation. Do not
replace them with simulated buyers. Run sessions with fictional product inputs
and a deterministic provider, or separately obtain permission for any model spend.

Ask each participant to: start a comparison, enter two headlines, explain the
model cost versus advertising budget, approve preparation, inspect the audience,
approve the test, explain what its result can/cannot establish, and save a real-test
worksheet. Include one interrupted run and a provider-setting problem across the
sessions. Avoid coaching unless the participant is blocked; record any assistance.

Target: at least four of five complete the comparison without developer help,
excluding engine installation and provider sign-in. Record task completion,
hands-on time, errors, retries, and whether the participant correctly distinguishes
simulation from real customer evidence. Compare against a measured baseline before
claiming an improvement. Five sessions alone do not establish a conversion effect.

Human sessions and a real paid-provider smoke test are outstanding until performed;
automated fixture/browser checks are engineering evidence only.

## Workspace (chat with your runs)

The app opens straight into a conversation at `/`. The design and its sources are described in
[WORKSPACE_DESIGN.md](WORKSPACE_DESIGN.md). In short:

- **Chat.** Ask in plain words; saved runs open inside the chat as reports, charts, an audience explorer and a social
  feed. Solo, Team review and Team note modes; `/` finds a skill. Answers about buyers come from simulated people
  and say so. You can copy any message, edit and send your own again, and download the chat as Markdown.
  Downloaded filenames preserve the title's language. Titles made entirely of symbols use a dated filename.
- **Sidebar.** Overview, Reports, **Compare** (two runs side by side), Skills and Connectors; projects, your chats, pinned runs and
  saved runs. `⌘K` or `Ctrl K` searches; `?` lists the shortcuts.
- **Audience explorer.** A 3D globe and a flat **world map** of every simulated person in their country, with the
  replies, likes, quotes and shares between them, round by round or all at once, and what they wrote at each step.
  Click a person for a plain-language card: verdict, own words, what holds them back, what would change their mind,
  what they did, and "Ask … a question", which opens the run's Person chat with them selected.
- **Run page** (`/workspace/runs/<name>`). Key numbers, saved reports, and four ways to ask: from the saved results
  (no model call), a simulated person, the report agent, or a focus group (`Alt 1–4`). The last three send model
  calls to your provider and say so before you send.

The workspace reads runs through `GET /api/runs`, `/api/runs/<name>`, `/api/runs/<name>/thoughts`,
`/api/runs/<name>/status` and `/api/runs/<name>/files/<file>`. They need the same local setup token and loopback
connection as the rest of the app, and only read plain result files directly inside a run folder (and the run's
simulation folder for thoughts and live status).
