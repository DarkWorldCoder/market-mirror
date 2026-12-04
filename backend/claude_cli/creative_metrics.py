"""Real per-creative metrics from Meta, TikTok and Google Ads exports (#927): hook rate, thumbstop, hold rate, CTR, CPC,
CPA and a fatigue flag. Offline, stdlib only, no connectors and no write calls to any ad account.

Definitions (each creative row also says which columns it used):

  hook rate   3-second video plays / impressions. Only Meta exports carry 3-second plays.
  thumbstop   the same early-view share on the platform's own column: Meta 3-second video plays / impressions,
              TikTok 2-second video views / impressions. Google Ads has no early-view column, so it stays empty.
  hold rate   Meta ThruPlays / 3-second video plays; TikTok 6-second video views / 2-second video views (its own
              "watched the first 6 seconds" hold). Empty on Google.
  view rate   Google Ads views / impressions (its TrueView view rate), reported apart because a view there means
              30 seconds or the whole ad, not an early stop.
  CTR         link clicks / impressions (Meta link clicks; TikTok destination clicks; Google clicks). When only all
              clicks exist, CTR uses them and says so.
  CPC, CPA    spend / clicks, spend / conversions (results).

A metric whose columns are missing from the export, or whose denominator is zero, is left empty (null), never 0.

Fatigue: per creative with 5+ dated rows, CTR and frequency are trend-tested over time with the Mann-Kendall test
(one-sided, alpha 0.05, normal approximation with the tie correction). CTR falling while frequency rises is flagged as
fatigue; CTR falling alone is "CTR falling". Frequency comes from the frequency column, else impressions / reach per
row. Daily frequency is what the exports give, so a rising line means the same people are seeing the ad more often.

Column names: Meta Ads Manager exports ("Ad name", "Day" / "Reporting starts", "Impressions", "Reach", "Frequency",
"Amount spent (USD)", "Link clicks", "Results", "3-second video plays", "ThruPlays"), TikTok Ads Manager ("Ad name",
"By Day" / "Date", "Cost", "Clicks (destination)", "Conversions", "Video views", "2-second video views", "6-second
video views", and the API names video_watched_2s / video_watched_6s / video_play_actions) and Google Ads ("Ad" /
"Ad name", "Day", "Impr.", "Clicks", "Cost", "Conversions", "Views" / "TrueView views", "Avg. impr. freq. / user").
Google's report title lines above the header and its "Total" rows are skipped.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import re
from collections import defaultdict
from datetime import datetime
from statistics import NormalDist
from typing import Any, Dict, List, Optional, Sequence, Tuple

VERSION = 1
MIN_DATED = 5
ALPHA = 0.05
PLATFORMS = ("meta", "tiktok", "google")

# canonical field -> header spellings (lowercased), per platform; "*" applies to every platform
COLUMNS: Dict[str, Dict[str, List[str]]] = {
    "*": {
        "creative": ["ad name", "ad_name", "ad", "creative name", "creative"],
        "date": ["day", "date", "reporting starts", "date_start", "by day", "stat_time_day", "week"],
        "impressions": ["impressions", "impr.", "impr"],
        "reach": ["reach", "unique users"],
        "frequency": ["frequency", "avg. impr. freq. / user", "avg. impr. freq. per user",
                      "avg. impression frequency per user"],
        "spend": ["amount spent (usd)", "amount spent", "cost", "total cost", "spend"],
        "link_clicks": ["link clicks", "inline_link_clicks", "clicks (destination)", "clicks"],
        "all_clicks": ["clicks (all)", "clicks_all"],
        "conversions": ["results", "conversions", "purchases", "leads", "conversion"],
        "currency": ["currency", "currency code"],
    },
    "meta": {
        "plays_3s": ["3-second video plays", "video_3_sec_watched_actions", "3-second video views"],
        "thruplays": ["thruplays", "thruplay", "video_thruplay_watched_actions"],
    },
    "tiktok": {
        "plays_2s": ["2-second video views", "video_watched_2s", "2-second views"],
        "plays_6s": ["6-second video views", "video_watched_6s", "6-second views"],
        "video_views": ["video views", "video_play_actions"],
    },
    "google": {
        "views": ["views", "trueview views", "video views"],
    },
}
SIGNATURE = {  # headers that identify the export's platform
    "meta": ["amount spent", "3-second video plays", "thruplays", "link clicks", "reporting starts", "cpm (cost per 1,000 impressions)"],
    "tiktok": ["2-second video views", "6-second video views", "clicks (destination)", "video_watched_2s", "by day"],
    "google": ["impr.", "cost / conv.", "avg. cpc", "trueview views", "view rate", "avg. impr. freq. / user"],
}
SUMMED = ("impressions", "spend", "link_clicks", "all_clicks", "conversions", "plays_3s", "thruplays", "plays_2s",
          "plays_6s", "video_views", "views")
RATES = ("hook_rate", "thumbstop", "hold_rate", "view_rate", "ctr", "cpc", "cpa")
DEFINED = {"meta": ("hook_rate", "thumbstop", "hold_rate", "ctr", "cpc", "cpa"),
           "tiktok": ("thumbstop", "hold_rate", "ctr", "cpc", "cpa"),
           "google": ("view_rate", "ctr", "cpc", "cpa")}
DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%b %d, %Y", "%d %b %Y", "%Y%m%d")


def _num(v: Any) -> Optional[float]:
    """A number, or None for empty, '--', ' -- ' and text (never 0 for a missing value)."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    s = str(v).strip()
    if s in ("", "-", "--", "—", "n/a", "N/A", "null", "None"):
        return None
    s = re.sub(r"[^\d.\-eE]", "", s.replace(",", ""))
    try:
        x = float(s)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


