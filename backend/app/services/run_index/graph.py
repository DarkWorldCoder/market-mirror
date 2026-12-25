"""The run's property graph, queried with recursive CTEs in the same SQLite file.

Nodes: person, segment, community, country, post, comment, objection, message (and the offer), creative, report and
entity (the market map from the brief). Edges: belongs_to (person -> segment or community), lives_in, follows,
posted (person -> post or comment), replied_to (comment -> post), liked / disliked / reposted / quoted, raised
(person -> objection), mentions (post or comment -> objection), saw / clicked (person -> creative or message),
said_yes_to / said_maybe_to / said_no_to (person -> message or offer), reposts / quotes (post -> post), related
(entity -> entity).

Why SQLite and not Neo4j (or another graph server): MarketMirror is local-first and its default memory needs no
extra service (CLAUDE.md section 6). The questions asked here are short, bounded walks (two or three hops from a
group of people) over a few hundred thousand edges at most, which a recursive CTE over two indexed tables answers in
milliseconds. A graph server would add a process, a port, a password, a second copy of the data to keep in step and
an install step, for traversals this size does not need. The index file is also the unit of caching: one file per run,
rebuilt when the run's files change, readable by the CLI and the MCP server without the app.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import textutil as tu
from .query import SOURCE_FILES, QueryError, with_incomplete
from .store import RunIndex, open_index

EDGE_TYPES = ("belongs_to", "lives_in", "follows", "posted", "replied_to", "liked", "disliked", "reposted", "quoted",
              "raised", "mentions", "saw", "clicked", "said_yes_to", "said_maybe_to", "said_no_to", "reposts", "quotes",
              "related")
NODE_TYPES = ("person", "segment", "community", "country", "post", "comment", "objection", "message", "creative",
              "report", "entity")
PATTERNS = ("neighbourhood", "influencers", "objection_spread", "brand_replies", "path")
MAX_DEPTH, MAX_ROWS, WALK_CAP = 3, 200, 60000
NODE_ID = re.compile(r"^[a-z_]+:.{1,200}$", re.S)


def whole(value: Any, field: str, default: int, lo: int, hi: int) -> int:
    """A bounded whole number from a caller's value, or QueryError (never a 500 for "abc" or a list)."""
    if value in (None, ""):
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise QueryError(f"{field} must be a whole number.")
    try:
        n = int(value)
    except ValueError:
        raise QueryError(f"{field} must be a whole number.") from None
    return max(lo, min(n, hi))


def _props(raw: Optional[str]) -> Dict[str, Any]:
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {}


def resolve(c, start: Any) -> List[str]:
    """Node ids for a start: an exact id ("segment:India parents", "objection:price", "person:7"), the brand, an
    objection or verdict word, or a label to match (case-insensitive, contained)."""
    if not isinstance(start, str) or not start.strip() or len(start) > 200:
        raise QueryError("start must be a node id like person:7, segment:<name>, objection:price, or a name to find.")
    s = start.strip()
    if NODE_ID.match(s) and c.execute("SELECT 1 FROM nodes WHERE id = ?", (s,)).fetchone():
        return [s]
    low = s.lower()
    if low in ("brand", "the brand"):
        rows = c.execute("SELECT DISTINCT 'person:' || agent_id FROM posts WHERE is_brand = 1 AND agent_id IS NOT NULL").fetchall()
        return [r[0] for r in rows]
    if low in tu.OBJECTION_LABELS:
        return [f"objection:{low}"]
    if ":" in s:
        kind, _, rest = s.partition(":")
        if kind in NODE_TYPES:
            rows = c.execute("SELECT id FROM nodes WHERE type = ? AND instr(lower(label), lower(?)) > 0 ORDER BY length(label) LIMIT 50",
                             (kind, rest.strip())).fetchall()
            return [r[0] for r in rows]
    rows = c.execute("SELECT id FROM nodes WHERE type IN ('segment','community','country','objection','creative','message') "
                     "AND instr(lower(label), lower(?)) > 0 ORDER BY length(label) LIMIT 20", (s,)).fetchall()
    return [r[0] for r in rows]


