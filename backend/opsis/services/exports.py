"""Dashboards as files: who may take one out of Opsis, and making it (ADR-035, ADR-044).

A file escapes every control there is: whoever has it can read all that is in it. So
before one is made:

- the person needs the capability `dashboards:export` (`services/grants.py`), and must be
  signed in themselves: no access token, no share link, no "view as";
- data of a restricted dataset goes only to its owner or an admin. That is checked for
  what the dashboard names, and again for every table its queries join on the way (but not
  for one that only a rule of row-level security looks at: nothing of it is in the file);
- an audit row is written before the file leaves.

Everything in a file is read as the person who exports, through the same queries as the
dashboard on their screen: their row-level security is in it, and nothing they could not
see. No copy is kept.
"""

from __future__ import annotations

import secrets
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from opsis import __version__
from opsis.auth.principal import Principal
from opsis.branding import load_branding
from opsis.dashboards import slicers
from opsis.dashboards.manifests import Manifest
from opsis.db.models import Connection, Dashboard, Dataset, Snapshot
from opsis.errors import ApiError
from opsis.exports import build, pack, page, renderer
from opsis.exports.plan import Keep, Plan, Planner
from opsis.query.engine import CompiledQuery, QueryError, QueryResult, QueryTimeoutError
from opsis.semantic.compiler import UserContext, Workspace
from opsis.semantic.cube import Reader
from opsis.services import access as acl
from opsis.services import audit, dashboards, export_access, visuals
from opsis.services import query as queries
from opsis.services.query import QueryRuntime
from opsis.settings import Settings

MEGABYTE = 1_000_000
AT_ONCE = 2  # files being made in this process
IN_LINE = 10  # with those that wait for their turn: each takes one of the server's threads
WAIT_SECONDS = 30.0
MEDIA_TYPES = {"html": "text/html; charset=utf-8", "pdf": "application/pdf", "png": "image/png"}
# What a tile's answer has that a file does not: how and from what it was made.
INSIDE = ("query", "snapshots", "elapsedMs", "cacheHit", "itemId", "rlsBypassed")

_making = threading.BoundedSemaphore(AT_ONCE)
_line = threading.BoundedSemaphore(IN_LINE)


@dataclass(frozen=True)
class Asked:
    """What a person asks for in the Export dialog."""

    format: str  # html, pdf or png
    source: str  # draft or published
    state: Mapping[str, Any] = field(default_factory=dict)
    keep: Keep = Keep()
    phone: bool = False  # a PDF or PNG of the phone layout
    page: str | None = None  # of a PNG


@dataclass
class File:
    name: str
    media_type: str
    content: bytes


@dataclass
class _Made:
    """A dashboard as the person sees it, and all that its file needs."""

    version: int
    title: str
    plan: Plan
    data: build.Data
    answers: dict[str, dict[str, Any]]
    tables: set[str]  # that were read
    bypassed: bool  # a rule of row-level security does not apply to this person
    content: bytes

    @property
    def rows(self) -> int:
        if self.data.cubes:
            return self.data.rows
        return sum(len(answer.get("rows") or []) for answer in self.answers["tile"].values())


# ---- who may export, and how many at once --------------------------------------------


def _check_allowed(db: Session, settings: Settings, principal: Principal, asked: Asked) -> None:
    if not export_access.may_export(db, principal):
        raise ApiError(
            403,
            "forbidden",
            "You may not export dashboards. An admin can allow it, on the Users page.",
        )
    if asked.format == "html" and not export_access.interactive_on(db):
        raise ApiError(403, "forbidden", "An admin has switched interactive exports off.")
    if asked.format != "html" and not settings.feature_static_export:
        raise ApiError(404, "not_found", "This server does not make PDF or PNG files.")


@contextmanager
def _turn(db: Session) -> Iterator[None]:
    """One of the few files that may be made at once: each can take much memory. Only a few
    wait for that, and without a connection to the database, so everything else goes on."""
    busy = ApiError(503, "busy", "Other files are being made. Try again in a minute.")
    db.commit()  # gives the connection back
    if not _line.acquire(blocking=False):
        raise busy
    try:
        if not _making.acquire(timeout=WAIT_SECONDS):
            raise busy
        try:
            yield
        finally:
            _making.release()
    finally:
        _line.release()


