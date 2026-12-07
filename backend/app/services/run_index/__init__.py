"""Run index: a local, queryable SQLite index and property graph of one saved run, built from its files with no model
call. Stdlib only, so the CLI and the MCP server can load it without the Flask app.

API (every function takes a run folder path; the caller checks access first, e.g. ``api.runs._run_dir(name)``):

    open_index(run_dir, max_stale_s=0) -> RunIndex       build or reuse the index (store.py: where, when, locking)
    results_summary(run_dir) -> dict                     headline counts, verdicts with margins, objections, reasons,
                                                         minds changed, sentiment over rounds, feed and landing,
                                                         saved reports, a decision only when the data supports one
    query(run_dir, spec) -> dict                         a structured question_spec (query.py); never raw SQL
    search(run_dir, text, filters=None, semantic=False)  full-text search over everything people said (FTS5)
    graph(run_dir, start=..., relation=..., depth=...)   neighbourhoods and named paths over nodes/edges (graph.py)
    compare(run_a, run_b) -> dict                        two runs side by side from their indexes
    answer(run_dir, text, runs=...) -> dict | None       a plain request ("who said no and why") answered with no
                                                         model call, or None when the words are not understood

Each result carries ``chart`` (or ``charts``): {type: bar|stacked_bar|line|funnel, title, x, series:[{name, data}],
unit, margins?, note?} which the workspace renders with ECharts (components/workspace/results/RunIndexChart.vue).

Tables (schema.py): people, communities, memberships, survey, messages, objections, posts, comments, reactions,
rounds, creatives, feed_sessions, landing_steps, pitch_turns, focus_turns, reports, texts (+ texts_fts), meta,
sources, and the graph: nodes(id, type, label, props) and edges(src, dst, type, props, weight).

For other services (e.g. the advisor): ``from app.services import run_index`` then
``run_index.results_summary(path)`` or ``with run_index.open_index(path).conn() as c: c.execute(...)`` for read-only
SQL of your own. Every number comes from simulated people; report shares with their margins.
"""
from __future__ import annotations

from .store import IndexBuildFailed, IndexBusy, RunIndex, index_dir, index_path, open_index, prune  # noqa: F401
from .results import compare, results_summary  # noqa: F401
from .query import query, search, QueryError  # noqa: F401
from .graph import graph  # noqa: F401
from .intents import answer, match  # noqa: F401