def neighbourhood(c, start: Any, relation: str = "any", depth: int = 2, direction: str = "out",
                  limit: int = 40) -> Dict[str, Any]:
    ids = resolve(c, start)
    if not ids:
        return {"start": start, "found": False, "note": "Nothing in this run matches that start."}
    if relation != "any" and relation not in EDGE_TYPES:
        raise QueryError(f"relation is any or one of: {', '.join(EDGE_TYPES)}.")
    if direction not in ("out", "in", "both"):
        raise QueryError("direction is out, in or both.")
    depth = whole(depth, "depth", 1, 1, MAX_DEPTH)
    limit = whole(limit, "limit", 40, 1, MAX_ROWS)
    rel = "" if relation == "any" else " AND e.type = ?"
    rel_params = [] if relation == "any" else [relation]
    steps = []
    if direction in ("out", "both"):
        steps.append(f"SELECT e.dst, w.depth + 1, e.type FROM walk w JOIN edges e ON e.src = w.node WHERE w.depth < ?{rel}")
    if direction in ("in", "both"):
        steps.append(f"SELECT e.src, w.depth + 1, e.type FROM walk w JOIN edges e ON e.dst = w.node WHERE w.depth < ?{rel}")
    seeds = " UNION ".join("SELECT ?, 0, NULL" for _ in ids)
    sql = (f"WITH RECURSIVE walk(node, depth, via) AS ({seeds} UNION {' UNION '.join(steps)} LIMIT {WALK_CAP}) "
           "SELECT w.node, MIN(w.depth) AS depth, COUNT(*) AS paths, GROUP_CONCAT(DISTINCT w.via) AS via, n.type, n.label, n.props "
           "FROM walk w LEFT JOIN nodes n ON n.id = w.node WHERE w.depth > 0 GROUP BY w.node")
    params: List[Any] = list(ids)
    for _ in steps:
        params += [depth, *rel_params]
    rows = c.execute(sql, params).fetchall()
    capped = len(ids) + sum(r["paths"] for r in rows) >= WALK_CAP
    by_type: Dict[str, int] = {}
    for r in rows:
        by_type[r["type"] or "unknown"] = by_type.get(r["type"] or "unknown", 0) + 1
    top = sorted(rows, key=lambda r: (r["depth"], -r["paths"]))[:limit]
    chart = {"type": "bar", "title": "What it connects to, by kind", "x": list(by_type), "x_label": "Kind",
             "series": [{"name": "Nodes", "data": list(by_type.values())}], "unit": ""} if len(by_type) > 1 else None
    return {"start": ids[:10], "relation": relation, "direction": direction, "depth": depth, "reached": len(rows),
            "by_type": by_type, "chart": chart,
            "nodes": [{"id": r["node"], "type": r["type"], "label": r["label"], "depth": r["depth"], "paths": r["paths"],
                       "via": (r["via"] or "").split(",")[:4], **{k: v for k, v in _props(r["props"]).items() if k in
                                                                ("segment", "country", "platform", "round", "sentiment", "kind")}}
                      for r in top],
            "capped": capped,
            **({"note": f"The walk stopped after {WALK_CAP:,} steps, so these counts are a lower bound; start from "
                        "something narrower or use depth 1."} if capped else {})}


