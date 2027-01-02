"""The Parquet files that hold a table's rows: part-00000.parquet, part-00001.parquet, ...

A file is never changed once it is written. So a folder can share files with another one,
under a second name (a hard link), and each folder can be deleted on its own.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROWS_PER_FILE = 1_000_000
# Rows that are written at once, at least: many small pieces would make a file slow to read.
ROWS_TOGETHER = 20_000


def parts(folder: Path) -> list[Path]:
    return sorted(folder.glob("part-*.parquet"))


def row_count(file: Path) -> int:
    return int(pq.read_metadata(file).num_rows)


def link_or_copy(source: Path, target: Path) -> None:
    try:
        os.link(source, target)  # same volume: instant, no extra disk
    except OSError:
        shutil.copy2(source, target)


class PartWriter:
    """Writes rows to numbered files. A new file starts after ROWS_PER_FILE rows, and when the
    rows that come have other columns. With `schema`, all files have that one."""

    def __init__(self, folder: Path, start_index: int = 0, schema: pa.Schema | None = None) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder
        self.index = start_index
        self.rows = 0
        self.files: list[Path] = []
        self.mixed = False  # whether rows with other columns than the first ones came
        self._fixed = schema
        self._schema: pa.Schema | None = None
        self._writer: pq.ParquetWriter | None = None
        self._rows_in_file = 0
        self._waiting: list[pa.RecordBatch] = []

    def write(self, batch: pa.RecordBatch) -> None:
        if self._fixed is not None and batch.schema != self._fixed:
            batch = batch.cast(self._fixed)
        if self._schema is not None and batch.schema != self._schema:
            self.mixed = True
            self._roll()
        if self._writer is None:
            path = self.folder / f"part-{self.index:05d}.parquet"
            self._schema = batch.schema
            self._writer = pq.ParquetWriter(path, batch.schema, compression="zstd")
            self.files.append(path)
        self._waiting.append(batch)
        self.rows += batch.num_rows
        self._rows_in_file += batch.num_rows
        if self._rows_in_file >= ROWS_PER_FILE:
            self._roll()
        elif sum(waiting.num_rows for waiting in self._waiting) >= ROWS_TOGETHER:
            self._flush()

    def _flush(self) -> None:
        if self._writer is not None and self._waiting:
            self._writer.write_table(pa.Table.from_batches(self._waiting).combine_chunks())
        self._waiting = []

    def _roll(self) -> None:
        self._flush()
        if self._writer is not None:
            self._writer.close()
            self._writer = None
            self.index += 1
            self._rows_in_file = 0

    def close(self) -> None:
        self._roll()


def distinct_names(names: list[str]) -> list[str]:
    """Column names that differ by more than letter case.

    The query engine treats "Fund" and "fund" as the same column, so the second
    one is stored as "fund_2". Sources rarely have such columns, but a
    spreadsheet can.
    """
    seen: set[str] = set()
    result = []
    for name in names:
        candidate, n = name, 2
        while candidate.lower() in seen:
            candidate, n = f"{name}_{n}", n + 1
        seen.add(candidate.lower())
        result.append(candidate)
    return result


def with_distinct_names(batches: Iterator[pa.RecordBatch]) -> Iterator[pa.RecordBatch]:
    for batch in batches:
        names = distinct_names(batch.schema.names)
        yield batch if names == batch.schema.names else batch.rename_columns(names)
