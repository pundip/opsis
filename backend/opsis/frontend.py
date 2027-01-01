"""The built single-page app: its page, its files and its manifest.

The same image runs at "/" and at "/opsis", so the app is built with relative URLs and
learns its base path from the page, at request time.
"""

from __future__ import annotations

import json
import re

from fastapi import FastAPI, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.types import Scope

from opsis import __version__
from opsis.api.errors import ApiError
from opsis.settings import Settings

BACKEND_PREFIXES = ("api/", "mcp/", "healthz", "visual-frames/")
MANIFEST = "manifest.webmanifest"
MANIFEST_LINK = re.compile(r'<link rel="manifest"[^>]*>')
# The copies that the build writes beside each file (frontend/vite.config.ts), the smallest first.
COPIES = {"br": ".br", "gzip": ".gz"}


class Assets(StaticFiles):
    """The app's scripts and styles, compressed when the browser takes that: a first visit
    downloads about a quarter, also behind a proxy that compresses nothing. Each name has a
    hash of the content in it, so a browser may keep the file for good."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        taken = _taken(Headers(scope=scope).get("accept-encoding", ""))
        for encoding, end in COPIES.items():
            if encoding in taken and self.lookup_path(path + end)[1]:
                response = await super().get_response(path + end, scope)
                response.headers["Content-Encoding"] = encoding
                break
        else:
            response = await super().get_response(path, scope)
        response.headers["Vary"] = "Accept-Encoding"
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def _taken(header: str) -> set[str]:
    """The encodings a browser takes: those it names, without the ones it gives a q of 0."""
    parts = (part.partition(";") for part in header.lower().split(","))
    return {name.strip() for name, _, q in parts if not re.fullmatch(r"\s*q=0(\.0*)?\s*", q)}


def render_index(settings: Settings) -> str | None:
    """index.html with the base href and runtime config injected."""
    index = settings.static_dir / "index.html"
    if not index.is_file():
        return None
    config = {
        "basePath": settings.base_path,
        "appName": settings.app_name,
        "version": __version__,
    }
    payload = json.dumps(config).replace("<", "\\u003c")
    inject = (
        f'<base href="{settings.base_path}/" />\n'
        f'    <script id="opsis-config" type="application/json">{payload}</script>'
    )
    return index.read_text(encoding="utf-8").replace("<head>", f"<head>\n    {inject}", 1)


def manifest(settings: Settings) -> dict[str, object]:
    """What a phone needs to put Opsis on its home screen, as an app of its own. Addresses are
    relative to this file's, so they hold under any base path. The page asks for it with the
    cookies, in case a proxy in front of Opsis wants them. There is no service worker: nothing
    is kept for when there is no network."""
    picture = {"type": "image/png", "sizes": "512x512"}
    return {
        "name": settings.app_name,
        "start_url": "./",
        "scope": "./",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#ffffff",
        "icons": [
            {**picture, "src": "icons/192.png", "sizes": "192x192"},
            {**picture, "src": "icons/512.png"},
            {**picture, "src": "icons/maskable.png", "purpose": "maskable"},
        ],
    }


def mount(app: FastAPI, settings: Settings) -> None:
    """Serve the app. The fallback is active only inside base_path."""
    base = settings.base_path
    static_dir = settings.static_dir.resolve()
    index_html = render_index(settings)
    # Someone with a share link who puts it on a home screen wants that dashboard, and not the
    # start page, which asks them to sign in. Without a manifest a phone keeps the address.
    shared_html = MANIFEST_LINK.sub("", index_html) if index_html else None
    if (static_dir / "assets").is_dir():
        app.mount(f"{base}/assets", Assets(directory=static_dir / "assets"), name="assets")

    if base:

        @app.get(base, include_in_schema=False)
        def to_slash() -> Response:
            return RedirectResponse(f"{base}/", status_code=308)

    @app.get(f"{base}/{MANIFEST}", include_in_schema=False)
    def get_manifest() -> Response:
        return JSONResponse(
            manifest(settings),
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    # Anything else under /api that no router took is not there: 404 for every
    # method, as for GET (routes of a flag that is off are never registered).
    @app.api_route(
        base + "/api/{path:path}",
        methods=["POST", "PUT", "PATCH", "DELETE"],
        include_in_schema=False,
    )
    def no_route(path: str) -> Response:
        raise ApiError(404, "not_found", "Not found.")

    @app.get(base + "/{path:path}", include_in_schema=False)
    def spa(path: str) -> Response:
        if path.startswith(BACKEND_PREFIXES) or path in ("api", "mcp"):
            raise ApiError(404, "not_found", "Not found.")
        candidate = (static_dir / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(static_dir):
            return FileResponse(candidate)
        page = shared_html if path.startswith("s/") else index_html
        if page is not None:
            return HTMLResponse(page, headers={"Cache-Control": "no-cache"})
        raise ApiError(404, "not_found", "The frontend is not built in this image.")
