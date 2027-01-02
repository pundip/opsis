"""What every request and answer passes through: the CSRF check, the security headers and the
CSRF cookie.

It hands each message on as it comes (plain ASGI). Starlette's `@app.middleware("http")` would
send the end of an answer that broke off half-way, as if it were complete, and nobody could
tell a part of a table from all of it (v3 L4).
"""

from __future__ import annotations

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from opsis.auth import cookies
from opsis.settings import Settings

# No inline scripts: the injected config is a JSON data block, not executable. frame-src is
# for imported visuals, and also keeps one from sending its frame to another site.
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
    "frame-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)
# Served the same to everyone: a cache in between may keep them.
WITHOUT_COOKIE = ("visual-frames/", "assets/")


class Guard:
    def __init__(self, app: ASGIApp, *, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        base = self.settings.base_path
        path = request.url.path
        inside = path == base or path.startswith(f"{base}/")
        with_cookie = inside and not path.removeprefix(f"{base}/").startswith(WITHOUT_COOKIE)

        async def guarded(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Referrer-Policy", "same-origin")
                if not path.startswith(f"{base}/api/docs"):
                    headers.setdefault("Content-Security-Policy", CSP)
                # No HSTS: it applies to the whole domain, so it is the proxy's decision.
                if with_cookie:
                    made = Response()
                    cookies.ensure_csrf_cookie(request, made, self.settings)
                    for cookie in made.headers.getlist("set-cookie"):
                        headers.append("set-cookie", cookie)
            await send(message)

        if (
            request.method in cookies.UNSAFE_METHODS
            and path.startswith(f"{base}/api/")
            and not cookies.csrf_ok(request)
        ):
            error = {
                "code": "csrf_failed",
                "message": "Missing or invalid CSRF token. Reload the page and try again.",
                "details": [],
            }
            await JSONResponse({"error": error}, status_code=403)(scope, receive, guarded)
            return
        await self.app(scope, receive, guarded)
