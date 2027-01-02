"""Gates 1 and 3 for SQL that people write: transforms, SQL Lab and the agent (ADR-032).

Gate 1 reads the SQL as written, with sqlglot. Gate 3 reads the SQL that will run (gate
2 wrote it, see `compile`) with DuckDB's own parser (`json_serialize_sql`, which runs
nothing). Each refuses on its own anything but one read-only query over the names it
was given, with allow-listed functions only, so a difference between the two parsers
cannot let anything through. Gate 4 is the locked connection (`opsis.query.locked`).

Both gates follow WITH names the way DuckDB does: a name is visible in the query that
defines it (subqueries included), and inside a WITH, each query sees only the names
before its own. WITH RECURSIVE is refused, so no query sees itself.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from typing import Any

import duckdb
import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from opsis.query import locked
from opsis.transforms.functions import (
    DUCKDB_AGGREGATES,
    DUCKDB_FUNCTIONS,
    DUCKDB_WINDOW,
    SQLGLOT_FUNCTIONS,
)

DIALECT = "duckdb"
MAX_LENGTH = 20_000
MAX_NODES = 20_000
PREV = "prev"
# Names Opsis gives the CTEs it adds (gate 2); people's WITH names may not start so.
RESERVED = "__opsis"
WITH_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


class Refused(Exception):
    """A gate refused the SQL. The message is safe to show; `gate` says which gate."""

    def __init__(self, message: str, gate: int) -> None:
        super().__init__(message)
        self.message = message
        self.gate = gate


def _short(node: exp.Expr) -> str:
    text = node.sql(dialect=DIALECT, comments=False)
    return text if len(text) <= 80 else text[:77] + "..."


# ---- gate 1 ------------------------------------------------------------------------------

# Every kind of node a query may hold, besides functions (checked by name, below).
NODES: tuple[type[exp.Expr], ...] = (
    # the query and its clauses
    exp.Select, exp.Union, exp.Intersect, exp.Except, exp.With, exp.CTE, exp.Subquery,
    exp.From, exp.Join, exp.Table, exp.TableAlias, exp.Values, exp.Lateral, exp.Where,
    exp.Group, exp.Rollup, exp.Cube, exp.GroupingSets, exp.Having, exp.Qualify, exp.Order,
    exp.Ordered, exp.Limit, exp.Offset, exp.Fetch, exp.LimitOptions, exp.Distinct, exp.Window,
    exp.WindowSpec, exp.TableSample,
    # names and values
    exp.Star, exp.Column, exp.Identifier, exp.Alias, exp.Literal, exp.Null, exp.Boolean,
    exp.Paren, exp.Tuple, exp.Var, exp.Interval, exp.DataType, exp.DataTypeParam,
    exp.ColumnDef, exp.Bracket, exp.Slice, exp.Dot, exp.Lambda, exp.PropertyEQ,
    # operators
    exp.Add, exp.Sub, exp.Mul, exp.Div, exp.IntDiv, exp.Mod, exp.Neg, exp.DPipe,
    exp.BitwiseAnd, exp.BitwiseOr, exp.BitwiseXor, exp.BitwiseNot,
    exp.BitwiseLeftShift, exp.BitwiseRightShift,
    exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.NullSafeEQ, exp.NullSafeNEQ,
    exp.And, exp.Or, exp.Not, exp.Is, exp.In, exp.Between, exp.Like, exp.ILike,
    exp.Escape, exp.Glob, exp.SimilarTo, exp.Exists, exp.Any, exp.All, exp.Collate,
    # parts of a function call
    exp.Case, exp.If, exp.Cast, exp.TryCast, exp.Filter, exp.WithinGroup,
    exp.IgnoreNulls, exp.RespectNulls, exp.JSONPath, exp.JSONPathPart,
)  # fmt: skip

SELECT_ARGS = {
    "expressions", "from_", "joins", "where", "group", "having", "qualify", "order",
    "limit", "offset", "distinct", "with_", "windows", "sample", "laterals",
}  # fmt: skip
TABLE_ARGS = {"this", "alias", "sample", "db"}
# raw.gifts: the rows of gifts as they came from its source (opsis.storage.raw). history.gifts:
# its rows as they were on each day that is kept (services/history.py). The only schemas that
# SQL may name; what they read counts as gifts in every rule.
RAW, HISTORY = "raw", "history"
SCHEMAS = (RAW, HISTORY)
SET_ARGS = {"this", "expression", "distinct", "by_name", "with_", "order", "limit", "offset"}


def function_name(node: exp.Expr) -> str | None:
    """A function's name as sqlglot reports it (upper case), or None for other nodes."""
    if isinstance(node, exp.Anonymous):
        return str(node.name).upper()
    if isinstance(node, exp.Func):
        return str(node.sql_name()).upper()
    return None


