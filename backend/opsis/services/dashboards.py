"""Dashboards: versions, draft and published states, and the data behind each item.

Every function that reads or changes a dashboard checks access here
(services/access.py), so the REST API, the MCP tools and share links all
follow the same rules.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from opsis.auth.principal import Principal
from opsis.dashboards import checks, interactions, slicers
from opsis.dashboards import patch as patches
from opsis.dashboards import spec as specs
from opsis.dashboards import upgrade as upgrades
from opsis.dashboards.manifests import Manifest, manifest_of, with_versions
from opsis.dashboards.tables import bound_fields, item_bases, table_of
from opsis.db.models import Dashboard, DashboardVersion, User
from opsis.errors import ApiError
from opsis.semantic.compiler import Scan, UserContext, Workspace
from opsis.semantic.model import Problem
from opsis.services import access as acl
from opsis.services import audit, events, export_access, schedules, visuals
from opsis.services import query as queries
from opsis.services.query import QueryRuntime
from opsis.settings import Settings

MAX_FILTER_OPTIONS = 500  # values a filter or a slicer lists (a search finds the rest)
# The workspace as it is now, its tables, and a spec as specVersion 2.
Opened = tuple[Workspace, specs.Tables, Mapping[str, Any]]


def tables_of(workspace: Workspace, blocked: Collection[str] = ()) -> specs.Tables:
    """The workspace's tables as dashboards use them (but those in `blocked`)."""
    return specs.Tables(
        {name: s.model for name, s in workspace.sources.items() if name not in blocked},
        workspace.relationships,
        {name for name, s in workspace.sources.items() if s.restricted},
    )


def all_models(db: Session, settings: Settings, principal: Principal | None = None) -> specs.Tables:
    """The table of every dataset that has data, and that `principal` (when given)
    may use, with the relationships between them."""
    blocked = acl.blocked_datasets(db, principal) if principal is not None else set()
    return tables_of(queries.load_workspace(db, settings), blocked)


def read(db: Session, settings: Settings, spec: Mapping[str, Any]) -> dict[str, Any]:
    """A stored spec as it is used now: one saved before pages and slicers is upgraded
    each time it is read (`opsis.dashboards.upgrade`), and never rewritten."""
    return _read(db, settings, spec)[0]


def _read(
    db: Session,
    settings: Settings,
    spec: Mapping[str, Any],
    tables: Callable[[], specs.Tables] | None = None,
) -> tuple[dict[str, Any], list[Problem]]:
    found: tuple[dict[str, Any], list[Problem]] = upgrades.upgrade(
        spec,
        visuals.manifests(db, settings),
        tables or (lambda: all_models(db, settings)),
        lambda _: True,  # it was checked when it was saved
    )
    return found


def check(
    db: Session, settings: Settings, spec: Any, principal: Principal | None = None
) -> tuple[Any, list[Problem], list[Problem]]:
    """A spec someone wrote: as specVersion 2, with the versions of imported visuals filled
    in, everything wrong with it, and (when nothing is) what to look at. With a principal, a
    dataset they may not use counts as missing, so nobody can build on data they cannot
    query."""
    known = visuals.manifests(db, settings)
    new, notes = upgrades.upgrade(
        spec,
        known,
        lambda: all_models(db, settings),
        lambda changed: not specs.structure_problems(settings.spec_dir, changed),
    )
    new = with_versions(new, known)
    tables = all_models(db, settings, principal)
    found = specs.validate(settings.spec_dir, new, known, tables, settings.calendar)
    if found:
        return new, found, []
    return new, [], [*notes, *checks.warnings(new, known, tables)]


def problems(
    db: Session, settings: Settings, spec: Any, principal: Principal | None = None
) -> list[Problem]:
    """Everything wrong with a spec someone wrote."""
    return check(db, settings, spec, principal)[1]


