"""Brings the files of one table to one type per column.

Rows come with the types that they have where they come from: whole numbers on one page of an
API, fractions on the next, nothing at all on a third; or a column that a database got
yesterday. `look` finds the columns that hold all of them, and `read` gives the rows in those.

So it makes no difference to a table whether its rows came all at once or bit by bit."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from opsis.connectors.base import ColumnSpec, ColumnType
from opsis.connectors.convert import DECIMAL_DIGITS, Conversion, arrow_type
from opsis.storage import files as parquet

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


def spec_of(name: str, kind: pa.DataType) -> ColumnSpec | None:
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


def wider(a: ColumnSpec | None, b: ColumnSpec | None) -> ColumnSpec | None:
    """The column that holds the values of both, and changes none of them."""
    if a is None or b is None:
        return a if b is None else b
    same = (a.type, a.scale, a.tz_aware) == (b.type, b.scale, b.tz_aware)
    if same:
        return a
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
    """The columns of all files, in the order in which they first turn up. A text column
    without any value says nothing of its type: nothing was known of it."""
    columns: dict[str, ColumnSpec | None] = {}
    spelled: dict[str, str] = {}
    rows = 0
    for path in files:
        try:
            file = pq.ParquetFile(path)
        except (pa.ArrowException, OSError) as exc:
            raise LoadError("A file of the table cannot be read.") from exc
        schema = file.schema_arrow
        empty = _empty(file.metadata, schema)
        for name, kind in zip(parquet.distinct_names(schema.names), schema.types, strict=True):
            lower = name.lower()
            spelled.setdefault(lower, name)
            found = None if name in empty else spec_of(spelled[lower], kind)
            columns[lower] = wider(columns.get(lower), found)
        rows += file.metadata.num_rows
        if len(columns) > MAX_COLUMNS:
            raise LoadError(f"It has more than {MAX_COLUMNS:,} columns.")
    specs = [spec or ColumnSpec(spelled[k], ColumnType.STRING) for k, spec in columns.items()]
    return Table(tuple(files), tuple(specs), rows)


def _empty(about: pq.FileMetaData, schema: pa.Schema) -> set[str]:
    """Text columns without a single value, by the file's own count."""
    found = {field.name for field in schema if pa.types.is_string(field.type)}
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
        names = [name.lower() for name in parquet.distinct_names(file.schema_arrow.names)]
        for batch in file.iter_batches(batch_size=BATCH_ROWS):
            have = dict(zip(names, batch.columns, strict=True))
            arrays = [
                _as(have.get(spec.name.lower()), spec, batch.num_rows, conversion)
                for spec in table.columns
            ]
            yield pa.RecordBatch.from_arrays(arrays, schema=schema)


def _as(column: pa.Array | None, spec: ColumnSpec, rows: int, conversion: Conversion) -> pa.Array:
    wanted = arrow_type(spec)
    if column is None or pa.types.is_null(column.type):
        return pa.nulls(rows, type=wanted)
    if column.type == wanted:
        return column
    return conversion.values(column.to_pylist(), spec)
