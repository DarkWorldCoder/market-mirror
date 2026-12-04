"""experiment_sync.py - pull a real experiment's results from GrowthBook or PostHog and score the run against them.

A simulated split test makes a claim; the team's real experiment platform already holds the answer. `pull` fetches
the per-variant exposures and conversions of one experiment with read-only HTTP GETs, turns them into abtest rows,
runs `abtest.analyze` (saved as abtest.json and abtest.md in the run), and, when an explicit variant map is given,
runs `abtest.score_simulation`, which appends the score to the forecast ledger. The ledger row names the run, the
platform and the experiment. The sync record (experiment_sync.json) keeps the map, the rows and where they came
from. The API key is read from the environment and is never logged or saved.

Endpoints (read-only GETs; no write call is ever made to either platform):

* GrowthBook: `GET {base}/v1/experiments/{id}/results` (base default https://api.growthbook.io/api; a self-hosted
  instance's API host comes from GROWTHBOOK_API_URL in the environment). Auth: `Authorization: Bearer <secret key>`.
  The body is `{experiment, result}`; `result.results[]` holds one entry per dimension value (`dimension`,
  `totalUsers`, `checks.srm`, `metrics[]`), each metric has `metricId` and `variations[]` with `variationId`, `users`
  and `analyses[]` (`numerator`, `denominator`, `mean`, `ciLow`, `ciHigh`, `chanceToBeatControl` / `pValue`).
  Exposures are `users`, conversions the analysis `numerator`. Source: https://docs.growthbook.io/api/experiments/operation/getExperimentResults.md and
  https://docs.growthbook.io/api (base URL and auth).
* PostHog: `GET {base}/api/projects/{project}/experiments/{id}/metrics_recalculation/latest/` (base default
  https://us.posthog.com), plus `GET .../experiments/{id}/` for the experiment's name and metric order. Auth:
  `Authorization: Bearer <personal API key>` with the `experiment:read` scope. The latest run has `results[]` with
  `metric_uuid`, `status` and `result` in the ExperimentQueryResponse shape: `baseline` and `variant_results[]`, each
  with `key`, `number_of_samples`, `sum`, `sum_squares` and, for funnel metrics, `step_counts`. Exposures are
  `number_of_samples`, conversions the last `step_counts` entry (funnels) or `sum` (a count of converted users).
  `result_source: timeseries_fallback` marks cold-start placeholder numbers. Sources:
  https://posthog.com/docs/experiments/surfaces/api (path, bearer auth, scope),
  PostHog/posthog products/experiments/backend/presentation/views.py (metrics_recalculation/latest action) and
  serializers.py (MetricRecalculationResultSerializer), posthog/schema.py (ExperimentQueryResponse,
  ExperimentStatsBaseValidated). PostHog has no plain results route on current versions; this is the one its own
  MCP server documents as "Get experiment results" (a pure read that never starts a calculation).

Where the key may go: the bearer key is sent only to the platform's own API hosts (api.growthbook.io; us.posthog.com,
eu.posthog.com, app.posthog.com), or to a self-hosted host the owner configured on the server (GROWTHBOOK_API_URL,
POSTHOG_HOST). Any other `--api-url` is refused unless a person at a terminal adds `--allow-custom-host`; the MCP
tool and the chat can set neither. Plain http only on this computer, and redirects are refused.

Everything fetched is real and labelled real. Stdlib only, no model calls.
"""

from __future__ import annotations

import importlib.util
import ipaddress
import json
import math
import os
import shutil
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

VERSION = 1
PLATFORMS = ("growthbook", "posthog")
DEFAULT_BASE = {"growthbook": "https://api.growthbook.io/api", "posthog": "https://us.posthog.com"}
KEY_ENV = {"growthbook": "GROWTHBOOK_API_KEY", "posthog": "POSTHOG_API_KEY"}
# the only hosts a key is sent to without server-side config (https, default port)
OWN_HOSTS = {"growthbook": ("api.growthbook.io",), "posthog": ("us.posthog.com", "eu.posthog.com", "app.posthog.com")}
# a self-hosted instance: set by the owner in the server's environment, never by a tool argument
BASE_ENV = {"growthbook": "GROWTHBOOK_API_URL", "posthog": "POSTHOG_HOST"}
# POSTHOG_HOST often names the ingestion host the SDKs send events to; the API lives on the app host
_POSTHOG_INGEST = {"us.i.posthog.com": "us.posthog.com", "eu.i.posthog.com": "eu.posthog.com"}
PROJECT_ENV = "POSTHOG_PROJECT_ID"
MAX_BYTES = 20 * 1024 * 1024
TIMEOUT = 30
REAL_NOTE = ("Real experiment results read from {platform} (read-only). No simulation is involved in these numbers; "
             "the score compares them with the run's simulated split test.")
