"""Cubes (ADR-044): the data in an exported file answers as the dashboard does.

A cube is asked what a query is asked: a small engine here, written only from what
`semantic/cube.py` says a cube holds, filters its rows and adds them up. The answers must
be those of the compiler (`compile_query`), which has tests of its own against SQL written
by hand. Models, data and choices are made at random: relationships that filter both ways,
inner joins, blanks, and keys that lead nowhere.
"""

from __future__ import annotations

import os
import random
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest

from opsis.dashboards.tables import Tables
from opsis.errors import ApiError
from opsis.query.duckdb_engine import DuckDBEngine
from opsis.query.engine import TableRef
from opsis.semantic import cube as cubes
from opsis.semantic import model as semantic
from opsis.semantic.calendar import CalendarConfig, Grain, period_start
from opsis.semantic.compiler import Source, UserContext, Workspace, compile_query
from opsis.semantic.cube import ABSENT, OTHER, Need, Reader
from opsis.semantic.relationships import LoopError, parse_relationship

AU = CalendarConfig(fiscal_year_start_month=7)
TODAY = date(2026, 11, 14)
ENGINE = DuckDBEngine(memory_limit_mb=512, threads=2)
# More models, or others, for a longer look: OPSIS_CUBE_MODELS=400 OPSIS_CUBE_SEED=1.
MODELS, SEED = (
    int(os.environ.get("OPSIS_CUBE_MODELS", 40)),
    int(os.environ.get("OPSIS_CUBE_SEED", 7)),
)
WORDS = ["ash", "birch", "cedar", None]
DAYS = [date(2026, 6, 25) + timedelta(days=n) for n in range(0, 60, 4)]


# ---- a small engine, to ask a cube ---------------------------------------------------

Filter = Mapping[str, Any]


def passes(spec: Filter, value: Any, mark: int) -> bool:
    """One condition on one value, as SQL has it: a blank passes only `is_null`."""
    op, values = spec["op"], spec.get("values") or []
    if mark == ABSENT:
        return False
    if mark == OTHER:
        return op in ("not_in", "is_not_null")
    if op in ("is_null", "is_not_null"):
        return bool((value is None) == (op == "is_null"))
    if value is None:
        return False
    if op == "in_range":
        return str(spec["range"]["from"]) <= value.isoformat() <= str(spec["range"]["to"])
    if op == "contains":
        return str(values[0]).lower() in str(value).lower()
    if op == "gte":
        return bool(value >= values[0])
    return bool((value in values) == (op == "in"))


class Asked:
    """The rows of a cube, and where its fields are."""

    def __init__(self, cube: cubes.Cube) -> None:
        result = ENGINE.execute(cube.query)
        self.cube, self.rows = cube, result.table.to_pylist()

    def _holds(self, row: Mapping[str, Any], spec: Filter) -> bool:
        if "or" in spec:
            return any(all(self._holds(row, one) for one in group) for group in spec["or"])
        place = self.cube.fields[spec["field"]]
        name = place.member or place.column
        return passes(spec, row[name], row[place.mark] if place.mark else 0)

    def _column(self, spec: Filter) -> str | None:
        """The column of lists a condition is about, or None for a column of values."""
        first = spec["or"][0][0] if "or" in spec else spec
        place = self.cube.fields[first["field"]]
        return place.column if place.member else None

    def kept(self, filters: Sequence[Filter]) -> Iterator[Mapping[str, Any]]:
        by_column: dict[str | None, list[Filter]] = {}
        for spec in filters:
            fields = (
                [f["field"] for g in spec["or"] for f in g] if "or" in spec else [spec["field"]]
            )
            if all(field in self.cube.fields for field in fields):
                by_column.setdefault(self._column(spec), []).append(spec)
        for row in self.rows:
            if all(
                all(self._holds(row, spec) for spec in specs)
                if column is None
                # One of the rows it is related to passes all that is asked of that table.
                else any(all(self._holds(one, spec) for spec in specs) for one in row[column] or [])
                for column, specs in by_column.items()
            ):
                yield row

    def answer(
        self,
        groups: Sequence[tuple[str, str | None]],
        measures: Sequence[str],
        filters: Sequence[Filter],
    ) -> dict[tuple[Any, ...], tuple[Any, ...]]:
        """The measures for each group, as a query has them."""
        found: dict[tuple[Any, ...], list[Mapping[str, Any]]] = {} if groups else {(): []}
        for row in self.kept(filters):
            key = []
            for ref, grain in groups:
                value = row[self.cube.fields[ref].column]
                key.append(period_start(value, _grain(grain), AU) if grain and value else value)
            found.setdefault(tuple(key), []).append(row)
        return {
            key: tuple(self._measure(ref, rows) for ref in measures) for key, rows in found.items()
        }

    def _measure(self, ref: str, rows: Sequence[Mapping[str, Any]]) -> Any:
        parts = self.cube.parts[ref]
        kinds = [part.kind for part in parts]
        columns = [[r[part.column] for r in rows if r[part.column] is not None] for part in parts]
        if kinds == ["sum", "count"]:
            return sum(columns[0]) / sum(columns[1]) if sum(columns[1]) else None
        values = columns[0]
        if kinds == ["list"]:
            return len({one for values_of_row in values for one in values_of_row})
        if kinds == ["count"]:
            return sum(values)
        how: dict[str, Callable[[list[Any]], Any]] = {"sum": sum, "min": min, "max": max}
        return how[kinds[0]](values) if values else None


