"""People's SQL on a locked DuckDB connection: builds, step previews and SQL Lab
(ADR-032 gate 4, ADR-040).

- `Session` is one locked connection (gate 4) with a deadline. A preview or SQL Lab
  query first makes a table of each input whose rows are limited for the person
  (`compile.Input.materialized`), then runs.
- `StepError` is what a failure says: its kind, DuckDB's message, and for an error in
  the SQL itself (parser, binder, catalog) the line and column. Errors about the data
  (a failed cast, a value out of range) may quote a value from a row, so they are
  `data_free = False`: shown only to people who may see every row the query read.
- `diagnose` finds the first step of a transform that DuckDB cannot bind, on empty
  tables of its inputs' columns, so the place in the step's own text is exact.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa

from opsis.query import locked
from opsis.transforms import compile, gates
from opsis.transforms.gates import Refused

# Errors in the SQL, which say nothing about the rows.
DATA_FREE = {"parser", "binder", "catalog", "not_implemented", "gate", "lock", "names"}
KINDS = {
    "ParserException": "parser",
    "SyntaxException": "parser",
    "BinderException": "binder",
    "CatalogException": "catalog",
    "NotImplementedException": "not_implemented",
    "ConversionException": "conversion",
    "OutOfRangeException": "out_of_range",
    "InvalidInputException": "invalid_input",
    "TypeMismatchException": "type",
    "OutOfMemoryException": "memory",
    "InterruptException": "timeout",
    "PermissionException": "lock",
    "IOException": "lock",
    "HTTPException": "lock",
}
TITLES = {
    "parser": "Syntax error",
    "binder": "Binder error",
    "catalog": "Catalog error",
    "not_implemented": "Not supported",
    "conversion": "Conversion error",
    "out_of_range": "Value out of range",
    "invalid_input": "Invalid input",
    "type": "Type mismatch",
    "memory": "Out of memory",
    "timeout": "Took too long",
    "lock": "Not allowed",
    "gate": "Not allowed",
    "names": "Column names",
    "error": "Error",
}
LINE = re.compile(r"\n\nLINE (\d+): ([^\n]*)\n( *)\^")


@dataclass(frozen=True)
class StepError:
    kind: str
    message: str
    line: int | None = None
    column: int | None = None

    @property
    def data_free(self) -> bool:
        return self.kind in DATA_FREE

    @property
    def title(self) -> str:
        return TITLES.get(self.kind, "Error")

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "title": self.title,
            "message": self.message,
            "line": self.line,
            "column": self.column,
            "dataFree": self.data_free,
        }


class RunFailed(Exception):
    def __init__(self, error: StepError) -> None:
        super().__init__(error.message)
        self.error = error


def position(message: str, text: str) -> tuple[int | None, int | None]:
    """The line and column (from 1) that DuckDB's message points at in `text`."""
    match = LINE.search(message)
    if match is None:
        return None, None
    number = int(match.group(1))
    shown = match.group(2)
    caret = len(match.group(3)) - len(f"LINE {number}: ")
    lines = text.split("\n")
    if not 1 <= number <= len(lines):
        return None, None
    lead = 3 if shown.startswith("...") else 0
    core = shown[lead:]
    if core.endswith("..."):
        core = core[:-3]
    at = lines[number - 1].find(core) if core else -1
    if at < 0 or caret < lead:
        return number, None
    return number, at + (caret - lead) + 1


def error_of(exc: BaseException, text: str | None = None) -> StepError:
    """A DuckDB error as a StepError; the position only when `text` is what ran."""
    kind = KINDS.get(type(exc).__name__, "error")
    full = str(exc)
    message = full.split("\n\nLINE ")[0].strip()
    line, column = position(full, text) if text is not None else (None, None)
    return StepError(kind, message[:1000], line, column)