_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _abtest():
    path = os.path.join(_BACKEND, "app", "services", "abtest.py")
    spec = importlib.util.spec_from_file_location("mm_experiment_sync_abtest", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


# --------------------------------------------------------------------------
# HTTP: GET only, no redirects (a redirect would carry the key to another host)
# --------------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - urllib hook
        raise ValueError(f"the server redirected the request (HTTP {code}); point --api-url at the API host itself")


def _local(host: str) -> bool:
    if host in ("localhost",) or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _shape(url: Any, what: str) -> Tuple[str, urllib.parse.SplitResult]:
    """An http(s) URL without a trailing slash, user name, password, query or fragment; https unless on this computer
    (a key never travels in the clear over a network)."""
    u = urllib.parse.urlsplit(str(url or "").strip())
    if u.scheme not in ("https", "http") or not u.hostname:
        raise ValueError(f"{what} must be an http(s) URL such as https://api.growthbook.io/api")
    if u.scheme == "http" and not _local(u.hostname):
        raise ValueError(f"{what} must use https (plain http is allowed for localhost only)")
    if u.username or u.password or u.query or u.fragment:
        raise ValueError(f"{what} must not carry a user name, password, query or fragment")
    return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path.rstrip("/"), "", "")), u


def _origin(u: urllib.parse.SplitResult) -> Tuple[str, str, int]:
    return u.scheme, (u.hostname or "").lower(), u.port or (443 if u.scheme == "https" else 80)


def configured_base(platform: str, env: Optional[Dict[str, str]] = None) -> Optional[str]:
    """The self-hosted API base the owner set on the server (GROWTHBOOK_API_URL / POSTHOG_HOST), or None."""
    env = os.environ if env is None else env
    raw = str(env.get(BASE_ENV[platform]) or "").strip()
    if not raw:
        return None
    base, u = _shape(raw, BASE_ENV[platform])
    host = (u.hostname or "").lower()
    if platform == "posthog" and host in _POSTHOG_INGEST and u.scheme == "https":
        return "https://" + _POSTHOG_INGEST[host]
    return base


def check_base(url: str, platform: Optional[str] = None, env: Optional[Dict[str, str]] = None,
               allow_custom_host: bool = False) -> str:
    """The API base URL the key may be sent to, without a trailing slash. Allowed: the platform's own hosts over
    https, the self-hosted host the owner configured in the server's environment (GROWTHBOOK_API_URL /
    POSTHOG_HOST), or, only with allow_custom_host (a person at a terminal), any other host. https only, except on
    this computer; no user name, password, query or fragment."""
    base, u = _shape(url, "--api-url")
    platforms = (platform,) if platform in PLATFORMS else PLATFORMS
    host = (u.hostname or "").lower()
    if _origin(u) == ("https", host, 443) and any(host in OWN_HOSTS[p] for p in platforms):
        return base
    for p in platforms:
        conf = configured_base(p, env)
        if conf and _origin(urllib.parse.urlsplit(conf)) == _origin(u):
            return base
    if allow_custom_host:
        return base
    own = ", ".join(h for p in platforms for h in OWN_HOSTS[p])
    envs = " or ".join(BASE_ENV[p] for p in platforms)
    raise ValueError(f"refusing to send the API key to {u.netloc}: it is not the platform's own API host ({own}). "
                     f"For a self-hosted instance set {envs} in the server's environment (or, at a terminal, "
                     "add --allow-custom-host)")


def _seg(v: Any, what: str) -> str:
    s = str(v or "").strip()
    if not s or len(s) > 200 or any(c in s for c in "/?#\\") or s in (".", ".."):
        raise ValueError(f"{what} must be a plain id (no slashes), got {v!r}")
    return urllib.parse.quote(s, safe="-_.~:")


