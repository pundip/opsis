"""The name, tagline and colours an install shows: APP_NAME and branding.json."""

from __future__ import annotations

import contextlib
import json
from typing import Any

from opsis.settings import Settings

DEFAULT_BRANDING: dict[str, Any] = {
    "tagline": "See your data clearly",
    "colors": {"primary": "#2f5fd0", "primaryDark": "#8fb0ff"},
}


def load_branding(settings: Settings) -> dict[str, Any]:
    branding = dict(DEFAULT_BRANDING)
    with contextlib.suppress(OSError, ValueError):
        branding.update(json.loads(settings.branding_file.read_text(encoding="utf-8")))
    branding["name"] = settings.app_name  # APP_NAME always wins
    return branding
