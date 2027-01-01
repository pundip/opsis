"""Imported visuals: the packages admins upload, try out and install (ADR-042).

A package is checked when it is uploaded (`opsis.visuals.package`), and then waits. An admin
tries it out in the playground, and installs it or discards it. An installed version never
changes, and versions stay side by side: a dashboard names the one it uses, so installing a
newer one changes no dashboard, and one in use cannot be removed.

`manifests` is where the rest of Opsis learns which visuals there are, those built in
included.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import OrderedDict
from collections.abc import Collection, Mapping
from datetime import UTC, datetime
from threading import Lock
from typing import Any

from sqlalchemy import ColumnElement, cast, delete, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from opsis.auth.principal import Principal
from opsis.dashboards.manifests import Manifest, load_manifests, manifest_of, version_key
from opsis.db.models import Dashboard, DashboardVersion, User, VisualPackage
from opsis.errors import ApiError
from opsis.semantic.model import Problem
from opsis.services import audit
from opsis.settings import Settings
from opsis.visuals import frame
from opsis.visuals import package as packages

INSTALLED: ColumnElement[bool] = VisualPackage.installed_at.is_not(None)
PAGES_KEPT = 16  # frame pages kept ready in memory, under half a megabyte each


# ---- which visuals there are ---------------------------------------------------------


def _path(row: VisualPackage) -> str:
    """Where the frame page is, in the app."""
    if row.installed_at is None:
        return f"/visual-frames/not-installed/{row.id}"
    return f"/visual-frames/{row.visual}/{row.version}"


def manifest(row: VisualPackage, settings: Settings) -> Manifest:
    """A package's manifest, and what Opsis adds to it in `package`."""
    revision = frame.revision(row.sha256, settings.visual_libs_dir)
    return {
        **row.manifest,
        "package": {
            "enabled": row.enabled,
            "frame": f"{_path(row)}?v={revision}",
            "icon": row.icon,
        },
    }


# The last answer of `manifests`, and what it was made from.
_kept: tuple[Any, dict[str, Manifest]] | None = None


def manifests(db: Session, settings: Settings) -> Mapping[str, Manifest]:
    """Every visual, in the form `opsis.dashboards.manifests` describes. Asked for with
    nearly every request, and what it has never changes while the same versions are
    installed and switched on: so only which ones those are is read each time."""
    global _kept
    rows = db.execute(
        select(VisualPackage.id, VisualPackage.enabled).where(INSTALLED).order_by(VisualPackage.id)
    )
    places = (settings.visuals_dir, settings.spec_dir, settings.visual_libs_dir)
    made_from = (*places, *(tuple(row) for row in rows))
    if _kept is None or _kept[0] != made_from:
        _kept = (made_from, _manifests(db, settings))
    return _kept[1]


def _manifests(db: Session, settings: Settings) -> dict[str, Manifest]:
    found = dict(load_manifests(settings.visuals_dir, settings.spec_dir))
    rows = db.scalars(select(VisualPackage).where(INSTALLED)).all()
    for row in sorted(rows, key=lambda row: version_key(row.version)):
        made = manifest(row, settings)
        found[f"{row.visual}@{row.version}"] = made
        if row.enabled:
            found[row.visual] = made  # the last one is the newest
    return found


def available(db: Session, settings: Settings) -> list[Manifest]:
    """The visuals to choose from, each once: of an imported one, its newest version that is
    switched on."""
    return [made for key, made in manifests(db, settings).items() if "@" not in key]


def used_by(spec: Mapping[str, Any], known: Mapping[str, Manifest]) -> list[Manifest]:
    """The manifests of the imported visuals a dashboard uses: what its page needs to draw
    them."""
    found: dict[str, Manifest] = {}
    for item in spec.get("items") or []:
        made = manifest_of(item, known)
        if made is not None and "package" in made:
            found[f"{made['id']}@{made['version']}"] = made
    return list(found.values())


# ---- the frame page ------------------------------------------------------------------

_pages: OrderedDict[str, bytes] = OrderedDict()
_pages_lock = Lock()


def page(db: Session, settings: Settings, row: VisualPackage) -> tuple[bytes, str]:
    """The page of a package, compressed, and its revision."""
    revision = frame.revision(row.sha256, settings.visual_libs_dir)
    with _pages_lock:
        made = _pages.get(revision)
        if made is not None:
            _pages.move_to_end(revision)
            return made, revision
    content = packages.reopen(row.file, row.manifest, settings.spec_dir)
    made = frame.render(content, settings.visual_libs_dir)
    with _pages_lock:
        _pages[revision] = made
        while len(_pages) > PAGES_KEPT:
            _pages.popitem(last=False)
    return made, revision


