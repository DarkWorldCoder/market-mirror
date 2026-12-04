"""Predicted attention heatmaps for ad images, from an open saliency model in the owner's own sidecar.

Opt-in and off by default: nothing happens unless ``MM_SALIENCY_URL`` points at a running
``backend/saliency_sidecar/saliency_server.py`` (UNISAL, Apache-2.0, or TranSalNet, MIT, installed by the owner).
``MM_SALIENCY_TOKEN`` is the sidecar's bearer token (optional for a sidecar on this computer).

What it is: a saliency model predicts where an average viewer's eyes are likely to land in the first seconds of
looking at an image, trained on eye-tracking and mouse-tracking datasets (SALICON, MIT1003, DHF1K). It does not
measure attention over time, liking, memory or buying. Pre-testing tools sell the same kind of heatmap; this one
names its model and license in the output.

What this module adds to `creative-check` (and the standalone `attention-map` command):
- the heatmap as a PNG (drawn here from the sidecar's grid, stdlib only), plus the sidecar's own overlay if sent;
- the share of predicted attention inside the logo, product and call-to-action boxes. Boxes come from the user
  (`aoi: {logo: [x, y, w, h], ...}` on the creative, fractions of the width and height, or pixels) or from the
  vision step's `boxes`; each share comes with the box's share of the image area and their ratio (lift: above 1
  means the box draws more than its size);
- the share in each cell of a 3x3 grid and where the peak sits.

Every failure (no URL, sidecar down, no image, bad reply) is recorded as skipped with a reason; nothing here ever
stops a creative check. Stdlib only, so the CLI can load this file by path.
"""

from __future__ import annotations

import base64
import json
import os
import re
import struct
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

FILE = "attention_map.json"
LABEL = ("Predicted gaze from an open saliency model: where eyes are likely to land in the first seconds of looking "
         "at the image. It does not measure attention over time, liking, memory or buying.")
MODELS = {"unisal": {"name": "UNISAL", "license": "Apache-2.0", "source": "https://github.com/rdroste/unisal"},
          "transalnet": {"name": "TranSalNet", "license": "MIT", "source": "https://github.com/LJOVO/TranSalNet"}}
AOI_NAMES = ("logo", "product", "cta")
GRID = (("top-left", "top-center", "top-right"),
        ("middle-left", "center", "middle-right"),
        ("bottom-left", "bottom-center", "bottom-right"))
MAX_SIDE = 256
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


class SidecarError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------

