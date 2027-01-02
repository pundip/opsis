"""The data a tile of an exported dashboard needs to answer on its own (ADR-035, ADR-044).

A query has an answer for one choice in each filter and slicer. A cube has them all: the
same rows, read in the same way, but grouped also by every field that something on the
dashboard filters the tile by. The engine in the file then filters the cube's rows and adds
up what is left (frontend/src/offline/engine).

This is the compiler of `opsis.semantic.compiler` with other columns, so a cube is read
through the same secured rows, paths and semi-joins as the dashboard itself. What differs:

- **A choice is not applied, its field is kept.** Where the compiler would put a condition
  on a joined table, the cube has a column. Where it would put it in a semi-join (a filter
  that goes back along a relationship), the cube has, for each row, the list of the
  different combinations of values that row is related to: it passes when one of them does.
- **A join only a choice needs drops nothing.** An inner join leaves out the rows that it
  finds nothing for, but only while the choice is made. So those rows are kept and marked
  (`ABSENT`): they count until something is chosen in that field.
- **A value nobody could choose is not named** (`OTHER`). When a field is chosen only in a
  visual or slicer that has filters of its own, the values these leave out are in the cube
  as one value, without its name.
- **Measures are kept as parts that add up**, one or two for each aggregate.

One cube is `SELECT <fields>, <lists>, <parts> FROM <the block> GROUP BY <fields, lists>`.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any

from sqlglot import exp

from opsis.connectors.base import ColumnType
from opsis.query.engine import CompiledQuery, ResultColumn
from opsis.semantic.calendar import CalendarConfig
from opsis.semantic.compiler import (
    DIALECT,
    Scan,
    UserContext,
    Workspace,
    _Block,
    _Compiler,
    _dimension_type,
    _Tree,
    grain_expression,
)
from opsis.semantic.model import Dimension, Measure
from opsis.semantic.reach import Block
from opsis.semantic.relationships import Step
from opsis.semantic.security import Source

NUMBERS = {"integer", "float", "decimal"}
# How a value that is not itself is marked.
OTHER, ABSENT = 1, 2
# A sketch (HyperLogLog): 2 ** SKETCH_BITS registers, which is a standard error of 1.6%.
SKETCH_BITS = 12
RANK_BITS = 6  # a register's number and its rank are one number: register << 6 | rank


@dataclass(frozen=True)
class Need:
    """A field a cube must have, to group by or to filter by."""

    ref: str
    grain: str | None = None  # a date, by the first day of its period. None: the value
    # Queries (as JSON): only the values these find can be chosen. Empty: any value can be.
    chosen_in: tuple[str, ...] = ()
    # With `chosen_in`: values that are chosen already, or by default (as JSON).
    chosen: tuple[str, ...] = ()
    # Its table is part of what the tile shows, so an inner join to it drops rows.
    strict: bool = False


@dataclass(frozen=True)
class Shape:
    """What one cube is made of. Two tiles whose cubes have the same shape, but for what
    they measure, share one."""

    block: Block
    fixed: str  # the tile's own filters and segments, as JSON
    needs: tuple[Need, ...]
    measures: tuple[str, ...] = ()  # "table.measure", aggregates only
    bounds: tuple[Need, ...] = ()  # fields of which the lowest and the highest are kept
    # Tables that the condition of a measure brings in, by a join that leaves rows out.
    inner: tuple[str, ...] = ()

    @property
    def key(self) -> tuple[Any, ...]:
        return self.block, self.fixed, self.needs, self.inner


@dataclass(frozen=True)
class Place:
    """Where a field is in a cube: a column, or a member of a column of lists. `mark` is
    where it says that the value is not itself, if it ever is not."""

    column: str
    member: str | None = None
    mark: str | None = None


@dataclass(frozen=True)
class Part:
    """A number that adds up, and how: sum, count, min, max, list or sketch."""

    kind: str
    column: str


@dataclass(frozen=True)
class Cube:
    query: CompiledQuery
    fields: dict[str, Place] = field(default_factory=dict)
    parts: dict[str, tuple[Part, ...]] = field(default_factory=dict)


def parts_of(measure: Measure, sketched: bool = False) -> tuple[str, ...]:
    """The parts an aggregate is worked out from."""
    if measure.agg == "avg":
        return "sum", "count"
    if measure.agg == "count_distinct":
        return ("sketch" if sketched else "list",)
    return (str(measure.agg),)


class _CubeCompiler(_Compiler):
    def __init__(
        self,
        query: Mapping[str, Any],
        workspace: Workspace,
        user: UserContext,
        calendar: CalendarConfig,
        today: date,
        scan: Scan | None = None,
        *,
        salt: str = "",
    ) -> None:
        super().__init__(query, workspace, user, calendar, today, scan)
        self.workspace = workspace
        self.salt = salt
        self._soft: dict[str, Step] = {}  # joined only for a choice, by an inner join

    # ---- what the cubes of a query are ---------------------------------------------

    def shapes(self, needs: Sequence[Need]) -> list[Shape]:
        """A cube for each block of the query, with the fields of `needs` that reach it.
        Raises the problems of the query, as running it would."""
        asked = self._asked()
        blocks = self._blocks(asked)
        self._filter(blocks, asked.conditions)
        self.problems.raise_if_any()
        fixed = json.dumps(
            {key: self.query[key] for key in ("filters", "segments") if self.query.get(key)},
            sort_keys=True,
        )
        own = {group.ref for group in asked.groups}
        aggregates: dict[Block, dict[str, Measure]] = {}
        for path, source, measure in asked.measures():
            for table, aggregate in self._aggregates(path, source, measure):
                named = aggregates.setdefault((table, aggregate.relationship), {})
                named[f"{table}.{aggregate.name}"] = aggregate
        found = []
        for block in blocks:
            key = (block.base, block.override)
            joined = set(block.joins)
            for ref, aggregate in aggregates.get(key, {}).items():
                self._measure_or_problem(ref, block, self.sources[block.base], aggregate)
            inner = [
                t for t, (_, kind) in block.joins.items() if t not in joined and kind == "inner"
            ]
            reached = [
                replace(need, strict=need.ref in own and self._drops(block, need))
                for need in needs
                if self._reaches(block, need)
            ]
            found.append(
                Shape(
                    key,
                    fixed,
                    tuple(sorted(reached, key=lambda need: need.ref)),
                    tuple(sorted(aggregates.get(key, {}))),
                    inner=tuple(sorted(inner)),
                )
            )
        self.problems.raise_if_any()
        return found

    def _reaches(self, block: _Block, need: Need) -> bool:
        table = need.ref.partition(".")[0]
        return block.reaches(table) or table in self._filtered_by(block).paths

    def _through_many(self, block: _Block, table: str) -> bool:
        path = self._filtered_by(block).paths.get(table, ())
        first = next((step for step in path if step.spreads), None)
        return first is not None and first.forward

    def _drops(self, block: _Block, need: Need) -> bool:
        """Whether joining the field's table leaves rows out."""
        path = block.reach.paths.get(need.ref.partition(".")[0], ())
        return bool(path) and path[0].rel.join_type == "inner"

    # ---- one cube ------------------------------------------------------------------

    def cube(
        self, shape: Shape, max_rows: int, timeout_s: float, sketched: Collection[str]
    ) -> Cube:
        block, grouped, fields = self._grouped(shape, sketched)
        columns: list[exp.Expr] = []
        parts: dict[str, tuple[Part, ...]] = {}
        for ref, kind, value in self._parts(block, shape, sketched):
            name = f"_m{len(columns)}"
            columns.append(exp.alias_(value, name, quoted=True))
            parts[ref] = (*parts.get(ref, ()), Part(kind, name))
        # Lists are made last: the tables measures need are joined by now.
        statement = self._from(block, [*grouped(), *columns])
        groups = len(statement.expressions) - len(columns)
        if groups:
            statement = statement.group_by(*[exp.Literal.number(i + 1) for i in range(groups)])
        return Cube(
            self._compiled(statement.limit(max_rows + 1), max_rows, timeout_s), fields, parts
        )

    def lengths(self, shape: Shape, timeout_s: float) -> tuple[CompiledQuery, tuple[str, ...]]:
        """One row: for each distinct count of a shape, how long its lists are in all, and
        then how long its sketches would be."""
        block, grouped, _ = self._grouped(shape, ())
        counted = [ref for ref in shape.measures if self._aggregate(ref)[1].agg == "count_distinct"]
        inner: list[exp.Expr] = []
        for ref in counted:
            source, measure = self._aggregate(ref)
            for value in (None, self._sketched):
                column = exp.column(
                    str(measure.column), table=source.model.dataset, quoted=True
                )  # fmt: skip
                number = exp.Count(
                    this=exp.Distinct(expressions=[value(column) if value else column])
                )
                inner.append(
                    exp.alias_(
                        self._with(block, source, measure, number), f"_n{len(inner)}", quoted=True
                    )
                )
        statement = self._from(block, [*grouped(), *inner])
        groups = len(statement.expressions) - len(inner)
        if groups:
            statement = statement.group_by(*[exp.Literal.number(i + 1) for i in range(groups)])
        outer = exp.select(
            *[
                exp.alias_(
                    exp.cast(exp.Sum(this=exp.column(f"_n{i}", quoted=True)), "DOUBLE"),
                    f"_n{i}",
                    quoted=True,
                )
                for i in range(len(inner))
            ]
        ).from_(statement.subquery("_opsis_lists"))
        return self._compiled(outer, 1, timeout_s), tuple(counted)

    def _compiled(self, statement: exp.Select, limit: int, timeout_s: float) -> CompiledQuery:
        self.problems.raise_if_any()
        text = statement.sql(dialect=DIALECT, comments=False)
        tables = tuple(self.sources[name].table for name in self.used)
        return CompiledQuery(text, (), tables, limit, timeout_s, self.rls_bypassed)

    def _grouped(self, shape: Shape, sketched: Collection[str]) -> Any:
        """The block with its own filters, and what it is grouped by: a function, as the
        measures' own tables must be joined first. Fills the places of the fields."""
        block = self._block(*shape.block)
        self._use(block.base)
        for need in shape.needs:
            if need.strict:
                self._join(block, need.ref.partition(".")[0])
        conditions = self._asked().conditions
        self._place(block, conditions)
        # The same conditions once more, for the lists: a row's list has only those rows
        # of the other table that its own semi-join accepts.
        tree = _Tree()
        for condition in conditions:
            if not all(block.reaches(table) for table in condition.tables):
                if self._through_many(block, condition.tables[0]):
                    continue  # no list has fields of that side (see exports/plan.py)
                node = self._node(tree, block, condition.tables[0])
                if node is not None:
                    node.conditions.extend(condition.build({node.table: node.alias}) or [])
        fields: dict[str, Place] = {}

        def grouped() -> list[exp.Expr]:
            columns: list[exp.Expr] = []
            listed: dict[str, list[Need]] = {}
            for need in shape.needs:
                table = need.ref.partition(".")[0]
                if not block.reaches(table):
                    if self._node(tree, block, table) is not None:
                        listed.setdefault(table, []).append(need)
                    continue
                present = self._join_softly(block, table)
                value, mark = self._valued(need, table, present)
                name = f"_g{len(fields)}"
                columns.append(exp.alias_(value, name, quoted=True))
                if mark is not None:
                    columns.append(exp.alias_(mark, f"{name}_mark", quoted=True))
                fields[need.ref] = Place(name, None, f"{name}_mark" if mark is not None else None)
            for index, root in enumerate(tree.roots):
                if not _holds(tree, root, listed):
                    continue
                name = f"_s{index}"
                lists, members = self._lists(block, tree, root, listed)
                columns.append(exp.alias_(lists, name, quoted=True))
                for ref, (member, mark_name) in members.items():
                    fields[ref] = Place(name, member, mark_name)
            return columns

        return block, grouped, fields

    # ---- fields --------------------------------------------------------------------

    def _join_softly(self, block: _Block, table: str) -> exp.Expr | None:
        """Join a table to filter by it, dropping no row. Returns the test for a row that
        an inner join would have kept, or None when it would have kept them all."""
        tests: list[exp.Expr] = []
        kept_left = False
        for step in () if table == block.base else block.reach.paths.get(table, ()):
            kind = "left" if kept_left else step.rel.join_type
            kept_left = kept_left or kind == "left"
            if step.end not in block.joins:
                block.joins[step.end] = (step, "left")
                self._use(step.end)
                if kind == "inner":
                    self._soft[step.end] = step
            if step.end in self._soft:
                tests.append(self._there(self._soft[step.end], step.end))
        return exp.and_(*tests) if tests else None

    def _there(self, step: Step, alias: str) -> exp.Expr:
        """Whether a step that keeps every row found one: the keys it met on are there."""
        key = exp.column(step.end_columns[0], table=alias, quoted=True)
        return exp.Not(this=exp.Is(this=key, expression=exp.null()))

    def _valued(
        self, need: Need, alias: str, present: exp.Expr | None
    ) -> tuple[exp.Expr, exp.Expr | None]:
        """A field's value, and how it is marked when it may not be itself."""
        source, dim = self._dimension_of(need.ref)
        value = self._field_value(need, source, dim, alias)
        marks: list[tuple[exp.Expr, int]] = []
        if present is not None:
            marks.append((exp.not_(present), ABSENT))  # in brackets: it may be "a AND b"
        if need.chosen_in:
            chosen: exp.Expr = exp.In(this=value.copy(), query=self._choices(need).subquery())
            known = [self._literal(one, dim.type) for one in need.chosen]
            literals = [one for one in known if one is not None]
            if literals:
                chosen = exp.or_(chosen, exp.In(this=value.copy(), expressions=literals))
            # A blank has no name to keep. And it is not "in" an empty list of values.
            named = exp.Not(this=exp.Is(this=value.copy(), expression=exp.null()))
            marks.append((exp.and_(named, exp.not_(chosen)), OTHER))
        if not marks:
            return value, None
        mark = exp.Case(
            ifs=[exp.If(this=test, true=exp.Literal.number(name)) for test, name in marks],
            default=exp.Literal.number(0),
        )
        shown = exp.Case(
            ifs=[exp.If(this=test.copy(), true=exp.null()) for test, _ in marks], default=value
        )
        return shown, mark

    def _literal(self, value: str, kind: str) -> exp.Expr | None:
        """A chosen value, or None for one the field cannot have (an old link)."""
        before = len(self.problems.items)
        made = self._value("/", json.loads(value), kind)
        del self.problems.items[before:]
        return made

    def _field_value(self, need: Need, source: Source, dim: Dimension, alias: str) -> exp.Expr:
        value = self._dimension_or_problem("/dimensions", source, dim, alias) or exp.null()
        return value if need.grain is None else grain_expression(value, need.grain, self.calendar)

    def _dimension_of(self, ref: str) -> tuple[Source, Dimension]:
        found = self.dimension("/dimensions", ref)
        if found is None:
            self.problems.raise_if_any()
        assert found is not None
        return found

    def _choices(self, need: Need) -> exp.Select | exp.Union:
        """The values of a field that what it is chosen in can show."""
        found: exp.Select | exp.Union | None = None
        for query in need.chosen_in:
            other = _CubeCompiler(
                json.loads(query), self.workspace, self.user, self.calendar, self.today, self.scan
            )
            asked = other._asked()
            blocks = other._blocks(asked)
            table = need.ref.partition(".")[0]
            for block in blocks:
                if block.reaches(table):
                    other._join(block, table)
            other._filter(blocks, asked.conditions)
            for block in blocks:
                if not block.reaches(table):
                    continue
                source, dim = other._dimension_of(need.ref)
                value = other._field_value(need, source, dim, table)
                block.where.append(exp.Not(this=exp.Is(this=value.copy(), expression=exp.null())))
                values = other._from(block, [exp.alias_(value, "_opsis_value", quoted=True)])
                found = values if found is None else exp.union(found, values, distinct=False)
            other.problems.raise_if_any()
            for name in other.used:
                self._use(name)
            self.rls_bypassed = self.rls_bypassed or other.rls_bypassed
        assert found is not None
        return found

    def _lists(
        self, block: _Block, tree: _Tree, root: str, listed: Mapping[str, Sequence[Need]]
    ) -> tuple[exp.Expr, dict[str, tuple[str, str | None]]]:
        """For each row of the block, the different combinations of the values it is
        related to in `root` and the tables that filter that, in order (so that equal lists
        are equal). Returns the names of each field's value and mark in them."""
        members: dict[str, tuple[str, str | None]] = {}
        entries: list[exp.Expr] = []
        first = tree.nodes[root]
        self._use(root)
        where = [self._match(first.step, block.base, first.alias), *first.conditions]
        joins: list[tuple[exp.Expr, exp.Expr, str]] = []

        def add(name: str, value: exp.Expr) -> None:
            entries.append(
                exp.PropertyEQ(this=exp.to_identifier(name, quoted=True), expression=value)
            )

        def visit(table: str, present: exp.Expr | None) -> None:
            node = tree.nodes[table]
            for need in listed.get(table, ()):
                value, mark = self._valued(need, node.alias, present)
                name = f"v{len(members)}"
                add(name, value)
                if mark is not None:
                    add(f"{name}_mark", mark)
                members[need.ref] = (name, f"{name}_mark" if mark is not None else None)
            for child in node.children:
                inner = tree.nodes[child]
                if not _holds(tree, child, listed):  # only filters of the tile's own
                    where.append(self._exists(tree.nodes, child, node.alias))
                    continue
                self._use(child)
                fixed = _filters(tree, child)
                on = [self._match(inner.step, node.alias, inner.alias), *inner.conditions]
                joins.append(
                    (
                        self._read(self.sources[child], inner.alias),
                        exp.and_(*on),
                        "inner" if fixed else "left",
                    )
                )
                visit(child, None if fixed else self._there(inner.step, inner.alias))

        visit(root, None)
        combination = exp.Anonymous(
            this="list", expressions=[exp.Distinct(expressions=[exp.Struct(expressions=entries)])]
        )
        rows = exp.select(exp.Anonymous(this="list_sort", expressions=[combination])).from_(
            self._read(self.sources[root], first.alias)
        )
        for table_rows, on, kind in joins:
            rows = rows.join(table_rows, on=on, join_type=kind)
        return rows.where(exp.and_(*where)).subquery(), members

    # ---- measures ------------------------------------------------------------------

    def _aggregate(self, ref: str) -> tuple[Source, Measure]:
        found = self.measure("/measures", ref)
        if found is None:
            self.problems.raise_if_any()
        assert found is not None
        return found

    def _parts(
        self, block: _Block, shape: Shape, sketched: Collection[str]
    ) -> list[tuple[str, str, exp.Expr]]:
        found: list[tuple[str, str, exp.Expr]] = []
        for ref in shape.measures:
            source, measure = self._aggregate(ref)
            for kind in parts_of(measure, ref in sketched):
                found.append((ref, kind, self._part(block, source, measure, kind)))
        for need in shape.bounds:
            table = need.ref.partition(".")[0]
            present = self._join_softly(block, table)
            source, dim = self._dimension_of(need.ref)
            value = self._field_value(need, source, dim, table)
            if dim.type == "number":
                value = exp.cast(value, "DOUBLE")
            if present is not None:
                value = exp.Case(ifs=[exp.If(this=present, true=value)])
            found.append((need.ref, "min", exp.Min(this=value)))
            found.append((need.ref, "max", exp.Max(this=value.copy())))
        return found

    def _part(self, block: _Block, source: Source, measure: Measure, kind: str) -> exp.Expr:
        column = exp.column(str(measure.column), table=source.model.dataset, quoted=True)
        if kind == "list":
            return self._with(block, source, measure, _distinct(column), column)
        if kind == "sketch":
            return self._with(block, source, measure, _distinct(self._sketched(column)), column)
        value = self.measure_sql(block, source, replace(measure, agg=kind))
        number = kind in ("sum", "count") or source.columns.get(str(measure.column)) in NUMBERS
        return exp.cast(value, "DOUBLE") if number else value

    def _with(
        self,
        block: _Block,
        source: Source,
        measure: Measure,
        aggregate: exp.Expr,
        filled: exp.Expr | None = None,
    ) -> exp.Expr:
        """An aggregate over the rows that a measure counts. With `filled`, only those that
        have a value there."""
        made = self.measure_sql(block, source, replace(measure, agg="count"))
        tests = [made.expression.this] if isinstance(made, exp.Filter) else []
        if filled is not None:
            tests.append(exp.Not(this=exp.Is(this=filled.copy(), expression=exp.null())))
        if not tests:
            return aggregate
        return exp.Filter(this=aggregate, expression=exp.Where(this=exp.and_(*tests)))

    def _sketched(self, value: exp.Expr) -> exp.Expr:
        """A value as its entry in a sketch: the register it belongs to, and the place of
        the first one in the rest of its hash. The hash begins with a secret of this export,
        so nobody can work out which entry a value of theirs would make."""
        text = exp.cast(value.copy(), "VARCHAR")
        hashed = exp.Anonymous(
            this="md5_number_lower",
            expressions=[exp.DPipe(this=exp.Literal.string(self.salt), expression=text)],
        )
        register = exp.BitwiseAnd(
            this=hashed, expression=exp.Literal.number((1 << SKETCH_BITS) - 1)
        )
        rest = exp.BitwiseRightShift(this=hashed.copy(), expression=exp.Literal.number(SKETCH_BITS))
        length = exp.Anonymous(
            this="length", expressions=[exp.Anonymous(this="bin", expressions=[rest])]
        )
        rank = exp.Sub(this=exp.Literal.number(64 - SKETCH_BITS + 1), expression=length)
        entry = exp.Add(
            this=exp.Mul(
                this=exp.Paren(this=register), expression=exp.Literal.number(1 << RANK_BITS)
            ),
            expression=exp.Paren(this=rank),
        )
        return exp.cast(exp.Paren(this=entry), "INTEGER")