def _grain(name: str) -> Grain:
    return name  # type: ignore[return-value]


# ---- models and data made at random --------------------------------------------------


def _write(
    folder: Path, name: str, rows: Sequence[Mapping[str, Any]], columns: Mapping[str, str]
) -> Path:
    target = folder / name
    target.mkdir(parents=True)
    types = {"integer": "BIGINT", "string": "VARCHAR", "decimal": "DECIMAL(10,2)", "date": "DATE"}
    conn = duckdb.connect()
    conn.execute(f"CREATE TABLE t ({', '.join(f'{c} {types[k]}' for c, k in columns.items())})")
    if rows:
        marks = ", ".join("?" for _ in columns)
        conn.executemany(f"INSERT INTO t VALUES ({marks})", [list(row.values()) for row in rows])
    conn.execute(f"COPY t TO '{target / 'part-00000.parquet'}' (FORMAT parquet)")
    conn.close()
    return target


def random_workspace(
    rng: random.Random,
    folder: Path,
    *,
    rules: bool = False,
    more: Callable[[list[str]], Mapping[str, Any]] = lambda names: {},
) -> Workspace:
    """Three to five tables, related at random, with a few dozen rows in each. `more` gives
    a table more measures, from the names of all."""
    names = [f"t{n}" for n in range(rng.randint(3, 5))]
    relationships: dict[str, dict[str, Any]] = {}
    for number in range(rng.randint(2, 6)):
        many, one = rng.sample(names, 2)
        relationships[f"r{number}"] = {
            "from": {"table": many, "columns": [f"{one}_id"]},
            "to": {"table": one, "columns": ["id"]},
            "active": rng.random() < 0.85,
            "crossFilter": rng.choice(["single", "both"]),
            "joinType": rng.choice(["left", "left", "inner"]),
        }
    columns = {"id": "integer", "word": "string", "amount": "decimal", "day": "date"}
    columns |= {f"{name}_id": "integer" for name in names}
    sources = {}
    for name in names:
        ours = [rid for rid, r in relationships.items() if r["from"]["table"] == name]
        named = {"relationship": rng.choice(ours)} if ours and rng.random() < 0.3 else {}
        definition: dict[str, Any] = {
            "dimensions": {
                "word": {"column": "word", "type": "string"},
                "amount": {"column": "amount", "type": "number"},
                "day": {"column": "day", "type": "time"},
            },
            "measures": {
                "rows": {"agg": "count", **named},
                "total": {"agg": "sum", "column": "amount", **named},
                "mean": {"agg": "avg", "column": "amount", **named},
                "least": {"agg": "min", "column": "amount", **named},
                "latest": {"agg": "max", "column": "day", **named},
                "kinds": {"agg": "count_distinct", "column": "word", **named},
                "large": {"agg": "sum", "column": "amount", "filter": "amount >= 50", **named},
                **more(names),
            },
            "segments": {"cheap": {"filter": "amount < 80"}},
        }
        if rules and rng.random() < 0.6:
            definition["rls"] = [{"filter": "word = {{ user.attributes.word }}"}]
        rows = [
            {
                "id": number,
                "word": rng.choice(WORDS),
                "amount": None if rng.random() < 0.1 else Decimal(rng.randint(0, 10_000)) / 100,
                "day": None if rng.random() < 0.1 else rng.choice(DAYS),
                **{
                    f"{other}_id": None if rng.random() < 0.1 else rng.randint(0, 24)
                    for other in names
                },
            }
            for number in range(rng.randint(8, 20))
        ]
        path = _write(folder, name, rows, columns)
        sources[name] = Source(
            semantic.parse_model(name, definition), columns, TableRef(name, name, "s", str(path))
        )
    return Workspace(sources, tuple(parse_relationship(*r) for r in relationships.items()))


