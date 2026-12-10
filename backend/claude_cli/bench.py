"""MarketMirror-Bench: score the simulated buyers against open human data, next to simpler comparators.

Two suites, both on public data under CC BY 4.0:

upworthy   The Upworthy Research Archive (Matias et al., Scientific Data 2021, https://upworthy.natematias.com):
           real headline A/B tests with impressions and clicks. Task: pick the headline that got the most clicks.
           Kept: tests with 2-4 headlines, 1,000+ impressions each, and a clear winner (two-proportion z >= 2.58
           over the runner-up). Methods: chance (analytic), generic_reader (one call ranks the headlines with no
           persona; the comparator that beat a persona panel in Maiorano 2026, arXiv 2609.25010) and persona_panel
           (P simulated people from a run each pick the headline they would click; ranking by votes).
twin2k     Twin-2K-500 (Toubia et al. 2025, https://huggingface.co/datasets/LLM-Digital-Twin/Twin-2K-500): 2,058 US
           people, waves 1-3 as the persona, wave 4 answers as ground truth; the same wave-4 questions answered in
           waves 1-3 give each person's test-retest ceiling. Default slice: the 40 "would you buy this product at
           this price" questions. Methods: majority (leave-one-out most common answer), no_persona (a typical US
           adult), demographics_only (the person's own 14 demographic answers, no summary call) and twin (a summary
           of that person's waves 1-3, made once per person and cached). persona_ladder compares each step on the
           same people, so the report says what demographics add over nothing and what the full twin adds over them.

Metrics: top-choice accuracy, Spearman between predicted and real ranking (upworthy); accuracy, accuracy
normalised by test-retest, Brier score on purchase yes/no, the predicted-vs-real purchase share, and per question
across people the rank correlation and the predicted/real SD ratio, and the persona ladder's paired accuracy
gains (twin2k);
calls and tokens per method. Misses are kept in the results: the point is an honest record, not a leaderboard.

Spend: nothing calls a model unless `approve_spend` is set; otherwise `run` returns an estimate. The sample is
fixed by hashing ids with a salt, so a run is reproducible without committing the data.

Stdlib only; `complete(system, user) -> (text, usage)` is injected.
"""

from __future__ import annotations

import csv
import hashlib
import html
import json
import math
import os
import random
import re
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

VERSION = 1
SALT = "marketmirror-bench-v1"
Complete = Callable[[str, str], Tuple[str, Dict[str, Any]]]
TWIN_ROWS_URL = ("https://datasets-server.huggingface.co/rows?dataset=LLM-Digital-Twin/Twin-2K-500&config=wave_split"
                 "&split=data&offset={offset}&length={length}")
