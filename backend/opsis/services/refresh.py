"""The dataset refresh job: source -> Arrow batches -> Parquet snapshot -> pointer swap.

Runs inside the api (JOB_RUNNER=inline) or the worker container, through the
same function. The new snapshot, the cursor state and the job status are
committed in one transaction, so a failed refresh changes nothing that readers
or the next refresh can see. What came is kept beside the snapshot when the
dataset keeps raw data, and then the table can be made again without the source
(opsis.services.raw_data).
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from opsis.connectors.base import (
    ConnectorError,
    ReadOptions,
    ReadsFile,
    ReconnectNeeded,
    RefreshMode,
)
from opsis.connectors.convert import Conversion
from opsis.db import locks
from opsis.db.models import Connection, Dataset, Job, Snapshot
from opsis.errors import JobError
from opsis.services import connections, raw_data
from opsis.settings import Settings
from opsis.storage import raw, snapshots

log = logging.getLogger("opsis.refresh")


class RefreshError(JobError):
    """A failure with a message that is safe and useful to show in the job."""


def run_refresh(db: Session, job: Job, settings: Settings) -> dict[str, Any]:
    if job.payload.get("fromRaw"):
        return raw_data.rebuild(db, job, settings)
    started = time.monotonic()
    dataset_id = uuid.UUID(str(job.payload["dataset_id"]))
    dataset = db.get(Dataset, dataset_id)
    if dataset is None:
        raise RefreshError("The dataset no longer exists.")
    connection = db.get(Connection, dataset.connection_id)
    if connection is None:
        raise RefreshError("The dataset's connection no longer exists.")

    previous_id, wanted = dataset.current_snapshot_id, dataset.how_loaded
    mode = RefreshMode(dataset.refresh_mode)
    if job.payload.get("full") or previous_id is None or dataset.full_next:
        mode = RefreshMode.FULL  # first run, other settings, or the user asked to rebuild
    state = dataset.state if mode != RefreshMode.FULL else None
    # Values that cannot become their column's type are stored as NULL and
    # counted; invalid dates follow the connection's setting. See connectors.convert.
    overrides = dict(dataset.column_overrides or {})
    writer = raw_data.writer_for(db, settings, dataset, mode)
    conversion = Conversion(
        table=dataset.stream,
        invalid_dates=connections.invalid_dates(connection),
        keep=writer,
        overrides=overrides if writer is not None else None,
    )
    options = ReadOptions(
        columns=tuple(dataset.columns) if dataset.columns else None,
        cursor_field=dataset.cursor_field,
        primary_key=tuple(dataset.primary_key),
        conversion=conversion,
    )
    # The configured mode decides whether a cursor is tracked, even on a full run,
    # so the next incremental refresh knows where to continue.
    read_mode = mode
    if mode == RefreshMode.FULL and dataset.refresh_mode != RefreshMode.FULL.value:
        read_mode = RefreshMode(dataset.refresh_mode)
    stream, primary_key = dataset.stream, tuple(dataset.primary_key)
    previous = snapshots.snapshot_dir(settings, dataset_id, previous_id) if previous_id else None
    public = {k: v for k, v in (connection.config or {}).items() if k != "file"}
    db.commit()  # do not hold a transaction open during a long read

    try:
        connector = connections.instantiate(settings, connection)
    except ConnectorError as exc:
        if writer is not None:
            writer.drop()
        raise RefreshError(str(exc)) from exc
    built: snapshots.BuiltSnapshot | None = None
    kept: raw.Kept | None = None
    try:
        if writer is not None and isinstance(connector, ReadsFile):
            writer.keep_file(connector.source_file(), {"config": public, "stream": stream})
        result = connector.read(stream, read_mode, state, options)
        # Overrides are keyed by the stored column names, so the names are made
        # distinct first (as the snapshot would).
        shaped = conversion.shape(snapshots.with_distinct_names(result.batches), overrides)
        built = snapshots.build_snapshot(
            settings,
            dataset_id,
            shaped,
            mode=mode,
            previous=previous,
            primary_key=primary_key,
        )
        new_state = result.final_state()
        if writer is not None and (mode == RefreshMode.FULL or writer.rows):
            kept = writer.finish()
    except ReconnectNeeded as exc:
        from opsis.services import google_oauth

        # Committed now, so it survives the job's rollback: this pauses the schedules.
        google_oauth.mark_reconnect(db, settings, connection, str(exc))
        raise RefreshError(str(exc)) from exc
    except (ConnectorError, snapshots.SnapshotError) as exc:
        raise RefreshError(str(exc)) from exc
    finally:
        connector.close()
        if writer is not None and kept is None:
            writer.drop()  # it failed, or it brought nothing

    assert built is not None  # or it would have raised
    # Swap the pointer. Committed by the caller together with the job status.
    locks.before_swap(db)
    locked = db.scalar(
        select(Dataset)
        .where(Dataset.id == dataset_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        snapshots.remove_snapshot(settings, dataset_id, built.snapshot_id)
        raw.remove_dataset(settings, dataset_id)
        raise RefreshError("The dataset was deleted while it was refreshing.")
    if locked.how_loaded != wanted:
        snapshots.remove_snapshot(settings, dataset_id, built.snapshot_id)
        if kept is not None:
            raw.remove_load(settings, dataset_id, kept.load_id)
        raise RefreshError(
            "The dataset's settings were changed while it was refreshing, so nothing was "
            "loaded. Refresh it again."
        )
    report = conversion.report()
    db.add(
        Snapshot(
            id=built.snapshot_id,
            dataset_id=dataset_id,
            row_count=built.row_count,
            size_bytes=built.size_bytes,
            columns=built.columns,
            report=report,
            mode=mode.value,
            job_id=job.id,
        )
    )
    locked.current_snapshot_id = built.snapshot_id
    if mode == RefreshMode.FULL:
        locked.full_next = False
    if kept is not None:
        raw_data.record(db, job, locked, kept, built, starts=mode == RefreshMode.FULL)
    if dataset.refresh_mode != RefreshMode.FULL.value:
        locked.state = new_state or locked.state
    db.flush()
    if report["emptiedValues"]:
        log.info(
            "Refresh of %s stored %d value(s) as NULL: %s",
            dataset.name,
            report["emptiedValues"],
            ", ".join(f"{e['column']} {e['count']}" for e in report["emptied"]),
        )
    return {
        "snapshotId": str(built.snapshot_id),
        "rowCount": built.row_count,
        "sizeBytes": built.size_bytes,
        "mode": mode.value,
        "seconds": round(time.monotonic() - started, 2),
        # Per column: values stored as NULL, why, and samples; type suggestions.
        "dataQuality": report,
    }


def prune_snapshots(db: Session, job: Job, settings: Settings) -> None:
    prune(db, uuid.UUID(str(job.payload["dataset_id"])), settings)


def prune(db: Session, dataset_id: uuid.UUID, settings: Settings) -> None:
    """Keep the newest SNAPSHOT_RETENTION snapshots of the dataset, delete the rest."""
    dataset = db.get(Dataset, dataset_id)
    if dataset is None:
        return
    rows = db.scalars(
        select(Snapshot)
        .where(Snapshot.dataset_id == dataset_id)
        .order_by(Snapshot.created_at.desc())
    ).all()
    for old in rows[settings.snapshot_retention :]:
        if old.id == dataset.current_snapshot_id:
            continue
        db.delete(old)
        db.commit()  # row first: a directory without a row is harmless, the reverse is not
        snapshots.remove_snapshot(settings, dataset_id, old.id)
        log.info("Pruned snapshot %s of dataset %s", old.id, dataset.name)
    raw_data.prune(db, settings, dataset_id)