def get_json(url: str, key: str, timeout: float = TIMEOUT) -> Any:
    """One read-only GET with a bearer key. Errors name the host and status, never the key."""
    host = urllib.parse.urlsplit(url).netloc
    path = urllib.parse.urlsplit(url).path
    req = urllib.request.Request(url, method="GET", headers={
        "Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": "MarketMirror-experiment-sync"})
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as r:
            body = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        hint = {401: " (check the key)", 403: " (the key lacks read access to this experiment)",
                404: " (no such experiment, project or results yet)"}.get(e.code, "")
        raise ValueError(f"{host} answered HTTP {e.code} for GET {path}{hint}") from None
    except urllib.error.URLError as e:
        raise ValueError(f"could not reach {host}: {e.reason}") from None
    if len(body) > MAX_BYTES:
        raise ValueError(f"{host} returned more than {MAX_BYTES // (1024 * 1024)} MB for GET {path}")
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError:
        raise ValueError(f"{host} did not return JSON for GET {path}") from None


# --------------------------------------------------------------------------
# responses -> abtest aggregate rows
# --------------------------------------------------------------------------

def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return float(v)


def _count(v: Any, what: str) -> int:
    x = _num(v)
    if x is None or x < 0:
        raise ValueError(f"{what} is missing or not a count")
    if abs(x - round(x)) > 1e-6:
        raise ValueError(f"{what} is {x:g}, not a whole number of people; pick a conversion metric")
    return int(round(x))


def _guard_name(spec: str) -> str:
    return str(spec).split(":", 1)[0].strip()


# columns abtest.analyze reads with a meaning of their own: a guardrail with one of these names would replace the
# primary exposures or conversions, or switch the parser to another row shape
_RESERVED = {"variant", "visitors", "conversions", "numerator", "denominator", "converted", "value", "revenue",
             "pre_value", "date", "day", "user_id", "user", "visitor_id", "customer_id", "uid", "arm", "group",
             "version", "bucket", "treatment"}


def _guard_names(guardrails: Sequence[str]) -> List[str]:
    """The guardrail column names, refused when one would overwrite an analysis column or repeat another."""
    out: List[str] = []
    for g in guardrails:
        name = _guard_name(g)
        norm = name.lower().replace(" ", "_")
        if not name:
            continue
        if norm in _RESERVED:
            raise ValueError(f"guardrail {name!r} has the name of a column the analysis uses itself; pass the "
                             "metric's id instead of its name")
        if norm in (o.lower().replace(" ", "_") for o in out):
            raise ValueError(f"guardrail {name!r} is given twice")
        out.append(name)
    return out


def _binary_spread(var: Optional[float], users: int, k: int) -> bool:
    """True when a reported per-person variance is what 0/1 values give. For whole-number values per person,
    E[x^2] >= E[x] with equality only when every value is 0 or 1, so a count of events (or any sum) has a larger
    variance than a proportion with the same mean. A little room is left for rounding in the reported figure."""
    if var is None or users <= 0:
        return False
    m = k / users
    return var <= m * (1 - m) * 1.05 + 1e-6


def _pick_metric(metrics: List[Dict[str, Any]], want: Optional[str], ids: Tuple[str, ...], names: Tuple[str, ...],
                 what: str) -> Dict[str, Any]:
    if not metrics:
        raise ValueError(f"the {what} has no metric results yet")
    if not want:
        return metrics[0]
    w = str(want).strip()
    for keys in (ids, names):
        hits = [m for m in metrics if any(str(m.get(k) or "") == w for k in keys)]
        if len(hits) == 1:
            return hits[0]
    hits = [m for m in metrics if any(str(m.get(k) or "").casefold() == w.casefold() for k in ids + names)]
    if len(hits) == 1:
        return hits[0]
    avail = ", ".join(str(next((m.get(k) for k in names + ids if m.get(k)), "?")) for m in metrics)
    raise ValueError(f"no single metric matches {w!r}; the {what} has: {avail}")