# ---- what the routes call ------------------------------------------------------------


def estimate(
    db: Session,
    settings: Settings,
    runtime: QueryRuntime,
    principal: Principal,
    dashboard: Dashboard,
    asked: Asked,
) -> dict[str, Any]:
    """What an interactive file would take and have in it. It is measured, not guessed: the
    file is made, and not sent."""
    _check_allowed(db, settings, principal, asked)
    with _turn(db):
        made = _make(db, settings, runtime, principal, dashboard, asked)
    cap = export_access.cap_mb(db, settings) * MEGABYTE
    found = build.sizes(made.plan, made.data)
    parts = [
        {"kind": part.kind, "id": part.id, "still": part.still, **found[part.kind, part.id]}
        for part in made.plan.parts
    ]
    return {
        "bytes": len(made.content),
        "capBytes": cap,
        "over": _over(made, cap),
        "rows": made.rows,
        "parts": sorted(parts, key=lambda part: (-part["bytes"], part["kind"], part["id"])),
        "approximate": sorted(made.data.sketched),
        "rlsBypassed": made.bypassed,
    }


def export(
    db: Session,
    settings: Settings,
    runtime: QueryRuntime,
    principal: Principal,
    dashboard: Dashboard,
    asked: Asked,
) -> File:
    """The file itself. Writes the audit row: a file nobody knows of must not leave."""
    _check_allowed(db, settings, principal, asked)
    cap = export_access.cap_mb(db, settings) * MEGABYTE
    with _turn(db):
        made = _make(db, settings, runtime, principal, dashboard, asked)
        if asked.format == "html" and _over(made, cap):
            raise ApiError(
                422,
                "export_too_big",
                f"The file would be larger than {cap // MEGABYTE} MB, which is the most an export "
                "may be here. Keep a filter or a tile as it is now to make it smaller.",
            )
        content = made.content
        if asked.format != "html":
            db.commit()  # gives the connection back: this can take a minute
            content = renderer.render(settings, content, form=asked.format, phone=asked.phone)
    audit.record(
        db,
        action="dashboard.exported",
        actor=principal,
        target_type="dashboard",
        target_id=str(dashboard.id),
        detail={
            "title": made.title,
            "version": made.version,
            "source": "published" if made.version == dashboard.published_version else "draft",
            "format": asked.format,
            "layout": "phone" if asked.phone else "desktop",
            "rows": made.rows,
            "bytes": len(content),
            "datasets": sorted(made.tables),
            "rlsBypassed": made.bypassed,
            "kept": {
                "filters": sorted(asked.keep.controls),
                "slicers": sorted(asked.keep.slicers),
                "items": sorted(asked.keep.items),
            },
        },
    )
    db.commit()
    day = settings.today().isoformat()
    return File(
        f"{_plain_name(made.title)} {day}.{asked.format}", MEDIA_TYPES[asked.format], content
    )


def _over(made: _Made, cap: int) -> bool:
    return len(made.content) > cap or any(cube.more for cube in made.data.cubes)


def _plain_name(title: str) -> str:
    """A title as the name of a file, on any computer."""
    kept = "".join(c if c.isalnum() or c in " -_()&'" else " " for c in title)
    return " ".join(kept.split())[:80].strip() or "Dashboard"


# ---- making it -----------------------------------------------------------------------


