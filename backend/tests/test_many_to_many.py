"""Many-to-many relationships (L8, ADR-052). A row counts once for each different value it is
related to, and once in all. Every answer here is compared with plain SQL over the same rows,
which joins everything, keeps each row once for each group, and then adds up: random tables,
relationships, groups, filters, measures and row-level security."""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from opsis.query.duckdb_engine import DuckDBEngine
from opsis.query.engine import TableRef
from opsis.semantic import model as semantic
from opsis.semantic.calendar import CalendarConfig
from opsis.semantic.compiler import OVERLAP, UserContext, compile_query
from opsis.semantic.relationships import Relationship
from opsis.semantic.security import Source
from opsis.semantic.workspace import Workspace

ADMIN = UserContext("admin")
ENGINE = DuckDBEngine(memory_limit_mb=256, threads=2)
TODAY = date(2026, 6, 1)
CALENDAR = CalendarConfig()

COLUMNS: dict[str, dict[str, str]] = {
    "gifts": {"person_id": "integer", "amount": "integer", "channel": "string", "tag": "string"},
    "people": {"id": "integer", "state": "string"},
    "memberships": {"person_id": "integer", "program_id": "integer", "year": "integer"},
    "programs": {"id": "integer", "name": "string", "area": "string"},
    "tags": {"tag": "string", "name": "string", "kind": "string", "family_id": "integer"},
    "families": {"id": "integer", "title": "string"},
    "labels": {"kind": "string", "word": "string"},
}
TYPES = {"integer": pa.int64(), "string": pa.string()}
FIELDS = {
    "gifts.channel": ("web", "mail", "phone"),
    "people.state": ("VIC", "NSW", "QLD"),
    "memberships.year": (2023, 2024, 2025),
    "programs.name": ("Choir", "Chess", "Alumni"),
    "programs.area": ("Arts", "Sport"),
    "tags.name": ("urgent", "large", "new"),
    "tags.kind": ("a", "b", "c"),
    "families.title": ("One", "Two"),
    "labels.word": ("red", "blue", "green"),
}
MEASURES: dict[str, dict[str, dict[str, str]]] = {
    "gifts": {
        "rows": {"agg": "count"},
        "total": {"agg": "sum", "column": "amount"},
        "givers": {"agg": "count_distinct", "column": "person_id"},
        "average": {"agg": "avg", "column": "amount"},
        "largest": {"agg": "max", "column": "amount"},
    },
    "people": {"rows": {"agg": "count"}},
    "memberships": {"rows": {"agg": "count"}, "latest": {"agg": "max", "column": "year"}},
    "tags": {"rows": {"agg": "count"}, "kinds": {"agg": "count_distinct", "column": "kind"}},
}


def rel(
    source: str, column: str, target: str, key: str, cardinality: str = "many_to_one", **more: str
) -> Relationship:
    return Relationship(
        f"{source}__{target}",
        source,
        (column,),
        target,
        (key,),
        cardinality,
        join_type=more.get("join", "left"),
        cross_filter=more.get("cross", "single"),
        security_filter=more.get("security", "single"),
    )


