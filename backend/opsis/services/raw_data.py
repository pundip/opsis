"""Raw data: how much of it a dataset keeps, and making its table again from it (ADR-049).

A load that replaces the table starts a new chain, and a load that adds to the table belongs
to the chain before it. The newest chain is what the table can be made from again: the load
that started it, and everything that was added since. `Dataset.raw_keep` says how many chains
are kept: none (0), the newest N, or all of them (ALL).
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Collection, Iterator
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import Select, cast, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from opsis.auth.principal import Principal
from opsis.connectors.base import ConnectorError, ReadOptions, RefreshMode
from opsis.connectors.convert import Conversion
from opsis.db import locks
from opsis.db.models import Connection, Dataset, Job, RawLoad, Snapshot
from opsis.errors import ApiError, JobError
from opsis.jobs import queue
from opsis.services import audit, column_changes, connections
from opsis.settings import Settings
from opsis.storage import loading, raw, snapshots
from opsis.transforms import gates

log = logging.getLogger("opsis.raw")

ALL = -1
MOST = 100
LISTED = 10  # on the dataset's page
# What new datasets keep: the newest loads of a table that is replaced each time, and every
# load since the last full one of a table that grows.
REPLACED, GROWING = 3, 1
REBUILT = "rebuilt"  # Snapshot.mode of a table that was made again from its raw data
RESTORED = "restored"  # and of an earlier version that was brought back (services/history.py)


def default_keep(connector_id: str, mode: str) -> int:
    """How much a new dataset keeps. A date table comes from no source: it keeps nothing."""
    if connector_id == "date":
        return 0
    return REPLACED if mode == RefreshMode.FULL.value else GROWING


def check_keep(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not ALL <= value <= MOST:
        raise ValueError(f"Choose 0 for nothing, up to {MOST} loads, or {ALL} for all of them.")
    return value


# ---- what there is ---------------------------------------------------------------------------


def _newest_first(dataset_id: uuid.UUID) -> Select[RawLoad]:
    return (
        select(RawLoad)
        .where(RawLoad.dataset_id == dataset_id)
        .order_by(RawLoad.created_at.desc(), RawLoad.id)
    )


def _of(dataset: Dataset) -> dict[str, Any]:
    """What a load is the raw data of: that of other columns or of another table is of no use
    any more. For a script's dataset it is always the same."""
    return {"stream": dataset.stream, "columns": dataset.columns}


def _keys_read_as(dataset: Dataset) -> dict[str, Any]:
    """How the columns of the key are read. The keys of rows that were deleted are kept as the
    table had them, so they say nothing any more once the key is read in another way."""
    chosen = dataset.column_overrides or {}
    return {name: chosen.get(name) for name in dataset.primary_key or []}


def start(db: Session, settings: Settings, dataset: Dataset) -> RawLoad | None:
    """The newest load that started the table, if the table can be made again from it and from
    those that added to it since. An earlier version that was brought back is not made of them."""
    current = db.get(Snapshot, dataset.current_snapshot_id) if dataset.current_snapshot_id else None
    if current is not None and current.mode == RESTORED:
        return None
    found = db.scalars(_newest_first(dataset.id).where(RawLoad.starts).limit(1)).first()
    if found is None or found.about.get("of", _of(dataset)) != _of(dataset):
        return None
    if not raw.load_dir(settings, dataset.id, found.id).is_dir():
        return None
    otherwise = db.scalars(
        _newest_first(dataset.id)
        .where(
            RawLoad.created_at >= found.created_at,
            RawLoad.about.has_key("keys"),
            RawLoad.about["keys"] != cast(_keys_read_as(dataset), JSONB),
        )
        .limit(1)
    ).first()
    return found if otherwise is None else None


def chain(db: Session, settings: Settings, dataset: Dataset) -> list[RawLoad]:
    """The loads that the table can be made from again, oldest first. Empty when there is
    nothing to start from, or when something that was added since is missing."""
    first = start(db, settings, dataset)
    found: list[RawLoad] = []
    if first is None:
        return found
    for load in db.scalars(_newest_first(dataset.id)):
        if not raw.load_dir(settings, dataset.id, load.id).is_dir():
            return []
        found.append(load)
        if load.id == first.id:
            break
    return found[::-1]


