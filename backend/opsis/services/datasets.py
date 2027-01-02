"""Datasets: creation from a stream, refresh jobs, preview and deletion."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.dialects.postgresql import array, distinct_on
from sqlalchemy.orm import Session

from opsis.auth.principal import Principal
from opsis.connectors.base import RefreshMode, StreamSpec
from opsis.connectors.convert import OVERRIDE_TYPES, check_format
from opsis.db.models import Connection, Dataset, Job, Snapshot
from opsis.errors import ApiError
from opsis.jobs import queue
from opsis.services import audit, column_changes, connections, raw_data, schedules
from opsis.settings import Settings
from opsis.storage import raw, snapshots

NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")  # same as spec identifier
REFRESH_JOB = "dataset.refresh"
BUILD_JOB = "transform.build"  # opsis.services.transforms
SCRIPT_JOB = "script.run"  # opsis.services.scripts
MAX_PREVIEW_ROWS = 1000


def suggest_name(stream: str) -> str:
    """A valid dataset identifier from a table or sheet name."""
    base = re.sub(r"[^a-z0-9]+", "_", stream.split(".")[-1].lower()).strip("_") or "dataset"
    if base[0].isdigit():
        base = f"t_{base}"
    return base[:63]


def script_of(db: Session, dataset: Dataset) -> Connection | None:
    """The script that fills this dataset, if one does (services/scripts.py)."""
    found = db.get(Connection, dataset.connection_id) if dataset.connection_id else None
    return found if found is not None and found.connector_id == connections.SCRIPT else None


def jobs_of(dataset_ids: list[str]) -> ColumnElement[bool]:
    """Jobs that refresh or build one of these datasets. A script's run may fill several."""
    return or_(
        Job.payload["dataset_id"].astext.in_(dataset_ids),
        Job.payload["dataset_ids"].has_any(array(dataset_ids)),
    )


def is_loading(db: Session, dataset: Dataset, *, waiting: bool = True) -> bool:
    """Whether a refresh of the dataset (or a run of its script) is at work, or waits to be."""
    script = script_of(db, dataset)
    keys = [f"dataset:{dataset.id}", *([f"script:{script.id}"] if script is not None else [])]
    statuses = queue.ACTIVE if waiting else ("running",)
    return bool(
        db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.dedupe_key.in_(keys), Job.status.in_(statuses))
        )
    )


def of_connection(db: Session, connection: Connection) -> list[Dataset]:
    found = select(Dataset).where(Dataset.connection_id == connection.id).order_by(Dataset.name)
    return list(db.scalars(found))


def get(db: Session, dataset_id: uuid.UUID) -> Dataset:
    dataset = db.get(Dataset, dataset_id)
    if dataset is None:
        raise ApiError(404, "not_found", "Dataset not found.")
    return dataset


def hide_samples(report: dict[str, Any]) -> dict[str, Any]:
    """A refresh report without the raw sample values, which are the source's data."""
    emptied = [{**e, "samples": [], "samplesHidden": True} for e in report.get("emptied", [])]
    return {**report, "emptied": emptied}


def samples_hidden_from(
    db: Session, settings: Settings, principal: Principal, dataset_ids: set[str]
) -> set[str]:
    """Which of these datasets (ids as text) show `principal` their refresh reports
    without sample values: restricted datasets they may not use, and datasets where
    row-level security hides rows from them (a sample could come from such a row)."""
    blocked, limited = rows_hidden_from(db, settings, principal, dataset_ids)
    return blocked | limited


def rows_hidden_from(
    db: Session, settings: Settings, principal: Principal, dataset_ids: set[str]
) -> tuple[set[str], set[str]]:
    """Of these datasets (ids as text): those `principal` may not use at all, and
    those where row-level security hides some rows from them."""
    from opsis.services import access
    from opsis.services import query as queries  # avoids an import cycle

    wanted = []
    for value in dataset_ids:
        try:
            wanted.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    if not wanted:
        return set(), set()
    names = {
        str(i): n
        for i, n in db.execute(select(Dataset.id, Dataset.name).where(Dataset.id.in_(wanted)))
    }
    blocked = access.blocked_datasets(db, principal)
    user = queries.user_context(principal, None)
    workspace = queries.load_workspace(db, settings)
    limited = {
        name
        for name in set(names.values()) - blocked
        if name in workspace.sources
        and queries.rls_applies(workspace, workspace.sources[name], user)
    }
    return (
        {i for i, name in names.items() if name in blocked},
        {i for i, name in names.items() if name in limited},
    )


