"""How a rule of an input can be carried onto a transform's table (ADR-032, R3).

A transform's query is read once, at build time, over its inputs' columns. Each place
an input is read is an *occurrence* (a self-join reads one input twice). For each
occurrence the analysis records:

- the input columns that reach the output unchanged, and in which output columns
  (a plain column reference, renamed or not, through joins, CTEs and subqueries in
  FROM, and as a GROUP BY key);
- for every step that combines rows (GROUP BY, DISTINCT, a window, UNION), which of
  the occurrence's columns that step keeps apart (its keys);
- or why no rule can be carried at all: LIMIT, OFFSET, QUALIFY, SAMPLE, INTERSECT,
  EXCEPT, a subquery in an expression, a SEMI, ANTI, ASOF or POSITIONAL join, or
  ROLLUP, CUBE and GROUPING SETS (their subtotals combine everything).

A rule using columns C of an input is carried when, for every occurrence of that
input, nothing denied it, every step that combined rows kept C apart, and every
column of C reaches the output: it is then checked on those output columns. Anything
the analysis cannot follow is treated as not unchanged, so a rule is never carried
on a guess. DuckDB's own names for the output are compared with the analysis's at
build time; if they differ, nothing is carried.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlglot import exp

from opsis.transforms.functions import SQLGLOT_AGGREGATES
from opsis.transforms.gates import function_name

MAX_OCCURRENCES = 256

LIMIT = "it keeps some rows by comparing them with other rows (LIMIT, OFFSET or FETCH)"
QUALIFY = "QUALIFY keeps rows by comparing them with other rows"
SAMPLE = "SAMPLE keeps a random part of the rows"
SUBQUERY = "a subquery reads it, so other rows decide which rows are kept or what they show"
SEMI = "a SEMI or ANTI join keeps rows by whether rows of another table exist"
ASOF = "an ASOF join picks rows by comparing them with other rows"
POSITIONAL = "a POSITIONAL join pairs rows by their position among all rows"
SETS = "INTERSECT and EXCEPT keep rows by comparing them with another query's rows"
SUBTOTALS = "ROLLUP, CUBE and GROUPING SETS add subtotals that combine every row"


class TooComplex(Exception):
    """The query reads its inputs in too many places to follow."""


@dataclass
class Occurrence:
    input: str
    denied: str | None = None
    keys: list[frozenset[str]] = field(default_factory=list)


# For one output column: occurrence id -> the input column it is, unchanged.
Lineage = dict[int, str]


@dataclass
class Relation:
    names: list[str]  # lower case; "" where DuckDB makes up the name
    lineage: list[Lineage]
    occurrences: dict[int, Occurrence]

    def deny(self, reason: str) -> None:
        for occurrence in self.occurrences.values():
            if occurrence.denied is None:
                occurrence.denied = reason

    def mix(self, keys: Sequence[Lineage]) -> None:
        """Rows are combined; `keys` are what keeps them apart."""
        for oid, occurrence in self.occurrences.items():
            occurrence.keys.append(frozenset(key[oid] for key in keys if oid in key))


def _subqueries(node: exp.Expr | None) -> Iterator[exp.Query]:
    """Queries inside an expression, outermost only."""
    if node is None:
        return
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, exp.Query):
            yield current
            continue
        stack.extend(current.iter_expressions())


def _is_aggregate(node: exp.Expr) -> bool:
    if isinstance(node, exp.AggFunc):
        return True
    return isinstance(node, exp.Anonymous) and function_name(node) in SQLGLOT_AGGREGATES


def _aggregates(node: exp.Expr | None) -> bool:
    """True when the expression aggregates rows outside any window or subquery."""
    if node is None:
        return False
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, exp.Window | exp.Query):
            continue
        if _is_aggregate(current):
            return True
        stack.extend(current.iter_expressions())
    return False


def _windows(node: exp.Expr | None) -> Iterator[exp.Window]:
    if node is None:
        return
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, exp.Query):
            continue
        if isinstance(current, exp.Window):
            yield current
        stack.extend(current.iter_expressions())


@dataclass
class _From:
    """The FROM clause read so far: each source by alias, and the columns `*` gives."""

    sources: dict[str, Relation] = field(default_factory=dict)
    star: list[tuple[str, Lineage]] = field(default_factory=list)
    merged: dict[str, Lineage] = field(default_factory=dict)  # USING and NATURAL columns
    occurrences: dict[int, Occurrence] = field(default_factory=dict)


class Analyser:
    def __init__(self, inputs: Mapping[str, tuple[str, Sequence[str]]]) -> None:
        """`inputs`: for each CTE that holds an input (by its name in the query), the
        input's name and its columns."""
        self.inputs = {name.lower(): value for name, value in inputs.items()}
        self.count = 0

    def _new(self, occurrence: Occurrence, into: dict[int, Occurrence]) -> int:
        self.count += 1
        if self.count > MAX_OCCURRENCES:
            raise TooComplex
        into[self.count] = occurrence
        return self.count

    def _instance(self, template: Relation) -> Relation:
        """A CTE read again: the same analysis with occurrences of its own."""
        ids: dict[int, int] = {}
        occurrences: dict[int, Occurrence] = {}
        for oid, found in template.occurrences.items():
            copy = Occurrence(found.input, found.denied, list(found.keys))
            ids[oid] = self._new(copy, occurrences)
        lineage = [{ids[o]: c for o, c in item.items()} for item in template.lineage]
        return Relation(list(template.names), lineage, occurrences)

    # ---- queries -------------------------------------------------------------------------

    def query(self, node: exp.Expr, ctes: Mapping[str, Relation]) -> Relation:
        if isinstance(node, exp.Subquery):
            return self.query(node.this, ctes)
        ctes = self._with(node, ctes)
        if isinstance(node, exp.Select):
            return self._select(node, ctes)
        if isinstance(node, exp.SetOperation):
            return self._set_operation(node, ctes)
        raise TooComplex

    def _with(self, node: exp.Expr, ctes: Mapping[str, Relation]) -> dict[str, Relation]:
        names = dict(ctes)
        found = node.args.get("with_")
        if isinstance(found, exp.With):
            for cte in found.expressions:
                if cte.alias_or_name.lower() in self.inputs:
                    continue  # an input: read where it is named (_source)
                body = self.query(cte.this, names)
                alias = cte.args.get("alias")
                if isinstance(alias, exp.TableAlias) and alias.columns:
                    body = _renamed(body, [c.name for c in alias.columns])
                names[cte.alias_or_name.lower()] = body
        return names

    def _source(self, node: exp.Expr, ctes: Mapping[str, Relation]) -> tuple[str, Relation]:
        alias = node.args.get("alias")
        if isinstance(node, exp.Table):
            name = node.name.lower()
            if name in ctes:
                relation = self._instance(ctes[name])
            elif name in self.inputs:
                input_name, columns = self.inputs[name]
                occurrences: dict[int, Occurrence] = {}
                oid = self._new(Occurrence(input_name), occurrences)
                relation = Relation(
                    [c.lower() for c in columns], [{oid: c} for c in columns], occurrences
                )
            else:
                relation = Relation([], [], {})
            if node.args.get("sample"):
                relation.deny(SAMPLE)
            label = node.alias_or_name
        elif isinstance(node, exp.Subquery | exp.Lateral):
            relation = self.query(node.this, ctes)
            label = node.alias_or_name
        elif isinstance(node, exp.Values):
            width = len(node.expressions[0].expressions) if node.expressions else 0
            relation = Relation([""] * width, [{} for _ in range(width)], {})
            label = node.alias_or_name
        else:
            raise TooComplex
        if isinstance(alias, exp.TableAlias) and alias.columns:
            relation = _renamed(relation, [c.name for c in alias.columns])
        return label.lower(), relation

    def _deny_subqueries(
        self, node: exp.Expr | None, ctes: Mapping[str, Relation], into: dict[int, Occurrence]
    ) -> None:
        for query in _subqueries(node):
            inner = self.query(query, ctes)
            inner.deny(SUBQUERY)
            into.update(inner.occurrences)

    def _from(self, node: exp.Select, ctes: Mapping[str, Relation]) -> _From:
        found = _From()
        first = node.args.get("from_")
        if isinstance(first, exp.From):
            alias, relation = self._source(first.this, ctes)
            found.sources[alias] = relation
            found.star += list(zip(relation.names, relation.lineage, strict=True))
            found.occurrences.update(relation.occurrences)
        for join in node.args.get("joins") or []:
            self._join(join, found, ctes)
        return found

    def _join(self, join: exp.Join, found: _From, ctes: Mapping[str, Relation]) -> None:
        alias, relation = self._source(join.this, ctes)
        kind = str(join.args.get("kind") or "").upper()
        side = str(join.args.get("side") or "").upper()
        method = str(join.args.get("method") or "").upper()
        self._deny_subqueries(join.args.get("on"), ctes, found.occurrences)
        found.occurrences.update(relation.occurrences)
        if kind in ("SEMI", "ANTI"):
            relation.deny(SEMI)
            return  # its columns are not in the result
        if method == "ASOF":
            relation.deny(ASOF)
        if method == "POSITIONAL":
            relation.deny(POSITIONAL)
            for occurrence in found.occurrences.values():
                occurrence.denied = occurrence.denied or POSITIONAL
        using = [str(u.name).lower() for u in join.args.get("using") or []]
        if method == "NATURAL":
            have = {name for name, _ in found.star}
            using = [name for name in relation.names if name and name in have]
        found.sources[alias] = relation
        for name in dict.fromkeys(using):
            right = _lineage_of_name(relation, name)
            positions = [i for i, (n, _) in enumerate(found.star) if n == name]
            left: Lineage = found.star[positions[0]][1] if len(positions) == 1 else {}
            if side == "LEFT":
                merged = dict(left)
            elif side == "RIGHT":
                merged = dict(right)
            elif side == "FULL":
                merged = {}
            else:
                merged = {**left, **right}
            found.merged[name] = merged
            if len(positions) == 1:
                found.star[positions[0]] = (name, merged)
        skip = set(using)
        found.star += [
            (n, lineage)
            for n, lineage in zip(relation.names, relation.lineage, strict=True)
            if not (n and n in skip)
        ]

    def _resolve(
        self, column: exp.Column, scope: _From, outputs: Sequence[tuple[str, Lineage]]
    ) -> Lineage:
        """A column reference's lineage: a source's column, a USING column, or an earlier
        output's alias (DuckDB looks at the sources first). Anything else: none."""
        name = column.name.lower()
        table = column.table.lower() if column.table else ""
        if table:
            relation = scope.sources.get(table)
            if relation is None:
                return {}
            return _lineage_of_name(relation, name)
        if name in scope.merged:
            return dict(scope.merged[name])
        matches = [r for r in scope.sources.values() if name in r.names]
        if len(matches) == 1:
            return _lineage_of_name(matches[0], name)
        if matches:
            return {}  # ambiguous: DuckDB refuses it
        earlier = [lineage for n, lineage in outputs if n == name]
        return dict(earlier[0]) if len(earlier) == 1 else {}

    def _lineage(
        self, node: exp.Expr, scope: _From, outputs: Sequence[tuple[str, Lineage]]
    ) -> Lineage:
        while isinstance(node, exp.Paren):
            node = node.this
        if isinstance(node, exp.Column) and not isinstance(node.this, exp.Star):
            return self._resolve(node, scope, outputs)
        return {}

    def _star(
        self, star: exp.Star, items: list[tuple[str, Lineage]], scope: _From
    ) -> list[tuple[str, Lineage]]:
        excluded = {str(c.name).lower() for c in star.args.get("except_") or []}
        replaced = {
            str(a.alias).lower(): self._lineage(a.this, scope, [])
            for a in star.args.get("replace") or []
            if isinstance(a, exp.Alias)
        }
        renamed = {
            str(a.this.name).lower(): str(a.alias).lower()
            for a in star.args.get("rename") or []
            if isinstance(a, exp.Alias) and isinstance(a.this, exp.Column)
        }
        if star.args.get("ilike"):
            return [("", {}) for name, _ in items]  # names chosen by a pattern: none kept
        result = []
        for name, lineage in items:
            if name in excluded:
                continue
            if name in replaced:
                lineage = replaced[name]
            result.append((renamed.get(name, name), lineage))
        return result

    def _select(self, node: exp.Select, ctes: Mapping[str, Relation]) -> Relation:
        scope = self._from(node, ctes)
        occurrences = scope.occurrences
        outputs: list[tuple[str, Lineage]] = []
        for item in node.expressions:
            if isinstance(item, exp.Star):
                outputs += self._star(item, scope.star, scope)
                continue
            if isinstance(item, exp.Column) and isinstance(item.this, exp.Star):
                relation = scope.sources.get(item.table.lower())
                items = list(zip(relation.names, relation.lineage, strict=True)) if relation else []
                outputs += self._star(item.this, items, scope)
                continue
            self._deny_subqueries(item, ctes, occurrences)
            name = item.alias_or_name.lower() if isinstance(item, exp.Alias | exp.Column) else ""
            outputs.append((name, self._lineage(item.unalias(), scope, outputs)))
        for key in ("where", "having", "order", "group"):
            self._deny_subqueries(node.args.get(key), ctes, occurrences)
        relation = Relation(
            [n for n, _ in outputs], [lineage for _, lineage in outputs], occurrences
        )

        group = node.args.get("group")
        aggregated = group is not None or any(
            _aggregates(n) for n in [*node.expressions, node.args.get("having")]
        )
        if aggregated:
            keys = self._group_keys(node, group, scope, outputs)
            if keys is None:
                relation.deny(SUBTOTALS)
            else:
                relation.mix(keys)
        named = {
            str(w.this.name).lower(): w
            for w in node.args.get("windows") or []
            if isinstance(w, exp.Window) and isinstance(w.this, exp.Identifier)
        }
        for item in node.expressions:
            for window in _windows(item):
                partition = window.args.get("partition_by") or []
                reference = window.args.get("alias")
                if not partition and isinstance(reference, exp.Identifier):
                    base = named.get(str(reference.name).lower())
                    partition = (base.args.get("partition_by") or []) if base else []
                relation.mix([self._lineage(p, scope, outputs) for p in partition])
        distinct = node.args.get("distinct")
        if isinstance(distinct, exp.Distinct):
            on = distinct.args.get("on")
            if on is not None:
                ons: list[exp.Expr] = on.expressions if isinstance(on, exp.Tuple) else [on]
                relation.mix([self._lineage(item, scope, outputs) for item in ons])
            else:
                relation.mix(relation.lineage)
        if node.args.get("qualify") is not None:
            relation.deny(QUALIFY)
        if node.args.get("limit") is not None or node.args.get("offset") is not None:
            relation.deny(LIMIT)
        if node.args.get("sample") is not None:
            relation.deny(SAMPLE)
        return relation

    def _group_keys(
        self,
        node: exp.Select,
        group: exp.Group | None,
        scope: _From,
        outputs: Sequence[tuple[str, Lineage]],
    ) -> list[Lineage] | None:
        """What keeps rows apart when they are grouped; None for subtotals."""
        if group is None:
            return []  # one row for everything
        if any(group.args.get(k) for k in ("rollup", "cube", "grouping_sets")) or any(
            isinstance(e, exp.Rollup | exp.Cube | exp.GroupingSets) for e in group.expressions
        ):
            return None
        if group.args.get("all"):
            return [
                lineage
                for item, (_, lineage) in zip(node.expressions, outputs, strict=False)
                if not _aggregates(item)
            ]
        keys = []
        for key in group.expressions:
            if isinstance(key, exp.Literal) and not key.is_string:
                position = int(key.name) - 1
                keys.append(dict(outputs[position][1]) if 0 <= position < len(outputs) else {})
            else:
                keys.append(self._lineage(key, scope, outputs))
        return keys

    def _set_operation(self, node: exp.SetOperation, ctes: Mapping[str, Relation]) -> Relation:
        left = self.query(node.this, ctes)
        right = self.query(node.expression, ctes)
        occurrences = {**left.occurrences, **right.occurrences}
        if node.args.get("by_name"):
            names = list(left.names) + [n for n in right.names if n not in left.names]
            lineage = [{**_lineage_of_name(left, n), **_lineage_of_name(right, n)} for n in names]
        else:
            names = list(left.names)
            lineage = [{**a, **b} for a, b in zip(left.lineage, right.lineage, strict=False)]
        relation = Relation(names, lineage, occurrences)
        if isinstance(node, exp.Intersect | exp.Except):
            relation.deny(SETS)
        elif node.args.get("distinct"):
            relation.mix(relation.lineage)
        self._deny_subqueries(node.args.get("order"), ctes, occurrences)
        if node.args.get("limit") is not None or node.args.get("offset") is not None:
            relation.deny(LIMIT)
        return relation