@dataclass
class Tables:
    """Small tables as snapshots, and the same rows for plain SQL."""

    root: Path
    rows: dict[str, list[dict[str, Any]]]
    relationships: tuple[Relationship, ...]
    rules: dict[str, str] = field(default_factory=dict)  # table: the column its rule is on
    sources: dict[str, Source] = field(init=False)
    conn: duckdb.DuckDBPyConnection = field(init=False)

    def __post_init__(self) -> None:
        self.conn = duckdb.connect()
        self.sources = {}
        for name, columns in COLUMNS.items():
            schema = pa.schema(
                [("rid", pa.int64()), *((column, TYPES[kind]) for column, kind in columns.items())]
            )
            rows = [{"rid": n, **row} for n, row in enumerate(self.rows.get(name, []))]
            folder = self.root / name
            folder.mkdir(parents=True)
            table = pa.Table.from_pylist(rows, schema=schema)
            pq.write_table(table, folder / "part-00000.parquet")
            self.conn.register(f"{name}_rows", table)
            self.conn.execute(f"CREATE TABLE {name} AS SELECT * FROM {name}_rows")
            definition: dict[str, Any] = {
                "dataset": name,
                "dimensions": {
                    ref.partition(".")[2]: {
                        "column": ref.partition(".")[2],
                        "type": "number"
                        if columns[ref.partition(".")[2]] == "integer"
                        else "string",
                    }
                    for ref in FIELDS
                    if ref.startswith(f"{name}.")
                },
                "measures": MEASURES.get(name, {}),
            }
            if name in self.rules:
                rule = f"{self.rules[name]} IN {{{{ user.attributes.{name} }}}}"
                definition["rls"] = [{"applies_to_roles": ["viewer"], "filter": rule}]
            self.sources[name] = Source(
                semantic.parse_model(name, definition),
                {"rid": "integer", **columns},
                TableRef(name, name, name, str(folder)),
            )

    @property
    def workspace(self) -> Workspace:
        return Workspace(self.sources, self.relationships)

    def ask(self, query: dict[str, Any], user: UserContext = ADMIN) -> list[dict[str, Any]]:
        compiled, _ = compile_query(
            query, self.workspace, user, CALENDAR, TODAY, max_rows=10_000, timeout_s=20
        )
        return ENGINE.execute(compiled).table.to_pylist()


def random_rows(pick: random.Random) -> dict[str, list[dict[str, Any]]]:
    def some(values: Any, empty: float = 0.12) -> Any:
        return None if pick.random() < empty else pick.choice(list(values))

    people, programs, families = pick.randint(3, 9), pick.randint(2, 4), pick.randint(1, 3)
    keys = ["t1", "t2", "t3", "t4"]
    return {
        # Some keys match nothing on the other side.
        "gifts": [
            {
                "person_id": some(range(people + 2)),
                "amount": some(range(1, 50), 0.05),
                "channel": some(FIELDS["gifts.channel"]),
                "tag": some(keys),
            }
            for _ in range(pick.randint(5, 40))
        ],
        "people": [{"id": n, "state": some(FIELDS["people.state"])} for n in range(people)],
        "memberships": [
            {
                "person_id": some(range(people + 1)),
                "program_id": some(range(programs + 1)),
                "year": some(FIELDS["memberships.year"]),
            }
            for _ in range(pick.randint(0, 20))
        ],
        "programs": [
            {
                "id": n,
                "name": some(FIELDS["programs.name"]),
                "area": some(FIELDS["programs.area"]),
            }
            for n in range(programs)
        ],
        "tags": [
            {
                "tag": some(keys[:3]),
                "name": some(FIELDS["tags.name"]),
                "kind": some(FIELDS["tags.kind"]),
                "family_id": some(range(families + 1)),
            }
            for _ in range(pick.randint(0, 12))
        ],
        "families": [{"id": n, "title": some(FIELDS["families.title"])} for n in range(families)],
        "labels": [
            {"kind": some(FIELDS["tags.kind"][:2]), "word": some(FIELDS["labels.word"])}
            for _ in range(pick.randint(0, 5))
        ],
    }


def random_relationships(pick: random.Random) -> tuple[Relationship, ...]:
    def how(*, back: float) -> dict[str, str]:
        cross = "both" if pick.random() < back else "single"
        security = "both" if cross == "both" and pick.random() < 0.3 else "single"
        return {
            "join": pick.choice(["left", "left", "inner"]),
            "cross": cross,
            "security": security,
        }

    return (
        rel("gifts", "person_id", "people", "id", **how(back=0.3)),
        rel("memberships", "person_id", "people", "id", **how(back=0.8)),
        rel("memberships", "program_id", "programs", "id", **how(back=0.2)),
        rel("gifts", "tag", "tags", "tag", "many_to_many", **how(back=0.4)),
        rel("tags", "family_id", "families", "id", **how(back=0.2)),
        rel("tags", "kind", "labels", "kind", "many_to_many", **how(back=0.2)),
    )


# ---- the same in plain SQL -----------------------------------------------------------


