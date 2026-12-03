"""How a person's rows of each table are read: row-level security (ADR-032).

Every read of a table on someone's behalf (queries, previews, profiles, filter
options, samples for the agent, SQL Lab and step previews) goes through
`Security.scan`, so nothing can show a row a rule hides:

- **R1, a table's own rules:** the rules that apply to the person's role are ANDed; a
  missing attribute denies; a broken rule blocks the table; admins are exempt unless
  listed (the badge); share links are never exempt.
- **R2, through relationships:** for each active relationship from T (many) to S
  (one) where S's rows are restricted for this person, T keeps the rows whose key
  matches one of S's visible rows, so a row with an empty or unmatched key is hidden.
  With `securityFilter: both`, S likewise keeps only rows related to T's visible
  rows. It is transitive, and it never comes back along the way it went. A table read
  only to filter another is not a use of it: no access check, and none of its rows
  are returned. A loop of active relationships that a rule could travel round is
  refused (`relationships.refused_loops`).
- **R3, transforms inherit:** a transform's table carries every condition that limits
  its inputs for this person (R1, R2 and R3 of the inputs, worked out now from their
  current rules), rewritten onto the transform's own columns where its build's
  analysis allows (`opsis.transforms.lineage`). Each place the query reads an input
  must carry the condition; all of them then apply.
- **R4, otherwise it denies:** a condition that cannot be carried shows this person no
  rows, unless the transform's table has a rule that `replaces` that input and whose
  `rulesHash` is still the input's: then that rule applies instead, for the roles it
  lists. The transform's own other rules add to the inherited ones (R1).

Each condition is built against the alias `ROW` and bound to the table when read, so
the same condition can be carried onto another table's columns.
"""

from __future__ import annotations

import functools
import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

from opsis.errors import ApiError
from opsis.query.engine import TableRef
from opsis.semantic import expressions
from opsis.semantic.expressions import ExpressionError
from opsis.semantic.model import DEFAULT_RLS_ROLES, Model, RlsRule
from opsis.semantic.relationships import (
    LoopError,
    Relationship,
    active_edges,
    reachable,
    refused_loops,
)

DIALECT = "duckdb"
# The alias conditions are written against, until a table reads them.
ROW = "__opsis_row"


@dataclass(frozen=True)
class Inheritance:
    """A transform's table as its current snapshot was built: the inputs it read, and
    the analysis of how each input's rules carry onto it (`lineage.analyse`)."""

    inputs: tuple[str, ...]
    analysis: Mapping[str, Any]


@dataclass(frozen=True)
class Source:
    """One table as the compiler sees it: its model, columns and current snapshot."""

    model: Model
    columns: Mapping[str, str]  # column name -> logical type
    table: TableRef
    # Timestamp columns that hold instants, and the zone they are stored in (UTC).
    timezones: Mapping[str, str] = field(default_factory=dict)
    # A restricted dataset (an access list): a path may not go through it.
    restricted: bool = False
    # Set for a transform's table (R3).
    transform: Inheritance | None = None


@dataclass(frozen=True)
class UserContext:
    role: str
    email: str = ""
    attributes: Mapping[str, Any] | None = None
    # False for share links and any anonymous access: every RLS rule then
    # applies whatever its role list says, even if the link's owner is an admin.
    may_be_exempt: bool = True

    def values(self) -> dict[str, Any]:
        values: dict[str, Any] = {"role": self.role, "email": self.email}
        for name, value in (self.attributes or {}).items():
            values[f"attributes.{name}"] = value
        return values

    def subject_to(self, roles: Sequence[str]) -> bool:
        """Whether a rule for these roles applies to this person (R1)."""
        return self.role in roles or not self.may_be_exempt


# How a table's rows are read for a person: `SELECT * FROM <snapshot> WHERE <security>`,
# and whether a rule was passed over (the badge).
Scan = Callable[[Source, UserContext], tuple[exp.Select, bool]]


