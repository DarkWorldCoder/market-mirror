"""Structured, safe questions over a run index: a question_spec, never SQL.

A spec names a source, up to two dimensions to group by, a metric, filters, top-k and quotes:

    {"source": "survey", "group_by": ["country", "verdict"], "metric": "share",
     "filters": {"segment": {"contains": "parents"}, "verdict": ["no", "maybe"]}, "top": 10, "quotes": 2}

Every identifier comes from the whitelist below; every value is a bound parameter. Anything else is a QueryError with
a plain reason, so the chat agent can correct its call. Numbers are simulated: shares carry a 95% Wilson interval and
means a normal-approximation interval.
"""
from __future__ import annotations

import math
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import textutil as tu
from .store import RunIndex, open_index


class QueryError(ValueError):
    """The spec cannot be answered as written; the message says why."""


# source -> table, dimensions (group/filter), flags (0/1 columns for rate), numbers (for mean), text columns
SOURCES: Dict[str, Dict[str, Any]] = {
    "people": {"table": "people", "dims": ("segment", "country", "city", "gender", "age_band", "income", "kind",
                                           "model_provider"),
               "nums": ("age",), "flags": (), "text": ("interview_summary",), "where": "kind IS NULL OR kind = 'persona'"},
    "survey": {"table": "survey", "dims": ("segment", "country", "gender", "age_band", "community", "verdict",
                                           "would_click", "objection_type", "assigned_message"),
               "nums": ("interest", "trust", "purchase_ssr", "recommend", "price_cheap", "price_expensive"),
               "flags": ("noticed",), "text": ("reason", "objection", "would_change_mind", "quote")},
    "objections": {"table": "objections", "dims": ("type", "source", "segment", "country", "verdict", "community"),
                   "nums": (), "flags": (), "text": ("text",)},
    "posts": {"table": "posts", "dims": ("platform", "round", "sentiment", "segment", "country", "is_brand"),
              "nums": ("likes", "dislikes", "shares"), "flags": ("is_brand",), "text": ("content",)},
    "comments": {"table": "comments", "dims": ("platform", "round", "sentiment", "segment", "country", "post_id"),
                 "nums": ("likes", "dislikes"), "flags": (), "text": ("content",)},
    "reactions": {"table": "reactions", "dims": ("platform", "kind", "target_type", "round", "segment", "country"),
                  "nums": (), "flags": (), "text": ()},
    "feed": {"table": "feed_sessions", "dims": ("creative_id", "platform", "segment", "country", "reaction",
                                                "exposure", "friction_gate", "model_provider"),
             "nums": ("dwell", "watched_pct"),
             "flags": ("noticed", "stopped", "clicked", "hid", "shared", "saved", "landed", "loaded", "started_form",
                       "converted"),
             "text": ("thought", "comment", "drop_reason")},
    "landing": {"table": "landing_steps", "dims": ("creative_id", "step"), "nums": ("n",), "flags": (), "text": ()},
    "pitch": {"table": "pitch_turns", "dims": ("segment", "country", "turn", "verdict", "objection_type", "moved"),
              "nums": (), "flags": (), "text": ("text",)},
    "focus_group": {"table": "focus_turns", "dims": ("speaker", "segment", "kind", "verdict", "question"),
                    "nums": (), "flags": (), "text": ("text",)},
    "rounds": {"table": "rounds", "dims": ("round",), "nums": ("actions", "active", "posts", "comments", "likes",
                                                               "dislikes", "pos", "neu", "neg"),
               "flags": (), "text": ()},
}
# friendly names the agent (and the intents) may use
ALIASES = {"objection": "objection_type", "objection_type": "objection_type", "message": "assigned_message",
           "age": "age_band", "creative": "creative_id", "community": "community", "type": "type"}
METRICS = ("count", "share", "rate", "mean", "sum")
SPEC_KEYS = {"source", "group_by", "metric", "field", "filters", "top", "quotes", "order"}
MAX_GROUPS, MAX_TOP, MAX_QUOTES, MAX_IN = 2, 50, 5, 50
SECOND_TOP = 10               # values kept of the second group_by field (a chart shows at most 10 series)
VERDICT_ORDER = {"yes": 0, "maybe": 1, "no": 2}