DATA_LICENCE = "CC BY 4.0"
UPWORTHY_SOURCE_URL = "https://osf.io/jd64p/"            # the packages CSV (Matias et al. 2021)
TWIN_SOURCE_URL = "https://huggingface.co/datasets/LLM-Digital-Twin/Twin-2K-500"


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def upworthy_data(path: str) -> Dict[str, Any]:
    """The data block for an Upworthy result: SHA-256 of the packages CSV and its data rows."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = sum(1 for _ in csv.DictReader(f))
    return {"sha256": _sha256_file(path), "rows": rows, "licence": DATA_LICENCE, "source_url": UPWORTHY_SOURCE_URL}


def twin_data(files: Sequence[str]) -> Dict[str, Any]:
    """The data block for a Twin-2K-500 result: one SHA-256 over the cache files, taken in sorted name order."""
    h = hashlib.sha256()
    for f in sorted(files, key=os.path.basename):
        h.update(os.path.basename(f).encode("utf-8") + b"\0" + _sha256_file(f).encode("ascii") + b"\n")
    return {"sha256": h.hexdigest(), "rows": len(files), "licence": DATA_LICENCE, "source_url": TWIN_SOURCE_URL}


PRICE_PER_MTOK = {"input": 1.0, "output": 5.0}       # Claude Haiku 4.5 list price, for the estimate only


def pick(ids: Sequence[Any], n: int, salt: str = SALT) -> List[Any]:
    """A fixed sample: the n ids with the smallest salted hash."""
    return sorted(ids, key=lambda i: hashlib.sha256(f"{salt}:{i}".encode()).hexdigest())[:n]


def _json_block(text: str) -> Any:
    text = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    for o, c in (("{", "}"), ("[", "]")):
        a, b = text.find(o), text.rfind(c)
        if a != -1 and b > a:
            try:
                return json.loads(text[a:b + 1])
            except ValueError:
                continue
    return None


def spearman(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    n = len(a)
    if n < 2:
        return None

    def ranks(xs):
        order = sorted(range(n), key=lambda i: xs[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and xs[order[j + 1]] == xs[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2 + 1
            i = j + 1
        return r
    ra, rb = ranks(a), ranks(b)
    ma, mb = sum(ra) / n, sum(rb) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = math.sqrt(sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb))
    return num / den if den else None


class Meter:
    def __init__(self, complete: Complete):
        self.complete, self.calls, self.input_tokens, self.output_tokens = complete, 0, 0, 0

    def __call__(self, system: str, user: str) -> str:
        text, u = self.complete(system, user)
        self.calls += 1
        self.input_tokens += int((u or {}).get("input_tokens") or 0)
        self.output_tokens += int((u or {}).get("output_tokens") or 0)
        return text

    def usage(self) -> Dict[str, int]:
        return {"calls": self.calls, "input_tokens": self.input_tokens, "output_tokens": self.output_tokens}


_SPEND_CAP: Any = None


def _spend_cap():
    """backend/app/utils/spend_cap.py loaded by path: it is stdlib-only, and importing the app package would pull in Flask."""
    global _SPEND_CAP
    if _SPEND_CAP is None:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "utils", "spend_cap.py")
        spec = importlib.util.spec_from_file_location("_mm_spend_cap", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _SPEND_CAP = mod
    return _SPEND_CAP


def price_info() -> Tuple[Tuple[float, float], str]:
    """(input, output) USD per million tokens for LLM_MODEL_NAME, and the price source. Uses the spend cap's price
    table (MM_USD_PER_MTOK overrides it); a model not in the table falls back to the Haiku 4.5 price."""
    (pin, pout), source = _spend_cap().price_for(os.environ.get("LLM_MODEL_NAME"))
    if source.startswith("default"):
        return (PRICE_PER_MTOK["input"], PRICE_PER_MTOK["output"]), "Claude Haiku 4.5 list price (fallback: model not in the price table)"
    return (pin, pout), source


def cost(input_tokens: float, output_tokens: float) -> float:
    (pin, pout), _ = price_info()
    return round(input_tokens / 1e6 * pin + output_tokens / 1e6 * pout, 2)


def usd_fields(input_tokens: float, output_tokens: float) -> Dict[str, Any]:
    """The cost keys of an estimate or a result: the USD figure and where its price came from."""
    _, source = price_info()
    return {"usd": cost(input_tokens, output_tokens), "price_source": source}


# --------------------------------------------------------------------------
# upworthy
# --------------------------------------------------------------------------

def load_upworthy(path: str, min_impressions: int = 1000, max_arms: int = 4, z_min: float = 2.58) -> List[Dict[str, Any]]:
    """Packages CSV -> tests [{id, arms: [{headline, impressions, clicks, ctr}], winner}] with a clear winner."""
    tests: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    with open(path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            try:
                imp, clk = int(float(r.get("impressions") or 0)), int(float(r.get("clicks") or 0))
            except ValueError:
                continue
            head = (r.get("headline") or "").strip()
            tid = (r.get("clickability_test_id") or "").strip()
            if not tid or not head or imp < min_impressions:
                continue
            tests[tid].append({"headline": head, "impressions": imp, "clicks": clk, "ctr": clk / imp})
    out = []
    for tid, arms in tests.items():
        by_head: Dict[str, Dict[str, Any]] = {}
        for a in arms:                                    # same headline with other images: pool its arms
            b = by_head.setdefault(a["headline"], {"headline": a["headline"], "impressions": 0, "clicks": 0})
            b["impressions"] += a["impressions"]
            b["clicks"] += a["clicks"]
        arms = [{**b, "ctr": b["clicks"] / b["impressions"]} for b in by_head.values()]
        if not 2 <= len(arms) <= max_arms:
            continue
        arms.sort(key=lambda a: -a["ctr"])
        a, b = arms[0], arms[1]
        p = (a["clicks"] + b["clicks"]) / (a["impressions"] + b["impressions"])
        se = math.sqrt(p * (1 - p) * (1 / a["impressions"] + 1 / b["impressions"])) if 0 < p < 1 else 0
        if se and (a["ctr"] - b["ctr"]) / se >= z_min:
            out.append({"id": tid, "arms": arms, "winner": 0})
    return out


GENERIC_SYSTEM = ("You predict which headline gets the most clicks from ordinary readers scrolling a news feed. "
                  "Reply with JSON only.")


def generic_reader(test: Dict[str, Any], ask: Callable[[str, str], str], order: List[int]) -> Optional[List[float]]:
    lines = "\n".join(f"{k + 1}. {test['arms'][i]['headline']}" for k, i in enumerate(order))
    text = ask(GENERIC_SYSTEM, f"Headlines shown to equal random groups of readers:\n{lines}\n\nGive each a 0-100 score "
                               'for how many readers would click it. Reply: {"scores": [n, n, ...]} in the order above.')
    d = _json_block(text)
    sc = d.get("scores") if isinstance(d, dict) else d
    if not isinstance(sc, list) or len(sc) != len(order):
        return None
    out = [0.0] * len(order)
    try:
        for k, i in enumerate(order):
            out[i] = float(sc[k])
    except (TypeError, ValueError):
        return None
    return out


PANEL_SYSTEM = "You are this person, scrolling your feed. Answer as yourself. Reply with JSON only."
PANEL_VARIANTS = {"persona_panel": "plain", "persona_panel_feel": "feel", "persona_panel_mood": "mood"}
FEEL_ASK = ("Also say how each headline makes you feel. Most headlines make people feel nothing much, so \"neutral\" "
            "is a normal answer. pleasant runs from -1 (unpleasant) to 1 (pleasant), relevant from 0 to 1.")

_EMO = None


def _emotion():
    """backend/app/services/emotion.py by path (stdlib only); None when it is not there."""
    global _EMO
    if _EMO is None:
        try:
            import importlib.util
            path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "services", "emotion.py")
            spec = importlib.util.spec_from_file_location("mm_emotion_bench", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore[union-attr]
            _EMO = mod
        except Exception:  # noqa: BLE001
            _EMO = False
    return _EMO or None


def mood_line(person: Dict[str, Any]) -> str:
    """A fixed, mild mood for this person (seeded by who they are), worded the way emotions mode "on" words it;
    '' when the drawn mood is close to nothing much. Used by persona_panel_mood."""
    emo = _emotion()
    if not emo:
        return ""
    who = str(person.get("name") or person.get("persona") or person.get("bio") or "")[:200]
    traits = emo.affect_traits({**person, "name": who})
    r = random.Random(emo.identity_seed(who, emo.EMO_SALT + 1))
    aff = {"v": max(-0.8, min(0.8, float(traits.get("base_v", 0)) + r.uniform(-0.5, 0.5))), "a": r.uniform(-0.4, 0.5),
           "d": r.uniform(-0.3, 0.3), "brand_v": 0.0, "t_h": 0.0, "last": None}
    return emo.prompt_line(aff, traits, 0.0)


def panel_votes(test: Dict[str, Any], ask: Callable[[str, str], str], people: List[Dict[str, Any]],
                order: List[int], variant: str = "plain") -> Tuple[Optional[List[float]], List[List[Optional[Dict[str, Any]]]]]:
    """Each person picks the headline they would click (votes per arm, in the test's own arm order). variant "feel"
    also asks how each headline makes them feel (returned per person, per arm); "mood" adds a mild seeded mood."""
    votes = [0.0] * len(test["arms"])
    lines = "\n".join(f"{k + 1}. {test['arms'][i]['headline']}" for k, i in enumerate(order))
    got = 0
    feels: List[List[Optional[Dict[str, Any]]]] = []
    for p in people:
        who = str(p.get("persona") or p.get("bio") or p.get("name") or "an adult")[:1200]
        mood = mood_line(p) if variant == "mood" else ""
        if variant == "feel":
            tail = (f"Which one would you click, if any? {FEEL_ASK}\n"
                    'Reply: {"click": number or 0, "feel": [{"emotion": "neutral|interest|joy|trust|surprise|fomo|'
                    'irritation|anxiety|sadness|disgust|regret|pressured", "pleasant": 0.0, "relevant": 0.0, '
                    '"words": "under 8 words"}, one per headline in the order above]}')
        else:
            tail = 'Which one would you click, if any? Reply: {"click": number or 0}'
        d = _json_block(ask(PANEL_SYSTEM, f"Who you are: {who}\n" + (f"{mood}\n" if mood else "")
                            + f"\nThese headlines are in your feed:\n{lines}\n\n{tail}"))
        try:
            k = int((d or {}).get("click") or 0)
        except (TypeError, ValueError, AttributeError):
            continue
        got += 1
        if 1 <= k <= len(order):
            votes[order[k - 1]] += 1
        fl = (d or {}).get("feel") if variant == "feel" else None
        if isinstance(fl, list) and len(fl) == len(order):
            row: List[Optional[Dict[str, Any]]] = [None] * len(order)
            for kk, i in enumerate(order):
                row[i] = fl[kk] if isinstance(fl[kk], dict) else None
            feels.append(row)
    return (votes if got else None), feels


def persona_panel(test: Dict[str, Any], ask: Callable[[str, str], str], people: List[Dict[str, Any]],
                  order: List[int]) -> Optional[List[float]]:
    return panel_votes(test, ask, people, order)[0]


def _seed(salt: str) -> int:
    return int(hashlib.sha256(salt.encode("utf-8")).hexdigest()[:12], 16)


def bootstrap_ci(xs: Sequence[Optional[float]], reps: int = 2000, salt: str = SALT) -> Optional[List[float]]:
    """95% percentile interval of the mean, resampling the units (tests or people); fixed seed, so reproducible."""
    v = [float(x) for x in xs if x is not None]
    if len(v) < 2:
        return None
    r = random.Random(_seed(salt))
    means = sorted(sum(r.choices(v, k=len(v))) / len(v) for _ in range(reps))
    return [round(means[int(0.025 * reps)], 3), round(means[min(reps - 1, int(0.975 * reps))], 3)]


def paired_diff(a: Dict[str, float], b: Dict[str, float], reps: int = 2000, salt: str = SALT) -> Optional[Dict[str, Any]]:
    """Mean of a - b over the units both scored, with a paired bootstrap 95% interval."""
    keys = sorted(set(a) & set(b), key=str)
    if len(keys) < 2:
        return None
    d = [float(a[k]) - float(b[k]) for k in keys]
    return {"n": len(keys), "diff": round(sum(d) / len(d), 3), "ci95": bootstrap_ci(d, reps, salt)}


def score_upworthy(tests: List[Dict[str, Any]], preds: Dict[str, Optional[List[float]]]) -> Dict[str, Any]:
    hits, rhos, n = 0, [], 0
    per_test: Dict[str, int] = {}
    for t in tests:
        p = preds.get(t["id"])
        if not p:
            continue
        n += 1
        top = max(range(len(p)), key=lambda i: (p[i], -i))
        hit = int(top == t["winner"] and p.count(p[top]) == 1)        # a tie at the top is not a hit
        hits += hit
        per_test[t["id"]] = hit
        rho = spearman(p, [a["ctr"] for a in t["arms"]])
        if rho is not None:
            rhos.append(rho)
    return {"n": n, "top_choice_accuracy": round(hits / n, 3) if n else None,
            "ci95": bootstrap_ci(list(per_test.values()), salt=f"{SALT}:upworthy"),
            "spearman": round(sum(rhos) / len(rhos), 3) if rhos else None, "missing": len(tests) - n,
            "per_test": per_test}


def unanimity(preds: Dict[str, Optional[List[float]]], share: float = 0.8) -> Optional[float]:
    """Share of tests where at least `share` of the panel picked the same headline: a caricature / herding proxy
    (real readers split; CoMPosT-style personas that all act alike do not)."""
    vs = [v for v in preds.values() if v and sum(v) > 0]
    if not vs:
        return None
    return round(sum(1 for v in vs if max(v) / sum(v) >= share) / len(vs), 3)


def feel_checks(tests: List[Dict[str, Any]], feels: Dict[str, List[List[Optional[Dict[str, Any]]]]]) -> Dict[str, Any]:
    """From persona_panel_feel: does pleasantness run against real clicks the way the negativity effect says it should
    (Robertson et al. 2023: each negative word raised click-through on Upworthy), and do the feelings look like people
    (enough 'nothing much', not caricatured)? Both are needed before feelings may steer anything."""
    emo = _emotion()
    rhos, appraised = [], []
    for t in tests:
        rows = feels.get(t["id"]) or []
        if not rows:
            continue
        means = []
        for i in range(len(t["arms"])):
            ps = []
            for row in rows:
                f = row[i] if i < len(row) else None
                try:
                    ps.append(max(-1.0, min(1.0, float((f or {}).get("pleasant")))))
                except (TypeError, ValueError):
                    pass
                if emo and f:
                    nf = emo.normalize_feel(f)
                    if nf:
                        a = emo.appraise(nf)
                        appraised.append({**nf, "emotion": a["emotion"], "intensity": a["intensity"]})
            means.append(sum(ps) / len(ps) if ps else None)
        if all(m is not None for m in means):
            rho = spearman(means, [a["ctr"] for a in t["arms"]])
            if rho is not None:
                rhos.append(rho)
    out: Dict[str, Any] = {"tests_with_feelings": len(rhos)}
    if rhos:
        mean = round(sum(rhos) / len(rhos), 3)
        out.update({"valence_ctr_spearman": mean, "ci95": bootstrap_ci(rhos, salt=f"{SALT}:negativity"),
                    "negativity_sign_matches": mean < 0})
    if emo and appraised:
        out["quality"] = emo.quality_flags(appraised)
    return out


def run_upworthy(path: str, n: int, complete: Optional[Complete], methods: Sequence[str], people: Sequence[Dict[str, Any]] = (),
                 panel_size: int = 10, approve_spend: bool = False, parallel: int = 4) -> Dict[str, Any]:
    tests = load_upworthy(path)
    sample = [t for t in tests if t["id"] in set(pick([t["id"] for t in tests], n))]
    chance = sum(1 / len(t["arms"]) for t in sample) / len(sample) if sample else None
    out: Dict[str, Any] = {"suite": "upworthy", "tests_available": len(tests), "tests": len(sample),
                           "methods": {"chance": {"top_choice_accuracy": round(chance, 3) if chance else None,
                                                  "n": len(sample), "calls": 0}}}
    people = list(people)[:panel_size]
    if "persona_panel" in methods and not people:
        out["methods"]["persona_panel"] = {"skipped": "needs people: pass --run-dir of a prepared run"}
    for m in methods:
        if m in PANEL_VARIANTS and not people:
            out["methods"][m] = {"skipped": "needs people: pass --run-dir of a prepared run"}
    calls = {"generic_reader": len(sample), **{m: len(sample) * len(people) for m in PANEL_VARIANTS}}
    est_in = sum(calls[m] for m in methods if m in calls) * 400
    out["estimate"] = {"calls": sum(calls[m] for m in methods if m in calls), **usd_fields(est_in, est_in / 8)}
    if not approve_spend or complete is None:
        out["dry_run"] = True
        return out
    for m in methods:
        if m not in calls or (m in PANEL_VARIANTS and not people):
            continue
        meter = Meter(complete)
        feels: Dict[str, List[List[Optional[Dict[str, Any]]]]] = {}

        def one(t):
            order = pick(list(range(len(t["arms"]))), len(t["arms"]), salt=t["id"])   # fixed shuffled order
            try:
                if m == "generic_reader":
                    return t["id"], generic_reader(t, meter, order)
                votes, fl = panel_votes(t, meter, people, order, PANEL_VARIANTS[m])
                if fl:
                    feels[t["id"]] = fl
                return t["id"], votes
            except Exception:  # noqa: BLE001 - a failed test is counted as missing
                return t["id"], None
        with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
            preds = dict(pool.map(one, sample))
        res = {**score_upworthy(sample, preds), **meter.usage(), **usd_fields(meter.input_tokens, meter.output_tokens)}
        if m in PANEL_VARIANTS:
            res["unanimity"] = unanimity(preds)
        if m == "persona_panel_feel":
            res["feelings"] = feel_checks(sample, feels)
        out["methods"][m] = res
    ids = [t["id"] for t in sample]

    def full(per: Dict[str, int]) -> Dict[str, int]:      # a test a method failed to score counts as a miss
        return {i: per.get(i, 0) for i in ids}
    for m in PANEL_VARIANTS:
        if m != "persona_panel" and "per_test" in out["methods"].get(m, {}):
            for base in ("persona_panel", "generic_reader"):
                if "per_test" in out["methods"].get(base, {}):
                    out["methods"][m][f"vs_{base}"] = paired_diff(full(out["methods"][m]["per_test"]),
                                                                  full(out["methods"][base]["per_test"]),
                                                                  salt=f"{SALT}:{m}:{base}")
    return out


# --------------------------------------------------------------------------
# mind (MIND news-click suite)
# --------------------------------------------------------------------------

MIND_NO_PERSONA_SYSTEM = "You are a news reader browsing a feed. Reply with JSON only."
MIND_HISTORY_SYSTEM = (
    "You are a news reader with the given recent reading history. "
    "Score which candidate headline you are most likely to click next. Reply with JSON only."
)


def load_mind(data_dir: str) -> Tuple[List[Dict[str, Any]], Dict[str, Tuple[int, int]]]:
    """Load MIND news.tsv and behaviors.tsv from data_dir.

    Returns (impressions, item_stats) where item_stats maps news_id -> (clicks, impressions).
    """
    news_path = os.path.join(data_dir, "news.tsv")
    beh_path = os.path.join(data_dir, "behaviors.tsv")
    if not os.path.isfile(news_path) or not os.path.isfile(beh_path):
        raise ValueError(f"bench mind: expected news.tsv and behaviors.tsv in {data_dir}")
    titles: Dict[str, str] = {}
    with open(news_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.rstrip("\n\r").split("\t")
            if len(parts) >= 4 and parts[0]:
                titles[parts[0]] = parts[3].strip()
    impressions: List[Dict[str, Any]] = []
    item_stats: Dict[str, List[int]] = {}
    with open(beh_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.rstrip("\n\r").split("\t")
            if len(parts) < 5:
                continue
            imp_id, user_id, _time, hist_raw, imp_raw = parts[0], parts[1], parts[2], parts[3], parts[4]
            history_titles = [titles[nid] for nid in hist_raw.split() if nid in titles]
            cands: List[Dict[str, Any]] = []
            for tok in imp_raw.split():
                if "-" not in tok:
                    continue
                nid, lbl_s = tok.rsplit("-", 1)
                if nid not in titles or lbl_s not in ("0", "1"):
                    continue
                lbl = int(lbl_s)
                cands.append({"news_id": nid, "title": titles[nid], "clicked": lbl})
                st = item_stats.setdefault(nid, [0, 0])
                st[0] += lbl
                st[1] += 1
            pos = sum(c["clicked"] for c in cands)
            neg = len(cands) - pos
            if pos >= 1 and neg >= 1:
                impressions.append({
                    "id": str(imp_id),
                    "user_id": user_id,
                    "history": history_titles,
                    "candidates": cands,
                })
    return impressions, {k: (v[0], v[1]) for k, v in item_stats.items()}


def _impression_auc(scores: Sequence[float], labels: Sequence[int]) -> Optional[float]:
    pos_idx = [i for i, y in enumerate(labels) if y == 1]
    neg_idx = [i for i, y in enumerate(labels) if y == 0]
    if not pos_idx or not neg_idx:
        return None
    wins = 0.0
    for i in pos_idx:
        for j in neg_idx:
            if scores[i] > scores[j]:
                wins += 1.0
            elif scores[i] == scores[j]:
                wins += 0.5
    return wins / (len(pos_idx) * len(neg_idx))


def score_mind(impressions: Sequence[Dict[str, Any]], preds: Dict[str, Optional[List[float]]]) -> Dict[str, Any]:
    top1_hits: List[Optional[float]] = []
    aucs: List[Optional[float]] = []
    per_top1: Dict[str, int] = {}
    for imp in impressions:
        sc = preds.get(imp["id"])
        cands = imp["candidates"]
        if not sc or len(sc) != len(cands):
            top1_hits.append(None)
            aucs.append(None)
            continue
        labels = [c["clicked"] for c in cands]
        best_i = max(range(len(sc)), key=lambda i: sc[i])
        hit = 1 if labels[best_i] == 1 else 0
        top1_hits.append(float(hit))
        per_top1[imp["id"]] = hit
        aucs.append(_impression_auc(sc, labels))
    valid_top1 = [x for x in top1_hits if x is not None]
    valid_auc = [x for x in aucs if x is not None]
    return {
        "n": len(valid_top1),
        "top1_accuracy": round(sum(valid_top1) / len(valid_top1), 3) if valid_top1 else None,
        "top1_ci95": bootstrap_ci(top1_hits, salt=f"{SALT}:mind:top1"),
        "auc": round(sum(valid_auc) / len(valid_auc), 3) if valid_auc else None,
        "auc_ci95": bootstrap_ci(aucs, salt=f"{SALT}:mind:auc"),
        "per_impression": per_top1,
    }


def _mind_llm_scores(imp: Dict[str, Any], ask: Callable[[str, str], str], order: List[int],
                     with_history: bool) -> Optional[List[float]]:
    cands = imp["candidates"]
    lines = "\n".join(f"{k + 1}. {cands[i]['title']}" for k, i in enumerate(order))
    hist_block = ""
    system = MIND_NO_PERSONA_SYSTEM
    if with_history:
        system = MIND_HISTORY_SYSTEM
        recent = imp.get("history") or []
        if recent:
            hist_lines = "\n".join(f"- {t}" for t in recent[-15:])
            hist_block = f"User's recent click history (titles only):\n{hist_lines}\n\n"
        else:
            hist_block = "User's recent click history: (none)\n\n"
    prompt = (f"{hist_block}Candidate headlines shown:\n{lines}\n\n"
              'Give each candidate a 0-100 score for likelihood of being clicked. '
              'Reply: {"scores": [n, n, ...]} in the order above.')
    text = ask(system, prompt)
    d = _json_block(text)
    sc = d.get("scores") if isinstance(d, dict) else d
    if not isinstance(sc, list) or len(sc) != len(order):
        return None
    out = [0.0] * len(order)
    try:
        for k, i in enumerate(order):
            out[i] = float(sc[k])
    except (TypeError, ValueError):
        return None
    return out


def run_mind(data_dir: str, n: int, complete: Optional[Complete], methods: Sequence[str],
             approve_spend: bool = False, parallel: int = 4) -> Dict[str, Any]:
    impressions, item_stats = load_mind(data_dir)
    sample = [imp for imp in impressions if imp["id"] in set(pick([imp["id"] for imp in impressions], n))]
    chance_top1 = (sum(sum(c["clicked"] for c in imp["candidates"]) / len(imp["candidates"]) for imp in sample)
                   / len(sample)) if sample else None
    out: Dict[str, Any] = {
        "suite": "mind",
        "impressions_available": len(impressions),
        "impressions": len(sample),
        "methods": {
            "chance": {
                "top1_accuracy": round(chance_top1, 3) if chance_top1 is not None else None,
                "auc": 0.5 if sample else None,
                "n": len(sample),
                "calls": 0,
            }
        },
    }
    if "popularity" in methods:
        pop_preds: Dict[str, Optional[List[float]]] = {}
        for imp in sample:
            scores = []
            for c in imp["candidates"]:
                clicks, imps = item_stats.get(c["news_id"], (0, 0))
                loo_imps = max(0, imps - 1)
                loo_clicks = max(0, clicks - c["clicked"])
                scores.append(loo_clicks / loo_imps if loo_imps > 0 else 0.0)
            pop_preds[imp["id"]] = scores
        out["methods"]["popularity"] = {**score_mind(sample, pop_preds), "calls": 0}

    llm_methods = [m for m in methods if m in ("no_persona", "history_reader")]
    est_calls = len(llm_methods) * len(sample)
    est_in = est_calls * 500
    out["estimate"] = {"calls": est_calls, **usd_fields(est_in, est_in / 8)}
    if not approve_spend or complete is None:
        out["dry_run"] = True
        return out

    for m in llm_methods:
        meter = Meter(complete)
        with_hist = m == "history_reader"

        def one(imp):
            order = pick(list(range(len(imp["candidates"]))), len(imp["candidates"]), salt=imp["id"])
            try:
                return imp["id"], _mind_llm_scores(imp, meter, order, with_hist)
            except Exception:  # noqa: BLE001 - failed impression counted as missing
                return imp["id"], None

        with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
            preds = dict(pool.map(one, sample))
        out["methods"][m] = {
            **score_mind(sample, preds),
            **meter.usage(),
            **usd_fields(meter.input_tokens, meter.output_tokens),
        }
    return out


# --------------------------------------------------------------------------
# twin2k
# --------------------------------------------------------------------------

def fetch_twin(cache_dir: str, n: int, log: Callable[[str], None] = lambda m: None) -> List[str]:
    """Download the first n wave_split rows (public, no key) into cache_dir as one JSON file per pid."""
    os.makedirs(cache_dir, exist_ok=True)
    paths = []
    for off in range(0, n, 20):
        url = TWIN_ROWS_URL.format(offset=off, length=min(20, n - off))
        with urllib.request.urlopen(url, timeout=120) as resp:            # noqa: S310 - fixed public URL
            data = json.load(resp)
        for row in data.get("rows") or []:
            r = row.get("row") or {}
            p = os.path.join(cache_dir, f"twin_{r.get('pid')}.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(r, f)
            paths.append(p)
        log(f"bench: fetched {len(paths)} Twin-2K-500 rows")
    return paths


def twin_items(row: Dict[str, Any], blocks: str = "pricing") -> List[Dict[str, Any]]:
    """Single-answer items (MC questions and Likert matrix rows) with the wave-4 answer and the waves 1-3 answer."""
    def parse(s):
        return json.loads(s) if isinstance(s, str) else (s or [])
    w4, w13 = parse(row.get("wave4_Q_wave4_A")), parse(row.get("wave4_Q_wave1_3_A"))
    earlier = {}
    for blk in w13:
        for q in blk.get("Questions") or []:
            earlier[q.get("QuestionID")] = (q.get("Answers") or {}).get("SelectedByPosition")
    items = []
    for blk in w4:
        if blocks == "pricing" and "pricing" not in str(blk.get("BlockName") or "").lower():
            continue
        for q in blk.get("Questions") or []:
            ans = (q.get("Answers") or {}).get("SelectedByPosition")
            prev = earlier.get(q.get("QuestionID"))
            if q.get("QuestionType") == "MC" and isinstance(ans, int) and q.get("Options"):
                items.append({"id": q["QuestionID"], "text": q["QuestionText"], "options": q["Options"],
                              "answer": ans, "retest": prev if isinstance(prev, int) else None})
            elif q.get("QuestionType") == "Matrix" and isinstance(ans, list) and q.get("Columns"):
                for k, row_text in enumerate(q.get("Rows") or []):
                    if k < len(ans) and isinstance(ans[k], int):
                        pv = prev[k] if isinstance(prev, list) and k < len(prev) and isinstance(prev[k], int) else None
                        items.append({"id": f"{q['QuestionID']}_{k}", "text": f"{q['QuestionText']} {row_text}",
                                      "options": q["Columns"], "answer": ans[k], "retest": pv})
    return items


SUMMARY_SYSTEM = ("Summarise a survey respondent for someone who must predict their future answers: demographics, "
                  "values, habits, money and shopping behaviour, typical answer style. Plain prose, under 900 words.")
ANSWER_SYSTEM = "You predict how a specific person answers survey questions. Reply with JSON only."


def twin_summary(row: Dict[str, Any], ask: Callable[[str, str], str], cache_dir: Optional[str]) -> str:
    path = os.path.join(cache_dir, f"summary_{row.get('pid')}.txt") if cache_dir else None
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            return f.read()
    text = ask(SUMMARY_SYSTEM, str(row.get("wave1_3_persona_text") or "")[:120000])
    if path and text.strip():
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    return text


def twin_demographics(row: Dict[str, Any]) -> str:
    """The person's own answers in the waves 1-3 Demographics block (region, sex, age, schooling, race, citizenship,
    marital status, religion, party, income, views, household, employment), one line each. No model call: this is
    the demographics_only persona, the comparator that says what the full twin adds over demographics alone."""
    raw = row.get("wave1_3_persona_json")
    try:
        blocks = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except ValueError:
        return ""
    lines = []
    for blk in blocks if isinstance(blocks, list) else []:
        if not isinstance(blk, dict) or "demograph" not in str(blk.get("BlockName") or "").lower():
            continue
        for q in blk.get("Questions") or []:
            text = str((q.get("Answers") or {}).get("SelectedText") or "").strip()
            if text and q.get("QuestionText"):
                lines.append(f"- {str(q['QuestionText']).strip()} {text}")
    return "\n".join(lines)


GROUP_QUESTIONS = {"region": "part of the united states", "sex": "sex that you were assigned", "age": "how old are you",
                   "income": "total family income", "schooling": "highest level of schooling"}
MIN_GROUP = 5


def demographic_groups(row: Dict[str, Any]) -> Dict[str, str]:
    """{attribute: answer} for the demographic questions used to compare group gaps (region, sex, age, income,
    schooling). Region keeps its name only ("Midwest"), not the state list."""
    raw = row.get("wave1_3_persona_json")
    try:
        blocks = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except ValueError:
        return {}
    out: Dict[str, str] = {}
    for blk in blocks if isinstance(blocks, list) else []:
        if not isinstance(blk, dict) or "demograph" not in str(blk.get("BlockName") or "").lower():
            continue
        for q in blk.get("Questions") or []:
            text = str(q.get("QuestionText") or "").lower()
            ans = str((q.get("Answers") or {}).get("SelectedText") or "").strip()
            for attr, needle in GROUP_QUESTIONS.items():
                if needle in text and ans:
                    out[attr] = ans.split(" (")[0]
    return out


def group_gaps(people: List[Dict[str, Any]], preds: Dict[Tuple[Any, str], int]) -> Dict[str, Any]:
    """Buy share by demographic group, simulated next to real, and how much wider the simulated gaps are.
    Per attribute: the range (highest minus lowest group share) on each side, their ratio, and whether the
    simulated top group is the real one. Groups with fewer than MIN_GROUP people are left out. Chen, Zhu & Zheng
    (2026, arXiv 2607.26348) report simulated segment gaps 2-4x wider than real ones; this measures it here."""
    by_attr: Dict[str, Dict[str, List[Tuple[bool, bool]]]] = defaultdict(lambda: defaultdict(list))
    people_in: Dict[str, Dict[str, set]] = defaultdict(lambda: defaultdict(set))
    for p in people:
        groups = demographic_groups(p.get("row") or {})
        for it in p["items"]:
            pr = preds.get((p["pid"], it["id"]))
            ys, yr = _is_yes(it, pr), _is_yes(it, it["answer"])
            if ys is None or yr is None:
                continue
            for attr, label in groups.items():
                by_attr[attr][label].append((ys, yr))
                people_in[attr][label].add(p["pid"])
    out: Dict[str, Any] = {}
    for attr, groups in by_attr.items():
        rows = []
        for label, pairs in groups.items():
            if len(people_in[attr][label]) < MIN_GROUP:
                continue
            rows.append({"group": label, "people": len(people_in[attr][label]), "answers": len(pairs),
                         "simulated": round(sum(a for a, _ in pairs) / len(pairs), 3),
                         "real": round(sum(b for _, b in pairs) / len(pairs), 3)})
        if len(rows) < 2:
            continue
        sim_range = max(r["simulated"] for r in rows) - min(r["simulated"] for r in rows)
        real_range = max(r["real"] for r in rows) - min(r["real"] for r in rows)
        out[attr] = {"groups": sorted(rows, key=lambda r: -r["real"]),
                     "simulated_range": round(sim_range, 3), "real_range": round(real_range, 3),
                     "inflation": round(sim_range / real_range, 2) if real_range > 0 else None,
                     "top_group_hit": max(rows, key=lambda r: r["simulated"])["group"] == max(rows, key=lambda r: r["real"])["group"],
                     "rank_correlation": spearman([r["simulated"] for r in rows], [r["real"] for r in rows])}
    ratios = sorted(v["inflation"] for v in out.values() if v.get("inflation") is not None)
    if ratios:
        mid = len(ratios) // 2
        out["_summary"] = {"attributes": len(ratios),
                           "median_inflation": ratios[mid] if len(ratios) % 2 else round((ratios[mid - 1] + ratios[mid]) / 2, 2),
                           "top_group_hits": sum(1 for k, v in out.items() if k != "_summary" and v.get("top_group_hit")),
                           "min_group": MIN_GROUP}
    return out


def answer_items(persona: str, items: List[Dict[str, Any]], ask: Callable[[str, str], str],
                 feel: bool = False) -> Dict[str, int]:
    qs = "\n".join(f"{k + 1}. {it['text']}\n   Options: " + " | ".join(f"{j + 1}) {o}" for j, o in enumerate(it["options"]))
                   for k, it in enumerate(items))
    ask_for = ('Give the option number this person picks for each question. Reply: {"answers": [n, n, ...]} in order.'
               if not feel else
               "For each question, first note how it makes this person feel (pleasant from -1 to 1; most things feel "
               "like nothing much, near 0), then give the option number they pick. "
               'Reply: {"feel": [p, p, ...], "answers": [n, n, ...]} in order.')
    d = _json_block(ask(ANSWER_SYSTEM, f"The person:\n{persona}\n\nQuestions:\n{qs}\n\n{ask_for}"))
    ans = d.get("answers") if isinstance(d, dict) else d
    out = {}
    for it, a in zip(items, ans if isinstance(ans, list) else []):
        try:
            out[it["id"]] = int(a)
        except (TypeError, ValueError):
            continue
    return out


def _is_yes(it: Dict[str, Any], pos: Optional[int]) -> Optional[bool]:
    if pos is None or not 1 <= pos <= len(it["options"]):
        return None
    return str(it["options"][pos - 1]).lower().startswith("yes")


def score_twin(people: List[Dict[str, Any]], preds: Dict[Tuple[Any, str], int]) -> Dict[str, Any]:
    n = hit = retest_n = retest_hit = 0
    brier, sim_yes, real_yes, yn = [], 0, 0, 0
    for p in people:
        for it in p["items"]:
            pr = preds.get((p["pid"], it["id"]))
            if pr is None:
                continue
            n += 1
            hit += int(pr == it["answer"])
            if it.get("retest") is not None:
                retest_n += 1
                retest_hit += int(it["retest"] == it["answer"])
            ys, yr = _is_yes(it, pr), _is_yes(it, it["answer"])
            if ys is not None and yr is not None:
                yn += 1
                sim_yes += ys
                real_yes += yr
                brier.append((float(ys) - float(yr)) ** 2)
    acc = hit / n if n else None
    ceiling = retest_hit / retest_n if retest_n else None
    rank, spread = person_ranking(people, preds)
    per_person: Dict[str, float] = {}
    for p in people:
        got = [int(preds[(p["pid"], it["id"])] == it["answer"]) for it in p["items"] if (p["pid"], it["id"]) in preds]
        if got:
            per_person[str(p["pid"])] = round(sum(got) / len(got), 4)
    return {"n": n, "accuracy": round(acc, 3) if acc is not None else None,
            "ci95": bootstrap_ci(list(per_person.values()), salt=f"{SALT}:twin"), "per_person": per_person,
            "test_retest": round(ceiling, 3) if ceiling is not None else None,
            "normalized_accuracy": round(acc / ceiling, 3) if acc is not None and ceiling else None,
            "brier_purchase": round(sum(brier) / len(brier), 3) if brier else None,
            "predicted_purchase_share": round(sim_yes / yn, 3) if yn else None,
            "real_purchase_share": round(real_yes / yn, 3) if yn else None,
            "rank_correlation": rank, "sd_ratio": spread, "group_gaps": group_gaps(people, preds)}


def _sd(xs: Sequence[float]) -> float:
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


def person_ranking(people: List[Dict[str, Any]],
                   preds: Dict[Tuple[Any, str], int]) -> Tuple[Optional[float], Optional[float]]:
    """How well a method tells people apart, per question across the people who got it (option positions as ranks).

    rank_correlation: mean Spearman between predicted and real answers over questions where both vary.
    sd_ratio: mean of predicted SD / real SD over questions where the real answers vary; below 1 means the
    simulated people are less spread out than the real ones. Accuracy alone hides both.
    """
    by_item: Dict[str, List[Tuple[int, int]]] = defaultdict(list)
    for p in people:
        for it in p["items"]:
            pr = preds.get((p["pid"], it["id"]))
            if pr is not None and 1 <= pr <= len(it["options"]):   # a model may answer 0 or past the last option
                by_item[it["id"]].append((pr, it["answer"]))
    rhos, ratios = [], []
    for pairs in by_item.values():
        if len(pairs) < 2:
            continue
        sim, real = [float(a) for a, _ in pairs], [float(b) for _, b in pairs]
        real_sd = _sd(real)
        if not real_sd:
            continue
        ratios.append(_sd(sim) / real_sd)
        rho = spearman(sim, real)
        if rho is not None:
            rhos.append(rho)
    return (round(sum(rhos) / len(rhos), 3) if rhos else None,
            round(sum(ratios) / len(ratios), 3) if ratios else None)


def run_twin(rows: List[Dict[str, Any]], n: int, complete: Optional[Complete], methods: Sequence[str],
             items_per_person: int = 20, blocks: str = "pricing", approve_spend: bool = False,
             cache_dir: Optional[str] = None, parallel: int = 4) -> Dict[str, Any]:
    by_pid = {r.get("pid"): r for r in rows if r.get("pid") is not None}
    chosen = pick(list(by_pid), n)
    people = []
    for pid in chosen:
        items = twin_items(by_pid[pid], blocks)
        keep = set(pick([it["id"] for it in items], items_per_person, salt=f"{SALT}:{pid}"))
        people.append({"pid": pid, "items": [it for it in items if it["id"] in keep], "row": by_pid[pid]})
    out: Dict[str, Any] = {"suite": "twin2k", "blocks": blocks, "people": len(people),
                           "items": sum(len(p["items"]) for p in people), "methods": {}}
    # leave-one-out majority: the most common wave-4 answer among the other people
    counts: Dict[str, Counter] = defaultdict(Counter)
    for p in people:
        for it in p["items"]:
            counts[it["id"]][it["answer"]] += 1
    maj = {}
    for p in people:
        for it in p["items"]:
            c = counts[it["id"]].copy()
            c[it["answer"]] -= 1
            best = [k for k, v in c.most_common() if v > 0]
            if best:
                maj[(p["pid"], it["id"])] = best[0]
    out["methods"]["majority"] = {**score_twin(people, maj), "calls": 0}
    calls = {"no_persona": len(people), "demographics_only": len(people), "twin": 2 * len(people),
             "twin_affect": 2 * len(people)}
    answering = [m for m in methods if m in calls]
    # one answer call per person per method (~1,500 tokens in, ~300 out), plus one cached summary per person (~30,000
    # in, ~1,200 out) when a twin method runs; twin and twin_affect share the summary
    twins = bool({"twin", "twin_affect"} & set(answering))
    est_in = len(people) * (1500 * len(answering) + (30000 if twins else 0))
    est_out = len(people) * (300 * len(answering) + (1200 if twins else 0))
    out["estimate"] = {"calls": sum(calls[m] for m in answering), **usd_fields(est_in, est_out)}
    if not approve_spend or complete is None:
        out["dry_run"] = True
        return out
    for m in answering:
        meter = Meter(complete)

        def one(p):
            try:
                if m == "no_persona":
                    persona = "A typical adult living in the United States."
                elif m == "demographics_only":
                    demo = twin_demographics(p["row"])
                    if not demo:
                        return p["pid"], None        # no demographics on file: left out, not filled with a guess
                    persona = "An adult living in the United States. What they said about themselves:\n" + demo
                else:
                    persona = twin_summary(p["row"], meter, cache_dir)
                return p["pid"], answer_items(persona, p["items"], meter, feel=(m == "twin_affect"))
            except Exception:  # noqa: BLE001 - a failed person is counted as missing
                return p["pid"], {}
        with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
            got = dict(pool.map(one, people))
        preds = {(pid, qid): a for pid, ans in got.items() for qid, a in (ans or {}).items()}
        out["methods"][m] = {**score_twin(people, preds), **meter.usage(),
                             **usd_fields(meter.input_tokens, meter.output_tokens)}
        if m == "demographics_only":
            out["methods"][m]["no_demographics"] = sum(1 for ans in got.values() if ans is None)
    if "per_person" in out["methods"].get("twin_affect", {}) and "per_person" in out["methods"].get("twin", {}):
        out["methods"]["twin_affect"]["vs_twin"] = paired_diff(out["methods"]["twin_affect"]["per_person"],
                                                               out["methods"]["twin"]["per_person"], salt=f"{SALT}:twin_affect")
    ladder = persona_ladder(out["methods"])
    if ladder:
        out["persona_ladder"] = ladder
    return out


# from least to most persona: a generic adult, the person's demographics, a summary of everything they answered
LADDER = ("no_persona", "demographics_only", "twin")


def persona_ladder(methods: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """What each richer persona adds over the next simpler one that ran, on the same people.

    accuracy_gain is the per-person accuracy difference with a paired bootstrap 95% interval; rank_correlation_gain
    is the change in how well the method tells people apart (see person_ranking). Persona richness can raise the
    second without the first, so both are reported. Each step's per-person diff is also stored on the richer method
    as vs_<simpler>.
    """
    ran = [m for m in LADDER if "per_person" in (methods.get(m) or {})]
    steps = []
    for simpler, richer in zip(ran, ran[1:]):
        a, b = methods[richer], methods[simpler]
        gain = paired_diff(a["per_person"], b["per_person"], salt=f"{SALT}:{richer}-{simpler}")
        a[f"vs_{simpler}"] = gain
        ra, rb = a.get("rank_correlation"), b.get("rank_correlation")
        steps.append({"from": simpler, "to": richer,
                      "accuracy": [b.get("accuracy"), a.get("accuracy")], "accuracy_gain": gain,
                      "rank_correlation": [rb, ra],
                      "rank_correlation_gain": round(ra - rb, 3) if ra is not None and rb is not None else None,
                      "sd_ratio": [b.get("sd_ratio"), a.get("sd_ratio")]})
    return steps


# --------------------------------------------------------------------------
# the gate for turning emotions "on" by default
# --------------------------------------------------------------------------

MIN_COVERAGE = 0.9        # the feelings panel must score at least 90% of the sampled tests
GATE_RULE = ("Emotions stay 'observe' by default. 'on' may become the default only if every check passes: "
             "(1) on Upworthy, the feelings panel is at least as accurate as both persona_panel and generic_reader; "
             "(2) on Twin-2K-500, twin_affect's accuracy is not lower and its Brier score not higher than twin's; "
             "(3) the feelings look human: at least 30% 'nothing much' and no caricature flag; "
             "(4) pleasantness runs against real clicks the way the negativity effect says (negative sign).")


def flip_gate(upworthy: Optional[Dict[str, Any]], twin: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Check the bench results against GATE_RULE. A check whose method was not run counts as failed."""
    um = (upworthy or {}).get("methods") or {}
    tm = (twin or {}).get("methods") or {}
    checks = []

    def add(name: str, ok: Optional[bool], detail: Any) -> None:
        checks.append({"check": name, "pass": bool(ok), "detail": detail if ok is not None else "not run"})
    feel = um.get("persona_panel_feel") or {}
    tests = (upworthy or {}).get("tests") or 0
    covered = bool(tests) and (feel.get("n") or 0) >= MIN_COVERAGE * tests
    for base in ("persona_panel", "generic_reader"):
        d = feel.get(f"vs_{base}")
        add(f"feelings panel >= {base} (Upworthy)", None if not d else (d["diff"] >= 0 and covered),
            None if not d else {**d, "scored": feel.get("n"), "tests": tests, "coverage_ok": covered})
    tw, ta = tm.get("twin") or {}, tm.get("twin_affect") or {}
    if tw.get("accuracy") is not None and ta.get("accuracy") is not None:
        ok = (ta["accuracy"] >= tw["accuracy"] and ta.get("brier_purchase") is not None
              and tw.get("brier_purchase") is not None and ta["brier_purchase"] <= tw["brier_purchase"])
        add("twin_affect >= twin (Twin-2K-500)", ok, {"accuracy": [ta["accuracy"], tw["accuracy"]],
                                                     "brier": [ta.get("brier_purchase"), tw.get("brier_purchase")],
                                                     "paired": ta.get("vs_twin")})
    else:
        add("twin_affect >= twin (Twin-2K-500)", None, None)
    q = (feel.get("feelings") or {}).get("quality") or {}
    add("feelings look human", None if not q.get("n") else (q.get("neutral_share", 0) >= 0.3 and not q.get("caricature")),
        {k: q.get(k) for k in ("n", "neutral_share", "caricature", "uniform", "positive_skew")} if q.get("n") else None)
    neg = feel.get("feelings") or {}
    add("negativity sign matches", None if "negativity_sign_matches" not in neg else neg["negativity_sign_matches"],
        {"valence_ctr_spearman": neg.get("valence_ctr_spearman"), "ci95": neg.get("ci95")} if neg else None)
    ok = all(c["pass"] for c in checks)
    return {"pass": ok, "checks": checks, "rule": GATE_RULE, "eligible_default": "on" if ok else "observe",
            "note": "The gate reports; it does not change emotion.DEFAULT_MODE."}