def _quality(result: Any, *, brief: bool, hidden: bool) -> Any:
    report = result.get("dataQuality") if isinstance(result, dict) else None
    if not isinstance(report, dict):
        return result
    if brief:  # lists: the count alone
        return {**result, "dataQuality": {"emptiedValues": report.get("emptiedValues", 0)}}
    return {**result, "dataQuality": hide_samples(report)} if hidden else result


BUILD_HIDDEN = (
    "The details are hidden: they could quote a value from rows you may not see. Someone "
    "who may see all of the rows the transform reads can read them."
)


def _build_result(result: Any, *, hidden: bool, blocked: bool) -> Any:
    """A build's result. A failure's message can quote a value from a row: shown only
    to people who may see every row it read. A transform someone may not use shows
    them nothing of its steps."""
    failure = result.get("failure") if isinstance(result, dict) else None
    if not isinstance(failure, dict):
        return result
    if blocked:
        kept = {k: failure.get(k) for k in ("kind", "title", "dataFree")}
        return {**result, "failure": {**kept, "hidden": True, "message": BUILD_HIDDEN}}
    if hidden and not failure.get("dataFree"):
        return {
            **result,
            "failure": {**failure, "hidden": True, "message": BUILD_HIDDEN, "line": None},
        }
    return result


def _script_result(result: Any, *, blocked: set[str] | None, dataset_id: str | None) -> Any:
    """What a script's run loaded: only the datasets that the caller may use, or one of them."""
    if not isinstance(result, dict):
        return None
    tables = [t for t in result.get("tables") or [] if t.get("datasetId") not in (blocked or set())]
    if dataset_id is not None:
        found: dict[str, Any] = next((t for t in tables if t.get("datasetId") == dataset_id), {})
        return {**found, "seconds": result.get("seconds")}
    return {"tables": tables, "seconds": result.get("seconds")}


def job_dict(
    job: Job,
    *,
    hidden: set[str] | None = None,
    brief: bool = False,
    blocked: set[str] | None = None,
    dataset_id: str | None = None,
) -> dict[str, Any]:
    """A job for the API. A refresh's result holds its data quality report: only
    its count when `brief`, and without sample values for the datasets in `hidden`
    (see samples_hidden_from). A build's failure is shown in full only to people who
    may see every row of the transform and its inputs; when the caller does not say
    who is looking (`hidden` None), as if they may not. `dataset_id` is for a script's
    run, which fills several: the one that is asked about."""
    script = job.type == SCRIPT_JOB
    dataset_id = dataset_id if script else job.payload.get("dataset_id")
    decided = hidden is not None
    hidden = hidden or set()
    result = _quality(job.result, brief=brief, hidden=dataset_id in hidden)
    if job.type == BUILD_JOB and isinstance(job.result, dict):
        involved = {str(dataset_id), *(str(i) for i in job.result.get("inputIds") or [])}
        result = _build_result(
            result,
            hidden=bool(involved & hidden) or not decided,
            blocked=bool(involved & (blocked or set())),
        )
    if script:
        result = _script_result(job.result, blocked=blocked, dataset_id=dataset_id)
    return {
        "id": str(job.id),
        "type": job.type,
        "status": job.status,
        "datasetId": dataset_id,
        "scriptId": job.payload.get("script_id") if script else None,
        "script": job.payload.get("script") if script else None,
        "full": bool(job.payload.get("full") or job.payload.get("fromStart")),
        "fromRaw": bool(job.payload.get("fromRaw")),
        "restored": bool(job.payload.get("restore")),
        "attempts": job.attempts,
        "error": job.error,
        "result": result,
        "chainId": str(job.chain_id) if job.chain_id else None,
        "createdAt": job.created_at.isoformat(),
        "startedAt": job.started_at.isoformat() if job.started_at else None,
        "finishedAt": job.finished_at.isoformat() if job.finished_at else None,
    }


