"""The Table view (BUILD_BRIEF_V2 4.1, ADR-040): a dataset's or transform's rows, a
page at a time, sorted, filtered and searched on the server; a profile of one column;
and the quick actions that write transform steps.

Everything reads the person's own rows, through the same security as previews and
queries (R1 to R4). The SQL here is Opsis's own: values people type are literals of
the column's type, never SQL.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy.orm import Session
from sqlglot import exp

from opsis.auth.principal import Principal
from opsis.db.models import Dataset, Snapshot
from opsis.errors import ApiError
from opsis.services import access
from opsis.settings import Settings
from opsis.transforms import definition

MAX_PAGE = 500
MAX_OFFSET = 10_000_000
TOP_VALUES = 10
BINS = 12
OPS = ("eq", "ne", "contains", "starts", "gt", "gte", "lt", "lte", "null", "notnull", "in")
SQL_TYPES = {
    "string": "VARCHAR",
    "integer": "BIGINT",
    "float": "DOUBLE",
    "decimal": "DECIMAL(18,4)",
    "boolean": "BOOLEAN",
    "date": "DATE",
    "timestamp": "TIMESTAMP",
}


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _column(name: str) -> exp.Column:
    return exp.column(name, table="t", quoted=True)


def _invalid(path: str, message: str) -> ApiError:
    return ApiError(
        422, "invalid_request", "The request is not valid.", [{"path": path, "message": message}]
    )


def literal(kind: str, value: Any, path: str) -> exp.Expr:
    """A value someone typed, as a literal of the column's type."""
    if value is None:
        return exp.null()
    try:
        if kind == "integer":
            return exp.Literal.number(int(str(value).strip()))
        if kind in ("float", "decimal"):
            number = float(str(value).strip())
            if number != number or number in (float("inf"), float("-inf")):
                raise ValueError
            return exp.Literal.number(repr(number))
        if kind == "boolean":
            text = str(value).strip().lower()
            if text not in ("true", "false"):
                raise ValueError
            return exp.true() if text == "true" else exp.false()
        if kind == "date":
            return exp.Cast(
                this=exp.Literal.string(date.fromisoformat(str(value).strip()).isoformat()),
                to=exp.DataType.build("DATE"),
            )
        if kind == "timestamp":
            moment = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
            if moment.tzinfo is not None:
                moment = moment.astimezone(UTC).replace(tzinfo=None)
            return exp.Cast(
                this=exp.Literal.string(moment.isoformat(sep=" ")),
                to=exp.DataType.build("TIMESTAMP"),
            )
    except (TypeError, ValueError):
        raise _invalid(path, f"{value!r} is not a {kind} value.") from None
    return exp.Literal.string(str(value))


def _text(column: exp.Expr) -> exp.Expr:
    return exp.Lower(this=exp.Cast(this=column, to=exp.DataType.build("VARCHAR")))


def condition(columns: Mapping[str, str], item: Mapping[str, Any], path: str) -> exp.Expr:
    """One column filter as a condition on `t`."""
    name = item.get("column")
    if not isinstance(name, str) or name not in columns:
        raise _invalid(f"{path}/column", f"There is no column {name!r}.")
    op = item.get("op")
    if op not in OPS:
        raise _invalid(f"{path}/op", f"Use one of: {', '.join(OPS)}.")
    column = _column(name)
    kind = columns[name]
    if op == "null":
        return column.is_(exp.null())
    if op == "notnull":
        return exp.Not(this=column.is_(exp.null()))
    if op in ("contains", "starts"):
        needle = exp.Lower(this=exp.Literal.string(str(item.get("value") or "")))
        function = "contains" if op == "contains" else "starts_with"
        return exp.Anonymous(this=function, expressions=[_text(column), needle])
    if op == "in":
        values = item.get("values")
        if not isinstance(values, list) or not values or len(values) > 500:
            raise _invalid(f"{path}/values", "Give between 1 and 500 values.")
        found = [
            literal(kind, v, f"{path}/values/{i}") for i, v in enumerate(values) if v is not None
        ]
        parts: list[exp.Expr] = []
        if found:
            parts.append(column.isin(*found))
        if any(v is None for v in values):
            parts.append(column.is_(exp.null()))
        return exp.or_(*parts) if len(parts) > 1 else parts[0]
    value = literal(kind, item.get("value"), f"{path}/value")
    classes: dict[str, type[exp.Binary]] = {
        "eq": exp.EQ,
        "ne": exp.NEQ,
        "gt": exp.GT,
        "gte": exp.GTE,
        "lt": exp.LT,
        "lte": exp.LTE,
    }
    return classes[op](this=column, expression=value)


