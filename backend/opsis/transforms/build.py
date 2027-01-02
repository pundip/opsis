"""Building a transform into a snapshot (ADR-040, V2_DESIGN 3.4).

A build reads every row of its inputs (R5: rules apply when its table is read, not
here), as they were when it started: each input's current snapshot is pinned. The
steps that are switched on become one query (gate 2), checked by DuckDB's parser
(gate 3), and run on a locked connection with the build's time and memory limits
(gate 4). The rows are written as a snapshot like a refresh's, and the snapshot
records the version built, the snapshots read, and how each input's rules carry
onto the transform's columns (`lineage.analyse`, R3).

When it fails, the failure names the step: one DuckDB cannot bind is found on
empty tables (so the place in its text is exact); one that fails on the data is
found by running the steps in turn.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

from opsis.connectors.base import RefreshMode
from opsis.settings import Settings
from opsis.storage import snapshots
from opsis.transforms import compile, gates, lineage
from opsis.transforms.definition import Checked
from opsis.transforms.gates import DIALECT, Refused
from opsis.transforms.run import (
    RunFailed,
    Session,
    StepError,
    diagnose,
    duplicate_names,
    failing_step,
    stored_query,
)


@dataclass(frozen=True)
class Pinned:
    """An input as a build reads it: its snapshot when the build started."""

    name: str
    dataset_id: uuid.UUID
    snapshot_id: uuid.UUID
    files: tuple[str, ...]
    columns: tuple[str, ...]
    # Of raw data and history, the columns (in lower case) that are there with another type
    # than the table has them in, or not everywhere. No rule of the table can go by them.
    unlike: frozenset[str] = frozenset()
    # Of history, the files of each version with its date. Its first column has that date.
    versions: tuple[tuple[str, tuple[str, ...]], ...] = ()


def full_scan(name: str, files: Sequence[str]) -> exp.Select:
    """`SELECT * FROM read_parquet([...]) AS "<name>"`: every row of a snapshot, or of raw
    data, whose files may differ in their columns."""
    by_name = ", union_by_name = true" if gates.schema_of(name) == gates.RAW else ""
    scan = sqlglot.parse_one(f"SELECT * FROM read_parquet('x'{by_name})", read=DIALECT)
    literal, table = scan.find(exp.Literal), scan.find(exp.Table)
    assert isinstance(scan, exp.Select) and literal is not None and table is not None
    literal.replace(exp.Array(expressions=[exp.Literal.string(f) for f in files]))
    table.set("alias", exp.TableAlias(this=exp.to_identifier(name, quoted=True)))
    return scan


def history_scan(item: Pinned) -> exp.Query:
    """Every row of each version, with the version's date. What a version does not have is
    empty in its rows."""
    dated = [
        exp.select(
            exp.alias_(
                exp.Cast(this=exp.Literal.string(day), to=exp.DataType.build("DATE")),
                item.columns[0],
                quoted=True,
            ),
            exp.Star(),
        ).from_(full_scan(item.name, files).subquery("v"))
        for day, files in item.versions
    ]
    found: exp.Query = dated[0]
    for version in dated[1:]:
        found = exp.union(found, version, distinct=False, copy=False)
        found.set("by_name", True)
    return found


def whole(item: Pinned) -> compile.Input:
    """An input with all of its rows."""
    scan = history_scan(item) if item.versions else full_scan(item.name, item.files)
    return compile.Input(item.name, scan, item.files)


def full_inputs(pinned: Mapping[str, Pinned]) -> dict[str, compile.Input]:
    return {name: whole(item) for name, item in pinned.items()}


@dataclass(frozen=True)
class Failure:
    """Why a build failed: the step (when known) and DuckDB's error."""

    error: StepError
    index: int | None = None  # in the definition's steps
    step_id: str | None = None
    step_name: str | None = None
    sql: str | None = None

    def summary(self) -> str:
        """For the job's error: never a value from the data."""
        where = f"Step {self.index + 1} ({self.step_name})" if self.index is not None else ""
        what = self.error.title
        if self.error.data_free or self.error.kind in ("timeout", "memory"):
            what = self.error.message
        return f"{where} failed: {what}" if where else f"The build failed: {what}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "step": self.index,
            "stepId": self.step_id,
            "stepName": self.step_name,
            "sql": self.sql,
            **self.error.as_dict(),
        }


class BuildFailed(Exception):
    def __init__(self, failure: Failure) -> None:
        super().__init__(failure.summary())
        self.failure = failure


@dataclass(frozen=True)
class Built:
    snapshot: snapshots.BuiltSnapshot
    analysis: dict[str, Any]
    converted: list[str]
    seconds: float


def _at(checked: Checked, position: int | None, error: StepError) -> Failure:
    """A failure at the `position`-th step switched on (None: not known)."""
    if position is None or position >= len(checked.indexes):
        return Failure(error)
    index = checked.indexes[position]
    step = checked.definition.steps[index]
    return Failure(error, index, step.id, step.name, step.sql)


def _by_index(checked: Checked, index: int, error: StepError) -> Failure:
    step = checked.definition.steps[index]
    return Failure(error, index, step.id, step.name, step.sql)


def limits(settings: Settings, checked: Checked) -> tuple[float, int]:
    """The build's time and memory limits: its own, if lower than the server's."""
    definition = checked.definition
    timeout = float(settings.transform_timeout_seconds)
    if definition.timeout_seconds:
        timeout = min(timeout, float(definition.timeout_seconds))
    memory = settings.transform_memory_limit_mb
    if definition.memory_limit_mb:
        memory = min(memory, int(definition.memory_limit_mb))
    return timeout, memory