def effects(
    db: Session, settings: Settings, spec: Any, principal: Principal
) -> dict[str, dict[str, str]]:
    """How each item reacts to each slicer and cross-filtering visual, for the editor's
    Edit interactions: the spec may be unsaved and unfinished, but not malformed."""
    current = _well_formed(settings, spec)
    known = visuals.manifests(db, settings)
    return interactions.effects(current, known, all_models(db, settings, principal))


def _well_formed(settings: Settings, spec: Any) -> dict[str, Any]:
    """An unsaved spec under the current version number, or 422 when its structure is
    wrong."""
    if upgrades.needs_upgrade(spec):
        spec = {**spec, "specVersion": specs.SPEC_VERSION}
    found = specs.structure_problems(settings.spec_dir, spec)
    if found or not isinstance(spec, dict):
        raise ApiError(422, "invalid_spec", "The dashboard is not valid.", found)
    return spec


spec_datasets = specs.spec_datasets  # kept here for callers of this module


def get(db: Session, dashboard_id: uuid.UUID) -> Dashboard:
    dashboard = db.get(Dashboard, dashboard_id)
    if dashboard is None:
        raise ApiError(404, "not_found", "Dashboard not found.")
    return dashboard


def _version_row(db: Session, dashboard: Dashboard, number: int) -> DashboardVersion:
    row = db.scalar(
        select(DashboardVersion).where(
            DashboardVersion.dashboard_id == dashboard.id, DashboardVersion.version == number
        )
    )
    if row is None:
        raise ApiError(404, "not_found", f"There is no version {number} of this dashboard.")
    return row


def published_spec(db: Session, dashboard: Dashboard) -> dict[str, Any]:
    """The published version as it is stored: `read` it before showing it."""
    if dashboard.published_version is None:
        raise ApiError(404, "not_published", "This dashboard has not been published yet.")
    return _version_row(db, dashboard, dashboard.published_version).spec


def _stored_spec(
    db: Session, dashboard: Dashboard, principal: Principal, source: str
) -> dict[str, Any]:
    """The version a caller may see, as stored. Only those who may edit read the draft."""
    return version_seen(db, dashboard, principal, source)[1]


def version_seen(
    db: Session, dashboard: Dashboard, principal: Principal, source: str
) -> tuple[int, dict[str, Any]]:
    """The number of the version a caller may see, and its spec as stored."""
    access = acl.require_dashboard(db, dashboard, principal, "view")
    if source == "draft" and access.edit:
        return dashboard.version, _version_row(db, dashboard, dashboard.version).spec
    spec = published_spec(db, dashboard)
    assert dashboard.published_version is not None
    return dashboard.published_version, spec


def spec_for(
    db: Session, settings: Settings, dashboard: Dashboard, principal: Principal, source: str
) -> dict[str, Any]:
    """The spec a caller may see. Only those who may edit can read the draft."""
    return read(db, settings, _stored_spec(db, dashboard, principal, source))