def where(
    columns: Mapping[str, str],
    filters: Sequence[Mapping[str, Any]] | None,
    search: str | None,
) -> exp.Expr | None:
    parts = [condition(columns, item, f"/filters/{i}") for i, item in enumerate(filters or [])]
    term = (search or "").strip()
    if term:
        needle = exp.Lower(this=exp.Literal.string(term[:200]))
        parts.append(
            exp.or_(
                *[
                    exp.Anonymous(
                        this="contains", expressions=[_text(_column(name)), needle.copy()]
                    )
                    for name in columns
                ]
            )
        )
    return exp.and_(*parts) if parts else None


def own_rows(
    db: Session,
    settings: Settings,
    principal: Principal,
    dataset: Dataset,
    *,
    version: str | None = None,
) -> tuple[Any, Any, bool]:
    """The table's source and the person's rows of it, as a FROM clause. With a `version`, the
    table as it was then, by the rules of today."""
    from opsis.services import history  # avoids an import cycle
    from opsis.services import query as queries

    access.require_datasets(db, principal, {dataset.name})
    workspace = queries.load_workspace(db, settings)
    source = workspace.sources.get(dataset.name)
    if source is None:
        raise ApiError(
            409, "no_data", f"{dataset.name} has no data yet. Wait for its refresh or build."
        )
    user = queries.user_context(principal, None)
    if version is None or version == source.table.snapshot_id:
        limited = queries.rls_applies(workspace, source, user)
        return source, queries.secured_select(workspace, source, user), limited
    then = history.source_at(settings, source, dataset, history.find(db, dataset, version))
    try:
        conditions, _ = workspace.security.conditions(then, user)
        secured = queries.secured_select(workspace, then, user)
    except ApiError as exc:  # a rule needs a column that is not there
        raise history.hidden(dataset) from exc
    if any(history.unlike(source, then, condition.columns) for condition in conditions):
        raise history.hidden(dataset)
    return then, secured, bool(conditions)


def rows(
    db: Session,
    settings: Settings,
    runtime: Any,
    principal: Principal,
    dataset: Dataset,
    *,
    offset: int = 0,
    limit: int = 100,
    sort: Sequence[Mapping[str, Any]] | None = None,
    filters: Sequence[Mapping[str, Any]] | None = None,
    search: str | None = None,
    version: str | None = None,
) -> dict[str, Any]:
    """One page of the person's rows, and how many rows match."""
    from opsis.services import query as queries

    source, secured, limited = own_rows(db, settings, principal, dataset, version=version)
    db.rollback()
    columns = dict(source.columns)
    limit = max(1, min(int(limit), MAX_PAGE))
    offset = max(0, min(int(offset), MAX_OFFSET))
    condition_ = where(columns, filters, search)
    query = exp.select("*").from_(secured)
    count = exp.select(exp.Count(this=exp.Star())).from_(secured.copy())
    if condition_ is not None:
        query = query.where(condition_)
        count = count.where(condition_.copy())
    order = []
    for i, item in enumerate(sort or []):
        name = item.get("column")
        if not isinstance(name, str) or name not in columns:
            raise _invalid(f"/sort/{i}/column", f"There is no column {name!r}.")
        order.append(
            exp.Ordered(this=_column(name), desc=bool(item.get("desc")), nulls_first=False)
        )
    if order:
        query = query.order_by(*order)
    query = query.limit(limit).offset(offset)
    found = queries.run_raw(settings, runtime, source, query.sql(dialect="duckdb"), limit)
    total = queries.run_raw(settings, runtime, source, count.sql(dialect="duckdb"), 1)
    return {
        "columns": [{"name": n, "type": t} for n, t in columns.items()],
        "rows": found,
        "offset": offset,
        "limit": limit,
        "rowCount": int(total[0][0]) if total else 0,
        "rlsApplied": limited,
    }