def influencers(c, verdict: str = "no", depth: int = 2, limit: int = 12) -> Dict[str, Any]:
    """Who the people with a verdict (say, the no-voters) read and reacted to: the authors of the posts and comments
    they liked, disliked, reposted or replied under, and the people they follow, ranked by how many of them each one
    reached. Influence here means exposure in the simulated feed, not proven persuasion."""
    if verdict not in ("yes", "maybe", "no"):
        raise QueryError("verdict is yes, maybe or no.")
    whole(depth, "depth", 2, 1, 2)            # kept for the API; the paths below are always one or two hops
    limit = whole(limit, "limit", 12, 1, 50)
    # one hop (liked, disliked, reposted, quoted, followed) and the two-hop reply (posted a comment -> replied_to a
    # post), joined and grouped exactly: no walk, so no row cap can cut the ranking short
    sql = ("WITH voters AS (SELECT DISTINCT 'person:' || agent_id AS v FROM survey WHERE verdict = ? AND agent_id IS NOT NULL),"
           " touch AS ("
           "  SELECT e.src AS v, e.dst AS node FROM edges e JOIN voters ON voters.v = e.src"
           "   WHERE e.type IN ('liked', 'disliked', 'reposted', 'quoted', 'follows')"
           "  UNION ALL SELECT e.src, r.dst FROM edges e JOIN voters ON voters.v = e.src"
           "   JOIN edges r ON r.src = e.dst AND r.type = 'replied_to' WHERE e.type = 'posted' AND e.dst LIKE 'comment:%'),"
           " authors AS ("
           "  SELECT a.src AS author, t.v FROM touch t JOIN edges a ON a.dst = t.node AND a.type = 'posted'"
           "   WHERE t.node NOT LIKE 'person:%'"
           "  UNION ALL SELECT t.node, t.v FROM touch t WHERE t.node LIKE 'person:%')"
           " SELECT author, COUNT(DISTINCT v) AS reached, COUNT(*) AS touches FROM authors WHERE author != v"
           " GROUP BY author ORDER BY reached DESC, touches DESC LIMIT ?")
    voters = c.execute("SELECT COUNT(*) FROM survey WHERE verdict = ?", (verdict,)).fetchone()[0]
    rows = c.execute(sql, (verdict, limit)).fetchall()
    out = []
    for r in rows:
        aid = int(r["author"].split(":", 1)[1]) if r["author"].startswith("person:") else None
        p = c.execute("SELECT p.name, p.segment, p.country, p.kind, s.verdict FROM people p LEFT JOIN survey s "
                      "ON s.agent_id = p.agent_id WHERE p.agent_id = ?", (aid,)).fetchone() if aid is not None else None
        said = c.execute("SELECT content FROM comments WHERE agent_id = ? AND content IS NOT NULL ORDER BY likes DESC, "
                         "length(content) DESC LIMIT 1", (aid,)).fetchone() if aid is not None else None
        said = said or (c.execute("SELECT content FROM posts WHERE agent_id = ? AND content IS NOT NULL LIMIT 1", (aid,)).fetchone()
                        if aid is not None else None)
        out.append({"id": r["author"], "name": p["name"] if p else None, "segment": p["segment"] if p else None,
                    "country": p["country"] if p else None, "kind": p["kind"] if p else None,
                    "their_verdict": p["verdict"] if p else None, "reached": r["reached"],
                    "share_of_voters": tu.pct(r["reached"], voters), "touches": r["touches"],
                    "said": tu.short(said[0], 220) if said else None})
    chart = {"type": "bar", "title": f"Who the {verdict}-voters read and reacted to",
             "x": [o["name"] or o["id"] for o in out], "x_label": "Author",
             "series": [{"name": f"{verdict}-voters reached", "data": [o["reached"] for o in out]}], "unit": ""} if out else None
    note = ("Exposure inside the simulated feed (likes, replies, reposts and follows), not proof that anyone changed "
            "a mind.")
    if not out:
        note = ("Nobody with that verdict reacted to posts, replied or followed anyone in the social rounds, so there is "
                "no path to follow." if voters else "No one gave that verdict in the survey.")
    return {"pattern": "influencers", "verdict": verdict, "voters": voters, "influencers": out, "chart": chart, "note": note}