# ---- uploading and installing ----------------------------------------------------------


def _versions(db: Session, visual: str) -> dict[str, VisualPackage]:
    """The installed versions of a visual, oldest first."""
    rows = db.scalars(select(VisualPackage).where(INSTALLED, VisualPackage.visual == visual))
    return {row.version: row for row in sorted(rows, key=lambda row: version_key(row.version))}


def _taken(manifest_: Manifest) -> Problem:
    return {
        "path": "manifest.json#/version",
        "message": f"Version {manifest_['version']} of {manifest_['id']!r} is already installed, "
        "and an installed version never changes. Give this one a higher version.",
    }


def upload(db: Session, settings: Settings, actor: Principal, data: bytes) -> dict[str, Any]:
    """Check a package and keep it, for the playground. Nothing else uses it until it is
    installed."""
    built_in = load_manifests(settings.visuals_dir, settings.spec_dir)
    checked = packages.read(data, settings.spec_dir, built_in)
    problems, warnings = checked.problems, list(checked.warnings)
    if checked.package is not None:
        made = checked.package.manifest
        others = _versions(db, made["id"])
        if made["version"] in others:
            problems = [_taken(made)]
        elif others:
            author = list(others.values())[-1].manifest["author"]
            if author != made["author"]:
                warnings.insert(
                    0,
                    {
                        "path": "manifest.json#/author",
                        "message": f"The installed {made['id']!r} is by {author!r}, and this one "
                        f"says {made['author']!r}. Anyone can write any name there.",
                    },
                )
    if checked.package is None or problems:
        raise ApiError(422, "invalid_package", "Opsis cannot use this package.", problems)
    # One at a time of each visual: a new try replaces the last one.
    db.execute(
        delete(VisualPackage).where(
            ~INSTALLED,
            VisualPackage.visual == made["id"],
            VisualPackage.uploaded_by == actor.user_id,
        )
    )
    row = VisualPackage(
        visual=made["id"],
        version=made["version"],
        manifest=made,
        icon=checked.package.icon,
        warnings=warnings,
        file=data,
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        uploaded_by=actor.user_id,
    )
    db.add(row)
    db.commit()
    return detail(db, settings, row)


def pending(db: Session, upload_id: uuid.UUID) -> VisualPackage:
    row = db.get(VisualPackage, upload_id)
    if row is None or row.installed_at is not None:
        raise ApiError(
            404, "not_found", "This upload is gone: it was installed, discarded or too old."
        )
    return row


def installed(db: Session, visual: str, version: str) -> VisualPackage:
    row = db.scalar(
        select(VisualPackage).where(
            INSTALLED, VisualPackage.visual == visual, VisualPackage.version == version
        )
    )
    if row is None:
        raise ApiError(404, "not_found", f"Version {version} of {visual!r} is not installed.")
    return row


def _record(db: Session, actor: Principal, action: str, row: VisualPackage, **more: Any) -> None:
    audit.record(
        db,
        action=f"visual.{action}",
        actor=actor,
        target_type="visual",
        target_id=f"{row.visual}@{row.version}",
        detail={"name": row.manifest["name"], "version": row.version, **more},
    )


def install(
    db: Session, settings: Settings, actor: Principal, upload_id: uuid.UUID
) -> dict[str, Any]:
    """Make an uploaded package a visual that dashboards can use."""
    row = pending(db, upload_id)
    others = _versions(db, row.visual)
    row.installed_at = datetime.now(UTC)
    row.installed_by = actor.user_id
    about = {
        "author": row.manifest["author"],
        "sha256": row.sha256,
        "warnings": len(row.warnings),
    }
    newest = next(reversed(others), None)
    if newest is not None and version_key(row.version) > version_key(newest):
        _record(db, actor, "upgraded", row, previous=newest, **about)
    else:
        _record(db, actor, "installed", row, **about)
    try:
        db.commit()
    except IntegrityError:  # somebody else installed the same version meanwhile
        db.rollback()
        again = pending(db, upload_id)
        raise ApiError(
            409, "already_installed", "Opsis cannot use this package.", [_taken(again.manifest)]
        ) from None
    return detail(db, settings, row)


def discard(db: Session, upload_id: uuid.UUID) -> None:
    db.delete(pending(db, upload_id))
    db.commit()


def set_enabled(
    db: Session, settings: Settings, actor: Principal, row: VisualPackage, enabled: bool
) -> dict[str, Any]:
    """Switch a version on or off. Its tiles then say so, and no dashboard changes."""
    if row.enabled != enabled:
        row.enabled = enabled
        _record(db, actor, "enabled" if enabled else "disabled", row)
        db.commit()
    return detail(db, settings, row)