def _dotenv(path: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                out[k.strip()] = v.split(" #", 1)[0].strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def settings(env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """URL, token and limits from the environment, then the repo's .env or MIROFISH_ENV_FILE."""
    if env is None:
        file_env = _dotenv(os.environ.get("MIROFISH_ENV_FILE") or os.path.join(REPO_ROOT, ".env"))
        env = {**file_env, **{k: v for k, v in os.environ.items() if k.startswith("MM_SALIENCY")}}

    def num(key: str, default: float) -> float:
        try:
            return float(env.get(key) or default)
        except ValueError:
            return default

    return {"url": str(env.get("MM_SALIENCY_URL") or "").strip().rstrip("/"),
            "token": str(env.get("MM_SALIENCY_TOKEN") or "").strip(),
            "timeout": num("MM_SALIENCY_TIMEOUT", 120.0), "max_mb": num("MM_SALIENCY_MAX_MB", 8.0)}


def enabled(cfg: Optional[Dict[str, Any]] = None) -> bool:
    cfg = cfg if cfg is not None else settings()
    return bool(cfg.get("url"))


def is_local(url: str) -> bool:
    """True for a sidecar on this computer (loopback or *.localhost): images then never leave the machine."""
    host = (urllib.parse.urlparse(url or "").hostname or "").lower()
    return host in ("localhost", "::1") or host.endswith(".localhost") or host.startswith("127.")


# ---------------------------------------------------------------------------
# sidecar calls
# ---------------------------------------------------------------------------

def _call(cfg: Dict[str, Any], method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if cfg.get("token"):
        headers["Authorization"] = "Bearer " + cfg["token"]
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(cfg["url"] + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=cfg.get("timeout") or 120) as resp:
            payload = json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error") or ""
        except Exception:  # noqa: BLE001 - a proxy page instead of JSON
            msg = ""
        if e.code == 401:
            msg = "the sidecar refused the token (check MM_SALIENCY_TOKEN)"
        raise SidecarError(f"saliency sidecar answered {e.code}" + (f": {msg}" if msg else ""))
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise SidecarError(f"saliency sidecar not reachable at {cfg['url']} ({type(reason).__name__}: {str(reason)[:120]})")
    except json.JSONDecodeError:
        raise SidecarError("saliency sidecar answered with something that is not JSON")
    if not isinstance(payload, dict):
        raise SidecarError("saliency sidecar answered with something that is not a JSON object")
    return payload


def health(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = cfg if cfg is not None else settings()
    if not enabled(cfg):
        return {"ok": False, "enabled": False, "reason": "MM_SALIENCY_URL is not set"}
    try:
        return {"enabled": True, **_call(cfg, "GET", "/health")}
    except SidecarError as e:
        return {"ok": False, "enabled": True, "reason": str(e)}


def image_bytes(image: Any) -> Tuple[bytes, str]:
    """(bytes, mime) of a data URI or raw bytes."""
    if isinstance(image, (bytes, bytearray)):
        return bytes(image), "image/png"
    m = re.match(r"^data:(image/[\w.+-]+);base64,(.+)$", str(image or ""), re.S)
    if not m:
        raise ValueError("the saliency check needs the image itself (a local file or data URI), not a link")
    return base64.b64decode(m.group(2)), m.group(1)


def validate_map(m: Any) -> List[List[float]]:
    """A rectangular grid of non-negative numbers, normalised to sum to 1."""
    if not isinstance(m, list) or not m or not all(isinstance(r, list) and r for r in m):
        raise SidecarError("saliency sidecar sent no map")
    w = len(m[0])
    if any(len(r) != w for r in m) or len(m) > MAX_SIDE * 4 or w > MAX_SIDE * 4:
        raise SidecarError("saliency map is not a rectangular grid of a sensible size")
    try:
        grid = [[max(0.0, float(v)) for v in r] for r in m]
    except (TypeError, ValueError):
        raise SidecarError("saliency map holds something that is not a number")
    total = sum(sum(r) for r in grid)
    if total <= 0:
        raise SidecarError("saliency map is empty")
    return [[v / total for v in r] for r in grid]


def predict(cfg: Dict[str, Any], image: Any) -> Dict[str, Any]:
    data, mime = image_bytes(image)
    if len(data) > cfg.get("max_mb", 8.0) * 1_000_000:
        raise SidecarError(f"image larger than {cfg.get('max_mb', 8.0):g} MB")
    out = _call(cfg, "POST", "/saliency", {"image_b64": base64.b64encode(data).decode(), "mime": mime})
    if not out.get("ok", True):
        raise SidecarError(str(out.get("error") or "saliency sidecar failed"))
    key = str(out.get("model") or "").lower()
    info = MODELS.get(key, {})
    return {"map": validate_map(out.get("map")), "model": info.get("name") or str(out.get("model") or "unknown"),
            "license": info.get("license") or str(out.get("license") or "unknown"),
            "source": info.get("source") or str(out.get("source") or ""),
            "overlay_png_b64": out.get("overlay_png_b64") if isinstance(out.get("overlay_png_b64"), str) else None}


# ---------------------------------------------------------------------------
# areas of interest
# ---------------------------------------------------------------------------

def parse_box(v: Any, dims: Optional[Tuple[int, int]] = None) -> Optional[List[float]]:
    """[x, y, w, h] as fractions of the image (0-1). Takes a list or {x, y, w, h}; pixel values are divided by the
    image size when it is known. None for anything unusable."""
    if isinstance(v, dict):
        v = [v.get("x"), v.get("y"), v.get("w", v.get("width")), v.get("h", v.get("height"))]
    if not isinstance(v, (list, tuple)) or len(v) != 4:
        return None
    try:
        x, y, w, h = (float(a) for a in v)
    except (TypeError, ValueError):
        return None
    if max(x, y, w, h) > 1.0:
        if not dims or not dims[0] or not dims[1]:
            return None
        x, w = x / dims[0], w / dims[0]
        y, h = y / dims[1], h / dims[1]
    x, y = max(0.0, x), max(0.0, y)
    w, h = min(w, 1.0 - x), min(h, 1.0 - y)
    if w <= 0 or h <= 0:
        return None
    return [round(x, 4), round(y, 4), round(w, 4), round(h, 4)]


def boxes_for(creative: Dict[str, Any], visual: Optional[Dict[str, Any]] = None,
              dims: Optional[Tuple[int, int]] = None) -> Dict[str, Dict[str, Any]]:
    """{name: {box, from}}: the user's `aoi` first, then the vision step's `boxes`."""
    out: Dict[str, Dict[str, Any]] = {}
    supplied = creative.get("aoi") if isinstance(creative.get("aoi"), dict) else {}
    seen = (visual or {}).get("boxes") if isinstance((visual or {}).get("boxes"), dict) else {}
    for name in list(dict.fromkeys([*AOI_NAMES, *supplied.keys()])):
        box = parse_box(supplied.get(name), dims) if name in supplied else None
        if box:
            out[name] = {"box": box, "from": "supplied"}
            continue
        box = parse_box(seen.get(name)) if name in seen else None
        if box:
            out[name] = {"box": box, "from": "vision model"}
    return out


def _coverage(box: Sequence[float], rows: int, cols: int) -> List[List[float]]:
    """Share of each grid cell's area that the box covers."""
    x0, y0 = box[0], box[1]
    x1, y1 = x0 + box[2], y0 + box[3]
    cov = []
    for i in range(rows):
        cy0, cy1 = i / rows, (i + 1) / rows
        oy = max(0.0, min(y1, cy1) - max(y0, cy0)) * rows
        cov.append([oy * max(0.0, min(x1, (j + 1) / cols) - max(x0, j / cols)) * cols for j in range(cols)])
    return cov


def aoi_shares(smap: List[List[float]], boxes: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Share of the predicted attention inside each box (cells split by area), the box's area and their ratio."""
    rows, cols = len(smap), len(smap[0])
    out: Dict[str, Any] = {}
    union = [[0.0] * cols for _ in range(rows)]
    for name, b in boxes.items():
        cov = _coverage(b["box"], rows, cols)
        share = sum(smap[i][j] * cov[i][j] for i in range(rows) for j in range(cols))
        area = b["box"][2] * b["box"][3]
        for i in range(rows):
            for j in range(cols):
                union[i][j] = max(union[i][j], cov[i][j])
        out[name] = {"box": b["box"], "from": b["from"], "share": round(share, 4), "area": round(area, 4),
                     "lift": round(share / area, 2) if area else None}
    if boxes:
        inside = sum(smap[i][j] * union[i][j] for i in range(rows) for j in range(cols))
        out["_all_boxes"] = {"share": round(inside, 4), "outside": round(1 - inside, 4)}
    return out


def grid_shares(smap: List[List[float]]) -> Dict[str, Any]:
    """Attention share in each cell of a 3x3 grid, and the cell with the peak."""
    rows, cols = len(smap), len(smap[0])
    shares = []
    for gi in range(3):
        row = []
        for gj in range(3):
            cov = _coverage([gj / 3, gi / 3, 1 / 3, 1 / 3], rows, cols)
            row.append(round(sum(smap[i][j] * cov[i][j] for i in range(rows) for j in range(cols)), 4))
        shares.append(row)
    pi, pj = max(((i, j) for i in range(rows) for j in range(cols)), key=lambda ij: smap[ij[0]][ij[1]])
    peak = GRID[min(2, int(3 * (pi + 0.5) / rows))][min(2, int(3 * (pj + 0.5) / cols))]
    return {"rows": [list(r) for r in GRID], "shares": shares, "peak": peak,
            "peak_at": [round((pj + 0.5) / cols, 3), round((pi + 0.5) / rows, 3)]}


# ---------------------------------------------------------------------------
# heatmap PNG (stdlib)
# ---------------------------------------------------------------------------

def _hot(t: float) -> Tuple[int, int, int]:
    """Black -> red -> yellow -> white."""
    t = max(0.0, min(1.0, t))
    return (int(255 * min(1.0, 3 * t)), int(255 * min(1.0, max(0.0, 3 * t - 1))), int(255 * min(1.0, max(0.0, 3 * t - 2))))


def heatmap_png(smap: List[List[float]], width: int = 320) -> bytes:
    """The map as a PNG, scaled up (nearest neighbour) to about `width` pixels, brightest = most attention."""
    rows, cols = len(smap), len(smap[0])
    top = max(max(r) for r in smap) or 1.0
    scale = max(1, width // cols)
    w, h = cols * scale, rows * scale
    raw = bytearray()
    for i in range(rows):
        line = bytearray(b"\x00")
        for j in range(cols):
            line += bytes(_hot(smap[i][j] / top)) * scale
        raw += bytes(line) * scale

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


# ---------------------------------------------------------------------------
# one creative, many creatives
# ---------------------------------------------------------------------------

def _slug(s: Any) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(s or "ad"))[:60] or "ad"


def for_creative(creative: Dict[str, Any], cfg: Dict[str, Any], out_dir: str,
                 visual: Optional[Dict[str, Any]] = None, dims: Optional[Tuple[int, int]] = None) -> Dict[str, Any]:
    """Saliency for one creative's image: heatmap file, AOI shares, 3x3 grid. Raises SidecarError / ValueError."""
    pred = predict(cfg, creative.get("image"))
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.join(out_dir, _slug(creative.get("id")))
    with open(stem + "_heatmap.png", "wb") as f:
        f.write(heatmap_png(pred["map"]))
    res: Dict[str, Any] = {"model": pred["model"], "license": pred["license"], "source": pred["source"],
                           "heatmap": os.path.abspath(stem + "_heatmap.png"),
                           "map_size": [len(pred["map"][0]), len(pred["map"])], "grid": grid_shares(pred["map"]),
                           "label": LABEL}
    if pred.get("overlay_png_b64"):
        try:
            data = base64.b64decode(pred["overlay_png_b64"])
            if data[:8] == b"\x89PNG\r\n\x1a\n":
                with open(stem + "_overlay.png", "wb") as f:
                    f.write(data)
                res["overlay"] = os.path.abspath(stem + "_overlay.png")
        except (ValueError, TypeError):
            pass
    boxes = boxes_for(creative, visual, dims)
    res["aoi"] = aoi_shares(pred["map"], boxes) if boxes else {}
    missing = [n for n in AOI_NAMES if n not in boxes]
    if missing:
        res["aoi_missing"] = missing
        res["aoi_note"] = ("No box for " + ", ".join(missing) + ": add aoi {name: [x, y, w, h]} (fractions of the "
                           "image) to the creative, or let the vision step find them.")
    return res


def run(creatives: List[Dict[str, Any]], out_dir: str, cfg: Optional[Dict[str, Any]] = None,
        log: Optional[Callable[[str], None]] = None, dims_of: Optional[Callable[[Any], Any]] = None) -> Dict[str, Any]:
    """Saliency for every creative with an image. creatives may carry `visual` (from the vision step) and `aoi`."""
    cfg = cfg if cfg is not None else settings()
    if not enabled(cfg):
        raise SidecarError("attention maps are off: set MM_SALIENCY_URL (see backend/saliency_sidecar/README.md)")
    rows, model, lic = [], None, None
    for cr in creatives:
        cid = cr.get("id")
        if not str(cr.get("image") or "").startswith("data:image/"):
            rows.append({"id": cid, "skipped": "no local image (video frames and links are not checked)"})
            continue
        try:
            dims = dims_of(cr["image"]) if dims_of else None
            sal = for_creative(cr, cfg, out_dir, cr.get("visual"), dims)
        except (SidecarError, ValueError) as e:
            rows.append({"id": cid, "skipped": str(e)[:200]})
            if log:
                log(f"attention map: {cid} skipped ({str(e)[:120]})")
            continue
        model, lic = sal["model"], sal["license"]
        rows.append({"id": cid, "saliency": sal})
    return {"label": LABEL, "model": model, "license": lic, "local": is_local(cfg["url"]), "creatives": rows,
            "checked": sum(1 for r in rows if r.get("saliency")), "skipped": sum(1 for r in rows if r.get("skipped"))}
