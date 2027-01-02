"""What a script gets from Opsis.

    import opsis
    import requests

    answer = requests.get(
        "https://api.example.com/orders",
        headers={"Authorization": f"Bearer {opsis.secret('API_KEY')}"},
        timeout=60,
    )
    answer.raise_for_status()
    opsis.save("orders", answer.json())

opsis.save(table, rows)     Adds rows to a table of this run. Rows are dictionaries (one, a
                            list or a generator), a pandas DataFrame or an Arrow table. Call
                            it as often as you like: once for each page of an API, say.
opsis.secret(name)          One of the script's keys.
opsis.set_secret(name, v)   Replaces a key, for an API that hands out a new one each time.
opsis.state                 A dictionary that the next run gets back, such as the date up to
                            which everything was loaded. Kept only when the run succeeds.
opsis.testing               True in a test run, which keeps the first 1,000 rows of a table.

What a script prints is its log.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

__all__ = ["save", "secret", "set_secret", "state", "testing"]

state: dict[str, Any] = {}
testing: bool = False

_CHUNK = 10_000  # dictionaries are turned into columns this many at a time
_PART = 1_000_000  # rows in one file
_MAX_TABLES = 200
_MAX_COLUMNS = 2_000
_MAX_STATE = 1_000_000  # characters
_INT64 = range(-(2**63), 2**63)

_secrets: dict[str, str] = {}
_changed: dict[str, str] = {}
_tables: dict[str, _Table] = {}
_folder = Path("out")
_keep: int | None = None
_REQUIRED: Any = object()


def secret(name: str, default: Any = _REQUIRED) -> Any:
    """The key called `name`, as entered on the script's page."""
    if name in _secrets:
        return _secrets[name]
    if default is not _REQUIRED:
        return default
    known = ", ".join(sorted(_secrets)) or "none yet"
    raise KeyError(f"This script has no key called {name!r} (it has: {known}). Add it under Keys.")


def set_secret(name: str, value: str) -> None:
    """Replaces a key of this script for the next runs, also when this run fails later on.
    A test run does not keep it."""
    if name not in _secrets:
        raise KeyError(f"This script has no key called {name!r}. Add it under Keys first.")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("A key is text, and not empty.")
    _secrets[name] = value
    _changed[name] = value
    _write_json("secrets.json", _changed)


def save(table: str, rows: Any) -> int:
    """Adds rows to the table `table`, and says how many they were."""
    if not isinstance(table, str) or not table.strip():
        raise TypeError('Name the table first, for example opsis.save("orders", rows).')
    name = table.strip()
    if len(name) > 200:
        raise ValueError("The name of a table has at most 200 characters.")
    found = _tables.get(name)
    if found is None:
        if len(_tables) >= _MAX_TABLES:
            raise ValueError(f"A script can fill at most {_MAX_TABLES} tables.")
        found = _tables[name] = _Table(name, _folder / "tables" / str(len(_tables)), _keep)
    return found.add(rows)


# ---- for the harness -----------------------------------------------------------------------


def _begin(request: Mapping[str, Any], folder: Path) -> None:
    global state, testing, _folder, _keep
    state = dict(request.get("state") or {})
    testing = bool(request.get("testing"))
    _keep = int(request.get("keep") or 1000) if testing else None
    _folder = folder
    _secrets.clear()
    _secrets.update(request.get("secrets") or {})
    _changed.clear()
    _tables.clear()


def _finish() -> dict[str, Any]:
    """Writes what is still waiting, and describes the run's tables."""
    for table in _tables.values():
        table.close()
    try:
        kept = json.dumps(state, default=_plain_json, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "opsis.state can hold text, numbers, true or false, lists and dictionaries "
            f"with text as their keys ({exc})."
        ) from None
    if not isinstance(state, Mapping):
        raise TypeError("opsis.state has to stay a dictionary.")
    if len(kept) > _MAX_STATE:
        raise ValueError("opsis.state is for a few values, and has more than a million characters.")
    return {
        "tables": [
            {
                "name": t.name,
                "rows": t.rows,
                "kept": t.kept,
                "parts": t.parts,
                "columns": list(t._types),
            }
            for t in _tables.values()
        ],
        "state": json.loads(kept),
    }


def _write_json(name: str, value: Any) -> None:
    path = _folder / name
    waiting = path.with_suffix(".tmp")
    waiting.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    waiting.replace(path)