@dataclass(frozen=True)
class Condition:
    """One thing that limits a person's rows of a table: SQL over the columns of `ROW`,
    and the table's columns it reads."""

    expr: exp.Expr
    columns: frozenset[str]


DENY = Condition(exp.false(), frozenset())


@functools.lru_cache(maxsize=4096)
def _listed(path: str) -> tuple[str, ...]:
    return tuple(str(p) for p in sorted(Path(path).glob("part-*.parquet")))


def snapshot_files(path: str) -> tuple[str, ...]:
    """A snapshot's data files, in order. A snapshot never changes once it is complete,
    so the list is kept (an empty folder is looked at again)."""
    files = _listed(path)
    if not files:
        _listed.cache_clear()
    return files


def snapshot_scan(source: Source) -> exp.Select:
    """`SELECT * FROM <snapshot>`: every row, with no row-level security. The files are
    listed one by one, as the locked connection reads only the files it is given."""
    scan = sqlglot.parse_one("SELECT * FROM read_parquet('x')", read=DIALECT)
    literal, table = scan.find(exp.Literal), scan.find(exp.Table)
    assert isinstance(scan, exp.Select) and literal is not None and table is not None
    # The paths are ours (a snapshot's files), and still go in as literals.
    files = [exp.Literal.string(f) for f in snapshot_files(source.table.path)]
    literal.replace(exp.Array(expressions=files))
    table.set("alias", exp.TableAlias(this=exp.to_identifier(source.model.dataset, quoted=True)))
    return scan


def bind(expr: exp.Expr, alias: str, names: Mapping[str, str] | None = None) -> exp.Expr:
    """`expr` with the columns of `ROW` read from `alias`, renamed by `names`."""

    def rebound(node: exp.Expr) -> exp.Expr:
        if isinstance(node, exp.Column) and node.table == ROW:
            name = (names or {}).get(node.name, node.name)
            return exp.column(name, table=alias, quoted=True)
        return node

    return expr.transform(rebound)


def _columns_of(expr: exp.Expr) -> frozenset[str]:
    return frozenset(c.name for c in expr.find_all(exp.Column) if c.table == ROW)


def rule_condition(source: Source, index: int, rule: RlsRule, user: UserContext) -> Condition:
    """One rule of the table, with the person's values, as a condition."""
    alias = source.model.dataset
    try:
        expr = expressions.rls_expression(rule.filter, ROW, list(source.columns), user.values())
    except ExpressionError as exc:
        # A broken rule must never fail open.
        raise ApiError(
            409,
            "invalid_model",
            f"A row-level security rule of {alias!r} is invalid, so its data cannot be "
            f"queried until the model is fixed (rule {index + 1}: {exc})",
        ) from exc
    return Condition(expr, _columns_of(expr))


def own_conditions(source: Source, user: UserContext) -> tuple[list[Condition], bool]:
    """The table's own rules that apply to this person (R1), and whether a rule exists
    that does not apply to their role. Rules that replace an input's (R4) are not
    among them: they apply only in that input's place."""
    conditions = []
    bypassed = False
    for index, rule in enumerate(source.model.rls):
        if rule.replaces is not None:
            continue
        if not user.subject_to(rule.roles):
            bypassed = True
            continue
        conditions.append(rule_condition(source, index, rule, user))
    return conditions, bypassed


def scan_with(source: Source, conditions: Sequence[Condition]) -> exp.Select:
    """`SELECT * FROM <snapshot> WHERE <conditions>`."""
    scan = snapshot_scan(source)
    if conditions:
        alias = source.model.dataset
        scan = scan.where(exp.and_(*[exp.Paren(this=bind(c.expr, alias)) for c in conditions]))
    return scan


def own_rules_scan(source: Source, user: UserContext) -> tuple[exp.Select, bool]:
    """`SELECT * FROM <snapshot> WHERE <the table's own rules>` (R1 alone). The
    second value is True when a rule exists but does not apply to this person's role.
    Use `Security.scan`, which adds R2 and R3: this is its first step."""
    conditions, bypassed = own_conditions(source, user)
    return scan_with(source, conditions), bypassed


