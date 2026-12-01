"""Real A/B test analysis: read the results of a test you ran on real people and say what they show.

`analyze` takes three shapes of rows:

  * aggregate rows {variant, visitors|users|sends|impressions, conversions|clicks|...} (the column names
    `claude_cli/actuals.py` accepts);
  * per-user rows {variant, converted: 0/1, value?, pre_value?};
  * per-user ratio rows {variant, numerator, denominator} (or {variant, user_id, clicks, impressions}): a ratio metric
    such as CTR, where one person contributes many impressions. Rows of the same user are summed, and the variance
    comes from the delta method clustered by user, so heavy users do not make the interval look narrower than it is.

The control is the first variant, or the one you name. Each variant is compared with the control:

  * rates with 95% intervals (Wilson for proportions, delta method for ratios);
  * the absolute difference (Newcombe hybrid score interval for proportions, delta method for ratios);
  * the relative lift with a delta-method interval;
  * a z test (pooled two-proportion, or Wald on the ratio), corrected across arms with Holm (default) or
    Benjamini-Hochberg when there are more than two arms;
  * a Bayesian view: Beta(1,1) prior and beta-binomial posteriors for proportions (a normal approximation for ratios),
    P(variant beats control) and the expected loss, from 20,000 seeded Monte Carlo draws, so a seed reproduces them.

Checks: sample ratio mismatch (chi-square goodness of fit against the planned split; p < 0.001 means the result can't
be trusted, p < 0.01 is a warning), an always-valid sequential p-value (mSPRT, so daily peeking does not mislead), a
Welch t test on revenue per user with CUPED when a pre-period value exists, guardrail metrics where a significant move
in the wrong direction blocks shipping, and, when the rows carry a segment column, the same comparison per segment
(exploratory, corrected across every segment and arm). The verdict is plain English and always says what the result
does not show.

Three optional reads:

  * CUPAC (`covariate`): a pre-experiment covariate per user (a column) or per segment (joined by the segment column),
    such as a simulated chance of converting from a MarketMirror run. CUPED with that covariate (Deng et al. 2013;
    CUPAC is the same estimator with a predicted covariate) cuts the variance of the conversion difference. A
    covariate fixed before the test cannot bias the estimate; how much it helps depends on how well it predicts.
  * Group sequential (`look` of `looks`): Lan-DeMets alpha spending (O'Brien-Fleming or Pocock type) gives an
    efficacy boundary in z for each planned look, from the recursive normal integration of Armitage, McPherson and
    Rowe on a fine grid. Use it when the number of looks and the end date are fixed in advance: it keeps more power
    than mSPRT. Use mSPRT (`sequential`) when you want to look at any time and may stop at any time.
  * Guardrails as non-inferiority (`name:margin[:higher|lower]`, e.g. `refunds:0.5pp:lower`, `retention:-2%:higher`):
    a one-sided test that the variant is no worse than the margin. The rule ships only when the primary metric wins
    and every guardrail passes (Schultzberg, Ankargren & Franberg 2024, Spotify's risk-aware decision rule).

`plan` sizes a test (standard two-proportion formula) or gives the smallest detectable effect for a fixed n; with
`looks` it adds the group sequential boundaries and the inflated maximum sample size.
`plan_from_simulation` takes the shrunk simulated lift of a run's split test as a planning effect, halves it for a
conservative case, and sizes the real test for both. `score_simulation` checks a run's simulated winner against the
real result and appends the score to the forecast ledger.

Everything real is labelled real and everything simulated is labelled simulated. Stdlib only, no model calls.
"""

from __future__ import annotations

import bisect
import functools
import importlib.util
import json
import math
import os
import random
import sys
from datetime import datetime, timezone
from statistics import NormalDist
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

VERSION = 1
DRAWS = 20000
MAX_ARMS = 20              # variants per test: bounds the Monte Carlo work (draws x arms) of one synchronous request
MC_WORK = DRAWS * MAX_ARMS
SRM_FAIL_P = 0.001
SRM_WARN_P = 0.01
MIN_LIFT = 0.05            # default smallest relative lift worth finding (the verdict's "matters" line)
CORRECTIONS = ("holm", "bh")
# Simulated split-test arms are shrunk toward their average by this factor when a run did not save the shrunk value
# (same prior as claude_cli/marketing.py SPLIT_SHRINK_PRIOR: simulated effects run large, Hewitt et al. 2024).
SPLIT_SHRINK_PRIOR = 0.55
# Simulated gaps run 2-4x larger than real ones (CLAUDE.md, segment shrink note; Chen, Zhu & Zheng 2026). The shrunk
# lift already takes some of that out; halving it again is the conservative planning case.
CONSERVATIVE_FACTOR = 0.5

EXPOSURE_FIELDS = ("visitors", "users", "sends", "impressions", "visits", "sessions", "recipients", "delivered")
METRIC_FIELDS = ("conversions", "signups", "purchases", "orders", "deals", "leads", "opportunities",
                 "positive_responses", "responses", "referrals", "clicks", "opens")
VARIANT_FIELDS = ("variant", "arm", "group", "version", "bucket", "treatment")
USER_FIELDS = ("user_id", "user", "visitor_id", "customer_id", "uid")
LOWER_IS_BETTER = ("refund", "unsubscribe", "complaint", "churn", "cancel", "error", "bounce", "spam", "return",
                   "chargeback", "crash", "latency", "ticket")

_N = NormalDist()
_BACKEND = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CLI_MODS: Dict[str, Any] = {}

REAL_NOTE = "Real A/B test results that you supplied. No simulation is involved in this analysis."
SIM_NOTE = ("Simulated effect from a MarketMirror run: a planning assumption only, not a measurement. Simulated gaps run "
            "2-4x larger than real ones, so the conservative case halves the shrunk lift.")


# --------------------------------------------------------------------------
# helpers shared with the CLI modules (loaded by path: this file must import without the backend's packages)
# --------------------------------------------------------------------------

def _cli(name: str):
    """backend/claude_cli/<name>.py by path (stdlib modules: actuals, forecast_ledger, marketing)."""
    if name in _CLI_MODS:
        return _CLI_MODS[name]
    cli_dir = os.path.join(_BACKEND, "claude_cli")
    path = os.path.join(cli_dir, f"{name}.py")
    if cli_dir not in sys.path:            # marketing.py imports its sibling `ui`
        sys.path.append(cli_dir)
    spec = importlib.util.spec_from_file_location(f"mm_abtest_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    _CLI_MODS[name] = mod
    return mod


def _phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def _z(p: float) -> float:
    return _N.inv_cdf(p)


def _r(x: Optional[float], nd: int = 6) -> Optional[float]:
    return None if x is None or not math.isfinite(x) else round(x, nd)


def _num(v: Any) -> Optional[float]:
    if v is None:
        return None
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    s = str(v).strip().replace(",", "").replace("$", "").replace("%", "")
    if not s:
        return None
    try:
        x = float(s)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def _flag(v: Any) -> Optional[int]:
    if isinstance(v, bool):
        return int(v)
    s = str(v if v is not None else "").strip().lower()
    if s in ("1", "1.0", "true", "yes", "y", "t", "converted"):
        return 1
    if s in ("0", "0.0", "false", "no", "n", "f", ""):
        return 0
    x = _num(v)
    return None if x is None else int(x > 0)


# --------------------------------------------------------------------------
# distributions
# --------------------------------------------------------------------------

def _gammainc_upper(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x) (series below a + 1, continued fraction above)."""
    if x <= 0:
        return 1.0
    gln = math.lgamma(a)
    if x < a + 1:
        term = total = 1.0 / a
        ap = a
        for _ in range(1000):
            ap += 1
            term *= x / ap
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return max(0.0, 1.0 - total * math.exp(-x + a * math.log(x) - gln))
    b = x + 1 - a
    c = 1.0 / 1e-300
    d = 1.0 / b
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return min(1.0, math.exp(-x + a * math.log(x) - gln) * h)


def chi2_sf(x: float, df: int) -> float:
    return _gammainc_upper(df / 2.0, x / 2.0)


def _betacf(a: float, b: float, x: float) -> float:
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1e-300 if abs(d) < 1e-300 else d
    d = 1 / d
    h = d
    for m in range(1, 1000):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1 + aa * d
        d = 1e-300 if abs(d) < 1e-300 else d
        c = 1 + aa / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1 + aa * d
        d = 1e-300 if abs(d) < 1e-300 else d
        c = 1 + aa / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x)
    if x < (a + 1) / (a + b + 2):
        return math.exp(lbt) * _betacf(a, b, x) / a
    return 1 - math.exp(lbt) * _betacf(b, a, 1 - x) / b


def t_two_sided_p(t: float, df: float) -> float:
    if not math.isfinite(t):
        return 0.0
    return betainc(df / 2.0, 0.5, df / (df + t * t))


def t_ppf(q: float, df: float) -> float:
    """Quantile of Student's t (bisection on the CDF), for q in (0.5, 1)."""
    lo, hi = 0.0, 1000.0
    for _ in range(200):
        mid = (lo + hi) / 2
        cdf = 1 - t_two_sided_p(mid, df) / 2
        if cdf < q:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _p_two(z: float) -> float:
    return 2 * (1 - _phi(abs(z)))


# --------------------------------------------------------------------------
# proportions
# --------------------------------------------------------------------------

def wilson(k: float, n: float, z: float = 1.96) -> Tuple[Optional[float], Optional[float]]:
    if not n:
        return None, None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(max(0.0, p * (1 - p) / n + z * z / (4 * n * n))) / d
    return max(0.0, c - h), min(1.0, c + h)


def newcombe(k1: float, n1: float, k2: float, n2: float, z: float = 1.96) -> Tuple[float, float, float]:
    """p2 - p1 with Newcombe's hybrid score interval (method 10), all as fractions."""
    p1, p2 = k1 / n1, k2 / n2
    l1, u1 = wilson(k1, n1, z)
    l2, u2 = wilson(k2, n2, z)
    d = p2 - p1
    return d, d - math.sqrt((p2 - l2) ** 2 + (u1 - p1) ** 2), d + math.sqrt((u2 - p2) ** 2 + (p1 - l1) ** 2)


def lift_delta(e1: float, v1: float, e2: float, v2: float, z: float = 1.96) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """e2 / e1 - 1 with a delta-method interval, from two independent estimates and their variances (fractions).
    Gradient of e2/e1 is (1/e1, -e2/e1^2). None when the control estimate is 0."""
    if e1 <= 0:
        return None, None, None
    se = math.sqrt(v2 / (e1 * e1) + e2 * e2 * v1 / e1 ** 4)
    r = e2 / e1 - 1
    return r, r - z * se, r + z * se


def relative_lift(k1: float, n1: float, k2: float, n2: float, z: float = 1.96) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """p2 / p1 - 1 with a delta-method interval (fractions). None when the control has no conversions."""
    p1, p2 = k1 / n1, k2 / n2
    return lift_delta(p1, p1 * (1 - p1) / n1, p2, p2 * (1 - p2) / n2, z)


def two_prop_z(k1: float, n1: float, k2: float, n2: float) -> Tuple[Optional[float], float]:
    """Pooled two-proportion z test: (z, two-sided p)."""
    if not n1 or not n2:
        return None, 1.0
    p1, p2 = k1 / n1, k2 / n2
    p = (k1 + k2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if se == 0:
        return 0.0, 1.0
    z = (p2 - p1) / se
    return z, _p_two(z)


# --------------------------------------------------------------------------
# ratio metrics (per-user rows, clustered by user)
# --------------------------------------------------------------------------

def ratio_stats(num: Sequence[float], den: Sequence[float]) -> Dict[str, Any]:
    """R = sum(num) / sum(den) over users, with the delta-method variance clustered by user:
    Var(R) ~ (s_yy - 2 R s_xy + R^2 s_xx) / (n mean(x)^2), sample (co)variances over users (Deng, Knoblich & Lu 2018,
    "Applying the Delta Method in Metric Analytics")."""
    n = len(num)
    sx, sy = sum(den), sum(num)
    if n < 2 or sx <= 0:
        return {"n": n, "num": sy, "den": sx, "ratio": (sy / sx) if sx else None, "var": None, "se": None}
    r = sy / sx
    mx = sx / n
    resid = [y - r * x for y, x in zip(num, den)]          # mean 0 by construction
    var = sum(e * e for e in resid) / (n - 1) / (n * mx * mx)
    return {"n": n, "num": sy, "den": sx, "ratio": r, "var": var, "se": math.sqrt(var)}


# --------------------------------------------------------------------------
# multiple comparisons
# --------------------------------------------------------------------------

def holm(pvalues: Sequence[float]) -> List[float]:
    """Holm step-down adjusted p-values (family-wise error), in the input order."""
    m = len(pvalues)
    order = sorted(range(m), key=lambda i: pvalues[i])
    adj = [0.0] * m
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * pvalues[i]))
        adj[i] = running
    return adj


def bh(pvalues: Sequence[float]) -> List[float]:
    """Benjamini-Hochberg adjusted p-values (false discovery rate), in the input order."""
    m = len(pvalues)
    order = sorted(range(m), key=lambda i: pvalues[i], reverse=True)
    adj = [0.0] * m
    running = 1.0
    for idx, i in enumerate(order):
        rank = m - idx
        running = min(running, pvalues[i] * m / rank)
        adj[i] = min(1.0, running)
    return adj


def adjust(pvalues: Sequence[float], correction: str = "holm") -> List[float]:
    if correction not in CORRECTIONS:
        raise ValueError(f"correction must be one of {', '.join(CORRECTIONS)}")
    if len(pvalues) < 2:
        return list(pvalues)
    return holm(pvalues) if correction == "holm" else bh(pvalues)


# --------------------------------------------------------------------------
# Bayesian view, SRM, sequential
# --------------------------------------------------------------------------

def _mc(samplers: Dict[str, Callable[[random.Random], float]], order: List[str], control: str, seed: int,
        draws: int, prior: str) -> Dict[str, Any]:
    if draws < 1 or draws * len(order) > MC_WORK:
        raise ValueError(f"the Bayesian view supports at most {MC_WORK:,} draws across all arms "
                         f"({len(order)} arms x {draws:,} draws asked)")
    rng = random.Random(seed)
    samples = {nm: [samplers[nm](rng) for _ in range(draws)] for nm in order}
    best = {nm: 0 for nm in order}
    for i in range(draws):
        best[max(order, key=lambda nm: samples[nm][i])] += 1
    c = samples[control]
    out = {"prior": prior, "draws": draws, "seed": seed, "p_best": {nm: _r(best[nm] / draws, 4) for nm in order},
           "vs_control": {}}
    for nm in order:
        if nm == control:
            continue
        v = samples[nm]
        out["vs_control"][nm] = {
            "p_beats_control": _r(sum(1 for a, b in zip(c, v) if b > a) / draws, 4),
            "expected_loss_ship": _r(sum(max(a - b, 0.0) for a, b in zip(c, v)) / draws, 6),
            "expected_loss_keep": _r(sum(max(b - a, 0.0) for a, b in zip(c, v)) / draws, 6)}
    return out


def bayes(arms: List[Tuple[str, float, float]], control: str, seed: int = 7, draws: int = DRAWS) -> Dict[str, Any]:
    """Beta(1,1) prior, Beta(1 + k, 1 + n - k) posterior per arm, seeded Monte Carlo. For each non-control arm:
    P(beats control), expected loss if you ship it (E[max(control - arm, 0)]) and if you keep the control."""
    samplers = {nm: (lambda rng, k=k, n=n: rng.betavariate(1 + k, 1 + n - k)) for nm, k, n in arms}
    return _mc(samplers, [a[0] for a in arms], control, seed, draws, "Beta(1,1)")


def srm(counts: Dict[str, float], split: Optional[Sequence[float]] = None) -> Dict[str, Any]:
    """Chi-square goodness of fit of the arm sizes against the planned split (default equal)."""
    names = list(counts)
    total = sum(counts.values())
    weights = list(split) if split else [1.0] * len(names)
    if len(weights) != len(names):
        raise ValueError(f"--split has {len(weights)} parts but the data has {len(names)} variants")
    try:
        weights = [float(w) for w in weights]
    except (TypeError, ValueError):
        raise ValueError("--split parts must be numbers")
    if any(not math.isfinite(w) or w <= 0 for w in weights):
        raise ValueError("--split parts must be positive, finite numbers")
    sw = sum(weights)
    if not math.isfinite(sw):
        raise ValueError("--split parts are too large")
    expected = {nm: total * w / sw for nm, w in zip(names, weights)}
    chi = sum((counts[nm] - expected[nm]) ** 2 / expected[nm] for nm in names if expected[nm] > 0)
    p = chi2_sf(chi, len(names) - 1) if len(names) > 1 else 1.0
    status = "fail" if p < SRM_FAIL_P else "warning" if p < SRM_WARN_P else "ok"
    note = {"fail": "Sample ratio mismatch: the arms are not the sizes the split planned (p < 0.001). Something broke "
                    "the randomization or the tracking, so the result can't be trusted. Find the cause before reading the "
                    "lift.",
            "warning": "The arm sizes are a little off the planned split (p < 0.01). Not proof of a problem, but check "
                       "the assignment and tracking before you rely on the result.",
            "ok": "Arm sizes match the planned split."}[status]
    return {"chi_square": _r(chi, 4), "df": len(names) - 1, "p_value": _r(p, 6), "status": status,
            "flagged": status != "ok", "trusted": status != "fail",
            "observed": {nm: int(counts[nm]) for nm in names},
            "expected": {nm: _r(expected[nm], 1) for nm in names},
            "planned_split": [_r(w / sw, 4) for w in weights], "note": note}