def _make(
    db: Session,
    settings: Settings,
    runtime: QueryRuntime,
    principal: Principal,
    dashboard: Dashboard,
    asked: Asked,
) -> _Made:
    version, stored = dashboards.version_seen(db, dashboard, principal, asked.source)
    known = visuals.manifests(db, settings)
    opened = dashboards.open_spec(db, settings, stored, known)
    workspace, tables, spec = opened
    acl.check_export(db, principal, dashboards.spec_datasets(spec))
    user = queries.user_context(principal, None, db=db)
    reader = Reader(
        workspace,
        user,
        settings.calendar,
        settings.today(),
        secrets.token_hex(16),
        settings.query_timeout_seconds,
        build.MAX_ROWS,
    )
    planner = Planner(spec, known, tables, reader, asked.keep, settings.query_max_rows)
    plan = planner.plan(asked.state)
    data = build.Data([], pack.Lists())
    if asked.format == "html":
        data = build.build(plan, reader, _runner(settings, runtime))
    answers, read, bypassed = _answers(db, settings, runtime, plan, user, known, opened)
    read |= data.tables()
    acl.check_export(db, principal, read)  # also what the model joined on the way
    bypassed = bypassed or any(made.cube.query.rls_bypassed for made in data.cubes)
    content = _file(db, settings, principal, version, plan, data, answers, known, workspace, asked)
    return _Made(version, str(spec["title"]), plan, data, answers, read, bypassed, content)


def _runner(settings: Settings, runtime: QueryRuntime) -> Callable[[CompiledQuery], QueryResult]:
    def run(compiled: CompiledQuery) -> QueryResult:
        try:
            return runtime.execute(compiled, settings.query_timeout_seconds, keep=False)
        except QueryTimeoutError as exc:
            raise ApiError(
                408, "query_timeout", f"The data of this dashboard took too long to read. {exc}"
            ) from exc
        except QueryError as exc:
            reason = str(exc).splitlines()[0][:300]
            raise ApiError(400, "query_failed", f"The data could not be read: {reason}") from exc

    return run


def _answers(
    db: Session,
    settings: Settings,
    runtime: QueryRuntime,
    plan: Plan,
    user: UserContext,
    known: Mapping[str, Manifest],
    opened: dashboards.Opened,
) -> tuple[dict[str, dict[str, Any]], set[str], bool]:
    """What the person sees now: the answers the dashboard on their screen got, its
    messages included. Also the tables they came from, and whether a rule was passed over."""
    found: dict[str, dict[str, Any]] = {"tile": {}, "slicer": {}, "control": {}}
    read: set[str] = set()
    bypassed = False
    for part in plan.parts:
        if part.kind != "tile" and part.still in ("empty", "kept"):
            continue  # nothing to list, or nobody may choose: the other values stay here
        try:
            if part.kind == "tile":
                answer = dashboards.data_for_spec(
                    db, settings, runtime, plan.spec, part.id, plan.state,
                    user=user, include_query=True, known=known, opened=opened,
                )  # fmt: skip
            elif part.kind == "slicer":
                answer = dashboards.slicer_options_for_spec(
                    db, settings, runtime, plan.spec, part.id, plan.state, user=user, opened=opened
                )
            else:
                answer = dashboards.options_for_spec(
                    db, settings, runtime, plan.spec, part.id, None, user=user, opened=opened
                )
        except ApiError as exc:
            answer = {
                "error": {
                    "status": exc.status,
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                }
            }
        read |= set(answer.get("snapshots") or {})
        bypassed = bypassed or bool(answer.get("rlsBypassed"))
        found[part.kind][part.id] = {k: v for k, v in answer.items() if k not in INSIDE}
    return found, read, bypassed