class Session:
    """One locked connection (gate 4) that reads `files` and nothing else, stopped at
    `timeout_s` seconds. Use it in a `with` block."""

    def __init__(
        self,
        files: Sequence[str],
        *,
        memory_limit_mb: int,
        threads: int,
        temp_dir: Path | None,
        timeout_s: float,
    ) -> None:
        self.timeout_s = timeout_s
        self.memory_limit_mb = memory_limit_mb
        self.conn = locked.connect()
        try:
            locked.lock(
                self.conn,
                files,
                memory_limit_mb=memory_limit_mb,
                threads=threads,
                temp_dir=temp_dir,
            )
        except BaseException:
            self.conn.close()
            raise
        self.timed_out = threading.Event()
        self._timer = threading.Timer(timeout_s, self._stop)
        self._timer.daemon = True
        self._timer.start()

    def _stop(self) -> None:
        self.timed_out.set()
        self.conn.interrupt()

    def __enter__(self) -> Session:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._timer.cancel()
        self.conn.close()

    def _failed(self, exc: BaseException, text: str | None) -> RunFailed:
        if self.timed_out.is_set():
            return RunFailed(
                StepError(
                    "timeout",
                    f"It took longer than {self.timeout_s:g} seconds and was stopped.",
                )
            )
        error = error_of(exc, text)
        if error.kind == "memory":
            error = StepError(
                "memory", f"It needed more memory than its limit ({self.memory_limit_mb} MB)."
            )
        return RunFailed(error)

    def _check_time(self) -> None:
        if self.timed_out.is_set():
            raise self._failed(RuntimeError("timeout"), None)

    def execute(self, sql: str, *, text: str | None = None) -> None:
        """Run one statement to the end, keeping nothing (`text`: what the person wrote,
        when that is what runs, so the error's place is in it)."""
        self._check_time()
        try:
            self.conn.execute(sql)
        except duckdb.Error as exc:
            raise self._failed(exc, text) from None

    def table(self, sql: str) -> pa.Table:
        self._check_time()
        try:
            return self.conn.sql(sql).to_arrow_table()
        except duckdb.Error as exc:
            raise self._failed(exc, None) from None

    def scalar(self, sql: str) -> Any:
        self._check_time()
        try:
            row = self.conn.execute(sql).fetchone()
        except duckdb.Error as exc:
            raise self._failed(exc, None) from None
        return row[0] if row else None

    def describe(self, sql: str) -> list[tuple[str, str]]:
        """The columns a query returns (name, DuckDB type), bound but not run."""
        self._check_time()
        try:
            relation = self.conn.sql(sql)
        except duckdb.Error as exc:
            raise self._failed(exc, None) from None
        pairs = zip(relation.columns, relation.types, strict=True)
        return [(name, str(kind)) for name, kind in pairs]

    def batches(self, sql: str, rows: int = 100_000) -> Iterator[pa.RecordBatch]:
        """The query's rows, a batch at a time."""
        self._check_time()
        try:
            reader = self.conn.execute(sql).to_arrow_reader(rows)
        except duckdb.Error as exc:
            raise self._failed(exc, None) from None
        while True:
            try:
                batch = reader.read_next_batch()
            except StopIteration:
                return
            except duckdb.Error as exc:
                raise self._failed(exc, None) from None
            except pa.ArrowException as exc:
                if self.timed_out.is_set():
                    raise self._failed(exc, None) from None
                raise RunFailed(StepError("error", str(exc)[:500])) from None
            yield batch

    def materialize(self, tables: Sequence[tuple[str, str]]) -> None:
        """Make the inputs' tables. A failure here is in Opsis's own SQL (a rule that
        cannot run on some row, say), so its message is never shown: it could quote a
        hidden row."""
        for name, sql in tables:
            quoted = '"' + name.replace('"', '""') + '"'
            try:
                self.execute(f"CREATE TEMP TABLE {quoted} AS {sql}")
            except RunFailed as exc:
                if exc.error.kind in ("timeout", "memory"):
                    raise
                table = name.removeprefix(compile.INPUT_PREFIX)
                raise RunFailed(
                    StepError(
                        "error",
                        f"Your rows of {table} could not be read: a row-level security "
                        f"rule failed ({exc.error.title}). Ask an admin to check its rules.",
                    )
                ) from None