def snapshot_dict(snapshot: Snapshot, current: bool, *, report: bool = False) -> dict[str, Any]:
    found = snapshot.report or {}
    described = {
        "id": str(snapshot.id),
        "rowCount": snapshot.row_count,
        "sizeBytes": snapshot.size_bytes,
        "mode": snapshot.mode,
        "columns": snapshot.columns,
        # Values the refresh stored as NULL because they did not fit their column.
        "emptiedValues": found.get("emptiedValues", 0),
        "createdAt": snapshot.created_at.isoformat(),
        "current": current,
    }
    if report:
        # Per column: how many, why and samples; type suggestions. None for
        # snapshots made before reports existed.
        described["report"] = snapshot.report
    return described


def without_samples(found: dict[str, Any]) -> dict[str, Any]:
    """A serialized dataset (or snapshot) with its reports' sample values removed."""
    if found.get("report"):
        found = {**found, "report": hide_samples(found["report"])}
    snapshot = found.get("snapshot")
    if snapshot and snapshot.get("report"):
        found = {**found, "snapshot": {**snapshot, "report": hide_samples(snapshot["report"])}}
    for key in ("lastJob", "job"):
        job = found.get(key)
        if job:
            found = {
                **found,
                key: {**job, "result": _quality(job["result"], brief=False, hidden=True)},
            }
    return found


def _latest_jobs(db: Session, dataset_ids: list[uuid.UUID]) -> dict[str, Job]:
    if not dataset_ids:
        return {}
    key = Job.payload["dataset_id"].astext
    rows = db.scalars(
        select(Job)
        .where(Job.type.in_([REFRESH_JOB, BUILD_JOB]), key.in_([str(i) for i in dataset_ids]))
        .order_by(key, Job.created_at.desc())
        .ext(distinct_on(key))
    ).all()
    found: dict[str, Job] = {str(job.payload["dataset_id"]): job for job in rows}
    filled = db.execute(
        select(Dataset.id, Dataset.connection_id)
        .join(Connection, Connection.id == Dataset.connection_id)
        .where(Dataset.id.in_(dataset_ids), Connection.connector_id == connections.SCRIPT)
    ).all()
    if filled:
        keys = {f"script:{row.connection_id}" for row in filled}
        runs = db.scalars(
            select(Job)
            .where(Job.type == SCRIPT_JOB, Job.dedupe_key.in_(keys))
            .order_by(Job.dedupe_key, Job.created_at.desc())
            .ext(distinct_on(Job.dedupe_key))
        ).all()
        by_key = {job.dedupe_key: job for job in runs}
        for row in filled:
            job = by_key.get(f"script:{row.connection_id}")
            if job is not None:
                found[str(row.id)] = job
    return found


def serialize(
    dataset: Dataset,
    connection: Connection | None,
    snapshot: Snapshot | None,
    job: Job | None,
    *,
    full: bool = False,
    hidden: set[str] | None = None,
    blocked: set[str] | None = None,
) -> dict[str, Any]:
    """A dataset for the API. `full` adds the refresh report with its sample values:
    the caller hides them from those who may not see them (see samples_hidden_from).
    `hidden` and `blocked` decide how much of a failed build its last job shows
    (job_dict)."""
    return {
        "id": str(dataset.id),
        "name": dataset.name,
        "label": dataset.label,
        "kind": dataset.kind,
        "transformVersion": dataset.transform_version,
        "connectionId": str(dataset.connection_id) if dataset.connection_id else None,
        "connectionName": connection.name if connection else None,
        "connectorId": connection.connector_id if connection else None,
        "stream": dataset.stream,
        "refreshMode": dataset.refresh_mode,
        "cursorField": dataset.cursor_field,
        "primaryKey": dataset.primary_key,
        "columns": dataset.columns,
        "removeDeleted": dataset.remove_deleted,
        "columnOverrides": dataset.column_overrides or {},
        "restricted": dataset.restricted,
        "rawKeep": dataset.raw_keep,
        "createdBy": str(dataset.created_by) if dataset.created_by else None,
        "snapshot": snapshot_dict(snapshot, True, report=full) if snapshot else None,
        "lastJob": job_dict(
            job, brief=not full, hidden=hidden, blocked=blocked, dataset_id=str(dataset.id)
        )
        if job
        else None,
        "createdAt": dataset.created_at.isoformat(),
    }


