"""Loopback-only workflow API; all operations require the existing setup token."""
from pathlib import Path
import tempfile

from flask import Blueprint, current_app, jsonify, request, Response, send_from_directory
from werkzeug.exceptions import RequestEntityTooLarge

from .setup import _guard, _loopback
from ..services import workflows as service

workflows_bp = Blueprint("workflows", __name__)
DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"


@workflows_bp.before_request
def protect():
    if request.path.startswith("/api/workflows"):
        return _guard(write=request.method != "GET")


@workflows_bp.errorhandler(ValueError)
def bad_input(error):
    return jsonify(success=False, error=str(error)), 409 if isinstance(error, service.Conflict) else 400


@workflows_bp.errorhandler(RequestEntityTooLarge)
def too_large(error):
    return jsonify(success=False, error="The document must be smaller than 5 MB"), 413


@workflows_bp.errorhandler(FileNotFoundError)
def missing(error):
    return jsonify(success=False, error="Workflow not found"), 404


def body():
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise ValueError("Request body must be a JSON object")
    return value


def ok(value):
    response = jsonify(success=True, data=value)
    response.headers["Cache-Control"] = "no-store"
    return response


@workflows_bp.get("/api/workflows/meta")
def meta():
    return ok({"recipes": service.RECIPES, "provider": service.provider(),
               "demo_url": "https://darkworldcoder.github.io/market-mirror/demo/"})


@workflows_bp.post("/api/workflows/events")
def local_event():
    value = body()
    return ok(service.event(value.get("name"), value.get("workflow_id"), value.get("seconds")))


@workflows_bp.get("/api/workflows/metrics")
def local_metrics():
    return ok(service.metrics())


@workflows_bp.route("/api/workflows", methods=["GET", "POST"])
def collection():
    if request.method == "GET":
        return ok(service.listing())
    data = body()
    return ok(service.create(data.get("inputs", {}), data.get("parent_id")))


@workflows_bp.route("/api/workflows/<wid>", methods=["GET", "PUT"])
def workflow(wid):
    return ok(service.get(wid) if request.method == "GET" else service.update(wid, body().get("inputs", {})))


@workflows_bp.post("/api/workflows/<wid>/estimate")
def estimate(wid):
    return ok(service.estimate(wid, body().get("phase")))


@workflows_bp.post("/api/workflows/<wid>/approve")
def approve(wid):
    data = body()
    if data.get("approved") is not True:
        raise ValueError("Explicit approval is required")
    return ok(service.approve(wid, data.get("phase"), data.get("digest"), data.get("call_limit"),
                              retry=data.get("retry") is True))


@workflows_bp.get("/api/workflows/<wid>/results")
def results(wid):
    return ok(service.result(service.get(wid)))


@workflows_bp.put("/api/workflows/<wid>/worksheet")
def worksheet(wid):
    value = service.text(body(), "text", 30000)
    with service.locked(wid) as record:
        record["worksheet"] = value
        service.save(record)
    return ok({"saved": True})


@workflows_bp.get("/api/workflows/<wid>/evidence")
def evidence(wid):
    return Response(service.evidence_html(service.get(wid)), mimetype="text/html",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                             "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})


@workflows_bp.post("/api/workflows/extract")
def extract():
    """Exactly one model call with no tools, on the person's request: place a note the browser could not place."""
    from ..services import workspace_chat
    from ..utils.spend_cap import SpendCapReached
    value = body()
    try:
        return ok(service.extract(value.get("text"), value.get("model")))
    except workspace_chat.ChatError as error:
        return jsonify(success=False, error=str(error)), error.status
    except SpendCapReached as error:
        return jsonify(success=False, error=str(error) or "The spend cap is reached, so no model call was made."), 409
    except ValueError:
        raise
    except Exception:  # noqa: BLE001 - provider errors can hold account details; never pass them on
        current_app.logger.exception("workflow extract failed")
        return jsonify(success=False, error="The model did not answer. Try again, or pick a field for the text."), 502


# A 5 MB document plus room for the multipart headers; the app-wide limit (50 MB) is far too large for this route.
SOURCE_MAX_BYTES = 5 * 1024 * 1024 + 64 * 1024
# A document is read only as far as the form keeps it: so many pages or characters, and only for so long.
SOURCE_MAX_CHARS, SOURCE_MAX_PAGES, SOURCE_SECONDS = 24000, 60, 10.0


@workflows_bp.post("/api/workflows/source")
def source():
    """Extract source text only: no model call, inferred facts or paid operation."""
    from ..services.cro_and_sparring import fetch_url_snapshot
    from ..utils.file_parser import FileParser
    # Refuse an oversized body before it is read or parsed (413), not after the whole upload is in memory.
    request.max_content_length = SOURCE_MAX_BYTES
    if request.content_length is not None and request.content_length > SOURCE_MAX_BYTES:
        raise RequestEntityTooLarge()
    if request.is_json:
        url = service.text(body(), "url", 2000)
        try:
            page = fetch_url_snapshot(url)
        except ValueError:
            raise ValueError("Use a public HTTP(S) product page. Private addresses are not supported.")
        except Exception:
            raise ValueError("Could not read that public page. Paste the product details instead.")
        # Title, description and main heading let the chat form suggest a name and a one-line summary (still no model call).
        return ok({"text": page["text"][:24000], "url": url, "title": page.get("title", "")[:300],
                   "description": page.get("meta_description", "")[:600], "h1": page.get("h1", "")[:300],
                   "method": "extracted page text; review and correct before testing"})
    upload = request.files.get("file")
    if upload is None:
        raise ValueError("Choose a PDF, Markdown or text document")
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in (".pdf", ".md", ".txt"):
        raise ValueError("Use a PDF, Markdown or text file")
    content = upload.stream.read(5 * 1024 * 1024 + 1)
    if len(content) > 5 * 1024 * 1024:
        raise ValueError("The document must be smaller than 5 MB")
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix) as stream:
            stream.write(content)
            stream.flush()
            extracted, cut = FileParser.extract_text_bounded(stream.name, max_chars=SOURCE_MAX_CHARS,
                                                             max_pages=SOURCE_MAX_PAGES, timeout_s=SOURCE_SECONDS)
    except Exception:
        raise ValueError("Could not read this document. Paste its text instead.")
    return ok({"text": extracted[:SOURCE_MAX_CHARS], "truncated": cut,
               "method": "document text; review and correct before testing" + (" (the first part only)" if cut else "")})


