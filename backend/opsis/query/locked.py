"""The locked DuckDB connection every query runs on (ADR-032, gate 4).

Each query gets its own in-memory connection, set up and then locked before the
query runs:

- `allowed_paths` lists exactly the Parquet files the query reads (never a folder:
  with `allowed_directories`, `COPY ... TO` could still write into it);
- `enable_external_access = false`: no other file, no URL, no `ATTACH`;
- extensions are neither installed nor loaded, and no name is looked up among the
  Python process's variables (replacement scans are off);
- the memory limit, threads, temp directory (for spilling) and timezone are set;
- `lock_configuration = true`, so the query cannot change any of it.

The files come from the caller when it knows them (the SQL that people write is
built by `opsis.transforms.gates`, which lists its inputs' files), or else from the
query's own `read_parquet` calls, which Opsis wrote (semantic queries, previews):
each must be a snapshot file under the data folder, named as Opsis names them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import duckdb

# A snapshot's data files: <data>/datasets/<dataset>/<snapshot>/part-00000.parquet.
PART = re.compile(r"part-\d{5}\.parquet")


class LockError(Exception):
    """The query names a file it may not read, or reads files in a way Opsis does not
    write. The message is safe to show."""


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _walk(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def serialized(conn: duckdb.DuckDBPyConnection, sql: str) -> dict[str, Any]:
    """DuckDB's own parse of `sql` (json_serialize_sql), which reads nothing."""
    text = conn.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()
    assert text is not None
    tree: dict[str, Any] = json.loads(text[0])
    return tree


def _constants(node: Any) -> list[Any]:
    """The values of a read_parquet argument: one constant, or a list of them."""
    if isinstance(node, dict) and node.get("class") == "CONSTANT":
        return [node["value"].get("value")]
    if (
        isinstance(node, dict)
        and node.get("class") == "FUNCTION"
        and node.get("function_name") == "list_value"
    ):
        found: list[Any] = []
        for child in node.get("children") or []:
            found += _constants(child)
        return found
    raise LockError("A query may read Parquet files only from a list of their names.")


def files_read(tree: dict[str, Any], root: Path | None) -> list[str]:
    """The files a parsed query reads with read_parquet, each checked to be a snapshot
    file under `root` (when given). Any other table function is refused."""
    if tree.get("error"):
        raise LockError(str(tree.get("error_message") or "The query could not be parsed."))
    found: list[str] = []
    for node in _walk(tree.get("statements") or []):
        if node.get("type") != "TABLE_FUNCTION":
            continue
        function = node.get("function") or {}
        if function.get("function_name") != "read_parquet":
            raise LockError(f"The table function {function.get('function_name')!r} is not allowed.")
        children = function.get("children") or []
        if not children:
            raise LockError("read_parquet needs the files to read.")
        for value in _constants(children[0]):
            if not isinstance(value, str) or not PART.fullmatch(Path(value).name):
                raise LockError("A query may read only the data files of snapshots.")
            if root is not None:
                resolved = Path(value).resolve()
                if not resolved.is_relative_to(root.resolve()):
                    raise LockError("A query may read only the data files of snapshots.")
            found.append(value)
    return found


def lock(
    conn: duckdb.DuckDBPyConnection,
    files: Sequence[str],
    *,
    memory_limit_mb: int,
    threads: int,
    temp_dir: Path | None,
) -> None:
    """Set the connection up and lock it: from here it reads `files` and nothing else."""
    conn.execute(f"SET memory_limit = '{int(memory_limit_mb)}MB'")
    conn.execute(f"SET threads = {int(threads)}")
    if temp_dir is not None:
        # DuckDB spills large sorts and joins here; set before the lock.
        temp_dir.mkdir(parents=True, exist_ok=True)
        conn.execute(f"SET temp_directory = {_literal(str(temp_dir))}")
    # Timezone conversions are always explicit in the SQL; never ambient.
    conn.execute("SET TimeZone = 'UTC'")
    # A name the query reads is never looked up among the Python process's variables.
    conn.execute("SET python_enable_replacements = false")
    if files:
        listed = ", ".join(_literal(str(f)) for f in sorted(set(files)))
        conn.execute(f"SET allowed_paths = [{listed}]")
    conn.execute("SET enable_external_access = false")
    conn.execute("SET lock_configuration = true")


def connect() -> duckdb.DuckDBPyConnection:
    """A new in-memory connection that installs and loads no extension."""
    return duckdb.connect(
        ":memory:",
        config={"autoinstall_known_extensions": False, "autoload_known_extensions": False},
    )