def with_names(node: exp.Expr) -> set[str]:
    """The WITH names visible where `node` is (lower case)."""
    names: set[str] = set()
    child, parent = node, node.parent
    while parent is not None:
        if isinstance(parent, exp.With) and isinstance(child, exp.CTE):
            # A query inside a WITH sees the names before its own.
            for cte in parent.expressions:
                if cte is child:
                    break
                names.add(cte.alias_or_name.lower())
        elif isinstance(parent, exp.Query):
            found = parent.args.get("with_")
            if isinstance(found, exp.With) and child is not found:
                names |= {cte.alias_or_name.lower() for cte in found.expressions}
        child, parent = parent, parent.parent
    return names


@dataclass(frozen=True)
class Checked:
    """What gate 1 let through: the query, and the datasets and transforms it reads."""

    tree: exp.Query
    inputs: tuple[str, ...]  # in the order they first appear, as the workspace names them
    reads_prev: bool


def _refuse(message: str) -> Refused:
    return Refused(message, 1)


def parse_one(sql: str, gate: int = 1) -> exp.Expr:
    """sqlglot's reading of `sql`, which must be exactly one statement."""
    if not sql.strip():
        raise Refused("Write a SELECT query.", gate)
    if len(sql) > MAX_LENGTH:
        raise Refused(f"The SQL is longer than {MAX_LENGTH:,} characters.", gate)
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except SqlglotError as exc:
        lines = str(exc).strip().splitlines()
        raise Refused(f"This is not SQL that Opsis can read: {lines[0][:300]}", gate) from None
    if len(statements) != 1:
        raise Refused("Write one SELECT query, with no other statement after it.", gate)
    return statements[0]


def check(
    sql: str,
    *,
    usable: Collection[str],
    prev: bool = False,
) -> Checked:
    """Gate 1. `usable` names the datasets and transforms the query may read (those the
    person may use), `prev` whether it may read the step before as `prev`."""
    tree = parse_one(sql)
    if not isinstance(tree, exp.Select | exp.SetOperation):
        raise _refuse("Only SELECT queries can run here (WITH ... SELECT is fine).")
    names = {name.lower(): name for name in usable}
    inputs: dict[str, None] = {}
    reads_prev = False
    count = 0
    for node in tree.walk():
        count += 1
        if count > MAX_NODES:
            raise _refuse("The query is too long or too complex to check.")
        if isinstance(node, exp.Placeholder | exp.Parameter):
            raise _refuse("Query parameters are not allowed: write the values in.")
        if isinstance(node, exp.Columns):
            raise _refuse("COLUMNS(...) is not allowed: name the columns instead.")
        if isinstance(node, exp.Pivot):
            raise _refuse("PIVOT and UNPIVOT are not allowed: use GROUP BY with CASE.")
        if isinstance(node, exp.Select):
            extra = sorted(k for k, v in node.args.items() if v and k not in SELECT_ARGS)
            if extra:
                raise _refuse(f"This part of a SELECT is not allowed: {', '.join(extra)}.")
        elif isinstance(node, exp.SetOperation):
            extra = sorted(k for k, v in node.args.items() if v and k not in SET_ARGS)
            if extra:
                raise _refuse(f"This kind of {node.key.upper()} is not allowed.")
        elif isinstance(node, exp.With):
            if node.args.get("recursive"):
                raise _refuse("WITH RECURSIVE is not allowed.")
        elif isinstance(node, exp.CTE):
            _check_with_name(node, names)
        elif isinstance(node, exp.Table):
            found = _check_table(node, names, prev)
            if found == PREV:
                reads_prev = True
            elif found is not None:
                inputs.setdefault(found)
        elif isinstance(node, exp.Lateral):
            if not isinstance(node.this, exp.Subquery):
                raise _refuse(f"This kind of LATERAL is not allowed: {_short(node)}")
        elif isinstance(node, exp.Unnest | exp.Explode) and isinstance(
            node.parent, exp.From | exp.Join
        ):
            raise _refuse(_table_function_message(node))
        if isinstance(node, exp.DataType) and node.this == exp.DataType.Type.USERDEFINED:
            raise _refuse(f"There is no type called {node.sql(dialect=DIALECT)}.")
        if isinstance(node, NODES):
            continue
        name = function_name(node)
        if name is not None:
            if name not in SQLGLOT_FUNCTIONS:
                raise _refuse(f"The function {name} is not allowed.")
            continue
        raise _refuse(f"This SQL is not allowed: {_short(node)}")
    return Checked(tree, tuple(inputs), reads_prev)


