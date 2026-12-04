"""
persona_traits.py - sample simulated people to psychometric targets (issue #924).

Too-alike answers come partly from too-alike people. `personas.json` can set `traits`: Big Five or other traits
as a mean and SD on a 1-5 scale, or as shares of named levels:

    "traits": {"openness": {"mean": 3.4, "sd": 0.8}, "neuroticism": {"mean": 2.9, "sd": 0.9},
               "risk_taking": {"shares": {"low": 0.3, "medium": 0.5, "high": 0.2}}},
    "trait_seed": 11,                                   # optional; default persona seed + 104729
    "trait_correlations": {"openness~extraversion": 0.3}  # optional rank correlation; default off

Scale traits are drawn from a Gaussian clipped to 1-5 with stratified quantiles (each person gets a different
slice of the bell curve, so even 20 people land close to the target mean and SD). With `trait_correlations` the
draws are reordered to follow the asked rank correlation (Iman and Conover 1982); without them every trait is
shuffled on its own. Share traits are dealt by largest remainder and shuffled. Everything is seeded.

The planner writes each person's values into the persona prompt, keeps them in `persona_index[].psych_traits`,
and `check` compares the realised distribution of the people who were actually written with the target. The
market test stores that check in run_manifest.json (`trait_check`). `spread_compare` compares the spread of any
answer between two runs (for example the same test with and without trait targets).

Off unless `traits` is set, so existing runs do not change. Trait targets come from the user (or published norms
for their market); the simulated people only role-play them. Stdlib only.

Sources: persona trait conditioning and its limits, arXiv 2411.10109; spread of simulated answers, arXiv 2510.08338.
"""

from __future__ import annotations

import math
import random
from statistics import NormalDist
from typing import Any, Dict, List, Optional, Sequence, Tuple

VERSION = 1
BIG_FIVE = ("openness", "conscientiousness", "extraversion", "agreeableness", "neuroticism")
LO, HI = 1.0, 5.0
SEED_OFFSET = 104729
MEAN_TOL = 0.25         # realised mean within this many scale points of the target
SD_RATIO = (0.8, 1.25)  # realised SD within this ratio of the target
SHARE_TOL = 10.0        # realised share within this many points of the target
MIN_CHECK_N = 10


