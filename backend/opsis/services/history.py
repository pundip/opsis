"""History: which earlier versions of a table stay, and what can be done with them
(BUILD_BRIEF_V3 section 7, ADR-051).

Each load makes a new version (a snapshot) and leaves the one before as it was. Without
history only the newest few stay (SNAPSHOT_RETENTION). With it, `Dataset.history` says for how
long every version stays, the last one of each day, and the last one of each month. A version
that somebody gave a name stays until they let it go.

What a person sees of an earlier version goes by the rules of today: restrictions, row-level
security and relationships. Where a rule needs a column that the version does not have, those
whom the rule limits do not see that version at all.
"""

from __future__ import annotations

import dataclasses
import logging
import time
import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import pyarrow.parquet as pq
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from sqlglot import exp

from opsis.auth.principal import Principal
from opsis.connectors.base import RefreshMode
from opsis.db import locks
from opsis.db.models import Connection, Dataset, Job, Snapshot
from opsis.errors import ApiError, JobError
from opsis.jobs import queue
from opsis.query.engine import TableRef
from opsis.semantic import security
from opsis.semantic.compiler import Source
from opsis.services import audit, column_changes, workspace_model
from opsis.services.raw_data import RESTORED
from opsis.settings import Settings
from opsis.storage import snapshots
from opsis.transforms import gates

log = logging.getLogger("opsis.history")

# What is suggested when history is switched on: no more than one version a day for 30 days,
# and then the last one of each month for two years.
SUGGESTED = {"every": 0, "daily": 30, "monthly": 24}
MOST = {"every": 92, "daily": 3660, "monthly": 600}
DATE_COLUMN = "version_date"  # of history.gifts
SHOWN = 50  # rows of each kind that a comparison shows,
REPEATS = 5  # and of rows that are the same, how many
LONGEST_NAME = 100


# ---- what stays ------------------------------------------------------------------------------


def check_rules(value: Any) -> dict[str, int] | None:
    """For how many days every version stays, for how many days the last one of each day, and
    for how many months the last one of each month. None: history is off."""
    if value is None:
        return None
    if not isinstance(value, Mapping) or set(value) != set(SUGGESTED):
        raise ValueError(f"Say how long to keep versions with {', '.join(SUGGESTED)}.")
    for name, most in MOST.items():
        number = value[name]
        if not isinstance(number, int) or isinstance(number, bool) or not 0 <= number <= most:
            raise ValueError(f"{name} must be a whole number from 0 to {most}.")
    if not any(value.values()):
        raise ValueError("Keep something, or switch history off.")
    return {name: int(value[name]) for name in SUGGESTED}


class Version(Protocol):
    """What the rules look at: a snapshot, or a made-up one in the tests."""

    @property
    def id(self) -> Any: ...
    @property
    def created_at(self) -> Any: ...
    @property
    def kept_as(self) -> Any: ...


def to_keep(
    versions: Iterable[Version],
    rules: Mapping[str, int] | None,
    *,
    now: datetime,
    timezone: str,
    newest: int,
) -> set[Any]:
    """The ids of the versions that stay. Of a day or a month that is the last version: the
    table as it was when they ended. Days and months are those of the workspace."""
    ordered = sorted(versions, key=lambda v: v.created_at, reverse=True)
    keep = {v.id for v in ordered[:newest]} | {v.id for v in ordered if v.kept_as is not None}
    if rules is None:
        return keep
    zone = ZoneInfo(timezone)

    def month(day: date) -> int:
        return day.year * 12 + day.month

    today = now.astimezone(zone).date()
    days: set[date] = set()
    months: set[int] = set()
    for version in ordered:
        day = version.created_at.astimezone(zone).date()
        age, months_ago = (today - day).days, month(today) - month(day)
        if (
            (rules["every"] and age <= rules["every"])
            or (rules["daily"] and age <= rules["daily"] and day not in days)
            or (rules["monthly"] and months_ago <= rules["monthly"] and month(day) not in months)
        ):
            keep.add(version.id)
        days.add(day)
        months.add(month(day))
    return keep


