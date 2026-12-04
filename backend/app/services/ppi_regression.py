"""PPI++ for regression coefficients (#922): logistic regression and the multinomial-logit conjoint part-worths.

A small real sample (labelled: real answers Y with the panel's prediction f(X) for the same question) and many
simulated answers (unlabelled: the panel's predictions f(X~)) give coefficients with valid intervals however good or
bad the panel is. This is the prediction-powered inference of Angelopoulos, Duchi & Zrnic, "PPI++: Efficient
Prediction-Powered Inference" (arXiv 2311.01453), ported from ppi_py's `ppi_logistic_pointestimate`,
`_logistic_get_stats`, `_calc_lhat_glm` and `ppi_logistic_ci` (MIT), with the logistic loss generalised to the
multinomial logit.

    theta_lambda = argmin  (1/n) sum_i l(X_i, Y_i) + lambda [ (1/N) sum_j l(X~_j, f~_j) - (1/n) sum_i l(X_i, f_i) ]

The rectified loss is convex for lambda in [0, 1] (the Hessian of a logit loss does not depend on the label), so a
damped Newton method (IRLS) solves it. Lambda is power-tuned as in ppi_py (fit at lambda = 1, then

    lambda = tr(H^-1 (C + C') H^-1) / (2 (1 + n/N) tr(H^-1 V_f H^-1)),  clipped to [0, 1],

with C the cross-covariance of the labelled gradients at the real and the predicted labels, V_f the covariance of
the predicted-label gradients over both samples and H the Hessian averaged over both samples), and the estimate is
refitted at that lambda. The sandwich variance is

    Sigma = H^-1 ( (n/N) Cov(lambda g~_f) + Cov(g_Y - lambda g_f) ) H^-1,  se_k = sqrt(Sigma_kk / n).

lambda = 0 gives the classical estimate on the real answers alone; with perfect predictions lambda = N / (n + N) and
the estimate and its interval equal the classical ones on all n + N answers. Labels may be soft (a probability, or a
share per option), which is how a panel's prediction enters. Every observation is a choice among alternatives with
feature vectors; a logistic row is the choice between x (label y) and a zero vector (label 1 - y).

Frequency weights are allowed on the unlabelled side (a simulated task seen by many people is one row with a weight).
Stdlib only, no model calls.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

Vec = List[float]
Mat = List[List[float]]
Obs = Tuple[List[Vec], Vec]               # (feature vector per alternative, label weight per alternative)
Z95 = 1.959964

# --------------------------------------------------------------------------
# small dense linear algebra
# --------------------------------------------------------------------------


def zeros(r: int, c: int) -> Mat:
    return [[0.0] * c for _ in range(r)]


def matmul(A: Mat, B: Mat) -> Mat:
    Bt = list(zip(*B))
    return [[sum(a * b for a, b in zip(row, col)) for col in Bt] for row in A]


def inverse(A: Mat) -> Optional[Mat]:
    """Gauss-Jordan with partial pivoting; None when singular."""
    n = len(A)
    M = [list(map(float, row)) + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(A)]
    scale = max((abs(x) for row in A for x in row), default=1.0) or 1.0
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(M[r][c]))
        if abs(M[piv][c]) < 1e-13 * scale:
            return None
        M[c], M[piv] = M[piv], M[c]
        p = M[c][c]
        M[c] = [x / p for x in M[c]]
        for r in range(n):
            if r != c and M[r][c]:
                f = M[r][c]
                M[r] = [x - f * y for x, y in zip(M[r], M[c])]
    return [row[n:] for row in M]


def solve(A: Mat, b: Vec) -> Optional[Vec]:
    inv = inverse(A)
    return None if inv is None else [sum(a * x for a, x in zip(row, b)) for row in inv]


def wcov(rows: Sequence[Vec], w: Optional[Sequence[float]] = None) -> Mat:
    """Covariance of the rows (frequency weights, denominator sum(w) - 1, like numpy.cov)."""
    d = len(rows[0]) if rows else 0
    w = list(w) if w is not None else [1.0] * len(rows)
    tot = sum(w)
    if tot <= 1 or not d:
        return zeros(d, d)
    m = [sum(wi * r[k] for wi, r in zip(w, rows)) / tot for k in range(d)]
    C = zeros(d, d)
    for wi, r in zip(w, rows):
        dv = [r[k] - m[k] for k in range(d)]
        for a in range(d):
            if dv[a]:
                ca, fa = C[a], wi * dv[a]
                for b in range(a, d):
                    ca[b] += fa * dv[b]
    for a in range(d):
        for b in range(a, d):
            C[a][b] /= (tot - 1)
            C[b][a] = C[a][b]
    return C


def wcross(A: Sequence[Vec], B: Sequence[Vec]) -> Mat:
    """(1/n) sum (a - mean a)(b - mean b)' + its transpose (ppi_py's cov_grads, population denominator)."""
    n = len(A)
    d = len(A[0]) if n else 0
    ma = [sum(r[k] for r in A) / n for k in range(d)]
    mb = [sum(r[k] for r in B) / n for k in range(d)]
    C = zeros(d, d)
    for a_, b_ in zip(A, B):
        da = [a_[k] - ma[k] for k in range(d)]
        db = [b_[k] - mb[k] for k in range(d)]
        for i in range(d):
            for j in range(d):
                C[i][j] += (da[i] * db[j] + db[i] * da[j]) / n
    return C


def trace(A: Mat) -> float:
    return sum(A[i][i] for i in range(len(A)))


# --------------------------------------------------------------------------
# the logit loss for one observation
# --------------------------------------------------------------------------

def _probs(alts: List[Vec], theta: Vec) -> Vec:
    us = [sum(t * x for t, x in zip(theta, a)) for a in alts]
    m = max(us)
    es = [math.exp(u - m) for u in us]
    z = sum(es)
    return [e / z for e in es]


def loss(o: Obs, theta: Vec) -> float:
    alts, y = o
    us = [sum(t * x for t, x in zip(theta, a)) for a in alts]
    m = max(us)
    lse = m + math.log(sum(math.exp(u - m) for u in us))
    return lse * sum(y) - sum(yj * u for yj, u in zip(y, us))


def grad(o: Obs, theta: Vec, y: Optional[Vec] = None) -> Vec:
    """sum_j (p_j - y_j) x_j (with the label weights summing to 1)."""
    alts, y0 = o
    y = y0 if y is None else y
    p = _probs(alts, theta)
    d = len(theta)
    g = [0.0] * d
    for pj, yj, a in zip(p, y, alts):
        c = pj - yj
        if c:
            for k in range(d):
                g[k] += c * a[k]
    return g


def hess_add(H: Mat, o: Obs, theta: Vec, w: float) -> None:
    """H += w * (sum_j p_j x_j x_j' - xbar xbar'), xbar = sum_j p_j x_j. Label-free."""
    alts = o[0]
    p = _probs(alts, theta)
    d = len(theta)
    xbar = [sum(pj * a[k] for pj, a in zip(p, alts)) for k in range(d)]
    for pj, a in zip(p, alts):
        dv = [a[k] - xbar[k] for k in range(d)]
        nz = [k for k in range(d) if dv[k]]
        f = w * pj
        for i in nz:
            Hi, fi = H[i], f * dv[i]
            for j in nz:
                Hi[j] += fi * dv[j]


# --------------------------------------------------------------------------
# PPI++ estimator
# --------------------------------------------------------------------------

class Data:
    """labelled: list of (alts, y_real); yhat: the prediction per labelled observation; unlabelled: list of
    (alts, yhat_unlabelled) with frequency weights `wu` (default 1)."""

    def __init__(self, labelled: List[Obs], yhat: List[Vec], unlabelled: List[Obs], wu: Optional[Sequence[float]] = None):
        if not labelled or not unlabelled:
            raise ValueError("need real (labelled) and simulated (unlabelled) answers")
        if len(yhat) != len(labelled):
            raise ValueError("one prediction per real answer is needed")
        self.L, self.Yhat, self.U = labelled, yhat, unlabelled
        self.wu = [float(x) for x in wu] if wu is not None else [1.0] * len(unlabelled)
        self.n, self.N = len(labelled), sum(self.wu)
        self.d = len(labelled[0][0][0])


def _objective(D: Data, theta: Vec, lam: float) -> float:
    v = sum(loss(o, theta) for o in D.L) / D.n
    if lam:
        v += lam * (sum(w * loss(o, theta) for o, w in zip(D.U, D.wu)) / D.N
                    - sum(loss((o[0], yh), theta) for o, yh in zip(D.L, D.Yhat)) / D.n)
    return v


def _gradient(D: Data, theta: Vec, lam: float) -> Vec:
    d = D.d
    g = [0.0] * d
    for o in D.L:
        for k, x in enumerate(grad(o, theta)):
            g[k] += x / D.n
    if lam:
        for o, w in zip(D.U, D.wu):
            for k, x in enumerate(grad(o, theta)):
                g[k] += lam * w * x / D.N
        for o, yh in zip(D.L, D.Yhat):
            for k, x in enumerate(grad(o, theta, yh)):
                g[k] -= lam * x / D.n
    return g


def _hessian(D: Data, theta: Vec, lam: float) -> Mat:
    H = zeros(D.d, D.d)
    if 1 - lam:
        for o in D.L:
            hess_add(H, o, theta, (1 - lam) / D.n)
    if lam:
        for o, w in zip(D.U, D.wu):
            hess_add(H, o, theta, lam * w / D.N)
    return H


def fit(D: Data, lam: float, theta0: Optional[Vec] = None, max_iter: int = 100, tol: float = 1e-10) -> Tuple[Vec, Dict[str, Any]]:
    """Damped Newton (IRLS) on the rectified loss; a tiny ridge only if the Hessian is singular."""
    theta = list(theta0) if theta0 else [0.0] * D.d
    f = _objective(D, theta, lam)
    info = {"iterations": 0, "converged": False, "ridge": 0.0}
    for it in range(max_iter):
        g = _gradient(D, theta, lam)
        H = _hessian(D, theta, lam)
        step = solve(H, g)
        ridge = 0.0
        while step is None:
            ridge = ridge * 10 if ridge else 1e-8 * (trace(H) / D.d or 1.0)
            step = solve([[H[i][j] + (ridge if i == j else 0.0) for j in range(D.d)] for i in range(D.d)], g)
        info["ridge"] = max(info["ridge"], ridge)
        t = 1.0
        while True:
            cand = [a - t * s for a, s in zip(theta, step)]
            fc = _objective(D, cand, lam)
            if fc <= f + 1e-4 * t * -sum(a * b for a, b in zip(g, step)) or t < 1e-10:
                break
            t /= 2
        dec = sum(a * b for a, b in zip(g, step))
        theta, f = cand, fc
        info["iterations"] = it + 1
        if abs(dec) < tol:
            info["converged"] = True
            break
    if any(abs(x) > 30 for x in theta):
        info["warning"] = "some coefficients are very large: a level may be chosen always or never (separation)"
    return theta, info


def stats(D: Data, theta: Vec) -> Dict[str, Any]:
    """Per-observation gradients at the real and the predicted labels, and the inverse Hessian averaged over both
    samples (as ppi_py's _logistic_get_stats with use_unlabeled=True)."""
    H = zeros(D.d, D.d)
    tot = D.n + D.N
    for o in D.L:
        hess_add(H, o, theta, 1.0 / tot)
    for o, w in zip(D.U, D.wu):
        hess_add(H, o, theta, w / tot)
    inv = inverse(H)
    if inv is None:
        r = 1e-8 * (trace(H) / D.d or 1.0)
        inv = inverse([[H[i][j] + (r if i == j else 0.0) for j in range(D.d)] for i in range(D.d)])
    return {"g": [grad(o, theta) for o in D.L], "gh": [grad(o, theta, yh) for o, yh in zip(D.L, D.Yhat)],
            "ghu": [grad(o, theta) for o in D.U], "inv_h": inv}


def lambda_hat(D: Data, st: Dict[str, Any], coord: Optional[int] = None) -> float:
    """ppi_py _calc_lhat_glm(clip=True), with the unlabelled side's frequency weights."""
    C = wcross(st["g"], st["gh"])
    Vf = wcov(st["gh"] + st["ghu"], [1.0] * D.n + D.wu)
    Hi = st["inv_h"]
    if coord is None:
        num = trace(matmul(matmul(Hi, C), Hi))
        den = 2 * (1 + D.n / D.N) * trace(matmul(matmul(Hi, Vf), Hi))
    else:
        v = Hi[coord]
        num = sum(v[i] * C[i][j] * v[j] for i in range(D.d) for j in range(D.d))
        den = 2 * (1 + D.n / D.N) * sum(v[i] * Vf[i][j] * v[j] for i in range(D.d) for j in range(D.d))
    lam = num / den if den > 1e-300 else 0.0
    return max(0.0, min(1.0, lam))


def sandwich(D: Data, st: Dict[str, Any], lam: float) -> Mat:
    """Sigma = H^-1 ((n/N) Cov(lambda g~) + Cov(g - lambda g_hat)) H^-1 (ppi_logistic_ci)."""
    vu = wcov([[lam * x for x in r] for r in st["ghu"]], D.wu)
    vl = wcov([[a - lam * b for a, b in zip(r1, r2)] for r1, r2 in zip(st["g"], st["gh"])])
    mid = [[D.n / D.N * vu[i][j] + vl[i][j] for j in range(D.d)] for i in range(D.d)]
    return matmul(matmul(st["inv_h"], mid), st["inv_h"])


def classical(labelled: List[Obs]) -> Dict[str, Any]:
    """The usual estimate on the real answers alone: MLE with the sandwich (robust) variance."""
    d = len(labelled[0][0][0])
    D = Data(labelled, [o[1] for o in labelled], [([[0.0] * d], [1.0])], [1e-12])
    theta, info = fit(D, 0.0)
    H = zeros(d, d)
    for o in labelled:
        hess_add(H, o, theta, 1.0 / len(labelled))
    inv = inverse(H) or inverse([[H[i][j] + (1e-8 if i == j else 0) for j in range(d)] for i in range(d)])
    V = wcov([grad(o, theta) for o in labelled])
    S = matmul(matmul(inv, V), inv)
    se = [math.sqrt(max(0.0, S[k][k]) / len(labelled)) for k in range(d)]
    return {"theta": theta, "se": se, "sigma": S, "n": len(labelled), "fit": info}


def ppi(D: Data, lam: Any = "auto", z: float = Z95, coord: Optional[int] = None) -> Dict[str, Any]:
    """PPI++ point estimate, standard errors, intervals and lambda; `lam` a number fixes lambda."""
    if lam == "auto":
        th1, _ = fit(D, 1.0)
        lam_v = lambda_hat(D, stats(D, th1), coord)
        theta, info = fit(D, lam_v, th1)
    else:
        lam_v = max(0.0, min(1.0, float(lam)))
        theta, info = fit(D, lam_v)
    st = stats(D, theta)
    S = sandwich(D, st, lam_v)
    se = [math.sqrt(max(0.0, S[k][k]) / D.n) for k in range(D.d)]
    return {"theta": theta, "se": se, "ci": [[t - z * s, t + z * s] for t, s in zip(theta, se)], "lambda": lam_v,
            "sigma": S, "n": D.n, "N": D.N, "fit": info}


def summarize(names: List[str], D: Data, z: float = Z95, lam: Any = "auto", sim_theta: Optional[Vec] = None) -> Dict[str, Any]:
    """PPI++ next to the real-only estimate per coefficient, with the effective number of real answers."""
    res = ppi(D, lam, z)
    cl = classical(D.L)
    rows = []
    effs = []
    for k, name in enumerate(names):
        se_p, se_c = res["se"][k], cl["se"][k]
        eff = D.n * (se_c / se_p) ** 2 if se_p > 0 and se_c > 0 else None
        if eff is not None:
            effs.append(eff)
        rows.append({"name": name, "estimate": round(res["theta"][k], 4), "se": round(se_p, 4),
                     "ci": [round(x, 4) for x in res["ci"][k]],
                     "real_only": {"estimate": round(cl["theta"][k], 4), "se": round(se_c, 4),
                                   "ci": [round(cl["theta"][k] - z * se_c, 4), round(cl["theta"][k] + z * se_c, 4)]},
                     "simulated": round(sim_theta[k], 4) if sim_theta else None,
                     "effective_n": round(eff, 1) if eff is not None else None,
                     "excludes_zero": res["ci"][k][0] > 0 or res["ci"][k][1] < 0})
    effs.sort()
    tr_p = sum(res["se"][k] ** 2 for k in range(D.d))
    tr_c = sum(cl["se"][k] ** 2 for k in range(D.d))
    eff_all = D.n * tr_c / tr_p if tr_p > 0 else None
    return {"method": "PPI++ (Angelopoulos, Duchi & Zrnic 2023; ppi_py ppi_logistic_ci, generalised to the multinomial logit)",
            "lambda": round(res["lambda"], 4), "n_real": D.n, "n_simulated": round(D.N, 1), "coefficients": rows,
            "effective_n": round(eff_all, 1) if eff_all is not None else None,
            "effective_n_median": round(effs[len(effs) // 2], 1) if effs else None,
            "worth_extra_real": round(max(0.0, eff_all - D.n), 1) if eff_all is not None else None,
            "fit": res["fit"], "_sigma": res["sigma"], "_theta": res["theta"]}


# --------------------------------------------------------------------------
# logistic regression on survey answers
# --------------------------------------------------------------------------

def _levels(real: List[Dict[str, Any]], key: str, min_real: int) -> Tuple[List[str], str]:
    counts: Dict[str, int] = {}
    for r in real:
        v = str(r.get(key) or "?")
        counts[v] = counts.get(v, 0) + 1
    kept = sorted((v for v, c in counts.items() if c >= min_real), key=lambda v: (-counts[v], v))
    return kept, (kept[0] if kept else "")


def logistic(real: List[Dict[str, Any]], synthetic: List[Dict[str, Any]], predictor: Callable[[Dict[str, Any]], float],
             by: Sequence[str] = ("segment",), min_real: int = 5, lam: Any = "auto", z: float = Z95) -> Dict[str, Any]:
    """Logistic regression of the real answer y (0-1; 0.5 for maybe is a soft label) on one-hot audience columns.
    Reference level per column: its most common real level. Levels with fewer than `min_real` real answers become
    "other" (dropped if "other" is also too thin). The prediction is the panel's answer for that person's cell."""
    cols: List[Tuple[str, List[str], str]] = []
    for key in by:
        kept, ref = _levels(real, key, min_real)
        if not kept:
            raise ValueError(f"no {key} has {min_real}+ real answers")
        others = sum(1 for r in real if str(r.get(key) or "?") not in kept)
        if others >= min_real:
            kept.append("other")
        cols.append((key, kept, ref))

    def level(r, key, kept):
        v = str(r.get(key) or "?")
        return v if v in kept else ("other" if "other" in kept else None)

    names = ["intercept"] + [f"{key}={lv}" for key, kept, ref in cols for lv in kept if lv != ref]

    def x_of(r) -> Optional[Vec]:
        x = [1.0]
        for key, kept, ref in cols:
            lv = level(r, key, kept)
            if lv is None:
                return None
            x += [1.0 if lv == k else 0.0 for k in kept if k != ref]
        return x

    def obs(x: Vec, y: float) -> Obs:
        return ([x, [0.0] * len(x)], [y, 1.0 - y])
    L, Yh, dropped = [], [], 0
    for r in real:
        x = x_of(r)
        if x is None:
            dropped += 1
            continue
        y, f = min(1.0, max(0.0, float(r["y"]))), min(1.0, max(0.0, float(predictor(r))))
        L.append(obs(x, y))
        Yh.append([f, 1.0 - f])
    U, wu = [], []
    for r in synthetic:
        x = x_of(r)
        if x is None:
            continue
        f = min(1.0, max(0.0, float(predictor(r))))
        U.append(obs(x, f))
        wu.append(max(0.0, float(r.get("weight") or 1.0)))
    if len(L) < 10 or len(U) < 10:
        raise ValueError("need at least 10 real and 10 simulated answers")
    tot = sum(wu) or 1.0
    wu = [w * len(wu) / tot for w in wu]                       # weights as frequencies summing to N
    D = Data(L, Yh, U, wu)
    sim = classical([(o[0], o[1]) for o in U]) if len(U) >= 10 else None
    out = summarize(names, D, z, lam, sim["theta"] if sim else None)
    th = out.pop("_theta")
    out.pop("_sigma")

    def sig(v):
        return 1 / (1 + math.exp(-max(-30.0, min(30.0, v))))
    for row in out["coefficients"]:
        row["odds_ratio"] = round(math.exp(row["estimate"]), 3) if row["name"] != "intercept" else None
    rates = {}
    for key, kept, ref in cols:
        for lv in kept:
            idx = names.index(f"{key}={lv}") if lv != ref else None
            rates[f"{key}={lv}"] = round(sig(th[0] + (th[idx] if idx else 0.0)), 4)
    out.update({"model": "logistic", "by": list(by), "reference": {key: ref for key, _, ref in cols},
                "rates_calibrated": rates, "dropped_real": dropped,
                "label": "Coefficients on the log-odds scale from real answers, made more precise by the simulated "
                         "panel (PPI++). The interval stays valid however good or bad the panel is."})
    out["reading"] = _reading(out, "coefficient")
    return out


# --------------------------------------------------------------------------
# conjoint (multinomial logit with a none option)
# --------------------------------------------------------------------------

def _price_num(v: Any) -> Optional[float]:
    import re
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(v).replace(",", ""))
    return float(m.group(0)) if m else None


def conjoint_features(prof: Dict[str, str], attributes: Dict[str, List[str]]) -> Vec:
    """Same coding as choice_methods._features: one-hot of every level but the first, plus the none constant."""
    x: Vec = []
    for a, levels in attributes.items():
        x += [1.0 if prof.get(a) == lv else 0.0 for lv in levels[1:]]
    return x + [0.0]


def _alts(task: List[Dict[str, str]], attributes: Dict[str, List[str]]) -> List[Vec]:
    k = sum(len(v) - 1 for v in attributes.values()) + 1
    return [conjoint_features(p, attributes) for p in task] + [[0.0] * (k - 1) + [1.0]]


def conjoint(choice: Dict[str, Any], real_tasks: List[Tuple[List[Dict[str, str]], Optional[int]]],
             price_attribute: Optional[str] = None, lam: Any = "auto", z: float = Z95) -> Dict[str, Any]:
    """Calibrate a run's simulated conjoint (choice_conjoint.json: fit.part_worths, fit.none, design, answered) with
    real choices: (task profiles, chosen index or None for none). The prediction for any task is the choice share the
    simulated model gives it; the simulated side is the run's design, each task weighted by the simulated choices."""
    fitd = choice.get("fit") or {}
    pw = fitd.get("part_worths") or {}
    if not pw:
        raise ValueError("the run's conjoint has no part-worths (choice_conjoint.json fit.part_worths)")
    attributes = {a: list(lv.keys()) for a, lv in pw.items()}
    names = [f"{a}={lv}" for a, levels in attributes.items() for lv in levels[1:]] + ["none"]
    sim_theta = [float(pw[a][lv]) for a, levels in attributes.items() for lv in levels[1:]] + [float(fitd.get("none") or 0.0)]
    design = choice.get("design") or []
    if not design:
        raise ValueError("the run's conjoint has no design")

    def predict(task) -> Vec:
        return _probs(_alts(task, attributes), sim_theta)
    L, Yh, skipped = [], [], 0
    for task, chosen in real_tasks:
        if any(p.get(a) not in levels for p in task for a, levels in attributes.items()):
            skipped += 1
            continue
        alts = _alts(task, attributes)
        y = [0.0] * len(alts)
        y[len(task) if chosen is None else chosen] = 1.0
        L.append((alts, y))
        Yh.append(predict(task))
    if len(L) < 10:
        raise ValueError(f"need at least 10 real choice tasks that match the run's attributes and levels ({len(L)} found"
                         + (f", {skipped} skipped" if skipped else "") + ")")
    per_task = max(1.0, float(fitd.get("observations") or (choice.get("answered") or 1) * len(design)) / len(design))
    U = [(_alts(task, attributes), predict(task)) for task in design]
    D = Data(L, Yh, U, [per_task] * len(U))
    out = summarize(names, D, z, lam, sim_theta)
    th, S = out.pop("_theta"), out.pop("_sigma")
    calibrated: Dict[str, Dict[str, Any]] = {}
    k = 0
    rows = {r["name"]: r for r in out["coefficients"]}
    for a, levels in attributes.items():
        calibrated[a] = {levels[0]: {"estimate": 0.0, "ci": [0.0, 0.0], "reference": True, "simulated": 0.0}}
        for lv in levels[1:]:
            r = rows[f"{a}={lv}"]
            calibrated[a][lv] = {"estimate": r["estimate"], "ci": r["ci"], "real_only_ci": r["real_only"]["ci"],
                                 "simulated": r["simulated"], "effective_n": r["effective_n"]}
            k += 1
    ranges = {a: max(v["estimate"] for v in lv.values()) - min(v["estimate"] for v in lv.values()) for a, lv in calibrated.items()}
    tot = sum(ranges.values()) or 1.0
    out.update({"model": "conjoint", "attributes": attributes, "part_worths": calibrated,
                "none": rows["none"], "importance": {a: round(r / tot, 3) for a, r in sorted(ranges.items(), key=lambda kv: -kv[1])},
                "real_tasks": len(L), "skipped_real_tasks": skipped,
                "label": "Part-worths from real choices, made more precise by the simulated panel (PPI++). The interval "
                         "stays valid however good or bad the panel is; importance is a point reading."})
    price_attribute = price_attribute or choice.get("price_attribute") or ((choice.get("spec") or {}).get("price_attribute"))
    if price_attribute in attributes:
        out["price"] = price_sensitivity(attributes, th, S, D.n, price_attribute, z,
                                         sim_slope=(choice.get("wtp") or {}).get("utility_per_unit"))
    out["reading"] = _reading(out, "part-worth")
    return out


def price_sensitivity(attributes: Dict[str, List[str]], theta: Vec, sigma: Mat, n: int, attr: str, z: float = Z95,
                      sim_slope: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Utility per currency unit: the least-squares slope of the price levels' part-worths on their prices (the
    reference level at 0). The slope is a fixed linear combination of the coefficients, so its variance is c' Sigma c
    / n and the interval is exact under the PPI++ normal approximation. Willingness to pay per level is -part-worth /
    slope: a direction, given without an interval."""
    names = [(a, lv) for a, levels in attributes.items() for lv in levels[1:]]
    levels = attributes[attr]
    prices = [_price_num(lv) for lv in levels]
    if any(p is None for p in prices) or len(set(prices)) < 2:
        return None
    mp = sum(prices) / len(prices)
    Sxx = sum((p - mp) ** 2 for p in prices)
    c = [0.0] * len(theta)
    for i, (a, lv) in enumerate(names):
        if a == attr:
            c[i] = (prices[levels.index(lv)] - mp) / Sxx
    slope = sum(ci * t for ci, t in zip(c, theta))
    var = sum(c[i] * sigma[i][j] * c[j] for i in range(len(c)) for j in range(len(c))) / n
    se = math.sqrt(max(0.0, var))
    out = {"attribute": attr, "utility_per_unit": round(slope, 5), "se": round(se, 5),
           "ci": [round(slope - z * se, 5), round(slope + z * se, 5)], "sign_ok": slope < 0,
           "falls_with_price": slope + z * se < 0, "simulated_utility_per_unit": sim_slope,
           "note": "calibrated with real choices; willingness to pay per level is a direction (no interval)"}
    if slope < 0:
        merged: Dict[str, Dict[str, float]] = {}
        for i, (a, lv) in enumerate(names):
            if a != attr:
                merged.setdefault(a, {attributes[a][0]: 0.0})[lv] = round(-theta[i] / slope, 2)
        out["wtp_direction"] = merged
    return out


def _reading(out: Dict[str, Any], what: str) -> str:
    sig = [r["name"] for r in out["coefficients"] if r["excludes_zero"] and r["name"] not in ("intercept", "none")]
    s = (f"With {out['n_real']} real answers and {out['n_simulated']:.0f} simulated ones, lambda is {out['lambda']}: "
         + ("the panel adds little, so these are close to the real-only estimates. " if out["lambda"] < 0.1 else
            f"the panel adds the precision of about {out['worth_extra_real']:.0f} more real answers. "
            if out.get("worth_extra_real") else "")
         + (f"{len(sig)} {what}(s) have a 95% interval that excludes zero: {', '.join(sig[:5])}." if sig
            else f"No {what} has a 95% interval that excludes zero yet."))
    p = out.get("price")
    if p:
        s += (f" Price: {p['utility_per_unit']:+.4f} utility per unit (95% interval {p['ci'][0]:+.4f} to {p['ci'][1]:+.4f})"
              + (", falling with price." if p["falls_with_price"] else ", not clearly falling with price."))
    return s


def markdown(out: Dict[str, Any]) -> str:
    L = [f"# Calibrated {'conjoint part-worths' if out['model'] == 'conjoint' else 'logistic coefficients'} (PPI++)", "",
         out["reading"], "", out["label"], "",
         f"Real answers: {out['n_real']}. Simulated answers: {out['n_simulated']:.0f}. Lambda: {out['lambda']}. "
         f"Effective real answers: {out.get('effective_n')}.", "",
         "| Coefficient | Calibrated | 95% interval | Real only | Simulated | Effective n |", "|---|---|---|---|---|---|"]
    for r in out["coefficients"]:
        ro = r["real_only"]
        L.append(f"| {r['name']} | {r['estimate']:+.3f} | {r['ci'][0]:+.3f} to {r['ci'][1]:+.3f} | "
                 f"{ro['estimate']:+.3f} ({ro['ci'][0]:+.3f} to {ro['ci'][1]:+.3f}) | "
                 f"{'' if r['simulated'] is None else format(r['simulated'], '+.3f')} | {r['effective_n']} |")
    if out.get("importance"):
        L += ["", "Importance (point reading): " + ", ".join(f"{a} {100 * v:.0f}%" for a, v in out["importance"].items())]
    if out.get("rates_calibrated"):
        L += ["", "Calibrated rate per level (point): " + ", ".join(f"{k} {100 * v:.1f}%" for k, v in out["rates_calibrated"].items())]
    p = out.get("price")
    if p:
        L += ["", f"Price sensitivity ({p['attribute']}): {p['utility_per_unit']:+.5f} utility per unit, 95% interval "
                  f"{p['ci'][0]:+.5f} to {p['ci'][1]:+.5f}"
              + (f"; simulated {p['simulated_utility_per_unit']:+.5f}" if p.get("simulated_utility_per_unit") is not None else "")
              + f". {p['note']}."]
    L += ["", f"Method: {out['method']}."]
    if (out.get("fit") or {}).get("warning"):
        L.append(f"Warning: {out['fit']['warning']}.")
    return "\n".join(L) + "\n"


ID_COLUMNS = ("respondent", "respondent_id", "person_id", "user_id", "id", "email")


def real_conjoint_tasks(rows: List[Dict[str, Any]], choice: Dict[str, Any]) -> Tuple[List[Tuple[List[Dict[str, str]], Optional[int]]], Dict[str, Any]]:
    """Real choice tasks from a CSV, in one of two shapes:
    design-indexed  {respondent, task, choice}: task is 1-based into the run's design, choice 0 or "none" for none,
                    else 1-based option;
    long            one row per option shown: {respondent, task, <every attribute>, chosen (1/0)}; a task with no
                    chosen option counts as none."""
    pw = (choice.get("fit") or {}).get("part_worths") or {}
    attrs = list(pw)
    design = choice.get("design") or []
    if not rows:
        return [], {"shape": None}
    low = {k.strip().lower(): k for k in rows[0]}
    idc = next((low[c] for c in ID_COLUMNS if c in low), None)
    tcol = low.get("task")
    acols = {a: low.get(a.strip().lower()) for a in attrs}
    tasks: List[Tuple[List[Dict[str, str]], Optional[int]]] = []
    bad = 0
    if tcol and all(acols.values()):
        ccol = low.get("chosen") or low.get("choice") or low.get("selected")
        if not ccol:
            raise ValueError("long conjoint rows need a chosen column (1 for the option picked, else 0)")
        groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        order: List[Tuple[str, str]] = []
        for i, r in enumerate(rows):
            key = (str(r.get(idc) if idc else "all"), str(r.get(tcol)))
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(r)
        for key in order:
            opts, picked = [], None
            for r in groups[key]:
                opts.append({a: str(r.get(acols[a]) or "").strip() for a in attrs})
                if str(r.get(ccol) or "").strip().lower() in ("1", "true", "yes", "y"):
                    picked = len(opts) - 1 if picked is None else picked
            tasks.append((opts, picked))
        return tasks, {"shape": "long", "respondent_column": idc}
    ccol = low.get("choice") or low.get("chosen")
    if not (tcol and ccol):
        raise ValueError("real conjoint answers need task and choice columns (choice 0 = none), or one row per option "
                         f"with the attribute columns ({', '.join(attrs)}) and chosen")
    for r in rows:
        try:
            t = int(str(r.get(tcol)).strip()) - 1
        except ValueError:
            bad += 1
            continue
        c = str(r.get(ccol) or "").strip().lower()
        if not 0 <= t < len(design):
            bad += 1
            continue
        if c in ("0", "none", ""):
            tasks.append((design[t], None))
            continue
        try:
            k = int(c) - 1
        except ValueError:
            bad += 1
            continue
        if not 0 <= k < len(design[t]):
            bad += 1
            continue
        tasks.append((design[t], k))
    return tasks, {"shape": "design-indexed", "respondent_column": idc, "unreadable_rows": bad}
