"""The run index as free, read-only chat agent tools, and the plain requests they answer with no model call.

Tools (all cost class ``free``: they read the saved run through its local index and never call a model. Nothing
leaves this computer: run_search's semantic re-rank uses the local embedding model only when it is already on disk,
and otherwise stays with full-text search instead of downloading it):

* run_results(run): what the run found, always (verdicts with margins, objections, reasons, minds changed, social
  sentiment, feed and landing, saved reports), or what is missing and why.
* run_query(run, spec): a structured question_spec (source, group_by, metric, filters, top, quotes). The model never
  writes SQL; services/run_index/query.py checks every field against a whitelist and binds every value.
* run_search(run, text, filters?, semantic?): full-text search over everything the people said.
* run_graph(run, pattern | start, relation, depth): influencers of the no-voters, communities that spread an
  objection, replies under the brand's posts, neighbourhoods and paths.
* runs_compare(a, b): two runs side by side.

Results go back to the model as compact JSON and to the browser as a ``run_index`` artifact with a chart spec.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .. import run_index as RI
from ..run_index.graph import EDGE_TYPES, PATTERNS
from ..run_index.intents import compose as _compose
from ..run_index.query import METRICS, SOURCES

TOOLS: Dict[str, Dict[str, Any]] = {
    "run_results": {
        "description": "What a saved run found, from its local index (free, no model call): people, verdicts overall "
                       "and by segment and country with 95% intervals, top objections with quotes, reasons for yes and "
                       "no, what changed minds, social sentiment over rounds, feed test and landing funnel, the saved "
                       "reports with one line each, and a decision only when the answers support one (else what is "
                       "missing). Use it first for any question about a run's results.",
        "parameters": {"type": "object", "properties": {"run": {"type": "string", "description": "saved run name"}},
                       "required": ["run"]}},
    "run_query": {
        "description": "Count, share, rate or average over a saved run's index (free). spec = {source: people | survey "
                       "| objections | posts | comments | reactions | feed | landing | pitch | focus_group | rounds, "
                       "group_by: up to 2 of segment, country, community, verdict, objection_type (objections: type), "
                       "round, platform, creative_id, age_band, gender, sentiment..., metric: count | share | rate "
                       "(field = a 0/1 flag such as clicked) | mean | sum (field = a number such as interest), filters: "
                       "{field: value | [values] | {contains | min | max | not}}, top: 1-50, quotes: 0-5}. Returns rows "
                       "with 95% intervals for shares and a chart.",
        "parameters": {"type": "object", "properties": {
            "run": {"type": "string"},
            "spec": {"type": "object", "properties": {
                "source": {"type": "string", "enum": list(SOURCES)},
                "group_by": {"type": "array", "items": {"type": "string"}, "maxItems": 2},
                "metric": {"type": "string", "enum": list(METRICS)},
                "field": {"type": "string"}, "filters": {"type": "object"},
                "top": {"type": "integer", "minimum": 1, "maximum": 50},
                "quotes": {"type": "integer", "minimum": 0, "maximum": 5},
                "order": {"type": "string", "enum": ["desc", "asc"]}}, "required": ["source"]}},
            "required": ["run", "spec"]}},
    "run_search": {
        "description": "Search everything the simulated people said in a saved run (survey answers, objections, pitch "
                       "replies, posts, comments, feed thoughts, landing page drop reasons) by words; price-like words "
                       "also match the price objection (free). filters: segment, country, verdict, objection_type, "
                       "source, round ({contains: 'parent'} matches every parents segment). semantic: re-rank with "
                       "the local embedding model when it is already downloaded (never fetched here).",
        "parameters": {"type": "object", "properties": {
            "run": {"type": "string"}, "text": {"type": "string"}, "filters": {"type": "object"},
            "semantic": {"type": "boolean"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50}},
            "required": ["run", "text"]}},
    "run_graph": {
        "description": "Walk a saved run's graph of people, segments, communities, countries, posts, comments, "
                       "objections, messages and ads (free). pattern: influencers (whom the people with `verdict` "
                       "read and reacted to), objection_spread (which communities carried `objection`), brand_replies "
                       "(replies under the brand's posts by segment), path (`start` to `target`), or neighbourhood "
                       "(from `start`, e.g. segment:<name>, objection:price, person:7, along `relation` up to `depth` 3).",
        "parameters": {"type": "object", "properties": {
            "run": {"type": "string"},
            "pattern": {"type": "string", "enum": list(PATTERNS)},
            "start": {"type": "string"}, "target": {"type": "string"},
            "relation": {"type": "string", "enum": ["any", *EDGE_TYPES]},
            "direction": {"type": "string", "enum": ["out", "in", "both"]},
            "depth": {"type": "integer", "minimum": 1, "maximum": 3},
            "verdict": {"type": "string", "enum": ["yes", "maybe", "no"]},
            "objection": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 200}},
            "required": ["run"]}},
    "runs_compare": {
        "description": "Two saved runs side by side from their indexes (free): verdict shares with intervals, whether "
                       "the gap is outside the noise, top objections and the best ad.",
        "parameters": {"type": "object", "properties": {"a": {"type": "string"}, "b": {"type": "string"}},
                       "required": ["a", "b"]}},
}
LABELS = {"run_results": "Reading the results", "run_query": "Counting in the run index",
          "run_search": "Searching what people said", "run_graph": "Following the graph",
          "runs_compare": "Comparing two runs"}
NAMES = tuple(TOOLS)


def _allowed(name: str) -> bool:
    from ... import auth
    return auth.run_allowed(name)


def _dir(name: Any):
    from ...api import runs
    try:
        return runs._run_dir(name)
    except LookupError:
        raise ValueError(f"There is no saved run named {str(name)[:80]!r}.") from None


def execute(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Run one tool. ValueError (including run_index.QueryError) carries a plain reason the model can act on."""
    if name == "run_results":
        return RI.results_summary(_dir(args.get("run")), allowed=_allowed)
    if name == "run_query":
        return RI.query(_dir(args.get("run")), args.get("spec"))
    if name == "run_search":
        return RI.search(_dir(args.get("run")), args.get("text"), args.get("filters"), semantic=bool(args.get("semantic")),
                         limit=args.get("limit") or 20)
    if name == "run_graph":
        kw = {k: args[k] for k in ("pattern", "direction", "verdict", "objection", "target", "limit") if args.get(k) is not None}
        return RI.graph(_dir(args.get("run")), args.get("start"), args.get("relation") or "any", args.get("depth") or 2, **kw)
    if name == "runs_compare":
        if args.get("a") == args.get("b"):
            raise ValueError("Choose two different runs to compare.")
        return RI.compare(_dir(args.get("a")), _dir(args.get("b")))
    raise ValueError(f"unknown tool {name}")