def list_datasets(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Dataset, Connection, Snapshot)
        .outerjoin(Connection, Connection.id == Dataset.connection_id)
        .outerjoin(Snapshot, Snapshot.id == Dataset.current_snapshot_id)
        .order_by(Dataset.name)
    ).all()
    jobs = _latest_jobs(db, [row[0].id for row in rows])
    return [serialize(d, c, s, jobs.get(str(d.id))) for d, c, s in rows]


def detail(
    db: Session,
    dataset: Dataset,
    *,
    settings: Settings | None = None,
    principal: Principal | None = None,
) -> dict[str, Any]:
    """A dataset with its newest job. With a principal, a failed build's details show
    only what they may see (job_dict); without one, only what anyone may."""
    connection = db.get(Connection, dataset.connection_id) if dataset.connection_id else None
    # The job first, and then the table as it is now. The other way round, a job that ends in
    # between would be shown as done beside the old table, and the page would stop asking.
    job = _latest_jobs(db, [dataset.id]).get(str(dataset.id))
    current_id = db.scalar(select(Dataset.current_snapshot_id).where(Dataset.id == dataset.id))
    current = db.get(Snapshot, current_id) if current_id else None
    hidden: set[str] | None = None
    blocked: set[str] | None = None
    if job is not None and settings is not None and principal is not None:
        hidden, blocked = _hidden_for(db, [job], settings, principal)
    found = serialize(dataset, connection, current, job, full=True, hidden=hidden, blocked=blocked)
    if settings is not None and dataset.kind != "transform":
        found["raw"] = raw_data.describe(db, settings, dataset)
        if connection is not None and connection.connector_id == "file":
            found["files"] = connections.describe_files(settings, connection)
    if principal is not None:
        found["columnChanges"] = column_changes.describe(db, principal, dataset, current)
    return found


def name_problems(db: Session, name: str) -> list[dict[str, Any]]:
    """What is wrong with a new dataset's name. One that is taken raises at once."""
    if not NAME_RE.match(name):
        return [
            {
                "path": "/name",
                "message": "Use lower-case letters, digits and underscores, starting with a "
                "letter (for example gifts or donor_gifts).",
            }
        ]
    if name.startswith("__opsis") or name == "prev":
        return [{"path": "/name", "message": f"{name!r} is a name Opsis keeps for itself."}]
    if db.scalar(select(Dataset).where(Dataset.name == name)) is not None:
        raise ApiError(409, "name_taken", f"A dataset called {name!r} already exists.")
    return []


def checked_settings(
    streams: list[StreamSpec],
    stream: str,
    refresh_mode: str,
    cursor_field: str | None,
    primary_key: list[str],
    columns: list[str] | None,
) -> tuple[StreamSpec, list[dict[str, Any]], str | None, list[str]]:
    """How a table is to be loaded, checked against the source: the table, what is wrong,
    and the cursor and the key that the refresh mode needs."""
    details: list[dict[str, Any]] = []
    spec = next((s for s in streams if s.name == stream), None)
    if spec is None:
        raise ApiError(422, "invalid_request", f"Table {stream!r} was not found in the source.")
    available = {c.name for c in spec.columns}
    try:
        mode = RefreshMode(refresh_mode)
    except ValueError:
        mode = None
    if mode is None or mode not in spec.supported_modes:
        supported = ", ".join(m.value for m in spec.supported_modes)
        details.append({"path": "/refreshMode", "message": f"This table supports: {supported}."})
    if mode in (RefreshMode.APPEND, RefreshMode.MERGE):
        if cursor_field not in spec.cursor_candidates:
            details.append(
                {
                    "path": "/cursorField",
                    "message": "Choose a cursor column: "
                    + (", ".join(spec.cursor_candidates) or "none available")
                    + ".",
                }
            )
    else:
        cursor_field = None
    if mode == RefreshMode.MERGE:
        primary_key = primary_key or list(spec.primary_key)
        if not primary_key or not set(primary_key) <= available:
            details.append(
                {"path": "/primaryKey", "message": "Merge refresh needs a primary key column."}
            )
    else:
        primary_key = []
    if columns is not None:
        unknown = [c for c in columns if c not in available]
        if unknown or not columns:
            details.append(
                {
                    "path": "/columns",
                    "message": f"Unknown columns: {', '.join(unknown) or 'none selected'}.",
                }
            )
    return spec, details, cursor_field, primary_key