def _column(src: Dict[str, Any], name: Any, kinds: Sequence[str] = ("dims",)) -> str:
    if not isinstance(name, str):
        raise QueryError("Field names must be text.")
    col = name.strip().lower()
    if src["table"] == "objections" and col in ("objection", "objection_type"):
        col = "type"
    else:
        col = ALIASES.get(col, col)
    allowed = [c for k in kinds for c in src[k]]
    if col not in allowed:
        raise QueryError(f"{name!r} is not one of: {', '.join(allowed)}.")
    return col


def _value(v: Any) -> Any:
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)) and math.isfinite(v):
        return v
    if isinstance(v, str) and len(v) <= 200 and not any(ord(c) < 32 for c in v):
        return v.strip()
    raise QueryError("Filter values must be short text, numbers or true/false.")


def _filters(src: Dict[str, Any], filters: Any) -> Tuple[List[str], List[Any]]:
    if filters in (None, {}):
        return [], []
    if not isinstance(filters, dict) or len(filters) > 8:
        raise QueryError("filters must be an object with at most 8 fields.")
    where, params = [], []
    for key, raw in filters.items():
        col = _column(src, key, ("dims", "flags", "nums"))
        if isinstance(raw, dict):
            if set(raw) - {"contains", "min", "max", "not"} or not raw:
                raise QueryError(f"{key}: use a value, a list, or {{contains | min | max | not}}.")
            if "contains" in raw:
                where.append(f"instr(lower(CAST({col} AS TEXT)), lower(?)) > 0")
                params.append(_value(raw["contains"]))
            if "min" in raw:
                where.append(f"{col} >= ?")
                params.append(_value(raw["min"]))
            if "max" in raw:
                where.append(f"{col} <= ?")
                params.append(_value(raw["max"]))
            if "not" in raw:
                vals = raw["not"] if isinstance(raw["not"], list) else [raw["not"]]
                if len(vals) > MAX_IN:
                    raise QueryError(f"{key}: at most {MAX_IN} values.")
                where.append(f"({col} IS NULL OR lower(CAST({col} AS TEXT)) NOT IN ({','.join('?' * len(vals))}))")
                params.extend(str(_value(v)).lower() for v in vals)
        elif isinstance(raw, list):
            if not raw or len(raw) > MAX_IN:
                raise QueryError(f"{key}: give 1 to {MAX_IN} values.")
            where.append(f"lower(CAST({col} AS TEXT)) IN ({','.join('?' * len(raw))})")
            params.extend(str(_value(v)).lower() for v in raw)
        elif raw is None:
            where.append(f"{col} IS NULL")
        else:
            where.append(f"lower(CAST({col} AS TEXT)) = lower(?)")
            params.append(str(_value(raw)))
    return where, params


def normalize(spec: Any) -> Dict[str, Any]:
    """The spec checked and filled with defaults, or QueryError."""
    if not isinstance(spec, dict):
        raise QueryError("Send the question as an object: {source, group_by, metric, filters, top, quotes}.")
    unknown = set(spec) - SPEC_KEYS
    if unknown:
        raise QueryError(f"Unknown fields: {', '.join(sorted(map(str, unknown)))}. Use {', '.join(sorted(SPEC_KEYS))}.")
    source = spec.get("source")
    if source not in SOURCES:
        raise QueryError(f"source must be one of: {', '.join(SOURCES)}.")
    src = SOURCES[source]
    group = spec.get("group_by") or []
    if isinstance(group, str):
        group = [group]
    if not isinstance(group, list) or len(group) > MAX_GROUPS:
        raise QueryError(f"group_by takes up to {MAX_GROUPS} fields.")
    group = [_column(src, g) for g in group]
    metric = spec.get("metric") or ("share" if len(group) == 2 else "count")
    if metric not in METRICS:
        raise QueryError(f"metric must be one of: {', '.join(METRICS)}.")
    field = None
    if metric in ("mean", "sum"):
        field = _column(src, spec.get("field"), ("nums",))
    elif metric == "rate":
        field = _column(src, spec.get("field"), ("flags",))
    elif spec.get("field") is not None:
        raise QueryError(f"metric {metric} takes no field.")
    if metric == "share" and not group:
        raise QueryError("metric share needs group_by.")
    try:
        top = int(spec.get("top") or 12)
        quotes = int(spec.get("quotes") or 0)
    except (TypeError, ValueError):
        raise QueryError("top and quotes must be whole numbers.") from None
    if not 1 <= top <= MAX_TOP or not 0 <= quotes <= MAX_QUOTES:
        raise QueryError(f"top is 1-{MAX_TOP} and quotes 0-{MAX_QUOTES}.")
    if quotes and not src["text"]:
        raise QueryError(f"{source} has no text to quote.")
    order = spec.get("order") or "desc"
    if order not in ("desc", "asc"):
        raise QueryError("order is desc or asc.")
    where, params = _filters(src, spec.get("filters"))
    return {"source": source, "group_by": group, "metric": metric, "field": field, "top": top, "quotes": quotes,
            "order": order, "where": where, "params": params, "filters": spec.get("filters") or {}}


