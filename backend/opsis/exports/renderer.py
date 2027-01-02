"""The renderer: turns an exported page into a PDF or a PNG (ADR-035, ADR-044).

It is a container of its own (`renderer/`, Compose profile `render`) with headless Chromium.
It has no network at all: the page goes to it, and the result comes back, over a Unix
socket in a small volume that it shares with the API. So nothing in a page, an imported
visual's code included, can reach anything, whatever it does to the browser. What comes
back is checked to be what was asked for, and no more is believed of it.
"""

from __future__ import annotations

import http.client
import json
import socket
from pathlib import Path
from urllib.parse import urlencode

from opsis.errors import ApiError
from opsis.settings import Settings

SIGNATURES = {"pdf": b"%PDF-", "png": b"\x89PNG\r\n\x1a\n"}
MAX_BYTES = 200_000_000
SPARE_SECONDS = 15.0  # for its queue, and to answer that it took too long


class _Connection(http.client.HTTPConnection):
    """HTTP over a Unix socket."""

    def __init__(self, path: Path, timeout: float) -> None:
        super().__init__("renderer", timeout=timeout)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


def render(settings: Settings, content: bytes, *, form: str, phone: bool) -> bytes:
    """`content` (a page as `exports.page` makes it) as a PDF or a PNG."""
    seconds = settings.export_render_seconds
    asked = urlencode({"format": form, "width": 390 if phone else 1280, "seconds": seconds})
    connection = _Connection(settings.renderer_socket, seconds + SPARE_SECONDS)
    try:
        connection.request(
            "POST", f"/render?{asked}", body=content, headers={"Content-Type": "text/html"}
        )
        answer = connection.getresponse()
        result = answer.read(MAX_BYTES + 1)
    except TimeoutError:
        raise ApiError(504, "render_timeout", _slow(form, seconds)) from None
    except (OSError, http.client.HTTPException):
        raise ApiError(
            503,
            "renderer_unavailable",
            "The service that makes PDF and PNG files is not running. An admin can start it "
            "(the `render` profile in COMPOSE_PROFILES).",
        ) from None
    finally:
        connection.close()
    if answer.status == 503:
        raise ApiError(503, "busy", "Other files are being made. Try again in a minute.")
    if answer.status == 504:
        raise ApiError(504, "render_timeout", _slow(form, seconds))
    if answer.status != 200 or not result.startswith(SIGNATURES[form]) or len(result) > MAX_BYTES:
        raise ApiError(
            502, "render_failed", f"The {form.upper()} could not be made. {_reason(result)}".strip()
        )
    return result


def _slow(form: str, seconds: float) -> str:
    return f"The {form.upper()} took longer than {seconds:g} seconds, so it was given up."


def _reason(answer: bytes) -> str:
    """The renderer's own words, when it has any."""
    try:
        found = json.loads(answer[:10_000])
        return str(found["message"])[:300]
    except (ValueError, KeyError, TypeError):
        return ""