def create(
    db: Session,
    settings: Settings,
    actor: Principal,
    *,
    name: str,
    label: str | None,
    connection_id: uuid.UUID,
    stream: str,
    refresh_mode: str,
    cursor_field: str | None,
    primary_key: list[str],
    columns: list[str] | None,
    raw_keep: int | None = None,
    remove_deleted: bool = False,
) -> Dataset:
    """A dataset of one table of a connection. `raw_keep` None: as new datasets do."""
    details = name_problems(db, name)
    connection = connections.get(db, connection_id)
    streams = connections.discover(settings, connection)
    _, problems, cursor_field, primary_key = checked_settings(
        streams, stream, refresh_mode, cursor_field, primary_key, columns
    )
    details += problems
    if details:
        raise ApiError(422, "invalid_dataset", "The dataset settings are not valid.", details)

    dataset = Dataset(
        name=name,
        label=(label or "").strip() or stream,
        connection_id=connection.id,
        stream=stream,
        refresh_mode=refresh_mode,
        cursor_field=cursor_field,
        primary_key=primary_key,
        columns=columns,
        raw_keep=raw_data.default_keep(connection.connector_id, refresh_mode)
        if raw_keep is None
        else raw_keep,
        remove_deleted=remove_deleted and refresh_mode == RefreshMode.MERGE.value,
        created_by=actor.user_id,
    )
    db.add(dataset)
    db.flush()
    audit.record(
        db,
        action="dataset.created",
        actor=actor,
        target_type="dataset",
        target_id=str(dataset.id),
        detail={"name": name, "stream": stream, "mode": refresh_mode},
    )
    db.commit()
    return dataset


def request_refresh(db: Session, actor: Principal, dataset: Dataset, *, full: bool = False) -> Job:
    """Queue a refresh (for a transform, a build; for a script's dataset, a run of the
    script). A dataset has at most one queued or running refresh."""
    if dataset.kind == "transform":
        from opsis.services import transforms  # avoids an import cycle

        return transforms.request_build(db, dataset, actor)
    script = script_of(db, dataset)
    if script is not None:  # its script fills it, and every other dataset of the script
        from opsis.services import scripts  # avoids an import cycle

        return scripts.request_run(db, script, actor, from_start=full)
    payload: dict[str, Any] = {"dataset_id": str(dataset.id)}
    if full:
        payload["full"] = True
    return queue.enqueue(
        db,
        REFRESH_JOB,
        payload,
        dedupe_key=f"dataset:{dataset.id}",
        created_by=actor.user_id,
    )


def refresh_now(db: Session, settings: Settings, actor: Principal, dataset: Dataset) -> Job:
    """Run a refresh here and now, recorded as a job like any other (for data the app
    makes itself: the demo data and a date table). The job is returned finished, failed
    or not: its `error` says what went wrong."""
    from opsis.services import refresh  # it reads datasets through the connections

    job = Job(
        type=REFRESH_JOB,
        payload={"dataset_id": str(dataset.id)},
        status="running",
        locked_by="inline",
        started_at=datetime.now(UTC),
        attempts=1,
        created_by=actor.user_id,
    )
    db.add(job)
    db.commit()
    from opsis.services import transforms

    try:
        result = refresh.run_refresh(db, job, settings)
    except Exception as exc:
        db.rollback()
        queue.finish(db, job, error=str(exc)[:500])
        return job
    queue.finish(db, job, result=result)
    transforms.after_refresh(db, job, settings)  # and the transforms that read it
    return job