def _f(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _key(name: Any) -> str:
    return str(name or "").strip().lower().replace(" ", "_").replace("-", "_")


def parse_targets(raw: Any) -> Dict[str, Dict[str, Any]]:
    """{name: {"kind": "scale", mean, sd} | {"kind": "shares", shares}}. Raises ValueError on a bad target."""
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("persona_spec.traits must be an object {trait: {mean, sd} | {shares: {...}}}")
    out: Dict[str, Dict[str, Any]] = {}
    for name, t in raw.items():
        k = _key(name)
        if not k or not isinstance(t, dict):
            raise ValueError(f"persona_spec.traits.{name} must be an object")
        if isinstance(t.get("shares"), dict):
            shares = {str(a): _f(b) for a, b in t["shares"].items()}
            if not shares or any(v is None or v < 0 for v in shares.values()) or sum(shares.values()) <= 0:
                raise ValueError(f"persona_spec.traits.{name}.shares must be non-negative numbers")
            tot = sum(shares.values())
            out[k] = {"kind": "shares", "shares": {a: round(v / tot, 4) for a, v in shares.items()}}
            continue
        mean, sd = _f(t.get("mean")), _f(t.get("sd"))
        if mean is None or not LO <= mean <= HI:
            raise ValueError(f"persona_spec.traits.{name}.mean must be between {LO:g} and {HI:g}")
        if sd is None or sd < 0 or sd > 2.5:
            raise ValueError(f"persona_spec.traits.{name}.sd must be between 0 and 2.5")
        out[k] = {"kind": "scale", "mean": mean, "sd": sd}
    return out


def parse_correlations(raw: Any, targets: Dict[str, Dict[str, Any]]) -> Dict[Tuple[str, str], float]:
    """{"a~b": r} (also "a|b" or "a,b") between two scale traits, -0.95 <= r <= 0.95."""
    out: Dict[Tuple[str, str], float] = {}
    if not raw:
        return out
    if not isinstance(raw, dict):
        raise ValueError("persona_spec.trait_correlations must be an object {\"a~b\": r}")
    for pair, r in raw.items():
        parts = [_key(p) for p in str(pair).replace("|", "~").replace(",", "~").split("~")]
        rv = _f(r)
        if len(parts) != 2 or rv is None or not -0.95 <= rv <= 0.95:
            raise ValueError(f"persona_spec.trait_correlations.{pair} must name two traits and a value in [-0.95, 0.95]")
        a, b = parts
        if (targets.get(a) or {}).get("kind") != "scale" or (targets.get(b) or {}).get("kind") != "scale":
            raise ValueError(f"persona_spec.trait_correlations.{pair}: both traits need a mean and sd target")
        out[tuple(sorted((a, b)))] = rv
    if out:     # the pairs one by one can all be fine while the matrix they make is impossible
        scale = sorted({t for pair in out for t in pair})
        if _cholesky(_matrix(scale, out)) is None:
            raise ValueError("persona_spec.trait_correlations do not form a valid correlation matrix (it must be "
                             "positive semi-definite); loosen the conflicting pairs, for example "
                             + ", ".join(f"{a}~{b}: {r:g}" for (a, b), r in sorted(out.items())))
    return out


def _matrix(scale: Sequence[str], corr: Dict[Tuple[str, str], float]) -> List[List[float]]:
    """Correlation matrix over `scale` traits; a tiny ridge lets a positive semi-definite matrix factorise."""
    return [[1.0 + 1e-6 if i == j else corr.get(tuple(sorted((a, b))), 0.0) for j, b in enumerate(scale)]
            for i, a in enumerate(scale)]


def _stratified_normals(n: int, rng: random.Random) -> List[float]:
    """n standard-normal draws, one from each 1/n slice of the distribution, in random order."""
    nd = NormalDist()
    slots = list(range(n))
    rng.shuffle(slots)
    return [nd.inv_cdf(min(1 - 1e-9, max(1e-9, (s + rng.random()) / n))) for s in slots]


def _cholesky(m: List[List[float]]) -> Optional[List[List[float]]]:
    n = len(m)
    low = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1):
            s = sum(low[i][k] * low[j][k] for k in range(j))
            if i == j:
                v = m[i][i] - s
                if v <= 1e-12:
                    return None
                low[i][j] = math.sqrt(v)
            else:
                low[i][j] = (m[i][j] - s) / low[j][j]
    return low


def _ranks(xs: Sequence[float]) -> List[int]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0] * len(xs)
    for pos, i in enumerate(order):
        r[i] = pos
    return r


