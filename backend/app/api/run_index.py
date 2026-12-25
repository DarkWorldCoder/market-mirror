"""Read-only run index endpoints: results that always exist, structured queries, full-text search and the graph.

Same access as the other run endpoints (api/runs.py): a viewer of the workspace, and only runs in its run index
(`runs._run_dir` checks the name and `auth.run_allowed`; sibling runs named in a results summary are filtered the
same way). Every answer is read from the run's files through the local index (services/run_index); nothing here
calls a model or writes into a run folder. A build still running after its timeout answers 503 with Retry-After;
files that could not be indexed answer 422 until they change.
"""
from __future__ import annotations

from typing import Any, Optional

from flask import Blueprint, jsonify, request

from .. import auth
from ..services import run_index
from . import runs

run_index_bp = Blueprint("run_index", __name__)
GRAPH_FIELDS = {"start", "relation", "depth", "pattern", "direction", "verdict", "objection", "target", "limit"}


@run_index_bp.before_request
def protect():
    return auth.require("viewer")


@run_index_bp.after_request
def private(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@run_index_bp.errorhandler(LookupError)
def missing(error):
    return jsonify(success=False, error=str(error) or "not found"), 404


@run_index_bp.errorhandler(run_index.QueryError)
def bad_query(error):
    return jsonify(success=False, error=str(error)), 400


@run_index_bp.errorhandler(run_index.IndexBusy)
def busy(error):
    response = jsonify(success=False, error=str(error), code="indexing")
    response.headers["Retry-After"] = "5"
    return response, 503


@run_index_bp.errorhandler(run_index.IndexBuildFailed)
def unindexable(error):
    return jsonify(success=False, error=str(error), code="index_failed"), 422


def ok(value):
    return jsonify(success=True, data=value)


def _body():
    value = request.get_json(silent=True)
    return value if isinstance(value, dict) else {}


def _whole(value: Any, field: str, default: Optional[int] = None) -> Optional[int]:
    if value in (None, ""):
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise run_index.QueryError(f"{field} must be a whole number.")
    try:
        return int(value)
    except ValueError:
        raise run_index.QueryError(f"{field} must be a whole number.") from None


@run_index_bp.get("/api/workspace/runs/<name>/results")
def results(name):
    return ok(run_index.results_summary(runs._run_dir(name), allowed=auth.run_allowed))


@run_index_bp.post("/api/workspace/runs/<name>/query")
def query(name):
    return ok(run_index.query(runs._run_dir(name), _body().get("spec")))


@run_index_bp.post("/api/workspace/runs/<name>/search")
def search(name):
    body = _body()
    return ok(run_index.search(runs._run_dir(name), body.get("text"), body.get("filters"),
                               semantic=bool(body.get("semantic")), limit=_whole(body.get("limit"), "limit", 20)))


@run_index_bp.post("/api/workspace/runs/<name>/graph")
def graph(name):
    body = _body()
    unknown = set(body) - GRAPH_FIELDS
    if unknown:
        raise run_index.QueryError(f"Unknown fields: {', '.join(sorted(unknown))}.")
    for field in ("depth", "limit"):
        if field in body:
            body[field] = _whole(body[field], field)
    return ok(run_index.graph(runs._run_dir(name), **body))


@run_index_bp.post("/api/workspace/runs/<name>/answer")
def answer(name):
    """A plain request ("who said no and why") answered from the index, or {matched: false}. No model call."""
    text = _body().get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 400:
        raise run_index.QueryError("Send 1 to 400 characters of text.")
    found = run_index.answer(runs._run_dir(name), text, allowed=auth.run_allowed)
    return ok({"matched": bool(found), **(found or {})})


@run_index_bp.get("/api/workspace/runs-compare")
def compare():
    a, b = request.args.get("a"), request.args.get("b")
    if not a or not b or a == b:
        raise run_index.QueryError("Give two different runs: ?a=<run>&b=<run>.")
    return ok(run_index.compare(runs._run_dir(a), runs._run_dir(b)))