def _check_with_name(cte: exp.CTE, usable: dict[str, str]) -> None:
    name = cte.alias_or_name
    lower = name.lower()
    if not WITH_NAME.match(name):
        raise _refuse(
            f"A WITH name must be letters, digits and underscores, starting with a letter: "
            f"{name!r}."
        )
    if lower.startswith(RESERVED):
        raise _refuse(f"WITH names that start with {RESERVED} are kept for Opsis: {name!r}.")
    if lower == PREV:
        raise _refuse("prev is the step before, so a WITH query cannot be called prev.")
    if lower in usable:
        raise _refuse(
            f"{name!r} is already a dataset or transform, so a WITH query cannot have that "
            "name: pick another."
        )


def raw_name(dataset: str) -> str:
    return f"{RAW}.{dataset}"


def history_name(dataset: str) -> str:
    return f"{HISTORY}.{dataset}"


def schema_of(name: str) -> str:
    """ "raw" or "history" when an input is that of a dataset, and "" when it is a dataset or
    transform itself. The name of a dataset has no dot in it."""
    schema, dot, _ = name.partition(".")
    return schema if dot and schema in SCHEMAS else ""


def base_name(name: str) -> str:
    """The dataset or transform that an input is, or is the raw data or history of."""
    return name.partition(".")[2] if schema_of(name) else name


def base_names(names: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(base_name(name) for name in names))


def _table_function_message(node: exp.Expr) -> str:
    name = function_name(node) or type(node).__name__.upper()
    return (
        f"Table functions such as {name} are not allowed: read datasets and transforms "
        "by their names."
    )


def _check_table(table: exp.Table, usable: dict[str, str], prev: bool) -> str | None:
    """Which name a table reference reads: a dataset or transform (its name), the raw data or
    the history of a dataset (raw.gifts), `prev`, or one of the query's own WITH names (None)."""
    if not isinstance(table.this, exp.Identifier):
        raise _refuse(_table_function_message(table.this))
    if table.args.get("catalog") or (table.args.get("db") and table.db.lower() not in SCHEMAS):
        raise _refuse(
            "Name datasets and transforms on their own, with no schema or database: "
            f"{_short(table)}."
        )
    extra = sorted(k for k, v in table.args.items() if v and k not in TABLE_ARGS)
    if extra:
        raise _refuse(f"This part of a table reference is not allowed: {', '.join(extra)}.")
    name = table.name
    lower = name.lower()
    if table.args.get("db"):
        found = usable.get(f"{table.db.lower()}.{lower}")
        if found is None and lower in usable and table.db.lower() == HISTORY:
            raise _refuse(
                f"There is no history of {usable[lower]} to read. It is there when somebody has "
                "switched it on on the page of that dataset."
            )
        if found is None and lower in usable:
            raise _refuse(
                f"There is no raw data of {usable[lower]} to read. A dataset keeps it when that "
                "is switched on on its page, from its next full load on. Of a file, the file "
                "itself is kept, which SQL cannot read."
            )
        if found is None:
            raise _refuse(f"There is no dataset called {name!r} that you may use.")
        return found
    if lower in with_names(table):
        return None
    if any(mark in name for mark in ("/", "\\", ":", ".")):
        raise _refuse(
            f"Files and URLs cannot be read ({name!r}): read datasets and transforms by "
            "their names."
        )
    if lower == PREV:
        if not prev:
            raise _refuse("prev means the step before, and this step has none.")
        return PREV
    if lower in usable:
        return usable[lower]
    raise _refuse(f"There is no dataset or transform called {name!r} that you may use.")


# ---- gate 3 ------------------------------------------------------------------------------

