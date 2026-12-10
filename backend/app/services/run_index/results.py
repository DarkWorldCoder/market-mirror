"""results_summary(run): plain-language results that always exist, built from the run index.

Used when a run has no summary.json or market_report.json (or a thin one). It never invents a verdict: a decision is
derived only from saved buyer answers (the dashboard's own rule in claude_cli/feed_view.decision, fed with the same
numbers), and otherwise the summary says what is missing and how far the run got.
"""
from __future__ import annotations

import importlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import textutil as tu
from .query import chart_for, normalize, run_spec
from .store import RunIndex, open_index

MIN_DECISION_N = 30           # fewer answers than this give no decision, only the counts
REPORTS_SHOWN = 40


def _cli(name: str):
    for mod in (f"claude_cli.{name}", name):
        try:
            return importlib.import_module(mod)
        except ImportError:
            continue
    return None


def _q(ix: RunIndex, spec: Dict[str, Any]) -> Dict[str, Any]:
    return run_spec(ix, spec)


def _verdicts(ix: RunIndex, by: Optional[str] = None, top: int = 8) -> Dict[str, Any]:
    if by is None:
        r = _q(ix, {"source": "survey", "group_by": ["verdict"], "metric": "share"})
        rows = {row["group"][0]: row for row in r["rows"]}
        n = r["total"]
        return {"n": n, **{v: {"pct": rows.get(v, {}).get("value") or 0.0, "count": rows.get(v, {}).get("n", 0),
                               "low": rows.get(v, {}).get("low"), "high": rows.get(v, {}).get("high")}
                           for v in ("yes", "maybe", "no")}}
    r = _q(ix, {"source": "survey", "group_by": [by, "verdict"], "metric": "share", "top": top})
    groups: Dict[str, Dict[str, Any]] = {}
    for row in r["rows"]:
        g, v = row["group"]
        e = groups.setdefault(g, {"key": g, "n": 0})
        e["n"] += row["n"]
        e[v] = {"pct": row["value"], "low": row.get("low"), "high": row.get("high")}
    out = []
    for e in groups.values():
        for v in ("yes", "maybe", "no"):
            e.setdefault(v, {"pct": 0.0, "low": None, "high": None})
        out.append(e)
    overall = _verdicts(ix)
    return {"by": by, "rows": out, "chart": r["chart"],
            "shrink": shrink(out, overall["yes"]["pct"] if overall["n"] else None, by)}


SEGMENT_SHRINK = 0.4          # claude_cli/marketing.py SEGMENT_SHRINK_PRIOR: simulated gaps run 2-4x larger than real
CLOSE_CALL_POINTS = 3.0       # marketing.SEGMENT_CLOSE_CALL


def shrink(rows: List[Dict[str, Any]], overall: Optional[float], by: str = "segment") -> Optional[Dict[str, Any]]:
    """The dashboard's segment shrink (claude_cli/marketing.segment_shrink) on the yes shares: each group's yes is
    pulled toward the overall yes by SEGMENT_SHRINK (in place: yes_shrunk), with the close-call note when the shrunk
    lead is under 3 points or a top group has fewer than 10 people. Used for segments and countries alike."""
    mk = _cli("marketing")
    base = [{"key": r["key"], "n": r["n"], "convert_yes": r["yes"]["pct"]} for r in rows]
    try:
        res = mk.segment_shrink(base, overall, SEGMENT_SHRINK) if mk else None
    except Exception:  # noqa: BLE001 - fall back to the same rule written out here
        res = None
    if res is None and overall is not None and len(base) >= 2:
        for b in base:
            b["convert_yes_shrunk"] = round(overall + SEGMENT_SHRINK * (b["convert_yes"] - overall), 1)
        top = sorted(base, key=lambda b: -b["convert_yes"])
        raw = round(top[0]["convert_yes"] - top[1]["convert_yes"], 1)
        thin = [b["key"] for b in top[:2] if b["n"] < 10]
        res = {"factor": SEGMENT_SHRINK, "leader": top[0]["key"], "runner_up": top[1]["key"], "raw_gap": raw,
               "shrunk_gap": round(SEGMENT_SHRINK * raw, 1), "close_call": round(SEGMENT_SHRINK * raw, 1) < CLOSE_CALL_POINTS or bool(thin),
               "thin_segments": thin, "note": ""}
    if res is None:
        return None
    shrunk = {b["key"]: b.get("convert_yes_shrunk") for b in base}
    for r in rows:
        r["yes_shrunk"] = shrunk.get(r["key"])
    word = "country" if by == "country" else "segment"
    res["note"] = (res.get("note") or "").replace("choice of segment", f"choice of {word}")
    return res