def _newest_first(db: Session, dataset_id: uuid.UUID) -> list[Any]:
    """The versions of a dataset, without what each says about its columns: there can be
    thousands of them."""
    return list(
        db.execute(
            select(
                Snapshot.id,
                Snapshot.created_at,
                Snapshot.kept_as,
                Snapshot.row_count,
                Snapshot.size_bytes,
                Snapshot.mode,
            )
            .where(Snapshot.dataset_id == dataset_id)
            .order_by(Snapshot.created_at.desc(), Snapshot.id)
        ).all()
    )


def _going(
    settings: Settings, dataset: Dataset, versions: list[Snapshot], rules: Mapping[str, int] | None,
    now: datetime,
) -> list[Snapshot]:  # fmt: skip
    keep = to_keep(
        versions,
        rules,
        now=now,
        timezone=settings.workspace_timezone,
        newest=settings.snapshot_retention,
    )
    return [v for v in versions if v.id not in keep and v.id != dataset.current_snapshot_id]


def prune(db: Session, settings: Settings, dataset: Dataset, now: datetime) -> None:
    """Delete the versions that do not stay."""
    for old in _going(settings, dataset, _newest_first(db, dataset.id), dataset.history, now):
        db.execute(delete(Snapshot).where(Snapshot.id == old.id))
        db.commit()  # row first: a folder without a row is harmless, the reverse is not
        snapshots.remove_snapshot(settings, dataset.id, old.id)
        log.info("Removed version %s of %s", old.id, dataset.name)


def forget_missing(db: Session, settings: Settings) -> None:
    """After a restore the database knows of versions that the backup did not hold."""
    current = set(db.scalars(select(Dataset.current_snapshot_id)).all())
    for version, dataset_id in db.execute(select(Snapshot.id, Snapshot.dataset_id)).all():
        folder = snapshots.snapshot_dir(settings, dataset_id, version)
        if version not in current and not folder.is_dir():
            db.execute(delete(Snapshot).where(Snapshot.id == version))
    db.commit()


def for_backup(db: Session) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """The versions that a backup holds besides each table's current one, as (dataset, version):
    no source can bring them back."""
    found = db.execute(
        select(Snapshot.dataset_id, Snapshot.id)
        .join(Dataset, Dataset.id == Snapshot.dataset_id)
        .where(Dataset.history.is_not(None) | Snapshot.kept_as.is_not(None))
    ).all()
    return [(dataset_id, version_id) for dataset_id, version_id in found]


# ---- for the page ----------------------------------------------------------------------------


def _space(settings: Settings, dataset: Dataset, versions: Iterable[Any]) -> int:
    """What the earlier versions take on the disk. Files that versions share count once, and
    those of the current version do not count."""
    sizes: dict[tuple[int, int], int] = {}
    current: set[tuple[int, int]] = set()
    for version in versions:
        folder = snapshots.snapshot_dir(settings, dataset.id, version.id)
        for file in folder.glob("*"):
            try:
                about = file.stat()
            except OSError:
                continue  # it has just been removed
            sizes[about.st_dev, about.st_ino] = about.st_size
            if version.id == dataset.current_snapshot_id:
                current.add((about.st_dev, about.st_ino))
    return sum(size for file, size in sizes.items() if file not in current)


def may_restore(db: Session, dataset: Dataset) -> bool:
    """A transform's table is made from its inputs, and a date table from its settings, so the
    next build would take a version that was brought back away again."""
    connection = db.get(Connection, dataset.connection_id) if dataset.connection_id else None
    return connection is not None and connection.connector_id != "date"


def describe(db: Session, settings: Settings, dataset: Dataset) -> dict[str, Any]:
    versions = [
        version
        for version in _newest_first(db, dataset.id)
        if snapshots.snapshot_dir(settings, dataset.id, version.id).is_dir()
    ]
    current = db.get(Snapshot, dataset.current_snapshot_id) if dataset.current_snapshot_id else None
    return {
        "rules": dataset.history,
        "suggested": SUGGESTED,
        "most": MOST,
        "newest": settings.snapshot_retention,
        "sqlName": gates.history_name(dataset.name) if dataset.history else None,
        "mayRestore": may_restore(db, dataset),
        "sizeBytes": _space(settings, dataset, versions),
        "columns": current.columns if current is not None else [],
        "versions": [
            {
                "id": str(version.id),
                "createdAt": version.created_at.isoformat(),
                "rowCount": version.row_count,
                "sizeBytes": version.size_bytes,
                "mode": version.mode,
                "keptAs": version.kept_as,
                "current": version.id == dataset.current_snapshot_id,
            }
            for version in versions
        ],
    }