def msprt_lambda(theta: float, v: float, tau2: float) -> float:
    """Mixture likelihood ratio for a difference theta_hat ~ N(theta, V) under a N(0, tau2) mixing prior
    (Johari et al. 2017): sqrt(V / (V + tau2)) * exp(tau2 theta^2 / (2 V (V + tau2)))."""
    ll = msprt_log_lambda(theta, v, tau2)
    return math.exp(ll) if ll < 700 else math.inf


def msprt_log_lambda(theta: float, v: float, tau2: float) -> float:
    """log of msprt_lambda, so a huge test (z around 40 or more) does not overflow."""
    if v is None or v <= 0:
        return 0.0
    return 0.5 * math.log(v / (v + tau2)) + tau2 * theta * theta / (2 * v * (v + tau2))


def prop_look(k1: float, n1: float, k2: float, n2: float) -> Tuple[float, float]:
    """(theta, V) for control-vs-variant conversion at one look: theta = p2 - p1, V = p1q1/n1 + p2q2/n2."""
    if not n1 or not n2:
        return 0.0, 0.0
    p1, p2 = k1 / n1, k2 / n2
    return p2 - p1, p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2


def msprt(looks: List[Tuple[float, float]], tau: Optional[float] = None, scale: float = 0.0) -> Dict[str, Any]:
    """Always-valid p-value across cumulative looks, each (theta_hat, V) for the variant-minus-control difference.

    p_n = min(p_{n-1}, 1 / Lambda_n) with p_0 = 1, where Lambda_n is the mSPRT mixture likelihood ratio with the
    normal approximation and a N(0, tau^2) mixing prior (Johari, Koomen, Pekelis & Walsh 2017, "Peeking at A/B Tests:
    Why it matters, and what to do about it", KDD). It stays valid however often you look, so stopping the first day
    it dips below alpha does not inflate false positives. tau defaults to 10% of `scale`; `analyze` passes the pooled
    rate at the first look, so tau is fixed before any later look and appending a day never changes an earlier
    p-value.

    p_up and p_down take the same running minimum over only the looks where the variant was ahead (up) or behind
    (down). Each is at least the two-sided p, so each is still always valid, and a ship verdict needs p_up: an early
    significant loss can't turn into evidence for a later gain."""
    if not looks:
        return {"looks": 0, "p_values": [], "p_value": 1.0, "p_up": 1.0, "p_down": 1.0}
    if tau is None:
        tau = max(0.1 * scale, 1e-4)
    tau2 = tau * tau
    p, up, down, seq = 1.0, 1.0, 1.0, []
    for theta, v in looks:
        ll = msprt_log_lambda(theta, v, tau2)
        q = 1.0 if ll <= 0 else math.exp(-ll)               # 1 / Lambda in log space: no overflow at huge n
        p = min(p, q)
        if theta > 0:
            up = min(up, q)
        elif theta < 0:
            down = min(down, q)
        seq.append(_r(p, 6))
    return {"looks": len(looks), "tau": _r(tau, 6), "p_values": seq, "p_value": seq[-1], "p_up": _r(up, 6),
            "p_down": _r(down, 6), "method": "mSPRT, normal approximation, N(0, tau^2) mixture (Johari et al. 2017)"}


# --------------------------------------------------------------------------
# continuous metrics
# --------------------------------------------------------------------------