def _objections(ix: RunIndex, n: int, top: int = 6) -> List[Dict[str, Any]]:
    """Objections by type. `share` is the survey's own: people whose survey objection is this type, over the survey's
    answers n (with a Wilson interval). The pitch and the landing page are counted apart (`pitch`, `landing`: people),
    never folded into that share; `people` is everyone who raised it anywhere."""
    rows = ix.rows("SELECT type, COUNT(DISTINCT CASE WHEN source = 'survey' THEN agent_id END) AS survey, "
                   "COUNT(DISTINCT CASE WHEN source = 'pitch' THEN agent_id END) AS pitch, "
                   "COUNT(DISTINCT CASE WHEN source = 'landing' THEN agent_id END) AS landing, "
                   "COUNT(DISTINCT COALESCE(agent_id, -rowid)) AS people, COUNT(*) AS mentions "
                   "FROM objections GROUP BY type ORDER BY survey DESC, people DESC LIMIT ?", (top,))
    out = []
    for r in rows:
        quotes = ix.rows("SELECT text, segment, country FROM objections WHERE type = ? AND text IS NOT NULL AND length(text) > 20 "
                         "GROUP BY agent_id ORDER BY CASE source WHEN 'survey' THEN 0 WHEN 'pitch' THEN 1 ELSE 2 END, "
                         "length(text) LIMIT 3", (r["type"],))
        lo, hi = tu.wilson(r["survey"], n) if n else (None, None)
        out.append({"type": r["type"], "label": tu.label(r["type"]), "survey": r["survey"], "pitch": r["pitch"],
                    "landing": r["landing"], "people": r["people"], "mentions": r["mentions"],
                    "share": tu.pct(r["survey"], n) if n else None, "low": lo, "high": hi,
                    "share_basis": "survey answers" if n else None,
                    "quotes": [{"text": tu.short(q["text"], 220), "segment": q["segment"], "country": q["country"]} for q in quotes]})
    return out


def _reasons(ix: RunIndex, positive: bool) -> List[Dict[str, Any]]:
    """Words that set the yes/maybe answers apart from the no answers (or the reverse), each with real quotes."""
    good = ix.rows("SELECT reason FROM survey WHERE verdict IN ('yes', 'maybe') AND reason IS NOT NULL")
    bad = ix.rows("SELECT reason FROM survey WHERE verdict = 'no' AND reason IS NOT NULL")
    g, b = [r["reason"] for r in good], [r["reason"] for r in bad]
    if positive and not g:
        return []
    words = tu.contrast(g, b) if positive else tu.contrast(b, g)
    pool = g if positive else b
    out = []
    for w, count, score in words:
        out.append({"word": w, "people": count, "share": tu.pct(count, len(pool)), "z": round(score, 1),
                    "quotes": tu.first_with(pool, w, 2)})
    return out


