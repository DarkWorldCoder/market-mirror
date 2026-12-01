"""Real A/B test analysis and planning (app/services/abtest.py). Synchronous, stdlib only, no model calls.

    POST /api/abtest/analyze   {rows: [...], control?, split?, metric?, exposure?, guardrails?, sequential?, seed?,
                                correction?, segment_field?, min_lift?, alpha?, power?, tau?}
    POST /api/abtest/plan      {baseline, mde_abs? | mde_rel?, alpha?, power?, arms?, daily_traffic?, n?}

Rows come in the request body; these routes never read files. Planning from a run's simulated split test is in the
CLI (`abtest plan --run-dir`) and the MCP tool `ab_test`, which read the run folder.
"""

from __future__ import annotations

import traceback

from flask import Blueprint, jsonify, request

from ..services import abtest
from ..utils.logger import get_logger

abtest_bp = Blueprint("abtest", __name__, url_prefix="/api/abtest")
logger = get_logger("mirofish.api.abtest")
MAX_ROWS = 500000


def _float(data, key, default=None, lo=None, hi=None):
    v = data.get(key)
    if v in (None, ""):
        return default
    x = float(v)
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        raise ValueError(f"{key} must be between {lo} and {hi}")
    return x


@abtest_bp.route("/analyze", methods=["POST"])
def analyze():
    data = request.get_json(silent=True) or {}
    rows = data.get("rows")
    if not isinstance(rows, list) or not rows:
        return jsonify({"success": False, "error": "rows are required: [{variant, visitors, conversions}] or per-user rows"}), 400
    if len(rows) > MAX_ROWS:
        return jsonify({"success": False, "error": f"at most {MAX_ROWS} rows per request"}), 400
    try:
        split = data.get("split")
        if isinstance(split, str):
            split = [float(x) for x in split.replace(":", ",").split(",") if x.strip()]
        guards = data.get("guardrails") or []
        if isinstance(guards, str):
            guards = [guards]
        out = abtest.analyze(rows, control=data.get("control"), split=split, metric=data.get("metric"),
                             exposure=data.get("exposure"), guardrails=[str(g) for g in guards],
                             sequential=bool(data.get("sequential")), seed=int(data.get("seed") or 7),
                             alpha=_float(data, "alpha", 0.05, 0.0001, 0.5), power=_float(data, "power", 0.8, 0.5, 0.999),
                             tau=_float(data, "tau", None, 0.0, 1e6), min_lift=_float(data, "min_lift", abtest.MIN_LIFT, 0.0, 10.0),
                             correction=str(data.get("correction") or "holm"),
                             segment_field=data.get("segment_field") or None)
        out["markdown"] = abtest.render_markdown(out)
        return jsonify({"success": True, "data": out})
    except (ValueError, TypeError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except Exception as e:  # noqa: BLE001
        logger.error(f"abtest analyze failed: {e}\n{traceback.format_exc()}")
        return jsonify({"success": False, "error": str(e)}), 500


@abtest_bp.route("/plan", methods=["POST"])
def plan():
    data = request.get_json(silent=True) or {}
    try:
        if data.get("baseline") in (None, ""):
            raise ValueError("baseline is required (0.03 = 3%)")
        out = abtest.plan(float(data["baseline"]), mde_abs=_float(data, "mde_abs"), mde_rel=_float(data, "mde_rel"),
                          alpha=_float(data, "alpha", 0.05, 0.0001, 0.5), power=_float(data, "power", 0.8, 0.5, 0.999),
                          arms=int(data.get("arms") or 2), daily_traffic=_float(data, "daily_traffic", None, 0.0),
                          n=_float(data, "n", None, 0.0))
        out["markdown"] = abtest.render_plan_markdown(out)
        return jsonify({"success": True, "data": out})
    except (ValueError, TypeError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