class Plain:
    """The answers in plain SQL. The tables above are related without loops, so there is
    one way at most from one to another, which is found here by trying them all."""

    def __init__(self, tables: Tables, attributes: dict[str, Any] | None) -> None:
        self.tables, self.attributes = tables, attributes

    def way(
        self, start: str, end: str, seen: tuple[str, ...] = ()
    ) -> list[tuple[Any, bool]] | None:
        """The steps from one table to another that filters it: each relationship, and
        whether it is taken in its own direction."""
        if start == end:
            return []
        for one in self.tables.relationships:
            for here, there, forward in (
                (one.from_table, one.to_table, True),
                (one.to_table, one.from_table, False),
            ):
                if here != start or there in seen or not (forward or one.cross_filter == "both"):
                    continue
                rest = self.way(there, end, (*seen, start))
                if rest is not None:
                    return [(one, forward), *rest]
        return None

    def visible(self, table: str, path: tuple[str, ...] = ()) -> str | None:
        """What limits this person's rows of a table, or None."""
        found = []
        if self.attributes is not None and table in self.tables.rules:
            allowed = ", ".join(map(repr, self.attributes[table]))
            found.append(f"{self.tables.rules[table]} IN ({allowed})")
        for one in self.tables.relationships:
            ends = [(one.from_table, one.from_columns[0], one.to_table, one.to_columns[0])]
            if one.security_filter == "both":
                ends.append((one.to_table, one.to_columns[0], one.from_table, one.from_columns[0]))
            for mine, key, other, other_key in ends:
                if mine != table or other in path:
                    continue
                inner = self.visible(other, (*path, table))
                if inner is not None:
                    found.append(f"{key} IN (SELECT {other_key} FROM {other} WHERE {inner})")
        return " AND ".join(found) or None

    def read(self, table: str) -> str:
        limit = self.visible(table)
        return f"(SELECT * FROM {table}{' WHERE ' + limit if limit else ''}) AS {table}"

    def joined(self, base: str, wanted: list[str]) -> str:
        """FROM: the base, and every table on the way to those wanted."""
        text = self.read(base)
        sides: dict[str, list[str]] = {}
        about: dict[str, tuple[str, str, bool, bool]] = {}  # side: join, condition, strict
        kinds: dict[str, str] = {}
        for end in wanted:
            side, kind = None, "INNER"
            for one, forward in self.way(base, end) or []:
                here, there = (
                    (one.from_table, one.to_table) if forward else (one.to_table, one.from_table)
                )
                on = f"{one.from_table}.{one.from_columns[0]} = {one.to_table}.{one.to_columns[0]}"
                several = not forward or one.cardinality == "many_to_many"
                left = one.join_type == "left"
                if side is None and not several:  # one row at most
                    kind = "LEFT" if left or kind == "LEFT" else "INNER"
                    if there not in kinds:
                        kinds[there] = kind
                        text += f" {kind} JOIN {self.read(there)} ON {on}"
                    continue
                if side is None:
                    side, strict, kind = there, not forward, "INNER"
                    if side not in sides:
                        sides[side] = [self.read(there)]
                        about[side] = ("LEFT" if forward and left else "INNER", on, strict, True)
                    continue
                # Inside: as the relationship says, and only matches once it went back.
                if about[side][2]:
                    kind = "INNER"
                else:
                    kind = "LEFT" if left or kind == "LEFT" or not forward else "INNER"
                part = f" {kind} JOIN {self.read(there)} ON {on}"
                if part not in sides[side]:
                    sides[side].append(part)
        for side, parts in sides.items():
            inside = f"({''.join(parts)})" if len(parts) > 1 else parts[0]
            text += f" {about[side][0]} JOIN {inside} ON {about[side][1]}"
        return text

    def answer(
        self, base: str, groups: list[str], filters: list[dict[str, Any]], measures: list[str]
    ) -> dict[tuple[Any, ...], tuple[Any, ...]]:
        """Each group with its numbers, and whether something in it is in another group."""
        mine = [f for f in filters if self.way(base, tables_in(f)[0]) is not None]
        wanted = [ref.partition(".")[0] for ref in groups]
        wanted += [table for f in mine for table in tables_in(f)]
        where = " AND ".join(condition(f) for f in mine) or "TRUE"
        named = ", ".join(["", *(f"{ref} AS g{n}" for n, ref in enumerate(groups))])
        once = f"SELECT DISTINCT {base}.*{named} FROM {self.joined(base, wanted)} WHERE {where}"
        keys = ", ".join(f"g{n}" for n in range(len(groups)))
        numbers = ", ".join(aggregate(MEASURES[base][name]) for name in measures)
        found = self.tables.conn.execute(
            f"WITH once AS ({once}), counted AS "
            "(SELECT *, count(*) OVER (PARTITION BY rid) AS times FROM once) "
            f"SELECT {keys + ', ' if keys else ''}{numbers}, coalesce(bool_or(times > 1), false) "
            f"FROM counted{' GROUP BY ' + keys if keys else ''}"
        ).fetchall()
        return {row[: len(groups)]: tuple(map(number, row[len(groups) :])) for row in found}