def _label(v: Any) -> str:
    if v is None or v == "":
        return "unknown"
    return str(v)


def run_spec(ix: RunIndex, spec: Any) -> Dict[str, Any]:
    q = normalize(spec)
    src = SOURCES[q["source"]]
    table = src["table"]
    where = list(q["where"]) + ([f"({src['where']})"] if src.get("where") else [])
    if q["metric"] in ("rate", "mean", "sum"):
        where.append(f"{q['field']} IS NOT NULL")
    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    g = q["group_by"]
    sel = ", ".join(g)
    agg = {"count": "COUNT(*)", "share": "COUNT(*)", "rate": f"SUM({q['field']})", "sum": f"SUM({q['field']})",
           "mean": f"AVG({q['field']})"}[q["metric"]]
    extra = f", AVG({q['field']} * {q['field']})" if q["metric"] == "mean" else ""
    with ix.conn() as c:
        total = c.execute(f"SELECT COUNT(*) FROM {table}{wsql}", q["params"]).fetchone()[0]
        in_source = c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if g:
            raw = c.execute(f"SELECT {sel}, COUNT(*), {agg}{extra} FROM {table}{wsql} GROUP BY {sel}", q["params"]).fetchall()
        else:
            raw = c.execute(f"SELECT COUNT(*), {agg}{extra} FROM {table}{wsql}", q["params"]).fetchall()
        rows = []
        first_totals: Dict[Any, int] = {}
        if len(g) == 2:
            for r in raw:
                first_totals[r[0]] = first_totals.get(r[0], 0) + r[2]
        for r in raw:
            keys = list(r[:len(g)])
            n, val = r[len(g)], r[len(g) + 1]
            row: Dict[str, Any] = {"group": [_label(k) for k in keys], "n": n}
            if q["metric"] in ("count", "sum"):
                row["value"] = val
            elif q["metric"] == "share":
                base = first_totals.get(keys[0], 0) if len(g) == 2 else total
                row["value"] = tu.pct(n, base)
                row["low"], row["high"] = tu.wilson(n, base)
                row["of"] = base
            elif q["metric"] == "rate":
                row["value"] = tu.pct(val or 0, n)
                row["low"], row["high"] = tu.wilson(int(val or 0), n)
            else:
                mean, sq = val, r[len(g) + 2]
                sd = math.sqrt(max(0.0, (sq or 0) - (mean or 0) ** 2)) if mean is not None else None
                row["value"] = round(mean, 2) if mean is not None else None
                if sd is not None and n > 1:
                    half = 1.96 * sd / math.sqrt(n)
                    row["low"], row["high"], row["sd"] = round(mean - half, 2), round(mean + half, 2), round(sd, 2)
            rows.append(row)
        rows = _ordered(rows, q)
        quotes = _quotes(c, q, src, wsql) if q["quotes"] and g else {}
        shrunk = None
        if q["source"] == "survey" and len(g) == 2 and g[1] == "verdict" and g[0] not in ("verdict", "would_click"):
            shrunk = group_shrink(c, g[0], wsql, q["params"], ix.meta())
    out = {"source": q["source"], "group_by": g, "metric": q["metric"], "field": q["field"], "filters": q["filters"],
           "total": total, "rows_in_source": in_source, "rows": rows, "chart": chart_for(q, rows)}
    if quotes:
        out["quotes"] = quotes
    if shrunk:
        out["shrink"] = shrunk
    if q["metric"] in ("share", "rate"):
        out["note"] = "Shares within each group, with 95% intervals; the people are simulated."
    return with_incomplete(ix, out, SOURCE_FILES.get(q["source"], ("*",)))