# ---- tables --------------------------------------------------------------------------------


class _Table:
    """One table of the run: rows go to numbered Parquet files, each in the types that its
    rows have. Opsis brings the files to one type per column when it loads them."""

    def __init__(self, name: str, folder: Path, keep: int | None) -> None:
        self.name = name
        self.folder = folder
        self.keep = keep
        self.rows = 0  # as given
        self.kept = 0  # as stored: a test run keeps the first ones
        self.parts = 0
        self._waiting: list[dict[str, Any]] = []
        self._types: dict[str, Any] = {}  # column -> its type so far, in order
        self._writer: Any = None
        self._in_part = 0

    def add(self, rows: Any) -> int:
        before = self.rows
        arrow = _as_arrow(rows)
        if arrow is not None:
            self._flush()
            for piece in arrow:
                self.rows += piece.num_rows
                piece = piece.slice(0, self._room(piece.num_rows))
                if piece.num_rows or not self._types:
                    self._write(piece)
            return self.rows - before
        if isinstance(rows, Mapping):
            rows = [rows]
        if isinstance(rows, str | bytes) or not isinstance(rows, Iterable):
            raise TypeError(self._help(rows))
        for row in rows:
            if not isinstance(row, Mapping):
                raise TypeError(self._help(row))
            self.rows += 1
            if self._room(1):
                # A copy: a script may fill the same dictionary again for its next row.
                self._waiting.append({str(key): value for key, value in row.items()})
                self.kept += 1
                if len(self._waiting) >= _CHUNK:
                    self._flush()
        return self.rows - before

    def close(self) -> None:
        self._flush()
        self._end_part()

    def _room(self, wanted: int) -> int:
        """How many more rows are kept."""
        return wanted if self.keep is None else max(0, min(wanted, self.keep - self.kept))

    def _help(self, given: Any) -> str:
        return (
            f"opsis.save({self.name!r}, ...) takes rows as dictionaries, such as "
            '[{"id": 1, "name": "A"}], or a pandas DataFrame or an Arrow table. '
            f"This is a {type(given).__name__}."
        )

    def _flush(self) -> None:
        """The dictionaries so far, as columns."""
        rows, self._waiting = self._waiting, []
        if not rows:
            return
        import pyarrow as pa

        names = dict.fromkeys(self._types)
        for row in rows:
            names.update(dict.fromkeys(row))
        self._check(names)
        arrays = [_array([row.get(name) for row in rows]) for name in names]
        self.kept -= len(rows)  # counted again below
        self._write(pa.table(arrays, names=list(names)))

    def _check(self, names: Iterable[str]) -> None:
        if len(list(names)) > _MAX_COLUMNS:
            raise ValueError(
                f"The table {self.name!r} has more than {_MAX_COLUMNS:,} columns. Are values "
                "used as names somewhere?"
            )

    def _write(self, table: Any) -> None:
        import pyarrow as pa
        import pyarrow.parquet as pq

        self._check(table.column_names)
        columns, fields = [], []
        for name, column in zip(table.column_names, table.columns, strict=True):
            column = _stored(column)
            before = self._types.get(name)
            if before is not None and column.type != before:
                column = _towards(column, before)
            if before is None or not pa.types.is_null(column.type):
                self._types[name] = column.type
            columns.append(column)
            fields.append(pa.field(name, column.type))
        schema = pa.schema(fields)
        if self._writer is not None and not self._writer.schema.equals(schema):
            self._end_part()
        for start in range(0, max(table.num_rows, 1), _PART):
            piece = pa.table(columns, schema=schema).slice(start, _PART)
            if self._writer is None:
                self.folder.mkdir(parents=True, exist_ok=True)
                path = self.folder / f"part-{self.parts:05d}.parquet"
                self._writer = pq.ParquetWriter(path, schema, compression="zstd")
                self.parts += 1
            self._writer.write_table(piece, row_group_size=122_880)
            self._in_part += piece.num_rows
            if self._in_part >= _PART:
                self._end_part()
        self.kept += table.num_rows

    def _end_part(self) -> None:
        if self._writer is not None:
            self._writer.close()
        self._writer, self._in_part = None, 0