def _minds(ix: RunIndex, meta: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    pitch = meta.get("pitch")
    if pitch:
        moved = ix.rows("SELECT p2.name, p2.segment, p2.text, p1.verdict AS before, p2.verdict AS after FROM pitch_turns p2 "
                        "JOIN pitch_turns p1 ON p1.agent_id = p2.agent_id AND p1.turn = 1 WHERE p2.turn = 2 AND p2.text IS NOT NULL "
                        "AND ((p1.verdict = 'no' AND p2.verdict IN ('maybe','yes')) OR (p1.verdict = 'maybe' AND p2.verdict = 'yes')) "
                        "ORDER BY p2.verdict = 'yes' DESC, length(p2.text) DESC LIMIT 4")
        counts = ix.one("SELECT SUM(CASE WHEN p1.verdict = 'no' AND p2.verdict IN ('maybe','yes') OR p1.verdict = 'maybe' AND p2.verdict = 'yes' THEN 1 ELSE 0 END) AS up, "
                        "SUM(CASE WHEN p1.verdict = 'yes' AND p2.verdict IN ('maybe','no') OR p1.verdict = 'maybe' AND p2.verdict = 'no' THEN 1 ELSE 0 END) AS down, "
                        "COUNT(*) AS n FROM pitch_turns p2 JOIN pitch_turns p1 ON p1.agent_id = p2.agent_id AND p1.turn = 1 WHERE p2.turn = 2") or {}
        out["pitch"] = {"verdict_before": pitch.get("verdict_before"), "verdict_after": pitch.get("verdict_after"),
                        "warmer": counts.get("up") or 0, "cooler": counts.get("down") or 0, "n": counts.get("n") or 0,
                        "quotes": [{"text": tu.short(m["text"], 220), "segment": m["segment"], "from": m["before"], "to": m["after"]}
                                   for m in moved]}
    change = ix.rows("SELECT would_change_mind AS t FROM survey WHERE verdict IN ('no', 'maybe') AND would_change_mind IS NOT NULL")
    texts = [r["t"] for r in change]
    if texts:
        rest = [r["reason"] for r in ix.rows("SELECT reason FROM survey WHERE reason IS NOT NULL LIMIT 4000")]
        words = tu.contrast(texts, rest, top=6, min_count=max(3, len(texts) // 200))
        out["would_change"] = {"answered": len(texts), "themes": [{"word": w, "people": n, "share": tu.pct(n, len(texts)),
                                                                   "quotes": tu.first_with(texts, w, 2)} for w, n, _ in words]}
    focus = meta.get("focus_group")
    if focus and isinstance(focus.get("shift"), dict):
        out["focus_group"] = focus["shift"]
    return out


def _social(ix: RunIndex) -> Optional[Dict[str, Any]]:
    rows = ix.rows("SELECT * FROM rounds ORDER BY round")
    if not rows or not any((r["posts"] or 0) + (r["comments"] or 0) for r in rows):
        if rows:
            return {"rounds": rows, "note": "The rounds ran, but nobody posted or commented.", "chart": None}
        return None
    chart = {"type": "line", "title": "Sentiment of posts and comments over the rounds", "x": [str(r["round"]) for r in rows],
             "x_label": "Round", "unit": "",
             "series": [{"name": "Positive", "key": "pos", "data": [r["pos"] for r in rows]},
                        {"name": "Neutral", "key": "neu", "data": [r["neu"] for r in rows]},
                        {"name": "Negative", "key": "neg", "data": [r["neg"] for r in rows]}]}
    pos, neg = sum(r["pos"] for r in rows), sum(r["neg"] for r in rows)
    first, last = rows[0], rows[-1]

    def net(r: Dict[str, Any]) -> Optional[float]:
        tot = (r["pos"] or 0) + (r["neu"] or 0) + (r["neg"] or 0)
        return round(100.0 * ((r["pos"] or 0) - (r["neg"] or 0)) / tot, 1) if tot else None
    return {"rounds": rows, "positive": pos, "negative": neg, "net_first": net(first), "net_last": net(last),
            "chart": chart, "method": ix.meta().get("sentiment_method") or "lexicon"}


def _feed(ix: RunIndex) -> Optional[Dict[str, Any]]:
    rows = ix.rows("SELECT f.creative_id AS id, c.name, c.platform, COUNT(*) AS shown, SUM(f.noticed) AS noticed, "
                   "SUM(f.clicked) AS clicked, SUM(f.hid) AS hid, SUM(f.converted) AS converted, AVG(f.dwell) AS dwell "
                   "FROM feed_sessions f LEFT JOIN creatives c ON c.id = f.creative_id GROUP BY f.creative_id")
    if not rows:
        return None
    per = ((ix.meta().get("feed_summary") or {}).get("summary") or {}).get("per_creative") or {}
    for r in rows:
        r["ctr"] = tu.pct(r["clicked"] or 0, r["shown"])
        r["ctr_low"], r["ctr_high"] = tu.wilson(r["clicked"] or 0, r["shown"])
        r["expected_ctr"] = (per.get(r["id"]) or {}).get("expected_ctr")
        r["dwell"] = round(r["dwell"], 1) if r["dwell"] is not None else None
    rows.sort(key=lambda r: -(r["expected_ctr"] if r["expected_ctr"] is not None else r["ctr"] or 0))
    steps = ix.rows("SELECT step, step_order, SUM(n) AS n FROM landing_steps GROUP BY step, step_order ORDER BY step_order")
    funnel = {"type": "funnel", "title": "Landing page funnel (all ads)", "x": [s["step"] for s in steps], "unit": "",
              "series": [{"name": "People", "data": [s["n"] for s in steps]}]} if steps and steps[0]["n"] else None
    drops = ix.rows("SELECT type, COUNT(*) AS n FROM objections WHERE source = 'landing' GROUP BY type ORDER BY n DESC LIMIT 5")
    chart = {"type": "bar", "title": "Click rate by ad", "x": [r["name"] or r["id"] for r in rows], "x_label": "Ad", "unit": "%",
             "series": [{"name": "Clicked", "data": [r["ctr"] for r in rows]}],
             "margins": [[r["ctr_low"], r["ctr_high"]] for r in rows]}
    return {"creatives": rows, "best": rows[0]["id"], "chart": chart, "funnel": funnel,
            "landing_drops": [{"type": d["type"], "label": tu.label(d["type"]), "people": d["n"]} for d in drops]}


def _decision(ix: RunIndex, meta: Dict[str, Any], overall: Dict[str, Any]) -> Dict[str, Any]:
    """The saved decision when there is one; else the dashboard's own rule on the indexed numbers; else why not."""
    saved = meta.get("decision")
    if isinstance(saved, dict) and saved.get("decision"):
        return {"decision": saved, "derived": False}
    n = overall.get("n") or 0
    if n < MIN_DECISION_N:
        why = ("No one answered the buyer survey, so there is no verdict to read." if not n else
               f"Only {n} people answered the buyer survey; a verdict needs at least {MIN_DECISION_N}.")
        return {"decision": None, "derived": False, "missing": why}
    ssr = ix.one("SELECT COUNT(purchase_ssr) AS n, AVG(purchase_ssr) AS mean, "
                 "AVG(purchase_ssr * purchase_ssr) AS sq FROM survey WHERE purchase_ssr IS NOT NULL") or {}
    mk: Dict[str, Any] = {"has_survey": True, "answered": n,
                          "overall": {"convert_yes": overall["yes"]["pct"], "convert_maybe": overall["maybe"]["pct"]},
                          "objections": [{"label": o["label"]} for o in _objections(ix, n, 3)]}
    if ssr.get("n") and ssr["n"] >= MIN_DECISION_N:
        sd = max(0.0, (ssr["sq"] or 0) - (ssr["mean"] or 0) ** 2) ** 0.5
        mk["overall"]["ssr"] = {"purchase": {"mean": ssr["mean"], "sd": sd, "n": ssr["n"]}}
    bundle = {"feed_test": meta.get("feed_summary") or {}, "analyst_panel": {"consensus": meta.get("analyst_panel") or {}}}
    fv = _cli("feed_view")
    try:
        d = fv.decision(bundle, mk) if fv else None
    except Exception:  # noqa: BLE001 - fall back to the survey-only rule below
        d = None
    if d is None:
        yes, maybe = overall["yes"]["pct"], overall["maybe"]["pct"]
        score = yes + 0.3 * maybe
        vote = "go" if yes >= 30 or score >= 40 else "iterate" if score >= 8 else "no-go"
        d = {"decision": vote, "confidence": "low", "summary": "From the survey answers only.",
             "signals": [{"name": "Buyer survey", "vote": vote, "detail": f"{yes}% yes, {maybe}% maybe, n={n}", "n": n}]}
    return {"decision": d, "derived": True,
            "basis": "Derived from the saved answers with the dashboard's decision rule; the run saved no decision of its own."}


def _status_line(meta: Dict[str, Any]) -> Dict[str, Any]:
    st = meta.get("status") or {}
    counts = meta.get("counts") or {}
    survey, posts, feed = counts.get("survey", 0), counts.get("posts", 0) + counts.get("comments", 0), counts.get("feed_sessions", 0)
    people = counts.get("personas") or counts.get("people") or 0
    stage = "complete" if (survey or feed or counts.get("pitch_turns")) else "social_only" if posts else \
        "people_only" if people else "seed_only"
    progress = st.get("progress") or ""
    found = re.findall(r"(\d[\d,]*)\s*/\s*(\d[\d,]*)", progress)
    m = found[-1] if found else None
    note = None
    if stage == "seed_only":
        if m and ("ersona" in progress or "rofile" in progress or "Agent" in progress):
            note = f"The run stopped while creating the simulated people ({m[0]} of {m[1]} done), before anyone answered."
        elif st.get("simulation") in ("preparing", "created"):
            note = "The run stopped while preparing the simulated people, before anyone answered."
        else:
            note = "This run saved its setup (brief, market map, research) but no simulated people or answers."
    elif stage == "people_only":
        note = "The simulated people were created, but no rounds, survey or tests ran."
    elif stage == "social_only":
        note = "The social rounds ran, but no buyer survey, feed test or pitch was saved."
    return {"stage": stage, "note": note, "runner": st.get("runner"), "simulation": st.get("simulation"),
            "round": st.get("round"), "rounds": st.get("rounds"), "progress": progress or None,
            "error": st.get("error"), "started_at": st.get("started_at"), "finished_at": st.get("finished_at")}


def related_runs(run_dir: Path, meta: Dict[str, Any], allowed: Optional[Callable[[str], bool]] = None) -> List[Dict[str, Any]]:
    """Other saved runs of the same brief (same title, or the folder this run's manifest says it wrote to) that have
    results. Reads only their manifests and summaries. `allowed` (auth.run_allowed in the app) hides runs outside the
    caller's workspace; it is applied before a sibling's files are even opened."""
    root = run_dir.parent
    title = str(meta.get("title") or "").strip().lower()
    out_dir = os.path.basename(str((meta.get("manifest") or {}).get("out_dir") or "").rstrip("/"))
    found = []
    try:
        siblings = [d for d in root.iterdir() if d.is_dir() and not d.is_symlink() and d != run_dir]
    except OSError:
        return []
    for d in siblings:
        if allowed is not None and not allowed(d.name):
            continue
        if not ((d / "summary.json").is_file() or (d / "survey.json").is_file()):
            continue
        same = d.name == out_dir
        if not same and title:
            try:
                with (d / "run_manifest.json").open(encoding="utf-8") as f:
                    other = json.load(f)
                same = str(other.get("title") or "").strip().lower() == title
            except (OSError, ValueError, AttributeError):
                same = False
        if same:
            found.append({"name": d.name, "reason": "the folder this run was writing to" if d.name == out_dir else "the same title"})
    return found[:3]


def summarize(ix: RunIndex) -> Dict[str, Any]:
    meta = ix.meta()
    counts = meta.get("counts") or {}
    overall = _verdicts(ix)
    n = overall["n"]
    status = _status_line(meta)
    out: Dict[str, Any] = {"run": ix.name, "title": meta.get("title") or ix.name, "product": meta.get("product"),
                           "question": meta.get("question"), "status": status, "built": ix.built, "build_ms": ix.build_ms,
                           "has_summary": bool(meta.get("has_summary")), "has_market_report": bool(meta.get("has_market_report"))}
    people = counts.get("personas") or counts.get("people") or 0
    head = [{"key": "people", "label": "Simulated people", "value": people},
            {"key": "answered", "label": "Answered the survey", "value": n},
            {"key": "posts", "label": "Posts and comments", "value": counts.get("posts", 0) + counts.get("comments", 0)},
            {"key": "reactions", "label": "Likes and reposts", "value": counts.get("reactions", 0)},
            {"key": "feed", "label": "Ad views in feeds", "value": counts.get("feed_sessions", 0)},
            {"key": "pitched", "label": "People pitched", "value": (meta.get("pitch") or {}).get("people_pitched") or 0},
            {"key": "reports", "label": "Saved reports", "value": counts.get("reports", 0)}]
    out["headline"] = [h for h in head if h["value"] or h["key"] in ("people", "reports")]
    if counts.get("market_map_entities"):
        out["headline"].append({"key": "market_map", "label": "Market map entities", "value": counts["market_map_entities"]})
    dec = _decision(ix, meta, overall)
    out["decision"] = dec.get("decision")
    out["decision_derived"] = dec.get("derived", False)
    if dec.get("basis"):
        out["decision_basis"] = dec["basis"]
    missing: List[str] = []
    if dec.get("missing"):
        missing.append(dec["missing"])
    charts: List[Dict[str, Any]] = []
    if n:
        out["verdicts"] = {"overall": overall}
        charts.append({"type": "bar", "title": "Would they do it?", "x": ["Yes", "Maybe", "No"], "x_label": "Verdict", "unit": "%",
                       "series": [{"name": "Share", "data": [overall[v]["pct"] for v in ("yes", "maybe", "no")]}],
                       "margins": [[overall[v]["low"], overall[v]["high"]] for v in ("yes", "maybe", "no")], "id": "verdict"})
        for by in ("segment", "country"):
            v = _verdicts(ix, by)
            if len(v["rows"]) > 1:
                out["verdicts"][f"by_{by}"] = v["rows"]
                if v.get("shrink"):
                    out.setdefault("shrink", {})[by] = v["shrink"]
                if v["chart"]:
                    charts.append({**v["chart"], "title": f"Verdict by {by}", "id": f"verdict_{by}"})
        out["positives"] = _reasons(ix, True)
        out["negatives"] = _reasons(ix, False)
        survey_meta = meta.get("survey") or {}
        out["offer"] = {k: survey_meta.get(k) for k in ("offer", "goal") if survey_meta.get(k)} or None
        if survey_meta.get("partial"):
            missing.append("The survey was saved part-way (survey_partial.json); these are the answers that came in.")
    elif not dec.get("missing"):
        missing.append("No buyer survey answers were saved.")
    objections = _objections(ix, n)
    if objections:
        out["objections"] = objections
        title = "Main objection in the survey (share of answers)" if n else "Objections raised (people)"
        charts.append({"type": "bar", "title": title, "x": [o["label"] for o in objections], "x_label": "Objection",
                       "unit": "%" if n else "", "id": "objections",
                       "series": [{"name": "Survey answers" if n else "People", "data": [o["share"] if n else o["people"] for o in objections]}],
                       **({"margins": [[o["low"], o["high"]] for o in objections]} if n else {})})
    minds = _minds(ix, meta)
    if minds:
        out["minds_changed"] = minds
    social = _social(ix)
    if social:
        out["social"] = social
        if social.get("chart"):
            charts.append({**social["chart"], "id": "social"})
        replies = ix.one("SELECT COUNT(*) AS n FROM comments c JOIN posts p ON p.post_id = c.post_id AND p.platform = c.platform "
                         "WHERE p.is_brand = 1")
        if replies and replies["n"]:
            social["brand_replies"] = replies["n"]
    elif counts.get("rounds") == 0 and not counts.get("posts"):
        missing.append("No social rounds ran, so there are no posts or comments.")
    feed = _feed(ix)
    if feed:
        out["feed"] = feed
        charts.append({**feed["chart"], "id": "feed"})
        if feed.get("funnel"):
            charts.append({**feed["funnel"], "id": "funnel"})
    if meta.get("focus_group"):
        out["focus_group"] = meta["focus_group"]
    if meta.get("research"):
        out["research"] = meta["research"]
    reports = ix.rows("SELECT file, kind, title, size, headline, numbers FROM reports ORDER BY "
                      "CASE kind WHEN 'summary' THEN 0 WHEN 'market_report' THEN 1 WHEN 'survey' THEN 2 WHEN 'feed_test' THEN 3 "
                      "WHEN 'pitch' THEN 4 WHEN 'social' THEN 5 WHEN 'research' THEN 6 ELSE 9 END, file")
    out["reports"] = [{"file": r["file"], "kind": r["kind"], "title": r["title"], "size": r["size"], "line": r["headline"],
                       **({"numbers": json.loads(r["numbers"])} if r["numbers"] else {})} for r in reports[:REPORTS_SHOWN]]
    problems = ix.rows("SELECT file, status, note FROM sources WHERE status IN ('corrupt', 'unreadable', 'too_large')")
    if problems:
        out["problems"] = problems
        missing.append("Some saved files could not be read: " + ", ".join(f"{p['file']} ({p['note'] or p['status']})" for p in problems) + ".")
    if status["note"]:
        missing.insert(0, status["note"])
    out["missing"] = missing
    out["charts"] = charts
    out["models"] = meta.get("models")
    out["spend"] = meta.get("spend")
    out["note"] = "Simulated people: read shares as directions with their 95% intervals, not measurements."
    return out


_CACHE: Dict[str, Tuple[str, float, Dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()
CACHE_S = 60.0


def with_related(ix: RunIndex, out: Dict[str, Any], allowed: Optional[Callable[[str], bool]] = None) -> Dict[str, Any]:
    """Add the sibling runs of a run that got no answers, for this caller only (never cached across callers)."""
    out = dict(out)
    out.pop("related_runs", None)
    if (out.get("status") or {}).get("stage") in ("seed_only", "people_only"):
        rel = related_runs(ix.run_dir, ix.meta(), allowed)
        if rel:
            out["related_runs"] = rel
    return out


def results_summary(run_dir: Path, *, max_stale_s: Optional[float] = None,
                    allowed: Optional[Callable[[str], bool]] = None) -> Dict[str, Any]:
    """The summary, cached in this process per index fingerprint for a minute. The cached part holds only this run's
    own data; related runs are looked up per call with the caller's `allowed` (auth.run_allowed)."""
    ix = open_index(run_dir, max_stale_s=max_stale_s)
    fp = str(ix.meta().get("fingerprint"))
    key = str(ix.path)
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
    if hit and hit[0] == fp and time.time() - hit[1] < CACHE_S:
        return with_related(ix, {**hit[2], "built": ix.built, "build_ms": ix.build_ms, "cached": True}, allowed)
    out = summarize(ix)
    with _CACHE_LOCK:
        if len(_CACHE) > 64:
            _CACHE.clear()
        _CACHE[key] = (fp, time.time(), out)
    return with_related(ix, out, allowed)


def compare(run_a: Path, run_b: Path) -> Dict[str, Any]:
    """Two runs side by side from their indexes: people, verdict shares with intervals, top objections, best ad."""
    sides = []
    for d in (run_a, run_b):
        ix = open_index(d)
        meta = ix.meta()
        overall = _verdicts(ix)
        objs = _objections(ix, overall["n"], 5)
        feed = _feed(ix)
        dec = _decision(ix, meta, overall)
        sides.append({"run": ix.name, "title": meta.get("title") or ix.name,
                      "people": (meta.get("counts") or {}).get("personas") or (meta.get("counts") or {}).get("people") or 0,
                      "answered": overall["n"], "verdicts": overall if overall["n"] else None,
                      "decision": (dec.get("decision") or {}).get("decision") if dec.get("decision") else None,
                      "decision_derived": dec.get("derived", False),
                      "objections": [{"type": o["type"], "label": o["label"], "share": o["share"]} for o in objs],
                      "best_ad": feed["best"] if feed else None})
    a, b = sides
    gap = None
    if a["verdicts"] and b["verdicts"]:
        ya, yb = a["verdicts"]["yes"], b["verdicts"]["yes"]
        diff = round(yb["pct"] - ya["pct"], 1)
        overlap = not (ya["high"] is not None and yb["low"] is not None and (ya["high"] < yb["low"] or yb["high"] < ya["low"]))
        gap = {"yes_points": diff, "intervals_overlap": overlap,
               "reading": "Within the noise: the intervals overlap." if overlap else
               f"{b['title'] if diff > 0 else a['title']} has more yes answers, and the intervals do not overlap."}
    chart = None
    if a["verdicts"] and b["verdicts"]:
        chart = {"type": "stacked_bar", "title": "Verdicts side by side", "x": [a["title"][:40], b["title"][:40]], "unit": "%",
                 "x_label": "Run", "series": [{"name": v.capitalize(), "key": v, "data": [a["verdicts"][v]["pct"], b["verdicts"][v]["pct"]]}
                                              for v in ("yes", "maybe", "no")]}
    types = sorted({o["type"] for s in sides for o in s["objections"]})
    obj_chart = {"type": "bar_grouped", "title": "Objections side by side", "x": [tu.label(t) for t in types], "unit": "%",
                 "x_label": "Objection",
                 "series": [{"name": s["title"][:40], "data": [next((o["share"] for o in s["objections"] if o["type"] == t), 0) for t in types]}
                            for s in sides]} if types else None
    return {"a": a, "b": b, "gap": gap, "chart": chart, "objection_chart": obj_chart,
            "note": "Both sides are simulated; compare directions, and trust a gap only when the intervals do not overlap."}


__all__ = ["results_summary", "summarize", "compare", "related_runs", "chart_for", "normalize"]