def sample(n: int, targets: Dict[str, Dict[str, Any]], seed: int,
           correlations: Optional[Dict[Tuple[str, str], float]] = None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """(one {trait: value} per person, info). Scale values are rounded to 0.1 and clipped to 1-5; share traits
    carry the level name. info says whether the rank correlation was applied."""
    info: Dict[str, Any] = {"seed": seed, "n": n, "method": "stratified Gaussian quantiles, clipped to 1-5",
                            "correlation": "off"}
    if n <= 0 or not targets:
        return [{} for _ in range(max(0, n))], info
    rng = random.Random(seed)
    people: List[Dict[str, Any]] = [{} for _ in range(n)]
    scale = [k for k, t in targets.items() if t["kind"] == "scale"]
    draws: Dict[str, List[float]] = {}
    for k in scale:
        t = targets[k]
        draws[k] = [round(min(HI, max(LO, t["mean"] + t["sd"] * z)), 1) for z in _stratified_normals(n, rng)]
    corr = correlations or {}
    if corr and len(scale) >= 2 and n >= 3:
        low = _cholesky(_matrix(scale, corr))
        if low is None:
            info["correlation"] = "not applied: the asked correlations are not a valid correlation matrix"
        else:
            z = [[rng.gauss(0, 1) for _ in scale] for _ in range(n)]
            scores = [[sum(low[i][k] * row[k] for k in range(i + 1)) for i in range(len(scale))] for row in z]
            for i, k in enumerate(scale):           # Iman-Conover: values keep their marginal, order follows scores
                vals = sorted(draws[k])
                rk = _ranks([s[i] for s in scores])
                draws[k] = [vals[rk[p]] for p in range(n)]
            info["correlation"] = {f"{a}~{b}": r for (a, b), r in sorted(corr.items())}
    for k, vals in draws.items():
        for p in range(n):
            people[p][k] = vals[p]
    for k, t in targets.items():
        if t["kind"] != "shares":
            continue
        levels = list(t["shares"])
        exact = [t["shares"][lv] * n for lv in levels]
        counts = [int(math.floor(x)) for x in exact]
        for i in sorted(range(len(levels)), key=lambda i: -(exact[i] - counts[i]))[: n - sum(counts)]:
            counts[i] += 1
        dealt = [lv for lv, c in zip(levels, counts) for _ in range(c)]
        rng.shuffle(dealt)
        for p in range(n):
            people[p][k] = dealt[p]
    return people, info


def _level(v: float) -> str:
    return "low" if v < 2.5 else "high" if v > 3.5 else "middling"


def describe(values: Optional[Dict[str, Any]]) -> str:
    """'openness 4.2/5 (high), risk taking: low' for the persona prompt and the persona text."""
    if not values:
        return ""
    bits = []
    for k, v in values.items():
        label = k.replace("_", " ")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            bits.append(f"{label} {v:g}/5 ({_level(float(v))})")
        else:
            bits.append(f"{label}: {v}")
    return ", ".join(bits)


def prompt_phrase(values: Optional[Dict[str, Any]]) -> str:
    """The clause added to one person's line in the persona request."""
    d = describe(values)
    return (f"; personality on a 1-5 scale (let it shape what they do and say, never name it): {d}" if d else "")


def _mean_sd(xs: List[float]) -> Tuple[float, float]:
    m = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) if len(xs) > 1 else 0.0
    return m, sd


