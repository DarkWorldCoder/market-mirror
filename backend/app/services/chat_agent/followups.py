"""[routing] What Autopilot posts when a plan finishes: the run's key results and two or three follow-ups.

The follow-ups come from the advisor's `advise` tool when it is registered (another branch adds it) and from the
run's saved summary otherwise. A "yes" in the chat then starts the suggested next step (router follow-ups).
No model call happens here unless `advise` itself makes one; it is free by its own cost class or it is skipped.
"""
from __future__ import annotations

import json
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import tools as T


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def results_lines(summary: Dict[str, Any]) -> List[str]:
    """Up to four plain result lines from summary.json (simulated, so directions, not measurements)."""
    mk = summary.get("marketing") if isinstance(summary.get("marketing"), dict) else {}
    overall = mk.get("overall") if isinstance(mk.get("overall"), dict) else {}
    lines = []
    yes, maybe = _num(overall.get("convert_yes")), _num(overall.get("convert_maybe"))
    if yes is not None:
        lines.append(f"Would buy: {yes:g}%" + (f", maybe {maybe:g}%" if maybe is not None else "")
                     + (f" of {mk.get('people')} simulated people" if mk.get("people") else ""))
    segs = [s for s in mk.get("by_segment") or [] if isinstance(s, dict) and _num(s.get("convert_yes")) is not None]
    if segs:
        best = max(segs, key=lambda s: s["convert_yes"])
        lines.append(f"Strongest audience: {best.get('key')} ({best['convert_yes']:g}% would buy, {best.get('n')} people)")
    objs = [o for o in mk.get("objections") or [] if isinstance(o, dict) and o.get("label")]
    if objs:
        lines.append(f"Top objection: {objs[0]['label']}" + (f" ({objs[0]['share']:g}%)" if _num(objs[0].get("share")) is not None else ""))
    fixes = ((summary.get("decision") or {}).get("fixes") or []) if isinstance(summary.get("decision"), dict) else []
    if fixes and not objs:
        lines.append("Fix first: " + ", ".join(str(f) for f in fixes[:2]))
    return lines[:4]


def saved_followups(summary: Dict[str, Any], verdict: Optional[str]) -> List[str]:
    mk = summary.get("marketing") if isinstance(summary.get("marketing"), dict) else {}
    objs = [o for o in mk.get("objections") or [] if isinstance(o, dict) and o.get("label")]
    out = []
    if objs:
        out.append("Who said no?")
        out.append(f"Ask the buyers about {str(objs[0]['label']).split('/')[0].strip().lower()}")
    if str(verdict or "").lower() in ("go",):
        out.append("Which variants should I test for real?")
    out.append("Compare with last run")
    out.append("What should I test next?")
    return list(dict.fromkeys(out))[:3]


def advise_followups(call: Callable[[str, Dict[str, Any]], Any], run: str) -> Tuple[Optional[str], List[str]]:
    """(best next step, follow-ups) from `advise`, or (None, []) when it is missing, costs money or fails."""
    if "advise" not in T.all_tools() or T.classify("advise", {"run": run})["cost"] != T.FREE:
        return None, []
    try:
        res = call("advise", {"run": run})
    except Exception:  # noqa: BLE001 - the saved summary is the fallback
        return None, []
    if not isinstance(res, dict):
        return None, []
    nxt = res.get("next_step") or res.get("best_next_step") or res.get("recommendation")
    if isinstance(nxt, dict):
        nxt = nxt.get("text") or nxt.get("title")
    raw = res.get("follow_ups") or res.get("suggestions") or res.get("next") or []
    ups = [str(x.get("text") or x.get("title") if isinstance(x, dict) else x).strip() for x in raw if x]
    return (str(nxt).strip()[:400] if nxt else None), [u[:200] for u in ups if u][:3]


def read_summary(run_dir: Optional[str]) -> Dict[str, Any]:
    if not run_dir:
        return {}
    try:
        with open(os.path.join(run_dir, "summary.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def finish_block(run: Optional[str], run_dir: Optional[str], verdict: Optional[str],
                 call: Optional[Callable[[str, Dict[str, Any]], Any]]) -> Dict[str, Any]:
    """{results: [lines], next_step: str|None, follow_ups: [2-3], source: advise|summary}."""
    summary = read_summary(run_dir)
    nxt, ups, source = None, [], "summary"
    if run and call is not None:
        nxt, ups = advise_followups(call, run)
        if ups or nxt:
            source = "advise"
    if not ups:
        ups = saved_followups(summary, verdict) if run else []
    return {"results": results_lines(summary), "next_step": nxt, "follow_ups": ups[:3], "source": source}