def remove(db: Session, actor: Principal, row: VisualPackage) -> None:
    using = usage(db, [row.visual]).get((row.visual, row.version), [])
    if using:
        raise ApiError(
            409,
            "visual_in_use",
            f"Version {row.version} of {row.manifest['name']} is used by {len(using)} "
            f"dashboard(s). Change those first, or switch it off.",
            [{"path": f"/dashboards/{used['id']}", "message": used["title"]} for used in using],
        )
    _record(db, actor, "removed", row, sha256=row.sha256)
    db.delete(row)
    db.commit()


# ---- what admins see ---------------------------------------------------------------------


def usage(db: Session, visuals: Collection[str]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """The dashboards that use each version, in their draft or in what is published."""
    found: dict[tuple[str, str], list[dict[str, Any]]] = {}
    if not visuals:
        return found
    rows = db.execute(
        select(
            Dashboard.id, Dashboard.title, Dashboard.version, Dashboard.published_version,
            DashboardVersion.version, DashboardVersion.spec["items"],
        )
        .join(DashboardVersion, DashboardVersion.dashboard_id == Dashboard.id)
        .where(
            or_(
                DashboardVersion.version == Dashboard.version,
                DashboardVersion.version == Dashboard.published_version,
            ),
            or_(
                *(
                    cast(DashboardVersion.spec, JSONB).contains({"items": [{"visual": visual}]})
                    for visual in sorted(visuals)
                )
            ),
        )
        .order_by(func.lower(Dashboard.title), Dashboard.id)
    )  # fmt: skip
    for dashboard_id, title, draft, published, number, items in rows:
        for key in {(item["visual"], str(item.get("visualVersion"))) for item in items}:
            entries = found.setdefault(key, [])
            entry = next((e for e in entries if e["id"] == str(dashboard_id)), None)
            if entry is None:
                entry = {
                    "id": str(dashboard_id),
                    "title": title,
                    "draft": False,
                    "published": False,
                }
                entries.append(entry)
            entry["draft"] = entry["draft"] or number == draft
            entry["published"] = entry["published"] or number == published
    return found


def _people(db: Session, rows: Collection[VisualPackage]) -> dict[uuid.UUID, str]:
    ids = {who for row in rows for who in (row.uploaded_by, row.installed_by) if who is not None}
    if not ids:
        return {}
    return {
        who: name
        for who, name in db.execute(select(User.id, User.display_name).where(User.id.in_(ids)))
    }


def _about(
    row: VisualPackage, people: Mapping[uuid.UUID, str], using: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "visual": row.visual,
        "version": row.version,
        "name": row.manifest["name"],
        "author": row.manifest["author"],
        "description": row.manifest["description"],
        "icon": row.icon,
        "size": row.size,
        "sha256": row.sha256,
        "warnings": row.warnings,
        "uploadedAt": row.uploaded_at.isoformat(),
        "uploadedBy": None if row.uploaded_by is None else people.get(row.uploaded_by),
        "installedAt": None if row.installed_at is None else row.installed_at.isoformat(),
        "installedBy": None if row.installed_by is None else people.get(row.installed_by),
        "enabled": row.enabled,
        "usedBy": using,
    }


def overview(db: Session) -> dict[str, Any]:
    """Every installed version, by name and the newest first, and the uploads that wait."""
    rows = list(db.scalars(select(VisualPackage)).all())
    people = _people(db, rows)
    using = usage(db, {row.visual for row in rows if row.installed_at is not None})
    kept = sorted(
        (row for row in rows if row.installed_at is not None),
        key=lambda row: version_key(row.version),
        reverse=True,
    )
    newest = {row.visual: row for row in reversed(kept)}
    kept.sort(key=lambda row: (newest[row.visual].manifest["name"].lower(), row.visual))
    waiting = sorted(
        (row for row in rows if row.installed_at is None),
        key=lambda row: row.uploaded_at,
        reverse=True,
    )
    return {
        "installed": [_about(r, people, using.get((r.visual, r.version), [])) for r in kept],
        "uploads": [_about(r, people, []) for r in waiting],
    }


def detail(db: Session, settings: Settings, row: VisualPackage) -> dict[str, Any]:
    """One package as the playground shows it."""
    content = packages.reopen(row.file, row.manifest, settings.spec_dir)
    using = {} if row.installed_at is None else usage(db, [row.visual])
    return {
        **_about(row, _people(db, [row]), using.get((row.visual, row.version), [])),
        "manifest": manifest(row, settings),
        "files": [{"name": name, "size": len(data)} for name, data in content.files.items()],
        "sampleData": content.sample,
        "readme": content.readme,
        # To say what installing this would do: which versions are there already.
        "installedVersions": list(_versions(db, row.visual)),
    }
