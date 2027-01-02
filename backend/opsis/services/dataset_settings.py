"""Changing a dataset after it was made: its table, columns, refresh mode, cursor, key, label
and raw data. Its name stays, as dashboards and queries know it by that.

`plan` says what a change will do before anybody does it: whether every row is loaded again,
which columns come and go, and what uses those that go. `change` does it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from typing import Any

from sqlalchemy.orm import Session

from opsis.auth.principal import Principal
from opsis.connectors.base import RefreshMode, StreamSpec
from opsis.db.models import Connection, Dataset, Job, Snapshot
from opsis.errors import ApiError
from opsis.services import audit, column_use, connections, datasets, raw_data
from opsis.settings import Settings
from opsis.storage.snapshots import distinct_names
from opsis.transforms import gates

FULL = RefreshMode.FULL.value


@dataclass(frozen=True)
class Choice:
    label: str
    stream: str
    columns: list[str] | None
    refresh_mode: str
    cursor_field: str | None
    primary_key: list[str]
    remove_deleted: bool
    raw_keep: int


@dataclass(frozen=True)
class Plan:
    choice: Choice
    changes: dict[str, tuple[Any, Any]]  # field: (before, after)
    load: str  # none | full | script
    gone: list[str]
    new: list[str]


def _now(dataset: Dataset) -> Choice:
    return Choice(
        label=dataset.label,
        stream=dataset.stream,
        columns=dataset.columns,
        refresh_mode=dataset.refresh_mode,
        cursor_field=dataset.cursor_field,
        primary_key=list(dataset.primary_key or []),
        remove_deleted=dataset.remove_deleted,
        raw_keep=dataset.raw_keep,
    )


def _invalid(details: list[dict[str, Any]]) -> ApiError:
    return ApiError(422, "invalid_dataset", "The dataset settings are not valid.", details)


def _make(db: Session, settings: Settings, dataset: Dataset, given: Mapping[str, Any]) -> Plan:
    """What changes, checked against the source. `given` has the fields of a Choice that
    somebody set; the others stay."""
    if dataset.kind == "transform":
        raise ApiError(422, "invalid_dataset", "A transform is changed on its own page.")
    now = _now(dataset)
    wanted = replace(now, **given)
    if "raw_keep" not in given and now.raw_keep == raw_data.default_keep("", now.refresh_mode):
        # It keeps what is usual, and that depends on how the table is loaded.
        wanted = replace(wanted, raw_keep=raw_data.default_keep("", wanted.refresh_mode))
    details: list[dict[str, Any]] = []
    try:
        raw_data.check_keep(wanted.raw_keep)
    except ValueError as exc:
        details.append({"path": "/rawKeep", "message": str(exc)})
    wanted = replace(wanted, label=wanted.label.strip() or wanted.stream)
    script = datasets.script_of(db, dataset)
    if script is not None or wanted.refresh_mode != RefreshMode.MERGE.value:
        # Only a merge needs to ask: other loads bring every row, or only add.
        wanted = replace(wanted, remove_deleted=False)
    if script is not None:
        wanted = _for_script(now, wanted, details)
        if details:
            raise _invalid(details)
        again = (wanted.refresh_mode, wanted.primary_key) != (now.refresh_mode, now.primary_key)
        return Plan(wanted, _changes(now, wanted), "script" if again else "none", [], [])

    load = "none"
    gone: list[str] = []
    new: list[str] = []
    about_source = ("stream", "columns", "refresh_mode", "cursor_field", "primary_key")
    if any(getattr(now, name) != getattr(wanted, name) for name in about_source):
        connection = db.get(Connection, dataset.connection_id)
        assert connection is not None
        streams = connections.discover(settings, connection)
        have = {c.name for s in streams if s.name == wanted.stream for c in s.columns}
        if wanted.columns and "columns" not in given and have & set(wanted.columns):
            # Those that the source does not have any more go with the next change.
            wanted = replace(wanted, columns=[c for c in wanted.columns if c in have])
        found, problems, cursor, key = datasets.checked_settings(
            streams, wanted.stream, wanted.refresh_mode, wanted.cursor_field,
            wanted.primary_key, wanted.columns,
        )  # fmt: skip
        details += problems
        wanted = replace(wanted, cursor_field=cursor, primary_key=key)
        other_rows = (now.stream, now.columns) != (wanted.stream, wanted.columns)
        other_order = (now.refresh_mode, now.cursor_field, now.primary_key) != (
            wanted.refresh_mode, wanted.cursor_field, wanted.primary_key,
        )  # fmt: skip
        if other_rows or (other_order and wanted.refresh_mode != FULL):
            load = "full"
            gone, new = _columns(db, dataset, found, wanted)
    if details:
        raise _invalid(details)
    return Plan(wanted, _changes(now, wanted), load, gone, new)


def _for_script(now: Choice, wanted: Choice, details: list[dict[str, Any]]) -> Choice:
    """A script's dataset has the columns that the script saves, and no cursor."""
    for name, path in (("stream", "/stream"), ("columns", "/columns"), ("cursor_field", "/cursor")):
        if getattr(wanted, name) != getattr(now, name):
            message = "The script decides that: change the script instead."
            details.append({"path": path, "message": message})
    if wanted.refresh_mode not in [mode.value for mode in RefreshMode]:
        details.append({"path": "/refreshMode", "message": "Choose full, append or merge."})
    key = list(dict.fromkeys(k.strip() for k in wanted.primary_key if k.strip()))
    if wanted.refresh_mode != RefreshMode.MERGE.value:
        key = []
    elif not key:
        details.append({"path": "/primaryKey", "message": "Choose the columns of the key."})
    return replace(wanted, primary_key=key)