def render_gate(g: Dict[str, Any]) -> str:
    lines = ["# Emotion layer: default-flip gate", "", g["rule"], "",
             (f"Result: **pass**: 'on' is eligible to become the default (change emotion.DEFAULT_MODE in a reviewed PR)."
              if g["pass"] else "Result: **not passed**: the default stays **observe**."), "",
             "| check | pass | detail |", "|---|---|---|"]
    for c in g["checks"]:
        lines.append(f"| {c['check']} | {'yes' if c['pass'] else 'no'} | {json.dumps(c['detail'], ensure_ascii=False)} |")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------

def render_markdown(res: Dict[str, Any]) -> str:
    lines = [f"# MarketMirror-Bench: {res.get('suite')}", ""]
    if res.get("dry_run"):
        e = res.get("estimate") or {}
        usd = e.get("usd", e.get("usd_at_haiku"))   # older result files kept the Haiku figure under usd_at_haiku
        lines += [f"Dry run: about {e.get('calls')} model calls, roughly ${usd} at {e.get('price_source', 'Claude Haiku 4.5 list price')}. "
                  "Nothing was spent; rerun with --approve-spend.", ""]
    keys = sorted({k for m in res["methods"].values() for k, v in m.items()
                   if k not in ("skipped",) and not k.startswith("vs_") and not isinstance(v, dict)})
    lines.append("| method | " + " | ".join(keys) + " |")
    lines.append("|---" * (len(keys) + 1) + "|")
    for name, m in res["methods"].items():
        lines.append(f"| {name} | " + " | ".join(str(m.get(k, "")) for k in keys) + " |")
    ladder = res.get("persona_ladder") or []
    if ladder:
        def pair(v):
            return " -> ".join("n/a" if x is None else str(x) for x in v)
        lines += ["", "## What each persona layer adds", "",
                  "| step | accuracy | accuracy gain [95% CI, paired by person] | rank correlation | SD ratio |",
                  "|---|---|---|---|---|"]
        for s in ladder:
            g = s.get("accuracy_gain") or {}
            ci = g.get("ci95")
            gain = (f"{g['diff']:+.3f}" + (f" [{ci[0]:+.3f}, {ci[1]:+.3f}]" if ci else "")) if g else "n/a"
            lines.append(f"| {s['from']} -> {s['to']} | {pair(s['accuracy'])} | {gain} | "
                         f"{pair(s['rank_correlation'])} | {pair(s['sd_ratio'])} |")
        lines += ["", "Accuracy is each arm's own; the gain is paired over the people both arms scored, so it can differ "
                      "from the plain difference. An accuracy interval that includes 0 means this sample cannot tell the "
                      "two apart. Rank correlation says how well a method tells people apart, which accuracy alone hides."]
    gap_rows = []
    for name, m in res["methods"].items():
        gg = m.get("group_gaps") if isinstance(m, dict) else None
        for attr, v in (gg or {}).items():
            if attr == "_summary":
                continue
            gap_rows.append(f"| {name} | {attr} | {round(100 * v['simulated_range'], 1)} | {round(100 * v['real_range'], 1)} | "
                            f"{v['inflation'] if v.get('inflation') is not None else 'n/a'} | "
                            f"{'yes' if v.get('top_group_hit') else 'no'} | {v.get('rank_correlation')} |")
    if gap_rows:
        lines += ["", "## Gaps between demographic groups", "",
                  "Highest minus lowest group's buy share, in points (groups with at least "
                  f"{MIN_GROUP} people). Inflation above 1 means the simulated groups differ more than the real ones.", "",
                  "| method | attribute | simulated gap | real gap | inflation | same top group | rank correlation |",
                  "|---|---|---|---|---|---|---|"] + gap_rows
    lines += ["", "Human data: CC BY 4.0. Simulated answers are compared with what real people did; a method that does "
                  "not beat the simpler comparators is reported as such."]
    return "\n".join(lines)


def render_html(results: List[Dict[str, Any]]) -> str:
    body = "".join(f"<section><pre>{html.escape(render_markdown(r))}</pre></section>" for r in results)
    return ("<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,"
            "initial-scale=1'><title>MarketMirror-Bench</title><style>body{font:15px/1.5 system-ui;max-width:900px;"
            "margin:24px auto;padding:0 16px;background:#fff;color:#111}pre{white-space:pre-wrap;overflow-x:auto}"
            "@media(prefers-color-scheme:dark){body{background:#111;color:#eee}}</style></head><body>"
            "<h1>MarketMirror-Bench</h1>" + body + "</body></html>")