def describe(db: Session, settings: Settings, dataset: Dataset) -> dict[str, Any]:
    """For the dataset's page. A table that grows may have thousands of loads, so only the
    newest are listed."""
    count, size = db.execute(
        select(func.count(), func.sum(RawLoad.size_bytes)).where(RawLoad.dataset_id == dataset.id)
    ).one()
    first = start(db, settings, dataset)
    return {
        "keep": dataset.raw_keep,
        "suggested": default_keep("", dataset.refresh_mode),
        "canRebuild": first is not None,
        "sqlName": gates.raw_name(dataset.name) if first and first.kind != "file" else None,
        "sizeBytes": int(size or 0),
        "count": count,
        "loads": [
            {
                "id": str(load.id),
                "createdAt": load.created_at.isoformat(),
                "starts": load.starts,
                "rowCount": load.row_count,
                "goneRows": load.about.get("gone", 0),
                "sizeBytes": load.size_bytes,
                # Whether the table could be made with it.
                "used": first is not None and load.created_at >= first.created_at,
            }
            for load in db.scalars(_newest_first(dataset.id).limit(LISTED))
        ],
    }


def forget_missing(db: Session, settings: Settings) -> None:
    """After a restore the database knows of loads that the backup did not hold: all but the
    newest chain of each dataset."""
    for load in db.scalars(select(RawLoad)).all():
        if not raw.load_dir(settings, load.dataset_id, load.id).is_dir():
            db.delete(load)
    db.commit()


def switch_on(db: Session, actor: Principal, blocked: set[str]) -> int:
    """Raw data for every dataset that keeps none yet, as new datasets do. Those in `blocked`
    are not this person's to change. Returns how many changed. Each keeps what its next full
    load brings."""
    rows = db.execute(
        select(Dataset, Connection.connector_id)
        .join(Connection, Connection.id == Dataset.connection_id)
        .where(Dataset.raw_keep == 0)
        .order_by(Dataset.name)
    ).all()
    changed = []
    for dataset, connector_id in rows:
        keep = default_keep(connector_id, dataset.refresh_mode)
        if keep == 0 or dataset.name in blocked:
            continue
        dataset.raw_keep = keep
        changed.append(dataset.name)
    if changed:
        audit.record(
            db,
            action="datasets.raw_data_switched_on",
            actor=actor,
            target_type="dataset",
            target_id="",
            detail={"names": changed},
        )
        db.commit()
    return len(changed)


def sql_names(db: Session, names: Collection[str]) -> set[str]:
    """Of these datasets, the raw data that SQL can read: raw.gifts. A file is kept as it is,
    and that SQL cannot read."""
    kept = select(RawLoad.dataset_id).where(RawLoad.starts, RawLoad.kind != "file")
    found = db.scalars(select(Dataset.name).where(Dataset.id.in_(kept))).all()
    return {gates.raw_name(name) for name in found if name in names}


def for_sql(
    db: Session, settings: Settings, dataset: Dataset, table: Path
) -> tuple[list[Path], list[str], set[str]]:
    """The files that hold the rows as they came, their columns, and (in lower case) those of
    another type than they have in `table`, the folder of the dataset's snapshot."""
    files = [
        part
        for load in chain(db, settings, dataset)
        if load.kind != "file"
        for part in snapshots.parts(raw.load_dir(settings, dataset.id, load.id))
    ]
    stored = {f.name.lower(): f.type for f in pq.read_schema(snapshots.parts(table)[0])}
    columns: dict[str, str] = {}
    unlike: set[str] = set()
    for file in files:
        for field in pq.read_schema(file):
            lower = field.name.lower()
            columns.setdefault(lower, field.name)
            if stored.get(lower) != field.type:
                unlike.add(lower)
    return files, list(columns.values()), unlike


# ---- keeping it ------------------------------------------------------------------------------