def summary(
    dashboard: Dashboard,
    owner: str | None = None,
    access: acl.DashboardAccess | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    result = {
        "id": str(dashboard.id),
        "title": title or dashboard.title,
        "version": dashboard.version,
        "publishedVersion": dashboard.published_version,
        "hasUnpublishedChanges": dashboard.published_version != dashboard.version,
        "ownerName": owner,
        "createdAt": dashboard.created_at.isoformat(),
        "updatedAt": dashboard.updated_at.isoformat(),
    }
    if access is not None:
        result["canEdit"] = access.edit
        result["access"] = access.via
        if not access.edit:
            # Viewers only know the published version; the draft is none of their business.
            result["hasUnpublishedChanges"] = False
    return result


def published_titles(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """The title of the published version of each dashboard (dashboards.title follows the draft)."""
    if not ids:
        return {}
    rows = db.execute(
        select(DashboardVersion.dashboard_id, DashboardVersion.spec["title"].astext)
        .join(Dashboard, Dashboard.id == DashboardVersion.dashboard_id)
        .where(
            DashboardVersion.dashboard_id.in_(ids),
            DashboardVersion.version == Dashboard.published_version,
        )
    ).all()
    return {dashboard_id: title for dashboard_id, title in rows if title}


def list_dashboards(db: Session, principal: Principal) -> list[dict[str, Any]]:
    visible = acl.visible_dashboards(db, principal)
    query = (
        select(Dashboard, User.display_name)
        .outerjoin(User, User.id == Dashboard.owner_id)
        .order_by(func.lower(Dashboard.title))
    )
    if visible is not None:
        query = query.where(Dashboard.id.in_(list(visible)))
    rows = db.execute(query).all()
    full = acl.DashboardAccess(True, True, True, True, "admin")
    titles = published_titles(
        db, [d.id for d, _ in rows if visible is not None and not visible[d.id].edit]
    )
    result = [
        summary(d, owner, full if visible is None else visible[d.id], titles.get(d.id))
        for d, owner in rows
    ]
    return sorted(result, key=lambda d: str(d["title"]).lower())


def detail(
    db: Session, settings: Settings, dashboard: Dashboard, principal: Principal
) -> dict[str, Any]:
    """The dashboard as this caller sees it: editors get the draft (with what to look at
    in it), others the published version."""
    access = acl.require_dashboard(db, dashboard, principal, "view")
    source = "draft" if access.edit else "published"
    owner = db.scalar(select(User.display_name).where(User.id == dashboard.owner_id))
    stored = _stored_spec(db, dashboard, principal, source)
    tables = all_models(db, settings) if access.edit else None
    spec, notes = _read(db, settings, stored, None if tables is None else lambda: tables)
    known = visuals.manifests(db, settings)
    result = {
        **summary(dashboard, owner, access, spec.get("title")),
        "source": source,
        "spec": spec,
        "packages": visuals.used_by(spec, known),
        "canPublish": access.publish,
        "canShare": access.share,
        "isOwner": access.via == "owner",
        "export": export_access.offered(db, settings, principal),
    }
    if tables is not None:
        result["warnings"] = [*notes, *checks.warnings(spec, known, tables)]
    return result


def _write_version(
    db: Session,
    dashboard: Dashboard,
    spec: dict[str, Any],
    author_type: str,
    author_id: uuid.UUID | None,
    message: str | None,
) -> None:
    dashboard.version += 1
    dashboard.title = spec["title"]
    db.add(
        DashboardVersion(
            dashboard_id=dashboard.id,
            version=dashboard.version,
            spec=spec,
            author_type=author_type,
            author_id=author_id,
            message=(message or "").strip()[:500] or None,
        )
    )


def _announce(
    dashboard: Dashboard,
    event: str,
    actor: Principal,
    author_type: str,
    *,
    message: str | None = None,
    client_id: str | None = None,
) -> None:
    """Tell open editors that the dashboard changed. Call after the commit."""
    events.hub.publish(
        events.dashboard_channel(dashboard.id),
        event,
        {
            "dashboardId": str(dashboard.id),
            "version": dashboard.version,
            "publishedVersion": dashboard.published_version,
            "authorType": author_type,
            "authorName": actor.display_name,
            "message": message,
            # Echoed so the editor that made the change can ignore its own event.
            "clientId": client_id,
        },
    )


def _checked(db: Session, settings: Settings, spec: Any, actor: Principal) -> dict[str, Any]:
    """The spec to store, as specVersion 2."""
    checked, found, _ = check(db, settings, spec, actor)
    if found:
        raise ApiError(422, "invalid_spec", "The dashboard is not valid.", found)
    result: dict[str, Any] = checked
    return result


def create(
    db: Session,
    settings: Settings,
    actor: Principal,
    *,
    title: str,
    spec: Any | None = None,
    author_type: str = "user",
    message: str | None = None,
) -> Dashboard:
    content = (
        _checked(db, settings, spec, actor) if spec is not None else specs.blank_spec(title.strip())
    )
    dashboard = Dashboard(title=content["title"], owner_id=actor.user_id, version=0)
    db.add(dashboard)
    db.flush()
    _write_version(db, dashboard, content, author_type, actor.user_id, message or "Created")
    audit.record(
        db,
        action="dashboard.created",
        actor=actor,
        actor_type=author_type,
        target_type="dashboard",
        target_id=str(dashboard.id),
        detail={"title": dashboard.title},
    )
    db.commit()
    return dashboard


def _conflict(base_version: int, current: int) -> ApiError:
    return ApiError(
        409,
        "version_conflict",
        f"The dashboard has changed since version {base_version} (it is now version "
        f"{current}). Load the latest version and apply your change again.",
        [{"path": "/baseVersion", "message": f"Current version is {current}."}],
    )


def save(
    db: Session,
    settings: Settings,
    actor: Principal,
    dashboard_id: uuid.UUID,
    spec: Any,
    *,
    base_version: int | None = None,
    message: str | None = None,
    author_type: str = "user",
    client_id: str | None = None,
) -> Dashboard:
    """Validate and store a spec as a new version (the new draft).

    A stale `base_version` is refused with 409, so two editors, or a person
    and the agent, never silently overwrite each other.
    """
    dashboard = db.scalar(select(Dashboard).where(Dashboard.id == dashboard_id).with_for_update())
    if dashboard is None:
        raise ApiError(404, "not_found", "Dashboard not found.")
    acl.require_dashboard(db, dashboard, actor, "edit")
    if base_version is not None and base_version != dashboard.version:
        raise _conflict(base_version, dashboard.version)
    checked = _checked(db, settings, spec, actor)
    acl.check_draft(db, actor, dashboard, specs.spec_datasets(checked))
    _write_version(db, dashboard, checked, author_type, actor.user_id, message)
    db.commit()
    _announce(
        dashboard, "version_created", actor, author_type, message=message, client_id=client_id
    )
    return dashboard


def patch(
    db: Session,
    settings: Settings,
    actor: Principal,
    dashboard_id: uuid.UUID,
    ops: Any,
    *,
    base_version: int,
    message: str | None = None,
    author_type: str = "agent",
    transform: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> Dashboard:
    """Apply JSON Patch operations to the draft and store the result as a new version.

    The patch is applied to `base_version`, which must be the latest version:
    a stale one is refused with 409 before anything is applied. `transform` gets
    the patched spec before it is checked (the agent tools forgive slips there).
    """
    dashboard = get(db, dashboard_id)
    acl.require_dashboard(db, dashboard, actor, "edit")
    if base_version != dashboard.version:
        raise _conflict(base_version, dashboard.version)
    current = read(db, settings, _version_row(db, dashboard, dashboard.version).spec)
    patched = patches.apply(current, ops)
    if transform is not None:
        patched = transform(patched)
    return save(
        db,
        settings,
        actor,
        dashboard_id,
        patched,
        base_version=base_version,
        message=message,
        author_type=author_type,
    )


def list_versions(db: Session, dashboard: Dashboard, principal: Principal) -> list[dict[str, Any]]:
    acl.require_dashboard(db, dashboard, principal, "edit")
    rows = db.execute(
        select(DashboardVersion, User.display_name)
        .outerjoin(User, User.id == DashboardVersion.author_id)
        .where(DashboardVersion.dashboard_id == dashboard.id)
        .order_by(DashboardVersion.version.desc())
        .limit(200)
    ).all()
    return [
        {
            "version": v.version,
            "authorType": v.author_type,
            "authorName": name
            or {"system": "System", "agent": "Assistant"}.get(v.author_type, "Deleted user"),
            "message": v.message,
            "createdAt": v.created_at.isoformat(),
            "current": v.version == dashboard.version,
            "published": v.version == dashboard.published_version,
        }
        for v, name in rows
    ]


def get_version(
    db: Session, settings: Settings, dashboard: Dashboard, number: int, principal: Principal
) -> dict[str, Any]:
    acl.require_dashboard(db, dashboard, principal, "edit")
    spec = read(db, settings, _version_row(db, dashboard, number).spec)
    packages = visuals.used_by(spec, visuals.manifests(db, settings))
    return {"version": number, "spec": spec, "packages": packages}


def restore(
    db: Session,
    settings: Settings,
    actor: Principal,
    dashboard: Dashboard,
    number: int,
    *,
    author_type: str = "user",
    client_id: str | None = None,
) -> Dashboard:
    acl.require_dashboard(db, dashboard, actor, "edit")
    old = _version_row(db, dashboard, number).spec
    return save(
        db,
        settings,
        actor,
        dashboard.id,
        old,
        message=f"Restored version {number}",
        author_type=author_type,
        client_id=client_id,
    )


def publish(
    db: Session,
    actor: Principal,
    dashboard: Dashboard,
    number: int | None,
    *,
    author_type: str = "user",
    client_id: str | None = None,
) -> Dashboard:
    acl.require_dashboard(db, dashboard, actor, "publish")
    target = number if number is not None else dashboard.version
    _version_row(db, dashboard, target)
    acl.check_publish(db, actor, dashboard, target)
    dashboard.published_version = target
    audit.record(
        db,
        action="dashboard.published",
        actor=actor,
        actor_type=author_type,
        target_type="dashboard",
        target_id=str(dashboard.id),
        detail={"title": dashboard.title, "version": target},
    )
    db.commit()
    _announce(dashboard, "published", actor, author_type, client_id=client_id)
    return dashboard


def unpublish(db: Session, actor: Principal, dashboard: Dashboard) -> Dashboard:
    acl.require_dashboard(db, dashboard, actor, "publish")
    dashboard.published_version = None
    audit.record(
        db,
        action="dashboard.unpublished",
        actor=actor,
        target_type="dashboard",
        target_id=str(dashboard.id),
        detail={"title": dashboard.title},
    )
    db.commit()
    return dashboard


def delete(db: Session, actor: Principal, dashboard: Dashboard) -> None:
    access = acl.require_dashboard(db, dashboard, actor, "edit")
    if access.via not in ("admin", "owner"):
        raise ApiError(403, "forbidden", "Only the owner or an admin can delete this dashboard.")
    audit.record(
        db,
        action="dashboard.deleted",
        actor=actor,
        target_type="dashboard",
        target_id=str(dashboard.id),
        detail={"title": dashboard.title},
    )
    schedules.forget(db, dashboard.id)  # its emailed snapshots
    db.delete(dashboard)
    db.commit()


# ---- data -------------------------------------------------------------------------


def _resolve_spec(
    db: Session,
    settings: Settings,
    principal: Principal,
    dashboard: Dashboard,
    source: str,
    inline: Any | None,
) -> tuple[dict[str, Any], acl.DashboardAccess]:
    """Which spec a data request runs against (as stored: `data_for_spec` and the
    others here read it as specVersion 2), and the caller's access.

    "inline" lets the editor preview unsaved changes: only those who may edit
    can send one, it is checked for structure (the compiler reports anything
    else), and it may only read datasets the caller may use.
    """
    access = acl.require_dashboard(db, dashboard, principal, "view")
    if source != "inline":
        return _stored_spec(db, dashboard, principal, source), access
    if not access.edit:
        raise ApiError(403, "forbidden", "Only editors can preview unsaved changes.")
    acl.require_datasets(db, principal, spec_datasets(_well_formed(settings, inline)))
    assert inline is not None  # well formed
    return inline, access


def viewer_context(
    db: Session, principal: Principal, view_as: Mapping[str, Any] | None
) -> UserContext:
    """Who row-level security sees: the caller, or (for an admin) "View as"."""
    return queries.user_context(principal, view_as, db=db)


def item_data(
    db: Session,
    settings: Settings,
    runtime: QueryRuntime,
    principal: Principal,
    dashboard: Dashboard,
    *,
    item_id: str,
    source: str,
    inline_spec: Any | None,
    state: Mapping[str, Any] | None,
    view_as: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Rows for one dashboard item, derived from its bindings and the filter state."""
    spec, access = _resolve_spec(db, settings, principal, dashboard, source, inline_spec)
    user = viewer_context(db, principal, view_as)
    return data_for_spec(
        db, settings, runtime, spec, item_id, state, user=user, include_query=access.edit
    )


def data_for_spec(
    db: Session,
    settings: Settings,
    runtime: QueryRuntime,
    spec: Mapping[str, Any],
    item_id: str,
    state: Mapping[str, Any] | None,
    *,
    user: UserContext,
    include_query: bool,
    today: date | None = None,
    scan: Scan | None = None,
    known: Mapping[str, Manifest] | None = None,
    opened: Opened | None = None,
) -> dict[str, Any]:
    """Rows for one item of an already authorised spec, as `user` may see them.

    `today` fixes the day relative dates count from, and `scan` how each dataset is
    read for the user; the upgrade check (services.results_digest) sets both. With a
    selection the item highlights, `highlight` has the rows of the selected part. `known`
    has the visuals there are, when they are not just those installed (the playground), and
    `opened` the workspace, when it is open already (an export, which asks for every item)."""
    known = known if known is not None else visuals.manifests(db, settings)
    state = interactions.view_state(state)
    if state["cross"]:
        # A dashboard answers its own questions only: a cross-filter must be on a
        # field the dashboard uses, not any field its datasets can reach.
        allowed = specs.spec_fields(spec)
        state["cross"] = [c for c in state["cross"] if c["field"] in allowed]
    item = next((i for i in spec["items"] if i["id"] == item_id), None)
    if item is None:
        raise ApiError(404, "not_found", f"The dashboard has no item with the id {item_id!r}.")
    if slicers.is_slicer(item):
        raise ApiError(422, "invalid_request", f"{item_id!r} is a slicer. Ask for its values.")
    manifest = manifest_of(item, known)
    if manifest is None:
        version = f" {item['visualVersion']}" if "visualVersion" in item else ""
        raise ApiError(
            422, "invalid_spec", f"The visual {item['visual']!r}{version} is not installed."
        )

    bound = [table_of(ref) for ref, _ in bound_fields(item)]
    if not manifest["roles"] or not bound:
        return {"itemId": item_id, "empty": True}
    workspace, tables, spec = opened or open_spec(db, settings, spec, known)
    _require_tables(workspace, [item["dataset"]] if "dataset" in item else bound)
    query, part = specs.item_queries(
        spec, item, manifest, tables, state, calendar=settings.calendar
    )
    if query is None:
        return {"itemId": item_id, "empty": True}
    queries.check_query(settings, query)
    _, body = queries.execute(settings, runtime, workspace, user, query, today=today, scan=scan)
    body["itemId"] = item_id
    if part is not None:
        queries.check_query(settings, part)
        _, picked = queries.execute(
            settings, runtime, workspace, user, part, today=today, scan=scan
        )
        body["highlight"] = {"rows": picked["rows"], "truncated": picked["truncated"]}

    # An option of the KPI card. An imported visual may have one of this name too.
    mode = None if "package" in manifest else (item.get("config") or {}).get("comparison")
    if mode and mode != "none":
        compared = specs.comparison_query(query, mode, settings.calendar, today or settings.today())
        if compared is not None:
            _, previous = queries.execute(
                settings, runtime, workspace, user, compared[0], today=today, scan=scan
            )
            body["comparison"] = {"mode": mode, "range": compared[1], "rows": previous["rows"]}
    if include_query:
        body["query"] = query
    else:
        # Which snapshot answered is internal; viewers and share links do not need it.
        body.pop("snapshots", None)
    return body


def open_spec(
    db: Session, settings: Settings, spec: Mapping[str, Any], known: Mapping[str, Manifest]
) -> Opened:
    """The workspace, its tables, and a spec (as stored or as sent) as specVersion 2."""
    workspace = queries.load_workspace(db, settings)
    db.rollback()
    tables = tables_of(workspace)
    new, _ = upgrades.upgrade(spec, known, lambda: tables, lambda _: True)
    return workspace, tables, new


def preview_visual(
    db: Session,
    settings: Settings,
    runtime: QueryRuntime,
    principal: Principal,
    manifest: Manifest,
    *,
    dataset: str | None,
    bindings: Mapping[str, Any],
    limit: int | None,
) -> dict[str, Any]:
    """The rows an imported visual would get on a dashboard with these fields: as its
    tile's, from a dashboard of one tile that is not stored."""
    item = {
        "id": "preview",
        "visual": manifest["id"],
        "visualVersion": manifest["version"],
        "position": {"x": 0, "y": 0, "w": 1, "h": 1},
        "bindings": dict(bindings),
        **({"dataset": dataset} if dataset is not None else {}),
        **({"limit": limit} if limit is not None else {}),
    }
    spec = {**specs.blank_spec("Preview"), "items": [item]}
    known = {**visuals.manifests(db, settings), f"{manifest['id']}@{manifest['version']}": manifest}
    tables = all_models(db, settings, principal)
    found = specs.validate(settings.spec_dir, spec, known, tables, settings.calendar)
    if found:
        raise ApiError(422, "invalid_spec", "The visual cannot be shown with these fields.", found)
    user = viewer_context(db, principal, None)
    return data_for_spec(
        db, settings, runtime, spec, "preview", None, user=user, include_query=False, known=known
    )


def _require_tables(workspace: Workspace, names: Sequence[str]) -> None:
    """409 for a table with no data yet."""
    for name in names:
        if name not in workspace.sources:
            raise ApiError(409, "no_data", f"Dataset {name!r} has no data yet. Refresh it first.")


def filter_options(
    db: Session,
    settings: Settings,
    runtime: QueryRuntime,
    principal: Principal,
    dashboard: Dashboard,
    *,
    filter_id: str,
    source: str,
    inline_spec: Any | None,
    search: str | None,
    view_as: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Distinct values for a select or multiSelect filter, with RLS applied."""
    spec, _ = _resolve_spec(db, settings, principal, dashboard, source, inline_spec)
    user = viewer_context(db, principal, view_as)
    return options_for_spec(db, settings, runtime, spec, filter_id, search, user=user)


def options_for_spec(
    db: Session,
    settings: Settings,
    runtime: QueryRuntime,
    spec: Mapping[str, Any],
    filter_id: str,
    search: str | None,
    *,
    user: UserContext,
    opened: Opened | None = None,
) -> dict[str, Any]:
    control = next((f for f in spec.get("filters") or [] if f["id"] == filter_id), None)
    if control is None:
        raise ApiError(404, "not_found", f"The dashboard has no filter with the id {filter_id!r}.")
    field = control["field"]
    dataset = field.partition(".")[0]
    query: dict[str, Any] = {
        "dataset": dataset,
        "dimensions": [field],
        "sort": [{"field": field, "dir": "asc"}],
        "limit": MAX_FILTER_OPTIONS,
    }
    if search:
        query["filters"] = [{"field": field, "op": "contains", "values": [search[:200]]}]
    if opened is not None:
        workspace = opened[0]
    else:
        workspace = queries.load_workspace(db, settings)
        db.rollback()
    if dataset not in workspace.sources:
        return {"values": [], "truncated": False}
    queries.check_query(settings, query)
    _, body = queries.execute(settings, runtime, workspace, user, query)
    values = [row[0] for row in body["rows"] if row[0] is not None]
    return {"values": values, "truncated": body["truncated"]}


def slicer_options(
    db: Session,
    settings: Settings,
    runtime: QueryRuntime,
    principal: Principal,
    dashboard: Dashboard,
    *,
    slicer_id: str,
    source: str,
    inline_spec: Any | None,
    state: Mapping[str, Any] | None,
    path: Sequence[Any] = (),
    search: str | None = None,
    view_as: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """What a slicer offers the caller, with row-level security applied."""
    spec, _ = _resolve_spec(db, settings, principal, dashboard, source, inline_spec)
    user = viewer_context(db, principal, view_as)
    return slicer_options_for_spec(
        db, settings, runtime, spec, slicer_id, state, path=path, search=search, user=user
    )


def slicer_options_for_spec(
    db: Session,
    settings: Settings,
    runtime: QueryRuntime,
    spec: Mapping[str, Any],
    slicer_id: str,
    state: Mapping[str, Any] | None,
    *,
    path: Sequence[Any] = (),
    search: str | None = None,
    user: UserContext,
    opened: Opened | None = None,
) -> dict[str, Any]:
    """What a slicer of an already authorised spec offers, narrowed by the filter bar and
    the other slicers that filter it: the values of its field (in a hierarchy, those
    below `path`), or for a between or date slicer the lowest and the highest."""
    slicer = next((i for i in slicers.slicers(spec) if i["id"] == slicer_id), None)
    if slicer is None:
        raise ApiError(404, "not_found", f"The dashboard has no slicer with the id {slicer_id!r}.")
    fields = slicers.levels(slicer)
    if not fields:
        return {"kind": "values", "values": [], "truncated": False, "empty": True}
    if len(path) >= len(fields):
        raise ApiError(422, "invalid_request", f"{slicer_id!r} has no level below this one.")
    state = interactions.view_state(state)
    workspace, tables, spec = opened or open_spec(
        db, settings, spec, visuals.manifests(db, settings)
    )
    _require_tables(workspace, [table_of(level.field) for level in fields])
    if not item_bases(slicer, tables) or any(tables.dimension(f.field) is None for f in fields):
        names = ", ".join(dict.fromkeys(level.field for level in fields))
        raise ApiError(422, "invalid_spec", f"The model has no values of {names} to choose from.")

    def run(query: dict[str, Any]) -> dict[str, Any]:
        queries.check_query(settings, query)
        return queries.execute(settings, runtime, workspace, user, query)[1]

    if slicers.options(slicer)["type"] in ("between", "date"):
        ends = [
            run(query)
            for query in specs.bounds_queries(spec, slicer, tables, state, settings.calendar)
        ]
        low, high = (_bound(body["rows"]) for body in ends)
        return {"kind": "bounds", "min": low, "max": high, **_about(ends[0])}
    body = run(
        specs.values_query(
            spec, slicer, tables, state, settings.calendar,
            path=path, search=search, limit=MAX_FILTER_OPTIONS,
        )
    )  # fmt: skip
    values = list(dict.fromkeys(row[0] for row in body["rows"]))  # blank and NaN are one
    found = {"kind": "values", "values": values, "truncated": body["truncated"], **_about(body)}
    if search:  # when it could not (dates, numbers), the browser looks through their labels
        found["searched"] = bool(slicers.text_levels(slicer, len(path), tables))
    return found


def _bound(rows: Sequence[Sequence[Any]]) -> Any:
    value = rows[0][0] if rows else None
    return value[:10] if isinstance(value, str) else value  # a day, without its time


def _about(body: Mapping[str, Any]) -> dict[str, Any]:
    column = body["columns"][0]
    about = {"label": column.get("label"), "rlsBypassed": body["rlsBypassed"]}
    return {**about, "grain": column["grain"]} if column.get("grain") else about
