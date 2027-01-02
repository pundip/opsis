"""Brings the files of one table to one type per column.

A script writes its rows as they come, in files whose columns have the types that their own
rows have: whole numbers on one page of an API, fractions on the next, nothing at all on a
third. `look` finds the type that holds all of them, and `read` gives the rows in it.

A table that is added to goes by the same rule: when new rows need a wider type, or bring a
new column, `grow` says what the whole table needs. So it makes no difference to a table
whether its rows came all at once or bit by bit."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from opsis.connectors.base import ColumnSpec, ColumnType
from opsis.connectors.convert import DECIMAL_DIGITS, OVERRIDE_TYPES, Conversion, arrow_type
from opsis.storage import snapshots

BATCH_ROWS = 50_000
MAX_COLUMNS = 2_000


class LoadError(Exception):
    """Why a table could not be loaded, for people to read."""


@dataclass(frozen=True)
class Table:
    """What the files of one table hold together."""

    files: tuple[Path, ...]
    columns: tuple[ColumnSpec, ...]
    rows: int

    @property
    def schema(self) -> pa.Schema:
        return pa.schema([pa.field(c.name, arrow_type(c)) for c in self.columns])


def _spec(name: str, kind: pa.DataType) -> ColumnSpec | None:
    """The column that an Arrow type makes; None while it has no values at all."""
    is_ = pa.types
    if is_.is_null(kind):
        return None
    for check, found in (
        (is_.is_int64, ColumnSpec(name, ColumnType.INTEGER)),
        (is_.is_float64, ColumnSpec(name, ColumnType.FLOAT)),
        (is_.is_boolean, ColumnSpec(name, ColumnType.BOOLEAN)),
        (is_.is_date32, ColumnSpec(name, ColumnType.DATE)),
        (is_.is_string, ColumnSpec(name, ColumnType.STRING)),
    ):
        if check(kind):
            return found
    if is_.is_decimal128(kind) and 0 <= kind.scale <= DECIMAL_DIGITS:
        return ColumnSpec(name, ColumnType.DECIMAL, scale=kind.scale)
    if is_.is_timestamp(kind) and kind.unit == "us":
        return ColumnSpec(name, ColumnType.TIMESTAMP, tz_aware=kind.tz is not None)
    raise LoadError(f"The column {name!r} is of a kind that Opsis does not store ({kind}).")


def _wider(a: ColumnSpec | None, b: ColumnSpec | None) -> ColumnSpec | None:
    """The column that holds the values of both, and changes none of them."""
    if a is None or b is None or a == b:
        return a if b is None else b
    kinds = {a.type, b.type}
    if kinds == {ColumnType.INTEGER, ColumnType.FLOAT}:
        return replace(a, type=ColumnType.FLOAT)
    if kinds == {ColumnType.INTEGER, ColumnType.DECIMAL} or kinds == {ColumnType.DECIMAL}:
        return ColumnSpec(a.name, ColumnType.DECIMAL, scale=max(a.scale or 0, b.scale or 0))
    if kinds == {ColumnType.FLOAT, ColumnType.DECIMAL}:
        return ColumnSpec(a.name, ColumnType.FLOAT)
    if kinds == {ColumnType.DATE, ColumnType.TIMESTAMP} and not (a.tz_aware or b.tz_aware):
        return ColumnSpec(a.name, ColumnType.TIMESTAMP)
    return ColumnSpec(a.name, ColumnType.STRING)


def look(files: Sequence[Path]) -> Table:
    """The columns of all files, in the order in which they first turn up."""
    columns: dict[str, ColumnSpec | None] = {}
    rows = 0
    for file in files:
        try:
            schema, about = pq.read_schema(file), pq.read_metadata(file)
        except (pa.ArrowException, OSError) as exc:
            raise LoadError("A file that the script wrote cannot be read.") from exc
        names = snapshots.distinct_names(schema.names)
        for name, kind in zip(names, schema.types, strict=True):
            found = _spec(name, kind)
            columns[name] = _wider(columns[name], found) if name in columns else found
        rows += about.num_rows
        if len(columns) > MAX_COLUMNS:
            raise LoadError(f"It has more than {MAX_COLUMNS:,} columns.")
    specs = [spec or ColumnSpec(name, ColumnType.STRING) for name, spec in columns.items()]
    return Table(tuple(files), tuple(specs), rows)


def grow(files: Sequence[Path], new: Table, overrides: Mapping[str, Any]) -> Table:
    """The table in `files`, in the columns that it needs once the rows of `new` are added.
    A column whose type somebody chose (`overrides`) has that type."""
    before = look(files)
    unknown = _empty(before)
    columns: dict[str, ColumnSpec | None] = {
        c.name: None if c.name in unknown else c for c in before.columns
    }
    for column in new.columns:
        name, chosen = column.name, overrides.get(column.name)
        if isinstance(chosen, dict) and chosen.get("type") in OVERRIDE_TYPES:
            column = ColumnSpec(name, OVERRIDE_TYPES[chosen["type"]])
            columns[name] = _wider(
                next((c for c in before.columns if c.name == name), None), column
            )
        else:
            columns[name] = _wider(columns.get(name), column)
    specs = [spec or ColumnSpec(name, ColumnType.STRING) for name, spec in columns.items()]
    return replace(before, columns=tuple(specs))


def _empty(table: Table) -> set[str]:
    """Text columns without a single value, by the files' own count. They are only text
    because nothing was known of them."""
    found = {c.name for c in table.columns if c.type is ColumnType.STRING}
    for file in table.files:
        about = pq.read_metadata(file)
        for group in (about.row_group(index) for index in range(about.num_row_groups)):
            for index in range(group.num_columns if found else 0):
                column = group.column(index)
                count = column.statistics.null_count if column.statistics is not None else None
                if count != group.num_rows:
                    found.discard(column.path_in_schema)
    return found


def read(table: Table, conversion: Conversion) -> Iterator[pa.RecordBatch]:
    """All rows, in the table's columns. A column that a file does not have is empty there."""
    conversion.note(table.columns)
    schema = table.schema
    for path in table.files:
        file = pq.ParquetFile(path)
        names = snapshots.distinct_names(file.schema_arrow.names)
        for batch in file.iter_batches(batch_size=BATCH_ROWS):
            have = dict(zip(names, batch.columns, strict=True))
            arrays = [
                _as(have.get(spec.name), spec, batch.num_rows, conversion) for spec in table.columns
            ]
            yield pa.RecordBatch.from_arrays(arrays, schema=schema)


def _as(column: pa.Array | None, spec: ColumnSpec, rows: int, conversion: Conversion) -> pa.Array:
    wanted = arrow_type(spec)
    if column is None or pa.types.is_null(column.type):
        return pa.nulls(rows, type=wanted)
    if column.type == wanted:
        return column
    return conversion.values(column.to_pylist(), spec)


def fit(
    batches: Iterator[pa.RecordBatch], table: Table, conversion: Conversion
) -> Iterator[pa.RecordBatch]:
    """Rows to add to a table, in its columns and its types (see `grow`). A column that
    these rows do not have stays empty for them."""
    schema = table.schema
    for batch in batches:
        have = dict(zip(batch.schema.names, batch.columns, strict=True))
        arrays = [_as(have.get(c.name), c, batch.num_rows, conversion) for c in table.columns]
        yield pa.RecordBatch.from_arrays(arrays, schema=schema)