def writer_for(
    db: Session, settings: Settings, dataset: Dataset, mode: RefreshMode
) -> raw.RawWriter | None:
    """Where this load's rows are kept as they come. None when the dataset keeps none, or when
    the load only adds to a table whose start was not kept: that would be of no use."""
    if dataset.raw_keep == 0:
        return None
    if mode != RefreshMode.FULL and start(db, settings, dataset) is None:
        return None
    return raw.RawWriter(settings, dataset.id)


def record(
    db: Session,
    job: Job,
    dataset: Dataset,
    kept: raw.Kept,
    built: snapshots.BuiltSnapshot,
    *,
    starts: bool,
) -> None:
    """In the transaction that swaps the dataset's snapshot. Of a file, which may hold several
    tables, the rows are those of this one."""
    gone = built.gone_keys
    db.add(
        RawLoad(
            id=kept.load_id,
            dataset_id=dataset.id,
            starts=starts,
            kind=kept.kind,
            row_count=built.row_count if kept.rows is None else kept.rows,
            size_bytes=kept.size_bytes,
            about={
                **kept.about,
                "of": _of(dataset),
                **({"gone": built.gone_rows, "keys": _keys_read_as(dataset)} if gone else {}),
            },
            job_id=job.id,
        )
    )


def prune(db: Session, settings: Settings, dataset_id: uuid.UUID) -> None:
    """Delete what the dataset does not keep: every chain but its newest few."""
    dataset = db.get(Dataset, dataset_id)
    if dataset is None or dataset.raw_keep == ALL:
        return
    chains = 0
    for load in db.scalars(_newest_first(dataset_id)).all():
        if chains >= dataset.raw_keep:
            db.delete(load)
            db.commit()  # row first: a folder without a row is harmless, the reverse is not
            raw.remove_load(settings, dataset_id, load.id)
            log.info("Removed raw load %s of dataset %s", load.id, dataset.name)
        elif load.starts:
            chains += 1


# ---- making the table again ------------------------------------------------------------------


def request(
    db: Session,
    settings: Settings,
    actor: Principal,
    dataset: Dataset,
    *,
    by_hand: bool = True,
    settles: bool = False,
) -> Job:
    """Queue making the table again from its raw data. `settles`: a change of column types is
    all that stands between the table and its settings, and this takes care of that, so the
    next load need not start afresh."""
    if dataset.kind == "transform" or start(db, settings, dataset) is None:
        raise ApiError(
            409,
            "no_raw_data",
            "No raw data is kept that this table could be made from. Refresh the dataset from "
            "its source instead.",
        )
    from opsis.services import datasets  # avoids an import cycle

    if datasets.is_loading(db, dataset):
        raise ApiError(
            409, "refresh_running", "The dataset is refreshing now. Try again when it has finished."
        )
    job = queue.enqueue(
        db,
        datasets.REFRESH_JOB,
        {"dataset_id": str(dataset.id), "fromRaw": True, "settles": settles},
        dedupe_key=f"dataset:{dataset.id}",
        created_by=actor.user_id,
    )
    if by_hand:  # a change of column types is recorded as that
        audit.record(
            db,
            action="dataset.rebuilt",
            actor=actor,
            target_type="dataset",
            target_id=str(dataset.id),
            detail={"name": dataset.name},
        )
        db.commit()
    return job


def _rows(
    settings: Settings, connection: Connection, dataset: Dataset, loads: list[RawLoad],
    conversion: Conversion,
) -> Iterator[pa.RecordBatch | snapshots.Gone]:  # fmt: skip
    """The rows of these loads, cleaned as they were when they came from the source, and in
    between the keys of those that were deleted there."""
    folders = [raw.load_dir(settings, dataset.id, load.id) for load in loads]
    kind = loads[-1].kind
    if kind == "file":
        connector = connections.for_kept_file(
            settings, connection.connector_id, loads[-1].about, folders[-1]
        )
        try:
            options = ReadOptions(
                columns=tuple(dataset.columns) if dataset.columns else None, conversion=conversion
            )
            stream = str(loads[-1].about.get("stream") or dataset.stream)
            yield from connector.read(stream, RefreshMode.FULL, None, options).batches
        finally:
            connector.close()
    elif kind == "parts":
        files: list[Path] = [part for folder in folders for part in snapshots.parts(folder)]
        yield from loading.read(loading.look(files), conversion)
    else:
        for load, folder in zip(loads, folders, strict=True):
            columns = [raw.spec_of(found) for found in load.about["columns"]]
            for batch in raw.batches(folder):
                yield conversion.clean(columns, batch)
            if (folder / raw.GONE).is_file():
                for keys in pq.ParquetFile(folder / raw.GONE).iter_batches():
                    yield snapshots.Gone(keys)