def change(
    db: Session,
    settings: Settings,
    actor: Principal,
    dataset: Dataset,
    value: Any,
    *,
    now: datetime,
    dry_run: bool,
) -> dict[str, Any]:
    """Switch history on or off, or say how long versions stay. What does not stay any more is
    deleted at once: `goes` says how many versions that are."""
    from opsis.services import column_use  # avoids an import cycle

    name = gates.history_name(dataset.name)
    try:
        rules = check_rules(value)
    except ValueError as exc:
        raise ApiError(422, "invalid_request", str(exc), [{"path": "/rules"}]) from None
    if rules is None and dataset.history is not None:
        found = column_use.readers_of(db, actor, dataset, gates.HISTORY)
        if found["uses"] or found["hidden"]:
            readers = [use["name"] for use in found["uses"]]
            readers += [f"{found['hidden']} that you may not see"] if found["hidden"] else []
            raise ApiError(
                409,
                "history_used",
                f"{name} is read by these transforms: {', '.join(readers)}. It is only there "
                "while history is on, so change them first.",
            )
    going = _going(settings, dataset, _newest_first(db, dataset.id), rules, now)
    if not dry_run:
        dataset.history = rules
        audit.record(
            db,
            action="dataset.history_changed",
            actor=actor,
            target_type="dataset",
            target_id=str(dataset.id),
            detail={"name": dataset.name, "rules": rules, "versionsDeleted": len(going)},
        )
        db.commit()
        prune(db, settings, dataset, now)
    return {"goes": len(going), "oldest": going[-1].created_at.isoformat() if going else None}


def find(db: Session, dataset: Dataset, version: str) -> Snapshot:
    try:
        found = db.get(Snapshot, uuid.UUID(version))
    except ValueError:
        found = None
    if found is None or found.dataset_id != dataset.id:
        raise ApiError(404, "not_found", f"{dataset.name} does not have that version any more.")
    return found


def keep(db: Session, actor: Principal, dataset: Dataset, version: str, name: str | None) -> None:
    """Keep a version by hand, under a name, or let it go again: then the rules decide, with
    the next refresh."""
    found = find(db, dataset, version)
    name = name.strip()[:LONGEST_NAME] if name is not None else None
    if name == "":
        raise ApiError(422, "invalid_request", "Give the version a name.", [{"path": "/name"}])
    if found.kept_as != name:
        audit.record(
            db,
            action="dataset.version_kept" if name else "dataset.version_let_go",
            actor=actor,
            target_type="dataset",
            target_id=str(dataset.id),
            detail={"name": dataset.name, "version": version, "as": name or found.kept_as},
        )
        found.kept_as = name
        db.commit()


# ---- reading an earlier version --------------------------------------------------------------


def source_at(settings: Settings, now: Source, dataset: Dataset, version: Snapshot) -> Source:
    """The table as it was, with its model and its rules as they are now."""
    path = snapshots.snapshot_dir(settings, dataset.id, version.id)
    if not path.is_dir():
        raise ApiError(404, "not_found", f"{dataset.name} does not have that version any more.")
    return dataclasses.replace(
        now,
        columns={column["name"]: column["type"] for column in version.columns},
        table=TableRef(dataset.name, str(dataset.id), str(version.id), str(path)),
        timezones={c["name"]: c["tz"] for c in version.columns if c.get("tz")},
        transform=workspace_model.inheritance_of(version) if now.transform is not None else None,
    )


def hidden(dataset: Dataset) -> ApiError:
    return ApiError(
        403,
        "version_hidden",
        f"Row-level security cannot tell which rows of this version of {dataset.name} are yours: "
        "a column that it needs was not there, or was of another type. So it is not shown to you.",
    )


def unlike(now: Source, then: Source, columns: Iterable[str]) -> bool:
    """Whether one of these columns, which a rule reads, had another type in that version."""
    return any(then.columns.get(c) != now.columns[c] for c in columns if c in now.columns)