@workflows_bp.get("/")
@workflows_bp.get("/app")
@workflows_bp.get("/workflows/<wid>")
@workflows_bp.get("/legacy")
@workflows_bp.get("/process/<wid>")
@workflows_bp.get("/simulation/<wid>")
@workflows_bp.get("/simulation/<wid>/start")
@workflows_bp.get("/report/<wid>")
@workflows_bp.get("/interaction/<wid>")
@workflows_bp.get("/start")
@workflows_bp.get("/workspace")
@workflows_bp.get("/workspace/<path:wid>")
@workflows_bp.get("/login")
@workflows_bp.get("/signup")
@workflows_bp.get("/join")
@workflows_bp.get("/team")
@workflows_bp.get("/account")
def web_app(wid=None):
    from .. import auth
    # The page itself holds no secret: in team mode people sign in on it; locally the setup token stays loopback-only.
    if not _loopback() and not auth.accounts_enabled():
        return Response("The MarketMirror app is available only on this computer.", status=403)
    if not (DIST / "index.html").is_file():
        return Response("Build the local app with ./mm app, then reopen it.", status=503)
    return send_from_directory(DIST, "index.html", max_age=0)


@workflows_bp.get("/assets/<path:name>")
def assets(name):
    return send_from_directory(DIST / "assets", name)


def map_config() -> dict:
    """Where the workspace map loads its tiles from. MM_MAP_TILES=openfreemap (default: OpenFreeMap street
    styles, NASA Blue Marble satellite), custom (your own MM_MAP_STYLE_URL, MM_MAP_DARK_STYLE_URL,
    MM_MAP_SATELLITE_TILES, MM_MAP_GLYPHS) or off (no outside requests: only the offline country map)."""
    import os
    mode = (os.environ.get("MM_MAP_TILES") or "openfreemap").strip().lower()
    if mode in ("off", "none", "offline", "0", "false"):
        return {"mode": "off", "streets": None, "dark": None, "satellite": None, "glyphs": None}
    if mode == "custom":
        env = lambda k: (os.environ.get(k) or "").strip() or None  # noqa: E731
        return {"mode": "custom", "streets": env("MM_MAP_STYLE_URL"), "dark": env("MM_MAP_DARK_STYLE_URL") or env("MM_MAP_STYLE_URL"),
                "satellite": env("MM_MAP_SATELLITE_TILES"), "glyphs": env("MM_MAP_GLYPHS"),
                "satellite_attribution": env("MM_MAP_SATELLITE_ATTRIBUTION") or ""}
    ofm = "https://tiles.openfreemap.org"
    return {"mode": "openfreemap", "streets": f"{ofm}/styles/liberty", "dark": f"{ofm}/styles/dark",
            "satellite": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/BlueMarble_ShadedRelief_Bathymetry/default/GoogleMapsCompatible_Level8/{z}/{y}/{x}.jpeg",
            "satellite_attribution": "NASA Blue Marble via GIBS", "glyphs": f"{ofm}/fonts/{{fontstack}}/{{range}}.pbf"}


@workflows_bp.get("/geo/map-config.json")
def geo_map_config():
    # public, holds no secret: the tile hosts the map may contact
    response = jsonify(map_config())
    response.headers["Cache-Control"] = "no-cache"
    return response


@workflows_bp.get("/geo/<path:name>")
def geo_data(name):
    # the world map's offline city gazetteer (public data, no secrets), cached by the browser for a day
    return send_from_directory(DIST / "geo", name, max_age=86400)


@workflows_bp.get("/icon.png")
def icon():
    return send_from_directory(DIST, "icon.png")


@workflows_bp.get("/marketmirror.svg")
def brand_icon():
    return send_from_directory(DIST, "marketmirror.svg")
