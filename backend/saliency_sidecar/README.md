# Saliency sidecar (optional attention heatmaps)

This optional add-on predicts where eyes are likely to land on an ad image. `creative-check` then adds a heatmap
and the share of predicted attention on the logo, the product and the call to action. It is off unless
`MM_SALIENCY_URL` is set, and MarketMirror never installs it for you.

The models predict gaze in the first seconds of looking. They do not predict attention over time, liking, memory
or buying, and every output says so.

| Model | License | Code and weights |
|---|---|---|
| UNISAL (Droste, Jiao and Noble, ECCV 2020) | Apache-2.0 | https://github.com/rdroste/unisal |
| TranSalNet (Lou et al., Neurocomputing 2022) | MIT | https://github.com/LJOVO/TranSalNet |

Check the license of the weights you download as well as the code.

## Run it

The models need `torch`, `torchvision` and `pillow`. Keep them out of `backend/.venv`: use a separate Python
environment (or a GPU machine) of your own.

1. Clone one model's repository and get its released weights as its README describes.
   UNISAL ships them in `training_runs/pretrained_unisal/weights_best.pth`. TranSalNet expects them in
   `pretrained_models/TranSalNet_Res.pth`.
2. Start the sidecar with that environment's Python:

   ```bash
   MM_SALIENCY_MODEL=unisal MM_SALIENCY_REPO=/path/to/unisal python backend/saliency_sidecar/saliency_server.py
   # or: MM_SALIENCY_MODEL=transalnet MM_SALIENCY_REPO=/path/to/TranSalNet ...
   ```

3. Point MarketMirror at it in `.env`:

   ```
   MM_SALIENCY_URL=http://127.0.0.1:7861
   ```

4. Check it: `curl http://127.0.0.1:7861/health`.

The loaders in `saliency_server.py` follow each repository's own predict code (UNISAL in image mode with the
SALICON source; TranSalNet's ResNet-50 variant at 288x384). They are not exercised by the MarketMirror tests, so if a
repository changes its interface, adjust `load_unisal` or `load_transalnet`.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `MM_SALIENCY_HOST` | `127.0.0.1` | listen address |
| `MM_SALIENCY_PORT` | `7861` | port |
| `MM_SALIENCY_TOKEN` | empty | bearer token; required for a non-loopback address, and set the same value in MarketMirror's `.env` |
| `MM_SALIENCY_MODEL` | `unisal` | `unisal` or `transalnet` |
| `MM_SALIENCY_REPO` | none | path to the model repository checkout |
| `MM_SALIENCY_WEIGHTS` | the repository's released path | weights file |
| `MM_SALIENCY_DEVICE` | `cuda` when available | torch device |
| `MM_SALIENCY_MAX_MB` | `8` | largest image accepted |
| `MM_SALIENCY_GRID` | `64` | columns of the returned map (block-averaged) |

On the MarketMirror side, `MM_SALIENCY_TIMEOUT` (120 s) and `MM_SALIENCY_MAX_MB` (8) also apply.

## API

- `GET /health` returns `{"ok": true, "model", "license", "source", "loaded", "auth"}`.
- `POST /saliency` with `{"image_b64": "...", "mime": "image/png"}` (and `Authorization: Bearer <token>` when a
  token is set) returns `{"ok": true, "model", "license", "map": [[...]]}`. The map is a grid of at most 64
  columns that sums to 1. An optional `overlay_png_b64` (a PNG) is saved next to the heatmap when a sidecar sends it.

## What MarketMirror does with it

`creative-check` (when `MM_SALIENCY_URL` is set) and `attention-map --creatives @creatives.json` send each image
to the sidecar and write, per creative:

- `<id>_heatmap.png`, drawn from the map (bright means more predicted attention);
- `aoi`: the share of predicted attention inside each box, the box's share of the image area and their ratio
  (`lift` above 1 means the box draws more than its size). Boxes come from the creative's
  `aoi: {"logo": [x, y, w, h], "product": [...], "cta": [...]}` (fractions of the width and height, or pixels) or
  from the vision step's `boxes`;
- `grid`: the share in each cell of a 3x3 grid and where the peak sits;
- the model, its license and the note that this predicts gaze, not buying.

When the sidecar URL is not on this computer, the images leave the machine; the chat agent asks before it sends
them.