def _distinct(value: exp.Expr) -> exp.Expr:
    return exp.Anonymous(this="list", expressions=[exp.Distinct(expressions=[value.copy()])])


def _filters(tree: _Tree, table: str) -> bool:
    """Whether a condition of the tile's own is on a table or on those that filter it."""
    node = tree.nodes[table]
    return bool(node.conditions) or any(_filters(tree, child) for child in node.children)


def _holds(tree: _Tree, table: str, listed: Mapping[str, Sequence[Need]]) -> bool:
    """Whether a field is wanted of a table or of those that filter it."""
    return table in listed or any(
        _holds(tree, child, listed) for child in tree.nodes[table].children
    )


# ---- the module's functions ----------------------------------------------------------


@dataclass(frozen=True)
class Reader:
    """Who cubes are made for, and how."""

    workspace: Workspace
    user: UserContext
    calendar: CalendarConfig
    today: date
    salt: str
    timeout_s: float
    max_rows: int
    scan: Scan | None = None

    def _compiler(self, query: Mapping[str, Any]) -> _CubeCompiler:
        return _CubeCompiler(
            query, self.workspace, self.user, self.calendar, self.today, self.scan, salt=self.salt
        )

    def columns(self, query: Mapping[str, Any], max_rows: int) -> tuple[ResultColumn, ...]:
        """The columns a query's answer has. Raises ApiError(422) for one that cannot run."""
        return self._compiler(query).compile(max_rows, self.timeout_s)[1]

    def is_date(self, ref: str) -> bool:
        """Whether a field holds dates without a time of day."""
        table, _, name = ref.partition(".")
        source = self.workspace.sources.get(table)
        dim = source.model.dimensions.get(name) if source is not None else None
        if source is None or dim is None:
            return False
        return _dimension_type(source, dim) == ColumnType.DATE

    def shapes(self, query: Mapping[str, Any], needs: Sequence[Need]) -> list[Shape]:
        """The cubes that answer a tile's own query (nothing chosen in it) for every choice
        in the fields of `needs`, one for each block. Raises ApiError(422) for a query
        that could not be run."""
        return self._compiler(query).shapes(needs)

    def cube(self, shape: Shape, sketched: Collection[str] = ()) -> Cube:
        """`sketched` are the distinct counts ("table.measure") kept as a sketch."""
        made = self._compiler(json.loads(shape.fixed))
        return made.cube(shape, self.max_rows, self.timeout_s, sketched)

    def lengths(self, shape: Shape) -> tuple[CompiledQuery, tuple[str, ...]] | None:
        """A query for how long the lists of a shape's distinct counts are, and their
        sketches (two numbers for each), or None without any."""
        models = self.workspace.models
        counted = any(
            models[table].measures[name].agg == "count_distinct"
            for table, _, name in (ref.partition(".") for ref in shape.measures)
        )
        if not counted:
            return None
        return self._compiler(json.loads(shape.fixed)).lengths(shape, self.timeout_s)
