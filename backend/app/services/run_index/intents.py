"""Plain requests about one saved run, answered from its index with no model call.

match(text, segments=..., countries=...) turns near-exact phrasings into a tool call ({tool, args, intent}) or None,
so ordinary questions still go to the chat agent's model. compose(intent, result) writes the short answer.
answer(run_dir, text) does both against a run folder (used by the CLI and the tests).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from . import textutil as tu

DIMS = {"country": "country", "countries": "country", "market": "country", "markets": "country", "segment": "segment",
        "segments": "segment", "audience": "segment", "audiences": "segment", "community": "community",
        "communities": "community", "age": "age_band", "ages": "age_band", "age group": "age_band", "gender": "gender",
        "round": "round", "rounds": "round", "platform": "platform", "ad": "creative_id", "ads": "creative_id",
        "creative": "creative_id", "message": "assigned_message", "messages": "assigned_message"}
_DIM = "|".join(sorted((re.escape(k) for k in DIMS), key=len, reverse=True))


def _clean(text: str) -> str:
    t = str(text or "").strip().lower().replace("’", "'")
    t = re.sub(r"[?.!]+$", "", t)
    t = re.sub(r"^(please|hey|ok|okay|so)[,\s]+", "", t)
    t = re.sub(r"^(can|could|would) you( please)? ", "", t)
    t = re.sub(r"\s+please$", "", t)
    t = re.sub(r"\s+(in|for|from) (this|the|that|my) (run|test|experiment)$", "", t)
    return re.sub(r"\s+", " ", t).strip()


def _stem(word: str) -> str:
    w = word.strip().lower()
    for suf in ("ies", "es", "s"):
        if w.endswith(suf) and len(w) > len(suf) + 2:
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


def _who_filter(who: str, segments: Optional[Sequence[str]], countries: Optional[Sequence[str]]) -> Optional[Dict[str, Any]]:
    """Filters for "parents", "students in kenya", "people", "the no-voters"; None when the words name nobody known.
    segments=None is the cheap pre-check before any index is opened: every "who" is accepted then."""
    if segments is None or countries is None:
        return {}
    w = re.sub(r"^(the|our|my) ", "", who.strip())
    if w in ("people", "everyone", "buyers", "they", "customers", "users", "persons", "personas", "simulated people"):
        return {}
    out: Dict[str, Any] = {}
    m = re.match(r"^(yes|no|maybe)[- ](voters|sayers|people|buyers)$|^(people|buyers) who said (yes|no|maybe)$", w)
    if m:
        return {"verdict": m.group(1) or m.group(4)}
    parts = re.split(r" (?:in|from) ", w, maxsplit=1)
    group = parts[0].strip()
    place = parts[1].strip() if len(parts) > 1 else ""
    for c in countries:
        cl = c.lower()
        if place and (cl == place or cl.startswith(place)):
            out["country"] = c
        if not place and (cl == group or cl.startswith(group)) and len(group) > 2:
            out["country"] = c
            group = ""
    if place and "country" not in out:
        return None
    if group:
        stem = _stem(group.split()[-1])
        hits = [s for s in segments if stem in s.lower()]
        if not hits:
            if group in ("people", "everyone", "buyers"):
                return out
            return None
        out["segment"] = hits[0] if len(hits) == 1 else {"contains": stem}
    return out


def match(text: str, *, segments: Optional[Sequence[str]] = (), countries: Optional[Sequence[str]] = ()) -> Optional[Dict[str, Any]]:
    """{intent, tool, args} for a plain request about the selected run, or None. With segments=None (no index opened
    yet) it only says whether the words could be a plain request at all."""
    t = _clean(text)
    if not t or len(t) > 160 or "\n" in t:
        return None
    if re.fullmatch(r"(?:show|open|see|view|give|get|tell)(?: me)?(?: the| my)? (?:results?|summary|outcome|verdict|findings)"
                    r"|what (?:are|were) the (?:results?|findings)|what'?s the (?:verdict|result)|how did (?:it|the test|the run) go"
                    r"|results?|summary", t):
        return {"intent": "results", "tool": "run_results", "args": {}}
    m = re.fullmatch(r"(?:who|which people) (?:said|answered|voted) (no|yes|maybe)(?: and why| and what did they say)?"
                     r"|why did (?:people|buyers|they|the (?:no|yes|maybe)[- ]voters) say (no|yes|maybe)"
                     r"|who (?:would not|wouldn't|won't) buy(?: and why)?", t)
    if m:
        verdict = m.group(1) or m.group(2) or "no"
        return {"intent": "who_said", "tool": "run_query",
                "args": {"spec": {"source": "survey", "filters": {"verdict": verdict}, "group_by": ["objection_type"],
                                  "metric": "count", "quotes": 2, "top": 6}}, "verdict": verdict}
    m = re.fullmatch(rf"(?:show |what are |what were |list )?(?:the )?(?:top |main )?(objections?|verdicts?|answers|sentiment|"
                     rf"would[- ]buy|intent) (?:by|per|across|for each|in each|over) (?:the )?({_DIM})", t)
    if m:
        what, dim = m.group(1), DIMS[m.group(2)]
        if what.startswith("objection"):
            if dim == "round":
                return None
            return {"intent": "objections_by", "tool": "run_query",
                    "args": {"spec": {"source": "objections", "group_by": [dim, "type"], "metric": "share", "top": 8,
                                      "filters": {"source": "survey"}}}, "dim": dim}
        if what == "sentiment":
            if dim == "round":
                return {"intent": "sentiment_rounds", "tool": "run_query",
                        "args": {"spec": {"source": "comments", "group_by": ["round", "sentiment"], "metric": "count"}}}
            return {"intent": "sentiment_by", "tool": "run_query",
                    "args": {"spec": {"source": "comments", "group_by": [dim, "sentiment"], "metric": "share", "top": 8}}}
        if dim in ("round", "platform", "creative_id"):
            return None
        return {"intent": "verdicts_by", "tool": "run_query",
                "args": {"spec": {"source": "survey", "group_by": [dim, "verdict"], "metric": "share", "top": 10}}, "dim": dim}
    m = re.fullmatch(r"(?:show |what were |list )?(?:the )?(?:top |main )?objections", t)
    if m:
        return {"intent": "objections", "tool": "run_query",
                "args": {"spec": {"source": "objections", "group_by": ["type"], "metric": "share", "quotes": 2, "top": 8,
                                  "filters": {"source": "survey"}}}}
    m = re.fullmatch(r"(?:what|how) did (.+?) (?:say|think|feel|write) (?:about|of|on) (?:the )?(.+)", t)
    if m:
        who, topic = m.group(1), m.group(2)
        filters = _who_filter(who, segments, countries)
        if filters is None or not topic.strip() or len(topic) > 80:
            return None
        return {"intent": "said_about", "tool": "run_search", "args": {"text": topic, "filters": filters, "limit": 8},
                "who": who, "topic": topic}
    m = re.fullmatch(r"who influenced (?:the )?(no|yes|maybe)[- ]?(?:voters|sayers|people|buyers)?", t)
    if m:
        return {"intent": "influencers", "tool": "run_graph", "args": {"pattern": "influencers", "verdict": m.group(1)}}
    m = re.fullmatch(r"(?:which|what) communit(?:y|ies) (?:spread|carried|pushed|shared) (?:the )?(?:objection )?(?:about )?"
                     r"(?:the )?([a-z ]+?)(?: objections?| worries| concerns| complaints)?", t)
    if m:
        kind = m.group(1).strip()
        kind = kind if kind in tu.OBJECTION_LABELS else tu.objection_type(None, kind)
        if not kind:
            return None
        return {"intent": "objection_spread", "tool": "run_graph", "args": {"pattern": "objection_spread", "objection": kind}}
    if re.fullmatch(r"(?:show |what were )?(?:the )?(?:replies|comments|reactions) (?:under|to|on) (?:the )?brand'?s? posts?"
                    r"(?: by (?:segment|audience))?", t):
        return {"intent": "brand_replies", "tool": "run_graph", "args": {"pattern": "brand_replies"}}
    return None


# --------------------------------------------------------------------------------------------------------------
# the written answer
# --------------------------------------------------------------------------------------------------------------

def short_title(title: str) -> str:
    """The run title up to its first colon (or 60 characters): "Fitloop, one 3,000-person market"."""
    head = str(title or "").split(":", 1)[0].strip()
    return tu.short(head or str(title or ""), 60)


def _pct(v: Any) -> str:
    return "–" if v is None else f"{v:g}%"


def _range(lo: Any, hi: Any) -> str:
    return f" ({lo:g}–{hi:g})" if lo is not None and hi is not None else ""


def compose(intent: Dict[str, Any], result: Dict[str, Any], title: str = "") -> str:
    """The answer, plus a plain line when it depends on a file the index had to leave out."""
    text = _compose(intent, result, title)
    note = result.get("incomplete_note") if isinstance(result, dict) else None
    if not note and isinstance(result, dict) and result.get("incomplete"):
        note = "Incomplete: " + ", ".join(map(str, result["incomplete"])) + " could not be read, so this answer leaves out whatever they hold."
    if not note:
        return text
    lists = [result.get(k) for k in ("influencers", "communities", "by_segment", "hits", "rows") if k in result]
    if lists and not any(lists):            # nothing found AND a file was skipped: never say "nobody"
        return f"This can't be answered from {('**' + short_title(title) + '**') if title else 'this run'} yet. {note}"
    return f"{text}\n\n{note}"


def _compose(intent: Dict[str, Any], result: Dict[str, Any], title: str = "") -> str:
    """A short answer in plain words from the tool result. Margins are 95% intervals."""
    name = intent.get("intent")
    run = f"**{short_title(title)}**" if title else "this run"
    if result.get("rows_in_source") == 0:
        what = {"survey": "buyer survey answers", "objections": "objections", "comments": "comments", "posts": "posts",
                "feed": "feed test sessions", "pitch": "pitch replies"}.get(result.get("source"), "rows of that kind")
        return f"{run} saved no {what}, so there is nothing to show for that yet."
    if name == "results":
        dec = result.get("decision") or {}
        lines = []
        if dec.get("decision"):
            how = "derived from the saved answers" if result.get("decision_derived") else "saved with the run"
            lines.append(f"Verdict for {run}: **{str(dec['decision']).capitalize()}** ({how}). {dec.get('summary') or ''}".strip())
        else:
            lines.append(f"No verdict yet for {run}.")
        v = ((result.get("verdicts") or {}).get("overall")) or {}
        if v.get("n"):
            lines.append(f"{v['n']:,} people answered: " + ", ".join(
                f"{k} {_pct(v[k]['pct'])}{_range(v[k]['low'], v[k]['high'])}" for k in ("yes", "maybe", "no")) + ".")
        objs = result.get("objections") or []
        if objs:
            lines.append("Main objection in the survey: " + ", ".join(
                f"{o['label'].lower()} ({_pct(o['share'])}{_range(o.get('low'), o.get('high'))})" if o.get("share") is not None
                else f"{o['label'].lower()} ({o['people']:,} people)" for o in objs[:3]) + ".")
        for by, sh in (result.get("shrink") or {}).items():
            if sh.get("close_call") and sh.get("note"):
                lines.append(sh["note"])
        for m in (result.get("missing") or [])[:3]:
            lines.append(m)
        rel = result.get("related_runs") or []
        if rel:
            lines.append("Saved results for the same brief: " + ", ".join(f"`{r['name']}`" for r in rel) + ".")
        return "\n\n".join(lines)
    if name == "who_said":
        verdict = intent.get("verdict", "no")
        rows = result.get("rows") or []
        total = result.get("total") or 0
        if not total:
            return f"Nobody in {run} said {verdict} in the buyer survey (or the run saved no survey)."
        lines = [f"{total:,} people in {run} said **{verdict}**. What held them back:" if verdict != "yes" else
                 f"{total:,} people in {run} said **yes**. Their main remaining worry:"]
        quotes = result.get("quotes") or {}
        for r in rows[:5]:
            key = r["group"][0]
            label = tu.label(key) if key in tu.OBJECTION_LABELS else ("No objection given" if key == "unknown" else key)
            share = tu.pct(r["n"], total)
            lo, hi = tu.wilson(r["n"], total)
            q = (quotes.get(key) or [{}])[0].get("text")
            lines.append(f"- **{label}**: {r['n']:,} ({_pct(share)}{_range(lo, hi)})" + (f": “{q}”" if q else ""))
        return "\n".join(lines)
    if name in ("objections_by", "verdicts_by", "sentiment_by", "sentiment_rounds", "objections"):
        rows = result.get("rows") or []
        if not rows:
            return f"{run.capitalize() if not title else run} saved nothing to break down that way."
        if name == "objections":
            quotes = result.get("quotes") or {}
            out = [f"Main objection named in the survey of {run} ({result.get('total', 0):,} people named one):"]
            for r in rows[:6]:
                q = (quotes.get(r["group"][0]) or [{}])[0].get("text")
                out.append(f"- **{tu.label(r['group'][0])}**: {r['n']:,} ({_pct(r.get('value'))}{_range(r.get('low'), r.get('high'))})"
                           + (f": “{q}”" if q else ""))
            return "\n".join(out)
        firsts: List[str] = []
        top: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            g0 = r["group"][0]
            if g0 not in firsts:
                firsts.append(g0)
            if g0 not in top or r["n"] > top[g0]["n"]:
                top[g0] = r
        if name == "objections_by":
            out = [f"Main objection in each {intent.get('dim', 'group').replace('_band', '').replace('_', ' ')} of {run}:"]
            for g in firsts[:8]:
                r = top[g]
                out.append(f"- **{g}**: {tu.label(r['group'][1]).lower()}, {_pct(r.get('value'))}{_range(r.get('low'), r.get('high'))} of the objections named there")
            return "\n".join(out)
        if name == "verdicts_by":
            out = [f"Would they do it, by {intent.get('dim', 'group').replace('_band', '').replace('_', ' ')} ({run}):"]
            cell = {(r["group"][0], r["group"][1]): r for r in rows}
            sh = result.get("shrink") or {}
            shrunk_groups = sh.get("groups") or {}
            for g in firsts[:10]:
                parts = {v: cell.get((g, v), {}) for v in ("yes", "maybe", "no")}
                size = sum(x.get("n", 0) for x in parts.values())
                # every share with its 95% interval as simulated, a verdict nobody gave included (0% has an upper bound)
                line = f"- **{g}** (n={size:,}), as simulated: " + ", ".join(
                    f"{v} {_pct(tu.pct(parts[v].get('n', 0), size))}{_range(*tu.wilson(parts[v].get('n', 0), size))}"
                    for v in ("yes", "maybe", "no"))
                s_ = shrunk_groups.get(g) or {}
                if s_.get("yes_shrunk") is not None:
                    line += (f"; yes about {s_['yes_shrunk']:g}%{_range(s_.get('shrunk_low'), s_.get('shrunk_high'))} "
                             f"once simulated gaps are shrunk by {sh.get('factor', 0.4):g}")
                out.append(line)
            if sh.get("note"):
                out.append(sh["note"])
            return "\n".join(out)
        if name == "sentiment_rounds":
            by: Dict[str, Dict[str, int]] = {}
            for r in rows:
                by.setdefault(r["group"][0], {})[r["group"][1]] = r["n"]
            parts = [f"round {k}: {v.get('pos', 0)} positive, {v.get('neg', 0)} negative" for k, v in list(by.items())[:8]]
            return f"Comments in {run} by round: " + "; ".join(parts) + "."
        return f"Comment sentiment in {run}: " + "; ".join(f"{g}: mostly {top[g]['group'][1]}" for g in firsts[:8]) + "."
    if name == "said_about":
        hits = result.get("hits") or []
        who = intent.get("who") or "people"
        if not hits:
            return f"Nothing {who} said in {run} matches “{intent.get('topic')}”."
        out = [f"What {who} said about {intent.get('topic')} in {run} ({result.get('matched', len(hits)):,} matching sayings):"]
        for h in hits[:5]:
            tag = ", ".join(x for x in (h.get("segment"), h.get("country"), h.get("source")) if x)
            out.append(f"- “{h['text']}” ({h.get('name') or 'someone'}{', ' + tag if tag else ''})")
        return "\n".join(out)
    if name == "influencers":
        rows = result.get("influencers") or []
        if not rows:
            return result.get("note") or "No one to show."
        out = [f"Who the {result.get('verdict')}-voters in {run} read and reacted to ({result.get('voters', 0):,} voters):"]
        for r in rows[:5]:
            tag = ", ".join(x for x in (r.get("segment"), r.get("country")) if x)
            out.append(f"- **{r.get('name') or r['id']}**{' (' + tag + ')' if tag else ''}: reached {r['reached']:,} of them"
                       + (f"; said “{r['said']}”" if r.get("said") else ""))
        out.append(result.get("note") or "")
        return "\n".join(x for x in out if x)
    if name == "objection_spread":
        rows = result.get("communities") or []
        if not rows:
            return result.get("note") or "No communities to show."
        out = [f"Communities carrying **{result.get('label', '').lower()}** in {run} ({result.get('raised_total', 0):,} people raised it):"]
        for r in rows[:6]:
            out.append(f"- **{r['community']}**: {r['raised']:,} of {r['members']:,} members ({_pct(r['share'])}{_range(r['low'], r['high'])}), "
                       f"{r['posts_and_comments']} posts or comments about it, {r['reactions_to_them']} likes and reposts on those")
        return "\n".join(out)
    if name == "brand_replies":
        rows = result.get("by_segment") or []
        if not rows:
            return result.get("note") or "No replies to show."
        out = [f"{result['replies']:,} replies under the brand's {result['brand_posts']} posts in {run}:"]
        for r in rows[:8]:
            out.append(f"- **{r['segment']}**: {r['replies']:,} ({r['positive']} positive, {r['negative']} negative)")
        return "\n".join(out)
    return ""


def answer(run_dir: Path, text: str, allowed: Optional[Callable[[str], bool]] = None) -> Optional[Dict[str, Any]]:
    """Match and run a plain request against one run folder (no model call), or None."""
    from .store import open_index
    from .results import results_summary
    from .query import run_search, run_spec
    from .graph import run_graph
    if not match(text, segments=None, countries=None):
        return None                       # ordinary questions never open (or build) the index
    ix = open_index(run_dir)
    segs = [r["segment"] for r in ix.rows("SELECT DISTINCT segment FROM people WHERE segment IS NOT NULL")]
    countries = [r["country"] for r in ix.rows("SELECT DISTINCT country FROM people WHERE country IS NOT NULL")]
    intent = match(text, segments=segs, countries=countries)
    if not intent:
        return None
    args = intent["args"]
    if intent["tool"] == "run_results":
        result = results_summary(run_dir, allowed=allowed)
    elif intent["tool"] == "run_query":
        result = run_spec(ix, args["spec"])
    elif intent["tool"] == "run_search":
        result = run_search(ix, args["text"], args.get("filters"), limit=args.get("limit", 8))
    else:
        result = run_graph(ix, **args)
    return {"intent": intent, "result": result, "message": compose(intent, result, ix.meta().get("title") or ix.name)}