def _lineage_of_name(relation: Relation, name: str) -> Lineage:
    positions = [i for i, n in enumerate(relation.names) if n == name]
    return dict(relation.lineage[positions[0]]) if len(positions) == 1 else {}


def _renamed(relation: Relation, names: Sequence[str]) -> Relation:
    """Column aliases (`t(a, b)`): the first columns take the new names."""
    renamed = list(relation.names)
    for index, name in enumerate(names[: len(renamed)]):
        renamed[index] = name.lower()
    return Relation(renamed, relation.lineage, relation.occurrences)


# ---- the result ---------------------------------------------------------------------------


def analyse(
    query: exp.Query, inputs: Mapping[str, tuple[str, Sequence[str]]], output: Sequence[str]
) -> dict[str, Any]:
    """The analysis of a transform's query, stored with its build. `inputs` maps each
    input's CTE name to the input's name and columns; `output` is the columns DuckDB
    wrote, in order. JSON: {"occurrences": [{"input", "denied", "keys": [[col]],
    "columns": {input column: [output column]}}]} or {"error": why nothing carries}."""
    try:
        relation = Analyser(inputs).query(query, {})
    except TooComplex:
        return {"error": "the query reads its inputs in too many places to follow"}
    if len(relation.names) != len(output) or any(
        name and name != actual.lower()
        for name, actual in zip(relation.names, output, strict=False)
    ):
        return {"error": "Opsis could not match the transform's columns to its query"}
    found = []
    for oid, occurrence in sorted(relation.occurrences.items()):
        columns: dict[str, list[str]] = {}
        for position, lineage in enumerate(relation.lineage):
            if oid in lineage:
                columns.setdefault(lineage[oid], []).append(output[position])
        found.append(
            {
                "input": occurrence.input,
                "denied": occurrence.denied,
                "keys": [sorted(key) for key in occurrence.keys],
                "columns": columns,
            }
        )
    return {"occurrences": found}


def carry(
    analysis: Mapping[str, Any], input_name: str, columns: frozenset[str]
) -> list[dict[str, str]] | str:
    """How a rule of `input_name` that uses `columns` is checked on the transform's
    table: one mapping (input column -> output column) per occurrence of the input, all
    of which must hold. Or why it cannot be carried."""
    if analysis.get("error"):
        return str(analysis["error"])
    mappings = []
    for occurrence in analysis.get("occurrences") or []:
        if occurrence.get("input") != input_name:
            continue
        if occurrence.get("denied"):
            return str(occurrence["denied"])
        for key in occurrence.get("keys") or []:
            apart = set(key)
            missing = sorted(c for c in columns if c not in apart)
            if missing:
                listed = ", ".join(missing)
                return (
                    f"rows are combined (GROUP BY, DISTINCT, a window or UNION) without "
                    f"keeping {listed} apart"
                )
        mapping = {}
        for column in sorted(columns):
            targets = (occurrence.get("columns") or {}).get(column) or []
            if not targets:
                return f"the column {column} does not reach the transform's table unchanged"
            mapping[column] = targets[0]
        mappings.append(mapping)
    return mappings