def _mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _var(xs: Sequence[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = _mean(xs)
    return sum((x - m) ** 2 for x in xs) / (len(xs) - 1)


def welch(a: Sequence[float], b: Sequence[float], alpha: float = 0.05) -> Dict[str, Any]:
    """Welch's t test on mean(b) - mean(a) with its (1 - alpha) interval."""
    n1, n2 = len(a), len(b)
    m1, m2 = _mean(a), _mean(b)
    v1, v2 = _var(a), _var(b)
    out: Dict[str, Any] = {"n_control": n1, "n_variant": n2, "mean_control": _r(m1), "mean_variant": _r(m2),
                           "diff": _r(m2 - m1)}
    if n1 < 2 or n2 < 2:
        return {**out, "t": None, "df": None, "p_value": None, "lo": None, "hi": None}
    se2 = v1 / n1 + v2 / n2
    if se2 <= 0:
        return {**out, "t": None, "df": None, "p_value": 1.0 if m1 == m2 else 0.0, "lo": _r(m2 - m1), "hi": _r(m2 - m1)}
    se = math.sqrt(se2)
    t = (m2 - m1) / se
    df = se2 * se2 / ((v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))
    q = t_ppf(1 - alpha / 2, df)
    rel = (m2 - m1) / m1 if m1 else None
    return {**out, "t": _r(t, 4), "df": _r(df, 2), "p_value": _r(t_two_sided_p(t, df), 6), "se": _r(se),
            "lo": _r(m2 - m1 - q * se), "hi": _r(m2 - m1 + q * se), "lift_pct": _r(100 * rel, 3) if rel is not None else None}


def cuped(values: Dict[str, List[float]], pre: Dict[str, List[Optional[float]]]) -> Dict[str, Any]:
    """CUPED (Deng et al. 2013): Y_adj = Y - theta (X - mean X), theta = cov(Y, X) / var(X) over all users pooled.
    A missing pre-period value is set to the pooled mean, so that user is not adjusted."""
    xs_all = [x for nm in pre for x in pre[nm] if x is not None]
    if len(xs_all) < 3:
        return {"applied": False, "reason": "too few pre-period values"}
    mx = _mean(xs_all)
    ys, xs = [], []
    for nm in values:
        for y, x in zip(values[nm], pre[nm]):
            ys.append(y)
            xs.append(mx if x is None else x)
    vx = _var(xs)
    if vx <= 0:
        return {"applied": False, "reason": "pre-period values do not vary"}
    my = _mean(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (len(xs) - 1)
    theta = cov / vx
    adjusted = {nm: [y - theta * ((mx if x is None else x) - mx) for y, x in zip(values[nm], pre[nm])] for nm in values}
    vy = _var(ys)
    vadj = _var([y for nm in adjusted for y in adjusted[nm]])
    return {"applied": True, "theta": _r(theta), "variance_reduction": _r(1 - vadj / vy, 4) if vy > 0 else None,
            "adjusted": adjusted}


# --------------------------------------------------------------------------
# CUPAC: CUPED with a pre-experiment covariate such as a simulated chance of converting
# --------------------------------------------------------------------------

def _mapping_rates(obj: Any) -> Dict[str, float]:
    """{segment: rate}, {rates: {...}} or [{key|segment, rate|convert_yes}] -> {segment (casefolded): rate}."""
    if isinstance(obj, dict) and isinstance(obj.get("rates"), dict):
        obj = obj["rates"]
    out: Dict[str, float] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            x = _num(v)
            if x is not None:
                out[str(k).strip().casefold()] = x
    elif isinstance(obj, list):
        for row in obj:
            if not isinstance(row, dict):
                continue
            k = row.get("key") if row.get("key") is not None else row.get("segment")
            x = next((_num(row.get(f)) for f in ("rate", "expected_convert_yes", "convert_yes") if _num(row.get(f)) is not None), None)
            if k is not None and x is not None:
                out[str(k).strip().casefold()] = x
    if not out:
        raise ValueError("the covariate map has no {segment: rate} entries")
    return out


def run_segment_rates(run_dir: str) -> Dict[str, float]:
    """A run's simulated would-convert share per segment (summary.json marketing.by_segment), for CUPAC."""
    path = os.path.join(run_dir, "summary.json")
    if not os.path.isfile(path):
        raise ValueError(f"covariate run {run_dir} has no summary.json")
    rows = ((_read_json(path) or {}).get("marketing") or {}).get("by_segment") or []
    try:
        return _mapping_rates(rows)
    except ValueError:
        raise ValueError(f"covariate run {run_dir} has no simulated rate per segment (summary.json marketing.by_segment)")


def _covariate_values(parsed: Dict[str, Any], rows: List[Dict[str, Any]], covariate: Any, covariate_run: Optional[str],
                      segment_field: Optional[str]) -> Tuple[Dict[str, List[Optional[float]]], Dict[str, Any]]:
    """Per-arm covariate values aligned with the per-user rows, and where they came from."""
    km = _keymap(rows)
    run_name = os.path.basename(os.path.abspath(covariate_run)) if covariate_run else None
    mapping, col = None, None
    if isinstance(covariate, dict) or isinstance(covariate, list):
        mapping, how = _mapping_rates(covariate), "segment map you supplied"
    elif isinstance(covariate, str) and covariate.strip():
        if _norm(covariate) in km:
            col, how = km[_norm(covariate)], f"column {km[_norm(covariate)]}"
        elif covariate.lower().endswith(".json") and os.path.isfile(covariate):
            mapping, how = _mapping_rates(_read_json(covariate)), f"segment map {os.path.basename(covariate)}"
        else:
            raise ValueError(f"covariate column '{covariate}' is not in the data (and is not a segment map file)")
    elif covariate_run:
        if not os.path.isdir(covariate_run):
            raise ValueError(f"covariate run folder not found: {covariate_run}")
        mapping, how = run_segment_rates(covariate_run), "simulated would-convert share per segment"
    else:
        raise ValueError("give a covariate column, a segment map or a covariate run")
    seg_key, scaled = None, False
    if mapping is not None:
        # a per-segment rate map written in % (34.5): read as 0-1 shares. Only a map whose values all sit in 0-100
        # with one above 1 counts; per-user columns (counts, revenue) keep their own units.
        if any(x > 1 for x in mapping.values()) and all(0 <= x <= 100 for x in mapping.values()):
            mapping, scaled = {k: x / 100.0 for k, x in mapping.items()}, True
        seg_key = km.get(_norm(segment_field or "segment"))
        if seg_key is None:
            raise ValueError(f"a per-segment covariate needs a '{segment_field or 'segment'}' column to join on")
    vals: Dict[str, List[Optional[float]]] = {}
    missing = 0
    for nm in parsed["order"]:
        out = []
        for r in parsed["arms"][nm]["raw"]:
            if col:
                x = _num(r.get(col))
            else:
                x = mapping.get(str(r.get(seg_key) if r.get(seg_key) is not None else "").strip().casefold())
            missing += x is None
            out.append(x)
        vals[nm] = out
    meta = {"source": how, "join": f"by {seg_key}" if seg_key else "per user", "missing": missing,
            "percent_to_share": scaled,
            "run": run_name, "evidence": "simulated" if (run_name or mapping is not None and covariate_run) else "supplied",
            "label": (f"Covariate from simulation run {run_name} (simulated). It was fixed before the test, so it cannot "
                      "bias the estimate; it only narrows the interval as far as it predicts conversion."
                      if run_name else "Covariate you supplied. It must be fixed before the test started, or it can "
                                       "bias the estimate.")}
    return vals, meta


def cupac(parsed: Dict[str, Any], rows: List[Dict[str, Any]], control: str, variants: List[str], covariate: Any,
          covariate_run: Optional[str], segment_field: Optional[str], alpha: float) -> Dict[str, Any]:
    """CUPED on the 0/1 conversion with a pre-experiment covariate: theta = cov(Y, X) / var(X) pooled, Y_adj =
    Y - theta (X - mean X), Welch on the adjusted values. Reports the variance cut and how much the interval shrank."""
    if parsed["kind"] != "per_user":
        return {"applied": False, "reason": "CUPAC needs per-user rows {variant, converted, covariate or segment}; "
                                            "totals do not carry the per-person spread."}
    xs, meta = _covariate_values(parsed, rows, covariate, covariate_run, segment_field)
    ys = {nm: parsed["arms"][nm]["ys"] for nm in parsed["order"]}
    cup = cuped(ys, xs)
    out: Dict[str, Any] = {**meta, "applied": bool(cup.get("applied"))}
    if not cup.get("applied"):
        out["reason"] = cup.get("reason")
        return out
    adj = cup["adjusted"]
    vy = _var([y for nm in ys for y in ys[nm]])
    out.update(theta=cup["theta"], variance_reduction=cup["variance_reduction"], comparisons={},
               method="CUPED with the covariate (CUPAC), Welch t on the adjusted conversion")
    pooled_x = [x for nm in xs for x in xs[nm] if x is not None]
    out["covariate_mean"] = _r(_mean(pooled_x), 4)
    if len(pooled_x) > 2 and vy > 0:
        mx, my = _mean(pooled_x), _mean([y for nm in ys for y in ys[nm]])
        pairs = [(x, y) for nm in ys for x, y in zip(xs[nm], ys[nm]) if x is not None]
        sx = math.sqrt(_var([p[0] for p in pairs])) if len(pairs) > 1 else 0
        cov = sum((x - mx) * (y - my) for x, y in pairs) / (len(pairs) - 1) if len(pairs) > 1 else 0
        out["correlation"] = _r(cov / (sx * math.sqrt(vy)), 4) if sx > 0 else None
    for nm in variants:
        raw, ad = welch(ys[control], ys[nm], alpha), welch(adj[control], adj[nm], alpha)
        wr = (raw["hi"] - raw["lo"]) if raw.get("hi") is not None else None
        wa = (ad["hi"] - ad["lo"]) if ad.get("hi") is not None else None
        bal = welch([x for x in xs[control] if x is not None], [x for x in xs[nm] if x is not None], alpha)
        mc, mv = _mean(adj[control]), _mean(adj[nm])
        vc, vv = _var(adj[control]) / len(adj[control]), _var(adj[nm]) / len(adj[nm])
        rel, rlo, rhi = lift_delta(mc, vc, mv, vv)
        out["comparisons"][nm] = {
            "raw": {k: raw.get(k) for k in ("diff", "lo", "hi", "se", "p_value")},
            "adjusted": {k: ad.get(k) for k in ("diff", "lo", "hi", "se", "t", "df", "p_value")},
            "lift": (rel, rlo, rhi),
            "interval_shrink": _r(1 - wa / wr, 4) if wr and wa is not None else None,
            "balance_p": bal.get("p_value"),
            "balance_flag": bal.get("p_value") is not None and bal["p_value"] < SRM_FAIL_P}
    if any(c["balance_flag"] for c in out["comparisons"].values()):
        out["warning"] = ("The covariate differs between arms (p < 0.001). A covariate fixed before the test should be "
                          "balanced by randomization; check that it was not measured after people saw a variant.")
    return out


# --------------------------------------------------------------------------
# group sequential design: Lan-DeMets alpha spending
# --------------------------------------------------------------------------

SPENDINGS = ("obf", "pocock", "ld-obf", "ld-pocock")
GS_GRID = 401             # grid points per look for the recursive integration (Simpson's rule)
GS_SEARCH_GRID = 101      # coarser grid for the root searches; the answer gets one final pass at GS_GRID
GS_TAIL = 9.0             # the normal increment kernel is cut at 9 SD (density below 3e-18 of the peak)
MAX_LOOKS = 10            # the integration is O(looks x grid^2) per pass; it runs inside synchronous API requests
_SQRT2PI = math.sqrt(2 * math.pi)
MSPRT_VS_GS = ("Pick group sequential when the number of looks and the end date are fixed before the test: it keeps "
               "more power. Pick mSPRT (--sequential) when you may look at any time or stop for reasons outside the "
               "plan: its p-values stay valid however often you look, at the cost of a wider read at the end.")
SPENDING_LABELS = {
    "obf": "O'Brien-Fleming (classical shape c / sqrt(t), c solved so the total is alpha)",
    "pocock": "Pocock (classical constant boundary, solved so the total is alpha)",
    "ld-obf": "Lan-DeMets alpha spending, O'Brien-Fleming type",
    "ld-pocock": "Lan-DeMets alpha spending, Pocock type"}


def alpha_spent(t: float, alpha: float = 0.05, spending: str = "ld-obf") -> float:
    """Cumulative two-sided alpha spent at information fraction t, symmetric boundaries with alpha / 2 per side
    (Lan & DeMets 1983). O'Brien-Fleming type: per side 2 - 2 Phi(z_(1-a/4) / sqrt(t)); Pocock type: a ln(1 + (e - 1) t)."""
    spending = spending if spending.startswith("ld-") else "ld-" + spending
    if spending not in SPENDINGS:
        raise ValueError(f"spending must be one of {', '.join(SPENDINGS)}")
    if t <= 0:
        return 0.0
    t = min(1.0, t)
    if spending == "ld-obf":
        return min(alpha, 2 * (2 - 2 * _phi(_z(1 - alpha / 4) / math.sqrt(t))))
    return alpha * math.log(1 + (math.e - 1) * t)


def check_looks(looks: Any, lowest: int = 2) -> int:
    """looks as an int within [lowest, MAX_LOOKS], or a ValueError that says why the cap exists."""
    looks = int(looks)
    if looks > MAX_LOOKS:
        raise ValueError(f"looks must be at most {MAX_LOOKS}: the boundaries are integrated look by look and more "
                         f"looks would take too long (use mSPRT, sequential, to look at any time)")
    if looks < lowest:
        raise ValueError(f"looks must be between {lowest} and {MAX_LOOKS}")
    return looks


def _fractions(looks: int, fractions: Optional[Sequence[float]] = None) -> List[float]:
    looks = check_looks(looks, 1)
    if not fractions:
        return [k / looks for k in range(1, looks + 1)]
    ts = [float(x) for x in fractions]
    if len(ts) != looks:
        raise ValueError(f"give one information fraction per look ({looks}), e.g. 0.25,0.5,0.75,1")
    if any(b <= a for a, b in zip(ts, ts[1:])) or ts[0] <= 0 or abs(ts[-1] - 1) > 1e-9:
        raise ValueError("information fractions must increase and end at 1")
    return ts


def _grid(lim: float, n: int) -> Tuple[List[float], List[float]]:
    n = n if n % 2 else n + 1
    h = 2 * lim / (n - 1)
    xs = [-lim + i * h for i in range(n)]
    ws = [h / 3 * (1 if i in (0, n - 1) else 4 if i % 2 else 2) for i in range(n)]
    return xs, ws


def _dens(x: float) -> float:
    return math.exp(-0.5 * x * x) / _SQRT2PI


class _Paths:
    """Density of the score S_k = Z_k sqrt(t_k) over the paths that have not crossed yet (Brownian motion with drift
    `drift` per unit information), carried from look to look by convolution with the normal increment (Armitage,
    McPherson & Rowe 1969) and integrated with Simpson's rule."""

    def __init__(self, drift: float = 0.0, grid: int = GS_GRID):
        self.drift, self.grid, self.t, self.xs, self.mass = drift, grid, 0.0, None, None

    def exit(self, b: float, t: float) -> Tuple[float, float]:
        """(upper, lower) chance of first crossing |Z| >= b at information t."""
        c, st = b * math.sqrt(t), math.sqrt(t)
        if self.xs is None:
            mu = self.drift * t
            return 1 - _phi((c - mu) / st), _phi((-c - mu) / st)
        sd, mu = math.sqrt(t - self.t), self.drift * (t - self.t)
        up = sum(m * (1 - _phi((c - u - mu) / sd)) for u, m in zip(self.xs, self.mass))
        lo = sum(m * _phi((-c - u - mu) / sd) for u, m in zip(self.xs, self.mass))
        return up, lo

    def advance(self, b: float, t: float) -> None:
        """Keep the paths with |Z| < b at information t."""
        c = b * math.sqrt(t)
        nxs, nws = _grid(c, self.grid)
        if self.xs is None:
            st, mu = math.sqrt(t), self.drift * t
            f = [_dens((x - mu) / st) / st for x in nxs]
        else:
            sd, mu = math.sqrt(t - self.t), self.drift * (t - self.t)
            k, norm, reach = -0.5 / (sd * sd), 1 / (sd * _SQRT2PI), GS_TAIL * sd
            xs, mass, exp, f = self.xs, self.mass, math.exp, []
            for s in nxs:                                 # inner loop kept flat: it is the hot path
                v = s - mu
                lo, hi = bisect.bisect_left(xs, v - reach), bisect.bisect_right(xs, v + reach)
                f.append(norm * sum([m * exp(k * (v - u) * (v - u)) for u, m in zip(xs[lo:hi], mass[lo:hi])]))
        self.xs, self.mass, self.t = nxs, [w * v for w, v in zip(nws, f)], t


def _crossing(bounds: Sequence[float], ts: Sequence[float], drift: float = 0.0, grid: int = GS_GRID) -> List[Tuple[float, float]]:
    paths, out = _Paths(drift, grid), []
    for k, (b, t) in enumerate(zip(bounds, ts)):
        out.append(paths.exit(b, t))
        if k < len(ts) - 1:
            paths.advance(b, t)
    return out


def _shape(spending: str, ts: Sequence[float]) -> List[float]:
    """Boundary shape t^(Delta - 1/2) of the Wang-Tsiatis family: Delta 0 is O'Brien-Fleming, 1/2 is Pocock."""
    return [1 / math.sqrt(t) if spending == "obf" else 1.0 for t in ts]


def _solve_constant(spending: str, ts: Sequence[float], alpha: float, grid: int) -> float:
    """c with P(|Z_k| >= c * shape_k at some look) = alpha under the null; regula falsi (Illinois) on a bracket at
    the coarse GS_SEARCH_GRID, then one Newton step at the full grid (slope from the coarse grid)."""
    shape = _shape(spending, ts)
    coarse = min(grid, GS_SEARCH_GRID)

    def total(c: float, g: int = coarse) -> float:
        return sum(u + l for u, l in _crossing([c * s for s in shape], ts, 0.0, g)) - alpha

    lo, hi = _z(1 - alpha / 2) * 0.8, _z(1 - alpha / 2) * 2.0
    flo, fhi = total(lo), total(hi)
    side = 0
    c = hi
    for _ in range(40):
        c = (lo * fhi - hi * flo) / (fhi - flo)
        fc = total(c)
        if abs(fc) < 1e-9 * alpha:
            break
        if fc > 0:
            lo, flo = c, fc
            if side == 1:
                fhi /= 2
            side = 1
        else:
            hi, fhi = c, fc
            if side == -1:
                flo /= 2
            side = -1
    if grid > coarse:                                   # one final pass at full resolution
        h = 1e-4 * c
        slope = (total(c + h) - total(c - h)) / (2 * h)
        if slope < 0:
            c -= total(c, grid) / slope
    return c


def _ld_bounds(spending: str, ts: Sequence[float], alpha: float, grid: int) -> List[float]:
    """Lan-DeMets: each boundary by bisection so the chance of first crossing at that look equals the alpha spent
    since the last look."""
    cum = [alpha_spent(t, alpha, spending) for t in ts]
    paths, bounds = _Paths(0.0, grid), []
    for k, t in enumerate(ts):
        target = cum[k] - (cum[k - 1] if k else 0.0)
        if k == 0:
            b = _z(1 - target / 2) if target > 0 else 12.0
        elif target <= 0:
            b = 12.0
        else:
            lo, hi = 0.0, 12.0
            for _ in range(64):
                mid = (lo + hi) / 2
                if sum(paths.exit(mid, t)) > target:
                    lo = mid
                else:
                    hi = mid
            b = (lo + hi) / 2
        bounds.append(b)
        if k < len(ts) - 1:
            paths.advance(b, t)
    return bounds


@functools.lru_cache(maxsize=64)
def _bounds_cached(looks: int, alpha: float, spending: str, fractions: Tuple[float, ...], grid: int) -> Tuple[float, ...]:
    ts = list(fractions)
    if spending in ("obf", "pocock"):
        c = _solve_constant(spending, ts, alpha, grid)
        return tuple(c * s for s in _shape(spending, ts))
    return tuple(_ld_bounds(spending, ts, alpha, grid))


def gs_boundaries(looks: int, alpha: float = 0.05, spending: str = "obf", fractions: Optional[Sequence[float]] = None,
                  grid: int = GS_GRID) -> Dict[str, Any]:
    """Two-sided efficacy boundaries in z per look. obf / pocock: the classical shapes (c / sqrt(t) and a constant)
    with c solved by the recursive integration so the total false-positive chance is alpha; they need the looks at
    the planned information fractions. ld-obf / ld-pocock: Lan-DeMets alpha spending, which tolerates looks that come
    earlier or later than planned (pass the real fractions)."""
    if spending not in SPENDINGS:
        raise ValueError(f"spending must be one of {', '.join(SPENDINGS)}")
    ts = _fractions(looks, fractions)
    bounds = list(_bounds_cached(len(ts), float(alpha), spending, tuple(ts), int(grid)))
    cross = _crossing(bounds, ts, 0.0, grid)
    cum, acc = [], 0.0
    for u, l in cross:
        acc += u + l
        cum.append(acc)
    return {"looks": len(ts), "spending": spending, "alpha": alpha, "fractions": [_r(t, 4) for t in ts],
            "method": SPENDING_LABELS[spending] + f"; recursive normal integration, {grid} grid points per look",
            "boundaries": [{"look": i + 1, "fraction": _r(t, 4), "z": _r(b, 4), "nominal_p": _r(2 * (1 - _phi(b)), 6),
                            "alpha_spent": _r(cum[i], 6)} for i, (t, b) in enumerate(zip(ts, bounds))]}


def gs_reject_prob(bounds: Sequence[float], fractions: Sequence[float], drift: float, grid: int = 201) -> float:
    """Chance of crossing the upper boundary at some look when S_k = drift * t_k + W(t_k)."""
    return sum(u for u, _ in _crossing(bounds, fractions, drift, grid))


def gs_inflation(design: Dict[str, Any], power: float = 0.8) -> float:
    """Maximum sample size of the group sequential design over the fixed-horizon one at the same power:
    (drift needed / (z_(1-a/2) + z_power))^2, the drift found by bisection."""
    bounds = [b["z"] for b in design["boundaries"]]
    ts = [b["fraction"] for b in design["boundaries"]]
    fixed = _z(1 - design["alpha"] / 2) + _z(power)
    lo, hi = fixed * 0.9, fixed * 1.6
    for _ in range(24):                                 # bracket width 0.7 * fixed / 2^24: far below the rounding
        mid = (lo + hi) / 2
        if gs_reject_prob(bounds, ts, mid, GS_SEARCH_GRID) < power:
            lo = mid
        else:
            hi = mid
    return ((lo + hi) / 2 / fixed) ** 2


# --------------------------------------------------------------------------
# input
# --------------------------------------------------------------------------

def load_rows(source: Any) -> List[Dict[str, Any]]:
    """Rows from a list, a {rows: [...]} object, or a .csv / .json path (read with actuals.py's reader)."""
    if isinstance(source, dict):
        source = source.get("rows") or source.get("data") or []
    if isinstance(source, list):
        if any(not isinstance(r, dict) for r in source):
            raise ValueError("every row must be an object")
        return source
    if isinstance(source, str):
        if not os.path.isfile(source):
            raise ValueError(f"data file not found: {source}")
        return _cli("actuals")._rows(source)
    raise ValueError("data must be rows, {rows: [...]} or a .csv / .json path")


def _norm(k: Any) -> str:
    return str(k).strip().lower().replace(" ", "_")


def _keymap(rows: List[Dict[str, Any]]) -> Dict[str, str]:
    """lower-case, trimmed column name -> the column name as written."""
    out: Dict[str, str] = {}
    for r in rows:
        for k in r:
            out.setdefault(_norm(k), k)
    return out


def _pick(km: Dict[str, str], wanted: Optional[str], candidates: Sequence[str], what: str) -> Optional[str]:
    if wanted:
        key = km.get(_norm(wanted))
        if key is None:
            raise ValueError(f"column '{wanted}' ({what}) is not in the data; columns: {', '.join(km.values())}")
        return key
    return next((km[c] for c in candidates if c in km), None)


_DIR_LOWER = ("lower", "lower_is_better", "down")
_DIR_HIGHER = ("higher", "higher_is_better", "up")


def _margin(token: str) -> Optional[Dict[str, Any]]:
    """'0.5pp' -> half a percentage point; '2%' or '-2%' -> 2% of the control's value; '0.004' -> 0.004 in the
    metric's own units (a share for 0/1 metrics). The sign is ignored: the direction says which way is worse."""
    t = str(token).strip().lower().replace(" ", "")
    unit = "absolute"
    if t.endswith("pp"):
        unit, t = "pp", t[:-2]
    elif t.endswith("%"):
        unit, t = "relative", t[:-1]
    try:
        v = abs(float(t))
    except ValueError:
        return None
    if not math.isfinite(v) or v == 0:
        return None
    return {"value": v, "unit": unit, "text": str(token).strip()}


def guardrail_parts(g: str) -> Tuple[str, bool, Optional[Dict[str, Any]]]:
    """'refunds' -> ('refunds', lower is better by name, no margin); 'retention:higher'; 'refunds:0.5pp:lower';
    'retention:-2%:higher'. A margin turns the guardrail into a one-sided non-inferiority test."""
    parts = [p.strip() for p in str(g).split(":")]
    name, lower, margin = parts[0], None, None
    for p in parts[1:]:
        if not p:
            continue
        if p.lower() in _DIR_LOWER:
            lower = True
        elif p.lower() in _DIR_HIGHER:
            lower = False
        else:
            m = _margin(p)
            if m is None:
                raise ValueError(f"guardrail '{g}': '{p}' is neither a direction (higher, lower) nor a margin "
                                 "(0.5pp, 2%, 0.004)")
            margin = m
    if lower is None:
        lower = any(w in name.lower() for w in LOWER_IS_BETTER)
    return name, lower, margin


def _guardrail_spec(g: str) -> Tuple[str, bool]:
    """'refunds' -> ('refunds', lower is better by name); 'retention:higher' / 'refunds:lower' set it explicitly."""
    name, lower, _ = guardrail_parts(g)
    return name, lower


def _gkey(km: Dict[str, str], g: str) -> str:
    gk = km.get(_norm(g))
    if gk is None:
        raise ValueError(f"guardrail column '{g}' is not in the data")
    return gk


def _ids_vary(rows: List[Dict[str, Any]], vkey: str, ukey: str) -> bool:
    """True when some arm holds more than one distinct id: real per-user rows. An account id that is the same on
    every row of an arm (Google Ads 'Customer ID') is not a user id."""
    seen: Dict[str, set] = {}
    for r in rows:
        arm = str(r.get(vkey) if r.get(vkey) is not None else "").strip()
        uid = r.get(ukey)
        if arm and uid not in (None, ""):
            ids = seen.setdefault(arm, set())
            ids.add(str(uid).strip())
            if len(ids) > 1:
                return True
    return False


def _parse(rows: List[Dict[str, Any]], metric: Optional[str], exposure: Optional[str],
           guardrails: Sequence[str], per_user: bool = False) -> Dict[str, Any]:
    if not rows:
        raise ValueError("no rows")
    km = _keymap(rows)
    vkey = _pick(km, None, VARIANT_FIELDS, "variant")
    if not vkey:
        raise ValueError("rows need a variant column (variant, arm, group, version or bucket)")
    gspecs = [_guardrail_spec(g) for g in guardrails if str(g).strip()]
    gkeys = {g: _gkey(km, g) for g, _ in gspecs}
    dkey = km.get("date") or km.get("day")
    ukey = next((km[c] for c in USER_FIELDS if c in km), None)
    order: List[str] = []

    def arm_name(r: Dict[str, Any]) -> str:
        return str(r.get(vkey) if r.get(vkey) is not None else "").strip()

    # ratio metric per user: numerator / denominator, or a user id next to exposure + metric columns
    if ("numerator" in km and "denominator" in km) or (ukey and "converted" not in km and
                                                       _pick(km, exposure, EXPOSURE_FIELDS, "exposure") and
                                                       _pick(km, metric, METRIC_FIELDS, "metric") and
                                                       (per_user or _ids_vary(rows, vkey, ukey))):
        nkey = km.get("numerator") if "numerator" in km and not metric else _pick(km, metric, METRIC_FIELDS, "metric")
        ekey = km.get("denominator") if "denominator" in km and not exposure else _pick(km, exposure, EXPOSURE_FIELDS, "exposure")
        val, pre = km.get("value") or km.get("revenue"), km.get("pre_value")
        users: Dict[str, Dict[str, Dict[str, Any]]] = {}
        dated_rows: Dict[str, List[Tuple[str, str, float, float]]] = {}
        for line, r in enumerate(rows, 1):
            name = arm_name(r)
            if not name:
                continue
            y, x = _num(r.get(nkey)), _num(r.get(ekey))
            if y is None or x is None or y < 0 or x < 0:
                raise ValueError(f"row {line}: {nkey} and {ekey} must be non-negative numbers")
            if name not in users:
                order.append(name)
                users[name], dated_rows[name] = {}, []
            uid = str(r.get(ukey)) if ukey and r.get(ukey) not in (None, "") else f"row{line}"
            u = users[name].setdefault(uid, {"num": 0.0, "den": 0.0, "value": 0.0, "pre": None,
                                             "g": {g: 0.0 for g, _ in gspecs}})
            u["num"] += y
            u["den"] += x
            if val:
                u["value"] += _num(r.get(val)) or 0.0
            if pre and u["pre"] is None:
                u["pre"] = _num(r.get(pre))
            for g, _ in gspecs:
                u["g"][g] += _num(r.get(gkeys[g])) or 0.0
            if dkey:
                dated_rows[name].append((str(r.get(dkey) or "")[:10], uid, y, x))
        arms: Dict[str, Dict[str, Any]] = {}
        for name in order:
            us = list(users[name].values())
            arms[name] = {"n": len(us), "num": [u["num"] for u in us], "den": [u["den"] for u in us],
                          "k": sum(u["num"] for u in us), "values": [u["value"] for u in us],
                          "pre": [u["pre"] for u in us], "g": {g: [u["g"][g] for u in us] for g, _ in gspecs},
                          "rows": dated_rows[name]}
        return {"kind": "ratio", "order": order, "arms": arms, "metric": f"{nkey} / {ekey}", "exposure": "users",
                "numerator": nkey, "denominator": ekey, "has_value": bool(val), "has_pre": bool(pre),
                "value_field": val, "gspecs": gspecs, "dated": bool(dkey), "clustered_by": ukey or "row"}

    user_rows = "converted" in km or (metric is None and exposure is None and "value" in km and
                                       not any(c in km for c in EXPOSURE_FIELDS))
    if user_rows:
        ckey = _pick(km, metric if metric and _norm(metric) != "conversions" else None, ("converted",), "conversion")
        val, pre = km.get("value") or km.get("revenue"), km.get("pre_value")
        arms = {}
        for r in rows:
            name = arm_name(r)
            if not name:
                continue
            if name not in arms:
                order.append(name)
                arms[name] = {"k": 0, "n": 0, "values": [], "pre": [], "dates": [], "ys": [], "raw": [],
                              "g": {g: [] for g, _ in gspecs}}
            a = arms[name]
            conv = (_flag(r.get(ckey)) if ckey else 0) or 0
            a["n"] += 1
            a["k"] += conv
            a["ys"].append(float(conv))
            a["raw"].append(r)
            if dkey:
                a["dates"].append((str(r.get(dkey) or "")[:10], conv, 1))
            if val:
                a["values"].append(_num(r.get(val)) or 0.0)
            if pre:
                a["pre"].append(_num(r.get(pre)))
            for g, _ in gspecs:
                a["g"][g].append(_num(r.get(gkeys[g])) or 0.0)
        return {"kind": "per_user", "order": order, "arms": arms, "metric": ckey or "converted", "exposure": "users",
                "has_conversion": ckey is not None, "has_value": bool(val), "has_pre": bool(pre), "value_field": val, "gspecs": gspecs, "dated": bool(dkey)}

    ekey = _pick(km, exposure, EXPOSURE_FIELDS, "exposure")
    mkey = _pick(km, metric, METRIC_FIELDS, "metric")
    if not ekey:
        raise ValueError("aggregate rows need an exposure column: " + ", ".join(EXPOSURE_FIELDS))
    if not mkey:
        raise ValueError("aggregate rows need a metric column (" + ", ".join(METRIC_FIELDS) + ") or --metric")
    rkey = km.get("revenue") or km.get("value")
    arms = {}
    for line, r in enumerate(rows, 1):
        name = arm_name(r)
        if not name:
            continue
        n, k = _num(r.get(ekey)), _num(r.get(mkey))
        if n is None or k is None or n < 0 or k < 0:
            raise ValueError(f"row {line}: {ekey} and {mkey} must be non-negative numbers")
        if k > n:
            raise ValueError(f"row {line}: {mkey} ({k:g}) is more than {ekey} ({n:g})")
        if name not in arms:
            order.append(name)
            arms[name] = {"k": 0.0, "n": 0.0, "revenue": 0.0, "dates": [], "g": {g: 0.0 for g, _ in gspecs}}
        a = arms[name]
        a["n"] += n
        a["k"] += k
        if rkey:
            a["revenue"] += _num(r.get(rkey)) or 0.0
        if dkey:
            a["dates"].append((str(r.get(dkey) or "")[:10], k, n))
        for g, _ in gspecs:
            a["g"][g] += _num(r.get(gkeys[g])) or 0.0
    return {"kind": "aggregate", "order": order, "arms": arms, "metric": mkey, "exposure": ekey,
            "has_revenue": bool(rkey), "revenue_field": rkey, "gspecs": gspecs, "dated": bool(dkey)}


# --------------------------------------------------------------------------
# one comparison engine for proportions and ratios
# --------------------------------------------------------------------------

def _est(parsed: Dict[str, Any], nm: str) -> Tuple[Optional[float], Optional[float]]:
    """(estimate, variance of the estimate) for one arm."""
    a = parsed["arms"][nm]
    if parsed["kind"] == "ratio":
        s = ratio_stats(a["num"], a["den"])
        return s["ratio"], s["var"]
    if not a["n"]:
        return None, None
    p = a["k"] / a["n"]
    return p, p * (1 - p) / a["n"]


def _arm_rows(parsed: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for nm in parsed["order"]:
        a = parsed["arms"][nm]
        if parsed["kind"] == "ratio":
            s = ratio_stats(a["num"], a["den"])
            r, se = s["ratio"], s["se"]
            lo = r - 1.96 * se if r is not None and se is not None else None
            hi = r + 1.96 * se if r is not None and se is not None else None
            out.append({"variant": nm, "n": int(a["n"]), "conversions": _r(s["num"], 4), "denominator": _r(s["den"], 4),
                        "rate": _r(r), "pct": _r(100 * r, 3) if r is not None else None,
                        "lo": _r(100 * lo, 3) if lo is not None else None, "hi": _r(100 * hi, 3) if hi is not None else None,
                        "interval": "delta method, clustered by user"})
            continue
        lo, hi = wilson(a["k"], a["n"])
        p = a["k"] / a["n"] if a["n"] else None
        out.append({"variant": nm, "n": int(a["n"]), "conversions": int(a["k"]), "rate": _r(p),
                    "pct": _r(100 * p, 3) if p is not None else None,
                    "lo": _r(100 * lo, 3) if lo is not None else None, "hi": _r(100 * hi, 3) if hi is not None else None,
                    "interval": "Wilson"})
    return out


def _compare(parsed: Dict[str, Any], control: str, nm: str) -> Dict[str, Any]:
    c, v = parsed["arms"][control], parsed["arms"][nm]
    if not v["n"]:
        raise ValueError(f"variant {nm} has no visitors")
    if parsed["kind"] == "ratio":
        e1, v1 = _est(parsed, control)
        e2, v2 = _est(parsed, nm)
        if e1 is None or e2 is None or v1 is None or v2 is None:
            raise ValueError(f"{nm} or {control} has too few users (or no {parsed['denominator']}) for a ratio")
        d = e2 - e1
        se = math.sqrt(v1 + v2)
        dlo, dhi = d - 1.96 * se, d + 1.96 * se
        zstat = d / se if se > 0 else 0.0
        p = _p_two(zstat) if se > 0 else 1.0
        rel, rlo, rhi = lift_delta(e1, v1, e2, v2)
        dmeth, zmeth = "delta method, clustered by user", "Wald z on the ratio (delta-method variance)"
    else:
        d, dlo, dhi = newcombe(c["k"], c["n"], v["k"], v["n"])
        rel, rlo, rhi = relative_lift(c["k"], c["n"], v["k"], v["n"])
        zstat, p = two_prop_z(c["k"], c["n"], v["k"], v["n"])
        dmeth, zmeth = "Newcombe hybrid score", "pooled two-proportion z"
    return {"variant": nm, "control": control,
            "diff_points": {"value": _r(100 * d, 4), "lo": _r(100 * dlo, 4), "hi": _r(100 * dhi, 4), "method": dmeth},
            "lift_pct": {"value": _r(100 * rel, 3) if rel is not None else None,
                         "lo": _r(100 * rlo, 3) if rlo is not None else None,
                         "hi": _r(100 * rhi, 3) if rhi is not None else None, "method": "delta method"},
            "z": _r(zstat, 4) if zstat is not None else None, "p_value": _r(p, 6), "test": zmeth}


def _undated(parsed: Dict[str, Any]) -> Tuple[int, int]:
    """(dated rows, undated rows) across all arms when the data has a date column."""
    if not parsed.get("dated"):
        return 0, 0
    key = "rows" if parsed["kind"] == "ratio" else "dates"
    days = [d[0] for a in parsed["arms"].values() for d in a[key]]
    blank = sum(1 for d in days if not d)
    return len(days) - blank, blank


def _looks(parsed: Dict[str, Any], control: str, variant: str) -> Tuple[List[Tuple[float, float]], float]:
    """Cumulative (theta_hat, V) per date (one look at the totals when the rows are undated), and the pooled rate of
    both arms at the first look, which sets the default mSPRT prior before any later look exists."""
    looks, first = _looks_raw(parsed, control, variant)
    return looks, first if first is not None else _pooled(parsed, [control, variant])


def _looks_raw(parsed: Dict[str, Any], control: str, variant: str) -> Tuple[List[Tuple[float, float]], Optional[float]]:
    arms = parsed["arms"]
    if parsed["kind"] == "ratio":
        days = sorted({d[0] for nm in (control, variant) for d in arms[nm]["rows"] if d[0]}) if parsed.get("dated") else []
        if len(days) > 1:
            out, first = [], None
            for day in days:
                st = {}
                for nm in (control, variant):
                    us: Dict[str, List[float]] = {}
                    for dd, uid, y, x in arms[nm]["rows"]:
                        if dd and dd <= day:
                            u = us.setdefault(uid, [0.0, 0.0])
                            u[0] += y
                            u[1] += x
                    st[nm] = ratio_stats([u[0] for u in us.values()], [u[1] for u in us.values()])
                if st[control]["var"] is None or st[variant]["var"] is None:
                    continue
                if first is None:
                    den = st[control]["den"] + st[variant]["den"]
                    first = (st[control]["num"] + st[variant]["num"]) / den if den else 0.0
                out.append((st[variant]["ratio"] - st[control]["ratio"], st[control]["var"] + st[variant]["var"]))
            if out:
                return out, first
        e1, v1 = _est(parsed, control)
        e2, v2 = _est(parsed, variant)
        return [((e2 or 0) - (e1 or 0), (v1 or 0) + (v2 or 0))], None
    if parsed.get("dated"):
        days = sorted({d[0] for nm in (control, variant) for d in arms[nm]["dates"] if d[0]})
        if len(days) > 1:
            by_day = {d: {control: [0.0, 0.0], variant: [0.0, 0.0]} for d in days}
            for nm in (control, variant):
                for day, k, n in arms[nm]["dates"]:
                    if day:
                        by_day[day][nm][0] += k
                        by_day[day][nm][1] += n
            cum = {control: [0.0, 0.0], variant: [0.0, 0.0]}
            out, first = [], None
            for d in days:
                for nm in (control, variant):
                    cum[nm][0] += by_day[d][nm][0]
                    cum[nm][1] += by_day[d][nm][1]
                if first is None:
                    n = cum[control][1] + cum[variant][1]
                    first = (cum[control][0] + cum[variant][0]) / n if n else 0.0
                out.append(prop_look(cum[control][0], cum[control][1], cum[variant][0], cum[variant][1]))
            return out, first
    c, v = arms[control], arms[variant]
    return [prop_look(c["k"], c["n"], v["k"], v["n"])], None


def _pooled(parsed: Dict[str, Any], names: Sequence[str]) -> float:
    arms = parsed["arms"]
    if parsed["kind"] == "ratio":
        den = sum(sum(arms[nm]["den"]) for nm in names)
        return sum(sum(arms[nm]["num"]) for nm in names) / den if den else 0.0
    n = sum(arms[nm]["n"] for nm in names)
    return sum(arms[nm]["k"] for nm in names) / n if n else 0.0


# --------------------------------------------------------------------------
# planning
# --------------------------------------------------------------------------

def n_per_arm(p1: float, p2: float, alpha: float = 0.05, power: float = 0.8) -> float:
    """Standard two-proportion sample size per arm (two-sided, equal arms, unpooled under the alternative)."""
    if not (0 < p1 < 1 and 0 < p2 < 1) or p1 == p2:
        raise ValueError("rates must be between 0 and 1 and differ")
    za, zb = _z(1 - alpha / 2), _z(power)
    pbar = (p1 + p2) / 2
    num = za * math.sqrt(2 * pbar * (1 - pbar)) + zb * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))
    return num * num / ((p2 - p1) ** 2)


def mde_for_n(baseline: float, n: float, alpha: float = 0.05, power: float = 0.8) -> Optional[float]:
    """Smallest absolute lift (upward) detectable with n per arm, by bisection on the sample-size formula."""
    if n <= 0 or not 0 < baseline < 1:
        return None
    lo, hi = 1e-9, 1 - baseline - 1e-9
    if hi <= lo or n_per_arm(baseline, baseline + hi, alpha, power) > n:
        return None
    for _ in range(100):
        mid = (lo + hi) / 2
        if n_per_arm(baseline, baseline + mid, alpha, power) > n:
            lo = mid
        else:
            hi = mid
    return hi


def _alpha_eff(alpha: float, arms: int) -> float:
    return alpha / (arms - 1) if arms > 2 else alpha


def plan(baseline_rate: float, mde_abs: Optional[float] = None, mde_rel: Optional[float] = None,
         alpha: float = 0.05, power: float = 0.8, arms: int = 2, daily_traffic: Optional[float] = None,
         n: Optional[float] = None, looks: Optional[int] = None, spending: str = "obf",
         fractions: Optional[Sequence[float]] = None) -> Dict[str, Any]:
    """People needed per arm to detect the effect, the total, days at daily_traffic (all arms together), and the
    smallest detectable effect at fixed n (n per arm, or what 7 / 14 / 28 days of traffic give). With more than two
    arms alpha is split across the comparisons (Bonferroni), which is what Holm needs at worst."""
    b = float(baseline_rate)
    if b > 1:
        b /= 100.0                          # 3 means 3%
    if not 0 < b < 1:
        raise ValueError("baseline must be a rate between 0 and 1 (0.03 = 3%)")
    arms = max(2, int(arms))
    a_eff = _alpha_eff(alpha, arms)
    out: Dict[str, Any] = {"baseline": _r(b), "alpha": alpha, "alpha_per_comparison": _r(a_eff), "power": power,
                           "arms": arms, "formula": "two-proportion, two-sided: n = (z_(1-a/2) sqrt(2 p(1-p)) + "
                                                    "z_(1-b) sqrt(p1 q1 + p2 q2))^2 / (p2 - p1)^2"}
    if mde_abs is None and mde_rel is not None:
        mde_abs = b * float(mde_rel)
    if mde_abs is not None:
        mde_abs = float(mde_abs)
        if mde_abs == 0:
            raise ValueError("the effect to detect must not be 0")
        p2 = b + mde_abs
        if not 0 < p2 < 1:
            raise ValueError("baseline plus the effect must stay between 0 and 1")
        need = math.ceil(n_per_arm(b, p2, a_eff, power))
        out.update({"mde_abs": _r(mde_abs), "mde_rel": _r(mde_abs / b, 4), "target_rate": _r(p2),
                    "n_per_arm": need, "total": need * arms})
        if daily_traffic:
            out["days"] = math.ceil(need * arms / float(daily_traffic))
            out["daily_traffic"] = daily_traffic
    if n:
        m = mde_for_n(b, float(n), a_eff, power)
        out["at_n"] = {"n_per_arm": int(n), "mde_abs": _r(m), "mde_rel": _r(m / b, 4) if m else None}
    if daily_traffic:
        out["mde_by_duration"] = []
        for days in (7, 14, 28):
            per_arm = float(daily_traffic) * days / arms
            m = mde_for_n(b, per_arm, a_eff, power)
            out["mde_by_duration"].append({"days": days, "n_per_arm": int(per_arm), "mde_abs": _r(m),
                                           "mde_rel": _r(m / b, 4) if m else None})
    if "n_per_arm" not in out and "at_n" not in out and "mde_by_duration" not in out and not looks:
        raise ValueError("give an effect to detect (mde_abs or mde_rel), a fixed n, or daily traffic")
    if looks:
        out["group_sequential"] = sequential_plan(int(looks), a_eff, power, spending, fractions, out.get("n_per_arm"),
                                                  arms, daily_traffic)
    return out


def sequential_plan(looks: int, alpha: float = 0.05, power: float = 0.8, spending: str = "obf",
                    fractions: Optional[Sequence[float]] = None, n_fixed: Optional[int] = None, arms: int = 2,
                    daily_traffic: Optional[float] = None) -> Dict[str, Any]:
    """Boundaries per look and the maximum sample size: the fixed-horizon n times the inflation factor that keeps the
    same power with the planned looks."""
    looks = check_looks(looks)
    design = gs_boundaries(looks, alpha, spending, fractions)
    infl = gs_inflation(design, power)
    out: Dict[str, Any] = {**design, "inflation": _r(infl, 4), "power": power, "when_to_use": MSPRT_VS_GS}
    if n_fixed:
        max_n = math.ceil(n_fixed * infl)
        out.update(n_fixed_per_arm=n_fixed, max_n_per_arm=max_n, max_total=max_n * arms)
        for b in out["boundaries"]:
            b["n_per_arm"] = math.ceil(max_n * b["fraction"])
            if daily_traffic:
                b["day"] = math.ceil(b["n_per_arm"] * arms / float(daily_traffic))
        if daily_traffic:
            out["days"] = math.ceil(max_n * arms / float(daily_traffic))
    return out


def _need_more(parsed: Dict[str, Any], control: str, variant: str, rel_target: float, alpha_eff: float,
               power: float) -> Optional[int]:
    """More people per arm needed to detect a relative lift of rel_target on the control's rate."""
    if not rel_target or not math.isfinite(rel_target):
        return None                           # a zero target has no sample size (min_lift=0 and no gap seen)
    arms = parsed["arms"]
    c, v = arms[control], arms[variant]
    e1, _ = _est(parsed, control)
    if not e1 or e1 <= 0:
        return None
    if parsed["kind"] == "ratio":
        _, v1 = _est(parsed, control)
        _, v2 = _est(parsed, variant)
        if v1 is None or v2 is None:
            return None
        s2 = v1 * c["n"] + v2 * v["n"]            # per-user variances of the two arms
        delta = abs(e1 * rel_target)
        need = (_z(1 - alpha_eff / 2) + _z(power)) ** 2 * s2 / (delta * delta)
    else:
        p2 = e1 * (1 + rel_target)
        if not 0 < p2 < 1 or not 0 < e1 < 1 or p2 == e1:
            return None
        need = n_per_arm(e1, p2, alpha_eff, power)
    return max(0, math.ceil(need - min(c["n"], v["n"])))


# --------------------------------------------------------------------------
# analysis
# --------------------------------------------------------------------------

def _resolve_control(order: List[str], control: Optional[str]) -> str:
    if control is None:
        return order[0]
    want = str(control).strip()
    if want in order:
        return want
    match = [nm for nm in order if nm.casefold() == want.casefold()]
    if not match:
        raise ValueError(f"control '{control}' is not a variant; variants: {', '.join(order)}")
    if len(match) > 1:
        raise ValueError(f"control '{control}' matches {', '.join(match)} when case is ignored; give the exact name")
    return match[0]


def analyze(data: Any, control: Optional[str] = None, split: Optional[Sequence[float]] = None,
            metric: Optional[str] = None, exposure: Optional[str] = None, guardrails: Sequence[str] = (),
            sequential: bool = False, seed: int = 7, alpha: float = 0.05, power: float = 0.8,
            tau: Optional[float] = None, min_lift: float = MIN_LIFT, correction: str = "holm",
            segment_field: Optional[str] = None, draws: int = DRAWS, per_user: bool = False,
            covariate: Any = None, covariate_run: Optional[str] = None, look: Optional[int] = None,
            looks: Optional[int] = None, spending: str = "obf", fractions: Optional[Sequence[float]] = None) -> Dict[str, Any]:
    """Analyse a real A/B test. See the module docstring for what each part means. per_user=True reads rows with a
    user id next to exposure and metric columns as per-user ratio rows even when each arm has one id.
    covariate / covariate_run: CUPAC. look of looks (spending, fractions): read against a group sequential boundary."""
    if correction not in CORRECTIONS:
        raise ValueError(f"correction must be one of {', '.join(CORRECTIONS)}")
    if looks is not None or look is not None:
        if looks is None or look is None:
            raise ValueError("a group sequential read needs both look and looks (e.g. look 2 of 4)")
        looks, look = check_looks(looks), int(look)
        if not 1 <= look <= looks:
            raise ValueError("look must be between 1 and looks")
        if sequential:
            raise ValueError("choose one: group sequential boundaries (look of looks) or always-valid mSPRT (sequential)")
        if spending not in SPENDINGS:
            raise ValueError(f"spending must be one of {', '.join(SPENDINGS)}")
    rows = load_rows(data)
    parsed = _parse(rows, metric, exposure, guardrails, per_user)
    order, arms = parsed["order"], parsed["arms"]
    if len(order) < 2:
        raise ValueError(f"need at least two variants, found {len(order)}: {', '.join(order) or 'none'}")
    if len(order) > MAX_ARMS:
        raise ValueError(f"at most {MAX_ARMS} variants per test, found {len(order)}. Is the variant column right?")
    control = _resolve_control(order, control)
    if arms[control]["n"] <= 0:
        raise ValueError("the control has no visitors")
    variants = [nm for nm in order if nm != control]
    multi = len(order) > 2

    comps = [_compare(parsed, control, nm) for nm in variants]
    cup = None
    if covariate is not None or covariate_run:
        cup = cupac(parsed, rows, control, variants, covariate, covariate_run, segment_field, alpha)
        if cup.get("applied"):
            for c in comps:
                cc = cup["comparisons"][c["variant"]]
                ad, (rel, rlo, rhi) = cc["adjusted"], cc["lift"]
                c["raw"] = {k: c[k] for k in ("diff_points", "lift_pct", "z", "p_value", "test")}
                c["diff_points"] = {"value": _r(100 * ad["diff"], 4), "lo": _r(100 * ad["lo"], 4),
                                    "hi": _r(100 * ad["hi"], 4), "method": "CUPAC (CUPED with the covariate), Welch"}
                c["lift_pct"] = {"value": _r(100 * rel, 3) if rel is not None else None,
                                 "lo": _r(100 * rlo, 3) if rlo is not None else None,
                                 "hi": _r(100 * rhi, 3) if rhi is not None else None, "method": "delta method"}
                c["z"], c["p_value"] = ad["t"], ad["p_value"]
                c["test"] = "Welch t on the CUPAC-adjusted conversion"
                c["interval_shrink"] = cc["interval_shrink"]
            for v in cup["comparisons"].values():
                v["lift"] = [_r(x, 6) if x is not None else None for x in v["lift"]]
    adj = adjust([c["p_value"] for c in comps], correction) if multi else [c["p_value"] for c in comps]
    for c, a in zip(comps, adj):
        c["p_adjusted"] = _r(a, 6)

    seq = None
    if sequential:
        dated, undated = _undated(parsed)
        if dated and undated:
            raise ValueError(f"--sequential needs a date on every row: {undated} of {dated + undated} rows have none. "
                             "Fill in the dates or drop those rows, so the looks and the effect use the same rows.")
        seq = {"comparisons": {}}
        for c in comps:
            seq_looks, first_rate = _looks(parsed, control, c["variant"])
            seq["comparisons"][c["variant"]] = msprt(seq_looks, tau, first_rate)
        sc = [seq["comparisons"][c["variant"]] for c in comps]

        def _adj(ps: List[float]) -> List[float]:
            return adjust(ps, correction) if multi else ps
        for c, m, a, up, down in zip(comps, sc, _adj([m["p_value"] for m in sc]), _adj([m["p_up"] for m in sc]),
                                     _adj([m["p_down"] for m in sc])):
            c["sequential_p"] = m["p_value"]
            c["sequential_p_adjusted"] = _r(a, 6)
            c["sequential_p_up_adjusted"] = _r(up, 6)
            c["sequential_p_down_adjusted"] = _r(down, 6)
        seq["note"] = ("Always-valid p-values (mSPRT): safe to read at every look, so stopping when one dips below "
                       f"{alpha:g} does not inflate false positives. They are larger than the fixed-horizon p-values; "
                       "that is the price of peeking. A variant counts as better (or worse) only on looks where it was "
                       "ahead (or behind). The default prior is set from the pooled rate at the first look.")
        if not parsed.get("dated") or not dated:
            seq["note"] += " The data has no dates, so there is one look (the totals)."
    for c in comps:
        dv = c["diff_points"]["value"] or 0
        c["direction"] = "better" if dv > 0 else "worse" if dv < 0 else "same"
        if not sequential:
            c["significant"] = c["p_adjusted"] < alpha
            continue
        # sequential evidence must point the same way as the effect now: an early significant loss never ships B
        up, down = c["sequential_p_up_adjusted"], c["sequential_p_down_adjusted"]
        used = {"better": up, "worse": down}.get(c["direction"], c["sequential_p_adjusted"])
        c["sequential_p_used"] = used
        c["significant"] = c["direction"] != "same" and used < alpha
        if not c["significant"] and min(up, down) < alpha:
            was = "better" if up < alpha else "worse"
            now = {"better": "ahead", "worse": "behind"}.get(c["direction"], "level")
            c["sequential_note"] = (f"Earlier looks showed {c['variant']} significantly {was} than {control}, but it is "
                                    f"{now} now and the later looks do not show that with sequential evidence.")
    gs = None
    if looks:
        a_eff = _alpha_eff(alpha, len(order))
        design = gs_boundaries(looks, a_eff, spending, fractions)
        b = design["boundaries"][look - 1]["z"]
        for c in comps:
            z = abs(c["z"] or 0)
            c["group_sequential"] = {"look": look, "of": looks, "boundary_z": b, "abs_z": _r(z, 4), "crossed": z >= b}
            c["significant"] = z >= b
        gs = {**design, "look": look, "boundary_now": b, "nominal_p_now": _r(2 * (1 - _phi(b)), 6),
              "interim": look < looks, "alpha_per_comparison": _r(a_eff, 6),
              "note": (f"Look {look} of {looks}: a variant wins or loses only when |z| reaches {b:.3g} (nominal p "
                       f"{2 * (1 - _phi(b)):.2g}). The p-values above are fixed-horizon and are not used for the "
                       "decision at this look." + (f" With {len(order)} arms alpha is split across the comparisons "
                                                   "(Bonferroni)." if multi else "") + " " + MSPRT_VS_GS)}

    if parsed["kind"] == "ratio":
        samplers = {}
        for nm in order:
            e, v = _est(parsed, nm)
            samplers[nm] = (lambda rng, e=e or 0.0, s=math.sqrt(v or 0.0): rng.gauss(e, s))
        by = _mc(samplers, order, control, seed, draws, "flat prior, normal approximation to the delta-method estimate")
    else:
        by = bayes([(nm, arms[nm]["k"], arms[nm]["n"]) for nm in order], control, seed, draws)
    for c in comps:
        c["bayes"] = by["vs_control"][c["variant"]]

    srm_res = srm({nm: arms[nm]["n"] for nm in order}, split)

    out: Dict[str, Any] = {
        "schema_version": VERSION, "evidence": "real", "note": REAL_NOTE,
        "input": {"kind": parsed["kind"], "rows": len(rows), "metric": parsed["metric"], "exposure": parsed["exposure"],
                  "variants": order, "alpha": alpha, "power": power, "seed": seed, "sequential": bool(sequential),
                  "split": srm_res["planned_split"], "correction": correction, "min_lift": min_lift,
                  **({"clustered_by": parsed["clustered_by"]} if parsed["kind"] == "ratio" else {})},
        "control": control, "arms": _arm_rows(parsed), "comparisons": comps,
        "correction": ({"holm": "Holm (family-wise error)", "bh": "Benjamini-Hochberg (false discovery rate)"}[correction]
                       if multi else "none (two arms)"),
        "bayes": {k: by[k] for k in ("prior", "draws", "seed", "p_best")},
        "srm": srm_res, "sequential": seq, "revenue": _revenue(parsed, control, variants, alpha),
        "guardrails": _guardrails(parsed, control, variants, alpha, guardrails),
        "covariate": ({k: v for k, v in cup.items() if k != "comparisons"} if cup else None),
        "group_sequential": gs}
    seg = segment_field if segment_field is not None else ("segment" if "segment" in _keymap(rows) else None)
    out["segments"] = (_segments(rows, seg, metric, exposure, control, correction, alpha,
                                 per_user or parsed["kind"] == "ratio", parsed) if seg else None)
    if parsed["kind"] == "per_user" and not parsed.get("has_conversion"):
        out["input"]["conversion_column"] = None
        out["note"] += (" The rows have no conversion column, so the conversion rates shown are not measured; the "
                        "verdict reads the value per user instead.")
    out["verdict"] = _verdict(out, parsed, alpha, power, min_lift)
    out["does_not_show"] = _does_not_show(out)
    return out


def _segments(rows: List[Dict[str, Any]], field: str, metric: Optional[str], exposure: Optional[str], control: str,
              correction: str, alpha: float, per_user: bool = False,
              full: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The main comparison inside each segment, corrected across every segment and arm. Exploratory only. A segment
    whose rows read as a different kind of test (metric or analysis unit) than the full test is skipped, and a
    variant that can't be compared in a segment is skipped on its own."""
    km = _keymap(rows)
    key = km.get(_norm(field))
    if key is None:
        raise ValueError(f"segment column '{field}' is not in the data")
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(str(r.get(key) if r.get(key) not in (None, "") else "(blank)").strip(), []).append(r)
    found, skipped = [], []
    for name, sub in groups.items():
        try:
            parsed = _parse(sub, metric, exposure, (), per_user)
            if full is not None and (parsed["kind"], parsed["metric"], parsed.get("clustered_by")) != \
                    (full["kind"], full["metric"], full.get("clustered_by")):
                raise ValueError(f"its rows read as a {parsed['kind']} test of {parsed['metric']}, not the full test's "
                                 f"{full['kind']} test of {full['metric']}")
            if control not in parsed["order"] or len(parsed["order"]) < 2:
                raise ValueError("the control or every variant is missing in this segment")
            arm_rows = {a["variant"]: a for a in _arm_rows(parsed)}
        except (ValueError, ZeroDivisionError) as e:
            skipped.append({"segment": name, "reason": str(e)})
            continue
        for nm in parsed["order"]:
            if nm == control:
                continue
            try:
                c = _compare(parsed, control, nm)
            except (ValueError, ZeroDivisionError) as e:
                skipped.append({"segment": name, "variant": nm, "reason": str(e)})
                continue
            found.append({"segment": name, "variant": nm, "n_control": arm_rows[control]["n"],
                          "n_variant": arm_rows[nm]["n"], "control_pct": arm_rows[control]["pct"],
                          "variant_pct": arm_rows[nm]["pct"], "diff_points": c["diff_points"],
                          "lift_pct": c["lift_pct"], "p_value": c["p_value"], "label": "exploratory"})
    adj = adjust([f["p_value"] for f in found], correction) if found else []
    for f, a in zip(found, adj):
        f["p_adjusted"] = _r(a, 6)
        f["significant"] = a < alpha
    return {"field": key, "exploratory": True, "correction": correction, "comparisons_corrected": len(found),
            "rows": found, "skipped": skipped,
            "note": f"Exploratory: each segment re-runs the test on a slice, corrected across all {len(found)} segment and "
                    f"arm comparisons ({'Holm' if correction == 'holm' else 'Benjamini-Hochberg'}). Use it to pick the "
                    "next test, not to ship to one segment."}


def _revenue(parsed: Dict[str, Any], control: str, variants: List[str], alpha: float) -> Optional[Dict[str, Any]]:
    arms = parsed["arms"]
    if parsed["kind"] == "aggregate":
        if not parsed.get("has_revenue"):
            return None
        return {"field": parsed["revenue_field"], "tested": False,
                "per_exposure": {nm: _r(arms[nm]["revenue"] / arms[nm]["n"], 4) if arms[nm]["n"] else None
                                 for nm in [control, *variants]},
                "note": "Revenue per visitor from totals only. Testing it needs per-user rows (variant, converted, value), "
                        "because the spread of revenue between people is not in the totals."}
    if not parsed.get("has_value"):
        return None
    values = {nm: arms[nm]["values"] for nm in [control, *variants]}
    res: Dict[str, Any] = {"field": parsed["value_field"], "tested": True, "method": "Welch t test on mean value per user",
                           "comparisons": {}}
    cup = None
    if parsed.get("has_pre"):
        cup = cuped(values, {nm: arms[nm]["pre"] for nm in values})
        res["cuped"] = {k: v for k, v in cup.items() if k != "adjusted"}
    for nm in variants:
        row = {"raw": welch(values[control], values[nm], alpha)}
        if cup and cup.get("applied"):
            row["cuped"] = welch(cup["adjusted"][control], cup["adjusted"][nm], alpha)
        main = row.get("cuped") or row["raw"]
        row["significant"] = main.get("p_value") is not None and main["p_value"] < alpha
        res["comparisons"][nm] = row
    return res


def _non_inferiority(diff: float, se: Optional[float], margin_abs: float, lower_better: bool,
                     alpha: float) -> Dict[str, Any]:
    """One-sided non-inferiority on diff = variant - control. Lower is better: passes when the upper (1 - alpha)
    bound sits below +margin. Higher is better: passes when the lower bound sits above -margin."""
    zq = _z(1 - alpha)
    se = se or 0.0
    if lower_better:
        bound = diff + zq * se
        passed = bound < margin_abs
        p = _phi((diff - margin_abs) / se) if se > 0 else (0.0 if diff < margin_abs else 1.0)
    else:
        bound = diff - zq * se
        passed = bound > -margin_abs
        p = 1 - _phi((diff + margin_abs) / se) if se > 0 else (0.0 if diff > -margin_abs else 1.0)
    return {"test": "one-sided non-inferiority, Wald z", "alpha_one_sided": alpha, "bound": bound, "p_value": _r(p, 6),
            "passed": bool(passed)}


def _guardrails(parsed: Dict[str, Any], control: str, variants: List[str], alpha: float,
                specs: Sequence[str] = ()) -> List[Dict[str, Any]]:
    """Each guardrail per variant. Without a margin: a two-sided test where a significant move the wrong way is harm.
    With a margin (name:margin[:direction]): a one-sided non-inferiority test, which passes only when the data rule
    out a loss bigger than the margin."""
    arms = parsed["arms"]
    margins = {}
    for g in specs:
        if str(g).strip():
            name, _, m = guardrail_parts(g)
            margins[name] = m
    out = []
    for g, lower_better in parsed["gspecs"]:
        m = margins.get(g)
        for nm in variants:
            c, v = arms[control], arms[nm]
            row: Dict[str, Any] = {"metric": g, "variant": nm, "lower_is_better": lower_better,
                                   "margin": m["text"] if m else None}
            share = True
            if parsed["kind"] == "aggregate":
                kc, kv = c["g"][g], v["g"][g]
                if kc > c["n"] or kv > v["n"]:
                    row.update({"control": None, "variant_value": None, "unit": "% of exposure", "p_value": None,
                                "skipped": True, "harmed": False, "passed": False if m else True,
                                "note": f"Skipped {g}: its total is larger than the {parsed['exposure']} in an arm, so it is "
                                        "an amount, not a count of people. Amounts need per-user rows (variant, "
                                        f"converted, {g}) to be tested."
                                        + (" Its non-inferiority margin could not be checked, so it does not pass." if m else "")})
                    out.append(row)
                    continue
                _, p = two_prop_z(kc, c["n"], kv, v["n"])
                pc, pv = kc / c["n"], kv / v["n"]
                row.update({"control": _r(100 * pc, 4), "variant_value": _r(100 * pv, 4), "unit": "% of exposure",
                            "p_value": _r(p, 6)})
                diff, base = pv - pc, pc
                se = math.sqrt(pc * (1 - pc) / c["n"] + pv * (1 - pv) / v["n"])
            else:
                xs, ys = c["g"][g], v["g"][g]
                if all(x in (0.0, 1.0) for x in xs + ys):
                    _, p = two_prop_z(sum(xs), len(xs), sum(ys), len(ys))
                    row.update({"control": _r(100 * _mean(xs), 4), "variant_value": _r(100 * _mean(ys), 4),
                                "unit": "% of users", "p_value": _r(p, 6)})
                    pc, pv = _mean(xs), _mean(ys)
                    se = math.sqrt(pc * (1 - pc) / len(xs) + pv * (1 - pv) / len(ys)) if xs and ys else 0.0
                else:
                    w = welch(xs, ys, alpha)
                    p = w["p_value"] if w["p_value"] is not None else 1.0
                    row.update({"control": w["mean_control"], "variant_value": w["mean_variant"], "unit": "mean per user",
                                "p_value": w["p_value"]})
                    share, se = False, w.get("se")
                diff, base = _mean(ys) - _mean(xs), _mean(xs)
            worse = diff > 0 if lower_better else diff < 0
            row["harmed"] = bool(worse and p < alpha)
            if not m:
                row["passed"] = not row["harmed"]
                row["note"] = (f"{g} got significantly worse under {nm}." if row["harmed"] else
                               f"No significant harm to {g} under {nm}.")
                out.append(row)
                continue
            if m["unit"] == "pp" and not share:
                raise ValueError(f"guardrail {g}: a pp margin needs a 0/1 or count-per-exposure metric; {g} is a mean "
                                 "per user, so give a relative margin (2%) or an absolute one (0.5)")
            margin_abs = m["value"] / 100 if m["unit"] == "pp" else m["value"] / 100 * abs(base) if m["unit"] == "relative" else m["value"]
            ni = _non_inferiority(diff, se, margin_abs, lower_better, alpha)
            scale, unit = (100, "points") if share else (1, "per user")
            ni["bound"] = _r(scale * ni["bound"], 4)
            ni["margin_abs"] = _r(scale * margin_abs, 4)
            ni["unit"] = unit
            row["non_inferiority"] = ni
            row["passed"] = ni["passed"]
            side = "upper" if lower_better else "lower"
            limit = f"{'+' if lower_better else '-'}{ni['margin_abs']:g} {unit}"
            row["note"] = (f"{g} under {nm} is no worse than the margin {m['text']}: the one-sided {100 * (1 - alpha):g}% "
                           f"{side} bound of the change, {ni['bound']:+g} {unit}, is inside {limit}." if ni["passed"] else
                           f"{g} under {nm} did not pass non-inferiority at {m['text']}: the one-sided "
                           f"{100 * (1 - alpha):g}% {side} bound of the change, {ni['bound']:+g} {unit}, reaches past "
                           f"{limit}. That does not prove harm; it means a loss bigger than the margin is not ruled out.")
            out.append(row)
    return out


def _verdict(res: Dict[str, Any], parsed: Dict[str, Any], alpha: float, power: float, min_lift: float) -> Dict[str, Any]:
    control = res["control"]
    comps = res["comparisons"]
    arms = parsed["arms"]
    reasons: List[str] = []
    harmed = {g["variant"] for g in res["guardrails"] if not g.get("passed", not g["harmed"])}
    seq = res["input"]["sequential"]
    p_key = "sequential_p_used" if seq else "p_adjusted"
    gs = res.get("group_sequential")
    if not res["srm"]["trusted"]:
        return {"decision": "untrusted", "headline": "Can't trust this result: sample ratio mismatch",
                "reasons": [res["srm"]["note"]], "ship": None}
    if res["srm"]["status"] == "warning":
        reasons.append(res["srm"]["note"])
    reasons += [c["sequential_note"] for c in comps if c.get("sequential_note")]
    if parsed["kind"] == "per_user" and not parsed.get("has_conversion"):
        return _value_verdict(res, reasons, harmed)
    winners = [c for c in comps if c["significant"] and c["direction"] == "better"]
    losers = [c for c in comps if c["significant"] and c["direction"] == "worse"]
    if winners:
        best = max(winners, key=lambda c: c["diff_points"]["value"] or 0)
        if best["variant"] in harmed:
            head, why = _blocked(res, best["variant"])
            return {"decision": "hold", "headline": f"Don't ship {best['variant']} yet: it wins on {res['input']['metric']} "
                                                    f"but {head}",
                    "reasons": reasons + [f"{best['variant']} beat {control} (p = {best[p_key]:.4g}), but {why}"],
                    "ship": None}
        a_best, a_ctrl = _arm(res, best["variant"]), _arm(res, control)
        lp = best["lift_pct"]
        reasons.append(f"{best['variant']} converted at {a_best['pct']:.3g}% against {a_ctrl['pct']:.3g}% for {control}"
                       + (f": a lift of {lp['value']:.3g}% ({lp['lo']:.3g}% to {lp['hi']:.3g}%)" if lp["value"] is not None else "")
                       + f", {'always-valid ' if seq else ''}p = {best[p_key]:.4g}"
                       + (" after correction." if len(comps) > 1 else "."))
        if gs:
            reasons.append(f"At look {gs['look']} of {gs['looks']} its |z| of {best['group_sequential']['abs_z']:.3g} "
                           f"reached the boundary of {gs['boundary_now']:.3g}, so the test can stop here.")
        reasons.append(_clean_line(res))
        return {"decision": "ship", "headline": f"Ship {best['variant']}", "reasons": [r for r in reasons if r],
                "ship": best["variant"]}
    if losers and len(losers) == len(comps):
        return {"decision": "keep_control", "headline": f"Keep {control}: the other variant{'s' if len(comps) > 1 else ''} did worse",
                "reasons": reasons + [f"{c['variant']} came in {abs(c['diff_points']['value']):.3g} points lower "
                                      f"(p = {c[p_key]:.4g})." for c in losers], "ship": None}
    lost = [f"{c['variant']} crossed the boundary on the wrong side ({abs(c['diff_points']['value']):.3g} points "
            "lower): drop it." for c in losers]
    if gs and gs["interim"]:
        return {"decision": "keep_running", "headline": f"Keep running to look {gs['look'] + 1} of {gs['looks']}",
                "reasons": reasons + lost + [f"At look {gs['look']} of {gs['looks']} no variant reached the boundary "
                                             f"of |z| {gs['boundary_now']:.3g} in its favour (largest |z| "
                                             f"{max(c['group_sequential']['abs_z'] for c in comps):.3g}). Keep the "
                                             "planned schedule; do not stop early on the fixed-horizon p-values."],
                "ship": None, "need_more_per_arm": None}
    if gs:
        return {"decision": "keep_control", "headline": f"No winner at the final look: keep {control}",
                "reasons": reasons + lost + [f"At the final look ({gs['looks']} of {gs['looks']}) no variant reached "
                                             f"|z| {gs['boundary_now']:.3g} in its favour. The planned test is over: "
                                             f"keep {control}, or plan a new test for a smaller lift."],
                "ship": None, "need_more_per_arm": None}
    open_comps = [c for c in comps if not c["significant"]]
    inside = [c for c in open_comps if c["lift_pct"]["lo"] is not None and
              -100 * min_lift < c["lift_pct"]["lo"] and c["lift_pct"]["hi"] < 100 * min_lift]
    if losers and open_comps and len(inside) == len(open_comps):
        # some variants did significantly worse and the rest are within the smallest lift worth finding:
        # that is not "no real difference", it is "keep the control"
        return {"decision": "keep_control", "headline": f"Keep {control}: no variant did better, and "
                                                        f"{', '.join(c['variant'] for c in losers)} did worse",
                "reasons": reasons + [f"{c['variant']} came in {abs(c['diff_points']['value']):.3g} points lower "
                                      f"(p = {c[p_key]:.4g})." for c in losers]
                + [f"The other lift intervals sit inside +/-{100 * min_lift:g}%."], "ship": None}
    if open_comps and len(inside) == len(open_comps) and not losers:
        return {"decision": "no_difference", "headline": "No real difference",
                "reasons": reasons + [f"Every lift interval sits inside +/-{100 * min_lift:g}%, the smallest lift worth "
                                      "finding. Treat the variants as equal on this metric."],
                "ship": None, "need_more_per_arm": 0}
    # with three or more arms one may have done significantly worse while the rest are open: say so
    none_better = (f"No variant did better; {_names([c['variant'] for c in losers])} did worse" if losers
                   else "No variant is significant")
    a_eff = _alpha_eff(alpha, len(comps) + 1)
    cur = min(arms[nm]["n"] for nm in arms)
    plans = []
    for c in open_comps:
        obs = (c["lift_pct"]["value"] or 0) / 100
        target = math.copysign(max(abs(obs), min_lift), obs if obs else 1)
        plans.append((c, abs(obs), _need_more(parsed, control, c["variant"], target, a_eff, power)))
    big = [(c, n) for c, o, n in plans if o >= min_lift and n is not None]
    small = [(c, n) for c, o, n in plans if o < min_lift]
    if not big and small and all(n is not None and n > 9 * cur for _, n in small):
        # inconclusive, not equal: the interval still allows a lift worth finding. The traffic advice is separate.
        more = max(n for _, n in small)
        return {"decision": "inconclusive",
                "headline": ("Inconclusive: " + (f"no variant did better ({_names([c['variant'] for c in losers])} did "
                                                 "worse)" if losers else "no significant difference")
                             + ", and a lift worth finding is not ruled out"),
                "reasons": reasons + [f"{none_better}, and the lift intervals still reach past "
                                      f"+/-{100 * min_lift:g}%, the smallest lift worth finding, so this does not show "
                                      "the variants are equal."],
                "traffic": (f"Detecting a {100 * min_lift:g}% lift with {int(power * 100)}% power needs about {more:,} "
                            "more people per arm, more than ten times the traffic so far. Stopping here is a budget "
                            "call, not evidence of no difference."),
                "ship": None, "need_more_per_arm": more}
    pool = big or [(c, n) for c, n in small if n is not None]
    if not pool:
        return {"decision": "keep_running", "headline": "Keep running",
                "reasons": reasons + [f"{none_better}, and there are too few conversions to size how many "
                                      "more people the test needs."], "ship": None, "need_more_per_arm": None}
    more = max(n for _, n in pool)
    what = "the lift seen so far" if big else f"a {100 * min_lift:g}% lift"
    return {"decision": "keep_running", "headline": f"Keep running, need about {more:,} more per arm",
            "reasons": reasons + [f"{none_better + ' yet' if not losers else none_better}. Detecting {what} with "
                                  f"{int(power * 100)}% power needs "
                                  f"about {more:,} more people in each arm (power calculation)."],
            "ship": None, "need_more_per_arm": more}


def _names(xs: List[str]) -> str:
    """'C', 'B and C', 'B, C and D'."""
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _clean_line(res: Dict[str, Any]) -> str:
    """The closing reason of a ship verdict. It says the arm sizes match only when the sample ratio check passed."""
    ni = any(g.get("margin") for g in res["guardrails"])
    g_line = ("every guardrail passed" + (" its non-inferiority margin" if ni else ", none got worse")) if res["guardrails"] else ""
    if res["srm"]["status"] == "ok":
        return "The arm sizes match the planned split" + (f" and {g_line}." if g_line else ".")
    return (g_line[0].upper() + g_line[1:] + ".") if g_line else ""


def _blocked(res: Dict[str, Any], variant: str) -> Tuple[str, str]:
    """(headline tail, reason) for a winner that a guardrail holds back."""
    rows = [g for g in res["guardrails"] if g["variant"] == variant and not g.get("passed", not g["harmed"])]
    ni = [g["metric"] + f" (margin {g['margin']})" for g in rows if g.get("margin")]
    hurt = [g["metric"] for g in rows if not g.get("margin")]
    heads, whys = [], []
    if hurt:
        heads.append("hurts " + ", ".join(hurt))
        whys.append("a guardrail got significantly worse")
    if ni:
        heads.append(", ".join(ni) + " did not pass non-inferiority")
        whys.append("a loss bigger than the margin is not ruled out on " + ", ".join(g["metric"] for g in rows
                                                                              if g.get("margin")))
    return " and ".join(heads), " and ".join(whys) + "."


def _value_verdict(res: Dict[str, Any], reasons: List[str], harmed: set) -> Dict[str, Any]:
    """Verdict for per-user rows with a value column and no conversion column: read the Welch test on value per user
    (CUPED when a pre-period value exists). Without a value test there is no verdict."""
    control = res["control"]
    rev = res.get("revenue") or {}
    if not rev.get("tested"):
        return {"decision": "no_verdict", "headline": "No verdict: the rows have no conversion or value column to test",
                "reasons": reasons + ["Add a converted (0/1) column or a value column per user."], "ship": None}
    field = rev.get("field") or "value"
    rows = []
    for nm, row in rev["comparisons"].items():
        main = row.get("cuped") or row["raw"]
        rows.append((nm, main, bool(row.get("significant"))))
    winners = [(nm, m) for nm, m, sig in rows if sig and (m.get("diff") or 0) > 0]
    losers = [(nm, m) for nm, m, sig in rows if sig and (m.get("diff") or 0) < 0]
    how = "Welch t test on " + field + " per user" + (" after CUPED" if (rev.get("cuped") or {}).get("applied") else "")
    if winners:
        nm, m = max(winners, key=lambda w: w[1].get("diff") or 0)
        if nm in harmed:
            head, why = _blocked(res, nm)
            return {"decision": "hold", "headline": f"Don't ship {nm} yet: it wins on {field} per user but {head}",
                    "reasons": reasons + [f"{nm} beat {control} on {field} per user (p = {m['p_value']:.4g}), but {why}"],
                    "ship": None}
        reasons.append(f"{nm} averaged {m['mean_variant']:.4g} {field} per user against {m['mean_control']:.4g} for "
                       f"{control}: a difference of {m['diff']:.4g} ({m['lo']:.4g} to {m['hi']:.4g}), p = "
                       f"{m['p_value']:.4g} ({how}). There is no conversion column, so this verdict reads {field} only.")
        reasons.append(_clean_line(res))
        return {"decision": "ship", "headline": f"Ship {nm} (on {field} per user)", "reasons": [r for r in reasons if r],
                "ship": nm}
    if losers and len(losers) == len(rows):
        return {"decision": "keep_control", "headline": f"Keep {control}: {field} per user was lower under the other "
                                                        f"variant{'s' if len(rows) > 1 else ''}",
                "reasons": reasons + [f"{nm} averaged {abs(m['diff']):.4g} less {field} per user (p = {m['p_value']:.4g})."
                                      for nm, m in losers], "ship": None}
    return {"decision": "keep_running", "headline": f"Keep running: no significant difference in {field} per user yet",
            "reasons": reasons + [f"No variant differs significantly on {field} per user ({how}). There is no "
                                  "conversion column, so no conversion verdict is given."],
            "ship": None, "need_more_per_arm": None}


def _arm(res: Dict[str, Any], name: str) -> Dict[str, Any]:
    return next(a for a in res["arms"] if a["variant"] == name)


def _does_not_show(res: Dict[str, Any]) -> List[str]:
    out = ["It measures the test window only. Novelty and seasonality can fade or flip a lift over the following weeks.",
           "It does not say why a variant did better or worse.",
           "A p-value is not the chance that the variant is better. The Bayesian line (P beats control) answers that, "
           "under a flat prior."]
    if res.get("segments"):
        out.append("The segment results are exploratory. A segment that looks different needs its own test before you "
                   "target it.")
    else:
        out.append("It does not show effects inside segments. Slicing by segment after the fact needs its own correction.")
    if res.get("group_sequential"):
        out.append("The decision uses the planned group sequential boundaries, which hold only if the looks happen at "
                   "the planned points. When a look comes earlier or later, use ld-obf or ld-pocock with the real "
                   "information fractions.")
    elif not res["input"]["sequential"]:
        out.append("The p-values assume you decided the sample size in advance. If you looked daily and stopped when it "
                   "looked good, rerun with --sequential.")
    if (res.get("covariate") or {}).get("applied"):
        out.append("CUPAC narrows the interval but does not change what is measured. A covariate that was recorded after "
                   "people saw a variant can bias the result; this one is only safe if it was fixed before the test.")
    if not res.get("revenue"):
        out.append(f"It covers {res['input']['metric']} only. A conversion lift is not a revenue lift; per-user rows with "
                   "a value column test revenue.")
    elif not res["revenue"].get("tested"):
        out.append("Revenue was not tested (totals only).")
    if not res["guardrails"]:
        out.append("No guardrail metrics were given, so harm elsewhere (refunds, churn, unsubscribes) was not checked.")
    return out


# --------------------------------------------------------------------------
# simulated split tests (planning and scoring)
# --------------------------------------------------------------------------

def _read_json(path: str) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _key_order(key: str) -> Tuple[int, str]:
    s = str(key).lstrip("#").lstrip("vV")
    return (int(s), "") if s.isdigit() else (10 ** 6, str(key))


def _shrink(arms: List[Dict[str, Any]], factor: float = SPLIT_SHRINK_PRIOR) -> None:
    vals = [a["rate"] for a in arms if a.get("rate") is not None]
    base = sum(vals) / len(vals) if vals else None
    for a in arms:
        if a.get("shrunk") is None and base is not None and a.get("rate") is not None:
            a["shrunk"] = round(base + factor * (a["rate"] - base), 1)
            a["shrunk_source"] = f"computed here with the split-test prior {factor}"


def sim_arms(run_dir: str) -> Dict[str, Any]:
    """A run's simulated split test: survey.json (re-analysed with claude_cli/marketing.py), else summary.json's
    marketing.messages_ranked, else experiment_result.json. Rates are simulated would-convert shares in %."""
    run_dir = os.path.abspath(run_dir)
    if not os.path.isdir(run_dir):
        raise ValueError(f"run folder not found: {run_dir}")
    tried: List[str] = []
    msgs = None
    source = ""
    sp = os.path.join(run_dir, "survey.json")
    if os.path.isfile(sp):
        tried.append("survey.json")
        try:
            survey = _read_json(sp)
            if isinstance(survey, dict) and survey.get("mode") == "split":
                a = _cli("marketing").analyze({"survey": survey})   # the split arms need no profiles
                if a.get("split_test") and len(a.get("messages_ranked") or []) >= 2:
                    msgs, source = a["messages_ranked"], "survey.json"
        except Exception:  # noqa: BLE001 - fall through to the saved summary
            msgs = None
    if msgs is None:
        sm = os.path.join(run_dir, "summary.json")
        if os.path.isfile(sm):
            tried.append("summary.json")
            mk = (_read_json(sm) or {}).get("marketing") or {}
            if mk.get("split_test") and len(mk.get("messages_ranked") or []) >= 2:
                msgs, source = mk["messages_ranked"], "summary.json"
    arms: List[Dict[str, Any]] = []
    note = ""
    test_type = "split"                     # survey.json and summary.json hold a message split test
    if msgs is not None:
        for m in msgs:
            if m.get("convert_yes") is None:
                continue
            arms.append({"id": str(m.get("key")), "label": str(m.get("label") or m.get("key")),
                         "n": int(m.get("votes") or m.get("n") or 0), "rate": float(m["convert_yes"]),
                         "shrunk": m.get("convert_yes_shrunk")})
        arms.sort(key=lambda a: _key_order(a["id"]))
    else:
        ep = os.path.join(run_dir, "experiment_result.json")
        if os.path.isfile(ep):
            tried.append("experiment_result.json")
            ex = _read_json(ep) or {}
            for v in ex.get("variants") or []:
                if v.get("value") is None or v.get("unit", "%") != "%":
                    continue
                arms.append({"id": str(v.get("id")), "label": str(v.get("label") or v.get("id")),
                             "n": int(v.get("n") or 0), "rate": float(v["value"]), "shrunk": v.get("convert_yes_shrunk")})
            if arms and all(_key_order(a["id"])[0] < 10 ** 6 for a in arms):
                arms.sort(key=lambda a: _key_order(a["id"]))
            elif arms:
                note = ("experiment_result.json lists variants by rank, not in the order you wrote them; pass control "
                        "to choose the control arm.")
            source = "experiment_result.json"
            test_type = str(ex.get("type") or "split").strip().lower() or "split"
    if len(arms) < 2:
        raise ValueError("no simulated split test with two or more arms in this run (looked at "
                         + (", ".join(tried) or "nothing: no survey.json, summary.json or experiment_result.json") + ")")
    _shrink(arms)
    for a in arms:
        a.setdefault("shrunk_source", "saved by the run")
    return {"evidence": "simulated", "source": source, "arms": arms, "note": note, "run": os.path.basename(run_dir),
            "test_type": test_type}


def _sim_control(sim: Dict[str, Any], control: Optional[str]) -> Dict[str, Any]:
    if control is None:
        return sim["arms"][0]
    c = str(control).strip().casefold()
    for a in sim["arms"]:
        if c in (a["id"].casefold(), a["label"].casefold()):
            return a
    raise ValueError(f"control '{control}' is not a simulated arm; arms: {', '.join(a['id'] for a in sim['arms'])}")


def plan_from_simulation(run_dir: str, baseline: Optional[float] = None, control: Optional[str] = None,
                         alpha: float = 0.05, power: float = 0.8, daily_traffic: Optional[float] = None) -> Dict[str, Any]:
    """Size a real A/B test from a run's simulated split test.

    The planning effect is the shrunk simulated lift (convert_yes_shrunk) of the arm furthest from the control, as a
    relative lift. The conservative case halves it, because simulated gaps run 2-4x larger than real ones (CLAUDE.md,
    the segment shrink note: Chen, Zhu & Zheng 2026). The baseline is your real conversion rate when you give it;
    otherwise the simulated control rate, which is stated intent and usually far above real conversion."""
    sim = sim_arms(run_dir)
    ctrl = _sim_control(sim, control)
    others = [a for a in sim["arms"] if a is not ctrl and a.get("shrunk") is not None]
    if not others or ctrl.get("shrunk") in (None, 0):
        raise ValueError("the simulated control arm has no shrunk would-convert share to plan from")
    pick = max(others, key=lambda a: abs(a["shrunk"] - ctrl["shrunk"]))
    rel = (pick["shrunk"] - ctrl["shrunk"]) / ctrl["shrunk"]
    if rel == 0:
        raise ValueError("the simulated arms are tied after shrinking: there is no simulated effect to plan from")
    if baseline is not None:
        b = float(baseline)
        b = b / 100.0 if b > 1 else b
        bsrc = "real: the baseline you gave"
    else:
        b = ctrl["rate"] / 100.0
        bsrc = ("simulated: the control's stated would-convert share. Real conversion rates are usually far lower; "
                "pass your real baseline for a usable plan.")
    arms_n = len(sim["arms"])
    cases = {}
    for name, factor in (("planning", 1.0), ("conservative", CONSERVATIVE_FACTOR)):
        r = rel * factor
        try:
            p = plan(b, mde_rel=r, alpha=alpha, power=power, arms=arms_n, daily_traffic=daily_traffic)
            cases[name] = {"relative_lift": _r(r, 4), "mde_abs": p["mde_abs"], "target_rate": p["target_rate"],
                           "n_per_arm": p["n_per_arm"], "total": p["total"], **({"days": p["days"]} if "days" in p else {})}
        except ValueError as e:
            cases[name] = {"relative_lift": _r(r, 4), "error": str(e)}
    return {"evidence": "simulated", "label": SIM_NOTE, "run": sim["run"], "source": sim["source"],
            "control": ctrl["id"], "planning_variant": pick["id"],
            "arms": [{k: a.get(k) for k in ("id", "label", "n", "rate", "shrunk", "shrunk_source")} for a in sim["arms"]],
            "simulated_lift": {"raw_points": _r(pick["rate"] - ctrl["rate"], 2),
                               "shrunk_points": _r(pick["shrunk"] - ctrl["shrunk"], 2),
                               "shrunk_relative": _r(rel, 4)},
            "baseline": {"rate": _r(b), "source": bsrc}, "alpha": alpha, "power": power, "arms_in_test": arms_n,
            "cases": cases, "conservative_factor": CONSERVATIVE_FACTOR,
            "why_halve": "Simulated gaps run 2-4x larger than real ones (CLAUDE.md segment shrink note; Chen, Zhu & "
                         "Zheng 2026). The shrunk lift takes some of that out; halving it again plans for the low end.",
            "note": sim.get("note") or ""}


def _match(sim: Dict[str, Any], real_names: List[str], control_real: str, control_sim: Optional[str],
           mapping: Optional[Dict[str, str]] = None) -> Tuple[Dict[str, Dict[str, Any]], str]:
    """Real variant name -> simulated arm, one to one.

    An explicit mapping (real name -> simulated id or label) wins. Otherwise a real name that matches exactly one
    simulated id or label, and is the only real name matching that arm, is matched by name; a name matching two arms,
    or two names matching one arm, is refused. When no name matches at all, arms pair by position (real control =
    simulated control, the rest in order). When some names match, the real control pairs with the simulated control
    and one leftover pairs with one leftover; anything more needs an explicit mapping."""
    arms = sim["arms"]

    def find(label: str) -> List[Dict[str, Any]]:
        want = str(label).strip()
        exact = [a for a in arms if want in (a["id"], a["label"])]
        return exact or [a for a in arms if want.casefold() in (a["id"].casefold(), a["label"].casefold())]

    if mapping:
        out: Dict[str, Dict[str, Any]] = {}
        for nm in real_names:
            if nm not in mapping:
                raise ValueError(f"the mapping has no simulated arm for real variant {nm}")
            hits = find(mapping[nm])
            if len(hits) != 1:
                raise ValueError(f"mapping {nm}={mapping[nm]}: " + ("no simulated arm by that id or label" if not hits
                                 else "more than one simulated arm matches"))
            out[nm] = hits[0]
        unknown = [k for k in mapping if k not in real_names]
        if unknown:
            raise ValueError(f"the mapping names variants the real test does not have: {', '.join(unknown)}")
        _one_to_one(out)
        return out, "mapping"
    if len(arms) < len(real_names):
        raise ValueError(f"the real test has {len(real_names)} variants but the run simulated {len(arms)}")
    cands = {nm: find(nm) for nm in real_names}
    for nm, hits in cands.items():
        if len(hits) > 1:
            raise ValueError(f"real variant {nm} matches simulated arms {', '.join(a['id'] for a in hits)}; pass an "
                             "explicit mapping (real=simulated)")
    by_name = {nm: hits[0] for nm, hits in cands.items() if hits}
    _one_to_one(by_name)
    if len(by_name) == len(real_names):
        return by_name, "name"
    if not by_name:
        sim_ctrl = _sim_control(sim, control_sim)
        rest = [a for a in arms if a is not sim_ctrl]
        out = {control_real: sim_ctrl}
        for nm, a in zip([n for n in real_names if n != control_real], rest):
            out[nm] = a
        return out, "position"
    out = dict(by_name)
    taken = {id(a) for a in out.values()}
    if control_real not in out:
        sim_ctrl = _sim_control(sim, control_sim)
        if id(sim_ctrl) in taken:
            raise ValueError(f"the simulated control {sim_ctrl['id']} is already matched by name; pass an explicit "
                             "mapping (real=simulated)")
        out[control_real] = sim_ctrl
        taken.add(id(sim_ctrl))
    left_real = [nm for nm in real_names if nm not in out]
    left_sim = [a for a in arms if id(a) not in taken]
    if len(left_real) == 1 and len(left_sim) == 1:
        out[left_real[0]] = left_sim[0]
    elif left_real:
        raise ValueError(f"real variant{'s' if len(left_real) > 1 else ''} {', '.join(left_real)} could not be matched "
                         f"to a simulated arm by name, and the leftover arms ({', '.join(a['id'] for a in left_sim)}) "
                         "are ambiguous by position; pass an explicit mapping (real=simulated)")
    return out, "name and position"


def _one_to_one(m: Dict[str, Dict[str, Any]]) -> None:
    seen: Dict[int, str] = {}
    for nm, a in m.items():
        if id(a) in seen:
            raise ValueError(f"real variants {seen[id(a)]} and {nm} both match simulated arm {a['id']}; each simulated "
                             "arm can stand for one real variant only. Pass an explicit mapping (real=simulated)")
        seen[id(a)] = nm


def score_simulation(run_dir: str, real_result: Dict[str, Any], ledger: Optional[str] = None, source: str = "",
                     control: Optional[str] = None, write: bool = True,
                     mapping: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Did the simulated winner match the real one? Direction agreement per comparison, whether the simulated
    (shrunk) relative lift sits inside the real lift's interval, and the ratio of simulated to real lift. Appends the
    score to the forecast ledger (claude_cli/forecast_ledger.py) when one exists next to the run, else to
    abtest_scores.jsonl in the same folder."""
    if not isinstance(real_result, dict) or not real_result.get("arms") or not real_result.get("comparisons"):
        raise ValueError("real result must be an abtest.json from `abtest analyze` (arms and comparisons)")
    sim = sim_arms(run_dir)
    real_names = [a["variant"] for a in real_result["arms"]]
    rctrl = real_result.get("control") or real_names[0]
    mapping, matched_by = _match(sim, real_names, rctrl, control, mapping)
    sc = mapping[rctrl]
    comps, checks = [], []
    for c in real_result["comparisons"]:
        sv = mapping.get(c["variant"])
        if sv is None:
            continue
        sim_rel = (sv["shrunk"] - sc["shrunk"]) / sc["shrunk"] if sc.get("shrunk") else None
        sim_raw = (sv["rate"] - sc["rate"]) / sc["rate"] if sc.get("rate") else None
        lp = c.get("lift_pct") or {}
        real_rel = lp.get("value")
        # a check with no real lift (no control conversions) or no simulated lift is not scorable: None, not a miss
        agree = None
        if sim_rel is not None and real_rel is not None:
            agree = (sim_rel > 0) == (real_rel > 0) and sim_rel != 0 and real_rel != 0
        inside = None
        if sim_rel is not None and lp.get("lo") is not None and lp.get("hi") is not None:
            inside = lp["lo"] <= 100 * sim_rel <= lp["hi"]
        ratio = (100 * sim_rel / real_rel) if sim_rel is not None and real_rel else None
        comps.append({"real_variant": c["variant"], "simulated_arm": sv["id"],
                      "simulated_lift_pct": {"shrunk": _r(100 * sim_rel, 2) if sim_rel is not None else None,
                                             "raw": _r(100 * sim_raw, 2) if sim_raw is not None else None},
                      "real_lift_pct": {"value": real_rel, "lo": lp.get("lo"), "hi": lp.get("hi")},
                      "real_significant": bool(c.get("significant")),
                      "direction_agrees": agree, "inside_real_interval": inside,
                      "ratio_simulated_to_real": _r(ratio, 2) if ratio is not None else None})
        checks.append({"check": f"{c['variant']}: direction", "hit": agree, "scorable": agree is not None})
        checks.append({"check": f"{c['variant']}: simulated lift inside the real interval", "hit": inside,
                       "scorable": inside is not None})
    real_top = max(real_result["arms"], key=lambda a: a.get("rate") or 0)["variant"]
    matched = {nm: a for nm, a in mapping.items() if nm in real_names}
    sim_top_real = max(matched, key=lambda nm: matched[nm]["shrunk"] if matched[nm].get("shrunk") is not None else -1)
    verdict = real_result.get("verdict") or {}
    winner_hit = sim_top_real == real_top
    trusted = verdict.get("decision") != "untrusted"
    checks.insert(0, {"check": "winner", "hit": winner_hit, "scorable": True})
    scorable = [c for c in checks if c["scorable"]]
    hits = sum(1 for c in scorable if c["hit"])
    real_by_name = {a["variant"]: a for a in real_result["arms"]}
    paired = [{"id": nm, "simulated_arm": a["id"], "sim_rate": _r(a["rate"] / 100.0, 6),
               "sim_rate_shrunk": _r(a["shrunk"] / 100.0, 6) if a.get("shrunk") is not None else None,
               "real_rate": real_by_name[nm].get("rate"), "unit": "share"}
              for nm, a in matched.items() if real_by_name.get(nm, {}).get("rate") is not None]
    result = {"winner": {"simulated": matched[sim_top_real]["id"], "simulated_as_real_name": sim_top_real,
                         "real": real_top, "real_decision": verdict.get("decision"),
                         "real_winner_significant": verdict.get("decision") == "ship", "match": winner_hit},
              "trusted": trusted, "test_type": sim.get("test_type") or "split",
              "matched_by": matched_by, "comparisons": comps, "checks": checks, "hits": hits, "total": len(scorable),
              "not_scorable": len(checks) - len(scorable), "arms": paired}
    out = {"evidence": {"simulated": f"{sim['source']} in run {sim['run']} (simulated)",
                        "real": "the A/B test result you supplied (real)"},
           "run": sim["run"], "result": result, "reading": _score_reading(result)}
    if write:
        out["ledger"] = _append_score(run_dir, out, real_result, ledger, source)
    return out


def _score_reading(r: Dict[str, Any]) -> str:
    w = r["winner"]
    parts = [f"The simulation picked {w['simulated']} and the real test's top arm was {w['real']}"
             f"{'' if w['real_winner_significant'] else ' (not significant in the real test)'}: "
             f"{'a match' if w['match'] else 'a miss'}."]
    if not r.get("trusted", True):
        parts.append("The real result failed the sample ratio check, so this score is untrusted and the track record "
                     "leaves it out of its rates.")
    for c in r["comparisons"]:
        ratio = c["ratio_simulated_to_real"]
        da, ins = c["direction_agrees"], c["inside_real_interval"]
        parts.append(f"{c['real_variant']}: simulated lift {c['simulated_lift_pct']['shrunk']}% (shrunk) against a real "
                     f"{c['real_lift_pct']['value']}%; direction "
                     + ("not scorable" if da is None else "agrees" if da else "differs") + ", "
                     + ("interval not scorable" if ins is None else ("inside" if ins else "outside") + " the real interval")
                     + (f", {ratio}x the real lift." if ratio is not None else "."))
    if r.get("not_scorable"):
        parts.append(f"{r['not_scorable']} check{'s' if r['not_scorable'] != 1 else ''} could not be scored (no real or "
                     "simulated lift) and stay out of the count.")
    return " ".join(parts)


def _append_score(run_dir: str, out: Dict[str, Any], real_result: Dict[str, Any], ledger: Optional[str],
                  source: str) -> str:
    fl = _cli("forecast_ledger")
    root = os.path.dirname(os.path.abspath(run_dir))
    if ledger:                       # an explicit ledger is used as given, created when it does not exist yet
        path = ledger
    else:
        path = os.path.join(root, "forecast_ledger.jsonl")
        if not os.path.exists(path):
            path = os.path.join(root, "abtest_scores.jsonl")
    lock_sha = None
    lp = os.path.join(run_dir, "forecast_lock.json")
    if os.path.isfile(lp):
        try:
            lock_sha = _read_json(lp).get("sha256")
        except (OSError, ValueError):
            lock_sha = None
    body = {"kind": "abtest_score", "version": VERSION, "run": out["run"], "test_type": out["result"]["test_type"],
            "scored_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source": str(source)[:300],
            "lock_sha256": lock_sha,
            "actual": {"evidence": "real", "control": real_result.get("control"),
                       "arms": [{k: a.get(k) for k in ("variant", "n", "rate")} for a in real_result["arms"]],
                       "decision": (real_result.get("verdict") or {}).get("decision")},
            "result": {k: out["result"][k] for k in ("winner", "trusted", "checks", "hits", "total", "not_scorable",
                                                     "matched_by", "arms")}}
    digest = fl.sha(body)
    fl._append(path, {**body, "id": digest[:12], "sha256": digest})
    return os.path.abspath(path)


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------

def _f(x: Any, nd: int = 3) -> str:
    if x is None:
        return "-"
    return f"{x:.{nd}g}" if isinstance(x, float) else (f"{x:,}" if isinstance(x, int) else str(x))


def render_markdown(res: Dict[str, Any]) -> str:
    v = res["verdict"]
    ratio = res["input"]["kind"] == "ratio"
    L = ["# A/B test analysis (real data)", "", REAL_NOTE, "", f"## Verdict: {v['headline']}", ""]
    L += [f"- {r}" for r in v["reasons"]]
    if v.get("traffic"):
        L.append(f"- Traffic: {v['traffic']}")
    unit = "x100" if ratio else "%"
    L += ["", "## Results by variant", "",
          f"Metric: {res['input']['metric']}" + (f" per user, clustered by {res['input'].get('clustered_by')}" if ratio
                                                 else f" per {res['input']['exposure']}") + f". Control: {res['control']}.",
          "", f"| Variant | People | {'Numerator' if ratio else 'Conversions'} | Rate ({unit}) | 95% interval | P(best) |",
          "|---|---|---|---|---|---|"]
    for a in res["arms"]:
        L.append(f"| {a['variant']} | {a['n']:,} | {_f(a['conversions'])} | {_f(a['pct'])} | {_f(a['lo'])} to "
                 f"{_f(a['hi'])} ({a['interval']}) | {_f(res['bayes']['p_best'].get(a['variant']))} |")
    seq = res["input"]["sequential"]
    L += ["", "## Each variant against the control", "",
          "| Variant | Difference (points) | Relative lift | p | p adjusted | "
          + ("Always-valid p (in the lift's direction) | " if seq else "")
          + "P(beats control) | Expected loss if shipped | Significant |",
          "|---|---|---|---|---|" + ("---|" if seq else "") + "---|---|---|"]
    for c in res["comparisons"]:
        d, lf = c["diff_points"], c["lift_pct"]
        L.append(f"| {c['variant']} | {_f(d['value'])} ({_f(d['lo'])} to {_f(d['hi'])}) | {_f(lf['value'])}% "
                 f"({_f(lf['lo'])}% to {_f(lf['hi'])}%) | {_f(c['p_value'], 4)} | {_f(c['p_adjusted'], 4)} | "
                 + (f"{_f(c.get('sequential_p_used'), 4)} | " if seq else "")
                 + f"{_f(c['bayes']['p_beats_control'])} | {_f(c['bayes']['expected_loss_ship'], 3)} | "
                 f"{'yes' if c['significant'] else 'no'} |")
    L += ["", f"Correction: {res['correction']}. Bayesian view: {res['bayes']['prior']}, {res['bayes']['draws']:,} draws, "
              f"seed {res['bayes']['seed']}.", "", "## Checks", "",
          f"- Sample ratio: chi-square {res['srm']['chi_square']} (df {res['srm']['df']}), p = {_f(res['srm']['p_value'], 4)}. "
          f"{res['srm']['note']}"]
    if res.get("sequential"):
        L.append(f"- Sequential: {res['sequential']['note']}")
    cov = res.get("covariate")
    if cov:
        if cov.get("applied"):
            L.append(f"- CUPAC: covariate from {cov['source']} ({cov['join']}). Variance of the conversion cut by "
                     f"{_f(100 * (cov['variance_reduction'] or 0), 3)}% (theta {cov['theta']}, correlation "
                     f"{_f(cov.get('correlation'), 3)}); intervals shrank by "
                     + ", ".join(f"{_f(100 * (c.get('interval_shrink') or 0), 3)}% for {c['variant']}"
                                 for c in res["comparisons"]) + f". {cov['label']}"
                     + (f" {cov['missing']} people had no covariate and were left unadjusted." if cov.get("missing") else "")
                     + (f" {cov['warning']}" if cov.get("warning") else ""))
        else:
            L.append(f"- CUPAC not applied: {cov.get('reason')}")
    gs = res.get("group_sequential")
    if gs:
        L += ["", f"## Group sequential read: look {gs['look']} of {gs['looks']}", "", gs["note"], "",
              f"Design: {gs['method']}, alpha {gs['alpha_per_comparison']:g} per comparison.", "",
              "| Look | Information | Boundary (z) | Nominal p | Alpha spent |", "|---|---|---|---|---|"]
        for b in gs["boundaries"]:
            here = " (this look)" if b["look"] == gs["look"] else ""
            L.append(f"| {b['look']}{here} | {_f(100 * b['fraction'])}% | {b['z']:.3f} | {_f(b['nominal_p'], 3)} | "
                     f"{_f(b['alpha_spent'], 3)} |")
        L += [""] + [f"- {c['variant']}: |z| = {c['group_sequential']['abs_z']:.3g}, "
                     + ("crossed the boundary." if c["group_sequential"]["crossed"] else "below the boundary.")
                     for c in res["comparisons"]]
        L.append("")
    rev = res.get("revenue")
    if rev:
        if rev.get("tested"):
            for nm, row in rev["comparisons"].items():
                main = row.get("cuped") or row["raw"]
                L.append(f"- Revenue per user ({rev['field']}), {nm} vs {res['control']}: {_f(main['mean_variant'], 4)} vs "
                         f"{_f(main['mean_control'], 4)}, difference {_f(main['diff'], 4)} ({_f(main['lo'], 4)} to "
                         f"{_f(main['hi'], 4)}), Welch p = {_f(main['p_value'], 4)}"
                         + (" after CUPED." if row.get("cuped") else "."))
            if (rev.get("cuped") or {}).get("applied"):
                L.append(f"- CUPED: theta {rev['cuped']['theta']}, variance cut by "
                         f"{_f(100 * (rev['cuped']['variance_reduction'] or 0), 3)}% using the pre-period value.")
        else:
            L.append(f"- Revenue: {rev['note']}")
    for g in res["guardrails"]:
        if g.get("skipped"):
            L.append(f"- Guardrail {g['metric']} ({g['variant']}): {g['note']}")
            continue
        L.append(f"- Guardrail {g['metric']} ({g['variant']}): {_f(g['control'], 4)} vs {_f(g['variant_value'], 4)} "
                 f"{g['unit']}, p = {_f(g['p_value'], 4)}. {g['note']}")
    seg = res.get("segments")
    if seg:
        L += ["", f"## By {seg['field']} (exploratory)", "", seg["note"], "",
              "| Segment | Variant | People (control / variant) | Control | Variant | Lift | p adjusted | Significant |",
              "|---|---|---|---|---|---|---|---|"]
        for s in seg["rows"]:
            L.append(f"| {s['segment']} | {s['variant']} | {s['n_control']:,} / {s['n_variant']:,} | {_f(s['control_pct'])} | "
                     f"{_f(s['variant_pct'])} | {_f(s['lift_pct']['value'])}% | {_f(s['p_adjusted'], 4)} | "
                     f"{'yes (exploratory)' if s['significant'] else 'no'} |")
        for s in seg["skipped"]:
            which = f"{s['segment']} ({s['variant']})" if s.get("variant") else s["segment"]
            L.append(f"\nSkipped {which}: {s['reason']}")
    if res["guardrails"]:
        L += ["", "## Decision rule", "",
              "Ship only when the primary metric wins and every guardrail passes (a guardrail with a margin passes its "
              "one-sided non-inferiority test; one without a margin passes when it did not get significantly worse).", "",
              "| Primary metric | Guardrails | Decision |", "|---|---|---|",
              "| Significant win | All pass | Ship |", "| Significant win | Any fails | Hold: fix it or retest |",
              "| No significant win | Any | Don't ship: keep running or keep the control |",
              "| Significant loss | Any | Keep the control |", ""]
        ship = res["verdict"].get("ship")
        best = next((c for c in res["comparisons"] if c["significant"] and c["direction"] == "better"), None)
        rows = [g for g in res["guardrails"] if best and g["variant"] == best["variant"]] or res["guardrails"]
        passed = sum(1 for g in rows if g.get("passed", not g["harmed"]))
        L.append(f"This test: primary metric {'won' if best else 'did not win'}"
                 + (f" ({best['variant']})" if best else "") + f"; {passed} of {len(rows)} guardrail checks passed; "
                 f"decision: {res['verdict']['headline']}" + ("." if not ship else f" (ship {ship})."))
        L += ["", "| Guardrail | Variant | Margin | Control | Variant | One-sided bound | Passed |",
              "|---|---|---|---|---|---|---|"]
        for g in res["guardrails"]:
            ni = g.get("non_inferiority") or {}
            L.append(f"| {g['metric']} ({'lower' if g['lower_is_better'] else 'higher'} is better) | {g['variant']} | "
                     f"{g.get('margin') or 'none (two-sided harm test)'} | {_f(g['control'], 4)} | "
                     f"{_f(g['variant_value'], 4)} | "
                     + (f"{ni['bound']:+g} {ni['unit']} vs {'+' if g['lower_is_better'] else '-'}{ni['margin_abs']:g}"
                        if ni else "-") + f" | {'yes' if g.get('passed', not g['harmed']) else 'no'} |")
    L += ["", "## What this result does not show", ""] + [f"- {x}" for x in res["does_not_show"]]
    return "\n".join(L) + "\n"


def render_plan_markdown(p: Dict[str, Any]) -> str:
    if p.get("evidence") == "simulated":
        L = ["# Real test plan from a simulated split test", "", p["label"], "",
             f"Run {p['run']} ({p['source']}). Control {p['control']}; planning on {p['planning_variant']}: simulated "
             f"lift {p['simulated_lift']['raw_points']} points raw, {p['simulated_lift']['shrunk_points']} points after "
             f"shrinking ({_f(100 * p['simulated_lift']['shrunk_relative'])}% relative).", "",
             f"Baseline {_f(100 * p['baseline']['rate'])}% ({p['baseline']['source']})", "",
             "| Case | Relative lift | Target rate | People per arm | Total | Days |", "|---|---|---|---|---|---|"]
        for name, c in p["cases"].items():
            if c.get("error"):
                L.append(f"| {name} | {_f(100 * c['relative_lift'])}% | - | {c['error']} | - | - |")
            else:
                L.append(f"| {name} | {_f(100 * c['relative_lift'])}% | {_f(100 * c['target_rate'])}% | {c['n_per_arm']:,} | "
                         f"{c['total']:,} | {c.get('days', '-')} |")
        return "\n".join(L + ["", p["why_halve"]]) + "\n"
    L = ["# A/B test plan", "", f"Baseline {_f(100 * p['baseline'])}%, alpha {p['alpha']}, power {p['power']}, "
                               f"{p['arms']} arms."]
    if "n_per_arm" in p:
        L.append(f"To detect {_f(100 * p['mde_abs'])} points ({_f(100 * p['mde_rel'])}% relative): {p['n_per_arm']:,} "
                 f"per arm, {p['total']:,} in total" + (f", about {p['days']} days." if "days" in p else "."))
    if p.get("at_n"):
        m = p["at_n"]["mde_abs"]
        L.append(f"With {p['at_n']['n_per_arm']:,} per arm the smallest detectable lift is {_f(100 * m)} points."
                 if m else f"With {p['at_n']['n_per_arm']:,} per arm no lift is detectable at this power: there is "
                           "not enough traffic.")
    gs = p.get("group_sequential")
    if gs:
        L += ["", f"## Group sequential plan: {gs['looks']} looks", "", f"{gs['method']}, alpha {gs['alpha']:g}.", ""]
        if gs.get("max_n_per_arm"):
            L.append(f"The looks raise the maximum to {gs['max_n_per_arm']:,} per arm ({gs['max_total']:,} in total), "
                     f"{_f(100 * (gs['inflation'] - 1), 3)}% above the fixed design, for the same {int(100 * gs['power'])}% "
                     "power" + (f"; about {gs['days']} days at full length." if gs.get("days") else "."))
        else:
            L.append(f"Inflation factor {gs['inflation']:g}: plan {_f(100 * (gs['inflation'] - 1), 3)}% more people than "
                     "the fixed design for the same power.")
        L += ["", "| Look | Information | People per arm | Day | Stop if abs(z) reaches | Nominal p |",
              "|---|---|---|---|---|---|"]
        for b in gs["boundaries"]:
            people = f"{b['n_per_arm']:,}" if b.get("n_per_arm") else "-"
            L.append(f"| {b['look']} | {_f(100 * b['fraction'])}% | {people} | {b.get('day', '-')} | {b['z']:.3f} | "
                     f"{_f(b['nominal_p'], 3)} |")
        L += ["", gs["when_to_use"], ""]
    for d in p.get("mde_by_duration") or []:
        if d["mde_abs"]:
            L.append(f"After {d['days']} days ({d['n_per_arm']:,} per arm): smallest detectable lift "
                     f"{_f(100 * d['mde_abs'])} points ({_f(100 * (d['mde_rel'] or 0))}% relative).")
        else:
            L.append(f"After {d['days']} days ({d['n_per_arm']:,} per arm): no lift is detectable at this power "
                     "with this traffic.")
    return "\n".join(L) + "\n"


def save(res: Dict[str, Any], out: str) -> Dict[str, str]:
    """abtest.json and abtest.md (same stem)."""
    out = os.path.abspath(out)
    md = os.path.splitext(out)[0] + ".md"
    if os.path.normcase(md) == os.path.normcase(out):
        raise ValueError(f"--out must not end in .md: the JSON and the Markdown would both be {out}")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    with open(md, "w", encoding="utf-8") as f:
        f.write(render_markdown(res))
    return {"json": out, "markdown": md}