def aggregate(measure: dict[str, str]) -> str:
    agg, column = measure["agg"], measure.get("column", "*")
    return f"count(DISTINCT {column})" if agg == "count_distinct" else f"{agg}({column})"


def number(value: Any) -> Any:
    return value if value is None or isinstance(value, bool) else round(float(value), 6)


def tables_in(condition: dict[str, Any]) -> list[str]:
    fields = [c["field"] for group in condition["or"] for c in group] if "or" in condition else []
    return [ref.partition(".")[0] for ref in fields or [condition["field"]]]


def condition(spec: dict[str, Any]) -> str:
    if "or" in spec:
        return (
            "("
            + " OR ".join(
                "(" + " AND ".join(condition(c) for c in group) + ")" for group in spec["or"]
            )
            + ")"
        )
    op, listed = spec["op"], ", ".join(map(repr, spec.get("values", [])))
    return {
        "eq": f"{spec['field']} = {listed}",
        "neq": f"{spec['field']} <> {listed}",
        "in": f"{spec['field']} IN ({listed})",
        "not_in": f"{spec['field']} NOT IN ({listed})",
        "is_null": f"{spec['field']} IS NULL",
        "is_not_null": f"{spec['field']} IS NOT NULL",
    }[op]


# ---- random questions ----------------------------------------------------------------


def random_filter(pick: random.Random) -> dict[str, Any]:
    ref = pick.choice(list(FIELDS))
    op = pick.choice(["eq", "eq", "in", "neq", "not_in", "is_null", "is_not_null"])
    spec: dict[str, Any] = {"field": ref, "op": op}
    if op in ("eq", "neq"):
        spec["values"] = [pick.choice(FIELDS[ref])]
    elif op in ("in", "not_in"):
        spec["values"] = pick.sample(FIELDS[ref], 2)
    if pick.random() < 0.15:
        table = ref.partition(".")[0]
        other = pick.choice([r for r in FIELDS if r.startswith(f"{table}.")])
        second = {"field": other, "op": pick.choice(["is_null", "eq"])}
        if second["op"] == "eq":
            second["values"] = [pick.choice(FIELDS[other])]
        return {"or": [[spec], [second]]}
    return spec


def check(tables: Tables, pick: random.Random, user: UserContext, seen: dict[str, int]) -> None:
    """One random question, asked both ways."""
    plain = Plain(tables, None if user.role == "admin" else dict(user.attributes or {}))
    bases = pick.sample(list(MEASURES), pick.choice([1, 1, 1, 2]))
    groups = pick.sample(list(FIELDS), pick.choice([0, 1, 1, 2, 2, 3]))
    groups = [
        ref
        for ref in groups
        if all(plain.way(base, ref.partition(".")[0]) is not None for base in bases)
    ]
    filters = [random_filter(pick) for _ in range(pick.choice([0, 1, 1, 2, 3]))]
    filters = [
        f for f in filters if any(plain.way(base, tables_in(f)[0]) is not None for base in bases)
    ]
    chosen = {
        base: [
            "rows",
            *pick.sample(
                [m for m in MEASURES[base] if m != "rows"], k=min(2, len(MEASURES[base]) - 1)
            ),
        ]
        for base in bases
    }
    query = {
        "dimensions": groups,
        "measures": [f"{base}.{name}" for base, names in chosen.items() for name in names],
        "filters": filters,
        "limit": 10_000,
    }
    query = {key: value for key, value in query.items() if value}
    rows = tables.ask(query, user)
    answers = [plain.answer(base, groups, filters, chosen[base]) for base in bases]
    expected: dict[tuple[Any, ...], dict[str, Any]] = {}
    for base, answer in zip(bases, answers, strict=True):
        for key, values in answer.items():
            entry = expected.setdefault(key, {})
            entry |= {f"{base}.{n}": v for n, v in zip(chosen[base], values, strict=False)}
            entry["overlap"] = entry.get("overlap", False) or values[-1]
    got = {}
    for row in rows:
        key = tuple(row[ref] for ref in groups)
        assert key not in got, (query, tables.relationships)
        got[key] = {ref: number(row[ref]) for ref in query["measures"] if row[ref] is not None}
        got[key]["overlap"] = bool(row.get(OVERLAP, False))
    told = {
        key: {ref: value for ref, value in entry.items() if value is not None}
        for key, entry in expected.items()
    }
    assert got == told, (query, tables.relationships, user)
    seen["asked"] += 1
    seen["overlap"] += any(entry["overlap"] for entry in told.values())
    seen["grouped"] += bool(groups)
    seen["rows"] += len(told)


