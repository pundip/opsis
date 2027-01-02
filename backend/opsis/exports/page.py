"""The exported file: one HTML page that needs nothing from anywhere (ADR-035, ADR-044).

It has the viewer (the app's own charts and tiles, built for a file: `npm run build` in
frontend/ makes `offline/viewer.js` and `viewer.css`), the data, and a content policy that
lets nothing in or out: no requests, no frames from elsewhere, no forms. So whatever is in
the data or in an imported visual, the file can send nothing of it anywhere.

Imported visuals run in frames of their own as in the app (`opsis.visuals.frame`), made
from text in the file. A frame like that has the file's policy too, so the policy allows
the frames' script, by its hash, but only in a file that has such a visual.
"""

from __future__ import annotations

import hashlib
import json
from base64 import b64encode
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from html import escape
from pathlib import Path
from typing import Any

from opsis.errors import ApiError
from opsis.visuals import frame

FORMAT = 1  # of the data: the viewer that reads it is in the same file


@dataclass(frozen=True)
class Viewer:
    script: str
    style: str

    @property
    def digest(self) -> str:
        return _digest(self.script)


def _digest(script: str) -> str:
    return b64encode(hashlib.sha256(script.encode()).digest()).decode()


def read_viewer(folder: Path) -> Viewer:
    """The viewer of this version of Opsis. Kept in memory until its files change."""
    script, style = folder / "viewer.js", folder / "viewer.css"
    try:
        return _viewer(script, style, script.stat().st_mtime_ns, style.stat().st_mtime_ns)
    except OSError:
        raise ApiError(
            503, "not_available", "This server has no viewer for exported files. Rebuild its image."
        ) from None


@lru_cache(maxsize=1)
def _viewer(script: Path, style: Path, *_changed: int) -> Viewer:
    # With the line ends a browser sees, or the script's hash would be another.
    found = Viewer(
        script.read_text(encoding="utf-8").replace("\r\n", "\n"),
        style.read_text(encoding="utf-8"),
    )
    # Either would end the script, or start a comment, in the middle of its text.
    if "</script" in found.script.lower() or "<!--" in found.script or "</" in found.style:
        raise ValueError(f"{script} cannot be put in a page as it is")
    return found


def policy(viewer: Viewer, frames: bool) -> str:
    scripts = [f"'sha256-{viewer.digest}'"]
    if frames:
        scripts += [f"'sha256-{_digest(frame.runtime())}'", "blob:"]
    return "; ".join(
        [
            "default-src 'none'",
            f"script-src {' '.join(scripts)}",
            "style-src 'unsafe-inline'",
            "img-src data: blob:",  # blob: the pictures a chart draws of itself
            "font-src data:",
            "connect-src 'none'",
            "frame-src 'none'",  # frames made from text in the file need no permission
            "worker-src 'none'",
            "object-src 'none'",
            "form-action 'none'",
            "base-uri 'none'",
        ]
    )


def render(viewer: Viewer, title: str, contents: Mapping[str, Any], *, frames: bool) -> bytes:
    """The whole file. `contents` is everything the viewer shows, as JSON."""
    # Not code to the browser, so a script tag inside the text must not end it.
    data = json.dumps({"format": FORMAT, **contents}, ensure_ascii=False, separators=(",", ":"))
    data = data.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return (
        "<!doctype html>\n"
        '<html lang="en-AU">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{policy(viewer, frames)}">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="referrer" content="no-referrer">\n'
        '<meta name="robots" content="noindex">\n'
        f"<title>{escape(title)}</title>\n"
        f"<style>{viewer.style}</style>\n"
        "</head>\n"
        "<body>\n"
        '<div id="root"></div>\n'
        "<noscript>This is a dashboard. To see it, open the file in a web browser with "
        "JavaScript switched on.</noscript>\n"
        f'<script type="application/json" id="opsis-export">{data}</script>\n'
        f"<script>{viewer.script}</script>\n"
        "</body>\n"
        "</html>\n"
    ).encode()