DATE_ORDERS = {"dmy": "%d/%m/%Y", "mdy": "%m/%d/%Y"}
_SLASHED = ("%d/%m/%Y", "%m/%d/%Y")


def _date_with(v: Any, fmt: str) -> Optional[str]:
    s = str(v or "").strip()
    for cand in (s, s[:10]):
        try:
            return datetime.strptime(cand, fmt).date().isoformat()
        except ValueError:
            continue
    if fmt == "%Y-%m-%d":
        m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
        return m.group(1) if m else None
    return None


def _date(v: Any, fmt: Optional[str] = None) -> Optional[str]:
    """One date as ISO. With fmt, only that format; without, the first format that reads it (one value alone)."""
    s = str(v or "").strip()
    if not s:
        return None
    for f in ((fmt,) if fmt else DATE_FORMATS):
        d = _date_with(s, f)
        if d:
            return d
    return None


def date_format(values: Sequence[Any], date_order: Optional[str] = None) -> Optional[str]:
    """The one format for a whole date column, so 11/28/2026 and 12/01/2026 are never read in two conventions.
    A format must read every non-empty value. When both day-first and month-first do (every day 12 or below), the
    column is ambiguous and date_order ('dmy' or 'mdy') must say which; ISO and named-month dates need nothing."""
    vals = [str(v).strip() for v in values if str(v or "").strip()]
    if not vals:
        return None
    if date_order:
        if date_order not in DATE_ORDERS:
            raise ValueError("date order must be dmy or mdy")
        fmt = DATE_ORDERS[date_order]
        if all(_date_with(v, fmt) for v in vals):
            return fmt
    fits = [f for f in DATE_FORMATS if all(_date_with(v, f) for v in vals)]
    if not fits:
        # no single format reads the column: take the one that reads most, the rest stay undated
        return max(DATE_FORMATS, key=lambda f: sum(1 for v in vals if _date_with(v, f)))
    if all(f in fits for f in _SLASHED) and not date_order:
        raise ValueError("the dates could be day-first or month-first (every day is 12 or below, e.g. "
                         f"{vals[0]}); pass the date order: --date-order dmy or --date-order mdy")
    return fits[0]


# --------------------------------------------------------------------------
# reading
# --------------------------------------------------------------------------

def _known_headers() -> set:
    out = set()
    for spec in COLUMNS.values():
        for names in spec.values():
            out.update(names)
    for names in SIGNATURE.values():
        out.update(names)
    return out