def _changes(now: Choice, wanted: Choice) -> dict[str, tuple[Any, Any]]:
    before, after = asdict(now), asdict(wanted)
    return {name: (before[name], after[name]) for name in before if before[name] != after[name]}


def _columns(
    db: Session, dataset: Dataset, spec: StreamSpec, wanted: Choice
) -> tuple[list[str], list[str]]:
    """The stored columns that go, and those that come."""
    snapshot = (
        db.get(Snapshot, dataset.current_snapshot_id) if dataset.current_snapshot_id else None
    )
    have = [c["name"] for c in snapshot.columns] if snapshot is not None else []
    needed = {*wanted.primary_key, *([wanted.cursor_field] if wanted.cursor_field else [])}
    chosen = None if wanted.columns is None else {*wanted.columns, *needed}
    names = [c.name for c in spec.columns if chosen is None or c.name in chosen]
    come = distinct_names(names)
    before, after = {name.lower() for name in have}, {name.lower() for name in come}
    return (
        [name for name in have if name.lower() not in after],
        [name for name in come if name.lower() not in before] if have else [],
    )


def plan(
    db: Session, settings: Settings, principal: Principal, dataset: Dataset,
    given: Mapping[str, Any],
) -> dict[str, Any]:  # fmt: skip
    """What a change would do, for the person who is about to make it."""
    made = _make(db, settings, dataset, given)
    used = column_use.uses(db, principal, dataset, made.gone)
    kept = raw_data.describe(db, settings, dataset)
    gone = "raw_keep" in made.changes and made.choice.raw_keep == 0
    return {
        "changes": sorted(_API[name] for name in made.changes),
        "load": made.load,
        "columnsGone": [{"column": name, **used[name]} for name in made.gone],
        "columnsNew": made.new,
        # Raw data that is deleted at once, in bytes, and the transforms that read it.
        "rawDeleted": kept["sizeBytes"] if gone else 0,
        "rawUsedBy": column_use.readers_of(db, principal, dataset, gates.RAW) if gone else None,
        "rawKeep": made.choice.raw_keep,
        "canRebuild": kept["canRebuild"],
    }


_API = {
    "label": "label", "stream": "stream", "columns": "columns", "refresh_mode": "refreshMode",
    "cursor_field": "cursorField", "primary_key": "primaryKey",
    "remove_deleted": "removeDeleted", "raw_keep": "rawKeep",
}  # fmt: skip
FIELDS = {api: name for name, api in _API.items()}


def change(
    db: Session, settings: Settings, actor: Principal, dataset: Dataset, given: Mapping[str, Any]
) -> Job | None:
    """Make the change. Returns the load that it needs, if any: until that is done, the table
    stays as it is, and should it fail, the next refresh does it."""
    made = _make(db, settings, dataset, given)
    if not made.changes:
        return None
    if set(made.changes) - {"label"} and datasets.is_loading(db, dataset):
        raise ApiError(
            409, "refresh_running", "The dataset is refreshing now. Change it when it has finished."
        )
    for name in made.changes:
        setattr(dataset, name, getattr(made.choice, name))
    if made.load != "none":
        dataset.state, dataset.full_next = None, True
    elif "refresh_mode" in made.changes:
        dataset.state = None  # every refresh loads all rows from now on
    gone = {name.lower() for name in made.gone}
    if any(name.lower() in gone for name in dataset.column_overrides or {}):
        dataset.column_overrides = {
            name: chosen
            for name, chosen in dataset.column_overrides.items()
            if name.lower() not in gone
        }
    audit.record(
        db,
        action="dataset.changed",
        actor=actor,
        target_type="dataset",
        target_id=str(dataset.id),
        detail={
            "name": dataset.name,
            "before": {_API[name]: pair[0] for name, pair in made.changes.items()},
            "after": {_API[name]: pair[1] for name, pair in made.changes.items()},
        },
    )
    db.commit()
    if "raw_keep" in made.changes:
        raw_data.prune(db, settings, dataset.id)
    if made.load == "none":
        return None
    return datasets.request_refresh(db, actor, dataset, full=True)
