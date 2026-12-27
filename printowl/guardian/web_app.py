"""Static, owner-only home screen application. Never cache a printer response."""

from functools import lru_cache
from hashlib import sha256
from importlib.resources import files
import json

from guardian import __version__, supply_panel

CSP = (
    "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; "
    "script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self'; "
    "manifest-src 'self'; worker-src 'self'"
)
_JS = "text/javascript; charset=utf-8"
_CSS = "text/css; charset=utf-8"
ROUTES = {
    "/app/": "text/html; charset=utf-8",
    "/app/manifest.webmanifest": "application/manifest+json",
    **{f"/app/icon-{size}.png": "image/png" for size in (180, 192, 512)},
    **{f"/app/{name}.js": _JS for name in ("app", "live", "settings", "records", "supplies", "sw")},
    **{f"/app/{name}.css": _CSS for name in ("app", "live", "records")},
}


@lru_cache(maxsize=len(ROUTES))
def asset(path):
    """Resolve only exact public paths, including the editor shared with desktop."""
    content_type = ROUTES[path]
    if path == "/app/supplies.js":
        return (supply_panel.SCRIPT + "\nexport {renderSupplies};\n").encode(), content_type
    name = path.removeprefix("/app/") or "index.html"
    body = files("guardian").joinpath("pwa", name).read_bytes()
    if name == "index.html":
        body = body.replace(b"__VERSION__", __version__.encode())
    elif name == "app.css":
        body = supply_panel.STYLE.encode() + body
    elif name == "sw.js":
        shell = sorted(set(ROUTES) - {path})
        revision = sha256(b"".join(asset(item)[0] for item in shell)).hexdigest()[:16]
        body = body.replace(b"__SHELL__", json.dumps(shell).encode()).replace(b"__REVISION__", revision.encode())
    return body, content_type
