"""Small HTTP/JSON server that runs an open saliency model and returns a predicted attention map for an image.

Models (the owner installs one; nothing here installs anything):

* UNISAL (Droste, Jiao & Noble, ECCV 2020), Apache-2.0: https://github.com/rdroste/unisal
* TranSalNet (Lou et al., Neurocomputing 2022), MIT: https://github.com/LJOVO/TranSalNet

Both predict where an average viewer's eyes land in the first seconds of looking at an image (trained on
eye-tracking and mouse-tracking data such as SALICON and MIT1003). They do not predict liking, memory or buying.

Why a separate server: the models need torch, torchvision and pillow, which do not belong in ``backend/.venv``.
Run this file with a Python that has them and a checkout of the model's repository with its released weights.
MarketMirror talks to it over HTTP (``app/services/saliency.py``, ``MM_SALIENCY_URL``).

API (JSON):

* ``GET  /health`` -> ``{"ok": true, "model", "license", "source", "loaded", "auth"}`` (no token needed)
* ``POST /saliency`` with ``Authorization: Bearer <MM_SALIENCY_TOKEN>`` when a token is set, body
  ``{"image_b64": "...", "mime": "image/png"}`` -> ``{"ok": true, "model", "license", "map": [[...]]}``: the
  predicted map, block-averaged to at most ``MM_SALIENCY_GRID`` columns (default 64) and summing to 1.

Environment: ``MM_SALIENCY_HOST`` (127.0.0.1), ``MM_SALIENCY_PORT`` (7861), ``MM_SALIENCY_TOKEN`` (required for a
non-loopback host), ``MM_SALIENCY_MODEL`` (unisal | transalnet), ``MM_SALIENCY_REPO`` (path to the model's
repository checkout), ``MM_SALIENCY_WEIGHTS`` (weights file; default: the repository's released weights path),
``MM_SALIENCY_DEVICE`` (cuda when available, else cpu), ``MM_SALIENCY_MAX_MB`` (8), ``MM_SALIENCY_GRID`` (64).

Only the stdlib is imported at module level; torch, torchvision, numpy and pillow load when the first image
arrives, so tests can drive this file with a fake predictor (``make_server(..., predictor=fake)``).
"""

from __future__ import annotations

import base64
import binascii
import hmac
import io
import json
import os
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional

MODELS = {"unisal": {"license": "Apache-2.0", "source": "https://github.com/rdroste/unisal"},
          "transalnet": {"license": "MIT", "source": "https://github.com/LJOVO/TranSalNet"}}
Predictor = Callable[[bytes], Any]          # image bytes -> 2D map (list of rows or a numpy array)


def env_int(key: str, default: int) -> int:
    try:
        return int(os.environ.get(key) or default)
    except ValueError:
        return default


# ---------------------------------------------------------------------------
# map shaping (pure Python, so it is testable without numpy)
# ---------------------------------------------------------------------------

def to_rows(m: Any) -> List[List[float]]:
    if hasattr(m, "tolist"):
        m = m.tolist()
    while isinstance(m, list) and len(m) == 1 and isinstance(m[0], list) and m[0] and isinstance(m[0][0], list):
        m = m[0]                                                  # drop leading batch / channel axes of size 1
    if not isinstance(m, list) or not m or not all(isinstance(r, list) and r for r in m):
        raise ValueError("the model returned no 2D map")
    return [[float(v) for v in r] for r in m]


def shrink(m: List[List[float]], max_cols: int = 64) -> List[List[float]]:
    """Block-average a map to at most max_cols columns (rows in proportion) and normalise it to sum to 1."""
    h, w = len(m), len(m[0])
    cols = min(w, max(4, max_cols))
    rows = max(1, min(h, round(h * cols / w)))
    out = []
    for i in range(rows):
        r0, r1 = i * h // rows, max(i * h // rows + 1, (i + 1) * h // rows)
        row = []
        for j in range(cols):
            c0, c1 = j * w // cols, max(j * w // cols + 1, (j + 1) * w // cols)
            vals = [max(0.0, m[y][x]) for y in range(r0, r1) for x in range(c0, c1)]
            row.append(sum(vals) / len(vals))
        out.append(row)
    total = sum(sum(r) for r in out) or 1.0
    return [[round(v / total, 6) for v in r] for r in out]


# ---------------------------------------------------------------------------
# model loaders (need torch, torchvision, pillow and the model's repository; not exercised by the tests)
# ---------------------------------------------------------------------------

def _repo() -> str:
    repo = os.environ.get("MM_SALIENCY_REPO") or ""
    if not repo or not os.path.isdir(repo):
        raise RuntimeError("set MM_SALIENCY_REPO to a checkout of the model's repository (see README.md)")
    if repo not in sys.path:
        sys.path.insert(0, repo)
    return repo


def load_unisal() -> Predictor:
    """UNISAL in image (static) mode with the SALICON source, following the repository's own predict code."""
    import torch
    from PIL import Image
    from torchvision import transforms
    repo = _repo()
    from unisal.model import UNISAL  # type: ignore
    weights = os.environ.get("MM_SALIENCY_WEIGHTS") or os.path.join(repo, "training_runs", "pretrained_unisal", "weights_best.pth")
    device = os.environ.get("MM_SALIENCY_DEVICE") or ("cuda" if torch.cuda.is_available() else "cpu")
    model = UNISAL(bypass_rnn=False)
    model.load_state_dict(torch.load(weights, map_location=device))
    model.to(device).eval()
    prep = transforms.Compose([transforms.Resize((288, 384)), transforms.ToTensor(),
                               transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])])

    def predict(data: bytes):
        img = Image.open(io.BytesIO(data)).convert("RGB")
        x = prep(img).unsqueeze(0).unsqueeze(0).to(device)          # (batch, time, C, H, W)
        with torch.no_grad():
            out = model(x, source="SALICON", static=True)            # log density
        return torch.exp(out).squeeze().cpu().numpy()
    return predict


