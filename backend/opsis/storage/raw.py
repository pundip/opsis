"""What a source sent, kept as it arrived (ADR-049).

Each load of a dataset that keeps raw data has a folder of its own:

    <data_dir>/raw/<dataset_id>/<load_id>/part-00000.parquet ...   rows of a database or an API
    <data_dir>/raw/<dataset_id>/<load_id>/<file name>              a file, as it was uploaded
    <data_dir>/raw/<dataset_id>/<load_id>/gone.parquet             keys of rows that the source
                                                                   had deleted by then

It is built under "<load_id>.tmp" and renamed when complete. Postgres (`raw_loads`) says which
loads there are, in the transaction that also swaps the dataset's snapshot.

Rows are kept in Arrow types that hold each value as it came. A value that does not fit its
column, such as the date 0000-00-00, is still there, which is the point: a table can be made
again from its raw data with other choices, without the source. So the cleaned table is always
made from what was kept (`RawWriter.add` returns it), never from something that was not.
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from opsis.connectors.base import ColumnSpec, ColumnType
from opsis.connectors.convert import DECIMAL_DIGITS, arrow_type, as_json, as_text
from opsis.settings import Settings
from opsis.storage import files as parquet

BATCH_ROWS = 50_000
GONE = "gone.parquet"
_ERRORS = (pa.ArrowException, OverflowError, ValueError, TypeError)


def dataset_dir(settings: Settings, dataset_id: uuid.UUID) -> Path:
    return settings.data_dir / "raw" / str(dataset_id)


def load_dir(settings: Settings, dataset_id: uuid.UUID, load_id: uuid.UUID) -> Path:
    return dataset_dir(settings, dataset_id) / str(load_id)


def remove_load(settings: Settings, dataset_id: uuid.UUID, load_id: uuid.UUID) -> None:
    shutil.rmtree(load_dir(settings, dataset_id, load_id), ignore_errors=True)


def remove_dataset(settings: Settings, dataset_id: uuid.UUID) -> None:
    shutil.rmtree(dataset_dir(settings, dataset_id), ignore_errors=True)


def sweep_temp(settings: Settings) -> None:
    """Delete half-written loads that a crash left behind. Called at runner start."""
    root = settings.data_dir / "raw"
    if root.is_dir():
        for leftover in root.glob("*/*.tmp"):
            shutil.rmtree(leftover, ignore_errors=True)


def spec_dict(column: ColumnSpec) -> dict[str, Any]:
    """A source's column, to be kept with the load: how its values are to be read."""
    return {**asdict(column), "type": column.type.value}


def spec_of(found: dict[str, Any]) -> ColumnSpec:
    return ColumnSpec(**{**found, "type": ColumnType(found["type"])})


# ---- values as they came ---------------------------------------------------------------------


# The kinds of Python values that Arrow holds together and gives back as they were. Given others
# it may bend them: next to a date, a date with a time loses its time.
_TOGETHER = {
    frozenset(kinds)
    for kinds in (
        {bool}, {int}, {float}, {int, float}, {Decimal}, {int, Decimal},
        {str}, {bytes}, {date}, {datetime},
    )
}  # fmt: skip
_NUMBERS = (ColumnType.INTEGER, ColumnType.FLOAT, ColumnType.DECIMAL)


def _as_number(value: Any) -> str:
    """Text that is read as the same number as the value is: in a column of numbers, true is
    1, and bytes are MySQL's BIT(n)."""
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, bytes | bytearray):
        return str(int.from_bytes(value, "big"))
    return as_text(value)


def _texts(values: Sequence[Any], column: ColumnSpec) -> pa.Array:
    write = as_text
    if column.type == ColumnType.JSON:
        write = as_json
    elif column.type in _NUMBERS:
        write = _as_number
    return pa.array([None if v is None else write(v) for v in values], type=pa.string())


def natural(values: list[Any], column: ColumnSpec) -> pa.Array:
    """The values in an Arrow type that holds each of them as it came. Values of several
    kinds together, and kinds that Parquet has no type for, become text, as do the values of
    a text column. A column without any value gets the type that was declared for it."""
    python = frozenset(map(type, values)) - {type(None)}
    if not python:
        return pa.nulls(len(values), type=arrow_type(column))
    if python not in _TOGETHER:
        return _texts(values, column)
    try:
        found = pa.array(values)
    except _ERRORS:
        return _texts(values, column)
    kind, is_ = found.type, pa.types
    if is_.is_string(kind) or is_.is_binary(kind):
        return found
    if column.type in (ColumnType.STRING, ColumnType.JSON):
        return _texts(values, column)
    if is_.is_boolean(kind) or is_.is_int64(kind) or is_.is_float64(kind) or is_.is_date32(kind):
        return found
    if is_.is_timestamp(kind):
        try:
            # An instant, with the zone that it came in. Where the column holds times as written
            # on a clock, each value may have an offset of its own, and only text keeps that.
            if kind.tz is None or column.tz_aware:
                return found.cast(pa.timestamp("us", tz=kind.tz))
        except _ERRORS:
            pass
        return _texts(values, column)
    if is_.is_decimal(kind):
        scale = max(kind.scale, column.scale or 0)
        try:
            return found.cast(pa.decimal128(DECIMAL_DIGITS, scale))
        except _ERRORS:
            return _texts(values, column)
    return _texts(values, column)