QUERY_NODES = {"SELECT_NODE", "SET_OPERATION_NODE"}
TABLE_REFS = {"BASE_TABLE", "JOIN", "SUBQUERY", "EXPRESSION_LIST", "EMPTY", "TABLE_FUNCTION"}
# Refused wherever they appear: PIVOT, DESCRIBE/SHOW/SUMMARIZE, and DuckDB's own.
OTHER_TABLE_REFS = {"PIVOT", "SHOW_REF", "COLUMN_DATA", "DELIM_GET", "BOUND_EXPRESSION_LIST"}
EXPRESSIONS = {
    "FUNCTION", "WINDOW", "CAST", "CASE", "COMPARISON", "CONJUNCTION", "OPERATOR",
    "BETWEEN", "CONSTANT", "COLUMN_REF", "STAR", "SUBQUERY", "LAMBDA", "LAMBDA_REF",
    "COLLATE",
}  # fmt: skip
# Operators DuckDB parses into functions (`is_operator`): arithmetic, text, LIKE (~~),
# GLOB (~~~), SIMILAR TO (regexp), JSON (->, ->>) and bits.
OPERATORS = {
    "+", "-", "*", "/", "//", "%", "**", "^", "||", "&", "|", "<<", ">>", "~", "xor",
    "~~", "!~~", "~~*", "!~~*", "~~~", "!~~~", "regexp_full_match", "->", "->>", "@",
    "^@", "<->", "<=>", "&&", "@>", "<@",
}  # fmt: skip


def _by_name(argument: dict[str, Any]) -> bool:
    """`union_by_name = true`, which Opsis writes to read raw data: its files may differ in
    their columns."""
    left, right = argument.get("left") or {}, argument.get("right") or {}
    return (
        argument.get("type") == "COMPARE_EQUAL"
        and left.get("class") == "COLUMN_REF"
        and left.get("column_names") == ["union_by_name"]
        and (right.get("child") or right).get("class") == "CONSTANT"
    )


def _gate3(message: str) -> Refused:
    return Refused(message, 3)