def objection_spread(c, objection: str = "price") -> Dict[str, Any]:
    """Which communities carried an objection: members who raised it (survey, pitch, landing), posts and comments by
    members that mention it, and the likes and reposts those got."""
    if not isinstance(objection, str) or len(objection) > 80:
        raise QueryError(f"objection is one of: {', '.join(tu.OBJECTION_LABELS)}.")
    kind = objection if objection in tu.OBJECTION_LABELS else tu.objection_type(None, objection)
    if not kind:
        raise QueryError(f"objection is one of: {', '.join(tu.OBJECTION_LABELS)}.")
    oid = f"objection:{kind}"
    sql = ("WITH members AS (SELECT src AS person, dst AS community FROM edges WHERE type = 'belongs_to' AND dst LIKE 'community:%'),"
           " raised AS (SELECT DISTINCT src AS person FROM edges WHERE type = 'raised' AND dst = ?),"
           " content AS (SELECT src AS content FROM edges WHERE type = 'mentions' AND dst = ?),"
           " written AS (SELECT p.src AS person, p.dst AS content FROM edges p JOIN content ON content.content = p.dst WHERE p.type = 'posted'),"
           " engaged AS (SELECT r.dst AS content, COUNT(*) AS n FROM edges r JOIN content ON content.content = r.dst"
           "  WHERE r.type IN ('liked', 'reposted', 'quoted') GROUP BY r.dst)"
           " SELECT m.community, COUNT(DISTINCT m.person) AS members, COUNT(DISTINCT raised.person) AS raised,"
           "  COUNT(DISTINCT written.content) AS wrote,"
           "  (SELECT COALESCE(SUM(e2.n), 0) FROM written w2 JOIN members m2 ON m2.person = w2.person AND m2.community = m.community"
           "    JOIN engaged e2 ON e2.content = w2.content) AS reactions"
           " FROM members m LEFT JOIN raised ON raised.person = m.person LEFT JOIN written ON written.person = m.person"
           " GROUP BY m.community ORDER BY raised DESC")
    rows = c.execute(sql, (oid, oid)).fetchall()
    out = []
    for r in rows:
        lo, hi = tu.wilson(r["raised"], r["members"])
        out.append({"community": r["community"].split(":", 1)[1], "members": r["members"], "raised": r["raised"],
                    "share": tu.pct(r["raised"], r["members"]), "low": lo, "high": hi, "posts_and_comments": r["wrote"],
                    "reactions_to_them": r["reactions"]})
    total = c.execute("SELECT COUNT(DISTINCT src) FROM edges WHERE type = 'raised' AND dst = ?", (oid,)).fetchone()[0]
    outside = c.execute("SELECT COUNT(DISTINCT e.src) FROM edges e WHERE e.type = 'raised' AND e.dst = ? AND NOT EXISTS ("
                        "SELECT 1 FROM edges b WHERE b.src = e.src AND b.type = 'belongs_to' AND b.dst LIKE 'community:%')",
                        (oid,)).fetchone()[0]
    chart = {"type": "bar", "title": f"Share of each community that raised {tu.label(kind).lower()}",
             "x": [o["community"] for o in out], "x_label": "Community",
             "series": [{"name": "Raised it", "data": [o["share"] for o in out]}], "unit": "%",
             "margins": [[o["low"], o["high"]] for o in out]} if out else None
    note = None if out else "This run saved no communities, so the objection cannot be traced through them."
    return {"pattern": "objection_spread", "objection": kind, "label": tu.label(kind), "raised_total": total,
            "raised_outside_communities": outside, "communities": out, "chart": chart, "note": note}


def brand_replies(c) -> Dict[str, Any]:
    """Replies under the brand's posts, by the repliers' segment and the replies' sentiment (post <- replied_to <-
    comment <- posted <- person -> belongs_to -> segment)."""
    sql = ("SELECT COALESCE(seg.label, 'unknown') AS segment, n.props AS props, COUNT(*) AS n FROM edges r"
           " JOIN nodes post ON post.id = r.dst AND post.type = 'post'"
           " JOIN edges w ON w.dst = r.src AND w.type = 'posted'"
           " LEFT JOIN edges b ON b.src = w.src AND b.type = 'belongs_to' AND b.dst LIKE 'segment:%'"
           " LEFT JOIN nodes seg ON seg.id = b.dst"
           " JOIN nodes n ON n.id = r.src"
           " WHERE r.type = 'replied_to' AND post.id IN (SELECT 'post:' || platform || ':' || post_id FROM posts WHERE is_brand = 1)"
           " GROUP BY segment, n.props")
    cells: Dict[Tuple[str, str], int] = {}
    for r in c.execute(sql).fetchall():
        sent = _props(r["props"]).get("sentiment") or "neu"
        cells[(r["segment"], sent)] = cells.get((r["segment"], sent), 0) + r["n"]
    segs: Dict[str, int] = {}
    for (s, _), n in cells.items():
        segs[s] = segs.get(s, 0) + n
    order = sorted(segs, key=lambda s: -segs[s])
    rows = [{"segment": s, "replies": segs[s], "positive": cells.get((s, "pos"), 0), "neutral": cells.get((s, "neu"), 0),
             "negative": cells.get((s, "neg"), 0)} for s in order]
    posts = c.execute("SELECT COUNT(*) FROM posts WHERE is_brand = 1").fetchone()[0]
    chart = {"type": "stacked_bar", "title": "Replies under the brand's posts by segment", "x": order, "x_label": "Segment",
             "series": [{"name": label, "key": key, "data": [cells.get((s, key), 0) for s in order]}
                        for key, label in (("pos", "Positive"), ("neu", "Neutral"), ("neg", "Negative"))], "unit": ""} if rows else None
    note = None if rows else ("The brand posted, but nobody replied." if posts else "This run saved no brand posts.")
    return {"pattern": "brand_replies", "brand_posts": posts, "replies": sum(segs.values()), "by_segment": rows,
            "chart": chart, "note": note}