def key_value(
    source: Source,
    column: str,
    alias: str,
    other: Source,
    other_column: str,
    timezone: str | None,
) -> exp.Expr:
    """One column of a relationship's key, as queries and row-level security both
    compare it: a timestamp related to a date (a date table) is compared on its day,
    in the workspace timezone when the timestamp holds an instant."""
    value: exp.Expr = exp.column(column, table=alias, quoted=True)
    if source.columns.get(column) == "timestamp" and other.columns.get(other_column) == "date":
        if timezone is not None and column in source.timezones:
            value = exp.Anonymous(
                this="timezone", expressions=[exp.Literal.string(timezone), value]
            )
        value = exp.Cast(this=value, to=exp.DataType.build("DATE"))
    return value


@dataclass(frozen=True)
class _Edge:
    """`table` keeps only rows related to visible rows of `by`."""

    rel: Relationship
    table: str
    columns: tuple[str, ...]
    by: str
    by_columns: tuple[str, ...]


def _rule_text(rule: RlsRule) -> list[Any]:
    return [rule.filter, sorted(rule.roles), rule.replaces, rule.rules_hash]


class Security:
    """R1 to R4 for one workspace: `sources` holds every table with data,
    `relationships` the workspace's relationships, and `timezone` the workspace
    timezone (a timestamp related to a date table is compared on its day there)."""

    def __init__(
        self,
        sources: Mapping[str, Source],
        relationships: Sequence[Relationship],
        timezone: str | None = None,
    ):
        self.sources = sources
        self.timezone = timezone
        self.relationships = tuple(relationships)
        self.edges: dict[str, list[_Edge]] = {}
        for rel in self.relationships:
            if not rel.active or rel.from_table == rel.to_table:
                continue
            self.edges.setdefault(rel.from_table, []).append(
                _Edge(rel, rel.from_table, rel.from_columns, rel.to_table, rel.to_columns)
            )
            if rel.security_filter == "both":
                self.edges.setdefault(rel.to_table, []).append(
                    _Edge(rel, rel.to_table, rel.to_columns, rel.from_table, rel.from_columns)
                )
        models = {name: source.model for name, source in sources.items()}
        self.loops = refused_loops(self.relationships, models)
        graph = active_edges(self.relationships)
        self.blocked: dict[str, tuple[str, ...]] = {}
        for loop in self.loops:
            for table in sorted(sources):
                if table in loop or set(loop) & reachable(table, graph):
                    self.blocked.setdefault(table, loop)
        self._hashes: dict[str, str] = {}

    # ---- conditions --------------------------------------------------------------------

    def conditions(
        self, source: Source, user: UserContext, path: tuple[str, ...] = ()
    ) -> tuple[list[Condition], bool]:
        """Everything that limits this person's rows of the table (R1 to R4), and whether
        a rule was passed over for them (the badge)."""
        name = source.model.dataset
        conditions, bypassed = own_conditions(source, user)
        for edge in self.edges.get(name, []):
            target = self.sources.get(edge.by)
            if target is None or edge.by in path or edge.by == name:
                # No data to filter by, or the way back along the path.
                continue
            inner, inner_bypassed = self.conditions(target, user, (*path, name))
            bypassed = bypassed or inner_bypassed
            if not inner:
                continue
            for column in edge.columns:
                if column not in source.columns:
                    raise _missing_column(edge.rel, column, name)
            for column in edge.by_columns:
                if column not in target.columns:
                    raise _missing_column(edge.rel, column, edge.by)
            alias = f"_opsis_r2_{len(path)}"
            match = exp.and_(
                *[
                    exp.EQ(
                        this=key_value(target, remote, alias, source, local, self.timezone),
                        expression=key_value(source, local, ROW, target, remote, self.timezone),
                    )
                    for local, remote in zip(edge.columns, edge.by_columns, strict=True)
                ]
            )
            found = (
                exp.select(exp.Literal.number(1))
                .from_(scan_with(target, inner).subquery(exp.to_identifier(alias, quoted=True)))
                .where(match)
            )
            conditions.append(Condition(exp.Exists(this=found), frozenset(edge.columns)))
        if source.transform is not None:
            inherited, inner_bypassed = self._inherited(source, user, path)
            conditions += inherited
            bypassed = bypassed or inner_bypassed
        return conditions, bypassed

    def _inherited(
        self, source: Source, user: UserContext, path: tuple[str, ...]
    ) -> tuple[list[Condition], bool]:
        """R3 and R4: the inputs' conditions on a transform's table."""
        from opsis.transforms import lineage

        assert source.transform is not None
        name = source.model.dataset
        conditions: list[Condition] = []
        bypassed = False
        for input_name in source.transform.inputs:
            found = self.sources.get(input_name)
            if found is None or input_name in path or input_name == name:
                # An input whose rules cannot be read: nothing comes through, except to
                # people no rule would apply to.
                if user.subject_to(DEFAULT_RLS_ROLES):
                    conditions.append(DENY)
                else:
                    bypassed = True
                continue
            inner, inner_bypassed = self.conditions(found, user, (*path, name))
            bypassed = bypassed or inner_bypassed
            denied = False
            for condition in inner:
                carried = lineage.carry(source.transform.analysis, input_name, condition.columns)
                if isinstance(carried, str):
                    denied = True
                    continue
                for mapping in carried:
                    conditions.append(
                        Condition(bind(condition.expr, ROW, mapping), frozenset(mapping.values()))
                    )
            if denied:
                conditions += self._replacing(source, input_name, user)
        return conditions, bypassed

    def valid_replacements(self, source: Source, input_name: str) -> list[tuple[int, RlsRule]]:
        """The transform's rules that replace `input_name`'s and still count."""
        current = self.rules_hash(input_name)
        return [
            (index, rule)
            for index, rule in enumerate(source.model.rls)
            if rule.replaces == input_name and rule.rules_hash == current
        ]

    def _replacing(self, source: Source, input_name: str, user: UserContext) -> list[Condition]:
        rules = [(i, r) for i, r in self.valid_replacements(source, input_name)]
        applying = [(i, r) for i, r in rules if user.subject_to(r.roles)]
        if not applying:
            return [DENY]
        return [rule_condition(source, index, rule, user) for index, rule in applying]

    # ---- the rules an input's replacements are confirmed against -----------------------

    def _closure(self, name: str, path: tuple[str, ...]) -> dict[str, Any]:
        source = self.sources.get(name)
        if source is None:
            return {"table": name, "missing": True}
        found: dict[str, Any] = {
            "table": name,
            "rules": [_rule_text(rule) for rule in source.model.rls],
        }
        edges = []
        for edge in self.edges.get(name, []):
            if edge.by in path or edge.by == name or edge.by not in self.sources:
                continue
            edges.append(
                {
                    "columns": list(edge.columns),
                    "by": edge.by,
                    "byColumns": list(edge.by_columns),
                    "rules": self._closure(edge.by, (*path, name)),
                }
            )
        found["edges"] = edges
        if source.transform is not None:
            found["analysis"] = source.transform.analysis
            found["inputs"] = [
                self._closure(i, (*path, name))
                for i in source.transform.inputs
                if i not in path and i != name
            ]
        return found

    def rules_hash(self, name: str) -> str:
        """A hash of every rule that decides who sees which rows of `name`: its own,
        those reaching it through relationships, and for a transform its inputs' and
        how they carry. A replacement counts only while this is what it was confirmed
        against."""
        if name not in self._hashes:
            text = json.dumps(self._closure(name, ()), sort_keys=True, default=str)
            self._hashes[name] = "sha256:" + hashlib.sha256(text.encode()).hexdigest()
        return self._hashes[name]

    # ---- reading -----------------------------------------------------------------------

    def scan(self, source: Source, user: UserContext) -> tuple[exp.Select, bool]:
        """`SELECT * FROM <snapshot> WHERE <R1 to R4>`, and whether a rule was passed
        over for this person (the badge)."""
        loop = self.blocked.get(source.model.dataset)
        if loop is not None:
            raise LoopError(loop)
        conditions, bypassed = self.conditions(source, user)
        return scan_with(source, conditions), bypassed

    def restricts(self, source: Source, user: UserContext) -> bool:
        """True when this person sees fewer than all of the table's rows (or might):
        a rule of its own applies to them, R2 filters it, or it inherits (R3, R4)."""
        if source.model.dataset in self.blocked:
            return True
        return bool(self.conditions(source, user)[0])

    # ---- explaining a transform's table (the Model view) -------------------------------

    def _rule_list(self, name: str, path: tuple[str, ...]) -> list[dict[str, Any]]:
        """The rules that limit a table, without anyone's values: each with the columns
        it reads and the roles it applies to."""
        source = self.sources.get(name)
        if source is None:
            return []
        found = []
        columns = list(source.columns)
        for index, rule in enumerate(source.model.rls):
            if rule.replaces is not None:
                continue
            try:
                used = _columns_of(expressions.rls_expression(rule.filter, ROW, columns, None))
            except ExpressionError:
                used = frozenset(columns)
            found.append(
                {
                    "rule": f"rule {index + 1} of {name}: {rule.filter}",
                    "roles": sorted(rule.roles),
                    "columns": used,
                    "via": name,
                }
            )
        for edge in self.edges.get(name, []):
            if edge.by in path or edge.by == name:
                continue
            inner = self._rule_list(edge.by, (*path, name))
            if inner:
                roles = sorted({role for item in inner for role in item["roles"]})
                found.append(
                    {
                        "rule": f"the rules of {edge.by}, through {edge.rel.describe()}",
                        "roles": roles,
                        "columns": frozenset(edge.columns),
                        "via": edge.by,
                    }
                )
        if source.transform is not None:
            for item in self.inheritance(name, path):
                if item["carriedTo"] is not None:
                    used = frozenset(v for mapping in item["carriedTo"] for v in mapping.values())
                elif item["replacedBy"]:
                    used = frozenset(source.columns)  # a replacement: any of its columns
                else:
                    used = frozenset()  # it denies, which carries everywhere
                found.append(
                    {
                        "rule": item["rule"],
                        "roles": item["roles"],
                        "columns": used,
                        "via": item["via"],
                    }
                )
        return found

    def inheritance(self, name: str, path: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        """For a transform's table: each rule of its inputs, whether it is carried (onto
        which columns: one mapping of the rule's columns to the table's for each time
        the input is read, as a self-join reads it twice) or why not, and whether a
        replacement counts. `via` is the table whose own rule it is."""
        from opsis.transforms import lineage

        source = self.sources.get(name)
        if source is None or source.transform is None:
            return []
        result = []
        for input_name in source.transform.inputs:
            replacements = self.valid_replacements(source, input_name)
            stale = [
                index
                for index, rule in enumerate(source.model.rls)
                if rule.replaces == input_name and (index, rule) not in replacements
            ]
            for item in self._rule_list(input_name, (*path, name)):
                carried = lineage.carry(source.transform.analysis, input_name, item["columns"])
                entry: dict[str, Any] = {
                    "input": input_name,
                    "rule": item["rule"],
                    "roles": item["roles"],
                    "via": item["via"],
                    "carriedTo": None,
                    "reason": None,
                    "replacedBy": [i for i, _ in replacements],
                    "staleReplacements": stale,
                }
                if isinstance(carried, str):
                    entry["reason"] = carried
                else:
                    entry["carriedTo"] = [dict(mapping) for mapping in carried]
                result.append(entry)
        return result


def _missing_column(rel: Relationship, column: str, table: str) -> ApiError:
    return ApiError(
        409,
        "relationship_column",
        f"The relationship {rel.describe()} uses {column!r}, which {table!r} does not have.",
    )
