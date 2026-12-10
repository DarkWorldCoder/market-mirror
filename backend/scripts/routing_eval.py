#!/usr/bin/env python3
"""[routing] Offline eval of the chat agent's router: the deterministic stages (follow-ups, free intents, context
resolution, gather / Autopilot) and the ranked tool shortlist. No model calls, no network, no engine.

Each line of tests/fixtures/routing_eval.jsonl is one request: `text`, optional `open_run`, optional `prior` turns
(replayed through the same route -> remember -> record steps the chat agent uses, so context carries over), and
`expect` {route, intent, tools, run, runs, filters, args, gather, summary_contains}.

Scores:
  route accuracy      the route kind matches (free, clarify, direct, tools, autopilot, autopilot_gather, gather,
                      pending, plan)
  free-intent hit     of the requests labelled free (or clarify): the intent is the one expected
  top-1 / top-5       of the requests with expected tools: the first tool, or any of the first five, is expected
  details             expected run, pair, filters, arguments and gather outcome

Usage:
  cd backend && uv run --no-sync python scripts/routing_eval.py [--file F] [--embeddings] [--json] [--min-top5 0.9]
The registry is the live tool list plus the tools other branches add (run_results, run_query, run_search,
run_graph, runs_compare, advise), so their routing is scored before they land.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from app.services.chat_agent import context as C, gather as G, router as R, tools as T  # noqa: E402

DEFAULT_FILE = os.path.join(BACKEND, "tests", "fixtures", "routing_eval.jsonl")
FUTURE_TOOLS = ("run_results", "run_query", "run_search", "run_graph", "runs_compare", "advise")
RUNS = [
    {"name": "fitloop_market_3000", "title": "Fitloop, one 3,000-person market", "people": 3000, "simulation_id": "sim_m3000"},
    {"name": "fitloop_v2", "title": "FitLoop v2", "people": 24, "simulation_id": "sim_a"},
    {"name": "fitloop_v1", "title": "FitLoop v1", "people": 20, "simulation_id": "sim_b"},
    {"name": "mealkit_kenya", "title": "MealKit launch in Kenya", "people": 40, "simulation_id": "sim_c"},
    {"name": "acme_kenya_pilot", "title": "Acme pilot in Kenya", "people": 30, "simulation_id": "sim_k"},
]


def mock_registry() -> Dict[str, Dict[str, Any]]:
    return R.registry([*T.all_tools(), *FUTURE_TOOLS])


def apply(ctx: Dict[str, Any], r: Dict[str, Any], runs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What the chat agent does with a route, minus the tool calls: context updates and the gather step.
    Returns {gather: ask|form|done} for gather routes."""
    out: Dict[str, Any] = {}
    if r["kind"] not in ("pending", "plan", "gather", "clarify", "confirm"):
        R.remember(ctx, r, runs)
    if r["kind"] == "gather":
        st = r.get("state") or ctx.get("gather")
        step = G.step(st, None if r.get("state") else r.get("reply"), runs=runs, profile=None)
        out["gather"] = step["kind"]
        out["step"] = step
        out["state"] = st
        ctx["gather"] = st if step["kind"] != "done" else None
        if step["kind"] == "ask":
            out["options"] = step["chips"]
        if step["kind"] == "done":
            ctx["plan"] = {"id": None, "goal": step["goal"]}
    if r["kind"] == "autopilot":
        ctx["plan"] = {"id": None, "goal": r["goal"]}
    return out


def replay(case: Dict[str, Any], reg, embedder=None) -> Dict[str, Any]:
    ctx = C.clean({})
    for turn in case.get("prior") or []:
        r = R.route(turn["user"], runs=RUNS, ctx=ctx, open_run=case.get("open_run"), reg=reg, embedder=embedder)
        extra = apply(ctx, r, RUNS)
        answered = turn.get("answered", True)
        C.record_turn(ctx, turn["user"], turn.get("answer") or ("(answered)" if answered else ""), answered=answered)
        ctx["options"] = list(turn.get("suggestions") or extra.get("options") or [])
        ctx["options_src"] = turn.get("options_src", "server")   # chips the app wrote, unless the case says otherwise
        ctx["pending"] = turn.get("pending")
        if turn.get("plan"):
            ctx["plan"] = turn["plan"]
    r = R.route(case["text"], runs=RUNS, ctx=ctx, open_run=case.get("open_run"), reg=reg, embedder=embedder)
    probe = copy.deepcopy(ctx)
    extra = apply(probe, r, RUNS)
    history_len = 2 * len(case.get("prior") or []) + 1
    return {"route": r, "extra": extra, "summary": C.describe(ctx, RUNS, history_len)}


def _tools(r: Dict[str, Any]) -> List[str]:
    if r["kind"] == "clarify":
        return [r["resume"]["route"]["tool"]]
    return R.expected_tools(r)


def _intent(r: Dict[str, Any]) -> Optional[str]:
    if r["kind"] == "clarify":
        return r["resume"]["route"].get("intent")
    return r.get("intent")


