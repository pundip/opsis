"""Blacks out a script's keys in everything of a run that somebody reads."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterable
from typing import Any
from urllib.parse import quote, quote_plus

SHOWN = "•••"
SHORTEST = 4  # a key is at least this long (services/scripts.py): a shorter one would be
# found in ordinary words
PIECE = 8  # lines of a key with several lines, each as good as the key


class Mask:
    def __init__(self, keys: Iterable[str]) -> None:
        found: set[str] = set()
        for key in keys:
            found |= _forms(key)
        # The longest first, so that a key within another one leaves nothing of it.
        self._forms = sorted((f for f in found if len(f) >= SHORTEST), key=len, reverse=True)

    def text(self, value: str) -> str:
        for form in self._forms:
            if form in value:
                value = value.replace(form, SHOWN)
        return value

    def any(self, value: Any) -> Any:
        """The same for everything within lists and dictionaries."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.any(item) for item in value]
        if isinstance(value, dict):
            return {self.text(str(key)): self.any(item) for key, item in value.items()}
        return value


def _forms(key: str) -> set[str]:
    """A key as it may turn up: as it is, in an address, in JSON or Python, in base64."""
    forms = {key, key.strip(), quote(key, safe=""), quote(key), quote_plus(key)}
    forms |= {json.dumps(key)[1:-1], json.dumps(key, ensure_ascii=False)[1:-1], repr(key)[1:-1]}
    encoded = key.encode("utf-8", "replace")
    forms |= {base64.b64encode(encoded).decode().rstrip("=")}
    forms |= {base64.urlsafe_b64encode(encoded).decode().rstrip("=")}
    lines = [line.strip() for line in key.splitlines()]
    if len(lines) > 1:
        forms |= {line for line in lines if len(line) >= PIECE}
    return forms
