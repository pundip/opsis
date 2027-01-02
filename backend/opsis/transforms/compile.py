"""Gate 2, and a transform's steps as one query (ADR-032, V2_DESIGN 3.3).

Gate 2 replaces every name a query reads by a CTE over that input's snapshot files
(read through the person's rules for previews and SQL Lab), and sqlglot writes the SQL
that runs, without comments. So what runs is what gate 1 read, whatever the text hid.
It refuses any name it cannot resolve.

A transform's steps become a chain of CTEs: `"__opsis_step_1" AS (...)`, then the next
step reads it as `prev`. Disabled steps are left out, so `prev` is the step before that
is enabled. The last step is the query's own body, so its ORDER BY and LIMIT hold.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from sqlglot import exp

from opsis.transforms import gates
from opsis.transforms.gates import DIALECT, PREV, Refused

INPUT_PREFIX = "__opsis_in_"
STEP_PREFIX = "__opsis_step_"
PREVIEW_ROWS = 100


def input_cte(name: str) -> str:
    return INPUT_PREFIX + name


def step_cte(index: int) -> str:
    return f"{STEP_PREFIX}{index + 1}"


@dataclass(frozen=True)
class Input:
    """A dataset or transform a query reads: how its rows are read (a SELECT over its
    snapshot files: every row for a build, the person's rows for a preview) and every
    file that reading opens.

    `materialized`: the rows are put in a table of that CTE's name before the query
    runs, rather than read in a CTE. Previews and SQL Lab do this for an input whose rows
    are limited for the person, so their SQL never sees a row the rules hide: DuckDB may
    evaluate a query's conditions in any order, and an error raised on a hidden row (a
    failed cast, say) would show its value."""

    name: str
    scan: exp.Query
    files: tuple[str, ...]
    materialized: bool = False


def scan_files(scan: exp.Expr) -> tuple[str, ...]:
    """The files a scan Opsis wrote reads with read_parquet, in order."""
    found: dict[str, None] = {}
    for node in scan.walk():
        if gates.function_name(node) == "READ_PARQUET":
            for literal in node.find_all(exp.Literal):
                if literal.is_string:
                    found.setdefault(str(literal.this))
    return tuple(found)


def _refuse(message: str) -> Refused:
    return Refused(message, 2)


SOURCES = (exp.Table, exp.Subquery, exp.Values, exp.Lateral)


def bind(tree: exp.Expr, inputs: Collection[str], prev: str | None = None) -> exp.Query:
    """Gate 2's first half: a copy of `tree` in which each dataset or transform it reads
    is the CTE of that input (`inputs`), and `prev` the CTE named `prev`. A table keeps
    its name as its alias, so `gifts.amount` still means what it did. So do raw data and
    history: `FROM raw.gifts` is called `gifts` too."""
    if not isinstance(tree, exp.Select | exp.SetOperation):
        raise _refuse("Only SELECT queries can run here.")
    bound = tree.copy()
    names = {name.lower(): name for name in inputs}
    for clause in list(bound.find_all(exp.From, exp.Join)):
        if not isinstance(clause.this, SOURCES):
            raise _refuse(
                f"This cannot be read as a table: {clause.this.sql(dialect=DIALECT)[:80]}."
            )
    for table in list(bound.find_all(exp.Table)):
        if not isinstance(table.this, exp.Identifier):
            raise _refuse(f"This cannot be read as a table: {table.sql(dialect=DIALECT)[:80]}.")
        schema = table.db.lower()
        if table.args.get("catalog") or (schema and schema not in gates.SCHEMAS):
            raise _refuse(f"A table may not name a schema or database: {table.sql()[:80]}.")
        lower = table.name.lower()
        if schema:
            lower = f"{schema}.{lower}"
        elif lower in gates.with_names(table):
            continue
        if lower == PREV and prev is not None:
            target = prev
        elif lower in names:
            target = input_cte(names[lower])
        else:
            raise _refuse(f"There is no dataset or transform called {table.name!r} to read.")
        if table.args.get("alias") is None:
            table.set("alias", exp.TableAlias(this=exp.to_identifier(table.name, quoted=True)))
        table.set("this", exp.to_identifier(target, quoted=True))
        table.set("db", None)
    return bound


def _cte(name: str, body: exp.Query) -> exp.CTE:
    return exp.CTE(this=body, alias=exp.TableAlias(this=exp.to_identifier(name, quoted=True)))


def compose(inputs: Sequence[Input], steps: Sequence[exp.Query]) -> exp.Query:
    """Gate 2's second half: one query that reads the inputs as CTEs and runs the bound
    steps in order (each step's `prev` bound to `step_cte` of the one before)."""
    if not steps:
        raise _refuse("A transform needs at least one step that is switched on.")
    ctes = [
        _cte(input_cte(item.name), item.scan.copy()) for item in inputs if not item.materialized
    ]
    ctes += [_cte(step_cte(index), step.copy()) for index, step in enumerate(steps[:-1])]
    last = steps[-1].copy()
    own = last.args.get("with_")
    if isinstance(own, exp.With):
        ctes += [cte.copy() for cte in own.expressions]
    if ctes:
        last.set("with_", exp.With(expressions=ctes))
    return last


def sql_of(query: exp.Query) -> str:
    """The SQL that runs, as sqlglot writes it: never the text as typed."""
    return query.sql(dialect=DIALECT, comments=False)


def limited(query: exp.Query, rows: int = PREVIEW_ROWS) -> exp.Query:
    """The query's first `rows` rows. Its own ORDER BY holds."""
    copy = query.copy()
    if copy.args.get("limit") is None and copy.args.get("offset") is None:
        return copy.limit(rows, copy=False)
    return exp.select("*").from_(copy.subquery("__opsis_preview")).limit(rows)


def counted(query: exp.Query) -> exp.Query:
    """How many rows the query returns."""
    return exp.select(exp.Count(this=exp.Star())).from_(query.copy().subquery("__opsis_count"))


@dataclass(frozen=True)
class Compiled:
    """A query ready for gates 3 and 4: the SQL that runs, the files it may read (the
    locked connection's allowed_paths), the inputs it reads, and the tables to make
    first (name, SQL) for the inputs that are materialized."""

    query: exp.Query
    sql: str
    files: tuple[str, ...]
    inputs: tuple[str, ...]
    tables: tuple[tuple[str, str], ...] = ()


def compiled(query: exp.Query, inputs: Sequence[Input]) -> Compiled:
    files: dict[str, None] = {}
    for item in inputs:
        for path in item.files:
            files.setdefault(path)
    tables = tuple(
        (input_cte(item.name), sql_of(item.scan)) for item in inputs if item.materialized
    )
    return Compiled(query, sql_of(query), tuple(files), tuple(item.name for item in inputs), tables)


def chain(
    steps: Sequence[gates.Checked], inputs: Mapping[str, Input], *, upto: int | None = None
) -> tuple[exp.Query, list[Input]]:
    """Bind and compose checked steps (only those switched on), up to and including
    `upto` (an index into `steps`). Returns the query and the inputs it reads."""
    chosen = steps if upto is None else steps[: upto + 1]
    if not chosen:
        raise _refuse("A transform needs at least one step that is switched on.")
    used: dict[str, None] = {}
    bound: list[exp.Query] = []
    for index, step in enumerate(chosen):
        missing = [name for name in step.inputs if name not in inputs]
        if missing:
            raise _refuse(f"There is no dataset or transform called {missing[0]!r} to read.")
        for name in step.inputs:
            used.setdefault(name)
        previous = step_cte(index - 1) if index > 0 else None
        if step.reads_prev and previous is None:
            raise _refuse("prev means the step before, and the first step has none.")
        bound.append(bind(step.tree, step.inputs, previous))
    chosen_inputs = [inputs[name] for name in used]
    return compose(chosen_inputs, bound), chosen_inputs