def _as_arrow(rows: Any) -> Iterable[Any] | None:
    """Arrow tables, when that is what these rows are or can turn into."""
    kind = type(rows).__module__.partition(".")[0]
    if kind not in ("pandas", "pyarrow", "polars"):
        return None
    import pyarrow as pa

    if kind == "pandas":
        return [_from_pandas(rows)]
    if kind == "polars":
        rows = rows.collect() if hasattr(rows, "collect") else rows
        rows = rows.to_arrow()
    if isinstance(rows, pa.RecordBatch):
        rows = pa.Table.from_batches([rows])
    if isinstance(rows, pa.Table):
        return [rows.rename_columns(_distinct(rows.column_names))]
    if isinstance(rows, pa.RecordBatchReader):
        return (pa.Table.from_batches([batch]) for batch in rows)
    raise TypeError(f"opsis.save() cannot store a {type(rows).__name__}. Give it an Arrow table.")


def _from_pandas(frame: Any) -> Any:
    import pandas as pd
    import pyarrow as pa

    if isinstance(frame, pd.Series):
        frame = frame.to_frame()
    if not isinstance(frame, pd.DataFrame):
        raise TypeError(f"opsis.save() cannot store a pandas {type(frame).__name__}.")
    if any(name is not None for name in frame.index.names):
        frame = frame.reset_index()  # a named index, as groupby() leaves it, is a column
    names = _distinct([" ".join(map(str, n)) if isinstance(n, tuple) else str(n) for n in frame])
    arrays = []
    for position in range(frame.shape[1]):
        column = frame.iloc[:, position]
        if column.dtype == object:
            arrays.append(_array(column.tolist()))
            continue
        try:
            found = pa.array(column, from_pandas=True)
        except (pa.ArrowInvalid, pa.ArrowTypeError, pa.ArrowNotImplementedError):
            found = _array(column.tolist())
        arrays.append(found)
    return pa.table(arrays, names=names) if arrays else pa.table({})


def _distinct(names: Iterable[str]) -> list[str]:
    seen: dict[str, None] = {}
    for index, name in enumerate(names):
        name = str(name).strip() or f"column_{index + 1}"
        candidate, n = name, 2
        while candidate in seen:
            candidate, n = f"{name}_{n}", n + 1
        seen[candidate] = None
    return list(seen)


# ---- values --------------------------------------------------------------------------------