# --------------------------------------------------------------------------------------------------------------
# the dashboard's segment shrink, over every group
# --------------------------------------------------------------------------------------------------------------

SEGMENT_SHRINK = 0.4          # claude_cli/marketing.py SEGMENT_SHRINK_PRIOR, unless the run's survey.json sets its own
CLOSE_CALL_POINTS = 3.0       # marketing.SEGMENT_CLOSE_CALL
DEFAULT_BASIS = "prior: simulated segment gaps run 2-4x larger than real ones (Chen, Zhu & Zheng 2026)"


def shrink_settings(meta: Dict[str, Any]) -> Tuple[float, str]:
    cfg = ((meta.get("survey") or {}).get("shrink") or {}) if isinstance(meta, dict) else {}
    factor = cfg.get("segment_factor")
    # as marketing.py reads it: a missing or zero factor means the 0.4 prior (a factor of 0 would flatten every group)
    factor = float(factor) if isinstance(factor, (int, float)) and 0 < factor <= 1 else SEGMENT_SHRINK
    return factor, str(cfg.get("segment_basis") or DEFAULT_BASIS)


def group_shrink(c, by: str, wsql: str, params: List[Any], meta: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """claude_cli/marketing.segment_shrink on the yes shares of EVERY group of `by` (not only the ones shown), pulled
    toward the yes share of all the answers under the same filters, with the run's own factor and basis from
    survey.json. Each group gets yes_shrunk as a rough point estimate only, with no interval of its own: scaling the
    Wilson bounds by the factor would leave out the noise in the overall share and in the factor itself (about
    0.25-0.5) and read far too narrow. The raw "as simulated" interval and the close-call note carry the uncertainty,
    as in marketing.segment_shrink. `by` is a whitelisted column (normalize())."""
    factor, basis = shrink_settings(meta)
    rows = c.execute(f"SELECT {by} AS k, COUNT(*) AS n, SUM(CASE WHEN verdict = 'yes' THEN 1 ELSE 0 END) AS yes "
                     f"FROM survey{wsql} GROUP BY {by}", params).fetchall()
    total = sum(r["n"] for r in rows)
    if total == 0 or len(rows) < 2:
        return None
    overall = 100.0 * sum(r["yes"] or 0 for r in rows) / total
    groups: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        p = 100.0 * (r["yes"] or 0) / r["n"]
        groups[str(r["k"]) if r["k"] not in (None, "") else "unknown"] = {
            "n": r["n"], "yes": round(p, 1), "yes_shrunk": round(overall + factor * (p - overall), 1)}
    top = sorted(groups.items(), key=lambda kv: -kv[1]["yes"])
    (lead, a), (second, b) = top[0], top[1]
    raw_gap = round(a["yes"] - b["yes"], 1)
    shrunk_gap = round(factor * raw_gap, 1)
    thin = [k for k, g in top[:2] if g["n"] < 10]
    close = shrunk_gap < CLOSE_CALL_POINTS or bool(thin)
    word = {"country": "country", "community": "community"}.get(by, "segment")
    note = ((f"{lead} and {second} are tied as simulated. " if raw_gap <= 0 else
             f"{lead} leads {second} by {raw_gap} points as simulated, about {shrunk_gap} after shrinking by {factor:g}. ")
            + (f"Fewer than 10 people in {' and '.join(thin)}. " if thin else "")
            + (f"Treat the choice of {word} as a close call: check it with real people before targeting."
               if close else "The order is more likely to hold than the size of the gap."))
    return {"by": by, "factor": factor, "basis": basis, "overall_yes": round(overall, 1), "groups": groups,
            "leader": lead, "runner_up": second, "raw_gap": raw_gap, "shrunk_gap": shrunk_gap, "close_call": close,
            "thin_segments": thin, "note": note}


# --------------------------------------------------------------------------------------------------------------
# files the index left out
# --------------------------------------------------------------------------------------------------------------

SURVEY_FILES = ("survey.json", "survey_partial.json", "survey_answers.csv", "config.json")
SOCIAL_FILES = ("posts_*", "comments_*", "actions.json", "feed_story.json", "config.json")
SOURCE_FILES: Dict[str, Tuple[str, ...]] = {
    "people": ("config.json", "profiles_*", "feed_story.json"),
    "survey": SURVEY_FILES,
    "objections": (*SURVEY_FILES, "pitch.json", "feed_test.json"),
    "posts": SOCIAL_FILES, "comments": SOCIAL_FILES, "reactions": ("actions.json", "config.json"),
    "rounds": (*SOCIAL_FILES, "timeline.json"),
    "feed": ("feed_test.json", "config.json"), "landing": ("feed_test.json",),
    "pitch": ("pitch.json", "config.json"), "focus_group": ("focus_group.json",),
    "texts": ("*",),
    # graph patterns
    "influencers": (*SURVEY_FILES, *SOCIAL_FILES),
    "objection_spread": (*SURVEY_FILES, *SOCIAL_FILES, "pitch.json", "feed_test.json"),
    "brand_replies": SOCIAL_FILES,
    "graph": ("*",),
}


def incomplete_for(ix: RunIndex, patterns: Tuple[str, ...]) -> List[Dict[str, Any]]:
    import fnmatch
    left = ix.meta().get("incomplete") or []
    return [f for f in left if isinstance(f, dict) and any(fnmatch.fnmatch(str(f.get("file")), p) for p in patterns)]


def with_incomplete(ix: RunIndex, out: Dict[str, Any], patterns: Tuple[str, ...]) -> Dict[str, Any]:
    """Mark an answer that depends on a file the index had to leave out (too large or unreadable)."""
    missing = incomplete_for(ix, patterns)
    if missing:
        out["incomplete"] = [f["file"] for f in missing]
        out["incomplete_note"] = ("Incomplete: " + ", ".join(f"{f['file']} ({f.get('note') or f.get('status')})" for f in missing)
                                  + " could not be read, so this answer leaves out whatever those files hold.")
    return out


def _ordered(rows: List[Dict[str, Any]], q: Dict[str, Any]) -> List[Dict[str, Any]]:
    g = q["group_by"]
    if not g:
        return rows
    if g[0] == "round" or g[0] in ("turn", "exposure", "question"):
        rows.sort(key=lambda r: (_num(r["group"][0]), r["group"][1:]))
        return rows
    if len(g) == 2:
        totals: Dict[str, int] = {}
        for r in rows:
            totals[r["group"][0]] = totals.get(r["group"][0], 0) + r["n"]
        keep = sorted(totals, key=lambda k: -totals[k])[: q["top"]]
        rows = [r for r in rows if r["group"][0] in keep]
        # the second field is capped too: its SECOND_TOP values with the most rows across the kept groups
        seconds: Dict[str, int] = {}
        for r in rows:
            seconds[r["group"][1]] = seconds.get(r["group"][1], 0) + r["n"]
        if len(seconds) > SECOND_TOP:
            kept2 = set(sorted(seconds, key=lambda k: -seconds[k])[:SECOND_TOP])
            rows = [r for r in rows if r["group"][1] in kept2]
        rows.sort(key=lambda r: (keep.index(r["group"][0]), VERDICT_ORDER.get(r["group"][1], 9), -r["n"]))
        return rows
    if g[0] in ("verdict", "would_click"):
        rows.sort(key=lambda r: VERDICT_ORDER.get(r["group"][0], 9))
        return rows
    key = (lambda r: r["value"] if r.get("value") is not None else -1) if q["metric"] in ("mean", "rate") else (lambda r: r["n"])
    rows.sort(key=key, reverse=q["order"] == "desc")
    return rows[: q["top"]]


def _num(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("inf")


def _quotes(c, q: Dict[str, Any], src: Dict[str, Any], wsql: str) -> Dict[str, List[Dict[str, Any]]]:
    """Up to `quotes` sayings per first-level group: one per person, longest informative first."""
    col = src["text"][0]
    if q["source"] == "survey":
        col = "objection" if (q["group_by"][0] == "objection_type" or "objection_type" in q["filters"]) else "reason"
    g0 = q["group_by"][0]
    has_name = q["source"] in ("survey", "feed", "pitch")
    cols = f"{g0}, {col}" + (", name" if has_name else "") + (", segment" if "segment" in src["dims"] else "")
    cond = f"{col} IS NOT NULL AND length({col}) > 12"
    sql = f"SELECT {cols} FROM {src['table']}{wsql}{' AND ' if wsql else ' WHERE '}{cond} ORDER BY length({col}) DESC LIMIT 4000"
    out: Dict[str, List[Dict[str, Any]]] = {}
    seen: Dict[str, set] = {}
    for r in c.execute(sql, q["params"]).fetchall():
        k = _label(r[0])
        lst = out.setdefault(k, [])
        if len(lst) >= q["quotes"]:
            continue
        text = tu.short(r[1], 240)
        if text in seen.setdefault(k, set()):
            continue
        seen[k].add(text)
        item = {"text": text}
        i = 2
        if has_name:
            item["name"] = r[i]
            i += 1
        if "segment" in src["dims"] and len(r) > i:
            item["segment"] = r[i]
        lst.append(item)
    return out


# --------------------------------------------------------------------------------------------------------------
# charts
# --------------------------------------------------------------------------------------------------------------

AXIS = {"segment": "Segment", "country": "Country", "verdict": "Verdict", "round": "Round", "objection_type": "Objection",
        "type": "Objection", "platform": "Platform", "creative_id": "Creative", "community": "Community",
        "gender": "Gender", "age_band": "Age", "sentiment": "Sentiment", "kind": "Kind", "step": "Step",
        "source": "Source", "assigned_message": "Message", "would_click": "Would click", "turn": "Turn"}


def _pretty(col: str, v: str) -> str:
    if col in ("objection_type", "type") and v in tu.OBJECTION_LABELS:
        return tu.label(v)
    if col == "assigned_message" and v.isdigit():
        return f"Message #{int(v) + 1}"
    if col in ("verdict", "would_click", "sentiment"):
        return {"pos": "Positive", "neg": "Negative", "neu": "Neutral"}.get(v, v.capitalize())
    return v


def chart_for(q: Dict[str, Any], rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    g = q["group_by"]
    if not g or not rows:
        return None
    unit = "%" if q["metric"] in ("share", "rate") else ""
    title = {"count": "Count", "share": "Share", "rate": f"{(q['field'] or '').replace('_', ' ').capitalize()} rate",
             "mean": f"Average {(q['field'] or '').replace('_', ' ')}", "sum": f"Total {(q['field'] or '').replace('_', ' ')}"}[q["metric"]]
    title += " by " + " and ".join(AXIS.get(x, x).lower() for x in g)
    if len(g) == 1:
        x = [_pretty(g[0], r["group"][0]) for r in rows]
        data = [r.get("value") if r.get("value") is not None else r["n"] for r in rows]
        spec = {"type": "line" if g[0] == "round" else "bar", "title": title, "x": x, "x_label": AXIS.get(g[0], g[0]),
                "series": [{"name": title, "data": data}], "unit": unit}
        if any("low" in r for r in rows):
            spec["margins"] = [[r.get("low"), r.get("high")] for r in rows]
        return spec
    xs: List[str] = []
    for r in rows:
        if r["group"][0] not in xs:
            xs.append(r["group"][0])
    names: List[str] = []
    for r in rows:
        if r["group"][1] not in names:
            names.append(r["group"][1])
    if g[1] in ("verdict", "would_click"):
        names.sort(key=lambda v: VERDICT_ORDER.get(v, 9))
    cell = {(r["group"][0], r["group"][1]): (r.get("value") if r.get("value") is not None else r["n"]) for r in rows}
    series = [{"name": _pretty(g[1], n), "key": n, "data": [cell.get((x, n), 0) for x in xs]} for n in names[:10]]
    return {"type": "line" if g[0] == "round" else "stacked_bar", "title": title,
            "x": [_pretty(g[0], x) for x in xs], "x_label": AXIS.get(g[0], g[0]), "series": series, "unit": unit}


# --------------------------------------------------------------------------------------------------------------
# full-text search (FTS5), with an optional semantic re-rank
# --------------------------------------------------------------------------------------------------------------

TEXT_FILTERS = ("source", "segment", "country", "verdict", "objection_type", "round", "agent_id")
_WORD = re.compile(r"[\w$₹'-]+", re.UNICODE)
SOURCE_LABELS = {"survey": "Survey answer", "survey_objection": "Main objection", "survey_change_mind": "What would change their mind",
                 "survey_quote": "Survey quote", "pitch": "Reply to the pitch", "focus_group": "Focus group",
                 "post": "Post", "comment": "Comment", "feed_thought": "Thought in the feed", "feed_comment": "Comment on an ad",
                 "landing_drop": "Why they left the page", "landing_thought": "Thought on the page"}


def fts_query(text: str) -> Tuple[str, List[str]]:
    """A safe FTS5 query (quoted words joined by OR, topic synonyms added) and the objection topics it names."""
    words = [w.strip("'-").lower() for w in _WORD.findall(str(text or ""))]
    words = [w for w in words if w and (len(w) > 2 or w in ("$", "₹")) and w not in tu.STOP]
    topics = []
    for t, syn in tu.TOPIC_WORDS.items():
        if any(w == t or w in syn or (len(w) > 3 and any(s.strip() == w for s in syn)) for w in words):
            topics.append(t)
    terms = list(dict.fromkeys(words))
    for t in topics:
        terms += [s.strip() for s in tu.TOPIC_WORDS[t] if re.fullmatch(r"[a-z][a-z-]{2,}", s.strip())][:14]
    terms = [re.sub(r"[^\w-]", "", w) for w in dict.fromkeys(terms)]
    terms = [w for w in terms if w and not w.startswith("-")][:40]
    return " OR ".join(f'"{w}"*' for w in terms), topics


def run_search(ix: RunIndex, text: str, filters: Optional[Dict[str, Any]] = None, *, semantic: bool = False,
               limit: int = 20) -> Dict[str, Any]:
    if not isinstance(text, str) or not text.strip() or len(text) > 400:
        raise QueryError("Search for 1 to 400 characters of text.")
    if limit in (None, ""):
        limit = 20
    if isinstance(limit, bool) or not isinstance(limit, (int, float, str)):
        raise QueryError("limit must be a whole number.")
    try:
        limit = max(1, min(int(limit), 50))
    except ValueError:
        raise QueryError("limit must be a whole number.") from None
    src = {"table": "texts", "dims": TEXT_FILTERS, "flags": (), "nums": ()}
    where, params = _filters(src, filters or {})
    match, topics = fts_query(text)
    if not match and not topics:
        raise QueryError("Give at least one word to search for.")
    # filter columns exist only in texts (texts_fts has just `text`), so the bare names are unambiguous in the join
    wsql = (" AND " + " AND ".join(where)) if where else ""
    hits: Dict[int, Dict[str, Any]] = {}
    with ix.conn() as c:
        if match:
            sql = ("SELECT t.*, bm25(texts_fts) AS score FROM texts_fts JOIN texts t ON t.id = texts_fts.rowid "
                   f"WHERE texts_fts MATCH ?{wsql} ORDER BY score LIMIT 400")
            for r in c.execute(sql, [match, *params]).fetchall():
                hits[r["id"]] = {**dict(r), "how": "words"}
        if topics:
            marks = ",".join("?" * len(topics))
            sql = f"SELECT t.*, 0.0 AS score FROM texts t WHERE t.objection_type IN ({marks}){wsql} LIMIT 400"
            for r in c.execute(sql, [*topics, *params]).fetchall():
                hits.setdefault(r["id"], {**dict(r), "how": "objection type", "score": 1.0})
        total_words = len(hits)
    ranked = sorted(hits.values(), key=lambda h: (h["how"] != "words", h["score"]))
    method = "fts5"
    if semantic and ranked:
        reranked = _semantic(text, ranked[:200])
        if reranked is not None:
            ranked, method = reranked + ranked[200:], "fts5+embeddings"
        else:
            method = "fts5 (the local embedding model is not on this computer, so no re-rank)"
    by_segment: Dict[str, int] = {}
    by_source: Dict[str, int] = {}
    for h in ranked:
        by_segment[h.get("segment") or "unknown"] = by_segment.get(h.get("segment") or "unknown", 0) + 1
        by_source[h["source"]] = by_source.get(h["source"], 0) + 1
    seen, out = set(), []
    for h in ranked:
        key = (h.get("agent_id"), tu.short(h["text"], 80))
        if key in seen:
            continue
        seen.add(key)
        out.append({"text": tu.short(h["text"], 320), "source": SOURCE_LABELS.get(h["source"], h["source"]),
                    "name": h.get("name"), "segment": h.get("segment"), "country": h.get("country"),
                    "verdict": h.get("verdict"), "objection": h.get("objection_type"), "round": h.get("round"),
                    "agent_id": h.get("agent_id")})
        if len(out) >= limit:
            break
    segs = sorted(by_segment.items(), key=lambda kv: -kv[1])[:10]
    chart = {"type": "bar", "title": "Matching sayings by segment", "x": [k for k, _ in segs], "x_label": "Segment",
             "series": [{"name": "Sayings", "data": [v for _, v in segs]}], "unit": ""} if len(segs) > 1 else None
    return with_incomplete(ix, {"query": text, "matched": total_words, "topics": topics, "method": method, "hits": out,
                                "by_source": {SOURCE_LABELS.get(k, k): v for k, v in sorted(by_source.items(), key=lambda kv: -kv[1])},
                                "by_segment": dict(segs), "chart": chart}, SOURCE_FILES["texts"])


def model_on_disk(emb: Any) -> bool:
    """True when the embedder's model is loaded or its files sit in its cache folder. fastembed would otherwise
    download about 220 MB on first use, on the request thread; a search never does that."""
    if getattr(emb, "_model", None) is not None:
        return True
    if getattr(emb, "_failed", False):
        return False
    folder = getattr(emb, "cache_dir", None)
    name = str(getattr(emb, "model_name", "") or "").split("/")[-1].lower()
    if not folder or not name or not os.path.isdir(folder):
        return False
    base = str(folder).rstrip(os.sep).count(os.sep)
    for root, dirs, _files in os.walk(folder):
        for d in dirs:
            if name in d.lower() and _complete_model(os.path.join(root, d)):
                return True
        if root.count(os.sep) - base >= 2:        # the model folder sits near the top of the cache
            dirs[:] = []
    return False


def _complete_model(folder: str) -> bool:
    """A finished download: a non-empty .onnx file somewhere in the model folder, and no half-written file left by an
    interrupted one (Hugging Face writes *.incomplete, fastembed's tar fallback leaves *.tar.gz or *.part)."""
    onnx = False
    for root, _dirs, files in os.walk(folder):
        for f in files:
            low = f.lower()
            if low.endswith((".incomplete", ".part", ".tmp", ".tar.gz", ".lock")):
                return False
            if low.endswith(".onnx"):
                try:
                    onnx = onnx or os.path.getsize(os.path.join(root, f)) > 0
                except OSError:
                    pass
    return onnx


def _semantic(text: str, hits: List[Dict[str, Any]]) -> Optional[List[Dict[str, Any]]]:
    """Re-rank candidates by cosine similarity with the local multilingual embedder (app/utils/embeddings.py), fused
    with the FTS order by reciprocal rank fusion. None when embeddings are unavailable (the CLI, no fastembed, or the
    model not downloaded yet: it is never fetched from here)."""
    try:
        from ...utils.embeddings import cosine_rank, get_default_embedder, reciprocal_rank_fusion  # type: ignore
    except (ImportError, ValueError):
        return None
    emb = get_default_embedder()
    if emb is None or not model_on_disk(emb):
        return None
    vecs = emb.embed([h["text"][:500] for h in hits])
    qv = emb.embed([text], query=True)
    if not vecs or not qv:
        return None
    by_cos = [i for i, _ in cosine_rank(qv[0], vecs, top_k=len(hits))]
    fused = reciprocal_rank_fusion([list(range(len(hits))), by_cos])
    return [hits[i] for i, _ in fused]


# --------------------------------------------------------------------------------------------------------------
# module API
# --------------------------------------------------------------------------------------------------------------

def query(run_dir: Path, spec: Any) -> Dict[str, Any]:
    return run_spec(open_index(run_dir), spec)


def search(run_dir: Path, text: str, filters: Optional[Dict[str, Any]] = None, semantic: bool = False,
           limit: int = 20) -> Dict[str, Any]:
    return run_search(open_index(run_dir), text, filters, semantic=semantic, limit=limit)
