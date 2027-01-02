"""Immutable Parquet snapshots.

Each refresh writes a new directory:

    <data_dir>/datasets/<dataset_id>/<snapshot_id>/part-00000.parquet ...

It is built under "<snapshot_id>.tmp" and renamed when complete, and Postgres
points to the current one. Readers therefore never see partial data, and a
failed refresh leaves the previous snapshot untouched.

A table that grows is not written again each time. Its next snapshot shares every
file with the one before, except those that hold a row which changed or is gone.
Many small files become one from time to time.
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from opsis.connectors.base import ColumnSpec, RefreshMode
from opsis.connectors.convert import Conversion
from opsis.connectors.tabular import column_type_of
from opsis.settings import Settings
from opsis.storage import files as parquet
from opsis.storage import loading
from opsis.storage.files import PartWriter
from opsis.storage.files import distinct_names as distinct_names
from opsis.storage.files import parts as parts
from opsis.storage.files import with_distinct_names as with_distinct_names

# A snapshot with more files than this that are less than half full gets them put together.
MOST_SMALL = 16
# Up to this many rows that came are compared with those that are there: a source may send
# again what has not changed.
COMPARED = 10_000
BATCH_ROWS = 20_000
# Each thread needs memory of its own, and a merge mostly waits for what it writes: with 4 it
# is as fast as with 32, and dashboards keep the rest of the processor.
THREADS = 4
# Columns used only while rows are brought together.
SEQ, RANK, FILE, LATER_GONE = "_opsis_seq", "_opsis_rank", "_opsis_file", "_opsis_gone"


class SnapshotError(Exception):
    """Raised for problems the user can act on. The message is shown in the job."""


@dataclass(frozen=True)
class BuiltSnapshot:
    snapshot_id: uuid.UUID
    path: Path
    row_count: int
    size_bytes: int
    columns: list[dict[str, str]]
    # Of a table that is added to: how many of its rows are gone because the source deleted
    # them, whether any keys were written for that (also of rows that only came just now),
    # and which of its columns the rows that came did not have.
    gone_rows: int = 0
    gone_keys: bool = False
    missing: tuple[str, ...] = ()


@dataclass(frozen=True)
class Gone:
    """Among the rows of a table, in the order in which they came: here, the rows with these
    keys were deleted."""

    keys: pa.RecordBatch


@dataclass(frozen=True)
class SourceKeys:
    """What a source says of its rows by their keys: all that it has (`there`), or else those
    that it deleted."""

    batches: Iterator[pa.RecordBatch]
    there: bool


def dataset_dir(settings: Settings, dataset_id: uuid.UUID) -> Path:
    return settings.data_dir / "datasets" / str(dataset_id)


def snapshot_dir(settings: Settings, dataset_id: uuid.UUID, snapshot_id: uuid.UUID) -> Path:
    return dataset_dir(settings, dataset_id) / str(snapshot_id)


def build_snapshot(
    settings: Settings,
    dataset_id: uuid.UUID,
    pieces: Iterator[pa.RecordBatch] | Iterator[pa.RecordBatch | Gone],
    *,
    mode: RefreshMode,
    previous: Path | None,
    primary_key: tuple[str, ...] = (),
    one_per_key: bool = False,
    source_keys: Callable[[], SourceKeys] | None = None,
    gone_to: Path | None = None,
) -> BuiltSnapshot:
    """Write a new snapshot and return its details. Nothing is visible until it is complete.

    FULL (or no previous snapshot): the new rows are the snapshot.
    APPEND: the new rows are added to those of the previous snapshot.
    MERGE: the same, and the newest row per primary key wins.

    New rows may bring new columns, lack some, or need a wider type: the table then has the
    columns that hold all its rows (opsis.storage.loading).

    With `one_per_key`, a FULL load keeps only the last row for each primary key too: a
    script may come across a row twice, on two pages of an API.

    `source_keys` is asked by a MERGE once the new rows are read, and rows that the source
    does not have any more go. Their keys are written to the file `gone_to`, if given.
    """
    snapshot_id = uuid.uuid4()
    final = snapshot_dir(settings, dataset_id, snapshot_id)
    tmp = final.with_name(final.name + ".tmp")
    tmp.mkdir(parents=True, exist_ok=False)
    work = tmp / "_work"
    old = parts(previous) if previous is not None else []
    if not old:
        mode = RefreshMode.FULL
    try:
        if mode == RefreshMode.FULL:
            old = []
        came = _receive(pieces, work)
        new = came.files
        missing: tuple[str, ...] = ()
        schema = pq.read_schema(new[0])
        if old or came.mixed:
            table = loading.look([*old, *new])
            schema = table.schema
            if old:
                missing = _missing(loading.look(old), loading.look(new))
            old, new = _fitted(old, table, work / "old"), _fitted(new, table, work / "new")
        gone_rows, gone_keys = 0, False
        if mode == RefreshMode.MERGE or (one_per_key and mode == RefreshMode.FULL):
            if not primary_key:
                raise SnapshotError("Merge refresh needs a primary key.")
            with _ByKey(work, schema, primary_key) as by_key:
                gone = came.gone
                if old and source_keys is not None:
                    deleted, gone_rows = by_key.deleted(source_keys(), old, new, gone_to)
                    gone = [*gone, *deleted]
                    gone_keys = bool(deleted)
                new = by_key.newest(new, gone)
                if old:
                    old, new = by_key.replaced(old, new, [file for _, file in gone])
        files = _together([file for file in [*old, *new] if parquet.row_count(file)], schema, work)
        if not files:  # a table without rows still has its columns
            files = [work / "empty.parquet"]
            pq.write_table(schema.empty_table(), files[0])
        for index, file in enumerate(files):
            target = tmp / f"part-{index:05d}.parquet"
            if file.is_relative_to(tmp):
                os.replace(file, target)
            else:
                parquet.link_or_copy(file, target)
        shutil.rmtree(work, ignore_errors=True)
        written = parts(tmp)
        row_count = sum(parquet.row_count(file) for file in written)
        size = sum(file.stat().st_size for file in written)
        columns = [column_info(field) for field in pq.read_schema(written[0])]
        os.replace(tmp, final)
    except loading.LoadError as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        raise SnapshotError(str(exc)) from exc
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return BuiltSnapshot(
        snapshot_id, final, row_count, size, columns, gone_rows, gone_keys, missing
    )


@dataclass(frozen=True)
class _Came:
    files: list[Path]
    mixed: bool  # not all have the same columns
    gone: list[tuple[int, Path]]  # keys, and how many rows had come before those were gone


def _receive(pieces: Iterator[pa.RecordBatch | Gone], work: Path) -> _Came:
    writer = PartWriter(work / "came")
    gone: list[tuple[int, Path]] = []
    for piece in pieces:
        if isinstance(piece, Gone):
            file = work / f"gone-{len(gone):05d}.parquet"
            pq.write_table(pa.Table.from_batches([piece.keys]), file)
            gone.append((writer.rows, file))
            continue
        names = distinct_names(piece.schema.names)
        writer.write(piece if names == piece.schema.names else piece.rename_columns(names))
    writer.close()
    if not writer.files:
        raise SnapshotError("The source returned no data and no schema.")
    return _Came(writer.files, writer.mixed, gone)


def _missing(stored: loading.Table, came: loading.Table) -> tuple[str, ...]:
    have = {column.name.lower() for column in came.columns}
    return tuple(column.name for column in stored.columns if column.name.lower() not in have)


def _same_shape(a: pa.Schema, b: pa.Schema) -> bool:
    return a.names == b.names and [f.type for f in a] == [f.type for f in b]


def _fitted(files: Sequence[Path], table: loading.Table, folder: Path) -> list[Path]:
    """These files in the table's columns. One that has them already stays as it is, and the
    rows stay in their order."""
    found: list[Path] = []
    for number, file in enumerate(files):
        if _same_shape(pq.read_schema(file), table.schema):
            found.append(file)
            continue
        writer = PartWriter(folder / f"{number:05d}", schema=table.schema)
        for batch in loading.read(replace(table, files=(file,)), Conversion()):
            writer.write(batch)
        if not writer.files:  # no rows
            writer.write(pa.RecordBatch.from_pylist([], schema=table.schema))
        writer.close()
        found += writer.files
    return found


def _together(files: list[Path], schema: pa.Schema, work: Path) -> list[Path]:
    """Files that are less than half full become few, once there are many of them."""
    small = [file for file in files if parquet.row_count(file) < parquet.ROWS_PER_FILE // 2]
    if len(small) <= MOST_SMALL:
        return files
    taken = set(small)
    writer = PartWriter(work / "together", schema=schema)
    for file in small:
        for batch in pq.ParquetFile(file).iter_batches(batch_size=BATCH_ROWS):
            writer.write(batch)
    writer.close()
    return [file for file in files if file not in taken] + writer.files


def _sql_str(value: Path | str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _scan(files: Sequence[Path], *options: str) -> str:
    listed = ", ".join(_sql_str(file) for file in files)
    return f"read_parquet({', '.join([f'[{listed}]', *options])})"


class _ByKey:
    """Brings together rows that have the same key. Two empty values count as the same."""

    def __init__(self, work: Path, schema: pa.Schema, key: tuple[str, ...]) -> None:
        self.work = work
        self.schema = schema
        named = {name.lower(): name for name in schema.names}
        absent = [name for name in key if name.lower() not in named]
        if absent:
            raise SnapshotError(f"The table has no column {', '.join(absent)}, which is its key.")
        self.key = [named[name.lower()] for name in key]
        self.keys = ", ".join(_ident(name) for name in self.key)
        self.columns = ", ".join(_ident(name) for name in schema.names)

    def __enter__(self) -> _ByKey:
        self.conn = duckdb.connect()
        self.conn.execute("SET memory_limit = '1GB'")
        self.conn.execute(f"SET threads = {THREADS}")
        self.conn.execute(f"SET temp_directory = {_sql_str(self.work / 'engine')}")
        self.conn.execute("SET TimeZone = 'UTC'")
        # Rows of a file that is written again stay in their order. Where the order does not
        # matter, it costs memory.
        self.conn.execute("SET preserve_insertion_order = false")
        return self

    def __exit__(self, *_: object) -> None:
        self.conn.close()

    @staticmethod
    def _same(names: Sequence[str], a: str, b: str) -> str:
        return " AND ".join(
            f"{a}.{_ident(name)} IS NOT DISTINCT FROM {b}.{_ident(name)}" for name in names
        )

    def _write(self, query: str, folder: str, schema: pa.Schema | None = None) -> list[Path]:
        writer = PartWriter(self.work / folder, schema=schema or self.schema)
        for batch in self.conn.execute(query).to_arrow_reader(BATCH_ROWS):
            writer.write(batch)
        writer.close()
        return writer.files

    def _key_files(self, files: Sequence[Path], folder: str) -> list[Path]:
        """Files of keys, in the types that the table has."""
        specs: list[ColumnSpec] = []
        for name in self.key:
            spec = loading.spec_of(name, self.schema.field(name).type)
            assert spec is not None  # a stored column has a type
            specs.append(spec)
        return _fitted(files, loading.Table((), tuple(specs), 0), self.work / folder)

    def deleted(
        self, said: SourceKeys, old: list[Path], new: list[Path], gone_to: Path | None
    ) -> tuple[list[tuple[int, Path]], int]:
        """The keys of rows that the source deleted, after all rows that came, and how many
        rows of the table that is."""
        writer = PartWriter(self.work / "said")
        for batch in said.batches:
            writer.write(batch)
        writer.close()
        columns = {name.lower() for file in writer.files for name in pq.read_schema(file).names}
        if not {name.lower() for name in self.key} <= columns:
            raise SnapshotError("The source did not say which rows it has.")
        theirs = _scan(self._key_files(writer.files, "said_fitted"))
        if said.there:
            # A row that came a moment ago may have been deleted since.
            query = (
                f"SELECT DISTINCT {self.keys} FROM {_scan([*old, *new])} AS t "
                f"ANTI JOIN {theirs} AS s ON {self._same(self.key, 't', 's')}"
            )
        else:
            # A row that was deleted and restored is in both, and stays: the next refresh
            # asks again for the same time (services.refresh).
            query = (
                f"SELECT DISTINCT {self.keys} FROM {_scan(old)} AS t "
                f"SEMI JOIN {theirs} AS s ON {self._same(self.key, 't', 's')} "
                f"ANTI JOIN {_scan(new)} AS n ON {self._same(self.key, 't', 'n')}"
            )
        key_schema = pa.schema([self.schema.field(name) for name in self.key])
        found = self._write(query, "deleted", key_schema)
        if not found:
            return [], 0
        rows = self.conn.execute(
            f"SELECT count(*) FROM {_scan(old)} AS t "
            f"SEMI JOIN {_scan(found)} AS g ON {self._same(self.key, 't', 'g')}"
        ).fetchone()
        if gone_to is not None:
            pq.write_table(pq.read_table(found), gone_to, compression="zstd")
        came = sum(parquet.row_count(file) for file in new)
        return [(came, file) for file in found], int(rows[0]) if rows else 0

    def newest(self, files: list[Path], gone: list[tuple[int, Path]]) -> list[Path]:
        """Of each key the row that came last, unless it was deleted after that."""
        repeated = f"SELECT 1 FROM {_scan(files)} GROUP BY {self.keys} HAVING count(*) > 1 LIMIT 1"
        if not gone and self.conn.execute(repeated).fetchone() is None:
            return files
        rows = PartWriter(self.work / "numbered")
        for file in files:
            for batch in pq.ParquetFile(file).iter_batches(batch_size=BATCH_ROWS):
                first = rows.rows
                rows.write(_numbered(batch, [2 * (first + i) for i in range(batch.num_rows)]))
        rows.close()
        if not rows.files:
            return files
        query = f"SELECT *, false AS {LATER_GONE} FROM {_scan(rows.files)}"
        if gone:
            marks = PartWriter(self.work / "marks")
            for number, (before, file) in enumerate(gone):
                for fitted in self._key_files([file], f"gone_fitted/{number:05d}"):
                    for batch in pq.ParquetFile(fitted).iter_batches(batch_size=BATCH_ROWS):
                        # After the rows that had come before, and before the next one.
                        marks.write(_numbered(batch, [2 * before - 1] * batch.num_rows))
            marks.close()
            if marks.files:
                query += f" UNION ALL BY NAME SELECT *, true AS {LATER_GONE} "
                query += f"FROM {_scan(marks.files)}"
        return self._write(
            f"SELECT {self.columns} FROM (SELECT *, row_number() OVER "
            f"(PARTITION BY {self.keys} ORDER BY {SEQ} DESC) AS {RANK} FROM ({query})) "
            f"WHERE {RANK} = 1 AND NOT {LATER_GONE}",
            "newest",
        )

    def replaced(
        self, old: list[Path], new: list[Path], gone: list[Path]
    ) -> tuple[list[Path], list[Path]]:
        """The old files without the rows that came again or are gone, and the new ones. Only
        a file that holds such a row is written again."""
        if gone:
            gone = self._key_files(gone, "gone_keys")
        changed = self._touched(old, [*new, *gone])
        if changed and new and sum(parquet.row_count(file) for file in new) <= COMPARED:
            # Rows that came again as they were change nothing.
            new = self._write(
                f"SELECT {self.columns} FROM {_scan(new)} AS n ANTI JOIN {_scan(changed)} AS o "
                f"ON {self._same(self.schema.names, 'n', 'o')}",
                "changed",
            )
            changed = self._touched(changed, [*new, *gone])
        if not changed:
            return old, new
        keys = _scan([*new, *gone], "union_by_name = true")
        self.conn.execute(f"CREATE TEMP TABLE keys AS SELECT DISTINCT {self.keys} FROM {keys}")
        self.conn.execute("SET preserve_insertion_order = true")
        kept: list[Path] = []
        for number, file in enumerate(old):
            if file not in changed:
                kept.append(file)
                continue
            kept += self._write(
                f"SELECT {self.columns} FROM {_scan([file])} AS t ANTI JOIN keys AS k "
                f"ON {self._same(self.key, 't', 'k')}",
                f"kept/{number:05d}",
            )
        return kept, new

    def _touched(self, files: list[Path], keys: list[Path]) -> list[Path]:
        """The files that hold a row with one of these keys."""
        if not keys:
            return []
        scanned = _scan(files, f"filename = '{FILE}'")
        found = self.conn.execute(
            f"SELECT DISTINCT {FILE} FROM {scanned} AS t "
            f"SEMI JOIN {_scan(keys, 'union_by_name = true')} AS k "
            f"ON {self._same(self.key, 't', 'k')}"
        ).fetchall()
        names = {str(row[0]) for row in found}
        return [file for file in files if str(file) in names]


def _numbered(batch: pa.RecordBatch, numbers: list[int]) -> pa.RecordBatch:
    return pa.RecordBatch.from_arrays(
        [*batch.columns, pa.array(numbers, type=pa.int64())],
        schema=batch.schema.append(pa.field(SEQ, pa.int64())),
    )


def column_info(field: pa.Field) -> dict[str, str]:
    """How a stored column is described: {"name", "type"} plus "tz" for instants."""
    info = {"name": field.name, "type": column_type_of(field.type).value}
    if pa.types.is_timestamp(field.type) and field.type.tz:
        info["tz"] = "UTC"  # timezone-aware values are always stored in UTC
    return info


def again(
    settings: Settings, dataset_id: uuid.UUID, version: uuid.UUID, columns: list[dict[str, str]]
) -> BuiltSnapshot:
    """A new snapshot with the files of an earlier one, under second names."""
    source = snapshot_dir(settings, dataset_id, version)
    if not source.is_dir():
        raise SnapshotError("The files of that version are not there any more.")
    snapshot_id = uuid.uuid4()
    final = snapshot_dir(settings, dataset_id, snapshot_id)
    tmp = final.with_name(f"{final.name}.tmp")
    tmp.mkdir(parents=True)
    try:
        for file in parts(source):
            parquet.link_or_copy(file, tmp / file.name)
        written = parts(tmp)
        os.replace(tmp, final)
    except OSError as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        raise SnapshotError(f"That version could not be brought back: {exc.strerror}.") from exc
    return BuiltSnapshot(
        snapshot_id=snapshot_id,
        path=final,
        row_count=sum(parquet.row_count(final / file.name) for file in written),
        size_bytes=sum((final / file.name).stat().st_size for file in written),
        columns=columns,
    )


def remove_snapshot(settings: Settings, dataset_id: uuid.UUID, snapshot_id: uuid.UUID) -> None:
    shutil.rmtree(snapshot_dir(settings, dataset_id, snapshot_id), ignore_errors=True)


def remove_dataset(settings: Settings, dataset_id: uuid.UUID) -> None:
    shutil.rmtree(dataset_dir(settings, dataset_id), ignore_errors=True)


def sweep_temp(settings: Settings) -> None:
    """Delete half-built snapshots, and the files of script runs, left behind by a crash.
    Called at runner start."""
    shutil.rmtree(settings.data_dir / "incoming", ignore_errors=True)
    root = settings.data_dir / "datasets"
    if root.is_dir():
        for leftover in root.glob("*/*.tmp"):
            shutil.rmtree(leftover, ignore_errors=True)


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        return value if value == value and abs(value) != float("inf") else None
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return str(value)


def preview(path: Path, limit: int) -> list[list[Any]]:
    """The first `limit` rows of a snapshot, as JSON-safe values."""
    rows: list[list[Any]] = []
    for part in parts(path):
        file = pq.ParquetFile(part)
        for batch in file.iter_batches(batch_size=min(limit, 5000)):
            columns = [column.to_pylist() for column in batch.columns]
            for i in range(batch.num_rows):
                rows.append([_jsonable(column[i]) for column in columns])
                if len(rows) >= limit:
                    return rows
    return rows