def score_case(case: Dict[str, Any], out: Dict[str, Any]) -> Dict[str, Any]:
    exp, r = case["expect"], out["route"]
    routes = exp["route"] if isinstance(exp["route"], list) else [exp["route"]]
    kind = "autopilot_gather" if r["kind"] == "gather" and r.get("state") else r["kind"]
    checks: Dict[str, bool] = {"route": kind in routes or (r["kind"] == "gather" and "gather" in routes)}
    if "intent" in exp:
        intents = exp["intent"] if isinstance(exp["intent"], list) else [exp["intent"]]
        checks["intent"] = _intent(r) in intents
    tools = _tools(r)
    if exp.get("tools"):
        checks["top1"] = bool(tools) and tools[0] in exp["tools"]
        checks["top5"] = any(t in exp["tools"] for t in tools[:5])
    args = r.get("arguments") or {}
    if "run" in exp:
        checks["run"] = args.get("run") == exp["run"]
    if "runs" in exp:
        checks["runs"] = args.get("runs") == exp["runs"]
    if "filters" in exp:
        f = args.get("filters") or {}
        checks["filters"] = all(f.get(k) == v for k, v in exp["filters"].items())
    if "args" in exp:
        checks["args"] = all(args.get(k) == v for k, v in exp["args"].items())
    if "gather" in exp:
        checks["gather"] = out["extra"].get("gather") == exp["gather"]
    if "budget" in exp:
        step = out["extra"].get("step") or {}
        got = r.get("budget_usd") if r["kind"] == "autopilot" else step.get("budget") if step.get("kind") == "done" else None
        checks["budget"] = got == exp["budget"]
    if "budget_invalid" in exp:
        slots = ((out["extra"].get("state") or {}).get("slots") or {})
        checks["budget"] = slots.get("budget_invalid") == exp["budget_invalid"] and "budget" not in slots
    if "product_not" in exp:
        slots = ((out["extra"].get("state") or {}).get("slots") or {})
        checks["gather"] = checks.get("gather", True) and slots.get("product") != exp["product_not"]
    if "summary_contains" in exp:
        checks["summary"] = exp["summary_contains"] in out["summary"]
    return {"id": case["id"], "text": case["text"], "kind": kind, "tools": tools[:5], "intent": _intent(r),
            "checks": checks, "ok": all(checks.values()), "multi_turn": bool(case.get("prior")), "lang": case.get("lang", "en")}


def rate(rows: List[Dict[str, Any]], key: str) -> Optional[float]:
    vals = [row["checks"][key] for row in rows if key in row["checks"]]
    return round(sum(vals) / len(vals), 4) if vals else None


def evaluate(path: str = DEFAULT_FILE, embedder=None) -> Dict[str, Any]:
    cases = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    reg = mock_registry()
    rows = [score_case(c, replay(c, reg, embedder)) for c in cases]
    free = [r for r in rows if "intent" in r["checks"]]
    return {
        "cases": len(rows), "multi_turn": sum(r["multi_turn"] for r in rows),
        "non_english": sum(r["lang"] != "en" for r in rows),
        "route_accuracy": rate(rows, "route"), "free_intent_hit": rate(free, "intent"),
        "top1_recall": rate(rows, "top1"), "top5_recall": rate(rows, "top5"),
        "details": {k: rate(rows, k) for k in ("run", "runs", "filters", "args", "gather", "budget", "summary")},
        "multi_turn_ok": round(sum(r["ok"] for r in rows if r["multi_turn"]) / max(1, sum(r["multi_turn"] for r in rows)), 4),
        "all_ok": round(sum(r["ok"] for r in rows) / max(1, len(rows)), 4),
        "misses": [{"id": r["id"], "text": r["text"], "got": {"kind": r["kind"], "tools": r["tools"], "intent": r["intent"]},
                    "failed": [k for k, v in r["checks"].items() if not v]} for r in rows if not r["ok"]],
        "embeddings": embedder is not None,
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--file", default=DEFAULT_FILE)
    ap.add_argument("--embeddings", action="store_true", help="also rank with the local fastembed model")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-top5", type=float, default=0.0, help="exit 1 below this top-5 recall")
    a = ap.parse_args(argv)
    embedder = None
    if a.embeddings:
        from app.config import Config
        from app.utils.embeddings import FastEmbedEmbedder
        embedder = FastEmbedEmbedder(Config.MEMORY_EMBED_MODEL, cache_dir=Config.MEMORY_EMBED_CACHE_DIR)
    report = evaluate(a.file, embedder)
    if a.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        pct = lambda v: "n/a" if v is None else f"{v * 100:.1f}%"  # noqa: E731
        print(f"cases {report['cases']} (multi-turn {report['multi_turn']}, non-English {report['non_english']})"
              f"{' with embeddings' if report['embeddings'] else ''}")
        print(f"route accuracy  {pct(report['route_accuracy'])}")
        print(f"free-intent hit {pct(report['free_intent_hit'])}")
        print(f"top-1 recall    {pct(report['top1_recall'])}")
        print(f"top-5 recall    {pct(report['top5_recall'])}")
        print(f"multi-turn ok   {pct(report['multi_turn_ok'])}")
        print("details         " + ", ".join(f"{k} {pct(v)}" for k, v in report["details"].items() if v is not None))
        print(f"all checks ok   {pct(report['all_ok'])}")
        for m in report["misses"]:
            print(f"  miss {m['id']}: {m['text'][:70]!r} -> {m['got']} failed {m['failed']}")
    return 1 if (report["top5_recall"] or 0) < a.min_top5 else 0


if __name__ == "__main__":
    sys.exit(main())
