"""The page an imported visual runs in (ADR-034, ADR-042).

The code in a package is not trusted: whoever wrote it may be careless, or hostile. So each
tile runs it in an iframe of its own with `sandbox="allow-scripts"`, which gives the page an
origin that equals nothing, not even itself: no cookies, no storage, and no way into the
dashboard around it. The policy below then lets nothing out of it, and nothing in:

- `Content-Security-Policy`: only our own script, by its hash, and modules it makes of text
  already in the page (`blob:`). No requests, no images or fonts but those in the package,
  no frames, workers or forms. HTML made from text goes through the cleaning in frame.js
  (Trusted Types). `frame-ancestors 'self'`: only Opsis may show the page.
- `Connection-Allowlist: ()`: in Chrome and Edge from version 152, no connection of any kind,
  name lookups and WebRTC included, which a content policy does not cover. For the other
  browsers frame.js takes those away.
- `Document-Isolation-Policy`: in Chrome and Edge from version 137, on a computer, a process
  for each visual. An endless loop in one stops only that one, and none shares its memory with
  another. Elsewhere it can freeze the whole page (frontend/src/visuals/sandbox/frozen.ts).
- A frame that sends itself elsewhere is stopped by the `frame-src 'self'` of Opsis's pages.

The page holds code and no data, so it needs no sign-in, and public links work. The rows come
later, by message, from the dashboard, which has them from the API as for any visual.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from base64 import b64encode
from functools import lru_cache
from html import escape
from pathlib import Path

from opsis.visuals.package import Package

# The libraries a package may ask for, and the files they are in (backend/Dockerfile).
LIBRARIES = {"echarts@6": "echarts", "d3@7": "d3"}

# What the visual starts from. The colours and the font are set with each update. Two taps are
# two taps, and do not zoom the page.
BASE_STYLE = (
    "html{height:100%;touch-action:manipulation}"
    "body{margin:0;box-sizing:border-box;background:var(--opsis-surface);color:var(--opsis-ink);"
    "font:12px/1.4 var(--opsis-font)}"
)


@lru_cache(maxsize=1)
def runtime() -> str:
    """Our own script. With the line ends a browser sees, or its hash would be another."""
    text = (Path(__file__).with_name("frame.js")).read_text(encoding="utf-8")
    return text.replace("\r\n", "\n")


def _policy() -> list[str]:
    digest = b64encode(hashlib.sha256(runtime().encode()).digest()).decode()
    return [
        "default-src 'none'",
        f"script-src 'sha256-{digest}' blob:",
        "style-src 'unsafe-inline'",
        "img-src data:",  # no blob: an SVG loaded by <use> could have links in it
        "font-src data:",
        "connect-src 'none'",
        "frame-src 'none'",
        "worker-src 'none'",
        "form-action 'none'",
        "base-uri 'none'",
        "require-trusted-types-for 'script'",
        "trusted-types opsis",
    ]


@lru_cache(maxsize=1)
def headers() -> dict[str, str]:
    """What every frame page is sent with. `frame-ancestors` and `sandbox` only work here,
    not in the page's own copy of the policy."""
    policy = "; ".join([*_policy(), "frame-ancestors 'self'", "sandbox allow-scripts"])
    return {
        "Content-Security-Policy": policy,
        "Connection-Allowlist": "()",
        "Document-Isolation-Policy": "isolate-and-credentialless",
        "X-Frame-Options": "SAMEORIGIN",  # Opsis's other pages say DENY
        "X-DNS-Prefetch-Control": "off",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }


@lru_cache(maxsize=4)
def _library(folder: Path, name: str) -> str:
    return (folder / f"{name}.min.js").read_text(encoding="utf-8")


@lru_cache(maxsize=4)
def _build(folder: Path) -> str:
    """What changes when Opsis itself is upgraded: the script, the policy, the libraries."""
    digest = hashlib.sha256((runtime() + BASE_STYLE + "; ".join(_policy())).encode())
    for name in LIBRARIES.values():
        digest.update(_library(folder, name).encode())
    return digest.hexdigest()


def revision(package_sha256: str, folder: Path) -> str:
    """Part of the page's address, so that a browser may keep the page for good and still
    gets a new one when the package or Opsis itself changes."""
    return hashlib.sha256((_build(folder) + package_sha256).encode()).hexdigest()[:16]


def render(package: Package, folder: Path) -> bytes:
    """The page for a package, compressed (gzip). `folder` has the libraries."""
    manifest = package.manifest
    payload = {
        "entry": manifest["entry"],
        "code": package.text("entry"),
        "libraries": {
            LIBRARIES[wanted]: _library(folder, LIBRARIES[wanted])
            for wanted in manifest.get("libraries") or []
        },
    }
    # Not code to the browser, so a script tag inside the text must not end it.
    block = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
    style = (package.text("style") or "").replace("</", "<\\/")
    page = (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        # Again in the page itself, for a proxy that drops or replaces headers.
        f'<meta http-equiv="Content-Security-Policy" content="{escape("; ".join(_policy()))}">\n'
        f"<title>{escape(manifest['name'])}</title>\n"
        f"<style>{BASE_STYLE}</style>\n"
        f"<style>{style}</style>\n"
        f'<script type="application/json" id="opsis-package">{block}</script>\n'
        "</head>\n"
        f"<body><script>{runtime()}</script></body>\n"
        "</html>\n"
    )
    return gzip.compress(page.encode(), compresslevel=6, mtime=0)
