"""Tables for other tools (BUILD_BRIEF_V3 section 6, ADR-048): a table's rows as CSV, JSON or
Parquet, written while they are read, so that a large table needs no more memory than a small
one.

The rows are the person's own: restrictions, row-level security and paths through
relationships apply as in every preview and query (R1 to R4). The SQL is Opsis's own: an
address gives names of columns, which are checked, and values, which become literals.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pyarrow as pa
import pyarrow.csv as pc
import pyarrow.parquet as pq
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlglot import exp

from opsis.auth.principal import Principal
from opsis.db.models import Dataset, Snapshot
from opsis.errors import ApiError
from opsis.query.engine import CompiledQuery, QueryError, RowStream
from opsis.semantic.compiler import Source
from opsis.services import access, table_view
from opsis.settings import Settings

log = logging.getLogger("opsis.tables")

FORMATS = {
    "csv": "text/csv; charset=utf-8",
    "json": "application/json",
    "parquet": "application/vnd.apache.parquet",
}
# Read at a time: so many rows, and fewer in a table with many columns, so that it has no more
# than so many cells. Each time makes one group of rows in a Parquet file, and a file with few
# large groups is smaller and faster to read.
ROWS = {"csv": 20_000, "json": 20_000, "parquet": 100_000}
CELLS = {"csv": 250_000, "json": 250_000, "parquet": 1_000_000}
# What tells Excel that a CSV file is UTF-8, when somebody opens it with a double click.
MARK = b"\xef\xbb\xbf"


@dataclass(frozen=True)
class Asked:
    """Which part of a table somebody wants, as it stands in the address."""

    columns: Sequence[str] = ()
    filters: Sequence[str] = ()
    sort: Sequence[str] = ()
    limit: int | None = None
    offset: int = 0
    version: str = ""


@dataclass(frozen=True)
class Plan:
    """What will be read, decided and checked before anything is."""

    dataset: Dataset
    query: CompiledQuery
    rows: int  # read at a time
    threads: int
    version: str  # the snapshot: another refresh makes another
    as_of: datetime
    limited: bool  # row-level security keeps rows from this person


# ---- which tables --------------------------------------------------------------------


def find(db: Session, principal: Principal, name: str) -> Dataset:
    dataset = db.scalar(select(Dataset).where(Dataset.name == name))
    if principal.tables is not None and (
        dataset is None or str(dataset.id) not in principal.tables
    ):
        raise ApiError(403, "forbidden", f"This access token does not open the table {name!r}.")
    if dataset is None:
        raise ApiError(404, "not_found", f"There is no table called {name!r}.")
    return dataset


def _described(settings: Settings, dataset: Dataset, source: Source, as_of: datetime) -> Any:
    address = f"{settings.public_base_url}/api/tables/{dataset.name}"
    columns = []
    for name, kind in source.columns.items():
        column = {"name": name, "type": kind}
        if name in source.timezones:
            column["timezone"] = source.timezones[name]
        columns.append(column)
    return {
        "id": str(dataset.id),
        "name": dataset.name,
        "label": dataset.label,
        "columns": columns,
        "dataAsOf": as_of.isoformat(),
        "version": source.table.snapshot_id,
        "addresses": {form: f"{address}.{form}" for form in FORMATS},
    }


def check(db: Session, principal: Principal, dataset: Dataset) -> None:
    """A table of restricted data is used by those on its list, and taken out of Opsis by its
    owner and admins only, as a dashboard with its data is (ADR-044)."""
    access.require_datasets(db, principal, {dataset.name})
    access.check_export(db, principal, {dataset.name}, what=f"The table {dataset.name}")


def _open(db: Session, principal: Principal) -> Iterator[Dataset]:
    """The datasets that this person, or their access token, may read from elsewhere."""
    inherited = access.inherited_restrictions(db)
    for dataset in db.scalars(select(Dataset).order_by(Dataset.name)).all():
        if principal.tables is not None and str(dataset.id) not in principal.tables:
            continue
        if dataset.restricted or inherited.get(dataset.name):
            try:
                check(db, principal, dataset)
            except ApiError:
                continue
        yield dataset


def tables(
    db: Session, settings: Settings, principal: Principal, *, only: str | None = None
) -> list[dict[str, Any]]:
    """The tables with data that this person, or their access token, may read."""
    from opsis.services import query as queries  # avoids an import cycle

    if only is None:
        datasets = list(_open(db, principal))
    else:
        datasets = [find(db, principal, only)]
        check(db, principal, datasets[0])
    sources = queries.load_workspace(db, settings).sources
    found = []
    for dataset in datasets:
        source = sources.get(dataset.name)
        if source is None:  # no data yet
            continue
        snapshot = db.get(Snapshot, dataset.current_snapshot_id)
        if snapshot is not None:
            found.append(_described(settings, dataset, source, snapshot.created_at))
    return found


# ---- which rows and columns -------------------------------------------------------------


def _names(columns: Mapping[str, str], texts: Sequence[str], path: str) -> list[str]:
    """Columns as an address names them: with commas between them, or one in each
    parameter, for a name that has a comma itself."""
    found: list[str] = []
    for text in texts:
        for name in [text] if text in columns else text.split(","):
            name = name if name in columns else name.strip()
            if not name:
                continue
            if name not in columns:
                raise table_view._invalid(path, f"There is no column {name!r}.")
            if name not in found:
                found.append(name)
    return found


def _sort(columns: Mapping[str, str], texts: Sequence[str]) -> list[tuple[str, bool]]:
    """Columns to sort by, and whether from the highest: `-amount,id`."""
    found = []
    for text in texts:
        whole = text in columns or text.removeprefix("-") in columns
        for part in [text] if whole else text.split(","):
            part = part if part in columns else part.strip()
            down = part not in columns and part.startswith("-")
            found += [(n, down) for n in _names(columns, [part[1:] if down else part], "/sort")]
    return found


def _filter(columns: Mapping[str, str], text: str, path: str) -> dict[str, Any]:
    """`amount:gte:100`, `fund:in:General|Bequests` or `email:null`, as the table view has it."""
    named = [name for name in columns if text.startswith(f"{name}:")]
    if not named:
        raise table_view._invalid(
            path, f"{text!r} does not start with the name of a column and a colon."
        )
    name = max(named, key=len)
    op, _, value = text[len(name) + 1 :].partition(":")
    if op == "in":
        return {"column": name, "op": op, "values": value.split("|")}
    return {"column": name, "op": op, "value": value}


def _value(source: Source, name: str, form: str) -> exp.Expr:
    """A column as the format has it. Parquet has every type. In CSV and JSON a time is text
    (`2027-01-03 09:30:00`, and with a Z when it is an instant, in UTC), and a number that is
    infinite or not a number is empty, as in the table view."""
    column: exp.Expr = exp.column(name, table="t", quoted=True)
    kind = source.columns[name]
    if form != "parquet" and kind == "float":
        finite = exp.Anonymous(this="isfinite", expressions=[column])
        return exp.Case(ifs=[exp.If(this=finite, true=column.copy())])
    if form != "parquet" and kind == "timestamp":
        text = exp.Cast(this=column, to=exp.DataType.build("VARCHAR"))
        if name not in source.timezones:
            return text
        parts = [text, exp.Literal.string("+00"), exp.Literal.string("Z")]
        return exp.Anonymous(this="replace", expressions=parts)
    return column


def plan(
    db: Session, settings: Settings, principal: Principal, name: str, form: str, asked: Asked
) -> Plan:
    if form not in FORMATS:
        raise ApiError(404, "not_found", f"A table can be read as {', '.join(FORMATS)}.")
    dataset = find(db, principal, name)
    check(db, principal, dataset)
    source, own, limited = table_view.own_rows(db, settings, principal, dataset)
    version = source.table.snapshot_id
    if asked.version not in ("", version):
        raise ApiError(
            409,
            "data_changed",
            f"{name} was refreshed after you read the first part of it. Start again from there.",
        )
    snapshot = db.get(Snapshot, dataset.current_snapshot_id)
    columns = dict(source.columns)
    chosen = _names(columns, asked.columns, "/columns") or list(columns)
    values = {column: _value(source, column, form) for column in chosen}
    if form == "json":
        fields = [
            exp.PropertyEQ(this=exp.to_identifier(c, quoted=True), expression=v)
            for c, v in values.items()
        ]
        line = exp.Anonymous(this="to_json", expressions=[exp.Struct(expressions=fields)])
        query = exp.select(exp.Cast(this=line, to=exp.DataType.build("VARCHAR")).as_("line"))
    else:
        query = exp.select(*[exp.alias_(v, c, quoted=True) for c, v in values.items()])
    query = query.from_(own)
    filters = [_filter(columns, t, f"/filter/{i}") for i, t in enumerate(asked.filters)]
    condition = table_view.where(columns, filters, None)
    if condition is not None:
        query = query.where(condition)
    order = _sort(columns, asked.sort)
    paged = asked.limit is not None or asked.offset > 0
    if order and paged:
        # Rows that are equal in what was asked for could change places between two parts.
        # With every column in the order, those that still can are the same row.
        order += [(column, False) for column in chosen if column not in dict(order)]
    for column, down in order:
        by = exp.column(column, table="t", quoted=True)
        query = query.order_by(exp.Ordered(this=by, desc=down, nulls_first=False))
    if asked.limit is not None:
        query = query.limit(asked.limit)
    if asked.offset:
        query = query.offset(asked.offset)
    return Plan(
        dataset=dataset,
        query=CompiledQuery(
            sql=query.sql(dialect="duckdb"),
            params=(),
            tables=(source.table,),
            row_limit=0,
            timeout_s=0,
        ),
        rows=max(500, min(ROWS[form], CELLS[form] // len(chosen))),
        # Several threads may give the rows in another order each time, and then the parts of
        # a table that is read in parts would not fit together. More than two are of no use:
        # writing the file takes longer than reading the rows, and each needs memory.
        threads=1 if paged else min(2, settings.query_threads),
        version=version,
        as_of=snapshot.created_at if snapshot else dataset.created_at,
        limited=limited,
    )


# ---- writing ------------------------------------------------------------------------------


class _Taken:
    """A file that keeps what is written to it only until it is taken."""

    closed = False

    def __init__(self) -> None:
        self._pieces: list[bytes] = []
        self._size = 0

    def write(self, data: Any) -> int:
        piece = bytes(data)
        self._pieces.append(piece)
        self._size += len(piece)
        return len(piece)

    def tell(self) -> int:
        return self._size

    def flush(self) -> None: ...

    def take(self) -> bytes:
        taken = b"".join(self._pieces)
        self._pieces.clear()
        return taken


def _csv(schema: pa.Schema, batches: Iterator[pa.RecordBatch]) -> Iterator[bytes]:
    # Text is quoted and nothing else is, so that an empty text differs from no text.
    options = pc.WriteOptions(quoting_style="needed")
    taken = _Taken()
    with pc.CSVWriter(pa.PythonFile(taken, mode="w"), schema, write_options=options) as writer:
        for batch in batches:
            writer.write_batch(batch)
            yield taken.take()
    yield taken.take()


def _json(_: pa.Schema, batches: Iterator[pa.RecordBatch]) -> Iterator[bytes]:
    """A list with one object for each row, which DuckDB has already written as text."""
    before = "["
    for batch in batches:
        lines = batch.column(0).to_pylist()
        if lines:
            yield (before + ",\n".join(lines)).encode()
            before = ",\n"
    yield b"[]\n" if before == "[" else b"]\n"


def _parquet(schema: pa.Schema, batches: Iterator[pa.RecordBatch]) -> Iterator[bytes]:
    taken = _Taken()
    # Every reader of Parquet files knows Snappy; not all know what snapshots use.
    sink = pa.PythonFile(taken, mode="w")
    with pq.ParquetWriter(sink, schema, compression="snappy") as writer:
        for batch in batches:
            writer.write_batch(batch)
            yield taken.take()
    yield taken.take()


WRITERS: dict[str, Callable[[pa.Schema, Iterator[pa.RecordBatch]], Iterator[bytes]]] = {
    "csv": _csv,
    "json": _json,
    "parquet": _parquet,
}


class Reading:
    """A table on its way out, one piece at a time. One thread at a time may use it, except
    for `stop`."""

    def __init__(self, rows: RowStream, form: str, *, limited: bool, mark: bool = False) -> None:
        self._rows = rows
        self._form = form
        self._limited = limited
        self._first: bytes | None = MARK if mark else b""
        self._pieces: Iterator[bytes] = iter(())

    def _batches(self) -> Iterator[pa.RecordBatch]:
        while (batch := self._rows.next()) is not None:
            yield batch

    def start(self) -> None:
        """Run the query and make the first piece: what goes wrong mostly does so here,
        before any part of an answer is on its way."""
        try:
            self._pieces = WRITERS[self._form](self._rows.open(), self._batches())
            self._first = (self._first or b"") + next(self._pieces, b"")
        except QueryError as exc:
            log.warning("a table could not be read: %s", exc)
            # The reason may quote a row, and this person may not see them all.
            why = "" if self._limited else f": {str(exc).splitlines()[0][:300]}"
            raise ApiError(400, "query_failed", f"The table could not be read{why}.") from None

    def piece(self) -> bytes | None:
        """The next part of the file, or None when it is complete."""
        if self._first is not None:
            first, self._first = self._first, None
            return first
        return next(self._pieces, None)

    def stop(self) -> None:
        self._rows.stop()

    def close(self) -> None:
        self._rows.close()