def path(c, start: Any, target: Any, depth: int = 4) -> Dict[str, Any]:
    """The shortest chain of edges (either direction) from one node to another, up to 4 hops."""
    a, b = resolve(c, start), resolve(c, target)
    if not a or not b:
        return {"pattern": "path", "found": False, "note": "One of the two ends is not in this run."}
    depth = whole(depth, "depth", 4, 1, 4)
    sql = ("WITH RECURSIVE walk(node, depth, trail) AS (SELECT ?, 0, ?"
           " UNION SELECT CASE WHEN e.src = w.node THEN e.dst ELSE e.src END, w.depth + 1,"
           "  w.trail || '|' || e.type || '|' || CASE WHEN e.src = w.node THEN e.dst ELSE e.src END"
           " FROM walk w JOIN edges e ON (e.src = w.node OR e.dst = w.node) WHERE w.depth < ?"
           "  AND instr('|' || w.trail || '|', '|' || CASE WHEN e.src = w.node THEN e.dst ELSE e.src END || '|') = 0 LIMIT ?)"
           " SELECT trail, depth FROM walk WHERE node = ? ORDER BY depth LIMIT 1")
    row = c.execute(sql, (a[0], a[0], depth, WALK_CAP, b[0])).fetchone()
    if not row:
        return {"pattern": "path", "found": False, "from": a[0], "to": b[0],
                "note": f"No chain within {depth} steps (the search also stops after {WALK_CAP:,} steps)."}
    parts = row["trail"].split("|")
    steps = []
    for i in range(0, len(parts) - 2, 2):
        steps.append({"from": parts[i], "edge": parts[i + 1], "to": parts[i + 2]})
    labels = {r["id"]: r["label"] for r in c.execute(
        f"SELECT id, label FROM nodes WHERE id IN ({','.join('?' * len(parts[::2]))})", parts[::2]).fetchall()}
    for s in steps:
        s["from_label"], s["to_label"] = labels.get(s["from"]), labels.get(s["to"])
    return {"pattern": "path", "found": True, "from": a[0], "to": b[0], "hops": row["depth"], "steps": steps}


def run_graph(ix: RunIndex, start: Any = None, relation: str = "any", depth: int = 2, *, pattern: str = "neighbourhood",
              direction: str = "out", verdict: str = "no", objection: str = "price", target: Any = None,
              limit: int = 40) -> Dict[str, Any]:
    if pattern not in PATTERNS:
        raise QueryError(f"pattern is one of: {', '.join(PATTERNS)}.")
    with ix.conn() as c:
        if pattern == "influencers":
            out = influencers(c, verdict, depth, limit)
        elif pattern == "objection_spread":
            out = objection_spread(c, objection)
        elif pattern == "brand_replies":
            out = brand_replies(c)
        elif pattern == "path":
            out = path(c, start, target, depth)
        else:
            out = neighbourhood(c, start, relation, depth, direction, limit)
    return with_incomplete(ix, out, SOURCE_FILES.get(pattern, SOURCE_FILES["graph"]))


def graph(run_dir: Path, start: Any = None, relation: str = "any", depth: int = 2, **kw: Any) -> Dict[str, Any]:
    return run_graph(open_index(run_dir), start, relation, depth, **kw)