def for_model(name: str, result: Dict[str, Any]) -> Dict[str, Any]:
    """What the model reads: run_results without the chart specs and with the report list trimmed."""
    if name != "run_results" or not isinstance(result, dict):
        return result
    slim = {k: v for k, v in result.items() if k not in ("charts", "reports", "social")}
    slim["reports"] = [{"file": r["file"], "line": r["line"]} for r in (result.get("reports") or [])[:20]]
    if result.get("social"):
        slim["social"] = {k: v for k, v in result["social"].items() if k not in ("chart", "rounds")}
    return slim


def artifact(name: str, args: Dict[str, Any], result: Any, intent: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The browser card: results load themselves from /api/workspace/runs/<run>/results (chats live in local storage,
    so the card stays small); other answers carry their compact rows and chart."""
    if not isinstance(result, dict):
        return None
    run = args.get("run") or ""
    if name == "run_results":
        return {"kind": "run_index", "tool": name, "run": run, "view": "results", "title": result.get("title")}
    if name == "runs_compare":
        return {"kind": "run_index", "tool": name, "run": args.get("a"), "other": args.get("b"), "view": "compare",
                "data": {k: result.get(k) for k in ("a", "b", "gap")}, "charts": [c for c in (result.get("chart"), result.get("objection_chart")) if c]}
    data: Dict[str, Any] = {}
    if name == "run_query":
        data = {"rows": (result.get("rows") or [])[:30], "total": result.get("total"), "quotes": result.get("quotes"),
                "group_by": result.get("group_by"), "metric": result.get("metric"), "source": result.get("source")}
    elif name == "run_search":
        data = {"hits": (result.get("hits") or [])[:12], "matched": result.get("matched"), "query": result.get("query")}
    elif name == "run_graph":
        data = {k: result.get(k) for k in ("pattern", "influencers", "communities", "by_segment", "nodes", "steps", "note",
                                           "verdict", "label", "voters", "replies") if result.get(k) is not None}
        for key in ("influencers", "communities", "by_segment", "nodes"):
            if isinstance(data.get(key), list):
                data[key] = data[key][:15]
    return {"kind": "run_index", "tool": name, "run": run, "view": intent or name, "data": data,
            "charts": [result["chart"]] if result.get("chart") else [], "note": result.get("note")}


def free_answer(text: str, run: Optional[str]) -> Optional[Dict[str, Any]]:
    """{tool, args, intent} when a plain request about `run` can be answered from its index with no model call."""
    if not run or not isinstance(text, str) or not RI.match(text, segments=None, countries=None):
        return None                         # an ordinary question never opens (or builds) an index
    try:
        ix = RI.open_index(_dir(run))
        segs = [r["segment"] for r in ix.rows("SELECT DISTINCT segment FROM people WHERE segment IS NOT NULL")]
        countries = [r["country"] for r in ix.rows("SELECT DISTINCT country FROM people WHERE country IS NOT NULL")]
    except Exception:  # noqa: BLE001 - an unreadable run goes to the model as before
        return None
    found = RI.match(text, segments=segs, countries=countries)
    if not found:
        return None
    return {"tool": found["tool"], "args": {"run": run, **found["args"]}, "intent": found, "title": ix.meta().get("title")}


def compose(found: Dict[str, Any], result: Any) -> str:
    return _compose(found["intent"], result if isinstance(result, dict) else {}, found.get("title") or "")


def suggestions(found: Dict[str, Any]) -> List[str]:
    """Follow-ups that are free too, so the next click also needs no model call."""
    name = found["intent"]["intent"]
    out = {"results": ["Who said no and why", "Objections by country", "Verdict by segment"],
           "who_said": ["Objections by country", "Who influenced the no-voters", "Show the results"],
           "objections_by": ["Verdict by country", "Which communities spread the objection about price"],
           "verdicts_by": ["Objections by segment", "Who said no and why"],
           "said_about": ["Who said no and why", "Objections by segment"],
           "influencers": ["Which communities spread the objection about price", "Replies under the brand's posts by segment"],
           "objection_spread": ["Who influenced the no-voters", "Objections by country"],
           "brand_replies": ["Sentiment over rounds", "Who influenced the no-voters"]}.get(name, ["Show the results"])
    return out[:3]
