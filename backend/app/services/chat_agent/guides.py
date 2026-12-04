"""[routing] Short routing descriptions for every chat-agent tool: what it answers, when to use it, when not to, its
cost class and one example request. The chat agent sees these instead of the MCP server's long descriptions, and the
router (router.py) ranks tools against them, so a tool another branch adds plugs in by adding an entry here or by
calling ``register()``; a tool with no entry still ranks on its own schema description.

Cost words: free (saved files, no model call), outside (contacts a website or a connected account), spend (model
calls; the user approves a card with the estimate first). The cost shown to the model comes from tools.classify at
runtime, so a guide can never make a spend tool look free.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

# name: (title for the "Used:" line, answers, use when, not for, example request, extra keywords, parameter docs)
_G: Dict[str, tuple] = {
    # ---- app tools --------------------------------------------------------------------------------------------
    "open_view": ("View", "Shows a saved view inline: a run's results, people, buyer answers, map, feed, activity, "
                  "landing analysis; two runs side by side; or a workspace panel (spend, insights, projects).",
                  "the user wants to see or open something that already exists", "running anything new",
                  "show the people in Kenya who said no",
                  "show open view see display results people persons buyers answers responses objections map world "
                  "globe audience feed social activity landing brain insights spend projects connectors skills "
                  "settings dashboard who said no compare side by side",
                  {"view": "which view: a run view (results, people, buyer_responses, world_map, ...), compare, or a "
                           "workspace view (spend, insights, projects, ...)",
                   "run": "saved run name; leave out to use the run in context",
                   "runs": "compare only: two saved run names",
                   "panel": "insights only: activity_calendar, intent, objections, audiences, trust, spend, live_runs",
                   "filters": "people / buyer_responses only: segment, country, verdict (yes|maybe|no), gender, "
                              "objection, source, query"}),
    "read_run_file": ("Saved file", "Reads one saved file of a run (JSON, Markdown, CSV) in pages.",
                      "a specific number or quote is not in the results summary", "an overview (use results)",
                      "what exactly did the pricing section say", "file report json csv markdown section detail quote",
                      {"run": "saved run name", "file": "file name inside the run folder"}),
    "browse_page": ("Page", "Opens a public page the user gave and captures its text, links and a screenshot.",
                    "the user pasted a link and wants it looked at", "pages the user did not give",
                    "preview fitloop.app", "preview open look at website page url link site homepage landing capture",
                    {"url": "the page the user gave"}),
    "design_audience": ("Audience", "Proposes the simulated buyers as an editable segments table before anything "
                        "is created.", "the user describes who the buyers should be",
                        "an audience from analytics or customer files (analytics_audience, intake)",
                        "design an audience of young parents on Android",
                        "audience segments personas buyers who design build create parents students professionals",
                        {"segments": "label, count, country, cities, age_min, age_max, gender_mix, platforms, notes, "
                                     "communities; only facts the user gave"}),
    "ask_user": ("Question", "Asks the user for missing facts in one short form.",
                 "a required fact is missing and no URL or file gives it", "facts already in the chat",
                 "what price should I test", "missing details ask question form", {}),
    "switch_phase": ("Tools", "Offers the full tool list of another phase.",
                     "none of the offered tools fits", "a tool already offered", "", "phase more tools", {}),
    # ---- review (mostly free) ---------------------------------------------------------------------------------
    "results": ("Results", "A run's key results: decision, would-buy, segments, objections, messages, pricing.",
                "the user asks how a run went or what it found", "running a new test",
                "show results of my last run",
                "results result verdict decision outcome how did it go findings summary score winner won "
                "resultados résultats ergebnisse परिणाम नतीजे",
                {"run": "saved run name"}),
    "list_runs": ("Runs", "Lists saved runs with their decision.", "the user asks what runs or tests exist",
                  "a run's details", "show my runs", "runs list experiments tests history saved past", {}),
    "compare_runs": ("Compare", "Two saved runs side by side in numbers: decision, would-buy, best audience, top "
                     "objection, best ad, and whether the gap is too close to call. Free.",
                     "the user wants two runs compared", "comparing ads inside one run (results)",
                     "compare with last run", "compare comparison versus vs against difference previous last two "
                     "better comparar comparer vergleichen तुलना", {"runs": "two saved run names"}),
    "ask_buyers": ("Ask buyers", "Talks to the simulated people after a run: ask one person a question, or run a "
                   "moderated focus group with 2-8 of them.", "the user wants to ask a person or a group",
                   "a full survey of everyone (market_test)", "ask subhajit about price",
                   "ask person persona buyer him her them question interview talk chat focus group discussion "
                   "moderated group parents what do you think pregunta preguntar demander fragen पूछो",
                   {"action": "ask (one person) or focus_group", "simulation_id": "the run's simulation id",
                    "agent_id": "ask: the person's number", "message": "ask: the question",
                    "guide": "focus_group: discussion questions", "people": "focus_group: 2-8",
                    "segment": "focus_group: one segment only", "run": "saved run name"}),
    "calibrate": ("Calibrate", "Checks a run's simulated answers against real answers (a CSV): overlap, corrected "
                  "rate and how many more real answers are needed.", "the user has real survey answers",
                  "real ad results (backtest)", "check my run against real survey answers",
                  "calibrate calibration real answers survey csv accuracy trust validate compare to reality", {}),
    "backtest": ("Backtest", "Scores a run's feed test against real ad results imported with ads_import.",
                 "the user has real ad performance to compare", "survey answers (calibrate)",
                 "how close was the ad ranking to my real ads", "backtest real ads performance ctr accuracy", {}),
    "holdout_backtest": ("Held-out score", "Scores held-out experiments against what was predicted.",
                         "several past experiments with real outcomes", "one run", "score my held out experiments",
                         "holdout held out backtest experiments accuracy", {}),
    "predict": ("Forecast", "Predictions with intervals (CTR, CPL, ROI) from a run, for a spend and period.",
                "the user asks what results or ROI to expect", "a new test",
                "what CTR should I expect with $500", "predict forecast expect roi ctr cpl cpa spend outcome", {}),
    "scorecard": ("Track record", "How simulated winners matched real ones across past runs.",
                  "the user asks how accurate MarketMirror has been", "one run", "how accurate have the runs been",
                  "scorecard track record accuracy hit rate history", {}),
    "library": ("Library", "Searches past runs and real A/B tests by keyword, and gives stats.",
                "the user asks what was tested before", "a single known run",
                "have we tested pricing before", "library search past tested before history find runs about", {}),
    "norms": ("Norms", "Places a run's scores as percentiles among other runs in its category.",
              "the user asks if a score is good for the category", "real benchmarks", "is 2% ctr good for fitness apps",
              "norms benchmark category percentile typical good average", {}),
    "triage": ("Triage", "Picks which variants are worth a real A/B test, with sample sizes.",
               "the user asks which variants to test for real", "a new simulation",
               "which ads should I test for real", "triage real test variants pick narrow shortlist sample size", {}),
    "ab_test": ("A/B test", "Analyses or plans a real A/B test (CSV), or scores a run against it.",
                "the user has real A/B results or wants a test sized", "simulated tests",
                "analyze my ab test results csv", "ab a/b test experiment analyze significance sample size plan real", {}),
    "experiment_sync": ("Experiment sync", "Reads one experiment from GrowthBook or PostHog (read-only).",
                        "the user names a GrowthBook or PostHog experiment", "other platforms",
                        "pull experiment 42 from posthog", "growthbook posthog experiment pull sync", {}),
    "human_panel": ("Real-people check", "Exports the run's check questions for a real panel, or imports answers.",
                    "the user wants to check with real people", "simulated people",
                    "export the survey for qualtrics", "panel qualtrics real people export import survey prolific", {}),
    "calibrate_regression": ("Calibrated coefficients", "Calibrates logistic or conjoint coefficients with real "
                             "answers (PPI++).", "real answers plus a conjoint or segment model", "simple rates",
                             "calibrate the conjoint with real choices", "regression conjoint coefficients ppi", {}),
    "brain_response": ("Brain response", "Predicted brain response to video ads (research add-on).",
                       "the user asks about brain response", "attention or liking",
                       "show predicted brain response for my video ad", "brain fmri tribe neuro video", {}),
    "bass": ("Launch curve", "A Bass diffusion launch curve from a run (simulated planning shape).",
             "the user asks how adoption grows after launch", "sales forecasts", "how fast will adoption grow",
             "bass launch curve adoption diffusion growth", {}),
    "mmm": ("MMM", "Turns a lift test into MMM priors, imports response curves, or splits a budget.",
            "the user works with a marketing mix model", "simulated tests", "split $10k across channels with my mmm",
            "mmm meridian media mix budget split channels curves priors", {}),
    "geo_holdout": ("Geo holdout", "Plans or reads a geo-holdout test from real market history.",
                    "the user has sales by market and wants a geo test", "simulated tests",
                    "plan a geo holdout test", "geo holdout markets regions incrementality", {}),
    "creative_metrics": ("Creative metrics", "Real hook rate, hold rate, CTR, CPA and fatigue per creative from ad "
                         "exports.", "the user uploaded an ads export", "simulated ads",
                         "hook rate of my meta ads export", "creative metrics hook hold thumbstop fatigue ctr cpa export", {}),
    # ---- setup ------------------------------------------------------------------------------------------------
    "doctor": ("Health check", "Checks that MarketMirror and its model are ready.", "something seems broken",
               "anything else", "is everything set up", "doctor health check setup broken working status", {}),
    "provider_setup": ("Model settings", "Lists or checks model providers (never changes keys).",
                       "the user asks which models are set up", "changing keys (Settings)", "which models do I have",
                       "provider models model settings llm key", {}),
    "understand": ("Product profile", "Reads a product page, documents or an ads export into a product profile.",
                   "the user gives a link or documents about the product", "public opinion (research)",
                   "understand my product from https://fitloop.app",
                   "understand read product page website brief docs profile what is my product url", {}),
    "quickstart": ("Quickstart", "Sets up a scenario from a few answers about the product and buyers.",
                   "a first test with few details", "an existing scenario", "set up a scenario for my app",
                   "quickstart setup scenario start new first", {}),
    "research": ("Research", "What real people say publicly (Hacker News, App Store, Reddit, given pages).",
                 "the user asks what people say about a product or category", "simulated opinions",
                 "what do people say about meal kits",
                 "research what people say reddit reviews app store hacker news public opinion competitors", {}),
    "ads_import": ("Ads import", "Imports a past-ads export as a seed and benchmarks.", "the user uploaded past ads",
                   "real A/B tests", "import my facebook ads csv", "import ads export past ads csv facebook meta", {}),
    "actuals_import": ("Real results import", "Imports real results (ads, email, website, CRM, survey).",
                       "the user uploaded real results", "simulated results", "import my real email results",
                       "import actuals real results crm email website", {}),
    "campaign_plan": ("Campaign plan", "Drafts an evidence-led campaign plan and test specs (no campaign is sent).",
                      "the user wants a campaign plan with a goal and budget", "one test",
                      "plan a campaign with $2000", "campaign plan budget channels launch plan", {}),
    "analytics_audience": ("Audience from analytics", "Sizes the simulated audience from GA4 or PostHog exports.",
                           "the user has web analytics", "a described audience", "use my GA4 export for the audience",
                           "analytics ga4 google analytics posthog audience visitors traffic", {}),
    "intake": ("Customer personas", "Turns the user's own customers (reviews, calls, CSV) into grounded personas.",
               "the user uploaded customer material", "a described audience", "make personas from my reviews",
               "intake customers reviews transcripts calls crm grounded personas", {}),
    "twins": ("Twins", "One simulated twin per real customer, scored on held-out questions.",
              "the user wants per-customer twins", "plain personas", "build twins from my survey",
              "twins digital twin per customer holdout", {}),
    "real_split": ("Real-answer split", "Splits real answers between persona building and the check.",
                   "real answers will be used both ways", "one use", "split my survey answers",
                   "split real answers holdout conditioning", {}),
    # ---- tests (spend) ----------------------------------------------------------------------------------------
    "market_test": ("Market test", "The full simulation: creates simulated buyers, lets them see ads and posts, "
                    "asks the survey and writes the go / iterate / no-go report.",
                    "the user wants a new simulation or market test", "questions about a saved run",
                    "run a simulation for my app in Kenya",
                    "run simulation simulate market test launch new test buyers survey people personas go no-go "
                    "simular simulación simuler simulieren सिमुलेशन", {"config": "requirement, personas or "
                                                                     "auto_personas, creatives, survey, name; never approve_spend"}),
    "run_test": ("Test", "One test on simulated people already prepared: ad, message, price, offer, naming, "
                 "landing, maxdiff, conjoint, gabor_granger.", "a quick comparison on an existing simulation",
                 "a brand new audience (market_test)", "pricing 9 vs 12",
                 "test compare price pricing prices headline headlines message variants offer naming name vs versus "
                 "which wins maxdiff conjoint willingness to pay precio prix preis कीमत",
                 {"simulation_id": "the run's simulation id", "spec": "{type, variants, ...}"}),
    "study": ("Study", "Several scenarios times several seeds on the same people, one defended conclusion.",
              "the user wants robustness across scenarios", "one comparison", "test 3 scenarios with 3 seeds",
              "study scenarios seeds robustness", {}),
    "pitch": ("Pitch", "Rehearses a sales pitch against every simulated buyer, with rebuttals.",
              "the user has a sales script", "ads", "rehearse my sales pitch", "pitch sales call script objection "
              "rebuttal rehearse demo", {}),
    "email_test": ("Email test", "Tests email subject lines and bodies on the simulated list.",
                   "the user has emails or subject lines", "ads", "test these two subject lines",
                   "email emails subject line newsletter open rate inbox", {}),
    "website_test": ("Website test", "Sends simulated visitors to a live website to try a task.",
                     "the user wants a site or landing page tried by visitors", "a screenshot (page_test)",
                     "is my landing page clear", "website site landing page clear usability visitors checkout signup "
                     "homepage", {}),
    "page_test": ("Page test", "Five-second, first-click or preference test on page screenshots.",
                  "the user has screenshots of pages", "a live site (website_test)", "five second test of my homepage",
                  "five second first click preference screenshot page design clear", {}),
    "creative_check": ("Creative check", "A pre-flight look at ad images or videos: what they show, words, CTA.",
                       "the user has ad images or videos", "copy only", "check my ad image",
                       "creative image video ad check cta logo visual", {}),
    "attention_map": ("Attention map", "Predicted attention heatmaps for ad images (needs the saliency add-on).",
                      "the user asks where eyes land", "liking", "where do eyes land on my ad",
                      "attention heatmap saliency eyes gaze", {}),
    "ad_patterns": ("Ad patterns", "Labels a library of real ads (format, hook, angle, offer, CTA).",
                    "the user has many real or competitor ads", "one ad", "what patterns do competitor ads use",
                    "patterns competitor ads library hooks angles", {}),
    "ideas": ("Next tests", "Suggests the next tests from real ads and a run.", "the user asks what to test next",
              "running the test", "what should i test next", "ideas next test what should i test suggestions", {}),
    "push_context": ("Live context", "Adds news or context into a running simulation.",
                     "a simulation is running and the user has news", "finished runs", "tell the buyers a competitor "
                     "cut prices", "push context news live event during running", {}),
    "job_status": ("Job", "Status of a background job.", "a job is running", "results",
                   "is the test still running", "job status running progress still", {}),
    "cli": ("Command", "Runs a MarketMirror command the other tools do not cover.", "no other tool fits",
            "anything a tool covers", "", "command cli", {}),
    # ---- tools from other branches (used only once they exist in the registry) --------------------------------
    "run_results": ("Results", "A run's indexed results: decision, segments, objections, by country.",
                    "the user asks about a run's results", "running a new test", "objections by country",
                    "results objections country segment breakdown by verdict", {}),
    "run_query": ("Run query", "Answers a numeric question over a run's indexed answers (counts, shares, by "
                  "segment or country).", "a breakdown or filter the results summary lacks", "a new test",
                  "how many women in Kenya said no", "query count share how many breakdown by filter women men", {}),
    "run_search": ("Run search", "Searches what the simulated people said in a run.",
                   "the user asks what people said about a topic", "numbers", "who mentioned price",
                   "search said mention quote words who said about", {}),
    "run_graph": ("Run graph", "The run's people and communities as a graph: who talked to whom.",
                  "the user asks about influence or communities", "numbers", "who influenced whom",
                  "graph network communities influence talked", {}),
    "runs_compare": ("Compare", "Compares indexed runs side by side.", "the user wants runs compared",
                     "one run", "compare with last run", "compare versus vs previous last two", {}),
    "advise": ("Advice", "The best next step and two or three follow-up suggestions from the runs so far.",
               "the user asks what to do or test next", "running a test", "what should i test next",
               "advise advice next step recommend should what now what next", {}),
    "autopilot": ("Autopilot", "Plans a multi-step job from one goal and runs it under one approval.",
                  "a request with several steps", "one view", "plan a test for my app",
                  "plan autopilot multi step end to end", {}),
}

_EXTRA: Dict[str, tuple] = {}


def register(name: str, *, title: str, answers: str, use: str, avoid: str = "", example: str = "",
             keywords: str = "", params: Optional[Dict[str, str]] = None) -> None:
    """Add or replace a routing guide at runtime (for tools added by other modules)."""
    _EXTRA[name] = (title, answers, use, avoid, example, keywords, dict(params or {}))


def guide(name: str) -> Optional[tuple]:
    return _EXTRA.get(name) or _G.get(name)


def known() -> List[str]:
    return list(dict.fromkeys([*_G, *_EXTRA]))


def title(name: str) -> str:
    g = guide(name)
    return g[0] if g else name.replace("_", " ").capitalize()


def describe(name: str, cost: str, fallback: str = "") -> str:
    """The short description the model sees: answers, use, not for, cost, example."""
    g = guide(name)
    if not g:
        return (fallback or name.replace("_", " "))[:600] + f" Cost: {cost}."
    _, answers, use, avoid, example, _, _ = g
    out = f"{answers} Use when {use}."
    if avoid:
        out += f" Not for {avoid}."
    out += f" Cost: {cost}."
    if example:
        out += f' Example: "{example}".'
    return out


def search_text(name: str, fallback: str = "") -> str:
    """Everything the shortlist ranks on for one tool."""
    g = guide(name)
    base = name.replace("_", " ")
    if not g:
        return f"{base} {fallback}"
    t, answers, use, avoid, example, keywords, _ = g
    return " ".join((base, t, answers, use, example, keywords))


def with_param_docs(name: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
    """The schema with this guide's short parameter docs filled in (an existing description is kept)."""
    g = guide(name)
    if not g or not g[6] or not isinstance(parameters, dict):
        return parameters
    props = parameters.get("properties")
    if not isinstance(props, dict):
        return parameters
    out = {**parameters, "properties": {}}
    for key, spec in props.items():
        doc = g[6].get(key)
        if doc and isinstance(spec, dict) and not spec.get("description"):
            spec = {**spec, "description": doc}
        out["properties"][key] = spec
    return out