def growthbook_rows(body: Dict[str, Any], metric: Optional[str] = None,
                    guardrails: Sequence[str] = ()) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Aggregate rows {variant, visitors, conversions[, guardrail counts]} from GET /v1/experiments/{id}/results."""
    if not isinstance(body, dict) or not isinstance(body.get("result"), dict):
        raise ValueError("the GrowthBook response has no result object")
    exp = body.get("experiment") if isinstance(body.get("experiment"), dict) else {}
    res = body["result"]
    entries = [r for r in res.get("results") or [] if isinstance(r, dict)]
    if not entries:
        raise ValueError("the GrowthBook result has no results yet (has the experiment collected data?)")
    entry = entries[0] if len(entries) == 1 else next(
        (r for r in entries if str(r.get("dimension") or "").strip().lower() in ("", "all")), None)
    if entry is None:
        raise ValueError("the GrowthBook result is broken down by a dimension; pull it without one")
    metrics = [m for m in entry.get("metrics") or [] if isinstance(m, dict)]
    main = _pick_metric(metrics, metric, ("metricId",), ("metricName",), "GrowthBook result")
    names = {}
    for i, v in enumerate(exp.get("variations") or []):
        if isinstance(v, dict) and v.get("variationId") is not None:
            names[str(v["variationId"])] = (i, str(v.get("name") or v.get("key") or v["variationId"]))

    def per_variation(m: Dict[str, Any], what: str) -> Dict[str, Tuple[int, int]]:
        out = {}
        for v in m.get("variations") or []:
            if not isinstance(v, dict) or v.get("variationId") is None:
                continue
            an = next((a for a in v.get("analyses") or [] if isinstance(a, dict)), {})
            vid = str(v["variationId"])
            users = _count(v.get("users") if v.get("users") is not None else an.get("denominator"),
                           f"{what}: users of variation {vid}")
            k = _count(an.get("numerator"), f"{what}: conversions (numerator) of variation {vid}")
            if k > users:
                raise ValueError(f"{what}: variation {vid} has {k} conversions for {users} users, so the metric is "
                                 "not a count of converted users; pick a binomial (proportion) metric with --metric")
            # a total below the user count does not prove the metric counts people (300 people can make 600
            # events): the spread must be the one 0/1 values give
            sd = _num(an.get("stddev"))
            if not _binary_spread(None if sd is None else sd * sd, users, k):
                raise ValueError(f"{what}: variation {vid} " + (
                    "reports no stddev, so it cannot be checked as a count of converted people"
                    if sd is None else "varies more than a yes/no metric can, so it counts events or a sum, not "
                    "converted people") + "; pick a binomial (proportion) metric with --metric")
            out[vid] = (users, k)
        return out

    mname = str(main.get("metricName") or main.get("metricId"))
    base = per_variation(main, f"metric {mname}")
    if len(base) < 2:
        raise ValueError(f"metric {mname} has fewer than two variations with numbers")
    order = sorted(base, key=lambda vid: (names.get(vid, (10 ** 6, ""))[0], vid))
    rows = [{"variant": names.get(vid, (0, vid))[1], "visitors": base[vid][0], "conversions": base[vid][1]}
            for vid in order]
    for gname in _guard_names(guardrails):
        gm = _pick_metric(metrics, gname, ("metricId",), ("metricName",), "GrowthBook result")
        gv = per_variation(gm, f"guardrail {gname}")
        for row, vid in zip(rows, order):
            if vid not in gv:
                raise ValueError(f"guardrail {gname} has no numbers for variation {vid}")
            if gv[vid][0] != row["visitors"]:
                raise ValueError(f"guardrail {gname} has {gv[vid][0]} users for variation {vid}, but the primary "
                                 f"metric has {row['visitors']}; its rate cannot use the primary denominator")
            row[gname] = gv[vid][1]
    srm = (entry.get("checks") or {}).get("srm") if isinstance(entry.get("checks"), dict) else None
    info = {"experiment_name": exp.get("name"), "metric": mname, "metric_id": main.get("metricId"),
            "phase": res.get("phase"), "date_start": res.get("dateStart"), "date_end": res.get("dateEnd"),
            "date_updated": res.get("dateUpdated"), "platform_srm_p": srm,
            "split": _growthbook_split(exp, res, order)}
    return rows, info


def _weights(pairs: Dict[str, Any], order: Sequence[str]) -> Optional[List[float]]:
    """Planned weights in row order, or None when any arm's weight is missing or not positive."""
    out = []
    for key in order:
        w = _num(pairs.get(key))
        if w is None or w <= 0:
            return None
        out.append(w)
    return out


def _growthbook_split(exp: Dict[str, Any], res: Dict[str, Any], order: Sequence[str]) -> Optional[List[float]]:
    """The traffic split of the phase the results cover (result.phase, else the last phase)."""
    phases = [p for p in exp.get("phases") or [] if isinstance(p, dict)]
    if not phases:
        return None
    try:
        phase = phases[int(str(res.get("phase")))]
    except (ValueError, IndexError):
        phase = phases[-1]
    pairs = {str(t.get("variationId")): t.get("weight") for t in phase.get("trafficSplit") or []
             if isinstance(t, dict) and t.get("variationId") is not None}
    return _weights(pairs, order)