def set_overrides(
    db: Session,
    settings: Settings,
    actor: Principal,
    dataset: Dataset,
    submitted: dict[str, Any],
) -> Job | None:
    """Replace the dataset's column types chosen by hand, and rebuild it with them: from its
    raw data where that is kept, or else with a full refresh.

    `submitted` maps a stored column name to {"type": ..., "format": ...}, or to
    None to go back to the source's type. Returns the job queued, if any.
    """
    snapshot = (
        db.get(Snapshot, dataset.current_snapshot_id) if dataset.current_snapshot_id else None
    )
    if snapshot is None:
        raise ApiError(
            409, "no_data", "Refresh the dataset first: its columns are known after a refresh."
        )
    script = script_of(db, dataset)
    if is_loading(db, dataset, waiting=False):
        raise ApiError(
            409,
            "refresh_running",
            "The dataset is refreshing now. Change the column types when it has finished.",
        )
    known = {c["name"] for c in snapshot.columns}
    overrides: dict[str, dict[str, Any]] = {}
    problems = []
    for name, chosen in submitted.items():
        if chosen is None:
            continue
        path = f"/overrides/{name}"
        if name not in known:
            problems.append({"path": path, "message": f"The dataset has no column {name!r}."})
            continue
        kind = chosen.get("type") if isinstance(chosen, dict) else None
        if kind not in OVERRIDE_TYPES:
            problems.append(
                {"path": path, "message": f"Choose one of: {', '.join(OVERRIDE_TYPES)}."}
            )
            continue
        entry: dict[str, Any] = {"type": kind}
        date_format = str(chosen.get("format") or "").strip()
        if date_format:
            if kind not in ("date", "datetime"):
                problems.append(
                    {"path": path, "message": "Only date and datetime columns take a format."}
                )
                continue
            try:
                entry["format"] = check_format(date_format)
            except ValueError as exc:
                problems.append({"path": path, "message": str(exc)})
                continue
        overrides[name] = entry
    if problems:
        raise ApiError(422, "invalid_overrides", "Some column types are not valid.", problems)
    before = dict(dataset.column_overrides or {})
    if overrides == before:
        return None
    dataset.column_overrides = overrides
    settles = not dataset.full_next
    dataset.full_next = True  # should making it again fail, the next refresh does it
    audit.record(
        db,
        action="dataset.column_types_changed",
        actor=actor,
        target_type="dataset",
        target_id=str(dataset.id),
        detail={"name": dataset.name, "before": before, "after": overrides},
    )
    db.commit()
    if raw_data.start(db, settings, dataset) is not None and not is_loading(db, dataset):
        return raw_data.request(db, settings, actor, dataset, by_hand=False, settles=settles)
    # The stored types change, so an incremental refresh could not add to the old files.
    job = request_refresh(db, actor, dataset, full=True)
    if script is None and job.status == "queued" and not job.payload.get("full"):
        job.payload = {**job.payload, "full": True}  # one was already waiting: rebuild instead
        db.commit()
    return job


def delete(db: Session, settings: Settings, actor: Principal, dataset: Dataset) -> None:
    from opsis.services import transforms  # avoids an import cycle

    transforms.refuse_if_read(db, dataset)
    dataset_id = dataset.id
    audit.record(
        db,
        action="transform.deleted" if dataset.kind == "transform" else "dataset.deleted",
        actor=actor,
        target_type="dataset",
        target_id=str(dataset_id),
        detail={"name": dataset.name},
    )
    schedules.forget(db, dataset_id)
    from opsis.services import workspace_model  # avoids an import cycle

    # Its table and relationships go too, so a new dataset of the same name starts
    # afresh.
    workspace_model.remove_tables(
        db, [dataset.name], f"Removed {dataset.name}: the dataset was deleted"
    )
    db.delete(dataset)
    db.commit()
    snapshots.remove_dataset(settings, dataset_id)
    raw.remove_dataset(settings, dataset_id)


def list_snapshots(db: Session, dataset: Dataset) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(Snapshot)
        .where(Snapshot.dataset_id == dataset.id)
        .order_by(Snapshot.created_at.desc())
    ).all()
    return [snapshot_dict(s, s.id == dataset.current_snapshot_id) for s in rows]