def _plain_json(value: Any) -> Any:
    """For json.dumps: values that JSON has no word for."""
    if isinstance(value, set | frozenset):
        return list(value)
    value = _plain(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _clean(value: Any) -> Any:
    """Nested values without NaN, which is no JSON."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, Mapping):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [_clean(v) for v in value]
    return value


def _plain(value: Any) -> Any:
    """A value as None, text, a number, true or false, or a date. Nested ones are JSON text."""
    kind = type(value)
    if value is None or kind is str or kind is bool or kind is int:
        return value
    if kind is float:
        return None if math.isnan(value) else value
    if isinstance(value, Decimal):
        return None if value.is_nan() else value
    if isinstance(value, Enum):
        return _plain(value.value)
    if kind.__name__ in ("NaTType", "NAType"):  # pandas, for a value that is not there
        return None
    if isinstance(value, datetime):
        return value.to_pydatetime(warn=False) if hasattr(value, "to_pydatetime") else value
    if isinstance(value, date | str | bool | int):
        return value
    if isinstance(value, Mapping | list | tuple | set | frozenset):
        return json.dumps(_clean(value), default=_plain_json, ensure_ascii=False)
    if isinstance(value, bytes | bytearray | memoryview):
        raw = bytes(value)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return "0x" + raw.hex()
    if isinstance(value, timedelta):
        return _duration(value)
    if isinstance(value, time):
        return value.isoformat()
    if hasattr(value, "tolist"):  # NumPy: a number, or an array
        return _plain(value.tolist())
    return str(value)


def _duration(value: timedelta) -> str:
    sign, value = ("-", -value) if value < timedelta(0) else ("", value)
    seconds = value.days * 86_400 + value.seconds
    text = f"{sign}{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
    return text + (f".{value.microseconds:06d}" if value.microseconds else "")


def _text(value: Any) -> str | None:
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _array(raw: list[Any]) -> Any:
    """Python values as one Arrow column: in their own type when they share one, as text
    when they do not."""
    import pyarrow as pa

    values = [_plain(value) for value in raw]
    kinds = {bool if isinstance(v, bool) else type(v) for v in values if v is not None}
    try:
        if not kinds:
            return pa.nulls(len(values))
        if kinds == {bool}:
            return pa.array(values, pa.bool_())
        if all(issubclass(kind, int) for kind in kinds) and bool not in kinds:
            if all(v is None or v in _INT64 for v in values):
                return pa.array(values, pa.int64())
        elif all(issubclass(kind, int | float) for kind in kinds) and bool not in kinds:
            return pa.array([None if v is None else float(v) for v in values], pa.float64())
        elif all(issubclass(kind, int | float | Decimal) for kind in kinds) and bool not in kinds:
            return _numbers(values, kinds)
        elif all(issubclass(kind, datetime | date) for kind in kinds):
            found = _dates(values, kinds)
            if found is not None:
                return found
    except (pa.ArrowInvalid, pa.ArrowTypeError, OverflowError):
        pass  # as text, below
    return pa.array([_text(value) for value in values], pa.string())


def _numbers(values: list[Any], kinds: set[type]) -> Any:
    import pyarrow as pa

    whole, scale = 1, 0
    for value in values:
        if isinstance(value, Decimal) and value.is_finite():
            parts = value.as_tuple()
            scale = max(scale, -int(parts.exponent))
            whole = max(whole, len(parts.digits) + int(parts.exponent))
        elif isinstance(value, int):
            whole = max(whole, len(str(abs(value))))
    finite = all(v is None or not isinstance(v, Decimal) or v.is_finite() for v in values)
    if float not in kinds and finite and whole + scale <= 38:
        kept = [None if v is None else Decimal(v) for v in values]
        return pa.array(kept, pa.decimal128(38, scale))
    return pa.array([None if v is None else float(v) for v in values], pa.float64())


def _dates(values: list[Any], kinds: set[type]) -> Any | None:
    import pyarrow as pa

    if not any(issubclass(kind, datetime) for kind in kinds):
        return pa.array(values, pa.date32())
    moments = [
        v if v is None or isinstance(v, datetime) else datetime(v.year, v.month, v.day)
        for v in values
    ]
    aware = {v.tzinfo is not None for v in moments if v is not None}
    if aware == {True}:
        moved = [None if v is None else v.astimezone(timezone.utc) for v in moments]
        return pa.array(moved, pa.timestamp("us", tz="UTC"))
    return pa.array(moments, pa.timestamp("us")) if aware == {False} else None


def _stored(column: Any) -> Any:
    """An Arrow column in one of the few types that Opsis stores."""
    import pyarrow as pa
    import pyarrow.compute as pc

    kind, is_ = column.type, pa.types
    if is_.is_dictionary(kind):
        return _stored(column.cast(kind.value_type))
    if is_.is_null(kind) or is_.is_string(kind) or is_.is_boolean(kind) or is_.is_date32(kind):
        return column
    if is_.is_large_string(kind) or is_.is_string_view(kind):
        return column.cast(pa.string())
    if is_.is_integer(kind):
        try:
            return column.cast(pa.int64())
        except pa.ArrowInvalid:  # beyond 64 bits with a sign
            return column.cast(pa.string())
    if is_.is_floating(kind):
        column = column.cast(pa.float64())
        return pc.if_else(pc.is_nan(column), pa.scalar(None, pa.float64()), column)
    if is_.is_decimal(kind):
        try:
            return column.cast(pa.decimal128(38, max(kind.scale, 0)))
        except pa.ArrowInvalid:
            return column.cast(pa.float64())
    if is_.is_date64(kind):
        return column.cast(pa.date32())
    if is_.is_timestamp(kind):
        return column.cast(pa.timestamp("us", tz="UTC" if kind.tz else None), safe=False)
    return pa.chunked_array([_array(column.to_pylist())])  # lists, structures, times, bytes


def _towards(column: Any, before: Any) -> Any:
    """The column in the type that its table has had so far, when nothing is lost by it. So
    a page without a value, or with whole numbers only, does not start another file."""
    import pyarrow as pa

    kind = column.type
    if pa.types.is_null(kind):
        return column.cast(before)
    if pa.types.is_integer(kind) and (pa.types.is_floating(before) or pa.types.is_decimal(before)):
        try:
            return column.cast(before)
        except pa.ArrowInvalid:
            return column
    return column
