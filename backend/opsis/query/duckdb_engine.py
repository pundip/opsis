"""DuckDB implementation of QueryEngine, plus the in-process result cache.

Each query gets its own short-lived in-memory DuckDB connection, locked before the
query runs so that it reads exactly the snapshot files the query names and nothing
else (`opsis.query.locked`, ADR-032 gate 4). Nothing is written, so there is no lock
to contend for and any number of queries can run side by side.
"""

from __future__ import annotations

import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import ClassVar

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from opsis.connectors.base import ColumnSpec
from opsis.connectors.tabular import column_type_of
from opsis.query import locked
from opsis.query.engine import CompiledQuery, QueryError, QueryResult, QueryTimeoutError, TableRef


class DuckDBRows:
    """A query's rows, a batch at a time (`RowStream`), on a connection of its own."""

    def __init__(self, conn: duckdb.DuckDBPyConnection, sql: str, rows: int) -> None:
        self._conn = conn
        self._sql = sql
        self._rows = rows
        self._reader: pa.RecordBatchReader | None = None

    def open(self) -> pa.Schema:
        try:
            self._reader = self._conn.execute(self._sql).to_arrow_reader(self._rows)
        except duckdb.Error as exc:
            raise QueryError(str(exc)) from exc
        return self._reader.schema

    def next(self) -> pa.RecordBatch | None:
        if self._reader is None:
            raise QueryError("The query has not been opened.")
        try:
            return self._reader.read_next_batch()
        except StopIteration:
            return None
        except (duckdb.Error, pa.ArrowException, OSError) as exc:
            raise QueryError(str(exc)) from exc

    def stop(self) -> None:
        self._conn.interrupt()

    def close(self) -> None:
        self._reader = None
        self._conn.close()


class DuckDBEngine:
    dialect: ClassVar[str] = "duckdb"

    def __init__(
        self,
        *,
        memory_limit_mb: int = 1024,
        threads: int = 4,
        temp_dir: Path | None = None,
        data_root: Path | None = None,
    ) -> None:
        self._memory_limit_mb = memory_limit_mb
        self._threads = threads
        # DuckDB spills large sorts and joins to disk; its default (".tmp" in the
        # working directory) is not writable in the container.
        self._temp_dir = temp_dir or Path(tempfile.gettempdir()) / "opsis-duckdb"
        # Where snapshots are (the data folder): a query reads no file outside it.
        self._data_root = data_root

    def _connect(
        self, query: CompiledQuery, threads: int | None = None
    ) -> duckdb.DuckDBPyConnection:
        conn = locked.connect()
        try:
            files = query.files
            if files is None:
                files = tuple(
                    locked.files_read(locked.serialized(conn, query.sql), self._data_root)
                )
            locked.lock(
                conn,
                files,
                memory_limit_mb=self._memory_limit_mb,
                threads=threads or self._threads,
                temp_dir=self._temp_dir,
            )
        except locked.LockError as exc:
            conn.close()
            raise QueryError(str(exc)) from None
        except BaseException:
            conn.close()
            raise
        return conn

    def execute(self, query: CompiledQuery) -> QueryResult:
        started = time.monotonic()
        conn = self._connect(query)
        timed_out = threading.Event()

        def stop() -> None:
            timed_out.set()
            conn.interrupt()

        timer = threading.Timer(query.timeout_s, stop)
        timer.start()
        try:
            table = conn.sql(query.sql).to_arrow_table()
        except duckdb.Error as exc:
            if timed_out.is_set():
                raise QueryTimeoutError(
                    f"The query took longer than {query.timeout_s:g} seconds and was stopped."
                ) from None
            raise QueryError(str(exc)) from exc
        finally:
            timer.cancel()
            conn.close()
        truncated = table.num_rows > query.row_limit
        if truncated:
            table = table.slice(0, query.row_limit)
        elapsed = (time.monotonic() - started) * 1000
        return QueryResult(table, table.num_rows, truncated, round(elapsed, 1))

    def read(self, query: CompiledQuery, rows: int, *, threads: int | None = None) -> DuckDBRows:
        return DuckDBRows(self._connect(query, threads), query.sql, rows)

    def describe(self, table: TableRef) -> list[ColumnSpec]:
        first = sorted(Path(table.path).glob("part-*.parquet"))[0]
        return [ColumnSpec(f.name, column_type_of(f.type)) for f in pq.read_schema(first)]

    def row_count(self, table: TableRef) -> int:
        files = sorted(Path(table.path).glob("part-*.parquet"))
        return sum(pq.read_metadata(f).num_rows for f in files)

    def close(self) -> None:
        return None


class ResultCache:
    """A small thread-safe LRU of query results, held in this process.

    Entries never need explicit invalidation: the key is derived from the SQL,
    which names the snapshot directory, so a refresh simply stops hitting the
    old entries and they age out.
    """

    def __init__(self, max_entries: int = 200) -> None:
        self._max = max_entries
        self._items: OrderedDict[str, QueryResult] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get_or_run(self, key: str, run: Callable[[], QueryResult]) -> QueryResult:
        with self._lock:
            cached = self._items.get(key)
            if cached is not None:
                self._items.move_to_end(key)
                self.hits += 1
                return replace(cached, cache_hit=True, elapsed_ms=0.0)
            self.misses += 1
        result = run()  # outside the lock: slow queries must not block others
        if self._max > 0:
            with self._lock:
                self._items[key] = result
                self._items.move_to_end(key)
                while len(self._items) > self._max:
                    self._items.popitem(last=False)
        return result

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