# ---- comparing two versions ------------------------------------------------------------------


def _files(path: str) -> dict[tuple[int, int], str]:
    found = {}
    for file in security.snapshot_files(path):
        about = Path(file).stat()
        found[about.st_dev, about.st_ino] = file
    return found


def _without(rows: exp.Expr, files: Collection[str]) -> exp.Expr:
    """A person's rows of a table, without those in `files`."""
    left = rows.copy()
    for array in left.find_all(exp.Array):
        kept = [f for f in array.expressions if not (f.is_string and str(f.this) in files)]
        if kept or not array.expressions:
            array.set("expressions", kept)
        else:  # nothing differs
            left = exp.select("*").from_(left).where(exp.false()).subquery("t")
            break
    return left


def _column(name: str) -> exp.Column:
    return exp.column(name, quoted=True)


def compare(
    db: Session,
    settings: Settings,
    runtime: Any,
    principal: Principal,
    dataset: Dataset,
    before: str,
    after: str,
    key: Sequence[str],
) -> dict[str, Any]:
    """What differs between two versions, of the rows that this person may see: how many rows
    came, went and changed, told apart by `key`, and some of them. Without a key, a row that
    changed is one that went and one that came."""
    from opsis.services import query as queries  # avoids an import cycle
    from opsis.services import table_view

    old, old_rows, old_limited = table_view.own_rows(
        db, settings, principal, dataset, version=before
    )
    new, new_rows, new_limited = table_view.own_rows(
        db, settings, principal, dataset, version=after
    )
    loaded_by = dataset.primary_key if dataset.refresh_mode == RefreshMode.MERGE.value else None
    db.rollback()
    common = [name for name, kind in new.columns.items() if old.columns.get(name) == kind]
    retyped = [n for n, kind in new.columns.items() if old.columns.get(n, kind) != kind]
    for i, name in enumerate(key):
        if name not in common:
            why = (
                f"Both versions need the column {name!r}, with one type, to tell rows apart by it."
            )
            raise ApiError(
                422, "invalid_request", "The request is not valid.",
                [{"path": f"/key/{i}", "message": why}],
            )  # fmt: skip
    values = [name for name in common if name not in key]
    found: dict[str, Any] = {
        "key": list(key),
        "columns": [{"name": n, "type": new.columns[n]} for n in [*key, *values]],
        "newColumns": [name for name in new.columns if name not in old.columns],
        "goneColumns": [name for name in old.columns if name not in new.columns],
        "retypedColumns": retyped,
        "rlsApplied": old_limited or new_limited,
        "added": 0,
        "removed": 0,
        "changed": 0,
        "rows": [],
    }
    if not common:
        return found

    # A file that both versions have holds the same rows in both. With a key of somebody's
    # choosing it has to be read all the same, to see whether its values are there only once.
    if not key or list(key) == list(loaded_by or ()):
        ours, theirs = _files(old.table.path), _files(new.table.path)
        shared = ours.keys() & theirs.keys()
        old_rows = _without(old_rows, {ours[file] for file in shared})
        new_rows = _without(new_rows, {theirs[file] for file in shared})

    # The rows of both, under names that no column of the table can be in the way of. Where a
    # number is stored more widely in one of them, the same number is the same value here.
    names = [f"c{i}" for i in range(len(key) + len(values))]
    both = exp.union(
        *[
            exp.select(
                *[exp.alias_(_column(c), n) for c, n in zip([*key, *values], names, strict=True)],
                f"{side} AS side",
            ).from_(rows)
            for side, rows in enumerate((old_rows, new_rows))
        ],
        distinct=False,
    )
    told_by = names[: len(key)] or ["h"]
    number = f"hash({', '.join(names[len(key) :] or names)})"  # stands for a row's other values

    def select(*columns: str) -> exp.Select:
        return exp.select(*columns, dialect="duckdb")

    # One line for each key, or for each different row, with how often each version has it.
    lines = (
        select(
            *told_by,
            "count(*) FILTER (WHERE side = 0) AS n0",
            "count(*) FILTER (WHERE side = 1) AS n1",
            "any_value(h) FILTER (WHERE side = 0) AS h0",
            "any_value(h) FILTER (WHERE side = 1) AS h1",
        )
        .from_(
            select(*names[: len(key)], f"{number} AS h", "side")
            .from_(both.subquery("b"))
            .subquery("s")
        )
        .group_by(*told_by)
    )
    counts = select(
        "coalesce(sum(greatest(n1 - n0, 0)), 0)",
        "coalesce(sum(greatest(n0 - n1, 0)), 0)",
        "count(*) FILTER (WHERE n0 = 1 AND n1 = 1 AND h0 <> h1)",
        "count(*) FILTER (WHERE n0 > 1 OR n1 > 1)",
    ).from_(lines.subquery("lines"))

    def run(query: exp.Query, limit: int) -> list[list[Any]]:
        sql = query.sql(dialect="duckdb")
        return queries.run_raw(settings, runtime, new, sql, limit, also=(old,))

    added, removed, changed, repeated = map(int, run(counts, 1)[0])
    if key and repeated:
        raise ApiError(
            422,
            "not_a_key",
            f"{', '.join(key)} is not different in every row of these versions ({repeated} "
            f"{'value is' if repeated == 1 else 'values are'} there more than once), so it "
            "cannot tell rows apart. Choose more columns, or none.",
        )
    found |= {"added": added, "removed": removed, "changed": changed}
    if not (added or removed or changed):
        return found

    # Some of each kind, with the values that they have in both versions.
    picked = (
        select(
            *told_by,
            "CASE WHEN n1 > n0 THEN 'added' WHEN n0 > n1 THEN 'removed' ELSE 'changed' END AS what",
            f"least(abs(n1 - n0), {REPEATS}) AS n",
        )
        .from_(lines.subquery("lines"))
        .where("n0 <> n1 OR h0 <> h1", dialect="duckdb")
        .qualify(
            f"row_number() OVER (PARTITION BY what ORDER BY {', '.join(told_by)}) <= {SHOWN}",
            dialect="duckdb",
        )
    )
    same = [f"r.{n} IS NOT DISTINCT FROM picked.{n}" for n in told_by] if key else [f"{number} = h"]
    query = (
        select("what", "side", *[f"r.{name}" for name in names])
        .from_("picked")
        .join(both.subquery("r"), on=" AND ".join(same), dialect="duckdb")
        .where("(what <> 'added' OR side = 1) AND (what <> 'removed' OR side = 0)")
        .with_("picked", as_=picked)
    )
    if not key:  # of rows that are the same, as many as came or went
        query = query.qualify(
            "row_number() OVER (PARTITION BY h) <= any_value(n) OVER (PARTITION BY h)",
            dialect="duckdb",
        )
    query = query.order_by(
        "what", *[f"r.{n}" for n in names[: len(key)]], "side", *names[len(key) :]
    )
    shown: dict[str, list[dict[str, Any]]] = {"changed": [], "added": [], "removed": []}
    for what, side, *line in run(query, SHOWN * REPEATS * 2):
        if what == "changed" and side:  # the line before is the same row in the older version
            shown[what][-1]["after"] = line
        else:
            entry = {"what": what, "before": None, "after": None}
            shown[what].append(entry | {"after" if side else "before": line})
    found["rows"] = [entry for kind in shown.values() for entry in kind[:SHOWN]]
    return found