@pytest.fixture
def made(tmp_path: Path) -> Iterator[Any]:
    count = iter(range(10_000))

    def make(rows: Any, relationships: Any, rules: Any = None) -> Tables:
        return Tables(tmp_path / f"w{next(count)}", rows, relationships, rules or {})

    yield make


@pytest.mark.parametrize("seed", range(4))
def test_random_questions_have_the_answers_of_plain_sql(made: Any, seed: int) -> None:
    pick = random.Random(seed)
    seen = {"asked": 0, "overlap": 0, "grouped": 0, "rows": 0}
    for _ in range(15):
        tables = made(random_rows(pick), random_relationships(pick))
        for _ in range(12):
            check(tables, pick, ADMIN, seen)
    print(seen)
    assert seen["overlap"] > 20 and seen["grouped"] > 80, seen


def limited(pick: random.Random) -> tuple[dict[str, str], UserContext]:
    """Rules on one or two tables, and somebody whom they limit."""
    chosen = {
        ref.partition(".")[0]: ref for ref in pick.sample(list(FIELDS), pick.choice([1, 1, 2]))
    }
    attributes = {
        table: pick.sample(FIELDS[ref], len(FIELDS[ref]) - 1) for table, ref in chosen.items()
    }
    rules = {table: ref.partition(".")[2] for table, ref in chosen.items()}
    return rules, UserContext("viewer", attributes=attributes)


@pytest.mark.parametrize("seed", range(4))
def test_row_level_security_travels_along_them_in_random_questions(made: Any, seed: int) -> None:
    pick = random.Random(1000 + seed)
    seen = {"asked": 0, "overlap": 0, "grouped": 0, "rows": 0}
    for _ in range(20):
        rules, somebody = limited(pick)
        tables = made(random_rows(pick), random_relationships(pick), rules)
        for _ in range(9):
            check(tables, pick, somebody, seen)
    print(seen)
    assert seen["overlap"] > 8 and seen["rows"] > 150, seen


@pytest.mark.parametrize("seed", range(3))
def test_what_a_value_shows_is_what_a_filter_on_it_shows(made: Any, seed: int) -> None:
    """A click on a bar filters the rest of the dashboard: it then shows the bar's number."""
    pick = random.Random(2000 + seed)
    compared = 0
    for _ in range(6):
        tables = made(random_rows(pick), random_relationships(pick))
        plain = Plain(tables, None)
        for base in MEASURES:
            for ref in FIELDS:
                if plain.way(base, ref.partition(".")[0]) is None:
                    continue
                measure = f"{base}.rows"
                bars = tables.ask({"dimensions": [ref], "measures": [measure]})
                for bar in bars:
                    value = bar[ref]
                    only = (
                        {"field": ref, "op": "is_null"}
                        if value is None
                        else {"field": ref, "op": "eq", "values": [value]}
                    )
                    [whole] = tables.ask({"measures": [measure], "filters": [only]})
                    assert whole[measure] == bar[measure], (base, ref, value, tables.relationships)
                    compared += 1
    assert compared > 150