def preview(
    db: Session,
    settings: Settings,
    dataset: Dataset,
    limit: int,
    *,
    principal: Principal | None = None,
    runtime: Any | None = None,
) -> dict[str, Any]:
    """The first rows of the current snapshot.

    With a `principal`, row-level security is applied: when a rule restricts that
    user (the table's own, or one reaching it through a relationship), the rows are
    read through the same filtered scan as every query, so a preview never shows a
    hidden row.
    """
    limit = max(1, min(limit, MAX_PREVIEW_ROWS))
    snapshot = (
        db.get(Snapshot, dataset.current_snapshot_id) if dataset.current_snapshot_id else None
    )
    if snapshot is None:
        raise ApiError(
            409, "no_data", "This dataset has no data yet. Wait for the first refresh to finish."
        )
    path = snapshots.snapshot_dir(settings, dataset.id, snapshot.id)
    restricted = False
    rows: list[list[Any]] | None = None
    if principal is not None:
        from opsis.services import query as queries  # avoids an import cycle

        workspace = queries.load_workspace(db, settings)
        source = workspace.sources.get(dataset.name)
        user = queries.user_context(principal, None)
        if source is not None and queries.rls_applies(workspace, source, user):
            if runtime is None:
                raise ApiError(403, "forbidden", "Row-level security applies to this dataset.")
            db.rollback()
            rows = queries.secured_preview(settings, runtime, workspace, source, user, limit)
            restricted = True
    return {
        "snapshotId": str(snapshot.id),
        "columns": snapshot.columns,
        "rows": rows if rows is not None else snapshots.preview(path, limit),
        # With row-level security the total would reveal how much is hidden.
        "rowCount": None if restricted else snapshot.row_count,
        "limit": limit,
        "rlsApplied": restricted,
    }


def _hidden_for(
    db: Session, jobs: list[Job], settings: Settings | None, principal: Principal | None
) -> tuple[set[str], set[str]]:
    """Of the datasets these jobs report on: (rows hidden from the principal, datasets
    they may not use). Without a principal (the system), nothing is hidden."""
    if settings is None or principal is None:
        return set(), set()
    reported: set[str] = set()
    for job in jobs:
        if job.type == SCRIPT_JOB and isinstance(job.result, dict):
            reported |= {str(t.get("datasetId")) for t in job.result.get("tables") or []}
        if not job.payload.get("dataset_id") or not isinstance(job.result, dict):
            continue
        if job.result.get("dataQuality"):
            reported.add(str(job.payload["dataset_id"]))
        if job.type == BUILD_JOB and job.result.get("failure"):
            reported.add(str(job.payload["dataset_id"]))
            reported |= {str(i) for i in job.result.get("inputIds") or []}
    blocked, limited = rows_hidden_from(db, settings, principal, reported)
    return blocked | limited, blocked


def list_jobs(
    db: Session,
    dataset_id: uuid.UUID | None,
    limit: int,
    *,
    settings: Settings | None = None,
    principal: Principal | None = None,
) -> list[dict[str, Any]]:
    """Recent jobs. With a principal, refresh reports of datasets they may not see
    in full lose their sample values."""
    query = select(Job).order_by(Job.created_at.desc()).limit(max(1, min(limit, 200)))
    if dataset_id is not None:
        query = query.where(jobs_of([str(dataset_id)]))
    jobs = list(db.scalars(query).all())
    hidden, blocked = _hidden_for(db, jobs, settings, principal)
    about = str(dataset_id) if dataset_id else None
    return [job_dict(job, hidden=hidden, blocked=blocked, dataset_id=about) for job in jobs]


def get_job(
    db: Session,
    job_id: uuid.UUID,
    *,
    settings: Settings | None = None,
    principal: Principal | None = None,
) -> dict[str, Any]:
    job = db.get(Job, job_id)
    if job is None:
        raise ApiError(404, "not_found", "Job not found.")
    hidden, blocked = _hidden_for(db, [job], settings, principal)
    return job_dict(job, hidden=hidden, blocked=blocked)


def count_active_jobs(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Job).where(Job.status.in_(queue.ACTIVE))) or 0