def _file(
    db: Session,
    settings: Settings,
    principal: Principal,
    version: int,
    plan: Plan,
    data: build.Data,
    answers: Mapping[str, Any],
    known: Mapping[str, Manifest],
    workspace: Workspace,
    asked: Asked,
) -> bytes:
    used = visuals.used_by(plan.spec, known)
    frames = _frames(db, settings, used)
    now = datetime.now(ZoneInfo(settings.workspace_timezone))
    model = build.model(
        plan,
        data,
        answers,
        # Their pages are in the file, and not at an address.
        packages=[{**one, "package": {**one["package"], "frame": ""}} for one in used],
        as_at=_as_at(plan, data, answers, _ages(db, workspace)),
    )
    contents = {
        "about": {
            "by": principal.display_name or principal.email,
            "at": now.isoformat(timespec="minutes"),
            "today": settings.today().isoformat(),
            "version": version,
            "opsis": __version__,
            "branding": load_branding(settings),
            "calendar": {
                "timezone": settings.workspace_timezone,
                "weekStart": settings.week_start,
                "fiscalYearStartMonth": settings.fiscal_year_start_month,
                "fiscalYearLabel": settings.fiscal_year_label,
            },
        },
        "view": {
            "interactive": asked.format == "html",
            "layout": "phone" if asked.phone else "desktop",
            "page": asked.page,
            "pages": "one" if asked.format == "png" else "all",
        },
        "model": pack.text(pack.packed_json(model)),
        "frames": frames,
        **data.file(),
    }
    title = str(plan.spec["title"])
    return page.render(page.read_viewer(settings.offline_dir), title, contents, frames=bool(frames))


def _frames(db: Session, settings: Settings, used: list[Manifest]) -> dict[str, str]:
    """The page of each imported visual the dashboard uses, by `id@version`."""
    found = {}
    for manifest in used:
        if not manifest["package"]["enabled"]:
            continue
        row = visuals.installed(db, manifest["id"], manifest["version"])
        content, _ = visuals.page(db, settings, row)
        found[f"{manifest['id']}@{manifest['version']}"] = pack.text(content)
    return found


# ---- how old the data is -------------------------------------------------------------


def _as_at(
    plan: Plan, data: build.Data, answers: Mapping[str, Any], ages: Mapping[str, datetime]
) -> dict[str, str]:
    """For each tile, the oldest refresh of the tables it reads."""
    found = {}
    for part in plan.parts:
        if part.kind != "tile":
            continue
        read = (
            {t.alias for number in part.cubes for t in data.cubes[number].cube.query.tables}
            if data.cubes
            else set()
        )
        read |= _named(plan.spec, part.id)
        old = [ages[name] for name in read if name in ages]
        if old and not answers["tile"].get(part.id, {}).get("empty"):
            found[part.id] = min(old).isoformat(timespec="minutes")
    return found


def _named(spec: Mapping[str, Any], item_id: str) -> set[str]:
    items = [
        item for item in spec["items"] if item["id"] == item_id and not slicers.is_slicer(item)
    ]
    return dashboards.spec_datasets({"items": items})


def _ages(db: Session, workspace: Workspace) -> dict[str, datetime]:
    """When the data of each table was read from its source. A transform is as old as the
    oldest data it was built from. A table of dates holds no data, so it has no age."""
    rows = db.execute(
        select(Dataset.name, Snapshot, Connection.connector_id)
        .join(Snapshot, Snapshot.id == Dataset.current_snapshot_id)
        .outerjoin(Connection, Connection.id == Dataset.connection_id)
        .where(Dataset.name.in_(list(workspace.sources)))
    ).all()
    known: dict[str, datetime | None] = {}

    def made(snapshot: Snapshot, depth: int = 0) -> datetime:
        key = str(snapshot.id)
        if known.get(key) is None:
            found = [snapshot.created_at]
            inputs = (snapshot.provenance or {}).get("inputs") or {}
            for about in inputs.values() if depth < 20 else []:
                before = (
                    db.get(Snapshot, uuid.UUID(str(about["snapshot"])))
                    if about.get("snapshot")
                    else None
                )
                if before is not None and not _is_dates(db, before):
                    found.append(made(before, depth + 1))
            # Built on old data: what it was built from counts, not the build.
            known[key] = min(found)
        return known[key] or snapshot.created_at

    return {
        name: made(snapshot).astimezone(UTC)
        for name, snapshot, connector in rows
        if connector != "date"
    }


def _is_dates(db: Session, snapshot: Snapshot) -> bool:
    connector = db.scalar(
        select(Connection.connector_id)
        .join(Dataset, Dataset.connection_id == Connection.id)
        .where(Dataset.id == snapshot.dataset_id)
    )
    return connector == "date"