def random_choice(rng: random.Random, ref: str) -> Filter:
    """A filter as a control, a slicer or a selection makes them."""
    if ref.endswith(".day"):
        start = rng.choice(DAYS)
        days = {"from": start.isoformat(), "to": (start + timedelta(days=20)).isoformat()}
        return {"field": ref, "op": "in_range", "range": days}
    if ref.endswith(".amount"):
        return {"field": ref, "op": "gte", "values": [rng.randint(0, 100)]}
    words = rng.sample(["ash", "birch", "cedar"], rng.randint(1, 2))
    return rng.choice(
        [
            {"field": ref, "op": "in", "values": words},
            {"field": ref, "op": "is_null"},
            {"field": ref, "op": "contains", "values": ["C"]},
            {
                "or": [
                    [{"field": ref, "op": "not_in", "values": words}],
                    [{"field": ref, "op": "is_null"}],
                ]
            },
        ]
    )


def same(one: Any, other: Any) -> bool:
    if isinstance(one, float) or isinstance(other, float):
        return one is not None and other is not None and abs(float(one) - float(other)) < 1e-9
    return bool(one == other)


def reader(workspace: Workspace, user: UserContext) -> Reader:
    return Reader(workspace, user, AU, TODAY, "salt", 30, 100_000)


@pytest.mark.parametrize("rules", [False, True])
def test_a_cube_answers_as_the_query_does_for_any_choice(tmp_path: Path, rules: bool) -> None:
    rng = random.Random(SEED + rules)
    compared = listed = marked = 0
    for number in range(MODELS):
        workspace = random_workspace(rng, tmp_path / str(number), rules=rules)
        tables = list(workspace.sources)
        user = UserContext("viewer", "v@example.test", {"word": rng.choice(["ash", "birch"])})
        base = rng.choice(tables)
        names = ["rows", "total", "mean", "least", "latest", "kinds", "large"]
        measures = [f"{base}.{name}" for name in rng.sample(names, rng.randint(1, 4))]
        refs = [f"{table}.{column}" for table in tables for column in ("word", "day", "amount")]
        own: dict[str, Any] = {"measures": measures}
        if rng.random() < 0.7:
            own["dimensions"] = [f"{rng.choice(tables)}.word"]
        if rng.random() < 0.3:
            own["timeDimension"] = {"field": f"{rng.choice(tables)}.day", "grain": "month"}
        if rng.random() < 0.5:
            own["filters"] = [random_choice(rng, rng.choice(refs))]
        if rng.random() < 0.3:
            own["segments"] = [f"{base}.cheap"]
        groups = [(ref, None) for ref in own.get("dimensions", [])]
        if "timeDimension" in own:
            groups.append((own["timeDimension"]["field"], "month"))
        chosen_by = rng.sample(refs, 4)
        needs = {ref: Need(ref, "day" if ref.endswith(".day") else None) for ref in chosen_by}
        needs |= {ref: Need(ref, "day" if grain else None) for ref, grain in groups}

        def ask(query: Mapping[str, Any]) -> dict[tuple[Any, ...], tuple[Any, ...]] | None:
            try:
                compiled, _ = compile_query(
                    {**query, "limit": 5000}, workspace, user, AU, TODAY,  # noqa: B023
                    max_rows=5000, timeout_s=30,
                )  # fmt: skip
            except ApiError:
                return None
            rows = [tuple(row.values()) for row in ENGINE.execute(compiled).table.to_pylist()]
            count = len(groups)  # noqa: B023
            return {row[:count]: row[count:] for row in rows}

        if ask(own) is None:
            continue  # the model does not allow this tile
        reaches = Tables(workspace.models, workspace.relationships).reaches
        blocks = reaches.blocks(measures)
        if any(reaches.across(b, ref.partition(".")[0]) for b in blocks for ref, _ in groups):
            continue  # a file leaves such a tile as it is (ADR-052)
        read = reader(workspace, user)
        (shape,) = read.shapes(own, list(needs.values()))
        try:
            asked = Asked(read.cube(shape))
        except LoopError:
            continue  # a model that Opsis does not let anyone save
        listed += any(place.member for place in asked.cube.fields.values())
        marked += any(place.mark for place in asked.cube.fields.values())
        usable = [ref for ref in chosen_by if ref in asked.cube.fields]
        for _ in range(8):
            choices = [
                random_choice(rng, ref) for ref in rng.sample(usable, rng.randint(0, len(usable)))
            ]
            expected = ask({**own, "filters": [*own.get("filters", []), *choices]})
            if expected is None:
                continue
            found = asked.answer(groups, measures, choices)
            assert found.keys() == expected.keys(), (number, own, choices)
            for key, row in expected.items():
                assert all(map(same, found[key], row)), (number, own, choices, key, found[key], row)
            compared += 1
    # Enough was asked, and of each kind. (Opsis refuses many of these models with rules.)
    assert compared > MODELS and listed and marked, (compared, listed, marked)
