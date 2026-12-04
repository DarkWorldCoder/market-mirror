"""Real A/B test analysis and planning (app/services/abtest.py). Synchronous, stdlib only, no model calls.

    POST /api/abtest/analyze   {rows: [...], control?, split?, metric?, exposure?, guardrails?, sequential?, seed?,
                                correction?, segment_field?, min_lift?, alpha?, power?, tau?, per_user?,
                                covariate? (a column name or an inline {segment: rate} map), look?, looks?,
                                spending?, fractions?}
    POST /api/abtest/plan      {baseline, mde_abs? | mde_rel?, alpha?, power?, arms?, daily_traffic?, n?, looks?,
                                spending?, fractions?}

Rows come in the request body; these routes never read files. Planning from a run's simulated split test is in the
CLI (`abtest plan --run-dir`) and the MCP tool `ab_test`, which read the run folder.
"""

from __future__ import annotations

import math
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
    if isinstance(v, bool):
        raise ValueError(f"{key} must be a number")
    x = float(v)
    if not math.isfinite(x):
        raise ValueError(f"{key} must be a finite number")
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        raise ValueError(f"{key} must be between {lo} and {hi}")
    return x


def _bool(data, key):
    """JSON true/false, 1/0, or the strings 'true'/'false', 'yes'/'no', '1'/'0'. Anything else is an error."""
    v = data.get(key)
    if v in (None, ""):
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    s = str(v).strip().lower()
    if s in ("true", "yes", "1", "on"):
        return True
    if s in ("false", "no", "0", "off"):
        return False
    raise ValueError(f"{key} must be true or false")


def _int(data, key, default):
    """An integer; 0 stays 0 (only a missing or empty value takes the default)."""
    v = data.get(key)
    if v is None or v == "":
        return default
    if isinstance(v, bool):
        raise ValueError(f"{key} must be an integer")
    x = float(v)
    if not math.isfinite(x) or not x.is_integer():
        raise ValueError(f"{key} must be an integer")
    return int(x)


def _body():
    """The JSON request body as an object, or None when it is something else (an array, a number)."""
    data = request.get_json(silent=True)
    if data is None:
        return {}
    return data if isinstance(data, dict) else None


def _not_object():
    return jsonify({"success": False, "error": "the request body must be a JSON object"}), 400


def _fractions(data):
    f = data.get("fractions")
    if f in (None, "", []):
        return None
    if isinstance(f, str):
        f = [x for x in f.replace(":", ",").split(",") if x.strip()]
    return [float(x) for x in f]


def _looks(data):
    """looks for a group sequential design, refused above abtest.MAX_LOOKS before any work: the boundaries are
    integrated inside this synchronous request."""
    looks = _int(data, "looks", None)
    return None if looks is None else abtest.check_looks(looks)


def _covariate(data):
    """A column name or an inline {segment: rate} map. A string that names a file is refused: routes read no files."""
    cov = data.get("covariate")
    if cov in (None, ""):
        return None
    if isinstance(cov, (dict, list)):
        return cov
    cov = str(cov)
    if "/" in cov or "\\" in cov or cov.endswith(".json"):
        raise ValueError("covariate must be a column name or an inline {segment: rate} map")
    return cov


@abtest_bp.route("/analyze", methods=["POST"])
def analyze():
    data = _body()
    if data is None:
        return _not_object()
    rows = data.get("rows")
    if not isinstance(rows, list) or not rows:
        return jsonify({"success": False, "error": "rows are required: [{variant, visitors, conversions}] or per-user rows"}), 400
    if len(rows) > MAX_ROWS:
        return jsonify({"success": False, "error": f"at most {MAX_ROWS} rows per request"}), 400
    try:
        split = data.get("split")
        if isinstance(split, str):
            split = [float(x) for x in split.replace(":", ",").split(",") if x.strip()]
        if split is not None and not isinstance(split, list):
            raise ValueError("split must be a list of numbers or a string like 50,50")
        guards = data.get("guardrails") or []
        if isinstance(guards, str):
            guards = [guards]
        out = abtest.analyze(rows, control=data.get("control"), split=split, metric=data.get("metric"),
                             exposure=data.get("exposure"), guardrails=[str(g) for g in guards],
                             sequential=_bool(data, "sequential"), seed=_int(data, "seed", 7),
                             per_user=_bool(data, "per_user"), covariate=_covariate(data),
                             look=_int(data, "look", None), looks=_looks(data),
                             spending=str(data.get("spending") or "obf"), fractions=_fractions(data),
                             alpha=_float(data, "alpha", 0.05, 0.0001, 0.5), power=_float(data, "power", 0.8, 0.5, 0.999),
                             tau=_float(data, "tau", None, 0.0, 1e6), min_lift=_float(data, "min_lift", abtest.MIN_LIFT, 0.0, 10.0),
                             correction=str(data.get("correction") or "holm"),
                             segment_field=data.get("segment_field") or None)
        out["markdown"] = abtest.render_markdown(out)
        return jsonify({"success": True, "data": out})
    except (ValueError, TypeError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except Exception as e:  # noqa: BLE001 - details stay in the server log
        logger.error(f"abtest analyze failed: {e}\n{traceback.format_exc()}")
        return jsonify({"success": False, "error": "internal error while analysing the test; see the server log"}), 500


@abtest_bp.route("/plan", methods=["POST"])
def plan():
    data = _body()
    if data is None:
        return _not_object()
    try:
        if data.get("baseline") in (None, ""):
            raise ValueError("baseline is required (0.03 = 3%)")
        out = abtest.plan(float(data["baseline"]), mde_abs=_float(data, "mde_abs"), mde_rel=_float(data, "mde_rel"),
                          alpha=_float(data, "alpha", 0.05, 0.0001, 0.5), power=_float(data, "power", 0.8, 0.5, 0.999),
                          arms=_int(data, "arms", 2), daily_traffic=_float(data, "daily_traffic", None, 0.0),
                          n=_float(data, "n", None, 0.0), looks=_looks(data),
                          spending=str(data.get("spending") or "obf"), fractions=_fractions(data))
        out["markdown"] = abtest.render_plan_markdown(out)
        return jsonify({"success": True, "data": out})
    except (ValueError, TypeError) as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except Exception as e:  # noqa: BLE001 - details stay in the server log
        logger.error(f"abtest plan failed: {e}\n{traceback.format_exc()}")
        return jsonify({"success": False, "error": "internal error while planning the test; see the server log"}), 500