def without_converted(analysis: dict[str, Any], converted: Sequence[str]) -> dict[str, Any]:
    """The analysis, with columns stored as text no longer reached unchanged."""
    if not converted or analysis.get("error"):
        return analysis
    gone = {name.lower() for name in converted}
    occurrences = []
    for occurrence in analysis.get("occurrences") or []:
        columns = {
            source: [out for out in outputs if out.lower() not in gone]
            for source, outputs in (occurrence.get("columns") or {}).items()
        }
        occurrences.append({**occurrence, "columns": {k: v for k, v in columns.items() if v}})
    return {**analysis, "occurrences": occurrences}


def of_tables(analysis: dict[str, Any], pinned: Mapping[str, Pinned]) -> dict[str, Any]:
    """The analysis, in which raw data and history count as the dataset that they belong to, so
    that the dataset's rules carry over. They do so only by columns that hold the table's own
    values."""
    occurrences = []
    for occurrence in analysis.get("occurrences") or []:
        item = pinned[occurrence["input"]]
        if gates.schema_of(item.name):
            columns = {
                source: outputs
                for source, outputs in (occurrence.get("columns") or {}).items()
                if source.lower() not in item.unlike
            }
            occurrence = {**occurrence, "input": gates.base_name(item.name), "columns": columns}
        occurrences.append(occurrence)
    return {**analysis, "occurrences": occurrences} if occurrences else analysis


def temp_dir(settings: Settings) -> Path:
    return settings.data_dir / "tmp" / "transforms"


def run_build(
    settings: Settings,
    dataset_id: uuid.UUID,
    checked: Checked,
    pinned: Mapping[str, Pinned],
) -> Built:
    """Build the transform's rows into a new snapshot of `dataset_id`."""
    started = time.monotonic()
    if not checked.ok:
        problem = checked.problems[0]
        raise BuildFailed(_by_index(checked, problem.index, StepError("gate", problem.message)))
    inputs = full_inputs(pinned)
    try:
        query, used = compile.chain(checked.steps, inputs)
        ready = compile.compiled(query, used)
        gates.check_duckdb(ready.sql, files=ready.files)
    except Refused as exc:
        raise BuildFailed(Failure(StepError("gate", exc.message))) from None
    timeout, memory = limits(settings, checked)
    with Session(
        ready.files,
        memory_limit_mb=memory,
        threads=settings.query_threads,
        temp_dir=temp_dir(settings),
        timeout_s=timeout,
    ) as session:
        try:
            columns = session.describe(ready.sql)
        except RunFailed as exc:
            raise BuildFailed(_unbound(session, checked, inputs, exc.error)) from None
        duplicates = duplicate_names(columns)
        if duplicates:
            raise BuildFailed(
                _at(
                    checked,
                    len(checked.steps) - 1,
                    StepError(
                        "names",
                        f"The table would have two columns called {duplicates[0]!r} (names "
                        "are the same whatever their letter case). Rename one with AS.",
                    ),
                )
            )
        sql, converted = stored_query(ready.sql, columns)
        analysis = lineage.analyse(
            query,
            {compile.input_cte(name): (name, pinned[name].columns) for name in ready.inputs},
            [name for name, _ in columns],
        )
        analysis = without_converted(of_tables(analysis, pinned), converted)
        try:
            built = snapshots.build_snapshot(
                settings,
                dataset_id,
                session.batches(sql),
                mode=RefreshMode.FULL,
                previous=None,
            )
        except RunFailed as exc:
            if exc.error.kind in ("timeout", "memory"):
                raise BuildFailed(Failure(exc.error)) from None
            position = failing_step(session, checked.steps, inputs)
            raise BuildFailed(_at(checked, position, exc.error)) from None
        except snapshots.SnapshotError as exc:
            raise BuildFailed(Failure(StepError("error", str(exc)))) from None
    return Built(built, analysis, converted, round(time.monotonic() - started, 2))


def _unbound(
    session: Session,
    checked: Checked,
    inputs: Mapping[str, compile.Input],
    error: StepError,
) -> Failure:
    """The step DuckDB cannot bind, found on empty tables (or the error as it came)."""
    steps = [
        (index, checked.definition.steps[index].sql, step)
        for index, step in zip(checked.indexes, checked.steps, strict=True)
    ]
    try:
        found = diagnose(session, steps, inputs)
    except RunFailed:
        found = None
    if found is None:
        return Failure(error)
    index, step_error = found
    return _by_index(checked, index, step_error)


def check_binds(
    settings: Settings, checked: Checked, pinned: Mapping[str, Pinned]
) -> Failure | None:
    """Before a build is queued: the first step DuckDB cannot bind, with its place in
    the step's text, or None. Reads no rows."""
    if not checked.ok:
        problem = checked.problems[0]
        return _by_index(checked, problem.index, StepError("gate", problem.message))
    inputs = full_inputs(pinned)
    files = sorted({f for item in inputs.values() for f in item.files})
    with Session(
        files,
        memory_limit_mb=min(settings.query_memory_limit_mb, 512),
        threads=1,
        temp_dir=temp_dir(settings),
        timeout_s=min(settings.query_timeout_seconds, 30.0),
    ) as session:
        steps = [
            (index, checked.definition.steps[index].sql, step)
            for index, step in zip(checked.indexes, checked.steps, strict=True)
        ]
        try:
            found = diagnose(session, steps, inputs)
        except RunFailed as exc:
            return Failure(exc.error)
    if found is None:
        return None
    index, error = found
    return _by_index(checked, index, error)