def load_transalnet() -> Predictor:
    """TranSalNet (ResNet-50 variant), following the repository's test notebook."""
    import torch
    from PIL import Image
    from torchvision import transforms
    repo = _repo()
    from TranSalNet_Res import TranSalNet  # type: ignore
    weights = os.environ.get("MM_SALIENCY_WEIGHTS") or os.path.join(repo, "pretrained_models", "TranSalNet_Res.pth")
    device = os.environ.get("MM_SALIENCY_DEVICE") or ("cuda" if torch.cuda.is_available() else "cpu")
    model = TranSalNet()
    model.load_state_dict(torch.load(weights, map_location=device))
    model.to(device).eval()
    prep = transforms.Compose([transforms.Resize((288, 384)), transforms.ToTensor()])

    def predict(data: bytes):
        img = Image.open(io.BytesIO(data)).convert("RGB")
        x = prep(img).unsqueeze(0).to(device)
        with torch.no_grad():
            out = model(x)
        return out.squeeze().cpu().numpy()
    return predict


LOADERS = {"unisal": load_unisal, "transalnet": load_transalnet}


# ---------------------------------------------------------------------------
# server
# ---------------------------------------------------------------------------

class State:
    def __init__(self, model: str, predictor: Optional[Predictor], token: str, max_mb: float, grid: int):
        self.model, self.predictor, self.token = model, predictor, token
        self.max_bytes, self.grid = int(max_mb * 1_000_000), grid
        self.lock = threading.Lock()

    def get_predictor(self) -> Predictor:
        with self.lock:
            if self.predictor is None:
                self.predictor = LOADERS[self.model]()
            return self.predictor


def handler_for(state: State):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MarketMirrorSaliency/1"

        def log_message(self, fmt, *args):  # noqa: D401 - quiet by default
            if os.environ.get("MM_SALIENCY_VERBOSE"):
                super().log_message(fmt, *args)

        def _send(self, code: int, body: Dict[str, Any]) -> None:
            data = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorised(self) -> bool:
            if not state.token:
                return True
            got = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
            return hmac.compare_digest(got.encode(), state.token.encode())

        def do_GET(self):  # noqa: N802
            if self.path.rstrip("/") == "/health":
                return self._send(200, {"ok": True, "model": state.model, **MODELS[state.model],
                                        "loaded": state.predictor is not None, "auth": bool(state.token)})
            return self._send(404, {"ok": False, "error": "not found"})

        def _cross_site(self) -> bool:
            """A browser page on another site: an Origin other than this server's own, or Sec-Fetch-Site cross-site.
            MarketMirror's client sends neither. Same check as the TRIBE sidecar."""
            origin = (self.headers.get("Origin") or "").strip().rstrip("/").lower()
            host = (self.headers.get("Host") or "").strip().lower()
            if origin and origin not in (f"http://{host}", f"https://{host}"):
                return True
            return (self.headers.get("Sec-Fetch-Site") or "").strip().lower() == "cross-site"

        def do_POST(self):  # noqa: N802
            if self.path.rstrip("/") != "/saliency":
                return self._send(404, {"ok": False, "error": "not found"})
            if self._cross_site():
                return self._send(403, {"ok": False, "error": "cross-site request refused"})
            content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if content_type != "application/json":
                return self._send(415, {"ok": False, "error": "send the body as JSON (Content-Type: application/json)"})
            if not self._authorised():
                return self._send(401, {"ok": False, "error": "token required"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > state.max_bytes * 1.4 + 1000:
                return self._send(413, {"ok": False, "error": "image missing or too large"})
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8"))
                data = base64.b64decode(str(body.get("image_b64") or ""), validate=True)
            except (ValueError, binascii.Error, AttributeError):
                return self._send(400, {"ok": False, "error": "send {image_b64} with a base64 image"})
            if not data or len(data) > state.max_bytes:
                return self._send(413, {"ok": False, "error": "image missing or too large"})
            try:
                m = shrink(to_rows(state.get_predictor()(data)), state.grid)
            except Exception as e:  # noqa: BLE001 - reported to the client, logged here
                traceback.print_exc()
                return self._send(500, {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})
            return self._send(200, {"ok": True, "model": state.model, **MODELS[state.model], "map": m})
    return Handler


def make_server(host: str, port: int, predictor: Optional[Predictor] = None, model: str = "unisal", token: str = "",
                max_mb: float = 8.0, grid: int = 64) -> ThreadingHTTPServer:
    if model not in MODELS:
        raise ValueError(f"MM_SALIENCY_MODEL must be one of {', '.join(MODELS)}")
    if host not in ("127.0.0.1", "localhost", "::1") and not token:
        raise ValueError("set MM_SALIENCY_TOKEN before listening on a non-loopback address")
    return ThreadingHTTPServer((host, port), handler_for(State(model, predictor, token, max_mb, grid)))


def main() -> None:
    host = os.environ.get("MM_SALIENCY_HOST") or "127.0.0.1"
    port = env_int("MM_SALIENCY_PORT", 7861)
    model = (os.environ.get("MM_SALIENCY_MODEL") or "unisal").lower()
    srv = make_server(host, port, None, model, os.environ.get("MM_SALIENCY_TOKEN") or "",
                      float(os.environ.get("MM_SALIENCY_MAX_MB") or 8), env_int("MM_SALIENCY_GRID", 64))
    print(f"saliency sidecar ({model}, {MODELS[model]['license']}) on http://{host}:{port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