def check(people: List[Dict[str, Any]], targets: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Realised distribution of the people who were written vs the target. `people` = their trait dicts
    (persona_index[].psych_traits). Verdict per trait: matches, off target, or too few to judge."""
    rows: Dict[str, Any] = {}
    for k, t in targets.items():
        if t["kind"] == "scale":
            xs = [float(p[k]) for p in people if isinstance(p, dict) and isinstance(p.get(k), (int, float))]
            row: Dict[str, Any] = {"kind": "scale", "n": len(xs), "target": {"mean": t["mean"], "sd": t["sd"]}}
            if xs:
                m, sd = _mean_sd(xs)
                row["realised"] = {"mean": round(m, 2), "sd": round(sd, 2), "min": min(xs), "max": max(xs)}
                ratio = (sd / t["sd"]) if t["sd"] > 0 else None
                row["mean_gap"] = round(m - t["mean"], 2)
                row["sd_ratio"] = round(ratio, 2) if ratio is not None else None
                spread_ok = (SD_RATIO[0] <= ratio <= SD_RATIO[1]) if ratio is not None else sd <= 1e-9   # SD 0 asks for no spread
                ok = abs(m - t["mean"]) <= MEAN_TOL and spread_ok
                row["verdict"] = "too few to judge" if len(xs) < MIN_CHECK_N else ("matches" if ok else "off target")
            else:
                row["verdict"] = "missing"
        else:
            vals = [p.get(k) for p in people if isinstance(p, dict) and p.get(k) is not None]
            n = len(vals)
            real = {lv: round(100.0 * sum(1 for v in vals if v == lv) / n, 1) if n else None for lv in t["shares"]}
            gaps = {lv: round(real[lv] - 100 * s, 1) for lv, s in t["shares"].items() if real[lv] is not None}
            row = {"kind": "shares", "n": n, "target_pct": {lv: round(100 * s, 1) for lv, s in t["shares"].items()},
                   "realised_pct": real, "gap_points": gaps}
            row["verdict"] = ("missing" if not n else "too few to judge" if n < MIN_CHECK_N else
                              "matches" if all(abs(g) <= SHARE_TOL for g in gaps.values()) else "off target")
        rows[k] = row
    off = [k for k, r in rows.items() if r["verdict"] in ("off target", "missing")]
    judged = [k for k, r in rows.items() if r["verdict"] in ("matches", "off target")]
    verdict = ("off target" if off else "matches" if judged else "too few to judge")
    reading = ("The written people match the trait targets." if verdict == "matches" else
               f"Off target: {', '.join(off)}. Some people were not written or their traits drifted; check the "
               "people before approving spend." if off else
               f"Too few people to judge the trait targets ({MIN_CHECK_N}+ needed).")
    return {"version": VERSION, "traits": rows, "verdict": verdict, "off_target": off, "reading": reading,
            "tolerance": {"mean_points": MEAN_TOL, "sd_ratio": list(SD_RATIO), "share_points": SHARE_TOL},
            "note": "Simulated people role-play these traits; the check covers the values they were given, not "
                    "whether their answers show them."}


def _sd(xs: Sequence[float]) -> float:
    return _mean_sd(list(xs))[1] if len(xs) > 1 else 0.0


def spread_compare(baseline: Sequence[float], treated: Sequence[float], n_boot: int = 2000, seed: int = 7,
                   band: Tuple[float, float] = (0.9, 1.1)) -> Dict[str, Any]:
    """SD of an answer (a 1-5 rating, a 0-1 yes, a stated chance) in two runs: treated / baseline with a 90%
    bootstrap interval. Verdict: wider, narrower, similar or unclear (the interval spans the band edges)."""
    a = [float(x) for x in baseline if _f(x) is not None]
    b = [float(x) for x in treated if _f(x) is not None]
    out: Dict[str, Any] = {"n_baseline": len(a), "n_treated": len(b)}
    if len(a) < 5 or len(b) < 5:
        out.update(verdict="unclear", reading="Too few answers to compare spreads (5+ on each side needed).")
        return out
    sa, sb = _sd(a), _sd(b)
    out.update(sd_baseline=round(sa, 3), sd_treated=round(sb, 3))
    if sa == 0:
        out.update(verdict="wider" if sb > 0 else "similar", ratio=None,
                   reading="The baseline answers did not vary at all." + (" The treated run did." if sb > 0 else ""))
        return out
    rng = random.Random(seed)
    ratios = []
    for _ in range(n_boot):
        ra = _sd([a[rng.randrange(len(a))] for _ in a])
        rb = _sd([b[rng.randrange(len(b))] for _ in b])
        if ra > 0:
            ratios.append(rb / ra)
    ratios.sort()
    lo = ratios[int(0.05 * (len(ratios) - 1))] if ratios else None
    hi = ratios[int(0.95 * (len(ratios) - 1))] if ratios else None
    ratio = sb / sa
    if lo is not None and lo > band[1]:
        verdict = "wider"
    elif hi is not None and hi < band[0]:
        verdict = "narrower"
    elif lo is not None and hi is not None and lo >= band[0] and hi <= band[1]:
        verdict = "similar"
    else:
        verdict = "unclear"
    out.update(ratio=round(ratio, 3), ci90=[round(lo, 3), round(hi, 3)] if lo is not None else None, verdict=verdict,
               reading=(f"Spread with trait targets is {ratio:.2f}x the baseline (90% interval "
                        f"{lo:.2f}-{hi:.2f}): {verdict}." if lo is not None else f"Spread ratio {ratio:.2f}: {verdict}."))
    return out