def _posthog_split(exp: Dict[str, Any], order: Sequence[str]) -> Optional[List[float]]:
    params = exp.get("parameters") if isinstance(exp.get("parameters"), dict) else {}
    pairs = {str(v.get("key")): v.get("rollout_percentage") for v in params.get("feature_flag_variants") or []
             if isinstance(v, dict) and v.get("key") is not None}
    return _weights(pairs, order)


def posthog_rows(latest: Dict[str, Any], experiment: Optional[Dict[str, Any]] = None, metric: Optional[str] = None,
                 guardrails: Sequence[str] = ()) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Aggregate rows from GET .../experiments/{id}/metrics_recalculation/latest/ (ExperimentQueryResponse per metric)."""
    if not isinstance(latest, dict):
        raise ValueError("the PostHog response is not an object")
    exp = experiment if isinstance(experiment, dict) else {}
    meta = {}
    for m in (exp.get("metrics") or []) + (exp.get("metrics_secondary") or []):
        if isinstance(m, dict) and m.get("uuid"):
            meta[str(m["uuid"])] = m
    done = []
    for r in latest.get("results") or []:
        if isinstance(r, dict) and r.get("status") == "completed" and isinstance(r.get("result"), dict):
            uid = str(r.get("metric_uuid") or "")
            done.append({**r, "uuid": uid, "name": (meta.get(uid) or {}).get("name") or ""})
    if not done:
        raise ValueError("the PostHog experiment has no completed metric results yet")
    if not metric:                                  # only the experiment's first (primary) metric, never a guess
        first = [str(m["uuid"]) for m in exp.get("metrics") or [] if isinstance(m, dict) and m.get("uuid")]
        if not first:
            raise ValueError("the experiment's metadata (its metric order) is not available, so the primary metric "
                             "is unknown; pass --metric with the metric's UUID")
        if not any(r["uuid"] == first[0] for r in done):
            raise ValueError("the experiment's primary metric has no completed result yet; pass --metric to read "
                             "another one")
        metric = first[0]

    def per_variant(r: Dict[str, Any], what: str) -> List[Tuple[str, int, int]]:
        q = r["result"]
        arms = ([q["baseline"]] if isinstance(q.get("baseline"), dict) else []) + \
               [v for v in q.get("variant_results") or [] if isinstance(v, dict)]
        out = []
        for a in arms:
            key = str(a.get("key") or "")
            if not key:
                raise ValueError(f"{what}: a variant has no key")
            n = _count(a.get("number_of_samples"), f"{what}: exposures (number_of_samples) of {key}")
            steps = a.get("step_counts")
            funnel = isinstance(steps, list) and bool(steps)
            k = _count(steps[-1] if funnel else a.get("sum"), f"{what}: conversions of {key}")
            if k > n:
                raise ValueError(f"{what}: {key} has a sum of {k} for {n} exposures, so it is a mean or sum metric, not "
                                 "a count of converted users; pick a funnel or conversion metric with --metric")
            if not funnel:
                # a mean metric counts converted people only when every person's value is 0 or 1, which for whole
                # numbers is exactly sum_squares == sum (300 people with 600 events have sum_squares above sum)
                sq = _num(a.get("sum_squares"))
                if sq is None or sq > k * (1 + 1e-9) + 1e-6:
                    raise ValueError(f"{what}: {key} " + ("has no sum_squares, so it cannot be checked as a count of "
                                     "converted people" if sq is None else "has values above 1 per person, so it "
                                     "counts events, not converted people") +
                                     "; pick a funnel metric or a unique-users metric with --metric")
            out.append((key, n, k))
        return out

    main = _pick_metric(done, metric, ("uuid", "metric_uuid"), ("name",), "PostHog run")
    mname = main.get("name") or main["uuid"]
    arms = per_variant(main, f"metric {mname}")
    if len(arms) < 2:
        raise ValueError(f"metric {mname} has fewer than two variants with numbers")
    rows = [{"variant": k, "visitors": n, "conversions": c} for k, n, c in arms]
    for gname in _guard_names(guardrails):
        gr = _pick_metric(done, gname, ("uuid", "metric_uuid"), ("name",), "PostHog run")
        gv = {k: (n, c) for k, n, c in per_variant(gr, f"guardrail {gname}")}
        for row in rows:
            if row["variant"] not in gv:
                raise ValueError(f"guardrail {gname} has no numbers for variant {row['variant']}")
            if gv[row["variant"]][0] != row["visitors"]:
                raise ValueError(f"guardrail {gname} has {gv[row['variant']][0]} exposures for {row['variant']}, but "
                                 f"the primary metric has {row['visitors']}; its rate cannot use the primary "
                                 "denominator")
            row[gname] = gv[row["variant"]][1]
    info = {"experiment_name": exp.get("name"), "metric": mname, "metric_id": main["uuid"],
            "query_to": latest.get("query_to"), "completed_at": latest.get("completed_at"),
            "result_source": latest.get("result_source") or "recalculation",
            "split": _posthog_split(exp, [r["variant"] for r in rows])}
    return rows, info


# --------------------------------------------------------------------------
# pull
# --------------------------------------------------------------------------

def _key(platform: str, key: Optional[str], env: Dict[str, str]) -> str:
    k = key if key is not None else env.get(KEY_ENV[platform], "")
    if not str(k or "").strip():
        raise ValueError(f"set {KEY_ENV[platform]} to a read-only {platform} key (it is read from the environment "
                         "and never saved)")
    return str(k).strip()


def fetch(platform: str, experiment: str, base_url: Optional[str] = None, project: Optional[str] = None,
          metric: Optional[str] = None, guardrails: Sequence[str] = (), key: Optional[str] = None,
          env: Optional[Dict[str, str]] = None, allow_custom_host: bool = False) -> Dict[str, Any]:
    """Rows and provenance for one experiment. GETs only. The host is checked before the key is read."""
    if platform not in PLATFORMS:
        raise ValueError(f"--platform must be one of {', '.join(PLATFORMS)}")
    env = dict(os.environ) if env is None else env
    base = check_base(base_url or configured_base(platform, env) or DEFAULT_BASE[platform], platform, env,
                      allow_custom_host)
    secret = _key(platform, key, env)
    exp_id = _seg(experiment, "--experiment")
    calls = []
    if platform == "growthbook":
        path = f"/v1/experiments/{exp_id}/results"
        calls.append("GET " + path)
        rows, info = growthbook_rows(get_json(base + path, secret), metric, guardrails)
    else:
        proj = _seg(project or env.get(PROJECT_ENV, ""), "--project (or POSTHOG_PROJECT_ID)")
        root = f"/api/projects/{proj}/experiments/{exp_id}"
        calls.append(f"GET {root}/")
        try:
            exp = get_json(base + root + "/", secret)
        except ValueError as e:
            if "HTTP 404" in str(e) or "HTTP 401" in str(e) or "HTTP 403" in str(e):
                raise
            if not metric:          # the metadata names the primary metric: stop rather than read whichever is first
                raise ValueError(f"{e}; without the experiment's metadata the primary metric is unknown, so pass "
                                 "--metric with the metric's UUID") from None
            exp = None                                              # names only; the explicit metric decides
        calls.append(f"GET {root}/metrics_recalculation/latest/")
        rows, info = posthog_rows(get_json(base + root + "/metrics_recalculation/latest/", secret), exp, metric,
                                  guardrails)
    host = urllib.parse.urlsplit(base).netloc
    proj_out = (project or env.get(PROJECT_ENV) or None) if platform == "posthog" else None
    return {"platform": platform, "experiment": str(experiment), "project": proj_out, "host": host, "calls": calls, "rows": rows, "info": info,
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


_SAME_SOURCE = ("platform", "experiment", "host", "project", "metric")


def _describe(src: Any) -> str:
    if not isinstance(src, dict) or not src.get("platform"):
        return "another source (abtest analyze or an earlier import)"
    return (f"{src.get('platform')} experiment {src.get('experiment')} at {src.get('host')}"
            + (f", metric {src['metric']}" if src.get("metric") else ""))


def _keep_previous(dest: str, backup: str, source: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """When the run's abtest.json came from another source, copy it (and its .md) to abtest.prev.* first and say so.
    A refresh of the same experiment and metric replaces it in place."""
    if not os.path.exists(dest):
        return None
    try:
        with open(dest, encoding="utf-8") as f:
            prev = json.load(f)
    except (OSError, ValueError):
        prev = None
    old = prev.get("source") if isinstance(prev, dict) else None
    if isinstance(old, dict) and all(old.get(k) == source.get(k) for k in _SAME_SOURCE):
        return None
    shutil.copyfile(dest, backup)
    md, prev_md = os.path.splitext(dest)[0] + ".md", os.path.splitext(backup)[0] + ".md"
    if os.path.isfile(md) and not os.path.islink(prev_md):
        shutil.copyfile(md, prev_md)
    return {"previous_source": _describe(old), "backup": backup,
            "note": f"Replaced the run's abtest.json from {_describe(old)}; the old one is kept as abtest.prev.json."}


def pull(platform: str, experiment: str, run_dir: str, base_url: Optional[str] = None, project: Optional[str] = None,
         metric: Optional[str] = None, mapping: Optional[Dict[str, str]] = None, control: Optional[str] = None,
         guardrails: Sequence[str] = (), ledger: Optional[str] = None, key: Optional[str] = None,
         env: Optional[Dict[str, str]] = None, seed: int = 7, allow_custom_host: bool = False) -> Dict[str, Any]:
    """Fetch, analyse (abtest.json in the run), save the sync record and, with an explicit map, score the run.
    The map is checked before anything is saved; an abtest.json from another source is kept as abtest.prev.json."""
    run_dir = os.path.abspath(run_dir)
    if not os.path.isdir(run_dir):
        raise ValueError(f"run folder not found: {run_dir}")
    dest = os.path.join(run_dir, "abtest.json")
    backup = os.path.join(run_dir, "abtest.prev.json")
    for p in (dest, backup, os.path.join(run_dir, "experiment_sync.json")):
        if os.path.islink(p):
            raise ValueError(f"refusing to write through a link: {p}")
    got = fetch(platform, experiment, base_url, project, metric, guardrails, key, env, allow_custom_host)
    ab = _abtest()
    # the platform's planned allocation, so the sample-ratio check tests a 90/10 test against 90/10
    res = ab.analyze(got["rows"], control=control, split=got["info"].get("split"), guardrails=list(guardrails),
                     seed=seed)
    res["source"] = {"platform": platform, "experiment": got["experiment"], "host": got["host"],
                     "project": got["project"], "metric": got["info"].get("metric"), "fetched_at": got["fetched_at"],
                     "read_only": True}
    res["note"] = REAL_NOTE.format(platform="GrowthBook" if platform == "growthbook" else "PostHog")
    names = [r["variant"] for r in got["rows"]]
    if mapping:                                   # check the map before anything in the run is replaced
        unknown = [k for k in mapping if k not in names]
        if unknown:
            raise ValueError(f"--map names variants the experiment does not have: {', '.join(unknown)} "
                             f"(it has {', '.join(names)})")
        arm_names = [a["variant"] for a in res.get("arms") or []] or names
        # the same pairing score_simulation makes below: every real variant to exactly one simulated arm
        ab._match(ab.sim_arms(run_dir), arm_names, res.get("control") or arm_names[0], None, dict(mapping))
    replaced = _keep_previous(dest, backup, res["source"])
    paths = ab.save(res, dest)
    score = None
    score_note = ""
    if mapping:
        src = f"{platform} experiment {got['experiment']} at {got['host']}" + (
            f" (project {got['project']})" if got["project"] else "") + f", metric {got['info'].get('metric')}"
        score = ab.score_simulation(run_dir, res, ledger=ledger, source=src, mapping=mapping)
    else:
        score_note = ("Not scored: pass --map real=simulated pairs (e.g. " + ",".join(f"{n}=#{i + 1}" for i, n in
                      enumerate(names)) + ") so the variant mapping is explicit and saved.")
    record = {"kind": "experiment_sync", "version": VERSION, "evidence": "real",
              "note": res["note"], "platform": platform, "experiment": got["experiment"], "host": got["host"],
              "project": got["project"], "calls": got["calls"], "fetched_at": got["fetched_at"], "info": got["info"],
              "rows": got["rows"], "mapping": mapping or None, "control": res["control"],
              "abtest": paths, "replaced": replaced, "verdict": res["verdict"]["headline"],
              "decision": res["verdict"]["decision"],
              "score": ({"ledger": score["ledger"], "hits": score["result"]["hits"], "total": score["result"]["total"],
                         "reading": score["reading"]} if score else None), "score_note": score_note or None}
    out = os.path.join(run_dir, "experiment_sync.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    return {**record, "record": out}
