"""A measure's formula as a tree that the engine in an exported file can work out.

The file has no SQL and never runs text as code. So a formula (`{raised} / {gifts}`) is
written as nested lists: `["/", ["of", "gifts.raised"], ["of", "gifts.gifts"]]`. A leaf
`["of", "table.measure"]` is an aggregate, which the engine adds up from the cube. The
engine's side is frontend/src/offline/engine/formula.ts, whose tests check that it knows
every node there is here (`NODES`), and that it gets what DuckDB gets.

Whole numbers and decimals are exact in DuckDB: 0.1 + 0.2 is 0.3, and 1.005 rounds to
1.01. In the file every number is a binary one, where neither is so. So a node that works
on exact numbers says so (`"+ exact"`), and the engine then takes away what binary numbers
added.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlglot import exp

from opsis.semantic import expressions
from opsis.semantic.expressions import ExpressionError
from opsis.semantic.model import Measure
from opsis.semantic.security import Source

Tree = Any  # a list, a number, true, false or null

ARITHMETIC: dict[type[exp.Expr], str] = {
    exp.Add: "+", exp.Sub: "-", exp.Mul: "*", exp.Div: "/", exp.Mod: "%",
}  # fmt: skip
COMPARISONS: dict[type[exp.Expr], str] = {
    exp.EQ: "=", exp.NEQ: "<>", exp.GT: ">", exp.GTE: ">=", exp.LT: "<", exp.LTE: "<=",
}  # fmt: skip
LOGIC: dict[type[exp.Expr], str] = {exp.And: "and", exp.Or: "or"}
# Functions, by the name sqlglot reports for them: those of numbers, and those that give
# one of their values back.
NUMERIC = {
    "ABS": "abs", "ROUND": "round", "FLOOR": "floor", "CEIL": "ceil", "SIGN": "sign",
    "SQRT": "sqrt", "POWER": "power", "LN": "ln", "LOG": "log",
}  # fmt: skip
CHOOSING = {"GREATEST": "greatest", "LEAST": "least", "COALESCE": "coalesce", "NULLIF": "nullif"}
# These have a node of their own for exact numbers.
WITH_EXACT = ("+", "-", "*", "%", "round")
# Every node there can be, for the test that compares them with the engine's.
NODES = {
    "of", "text", "neg", "not", "null?", "in", "case",
    *ARITHMETIC.values(), *COMPARISONS.values(), *LOGIC.values(),
    *NUMERIC.values(), *CHOOSING.values(), *(f"{name} exact" for name in WITH_EXACT),
}  # fmt: skip

# What a value is, as far as it changes what DuckDB makes of it.
EXACT = "exact"  # whole numbers and decimals
BINARY = "binary"  # floating point
TEXT, TRUTH = "text", "truth"
BLANK = "blank"  # NULL, which is of any kind
OTHER = "other"  # a date: it can be shown, but not worked with
KINDS = {"integer": EXACT, "decimal": EXACT, "float": BINARY, "string": TEXT, "boolean": TRUTH}


class NotOffline(Exception):
    """The formula uses something that an exported file cannot work out. The message goes
    on from the name of the measure."""


@dataclass(frozen=True)
class _Value:
    tree: Tree
    kind: str


def tree_of(ref: str, sources: Mapping[str, Source], *, number: bool = False) -> Tree:
    """The tree of the measure `table.measure`. With `number`, one that is a number: it is
    compared with one."""
    found = _measure(ref, sources, ())
    if number:
        _numbers([found])
    return found.tree


def _measure(ref: str, sources: Mapping[str, Source], stack: tuple[str, ...]) -> _Value:
    table, _, name = ref.partition(".")
    measure = sources[table].model.measures[name]
    if measure.expr is None:
        return _Value(["of", ref], _kind_of(sources[table], measure))
    if ref in stack:
        raise NotOffline("refers to itself")
    used: list[str] = []

    def resolve(reference: str) -> exp.Expr:
        used.append(reference if "." in reference else f"{table}.{reference}")
        return exp.column(str(len(used) - 1), table="measure", quoted=True)

    try:
        parsed = expressions.measure_expression(measure.expr, resolve)
    except ExpressionError as exc:
        raise NotOffline(str(exc)) from None

    def leaf(column: exp.Column) -> _Value:
        found = _measure(used[int(column.name)], sources, (*stack, ref))
        if found.kind == OTHER:
            raise NotOffline(f"works with a date ({used[int(column.name)]})")
        return found

    return _node(parsed, leaf)


def _kind_of(source: Source, measure: Measure) -> str:
    """The kind of an aggregate."""
    if measure.agg in ("count", "count_distinct"):
        return EXACT
    if measure.agg == "avg":
        return BINARY
    return KINDS.get(str(source.columns.get(str(measure.column))), OTHER)


def _common(values: Sequence[_Value]) -> str:
    """The kind of what is one of these."""
    kinds = {value.kind for value in values} - {BLANK}
    if kinds <= {EXACT, BINARY}:
        return BINARY if BINARY in kinds else EXACT if kinds else BLANK
    if len(kinds) > 1:
        raise NotOffline("uses text and numbers as one")
    return kinds.pop()


def _numbers(values: Sequence[_Value]) -> str:
    kind = _common(values)
    if kind not in (EXACT, BINARY, BLANK):
        raise NotOffline("uses text or a condition as a number")
    return kind


def _truths(values: Sequence[_Value]) -> list[Tree]:
    if _common(values) not in (TRUTH, BLANK):
        raise NotOffline("uses a number or text as a condition")
    return [value.tree for value in values]


def _node(node: exp.Expr, leaf: Callable[[exp.Column], _Value]) -> _Value:
    def inside(*names: str) -> list[_Value]:
        return [_node(node.args[name], leaf) for name in names]

    if isinstance(node, exp.Paren):
        return inside("this")[0]
    if isinstance(node, exp.Column):
        return leaf(node)
    if isinstance(node, exp.Null):
        return _Value(None, BLANK)
    if isinstance(node, exp.Boolean):
        return _Value(bool(node.this), TRUTH)
    if isinstance(node, exp.Literal):
        return _literal(node)
    if type(node) in ARITHMETIC:
        return _work(ARITHMETIC[type(node)], inside("this", "expression"))
    if type(node) in COMPARISONS:
        return _compare(COMPARISONS[type(node)], *inside("this", "expression"))
    if type(node) in LOGIC:
        return _Value([LOGIC[type(node)], *_truths(inside("this", "expression"))], TRUTH)
    if isinstance(node, exp.Neg):
        return _work("neg", inside("this"))
    if isinstance(node, exp.Not):
        return _Value(["not", *_truths(inside("this"))], TRUTH)
    if isinstance(node, exp.Is) and isinstance(node.expression, exp.Null):
        return _Value(["null?", inside("this")[0].tree], TRUTH)
    if isinstance(node, exp.In) and node.expressions:
        values = [*inside("this"), *[_node(one, leaf) for one in node.expressions]]
        _common(values)
        return _Value(["in", *[value.tree for value in values]], TRUTH)
    if isinstance(node, exp.Between):
        value, low, high = inside("this", "low", "high")
        return _Value(
            ["and", _compare(">=", value, low).tree, _compare("<=", value, high).tree], TRUTH
        )
    if isinstance(node, exp.Case | exp.If):
        return _case(node, leaf)
    if isinstance(node, exp.Cast) and node.to.this == exp.DataType.Type.DOUBLE:
        value = inside("this")[0]
        _numbers([value])
        return _Value(value.tree, BINARY)
    if isinstance(node, exp.Func) and not isinstance(node, exp.Anonymous | exp.Cast):
        return _function(node, leaf)
    raise NotOffline(f"uses {node.sql(dialect='duckdb')[:60]}")


def _literal(node: exp.Literal) -> _Value:
    if node.is_string:
        return _Value(["text", str(node.this)], TEXT)
    number = float(node.this)
    whole = number.is_integer() and abs(number) < 2**53
    kind = BINARY if "e" in str(node.this).lower() else EXACT  # as DuckDB reads 1e3
    return _Value(int(number) if whole else number, kind)


def _work(name: str, values: Sequence[_Value]) -> _Value:
    """Something worked out from numbers."""
    kind = _numbers(values)
    exact = kind == EXACT and name in WITH_EXACT
    if name in ("/", "sqrt", "power", "ln", "log"):
        kind = BINARY
    return _Value([f"{name} exact" if exact else name, *[value.tree for value in values]], kind)


def _compare(name: str, one: _Value, other: _Value) -> _Value:
    _common([one, other])
    return _Value([name, one.tree, other.tree], TRUTH)


def _case(node: exp.Case | exp.If, leaf: Callable[[exp.Column], _Value]) -> _Value:
    """`["case", default, test, value, test, value, ...]`."""

    def part(found: exp.Expr | None) -> _Value:
        return _Value(None, BLANK) if found is None else _node(found, leaf)

    if isinstance(node, exp.If):
        default = part(node.args.get("false"))
        pairs = [(part(node.this), part(node.args["true"]))]
    else:
        default = part(node.args.get("default"))
        pairs = []
        for entry in node.args["ifs"]:
            test = part(entry.this)
            if node.this is not None:  # CASE x WHEN 1 THEN ...
                test = _compare("=", part(node.this), test)
            pairs.append((test, part(entry.args["true"])))
    tests = _truths([test for test, _ in pairs])
    kind = _common([default, *[value for _, value in pairs]])
    flat = [
        tree for test, (_, value) in zip(tests, pairs, strict=True) for tree in (test, value.tree)
    ]
    return _Value(["case", default.tree, *flat], kind)


def _function(node: exp.Func, leaf: Callable[[exp.Column], _Value]) -> _Value:
    name = str(node.sql_name()).upper()
    if name not in NUMERIC and name not in CHOOSING:
        raise NotOffline(f"uses {name}")
    found = [node.this]
    found += [
        node.args[key] for key in ("decimals", "expression") if node.args.get(key) is not None
    ]
    values = [_node(one, leaf) for one in [*found, *node.expressions]]
    if name in NUMERIC:
        return _work(NUMERIC[name], values)
    kind = _common(values)
    return _Value([CHOOSING[name], *[value.tree for value in values]], kind)