def read_export(path: str) -> List[Dict[str, Any]]:
    """Rows of a CSV / TSV / JSON export. Title lines above the header (Google Ads) are skipped: the header is the
    first line with two or more known column names."""
    with open(path, encoding="utf-8-sig") as f:
        text = f.read()
    if path.lower().endswith(".json") or text.lstrip().startswith(("[", "{")):
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("data") or data.get("rows") or data.get("ads") or data.get("list") or []
        return [r for r in data if isinstance(r, dict)]
    known = _known_headers()
    lines = text.splitlines()
    start = 0
    for i, line in enumerate(lines[:20]):
        cells = {c.strip().strip('"').lower() for c in re.split(r"[,;\t]", line)}
        if len(cells & known) >= 2:
            start = i
            break
    body = "\n".join(lines[start:])
    try:
        dialect = csv.Sniffer().sniff(body[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [r for r in csv.DictReader(io.StringIO(body), dialect=dialect)]


def detect_platform(header: Sequence[str]) -> Optional[str]:
    low = {h.strip().lower() for h in header if h}
    scores = {p: sum(1 for s in sig if any(h == s or h.startswith(s) for h in low)) for p, sig in SIGNATURE.items()}
    best = max(scores, key=lambda p: scores[p])
    return best if scores[best] else None


def _resolve(header: Sequence[str], platform: str) -> Dict[str, str]:
    """canonical field -> the export's own header."""
    low = {h.strip().lower(): h for h in header if h}
    out: Dict[str, str] = {}
    spec = {**COLUMNS["*"], **COLUMNS.get(platform, {})}
    for key, names in spec.items():
        for n in names:
            if n in low and low[n] not in out.values():
                out[key] = low[n]
                break
        if key not in out and key == "spend":                     # "Amount spent (EUR)" and the like
            hit = next((h for k, h in low.items() if k.startswith("amount spent") or k.startswith("cost (")), None)
            if hit:
                out[key] = hit
    return out


_TOTAL = re.compile(r"^totals?(\s*[:\-\u2013].*)?$", re.I)          # "Total", "Total: Account", "Total - Search"


def _is_total(name: str) -> bool:
    return bool(_TOTAL.match(name.strip()))


def canonical_rows(raw: List[Dict[str, Any]], platform: Optional[str] = None,
                   date_order: Optional[str] = None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    if not raw:
        return [], {"platform": platform, "columns": {}}
    header = list(raw[0].keys())
    platform = platform or detect_platform(header)
    if platform not in PLATFORMS:
        raise ValueError("could not tell whether this is a Meta, TikTok or Google Ads export; pass --platform")
    cols = _resolve(header, platform)
    if "creative" not in cols or "impressions" not in cols:
        raise ValueError(f"the {platform} export needs an ad name and an impressions column "
                         f"(found: {', '.join(header[:15])})")
    rows = []
    kept = [r for r in raw if (lambda nm: nm and not _is_total(nm) and nm not in ("--", " --"))(
        str(r.get(cols["creative"]) or "").strip())]
    fmt = date_format([r.get(cols["date"]) for r in kept], date_order) if "date" in cols else None
    for r in kept:
        name = str(r.get(cols["creative"]) or "").strip()
        row: Dict[str, Any] = {"creative": name, "platform": platform}
        if "date" in cols:
            row["date"] = _date(r.get(cols["date"]), fmt) if fmt else None
        for key, h in cols.items():
            if key in ("creative", "date", "currency"):
                continue
            row[key] = _num(r.get(h))
        if "currency" in cols:
            row["currency"] = str(r.get(cols["currency"]) or "").strip() or None
        rows.append(row)
    return rows, {"platform": platform, "columns": cols, "date_format": fmt}


# --------------------------------------------------------------------------
# metrics
# --------------------------------------------------------------------------

def _ratio(num: Optional[float], den: Optional[float], scale: float = 1.0, nd: int = 4) -> Optional[float]:
    if num is None or den is None or den <= 0:
        return None
    return round(scale * num / den, nd)


def _sum(rows: List[Dict[str, Any]], key: str, present: Dict[str, str]) -> Optional[float]:
    """Sum of a field over rows; None when the export has no such column or every value is missing."""
    if key not in present:
        return None
    vals = [r.get(key) for r in rows if r.get(key) is not None]
    return float(sum(vals)) if vals else None


def metrics(rows: List[Dict[str, Any]], cols: Dict[str, str], platform: str) -> Dict[str, Any]:
    s = {k: _sum(rows, k, cols) for k in SUMMED}
    clicks, ctr_basis = s["link_clicks"], "link clicks / impressions"
    if platform == "tiktok":
        ctr_basis = "destination clicks / impressions" if cols.get("link_clicks", "").lower() == "clicks (destination)" \
            else "clicks / impressions"
    elif platform == "google":
        ctr_basis = "clicks / impressions"
    if clicks is None and s["all_clicks"] is not None:
        clicks, ctr_basis = s["all_clicks"], "all clicks / impressions (no link clicks in the export)"
    out: Dict[str, Any] = {
        "impressions": s["impressions"], "clicks": clicks, "spend": s["spend"], "conversions": s["conversions"],
        "hook_rate": None, "thumbstop": None, "hold_rate": None, "view_rate": None,
        "ctr": _ratio(clicks, s["impressions"], 100, 3), "cpc": _ratio(s["spend"], clicks, 1, 3),
        "cpa": _ratio(s["spend"], s["conversions"], 1, 2),
        "bases": {"ctr": ctr_basis},
    }
    if platform == "meta":
        out["hook_rate"] = _ratio(s["plays_3s"], s["impressions"], 100, 2)
        out["thumbstop"] = out["hook_rate"]
        out["hold_rate"] = _ratio(s["thruplays"], s["plays_3s"], 100, 2)
        out["bases"].update({"hook_rate": "3-second video plays / impressions",
                             "thumbstop": "3-second video plays / impressions (Meta's thumbstop is the hook rate)",
                             "hold_rate": "ThruPlays / 3-second video plays"})
    elif platform == "tiktok":
        out["thumbstop"] = _ratio(s["plays_2s"], s["impressions"], 100, 2)
        out["hold_rate"] = _ratio(s["plays_6s"], s["plays_2s"], 100, 2)
        out["bases"].update({"hook_rate": "not in TikTok exports (no 3-second plays)",
                             "thumbstop": "2-second video views / impressions",
                             "hold_rate": "6-second video views / 2-second video views"})
    else:
        out["view_rate"] = _ratio(s["views"], s["impressions"], 100, 2)
        out["bases"].update({"hook_rate": "not in Google Ads exports", "thumbstop": "not in Google Ads exports",
                             "hold_rate": "not in Google Ads exports", "view_rate": "views / impressions"})
    if len(rows) == 1:
        r = rows[0]
        out["frequency"] = r.get("frequency") if r.get("frequency") is not None else _ratio(r.get("impressions"), r.get("reach"), 1, 3)
    else:
        out["frequency"] = None                                  # reach does not add up across days
    defined = DEFINED[platform]
    out["not_on_platform"] = [k for k in RATES if k not in defined]
    out["empty"] = [k for k in RATES if k in defined and out[k] is None]   # columns missing or denominator 0
    return out


# --------------------------------------------------------------------------
# fatigue
# --------------------------------------------------------------------------

def mann_kendall(xs: Sequence[float]) -> Dict[str, Any]:
    """Mann-Kendall trend test: S, tau, z and one-sided p-values for a rising and a falling trend."""
    n = len(xs)
    S = 0
    for i in range(n - 1):
        for j in range(i + 1, n):
            d = xs[j] - xs[i]
            S += (d > 0) - (d < 0)
    ties: Dict[float, int] = defaultdict(int)
    for x in xs:
        ties[x] += 1
    var = (n * (n - 1) * (2 * n + 5) - sum(t * (t - 1) * (2 * t + 5) for t in ties.values() if t > 1)) / 18
    z = 0.0 if var <= 0 else ((S - 1) / math.sqrt(var) if S > 0 else (S + 1) / math.sqrt(var) if S < 0 else 0.0)
    nd = NormalDist()
    pairs = n * (n - 1) / 2
    return {"n": n, "S": S, "tau": round(S / pairs, 3) if pairs else 0.0, "z": round(z, 3),
            "p_rising": round(1 - nd.cdf(z), 4), "p_falling": round(nd.cdf(z), 4)}


def fatigue(rows: List[Dict[str, Any]], cols: Dict[str, str]) -> Dict[str, Any]:
    if "date" not in cols:
        return {"status": "no dates", "reason": "the export has no date column, so there is no trend to test"}
    by: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        if r.get("date"):
            by[r["date"]].append(r)
    days = sorted(by)
    series = []
    for d in days:
        rs = by[d]
        imp = sum(r.get("impressions") or 0 for r in rs)
        clk_vals = [r.get("link_clicks") if r.get("link_clicks") is not None else r.get("all_clicks") for r in rs]
        clk = sum(v for v in clk_vals if v is not None) if any(v is not None for v in clk_vals) else None
        freq = None
        # several rows on one day (placements, countries) can share people, so their reach does not add up to
        # unique reach: frequency is read only from a day with a single row
        if len(rs) == 1 and rs[0].get("frequency") is not None:
            freq = rs[0]["frequency"]
        elif len(rs) == 1 and rs[0].get("reach"):
            freq = imp / rs[0]["reach"]
        series.append({"date": d, "impressions": imp, "ctr": (100 * clk / imp) if (clk is not None and imp) else None,
                       "frequency": round(freq, 3) if freq is not None else None})
    ctr = [p for p in series if p["ctr"] is not None]
    if len(ctr) < MIN_DATED:
        return {"status": "too few days", "days": len(ctr),
                "reason": f"needs {MIN_DATED}+ dated rows with impressions and clicks ({len(ctr)} found)"}
    ct = mann_kendall([p["ctr"] for p in ctr])
    third = max(1, len(ctr) // 3)
    first, last = ctr[:third], ctr[-third:]

    def pooled(ps):
        imp = sum(p["impressions"] for p in ps)
        return sum(p["ctr"] * p["impressions"] for p in ps) / imp if imp else None
    c0, c1 = pooled(first), pooled(last)
    out: Dict[str, Any] = {"days": len(ctr), "from": ctr[0]["date"], "to": ctr[-1]["date"], "ctr_trend": ct,
                           "ctr_first_third": round(c0, 3) if c0 is not None else None,
                           "ctr_last_third": round(c1, 3) if c1 is not None else None,
                           "ctr_change_pct": round(100 * (c1 / c0 - 1), 1) if c0 and c1 is not None else None,
                           "series": [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in p.items()} for p in series]}
    fr = [p for p in ctr if p["frequency"] is not None]
    falling = ct["p_falling"] < ALPHA
    if len(fr) >= MIN_DATED:
        ft = mann_kendall([p["frequency"] for p in fr])
        out["frequency_trend"] = ft
        out["frequency_first"], out["frequency_last"] = fr[0]["frequency"], fr[-1]["frequency"]
        rising = ft["p_rising"] < ALPHA
        out["status"] = "fatigue" if falling and rising else "CTR falling" if falling else "ok"
    else:
        out["status"] = "CTR falling" if falling else "ok"
        out["note"] = "no frequency or reach per day, so only the CTR trend was tested"
    out["fatigued"] = out["status"] == "fatigue"
    return out


# --------------------------------------------------------------------------
# the report
# --------------------------------------------------------------------------

def analyze(paths: Sequence[str], platform: Optional[str] = None, date_order: Optional[str] = None) -> Dict[str, Any]:
    creatives: List[Dict[str, Any]] = []
    sources = []
    notes: List[str] = []
    for path in paths:
        raw = read_export(path)
        rows, info = canonical_rows(raw, platform, date_order)
        if not rows:
            notes.append(f"{os.path.basename(path)}: no ad rows")
            continue
        cols = info["columns"]
        sources.append({"file": os.path.abspath(path), "platform": info["platform"], "rows": len(rows),
                        "columns": cols})
        missing = [k for k in ("spend", "link_clicks", "conversions", "date") if k not in cols]
        if "frequency" not in cols and "reach" not in cols:
            missing.append("frequency or reach")
        if info["platform"] == "meta":
            missing += [k for k in ("plays_3s", "thruplays") if k not in cols]
        if info["platform"] == "tiktok":
            missing += [k for k in ("plays_2s", "plays_6s") if k not in cols]
        if missing:
            notes.append(f"{os.path.basename(path)} ({info['platform']}): no {', '.join(missing)} column; the metrics "
                         "that need it are left empty")
        by: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for r in rows:
            by[r["creative"]].append(r)
        for name, rs in by.items():
            m = metrics(rs, cols, info["platform"])
            m["fatigue"] = fatigue(rs, cols)
            creatives.append({"creative": name, "platform": info["platform"], "rows": len(rs),
                              "currency": next((r.get("currency") for r in rs if r.get("currency")), None), **m})
    if not creatives:
        raise ValueError("no ad rows with an ad name and impressions in " + ", ".join(paths))
    creatives.sort(key=lambda c: (c["platform"], -(c["impressions"] or 0)))
    out = {"version": VERSION, "kind": "creative_metrics", "evidence": "real", "sources": sources,
           "creatives": creatives, "notes": notes,
           "fatigued": [c["creative"] for c in creatives if (c.get("fatigue") or {}).get("fatigued")],
           "definitions": {"hook_rate": "3-second video plays / impressions (Meta)",
                           "thumbstop": "the platform's own early-view column / impressions (Meta 3-second plays, TikTok 2-second views)",
                           "hold_rate": "Meta ThruPlays / 3-second plays; TikTok 6-second views / 2-second views",
                           "view_rate": "Google Ads views / impressions",
                           "fatigue": f"Mann-Kendall, one-sided alpha {ALPHA}: CTR falling while frequency rises, {MIN_DATED}+ dated rows",
                           "empty": "a metric whose columns are missing, or whose denominator is 0, is null, never 0"}}
    out["reading"] = _reading(out)
    return out


def _reading(out: Dict[str, Any]) -> str:
    cs = out["creatives"]
    s = f"Real results for {len(cs)} creatives from {len(out['sources'])} export(s)."
    for plat in PLATFORMS:                                       # early-view columns differ, so best per platform
        hooks = [c for c in cs if c["platform"] == plat and c.get("thumbstop") is not None]
        if hooks:
            best = max(hooks, key=lambda c: c["thumbstop"])
            s += f" Highest thumbstop on {plat}: {best['creative']} ({best['thumbstop']:.1f}%)."
    ctrs = [c for c in cs if c.get("ctr") is not None and (c.get("impressions") or 0) >= 1000]
    if ctrs:
        top = max(ctrs, key=lambda c: c["ctr"])
        s += f" Highest CTR with 1,000+ impressions: {top['creative']} ({top['ctr']:.2f}%)."
    if out["fatigued"]:
        s += f" Fatigue (CTR falling as frequency rises): {', '.join(out['fatigued'][:5])}."
    else:
        s += " No creative shows fatigue."
    return s


def _f(v: Any, suffix: str = "", nd: int = 2) -> str:
    if v is None:
        return "–"
    if isinstance(v, float):
        return f"{v:,.{nd}f}{suffix}"
    return f"{v}{suffix}"


def markdown(out: Dict[str, Any]) -> str:
    L = ["# Creative metrics (real)", "", out["reading"], "",
         "| Creative | Platform | Impressions | Hook rate | Thumbstop | Hold rate | View rate | CTR | CPC | CPA | Fatigue |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for c in out["creatives"]:
        fat = c.get("fatigue") or {}
        status = fat.get("status", "–")
        if fat.get("ctr_change_pct") is not None and status in ("fatigue", "CTR falling"):
            status += f" (CTR {fat['ctr_change_pct']:+.0f}%)"
        L.append(f"| {c['creative']} | {c['platform']} | {_f(c['impressions'], nd=0)} | {_f(c['hook_rate'], '%')} | "
                 f"{_f(c['thumbstop'], '%')} | {_f(c['hold_rate'], '%')} | {_f(c['view_rate'], '%')} | {_f(c['ctr'], '%')} | "
                 f"{_f(c['cpc'])} | {_f(c['cpa'])} | {status} |")
    L += ["", "## Definitions", ""] + [f"- {k}: {v}" for k, v in out["definitions"].items()]
    if out.get("notes"):
        L += ["", "## Notes", ""] + [f"- {n}" for n in out["notes"]]
    return "\n".join(L) + "\n"


def write(out: Dict[str, Any], path: str) -> Dict[str, str]:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    md = os.path.splitext(path)[0] + ".md"
    with open(md, "w", encoding="utf-8") as f:
        f.write(markdown(out))
    return {"json": os.path.abspath(path), "markdown": os.path.abspath(md)}