def profile(
    db: Session,
    settings: Settings,
    runtime: Any,
    principal: Principal,
    dataset: Dataset,
    column: str,
) -> dict[str, Any]:
    """A column's profile over the person's rows: type, nulls, distinct values, min,
    max, most common values, a distribution, and what the last refresh stored as NULL
    (with sample values only for people who may see every row)."""
    from opsis.services import datasets
    from opsis.services import query as queries

    source, secured, limited = own_rows(db, settings, principal, dataset)
    if column not in source.columns:
        raise ApiError(404, "not_found", f"{dataset.name} has no column {column!r}.")
    kind = source.columns[column]
    snapshot = (
        db.get(Snapshot, dataset.current_snapshot_id) if dataset.current_snapshot_id else None
    )
    report = snapshot.report if snapshot and isinstance(snapshot.report, dict) else None
    if report:
        hidden = datasets.samples_hidden_from(db, settings, principal, {str(dataset.id)})
        if str(dataset.id) in hidden:
            report = datasets.hide_samples(report)
    db.rollback()
    col = exp.column(column, quoted=True)
    stats = exp.select(
        exp.Count(this=exp.Star()).as_("rows"),
        exp.Count(this=col.copy()).as_("non_null"),
        exp.Count(this=exp.Distinct(expressions=[col.copy()])).as_("distinct_values"),
        exp.Min(this=col.copy()).as_("min"),
        exp.Max(this=col.copy()).as_("max"),
    ).from_(secured)
    count = exp.Count(this=exp.Star())
    top = (
        exp.select(col.copy().as_("value"), count.as_("rows"))
        .from_(secured.copy())
        .where(exp.Not(this=col.copy().is_(exp.null())))
        .group_by(col.copy())
        .order_by(exp.Ordered(this=count.copy(), desc=True), exp.Ordered(this=col.copy()))
        .limit(TOP_VALUES)
    )

    def run(sql: str, limit: int) -> list[list[Any]]:
        return queries.run_raw(settings, runtime, source, sql, limit, numbers=True)

    total, non_null, distinct, low, high = run(stats.sql(dialect="duckdb"), 1)[0]
    result: dict[str, Any] = {
        "column": column,
        "type": kind,
        "rows": total,
        "nulls": total - non_null,
        "distinctValues": distinct,
        "min": low,
        "max": high,
        "mostCommon": [
            {"value": value, "rows": rows_}
            for value, rows_ in run(top.sql(dialect="duckdb"), TOP_VALUES)
        ],
        "distribution": _distribution(run, secured, column, kind) if non_null else [],
        "rlsApplied": limited,
    }
    if report:
        result["dataQuality"] = {
            "emptied": [e for e in report.get("emptied") or [] if e.get("column") == column],
            "suggestions": [
                s for s in report.get("suggestions") or [] if s.get("column") == column
            ],
        }
    return result


def _distribution(run: Any, secured: exp.Subquery, column: str, kind: str) -> list[dict[str, Any]]:
    """Equal-width bins of a number, date or time column."""
    if kind not in ("integer", "float", "decimal", "date", "timestamp"):
        return []
    value = (
        f"CAST({_quoted(column)} AS DOUBLE)"
        if kind in ("integer", "float", "decimal")
        else f"epoch(CAST({_quoted(column)} AS TIMESTAMP))"
    )
    sql = (
        f"WITH s AS (SELECT {value} AS v FROM {secured.sql(dialect='duckdb')} "
        f"WHERE {_quoted(column)} IS NOT NULL), "
        "r AS (SELECT min(v) AS lo, max(v) AS hi FROM s) "
        f"SELECT least(CAST(floor((v - lo) / greatest((hi - lo) / {BINS}, 1e-9)) AS INTEGER), "
        f"{BINS - 1}) AS bin, count(*) AS n, min(lo) AS lo, min(hi) AS hi "
        "FROM s, r GROUP BY 1 ORDER BY 1"
    )
    found = run(sql, BINS)
    if not found:
        return []
    lo, hi = float(found[0][2]), float(found[0][3])
    width = (hi - lo) / BINS if hi > lo else 0.0
    counts = {int(row[0]): int(row[1]) for row in found}

    def shown(edge: float) -> Any:
        if kind == "date":
            return datetime.fromtimestamp(edge, UTC).date().isoformat()
        if kind == "timestamp":
            return datetime.fromtimestamp(edge, UTC).replace(tzinfo=None).isoformat()
        return round(edge, 6)

    bins = range(BINS) if width else range(1)
    return [
        {
            "from": shown(lo + i * width),
            "to": shown(lo + (i + 1) * width if width else hi),
            "rows": counts.get(i, 0),
        }
        for i in bins
    ]


# ---- quick actions -------------------------------------------------------------------


def _sql_literal(kind: str, value: Any, path: str) -> str:
    return literal(kind, value, path).sql(dialect="duckdb")


def _need(columns: Mapping[str, str], name: Any, path: str) -> str:
    if not isinstance(name, str) or name not in columns:
        raise _invalid(path, f"There is no column {name!r}.")
    return name