def _together(
    known: pa.DataType | None, found: pa.Array, values: list[Any], column: ColumnSpec
) -> pa.Array:
    """`found`, in the type that this load's column already has where that type holds it too.
    Otherwise in one that holds both: each column changes its type only a few times in a
    load, so a load never falls apart into many small files."""
    is_ = pa.types
    if known is None or found.type == known:
        return found
    if found.null_count == len(found):
        return pa.nulls(len(found), type=known)
    if is_.is_string(known):
        return _texts(values, column)
    try:
        if is_.is_float64(known) and is_.is_int64(found.type):
            return found.cast(known)  # raises where a whole number would lose digits
        if is_.is_int64(known) and is_.is_float64(found.type):
            return found
        if is_.is_decimal(known) and is_.is_decimal(found.type):
            return found.cast(known) if known.scale >= found.type.scale else found
    except _ERRORS:
        pass
    return _texts(values, column)


@dataclass(frozen=True)
class Kept:
    """One load, as it is kept."""

    load_id: uuid.UUID
    kind: str  # "rows", "file" or "parts"
    rows: int | None  # None for files: they may hold more than one table
    size_bytes: int
    # rows: the source's columns. file: the files' names, and the connection's settings that
    # say how to read them.
    about: dict[str, Any]


class Natural:
    """Rows as they would be kept, for those that are kept already: as a file, or when a table
    is made again from its raw data. Either way it is cleaned in the same way."""

    def __init__(self) -> None:
        self._types: dict[int, pa.DataType] = {}

    def add(self, columns: Sequence[ColumnSpec], rows: Sequence[Sequence[Any]]) -> pa.RecordBatch:
        arrays = []
        for index, column in enumerate(columns):
            values = [row[index] for row in rows]
            array = natural(values, column)
            if values:
                array = _together(self._types.get(index), array, values, column)
                if array.null_count < len(array):  # one without values says nothing
                    self._types[index] = array.type
            arrays.append(array)
        names = parquet.distinct_names([c.name for c in columns])
        return pa.RecordBatch.from_arrays(arrays, names=names)


class RawWriter(Natural):
    """Writes one load. Used for one load only, and always closed with `finish` or `drop`."""

    def __init__(self, settings: Settings, dataset_id: uuid.UUID) -> None:
        super().__init__()
        self.load_id = uuid.uuid4()
        self.final = load_dir(settings, dataset_id, self.load_id)
        self.folder = self.final.with_name(self.final.name + ".tmp")
        self.folder.mkdir(parents=True, exist_ok=False)
        self.kind = "rows"
        self.rows = 0
        self.about: dict[str, Any] = {}
        self._writer: parquet.PartWriter | None = None

    # ---- rows, as a connector reads them -------------------------------------------------

    def add(self, columns: Sequence[ColumnSpec], rows: Sequence[Sequence[Any]]) -> pa.RecordBatch:
        """Keep these rows, and return them as they are kept. Those of a file that is kept
        whole are there already."""
        batch = super().add(columns, rows)
        if self.kind == "rows":
            if not self.about:
                self.about = {"columns": [spec_dict(c) for c in columns]}
            self._write(batch)
        return batch

    def _write(self, batch: pa.RecordBatch) -> None:
        if self._writer is None:
            self._writer = parquet.PartWriter(self.folder)
        self._writer.write(batch)  # a new file when a column's type grew
        self.rows += batch.num_rows

    # ---- files ---------------------------------------------------------------------------

    def keep_files(self, sources: Sequence[Path], about: dict[str, Any]) -> None:
        """Keep files as they are. `about` says how they are to be read."""
        self.kind, self.about = "file", {**about, "files": [source.name for source in sources]}
        for source in sources:
            parquet.link_or_copy(source, self.folder / source.name)

    def keep_parts(self, files: Sequence[Path], rows: int) -> list[Path]:
        """Keep Parquet files that are raw rows already, which a script wrote."""
        self.kind, self.rows = "parts", rows
        kept = [self.folder / f"part-{index:05d}.parquet" for index in range(len(files))]
        for source, target in zip(files, kept, strict=True):
            parquet.link_or_copy(source, target)
        return kept

    # ---- the end -------------------------------------------------------------------------

    @property
    def gone(self) -> Path:
        """Where the keys go of rows that the source deleted."""
        return self.folder / GONE

    def finish(self) -> Kept:
        """Everything is there: the load gets its name."""
        if self._writer is not None:
            self._writer.close()
            self._writer = None
        size = sum(f.stat().st_size for f in self.folder.iterdir() if f.is_file())
        os.replace(self.folder, self.final)
        rows = None if self.kind == "file" else self.rows
        return Kept(self.load_id, self.kind, rows, size, self.about)

    def drop(self) -> None:
        """The load failed, or there is nothing to keep."""
        if self._writer is not None:
            self._writer.close()
            self._writer = None
        shutil.rmtree(self.folder, ignore_errors=True)
        shutil.rmtree(self.final, ignore_errors=True)


# ---- reading it again ------------------------------------------------------------------------


def batches(folder: Path) -> Iterator[pa.RecordBatch]:
    """A load's rows, in the order in which they came. A load without rows gives one empty
    batch, so that its columns are known."""
    for part in parquet.parts(folder):
        file = pq.ParquetFile(part)
        if file.metadata.num_rows == 0:
            yield pa.RecordBatch.from_pylist([], schema=file.schema_arrow)
        else:
            yield from file.iter_batches(batch_size=BATCH_ROWS)