# ---- finding the step that fails -----------------------------------------------------


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def diagnose(
    session: Session,
    steps: Sequence[tuple[int, str, gates.Checked]],
    inputs: Mapping[str, compile.Input],
) -> tuple[int, StepError] | None:
    """The first step (its index, and why) that DuckDB cannot bind, or None.

    Each step's own text runs, on empty tables named after its inputs and `prev` (the
    columns of the step before), so the line and column are in what the person wrote.
    No row is read: the tables are empty. `steps` is (index, text, checked) for each
    step switched on, in order."""
    made: set[str] = set()
    for name, item in inputs.items():
        shape = f"SELECT * FROM ({compile.sql_of(item.scan)}) AS __opsis_shape LIMIT 0"
        if schema := gates.schema_of(name):
            session.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
            table = f"{schema}.{_quoted(gates.base_name(name))}"
            session.execute(f"CREATE TABLE {table} AS {shape}")
        else:
            session.execute(f"CREATE TEMP TABLE {_quoted(name)} AS {shape}")
        made.add(name)
    for position_in_order, (index, text, checked) in enumerate(steps):
        visible = made | ({gates.PREV} if position_in_order > 0 else set())
        try:
            gates.check_duckdb(text, files=(), tables=visible, conn=session.conn)
        except Refused as exc:
            return index, StepError("gate", exc.message)
        try:
            session.execute(text, text=text)
        except RunFailed as exc:
            return index, exc.error
        if position_in_order < len(steps) - 1:
            # The next step's prev: this step's columns (as sqlglot writes the step).
            shape = compile.sql_of(checked.tree)
            session.execute(
                f"CREATE TEMP TABLE __opsis_next AS SELECT * FROM ({shape}) AS __opsis_shape "
                "LIMIT 0"
            )
            session.execute(f"DROP TABLE IF EXISTS {gates.PREV}")
            session.execute(f"ALTER TABLE __opsis_next RENAME TO {gates.PREV}")
    return None


def failing_step(
    session: Session,
    checked: Sequence[gates.Checked],
    inputs: Mapping[str, compile.Input],
) -> int | None:
    """Which step (its position among the steps switched on) fails on the data: each
    chain of steps is read to the end in turn until one fails. None when none does, or
    when the time ran out first."""
    for upto in range(len(checked)):
        query, used = compile.chain(checked, inputs, upto=upto)
        sql = compile.sql_of(query)
        try:
            for _batch in session.batches(sql):
                pass
        except RunFailed as exc:
            if exc.error.kind == "timeout":
                return None
            return upto
    return None


# ---- output columns ----------------------------------------------------------------------

# DuckDB types a snapshot stores as they are (the semantic layer's types); any other
# (lists, structs, maps, intervals, blobs, UUIDs, times...) is stored as text.
STORED = re.compile(
    r"^(BOOLEAN|TINYINT|SMALLINT|INTEGER|BIGINT|HUGEINT|UTINYINT|USMALLINT|UINTEGER|UBIGINT"
    r"|FLOAT|DOUBLE|DECIMAL\(\d+,\d+\)|DATE|TIMESTAMP|TIMESTAMP_S|TIMESTAMP_MS|TIMESTAMP_NS"
    r"|TIMESTAMP WITH TIME ZONE|VARCHAR)$"
)


def stored_type(kind: str) -> bool:
    return bool(STORED.match(kind.upper()))


def duplicate_names(columns: Sequence[tuple[str, str]]) -> list[str]:
    """Output names that differ only by letter case (or not at all)."""
    seen: dict[str, str] = {}
    found: list[str] = []
    for name, _ in columns:
        key = name.lower()
        if key in seen and seen[key] not in found:
            found.append(seen[key])
        seen.setdefault(key, name)
    return found


def stored_query(sql: str, columns: Sequence[tuple[str, str]]) -> tuple[str, list[str]]:
    """The query as a snapshot stores it: columns of other types made text (and
    HUGEINT a 38-digit decimal). Returns the SQL and the columns converted."""
    converted = [name for name, kind in columns if not stored_type(kind)]
    huge = [name for name, kind in columns if kind.upper() == "HUGEINT"]
    if not converted and not huge:
        return sql, []
    parts = []
    for name, _kind in columns:
        column = _quoted(name)
        if name in converted:
            parts.append(f"CAST({column} AS VARCHAR) AS {column}")
        elif name in huge:
            parts.append(f"CAST({column} AS DECIMAL(38,0)) AS {column}")
        else:
            parts.append(column)
    return f"SELECT {', '.join(parts)} FROM ({sql}\n) AS __opsis_out", converted