def quick_step(
    columns: Mapping[str, str], action: Mapping[str, Any], existing: Collection[str] = ()
) -> dict[str, Any]:
    """The step a quick action writes: readable SQL over `prev`, which people may then
    edit. `columns` are the columns the step reads (name: type)."""
    kind = action.get("type")
    if kind == "rename":
        column = _need(columns, action.get("column"), "/action/column")
        to = str(action.get("to") or "").strip()
        if not to or len(to) > 63:
            raise _invalid("/action/to", "Give the new name (up to 63 characters).")
        if to.lower() in {c.lower() for c in columns} and to.lower() != column.lower():
            raise _invalid("/action/to", f"There is a column called {to!r} already.")
        name, sql = (
            f"Rename {column}",
            f"SELECT * RENAME ({_quoted(column)} AS {_quoted(to)}) FROM prev",
        )
    elif kind == "change_type":
        column = _need(columns, action.get("column"), "/action/column")
        target = action.get("to")
        if target not in SQL_TYPES:
            raise _invalid("/action/to", f"Choose one of: {', '.join(SQL_TYPES)}.")
        fmt = str(action.get("format") or "").strip()
        if fmt and target in ("date", "timestamp"):
            value = (
                f"try_strptime({_quoted(column)}, {exp.Literal.string(fmt).sql(dialect='duckdb')})"
            )
            if target == "date":
                value = f"CAST({value} AS DATE)"
        else:
            value = f"TRY_CAST({_quoted(column)} AS {SQL_TYPES[str(target)]})"
        name = f"Change the type of {column} to {target}"
        sql = f"SELECT * REPLACE ({value} AS {_quoted(column)}) FROM prev"
    elif kind in ("hide", "remove"):
        chosen = action.get("columns") if kind == "remove" else [action.get("column")]
        if not isinstance(chosen, list) or not chosen:
            raise _invalid("/action/columns", "Choose the columns to remove.")
        names = [_need(columns, c, "/action/columns") for c in chosen]
        if len(set(names)) >= len(columns):
            raise _invalid("/action/columns", "A table needs at least one column.")
        listed = ", ".join(_quoted(n) for n in names)
        name = f"{'Hide' if kind == 'hide' else 'Remove'} {', '.join(names)}"
        sql = f"SELECT * EXCLUDE ({listed}) FROM prev"
    elif kind == "split":
        column = _need(columns, action.get("column"), "/action/column")
        delimiter = str(action.get("delimiter") or ",")
        parts = action.get("parts") or 2
        if isinstance(parts, bool) or not isinstance(parts, int) or not 2 <= parts <= 10:
            raise _invalid("/action/parts", "Split into 2 to 10 parts.")
        taken = {c.lower() for c in columns}
        names = []
        for i in range(1, parts + 1):
            candidate, n = f"{column}_{i}", 2
            while candidate.lower() in taken:
                candidate, n = f"{column}_{i}_{n}", n + 1
            taken.add(candidate.lower())
            names.append(candidate)
        sep = exp.Literal.string(delimiter).sql(dialect="duckdb")
        added = ", ".join(
            f"split_part({_quoted(column)}, {sep}, {i}) AS {_quoted(n)}"
            for i, n in enumerate(names, start=1)
        )
        name, sql = f"Split {column}", f"SELECT *, {added} FROM prev"
    elif kind == "trim":
        column = _need(columns, action.get("column"), "/action/column")
        name = f"Trim {column}"
        sql = f"SELECT * REPLACE (trim({_quoted(column)}) AS {_quoted(column)}) FROM prev"
    elif kind == "replace_values":
        column = _need(columns, action.get("column"), "/action/column")
        typ = columns[column]
        before, after = action.get("from"), action.get("to")
        quoted = _quoted(column)
        if before == "" and after is None and typ == "string":
            value = f"nullif({quoted}, '')"
        else:
            test = (
                f"{quoted} IS NULL"
                if before is None
                else f"{quoted} = {_sql_literal(typ, before, '/action/from')}"
            )
            value = (
                f"CASE WHEN {test} THEN {_sql_literal(typ, after, '/action/to')} ELSE {quoted} END"
            )
        name = f"Replace values in {column}"
        sql = f"SELECT * REPLACE ({value} AS {quoted}) FROM prev"
    elif kind == "fill_nulls":
        column = _need(columns, action.get("column"), "/action/column")
        fill = _sql_literal(columns[column], action.get("value"), "/action/value")
        name = f"Fill empty {column}"
        sql = (
            f"SELECT * REPLACE (coalesce({_quoted(column)}, {fill}) AS {_quoted(column)}) FROM prev"
        )
    else:
        raise _invalid(
            "/action/type",
            "Choose one of: rename, change_type, hide, remove, split, trim, replace_values, "
            "fill_nulls.",
        )
    return {
        "id": definition.new_step_id(existing, str(kind)),
        "name": name[:100],
        "sql": sql,
        "action": dict(action),
    }


def columns_of(db: Session, principal: Principal, dataset: Dataset) -> dict[str, str]:
    access.require_datasets(db, principal, {dataset.name})
    snapshot = (
        db.get(Snapshot, dataset.current_snapshot_id) if dataset.current_snapshot_id else None
    )
    if snapshot is None:
        raise ApiError(409, "no_data", f"{dataset.name} has no data yet.")
    return {c["name"]: c["type"] for c in snapshot.columns}