def _refs(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
    elif isinstance(node, list):
        for item in node:
            yield from _refs(item)


class _Reader:
    """Walks DuckDB's parse of one query, following WITH names as DuckDB does."""

    def __init__(self, files: Collection[str]) -> None:
        self.files = set(files)

    def query(self, node: Any, visible: frozenset[str]) -> None:
        if not isinstance(node, dict) or node.get("type") not in QUERY_NODES:
            kind = node.get("type") if isinstance(node, dict) else type(node).__name__
            raise _gate3(f"Only SELECT queries can run here (DuckDB read a {kind}).")
        names = set(visible)
        for entry in (node.get("cte_map") or {}).get("map") or []:
            body = (entry.get("value") or {}).get("query") or {}
            self.query(body.get("node"), frozenset(names))
            names.add(str(entry.get("key", "")).lower())
        inner = frozenset(names)
        for key, value in node.items():
            if key in ("cte_map", "type"):
                continue
            if key in ("left", "right") and node["type"] == "SET_OPERATION_NODE":
                self.query(value, inner)
            elif key == "children" and node["type"] == "SET_OPERATION_NODE":
                for child in value or []:
                    self.query(child, inner)
            elif key == "from_table":
                self.table(value, inner)
            else:
                self.walk(value, inner)

    def table(self, ref: Any, visible: frozenset[str]) -> None:
        if not isinstance(ref, dict) or ref.get("type") not in TABLE_REFS:
            kind = ref.get("type") if isinstance(ref, dict) else type(ref).__name__
            raise _gate3(f"This kind of table is not allowed here: {kind}.")
        kind = ref["type"]
        if kind == "BASE_TABLE":
            name = str(ref.get("table_name", ""))
            schema = str(ref.get("schema_name") or "")
            if ref.get("catalog_name") or (schema and schema.lower() not in SCHEMAS):
                raise _gate3(f"A table may not name a schema or database: {name!r}.")
            name = f"{schema.lower()}.{name}" if schema else name
            if name.lower() not in visible:
                raise _gate3(f"{name!r} is not a table this query may read.")
            self.walk({k: v for k, v in ref.items() if k != "type"}, visible)
        elif kind == "JOIN":
            self.table(ref.get("left"), visible)
            self.table(ref.get("right"), visible)
            rest = {k: v for k, v in ref.items() if k not in ("type", "left", "right")}
            self.walk(rest, visible)
        elif kind == "SUBQUERY":
            self.query((ref.get("subquery") or {}).get("node"), visible)
            self.walk({k: v for k, v in ref.items() if k not in ("type", "subquery")}, visible)
        elif kind == "TABLE_FUNCTION":
            self.read_parquet(ref)
        else:  # EXPRESSION_LIST (VALUES), EMPTY (no FROM)
            self.walk({k: v for k, v in ref.items() if k != "type"}, visible)

    def read_parquet(self, ref: dict[str, Any]) -> None:
        function = ref.get("function") or {}
        name = function.get("function_name")
        if name != "read_parquet" or function.get("schema") or function.get("catalog"):
            raise _gate3(f"The table function {name!r} is not allowed.")
        children = function.get("children") or []
        if len(children) == 2 and _by_name(children[1]):
            children = children[:1]
        if len(children) != 1:
            raise _gate3("read_parquet may be given only the files to read.")
        try:
            files = locked._constants(children[0])
        except locked.LockError as exc:
            raise _gate3(str(exc)) from None
        if not files or any(not isinstance(f, str) or f not in self.files for f in files):
            raise _gate3("The query reads a file that is not one of its inputs' files.")

    def walk(self, value: Any, visible: frozenset[str]) -> None:
        if isinstance(value, list):
            for item in value:
                self.walk(item, visible)
            return
        if not isinstance(value, dict):
            return
        if "class" in value:
            self.expression(value, visible)
            return
        kind = value.get("type")
        if isinstance(kind, str) and kind.endswith("_NODE"):
            self.query(value, visible)
            return
        if isinstance(kind, str) and (kind in TABLE_REFS or kind in OTHER_TABLE_REFS):
            self.table(value, visible)
            return
        for item in value.values():
            self.walk(item, visible)

    def expression(self, node: dict[str, Any], visible: frozenset[str]) -> None:
        kind = node.get("class")
        if kind not in EXPRESSIONS:
            raise _gate3(f"This SQL is not allowed: DuckDB read a {kind}.")
        if kind in ("FUNCTION", "WINDOW"):
            name = str(node.get("function_name", ""))
            # DuckDB itself puts some built-in functions in the schema main.
            if node.get("schema") not in (None, "", "main") or node.get("catalog"):
                raise _gate3(f"A function may not name a schema or database: {name!r}.")
            if kind == "WINDOW":
                allowed = name in DUCKDB_WINDOW or name in DUCKDB_AGGREGATES
            elif node.get("is_operator"):
                allowed = name in OPERATORS or name in DUCKDB_FUNCTIONS
            else:
                allowed = name in DUCKDB_FUNCTIONS
            if not allowed:
                raise _gate3(f"The function {name} is not allowed.")
        # COLUMNS(...) with a pattern or a lambda (ORDER BY ALL is a star with columns).
        if kind == "STAR" and node.get("expr") is not None:
            raise _gate3("COLUMNS(...) is not allowed: name the columns instead.")
        for key, value in node.items():
            if key == "subquery" and isinstance(value, dict):
                self.query(value.get("node"), visible)
            else:
                self.walk(value, visible)


def parsed(sql: str, conn: duckdb.DuckDBPyConnection | None = None) -> dict[str, Any]:
    """DuckDB's own parse of `sql`. It reads and runs nothing."""
    own = conn is None
    connection = locked.connect() if conn is None else conn
    try:
        return locked.serialized(connection, sql)
    finally:
        if own:
            connection.close()


def check_duckdb(
    sql: str,
    *,
    files: Collection[str],
    tables: Collection[str] = (),
    conn: duckdb.DuckDBPyConnection | None = None,
) -> None:
    """Gate 3: DuckDB's parser must read `sql` as one SELECT whose tables are its own WITH
    names (or `tables`, ones Opsis made on the connection), whose only table function is
    read_parquet of the given `files`, and whose functions are all allow-listed."""
    if len(sql) > MAX_LENGTH * 4:
        raise _gate3("The query is too long to check.")
    tree = parsed(sql, conn)
    if tree.get("error"):
        message = str(tree.get("error_message") or "it could not be parsed")
        raise _gate3(f"DuckDB could not read the SQL: {message[:300]}")
    statements = tree.get("statements") or []
    if len(statements) != 1:
        raise _gate3("Write one SELECT query, with no other statement after it.")
    _Reader(files).query(statements[0].get("node"), frozenset(t.lower() for t in tables))
