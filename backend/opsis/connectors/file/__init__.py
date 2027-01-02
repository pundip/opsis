"""CSV and Excel upload connector.

Files are uploaded through the API first; this connector reads them from the uploads
directory. A CSV file is one stream. An Excel workbook has one stream per sheet. Files are
static, so only full refresh is supported.

A connection may have several files, such as one for each month. Together they are one table
(of workbooks: one for each sheet). Columns are matched by their name, without regard to case
or spaces around it; a file that lacks a column has no values there; and a column's type is one
that holds the values of every file.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, ClassVar

import duckdb
import pyarrow as pa

from opsis.connectors.base import (
    ColumnSpec,
    ColumnType,
    ConnectorError,
    ReadOptions,
    ReadResult,
    RefreshMode,
    StreamSpec,
    TestResult,
)
from opsis.connectors.convert import Conversion
from opsis.connectors.tabular import arrow_schema, rows_to_batch, unique_names
from opsis.storage import loading
from opsis.storage.files import distinct_names

CSV_SUFFIXES = {".csv", ".tsv", ".txt"}
EXCEL_SUFFIXES = {".xlsx", ".xlsm"}
ALLOWED_SUFFIXES = CSV_SUFFIXES | EXCEL_SUFFIXES
DELIMITERS = {"comma": ",", "semicolon": ";", "tab": "\t", "pipe": "|"}
FILE_COLUMN = "source_file"
_FILE = "\0"  # its place among the folded names of columns, which never look like this


def _folded(name: str) -> str:
    """Two columns, or two sheets, with names that differ only in this are the same one."""
    return re.sub(r"\s+", " ", name).strip().casefold()


@dataclass(frozen=True)
class _CsvFile:
    path: Path
    relation: duckdb.DuckDBPyRelation
    columns: dict[str, ColumnSpec]  # by folded name, each with its name in this file


def _folds(names: list[str]) -> list[str]:
    """Folded names. "a" and " a" in one file are two columns all the same."""
    found: list[str] = []
    for name in names:
        fold = _folded(name)
        found.append(name if fold in found else fold)
    return found


def _with_file(names: Collection[str]) -> str:
    """The name of the column that says which file a row came from."""
    return distinct_names([*names, FILE_COLUMN])[-1]


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _infer(values: list[Any]) -> ColumnType:
    present = [v for v in values if v is not None and v != ""]
    if not present:
        return ColumnType.STRING
    if all(isinstance(v, bool) for v in present):
        return ColumnType.BOOLEAN
    if all(isinstance(v, int) and not isinstance(v, bool) for v in present):
        return ColumnType.INTEGER
    if all(isinstance(v, int | float) and not isinstance(v, bool) for v in present):
        return ColumnType.FLOAT
    if all(isinstance(v, datetime) for v in present):
        midnight = all(v.time() == time(0) for v in present)
        return ColumnType.DATE if midnight else ColumnType.TIMESTAMP
    if all(isinstance(v, date) for v in present):
        return ColumnType.DATE
    return ColumnType.STRING


class FileConnector:
    id: ClassVar[str] = "file"
    name: ClassVar[str] = "CSV or Excel file"
    version: ClassVar[str] = "1.0.0"

    @classmethod
    def config_schema(cls) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["file"],
            "properties": {
                "file": {
                    "type": "string",
                    "title": "File",
                    "description": "A .csv, .tsv, .txt or .xlsx file. More files for the same "
                    "table, such as one for each month, are added on the dataset's page.",
                    "x-upload": True,
                    "minLength": 1,
                },
                "has_header": {
                    "type": "boolean",
                    "title": "First row is a header",
                    "default": True,
                },
                "delimiter": {
                    "type": "string",
                    "title": "CSV delimiter",
                    "enum": ["auto", *DELIMITERS],
                    "default": "auto",
                },
                "file_column": {
                    "type": "boolean",
                    "title": "Add a column with the file's name",
                    "description": f"Each row says in {FILE_COLUMN} which file it came from.",
                    "default": False,
                },
                # Kept by the dataset's page, where files are added and removed.
                "more_files": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                    "x-hidden": True,
                },
                # Names that stay whichever files come and go (services.connections). `table`:
                # the files are one table, and so is a workbook's only sheet, whatever it is
                # called. `sheets`: how the others are spelled.
                "table": {"type": "string", "minLength": 1, "x-hidden": True},
                "sheets": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                    "x-hidden": True,
                },
            },
        }

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self._uploads = Path(str(config.get("_uploads_dir", ""))).resolve()
        self._header = bool(config.get("has_header", True))
        self._named = bool(config.get("file_column", False))

    def _files(self) -> list[Path]:
        found = []
        for name in (self.config.get("file", ""), *(self.config.get("more_files") or [])):
            # The stored value is "<upload id>/<file name>". Never read outside the uploads dir.
            path = (self._uploads / str(name)).resolve()
            if path == self._uploads or not path.is_relative_to(self._uploads):
                raise ConnectorError("The uploaded file was not found. Upload it again.")
            if not path.is_file():
                raise ConnectorError(
                    f"The uploaded file {path.name} was not found. Upload it again."
                )
            if path.suffix.lower() not in ALLOWED_SUFFIXES:
                raise ConnectorError(f"Files of type {path.suffix} are not supported.")
            found.append(path)
        if len({path.suffix.lower() in EXCEL_SUFFIXES for path in found}) > 1:
            raise ConnectorError(
                "CSV files and Excel workbooks cannot be one table. Give each kind a connection "
                "of its own."
            )
        return found

    @property
    def _is_excel(self) -> bool:
        return self._files()[0].suffix.lower() in EXCEL_SUFFIXES

    def source_files(self) -> list[Path]:
        """The files themselves are what is kept as raw data (connectors.base.ReadsFile)."""
        return self._files()

    # ---- CSV: DuckDB sniffs the dialect and types over each whole file ---------

    def _csv_relation(
        self, conn: duckdb.DuckDBPyConnection, path: Path, as_written: Collection[str] = ()
    ) -> duckdb.DuckDBPyRelation:
        """One file's table. The columns in `as_written` are text, whatever they look like."""
        options: dict[str, Any] = {"header": self._header, "sample_size": -1}
        delimiter = DELIMITERS.get(str(self.config.get("delimiter", "auto")))
        if delimiter:
            options["delimiter"] = delimiter
        try:
            relation = conn.read_csv(str(path), **options)
            texts = {name: "VARCHAR" for name in relation.columns if name in as_written}
            if texts:
                relation = conn.read_csv(str(path), dtype=texts, **options)
            return relation
        except duckdb.Error as exc:
            raise ConnectorError(f"Could not read the CSV file {path.name}: {exc}") from exc

    def _csv_types(self, relation: duckdb.DuckDBPyRelation) -> list[ColumnSpec]:
        columns = []
        for name, dtype in zip(relation.columns, relation.types, strict=True):
            kind = str(dtype).upper()
            if kind == "BOOLEAN":
                ctype = ColumnType.BOOLEAN
            elif kind == "DATE":
                ctype = ColumnType.DATE
            elif kind in ("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "UTINYINT", "USMALLINT"):
                ctype = ColumnType.INTEGER
            elif kind in ("DOUBLE", "FLOAT", "HUGEINT", "UBIGINT", "UINTEGER") or kind.startswith(
                "DECIMAL"
            ):
                ctype = ColumnType.FLOAT
            elif kind.startswith("TIMESTAMP"):
                ctype = ColumnType.TIMESTAMP
            else:
                ctype = ColumnType.STRING
            columns.append(
                ColumnSpec(
                    name=name,
                    type=ctype,
                    source_type=kind.lower(),
                    # Values written with an offset ("...+10:00") identify an instant.
                    tz_aware=kind == "TIMESTAMP WITH TIME ZONE",
                )
            )
        return columns

    def _csv_table(
        self, conn: duckdb.DuckDBPyConnection, as_written: Collection[str] = ()
    ) -> tuple[dict[str, ColumnSpec], list[_CsvFile]]:
        """The columns of all files together, by folded name, and what each file has of them."""
        files = []
        for path in self._files():
            relation = self._csv_relation(conn, path)
            specs = self._csv_types(relation)
            folds = _folds([spec.name for spec in specs])
            files.append(_CsvFile(path, relation, dict(zip(folds, specs, strict=True))))
        table: dict[str, ColumnSpec] = {}
        for fold in dict.fromkeys(name for file in files for name in file.columns):
            having = [file for file in files if fold in file.columns]
            first = having[0].columns[fold]
            if first.name in as_written:
                table[fold] = replace(first, type=ColumnType.STRING, tz_aware=False)
                continue
            if len({(f.columns[fold].type, f.columns[fold].tz_aware) for f in having}) > 1:
                # A column without values in one file looks like text there, and says nothing.
                having = [file for file in having if self._has_values(file, fold)]
            merged: ColumnSpec | None = None
            for file in having:
                merged = loading.wider(merged, replace(file.columns[fold], name=first.name))
            table[fold] = merged or first
        return table, files

    @staticmethod
    def _has_values(file: _CsvFile, fold: str) -> bool:
        spec = file.columns[fold]
        if spec.type != ColumnType.STRING:
            return True
        found = file.relation.count(_quoted(spec.name)).fetchone()
        return bool(found and found[0])

    def _read_csv(self, options: ReadOptions) -> Iterator[pa.RecordBatch]:
        casts = {
            ColumnType.BOOLEAN: "BOOLEAN",
            ColumnType.DATE: "DATE",
            ColumnType.INTEGER: "BIGINT",
            ColumnType.FLOAT: "DOUBLE",
            ColumnType.TIMESTAMP: "TIMESTAMP",
            ColumnType.STRING: "VARCHAR",
        }
        conn = duckdb.connect()
        try:
            conversion = options.conversion or Conversion()
            table, files = self._csv_table(conn, conversion.as_written())
            if self._named:
                name = _with_file([spec.name for spec in table.values()])
                table[_FILE] = ColumnSpec(name, ColumnType.STRING)
            if options.columns:
                table = {f: c for f, c in table.items() if c.name in options.columns}
            # DuckDB types each column over the whole file, so a column with one
            # value that is not a number or date is text, and every cast below fits.
            # The conversion layer still records the columns and may keep dates as
            # text (the connection's setting), and suggests types for text columns.
            conversion.note(list(table.values()))
            stored = {fold: conversion.effective(spec) for fold, spec in table.items()}
            conn.execute("SET TimeZone = 'UTC'")
            schema = arrow_schema(list(stored.values()))
            produced = False
            for file in files:
                # Where the table's column is text because of another file, this one's values
                # are taken as they are written: 007 is not 7.
                texts = {
                    spec.name
                    for fold, spec in file.columns.items()
                    if spec.type != ColumnType.STRING
                    and fold in table
                    and table[fold].type == ColumnType.STRING
                }
                relation = self._csv_relation(conn, file.path, texts) if texts else file.relation
                wanted = []
                for fold, spec in stored.items():
                    kind = "TIMESTAMPTZ" if spec.tz_aware else casts[spec.type]
                    value = _quoted(file.columns[fold].name) if fold in file.columns else "NULL"
                    if fold == _FILE:
                        value = "'" + file.path.name.replace("'", "''") + "'"
                    wanted.append(f"CAST({value} AS {kind}) AS {_quoted(spec.name)}")
                try:
                    reader = relation.project(", ".join(wanted)).to_arrow_reader(options.batch_size)
                    for batch in reader:
                        produced = True
                        yield batch.cast(schema)
                except duckdb.Error as exc:
                    raise ConnectorError(
                        f"Could not read the CSV file {file.path.name}: {exc}"
                    ) from exc
            if not produced:
                yield rows_to_batch(list(stored.values()), [], conversion)
        finally:
            conn.close()

    # ---- Excel -------------------------------------------------------------------

    def _workbook(self, path: Path) -> dict[str, tuple[list[str], list[tuple[Any, ...]]]]:
        """One file's sheets: the names of their columns, and their rows."""
        from openpyxl import load_workbook

        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
        except Exception as exc:
            raise ConnectorError(f"Could not open the Excel file {path.name}: {exc}") from exc
        sheets = {}
        try:
            for sheet in workbook.worksheets:
                rows = [
                    row
                    for row in sheet.iter_rows(values_only=True)
                    if any(cell is not None and cell != "" for cell in row)
                ]
                if not rows:
                    continue
                width = max(len(row) for row in rows)
                rows = [tuple(row) + (None,) * (width - len(row)) for row in rows]
                if self._header:
                    names, data = unique_names(list(rows[0])), rows[1:]
                else:
                    names, data = [f"column_{i + 1}" for i in range(width)], rows
                sheets[re.sub(r"\s+", " ", sheet.title).strip()] = (names, data)
        finally:
            workbook.close()
        if not sheets:
            raise ConnectorError(f"The workbook {path.name} has no sheets with data.")
        return sheets

    def _sheets(self) -> dict[str, tuple[list[ColumnSpec], list[tuple[Any, ...]]]]:
        """Each sheet's table, of all workbooks that have it."""
        books = [(path.name, self._workbook(path)) for path in self._files()]
        # A monthly file often has one sheet that is called after the month: with one sheet in
        # each file, it is the same table whatever it is called.
        one_each = all(len(sheets) == 1 for _, sheets in books)
        table = self.config.get("table") or (next(iter(books[0][1])) if one_each else None)
        spelled = {_folded(name): name for name in self.config.get("sheets") or []}
        titles: dict[str, str] = {}
        found: dict[str, list[tuple[str, list[str], list[str], list[tuple[Any, ...]]]]] = {}
        for book, sheets in books:
            for title, (names, data) in sheets.items():
                if table and len(sheets) == 1:
                    title = table
                fold = _folded(title)
                titles.setdefault(fold, spelled.get(fold, title))
                found.setdefault(fold, []).append((book, _folds(names), names, data))
        result = {}
        for fold, given in found.items():
            columns: dict[str, str] = {}
            for _, folds, names, _ in given:
                for f, name in zip(folds, names, strict=True):
                    columns.setdefault(f, name)
            rows: list[tuple[Any, ...]] = []
            for book, folds, _, data in given:
                at = [folds.index(f) if f in folds else None for f in columns]
                last = (book,) if self._named else ()
                # Mixed columns are stored as text; blank strings become nulls.
                rows += [
                    (*(None if i is None or row[i] == "" else row[i] for i in at), *last)
                    for row in data
                ]
            names = list(columns.values())
            if self._named:
                names.append(_with_file(names))
            specs = [
                ColumnSpec(name=name, type=_infer([row[i] for row in rows]))
                for i, name in enumerate(names)
            ]
            result[titles[fold]] = (specs, rows)
        return result

    # ---- Connector protocol ----------------------------------------------------

    def test_connection(self) -> TestResult:
        try:
            streams = self.discover()
        except ConnectorError as exc:
            return TestResult(ok=False, message=str(exc))
        columns = sum(len(s.columns) for s in streams)
        return TestResult(ok=True, message=f"Read {len(streams)} table(s), {columns} column(s).")

    def discover(self) -> list[StreamSpec]:
        if self._is_excel:
            return [
                StreamSpec(name=name, columns=tuple(columns), row_count_estimate=len(rows))
                for name, (columns, rows) in self._sheets().items()
            ]
        conn = duckdb.connect()
        try:
            columns = list(self._csv_table(conn)[0].values())
        finally:
            conn.close()
        if self._named:
            columns.append(ColumnSpec(_with_file([c.name for c in columns]), ColumnType.STRING))
        stem = re.sub(r"\s+", " ", self._files()[0].stem).strip() or "data"
        return [StreamSpec(name=self.config.get("table") or stem, columns=tuple(columns))]

    def read(
        self,
        stream: str,
        mode: RefreshMode,
        state: dict[str, Any] | None,
        options: ReadOptions | None = None,
    ) -> ReadResult:
        options = options or ReadOptions()
        if not self._is_excel:
            return ReadResult(self._read_csv(options))
        sheets = self._sheets()
        if stream not in sheets:
            raise ConnectorError(f"Sheet {stream!r} was not found in the workbook.")
        columns, rows = sheets[stream]
        if options.columns:
            keep = [i for i, c in enumerate(columns) if c.name in options.columns]
            columns = [columns[i] for i in keep]
            rows = [tuple(row[i] for i in keep) for row in rows]

        def batches() -> Iterator[pa.RecordBatch]:
            if not rows:
                yield rows_to_batch(columns, [], options.conversion)
            for start in range(0, len(rows), options.batch_size):
                chunk = rows[start : start + options.batch_size]
                yield rows_to_batch(columns, chunk, options.conversion)

        return ReadResult(batches())

    def close(self) -> None:
        return None


CONNECTOR = FileConnector
