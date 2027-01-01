"""Visual manifests: one folder per built-in visual, each with a manifest.json.

The frontend owns the folders (frontend/src/visuals/<id>/). The Docker build
copies the manifests to /app/visuals so the API and the agent can list visuals
and validate dashboard items without any frontend code.

Imported visuals have a manifest of the same format, from their package
(`opsis.services.visuals`, which adds `package` to it: that is how to tell them apart).
Wherever a function here takes `manifests`, it has every visual by its id, and each
installed version of an imported one as `id@version` too. The id alone is its newest
version that is switched on.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from opsis.semantic.model import schema_problems, schema_validator

log = logging.getLogger("opsis.visuals")

Manifest = dict[str, Any]


def _is_colour(value: object) -> bool:
    return not isinstance(value, str) or re.fullmatch("#[0-9A-Fa-f]{6}", value) is not None


FORMATS = FormatChecker(formats=())
FORMATS.checks("color")(_is_colour)


def config_validator(schema: Mapping[str, Any]) -> Draft202012Validator:
    """Checks a visual's options (or one of them), colours included."""
    return Draft202012Validator(schema, format_checker=FORMATS)


def manifest_of(item: Mapping[str, Any], manifests: Mapping[str, Manifest]) -> Manifest | None:
    """The manifest an item is drawn with: that of its version, when it names one."""
    visual, version = str(item.get("visual")), item.get("visualVersion")
    return manifests.get(f"{visual}@{version}" if version else visual)


def version_key(version: str) -> tuple[int, ...]:
    """Versions in order: 1.10.0 is newer than 1.9.0."""
    return tuple(int(part) for part in version.split("."))


def versions_of(visual: str, manifests: Mapping[str, Manifest]) -> list[str]:
    """The installed versions of an imported visual, oldest first."""
    found = [key.partition("@")[2] for key in manifests if key.startswith(f"{visual}@")]
    return sorted(found, key=version_key)


def with_versions(spec: Any, manifests: Mapping[str, Manifest]) -> Any:
    """A spec, perhaps not checked yet, in which each imported visual names its version: an
    item without one gets the newest. From then on, a newer version changes nothing."""
    items = spec.get("items") if isinstance(spec, Mapping) else None
    if not isinstance(items, list):
        return spec

    def settled(item: Any) -> Any:
        visual = item.get("visual") if isinstance(item, Mapping) else None
        manifest = manifests.get(visual) if isinstance(visual, str) else None
        if manifest is None or "package" not in manifest or "visualVersion" in item:
            return item
        return {**item, "visualVersion": manifest["version"]}

    return {**spec, "items": [settled(item) for item in items]}


def can(manifest: Manifest | None, capability: str) -> bool:
    """Whether a visual has a capability: crossFilter, highlight, drill or resize."""
    return capability in ((manifest or {}).get("capabilities") or [])


def names(manifests: Mapping[str, Manifest], capability: str | None = None) -> list[str]:
    """The ids of every visual, or of those with a capability, in order."""
    return sorted(
        name
        for name, manifest in manifests.items()
        if "@" not in name and (capability is None or can(manifest, capability))
    )


@lru_cache(maxsize=4)
def load_manifests(visuals_dir: Path, spec_dir: Path) -> dict[str, Manifest]:
    """Every valid manifest, by visual id. An invalid one is logged and skipped."""
    validator = schema_validator(spec_dir, "visual-manifest.schema.json")
    manifests: dict[str, Manifest] = {}
    if not visuals_dir.is_dir():
        log.warning("No visuals directory at %s", visuals_dir)
        return manifests
    for path in sorted(visuals_dir.glob("*/manifest.json")):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.warning("Skipping %s: %s", path, exc)
            continue
        problems = schema_problems(validator, manifest)
        if problems or manifest.get("id") != path.parent.name:
            reason = problems[0]["message"] if problems else "id does not match the folder name"
            log.warning("Skipping visual %s: %s", path.parent.name, reason)
            continue
        manifests[manifest["id"]] = manifest
    return manifests