# ---- bringing one back -----------------------------------------------------------------------


def request_restore(db: Session, actor: Principal, dataset: Dataset, version: str) -> Job:
    """Queue bringing a version back. It becomes a new version, so nothing is lost."""
    from opsis.services import datasets  # avoids an import cycle

    found = find(db, dataset, version)
    if not may_restore(db, dataset):
        raise ApiError(
            409, "not_restorable", "Only tables that come from a source can be brought back."
        )
    if found.id == dataset.current_snapshot_id:
        raise ApiError(409, "already_current", "The table is at that version now.")
    if datasets.is_loading(db, dataset):
        raise ApiError(
            409, "refresh_running", "The dataset is refreshing now. Try again when it has finished."
        )
    job = queue.enqueue(
        db,
        datasets.REFRESH_JOB,
        {"dataset_id": str(dataset.id), "restore": str(found.id)},
        dedupe_key=f"dataset:{dataset.id}",
        created_by=actor.user_id,
    )
    audit.record(
        db,
        action="dataset.restored",
        actor=actor,
        target_type="dataset",
        target_id=str(dataset.id),
        detail={"name": dataset.name, "version": version, "from": found.created_at.isoformat()},
    )
    db.commit()
    return job


def restore(db: Session, job: Job, settings: Settings) -> dict[str, Any]:
    """The job: a new version with the files of an earlier one. A table that grows is loaded
    afresh the next time, as what its source changed since that version would be missing."""
    started = time.monotonic()
    dataset_id = uuid.UUID(str(job.payload["dataset_id"]))
    gone = JobError("The version or its dataset was deleted. Nothing was changed.")
    chosen = db.get(Snapshot, uuid.UUID(str(job.payload["restore"])))
    if chosen is None:
        raise gone
    try:
        built = snapshots.again(settings, dataset_id, chosen.id, chosen.columns)
    except snapshots.SnapshotError as exc:
        raise JobError(str(exc)) from exc
    locks.before_swap(db)
    locked = db.scalar(
        select(Dataset)
        .where(Dataset.id == dataset_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        snapshots.remove_snapshot(settings, dataset_id, built.snapshot_id)
        raise gone
    before = db.get(Snapshot, locked.current_snapshot_id) if locked.current_snapshot_id else None
    report = {k: v for k, v in (chosen.report or {}).items() if k != column_changes.KEY}
    report[column_changes.KEY] = column_changes.after(before, built, full=True)
    db.add(
        Snapshot(
            id=built.snapshot_id,
            dataset_id=dataset_id,
            row_count=built.row_count,
            size_bytes=built.size_bytes,
            columns=built.columns,
            report=report,
            mode=RESTORED,
            job_id=job.id,
        )
    )
    locked.current_snapshot_id = built.snapshot_id
    if locked.refresh_mode != RefreshMode.FULL.value:
        locked.full_next = True
    db.flush()
    return {
        "snapshotId": str(built.snapshot_id),
        "rowCount": built.row_count,
        "sizeBytes": built.size_bytes,
        "mode": RESTORED,
        "restoredFrom": chosen.created_at.isoformat(),
        "seconds": round(time.monotonic() - started, 2),
        "dataQuality": report,
    }


# ---- for SQL: history.gifts ------------------------------------------------------------------


def sql_names(db: Session, names: Collection[str]) -> set[str]:
    """Of these datasets, those whose history SQL can read."""
    found = db.scalars(select(Dataset.name).where(Dataset.history.is_not(None))).all()
    return {gates.history_name(name) for name in found if name in names}


def date_column(columns: Iterable[str]) -> str:
    """What the column with each version's date is called: a name that the table does not have."""
    taken, name = {column.lower() for column in columns}, DATE_COLUMN
    while name in taken:
        name += "_"
    return name


def for_sql(
    db: Session, settings: Settings, dataset: Dataset, table: Path
) -> tuple[list[tuple[str, list[Path]]], list[str], set[str]]:
    """The last version of each day, oldest first: its date and its files. Then the columns
    that there are, and (in lower case) those that some version does not have, or has with
    another type than `table`, the folder of the current one: no rule can go by those."""
    zone = ZoneInfo(settings.workspace_timezone)
    last: dict[date, list[Path]] = {}
    for version in _newest_first(db, dataset.id):
        day = version.created_at.astimezone(zone).date()
        folder = snapshots.snapshot_dir(settings, dataset.id, version.id)
        if day not in last and folder.is_dir():
            last[day] = list(snapshots.parts(folder))
    stored = {f.name.lower(): f.type for f in pq.read_schema(snapshots.parts(table)[0])}
    columns: dict[str, str] = {}
    unlike: set[str] = set()
    for files in last.values():
        kinds = {f.name.lower(): (f.name, f.type) for f in pq.read_schema(files[0])}
        for lower, (name, _) in kinds.items():
            columns.setdefault(lower, name)
        everything = stored.keys() | columns.keys() | kinds.keys()
        unlike |= {n for n in everything if n not in kinds or stored.get(n) != kinds[n][1]}
    named = list(columns.values())
    dated = [(day.isoformat(), files) for day, files in sorted(last.items())]
    return dated, [date_column(named), *named], unlike