def _shaped(
    pieces: Iterator[pa.RecordBatch | snapshots.Gone],
    conversion: Conversion,
    overrides: dict[str, Any],
) -> Iterator[pa.RecordBatch | snapshots.Gone]:
    """Rows with the types that somebody chose. The keys have them already (`start`)."""
    for piece in pieces:
        if isinstance(piece, snapshots.Gone):
            yield piece
        else:
            named = snapshots.with_distinct_names(iter([piece]))
            yield from conversion.shape(named, overrides)


def rebuild(db: Session, job: Job, settings: Settings) -> dict[str, Any]:
    """The job: a new snapshot from the raw data, without the source. What a connector
    remembers for its next refresh stays as it is."""
    started = time.monotonic()
    dataset_id = uuid.UUID(str(job.payload["dataset_id"]))
    dataset = db.get(Dataset, dataset_id)
    connection = db.get(Connection, dataset.connection_id) if dataset is not None else None
    if dataset is None or connection is None:
        raise JobError("The dataset no longer exists.")
    loads = chain(db, settings, dataset)
    if not loads:
        raise JobError("No raw data is kept that this table could be made from.")
    before, wanted = dataset.current_snapshot_id, dataset.how_loaded
    overrides = dict(dataset.column_overrides or {})
    conversion = Conversion(
        table=dataset.stream,
        invalid_dates=connections.invalid_dates(connection),
        keep=raw.Natural(),
        overrides=overrides,
    )
    key = tuple(dataset.primary_key) if dataset.refresh_mode == RefreshMode.MERGE.value else ()
    for row in (dataset, connection, *loads):
        db.expunge(row)  # they are only read from here on
    db.commit()  # do not hold a transaction open during a long read
    try:
        rows = _rows(settings, connection, dataset, loads, conversion)
        built = snapshots.build_snapshot(
            settings,
            dataset_id,
            _shaped(rows, conversion, overrides),
            mode=RefreshMode.FULL,
            previous=None,
            primary_key=key,
            one_per_key=bool(key),
        )
    except (ConnectorError, snapshots.SnapshotError, loading.LoadError) as exc:
        raise JobError(str(exc)) from exc

    locks.before_swap(db)
    locked = db.scalar(select(Dataset).where(Dataset.id == dataset_id).with_for_update())
    if locked is None or (locked.current_snapshot_id, locked.how_loaded) != (before, wanted):
        snapshots.remove_snapshot(settings, dataset_id, built.snapshot_id)
        raise JobError(
            "The dataset was loaded, changed or deleted while it was made again from its raw "
            "data. Nothing was changed."
        )
    report = conversion.report()
    report[column_changes.KEY] = column_changes.carried(
        db.get(Snapshot, before) if before else None
    )
    db.add(
        Snapshot(
            id=built.snapshot_id,
            dataset_id=dataset_id,
            row_count=built.row_count,
            size_bytes=built.size_bytes,
            columns=built.columns,
            report=report,
            mode=REBUILT,
            job_id=job.id,
        )
    )
    locked.current_snapshot_id = built.snapshot_id
    if job.payload.get("settles"):
        locked.full_next = False
    db.flush()
    return {
        "snapshotId": str(built.snapshot_id),
        "rowCount": built.row_count,
        "sizeBytes": built.size_bytes,
        "mode": REBUILT,
        "seconds": round(time.monotonic() - started, 2),
        "dataQuality": report,
    }
