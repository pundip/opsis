"""What the engine of an exported file must answer, for its own tests (ADR-044).

Two things are made here, with the answers of the server beside them:

- dashboards at random, on models and data made at random, as they are in a file, and what
  Opsis shows in every tile and slicer for many choices;
- the small rules that the file has in a language of its own: relative dates, periods, what
  a slicer's selection means, and formulas, as DuckDB works them out.

frontend/src/offline/engine/engine.test.ts asks the engine the same, and the answers must
be equal. `offline_cases.json.gz` beside this file has a few of them, and
`test_offline_cases.py` checks that they are still what the server answers. To write it
again, and to ask many more (the engine's tests read OPSIS_CASES):

    python -m tests.offline_cases 16 3 > tests/offline_cases.json.gz
    python -m tests.offline_cases 300 2 > /tmp/more.json.gz
"""

from __future__ import annotations

import gzip
import itertools
import json
import random
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

from opsis.dashboards import interactions, slicers
from opsis.dashboards import spec as specs
from opsis.dashboards.manifests import can, load_manifests, manifest_of
from opsis.dashboards.tables import Tables, bound_fields, item_bases, table_of
from opsis.errors import ApiError
from opsis.exports import build, formulas, pack
from opsis.exports.plan import Keep, Planner
from opsis.query.duckdb_engine import DuckDBEngine
from opsis.query.engine import QueryError, TableRef
from opsis.semantic import model as semantic
from opsis.semantic.calendar import CalendarConfig, period_end, period_start, resolve_relative_range
from opsis.semantic.compiler import Source, UserContext, Workspace, compile_query
from opsis.semantic.cube import Reader
from opsis.semantic.relationships import LoopError
from opsis.services.dashboards import MAX_FILTER_OPTIONS, tables_of
from opsis.services.query import _json, column_dict
from tests.test_cube import DAYS, TODAY, WORDS, random_workspace

HERE = Path(__file__).parent
KEPT = HERE / "offline_cases.json.gz"
SPEC_DIR = Path("/app/spec")
MANIFESTS = load_manifests(Path("/app/visuals"), SPEC_DIR)
AU = CalendarConfig(fiscal_year_start_month=7)
ADMIN = UserContext("admin", "a@example.test", {})
ENGINE = DuckDBEngine(memory_limit_mb=512, threads=1)  # the same order every time
ALL_ROWS = 5000  # more than any query here finds
NAMES = [word for word in WORDS if word]
GRAINS = ["day", "week", "month", "quarter", "year", "fiscal_month", "fiscal_quarter", "fiscal_year"]  # fmt: skip
Spec = dict[str, Any]


def _calendar(calendar: CalendarConfig) -> dict[str, Any]:
    return {
        "timezone": "Australia/Melbourne",
        "weekStart": calendar.week_start,
        "fiscalYearStartMonth": calendar.fiscal_year_start_month,
        "fiscalYearLabel": calendar.fiscal_year_label,
    }


# ---- dashboards at random ------------------------------------------------------------


class _Board:
    """A dashboard on a model made at random, and what people do with it."""

    def __init__(self, rng: random.Random, workspace: Workspace) -> None:
        self.rng, self.workspace, self.tables = rng, workspace, tables_of(workspace)
        self.names = list(workspace.sources)
        self.spec = self._spec()

    def maybe(self, chance: float) -> bool:
        return self.rng.random() < chance

    def field(self, column: str | None = None) -> str:
        return f"{self.rng.choice(self.names)}.{column or self.rng.choice(['word', 'word', 'amount'])}"  # fmt: skip

    def measure(self, table: str) -> str:
        return f"{table}.{self.rng.choice(list(self.tables[table].measures))}"

    def days(self) -> dict[str, str]:
        start = self.rng.choice(DAYS)
        end = start + timedelta(days=self.rng.randint(5, 30))
        return {"from": start.isoformat(), "to": end.isoformat()}

    def some(self, make: Callable[[], Any], most: int, least: int = 1) -> list[Any]:
        found = [make() for _ in range(self.rng.randint(least, most))]
        return [one for n, one in enumerate(found) if one not in found[:n]]

    # ---- the dashboard -----------------------------------------------------------------

    def _problems(self, spec: Spec) -> list[dict[str, str]]:
        return specs.validate(SPEC_DIR, spec, MANIFESTS, self.tables, AU)

    def _spec(self) -> Spec:
        empty = specs.blank_spec("A board")
        pages = [{"id": "p1", "title": "One"}, {"id": "p2", "title": "Two"}]
        if self.maybe(0.3):
            empty["pages"] = pages
        items: list[Spec] = []
        for make in [self._tile] * self.rng.randint(3, 5) + [self._slicer] * self.rng.randint(1, 4):
            for _ in range(30):  # many are refused: their tables are not related
                item = {"id": f"i{len(items)}", "position": {"x": 0, "y": 0, "w": 3, "h": 3}, **make()}  # fmt: skip
                if "pages" in empty:
                    item["page"] = self.rng.choice(pages)["id"]
                if not self._problems({**empty, "items": [item]}):
                    items.append(item)
                    break
        for slicer in [item for item in items if slicers.is_slicer(item)]:
            if self.maybe(0.25):
                default = self.selection(slicer)
                with_it = {**slicer, "slicer": {**slicer["slicer"], "default": default}}
                if not self._problems({**empty, "items": [with_it]}):
                    slicer["slicer"]["default"] = default
        shared = [item for item in items if slicers.is_slicer(item)]
        if shared and self.maybe(0.3):  # one selection in two slicers
            shared[0]["slicer"]["syncGroup"] = "both"
            twin = {**shared[0], "id": "twin"}
            items.append({**twin, "page": self.rng.choice(pages)["id"]} if "pages" in empty else twin)  # fmt: skip
        controls = [self._control(f"f{n}", items) for n in range(self.rng.randint(0, 3))]
        matrix = {
            source["id"]: {
                target["id"]: self.rng.choice(["none", "highlight", "highlight"])
                for target in items
                if source is not target and self.maybe(0.3)
            }
            for source in items
        }
        spec = {
            **empty,
            "items": items,
            "filters": controls,
            "interactions": {"crossFilter": self.maybe(0.9), "matrix": matrix},
        }
        # A filter that reaches nothing, and a reaction that a visual does not have, go.
        while found := self._problems(spec):
            _, section, *path = found[0]["path"].split("/")
            if section == "filters":
                del controls[int(path[0])]
            else:
                assert (section, path[0]) == ("interactions", "matrix"), found
                _, source_id, *target = path
                if target:
                    del matrix[source_id][target[0]]
                else:  # nothing can be selected in it
                    del matrix[source_id]
        return spec

    def _tile(self) -> Spec:
        kind = self.rng.choice(["bar", "bar", "table", "kpi", "kpi", "line", "combo", "pie"])
        table = self.rng.choice(self.names)
        dated = {"field": self.field("day"), "grain": self.rng.choice(GRAINS)}

        def value() -> str:
            return self.measure(table if self.maybe(0.8) else self.rng.choice(self.names))

        def by() -> Any:
            return dated if self.maybe(0.3) else self.field()

        make: dict[str, Callable[[], dict[str, list[Any]]]] = {
            "bar": lambda: {"category": [by()], "value": self.some(value, 2), "series": self.some(self.field, 1, 0)},
            "line": lambda: {"x": [dated], "y": self.some(value, 2), "series": self.some(self.field, 1, 0)},
            "combo": lambda: {"category": [by()], "bars": [value()], "lines": [value()]},
            "pie": lambda: {"category": [self.field()], "value": [value()]},
            "kpi": lambda: {"value": [value()]},
            "table": lambda: {"columns": [by(), *self.some(self.field, 2, 0), *self.some(value, 3, 0)]},
        }  # fmt: skip
        bindings = {role: bound for role, bound in make[kind]().items() if bound}
        item: Spec = {"visual": kind, "bindings": bindings}
        if kind == "kpi":
            item["config"] = {
                "comparison": self.rng.choice(["none", "previous_period", "previous_year"])
            }
        if self.maybe(0.5):
            item["filters"] = self.some(lambda: self._own(table), 2)
        if self.maybe(0.2):
            item["segments"] = [f"{table}.cheap"]
        refs = [ref for ref, _ in bound_fields(item)]
        if self.maybe(0.5):
            item["sort"] = [
                {"field": ref, "dir": self.rng.choice(["asc", "desc"])}
                for ref in self.rng.sample(refs, self.rng.randint(1, min(2, len(refs))))
            ]
        if self.maybe(0.3):
            item["limit"] = self.rng.randint(1, 6)
        return item

    def _own(self, table: str) -> Spec:
        """A filter of a tile's or a slicer's own."""
        low = self.rng.randint(0, 200)
        words = {"field": self.field("word"), "op": "in", "values": self.rng.sample(NAMES, 2)}
        return self.rng.choice(
            [
                {"field": self.measure(table), "op": "gt", "values": [low]},
                {"field": self.measure(table), "op": "between", "values": [low, 400]},
                {"field": self.measure(table), "op": "is_not_null"},
                {"field": self.field("day"), "op": "in_range", "range": self.days()},
                {"field": self.field("day"), "op": "in_range", "range": {"relative": "last_6_months"}},
                {"field": self.field("amount"), "op": "lte", "values": [self.rng.randint(20, 90)]},
                words,
                {"or": [[words], [{"field": words["field"], "op": "is_null"}]]},
            ]
        )  # fmt: skip

    def _slicer(self) -> Spec:
        kind = self.rng.choice(["list", "list", "tiles", "dropdown", "between", "date", "hierarchy"])  # fmt: skip
        day = self.field("day")
        field: list[Any] = [self.field()]
        if kind == "between":
            field = [self.field("amount")]
        elif kind == "date":
            field = [day]
        elif kind == "hierarchy":
            years, quarters, months = (
                {"field": day, "grain": grain} for grain in ("fiscal_year", "fiscal_quarter", "month")
            )  # fmt: skip
            words = self.some(self.field, 3, 2)
            field = self.rng.choice([[years, quarters, months], [years, months], words, words[:2], [words[0], months]])  # fmt: skip
        elif self.maybe(0.3):
            field = [{"field": day, "grain": self.rng.choice(GRAINS)}]
        options: Spec = {"type": kind, "sort": self.rng.choice(["asc", "desc"])}
        if kind == "date":
            options["dateMode"] = self.rng.choice(list(slicers.DATE_ENDS) + ["relative"])
        options["scope"] = self.rng.choice(["page", "dashboard"])
        item: Spec = {"visual": "slicer", "bindings": {"field": field}, "slicer": options}
        if self.maybe(0.25):
            item["filters"] = [self._own(self.rng.choice(self.names))]
        return item

    def _control(self, name: str, items: Sequence[Spec]) -> Spec:
        kind = self.rng.choice(["select", "multiSelect", "dateRange", "dateRange", "search"])
        column = {"dateRange": "day", "search": "word"}.get(kind)
        control: Spec = {"id": name, "type": kind, "field": self.field(column)}
        if self.maybe(0.3):
            control["default"] = self.choice(control)
        if self.maybe(0.3):
            control["targets"] = self.rng.sample([item["id"] for item in items], min(3, len(items)))
        return control

    # ---- what people choose ------------------------------------------------------------

    def listed(self, table: str, ref: str, filters: Sequence[Spec] = ()) -> list[Any]:
        """The values of a field that a list has, in an order that is always the same."""
        found = self.ask({"dataset": table, "dimensions": [ref], "filters": list(filters)})[1]
        return sorted((row[0] for row in found), key=repr)

    def choice(self, control: Spec) -> Any:
        """In a filter of the filter bar."""
        if control["type"] == "dateRange":
            days = self.days()
            return self.rng.choice([days, {"from": days["from"]}, {"relative": "last_3_months"}, {"relative": "all_time"}])  # fmt: skip
        if control["type"] == "search":
            return self.rng.choice(["a", "CE", "ir", ""])
        values = [value for value in self.listed(table_of(control["field"]), control["field"]) if value is not None]  # fmt: skip
        if control["type"] == "select":
            return self.rng.choice(values)
        return self.some(lambda: self.rng.choice(values), 3, 0)

    def selection(self, slicer: Spec) -> Any:
        """In a slicer: what it offers, a range, paths, or all but some of them."""
        kind, mode = slicer["slicer"]["type"], slicer["slicer"].get("dateMode")
        if kind == "between":
            low = self.rng.randint(0, 60)
            return self.rng.choice([{"min": low}, {"max": low + 20}, {"min": low, "max": low + 30}])
        if kind == "date":
            days = self.days()
            if mode == "relative":
                return {"relative": self.rng.choice(["this_fiscal_year", "last_5_months", "this_month"])}  # fmt: skip
            return {"between": days, "before": {"to": days["to"]}, "after": {"from": days["from"]}}[str(mode)]  # fmt: skip
        levels = slicers.levels(slicer)
        [table] = item_bases(slicer, self.tables)
        offered = [None if level.grain else self.listed(table, level.field, slicer.get("filters") or []) for level in levels]  # fmt: skip

        def path() -> list[Any]:
            day = self.rng.choice(DAYS)
            deep = self.rng.randint(1, len(levels))
            return [
                self.rng.choice(values or [None]) if grain is None
                else period_start(day, grain, AU).isoformat()
                for (_, grain), values in zip(levels[:deep], offered[:deep], strict=True)
            ]  # fmt: skip

        found = self.some(path, 3)
        if kind != "hierarchy":
            found = [one[0] for one in found]
        return self.rng.choice([found, found, found, {"except": found}, "all"])

    def state(self, answers: Mapping[str, Any]) -> Spec:
        """What a viewer has chosen. Clicks are on what the tiles show (`answers`)."""
        state: Spec = {"filters": {}, "slicers": {}, "cross": [], "grains": {}}
        for control in self.spec["filters"]:
            if self.maybe(0.5):
                state["filters"][control["id"]] = self.choice(control)
        for slicer in slicers.slicers(self.spec):
            if self.maybe(0.5):
                key = slicers.selection_key(slicer)
                state["slicers"][key] = None if self.maybe(0.2) else self.selection(slicer)
        for item in self.spec["items"]:
            if slicers.is_slicer(item):
                continue
            manifest, rows = manifest_of(item, MANIFESTS), answers.get(item["id"], {}).get("rows")
            if rows and self.maybe(0.5) and self.spec["interactions"]["crossFilter"] and interactions.can_cross_filter(item, MANIFESTS):  # fmt: skip
                names = [column["name"] for column in answers[item["id"]]["columns"]]
                ref = self.rng.choice(interactions.selectable_fields(item, self.tables) or [""])
                value = self.rng.choice(rows)[names.index(ref)] if ref else None
                if value is not None:
                    state["cross"].append({"field": ref, "values": [value], "source": item["id"]})
            if self.maybe(0.3) and can(manifest, "drill") and any(grain for _, grain in bound_fields(item)):  # fmt: skip
                state["grains"][item["id"]] = self.rng.choice(GRAINS)
        return state

    # ---- what Opsis answers ------------------------------------------------------------

    def ask(self, query: Mapping[str, Any]) -> tuple[Any, list[list[Any]]]:
        """Every row of a query, as the API has them."""
        compiled, columns = compile_query(
            {**query, "limit": ALL_ROWS}, self.workspace, ADMIN, AU, TODAY,
            max_rows=ALL_ROWS, timeout_s=30,
        )  # fmt: skip
        rows = ENGINE.execute(compiled).table.to_pylist()
        return columns, [[_json(value) for value in row.values()] for row in rows]

    def tile(self, item: Spec, state: Spec) -> Spec:
        """As `services.dashboards.data_for_spec`, but with every row it has."""
        manifest = manifest_of(item, MANIFESTS)
        assert manifest is not None
        query, part = specs.item_queries(self.spec, item, manifest, self.tables, state, calendar=AU)
        assert query is not None
        columns, rows = self.ask(query)
        # What the order of the rows is known by. What is the same there is in any order.
        sort = [one["field"] for one in query.get("sort") or []]
        if not sort and "timeDimension" in query:
            sort = [query["timeDimension"]["field"]]
        keys = [[column.name for column in columns].index(ref) for ref in sort]
        groups = itertools.groupby(rows, key=lambda row: [row[key] for key in keys])
        answer: Spec = {
            "columns": [column_dict(column) for column in columns],
            "rows": [row for _, group in groups for row in sorted(group, key=repr)],
            "limit": query["limit"],
            "sort": sort,
        }
        if part is not None:
            answer["highlight"] = {"rows": sorted(self.ask(part)[1], key=repr)}
        mode = (item.get("config") or {}).get("comparison", "none")
        compared = specs.comparison_query(query, mode, AU, TODAY)
        if compared is not None:
            answer["comparison"] = {"range": compared[1], "rows": self.ask(compared[0])[1]}
        return answer

    def offer(self, slicer: Spec, state: Spec) -> Spec:
        """As `services.dashboards.slicer_options_for_spec`. Sometimes what is below a place
        of a hierarchy, or what a search finds."""
        if slicers.options(slicer)["type"] in ("between", "date"):
            asked = specs.bounds_queries(self.spec, slicer, self.tables, state, AU)
            ends = [self.ask(query)[1] for query in asked]
            low, high = (rows[0][0] if rows else None for rows in ends)
            return {"kind": "bounds", "min": low, "max": high}
        path: list[Any] = []
        below = self.selection(slicer) if slicers.options(slicer)["type"] == "hierarchy" else None
        if isinstance(below, list) and len(below[0]) < len(slicers.levels(slicer)):
            deep = self.rng.randint(1, len(slicers.levels(slicer)))  # as deep as there is: an error
            path = below[0] if self.maybe(0.9) else ["nowhere"] * deep
        search = self.rng.choice([None, None, "a", "B"])
        request = {"path": path, **({"search": search} if search else {})}
        if len(path) == len(slicers.levels(slicer)):
            return {**request, "error": "invalid_request"}
        try:
            query = specs.values_query(
                self.spec, slicer, self.tables, state, AU,
                path=path, search=search, limit=MAX_FILTER_OPTIONS,
            )  # fmt: skip
            return {**request, "kind": "values", "values": [row[0] for row in self.ask(query)[1]]}
        except ApiError as exc:
            return {**request, "error": exc.code}

    def answers(self, state: Spec) -> dict[str, Any]:
        """Everything the dashboard shows, by item. An error is its code."""
        found: dict[str, Any] = {}
        for item in self.spec["items"]:
            try:
                answer = self.offer if slicers.is_slicer(item) else self.tile
                found[item["id"]] = answer(item, state)
            except ApiError as exc:
                found[item["id"]] = {"error": exc.code}
            except QueryError:
                found[item["id"]] = {"error": "query_failed"}
        return found

    # ---- the file ----------------------------------------------------------------------

    def keep(self) -> Keep:
        """What is kept as it is."""
        if self.maybe(0.7):
            return Keep()
        keys = [slicers.selection_key(slicer) for slicer in slicers.slicers(self.spec)]
        tiles = [item["id"] for item in self.spec["items"] if not slicers.is_slicer(item)]
        return Keep(
            frozenset(one["id"] for one in self.spec["filters"] if self.maybe(0.5)),
            frozenset(key for key in dict.fromkeys(keys) if self.maybe(0.5)),
            frozenset(name for name in tiles if self.maybe(0.2)),
        )

    def file(self, state: Spec, keep: Keep) -> tuple[Spec, Spec]:
        """As `services.exports` makes it for an admin, and what it says of the dashboard."""
        reader = Reader(self.workspace, ADMIN, AU, TODAY, "salt", 30, 100_000)
        plan = Planner(self.spec, MANIFESTS, self.tables, reader, keep, ALL_ROWS).plan(state)
        data = build.build(plan, reader, ENGINE.execute)
        tiles: Spec = {}
        for item_id, shown in self.answers(plan.state).items():
            if "rows" in shown:
                rows, limit = shown["rows"], shown["limit"]
                cut = {"rows": rows[:limit], "truncated": len(rows) > limit}
                tiles[item_id] = {"columns": shown["columns"], **cut}
        model = build.model(plan, data, {"tile": tiles, "slicer": {}, "control": {}})
        file = {
            "format": 1,
            "about": {"today": TODAY.isoformat(), "calendar": _calendar(AU)},
            "model": pack.text(pack.packed_json(model)),
            **data.file(),
        }
        return file, model


def dashboards(count: int, seed: int, folder: Path) -> Iterator[Spec]:
    """Dashboards as files, with what is chosen in them and what Opsis then shows."""
    rng = random.Random(seed)

    def more(names: list[str]) -> dict[str, Any]:
        """Measures that are worked out from others, of other tables too."""
        return {
            "share": {"expr": "ROUND({total} / NULLIF({rows}, 0), 1)"},
            "apart": {"expr": f"COALESCE({{{rng.choice(names)}.total}}, 0) - {{rows}}"},
            "band": {"expr": "CASE WHEN {total} >= 200 THEN 'High' WHEN {total} IS NOT NULL THEN 'Low' END"},
        }  # fmt: skip

    for number in itertools.count():
        if count == 0:
            return
        workspace = random_workspace(rng, folder / str(number), more=more)
        try:
            board = _Board(rng, workspace)
        except LoopError:
            continue  # a model that Opsis does not let anyone save
        if all(slicers.is_slicer(item) for item in board.spec["items"]):
            continue
        count -= 1
        # Some have every distinct count as a sketch, which is close and not exact.
        most, build.MAX_LISTED = build.MAX_LISTED, -1 if board.maybe(0.15) else build.MAX_LISTED
        try:
            shown = board.answers(board.state({}))
            file, model = board.file(board.state(shown), board.keep())
        finally:
            build.MAX_LISTED = most
        states = [model["state"]] + [_kept(board.state(shown), model) for _ in range(5)]
        yield {"file": file, "asked": [{"state": one, "shown": board.answers(one)} for one in states]}  # fmt: skip


def _kept(state: Spec, model: Spec) -> Spec:
    """A state that someone with the file can get to: what is kept stays as it was."""
    kept, first = model["kept"], model["state"]
    for names, part in ((kept["controls"], "filters"), (kept["slicers"], "slicers")):
        rest = {name: value for name, value in state[part].items() if name not in names}
        state[part] = rest | {name: first[part][name] for name in names if name in first[part]}
    state["cross"] = [
        *[one for one in state["cross"] if one["source"] not in model["still"]],
        *[one for one in first["cross"] if one["source"] in model["still"]],
    ]
    return state


# ---- the small rules -----------------------------------------------------------------


CALENDARS = [
    CalendarConfig(),
    CalendarConfig("sunday", 1),
    CalendarConfig("monday", 4),
    CalendarConfig("sunday", 12),
]
ODD_DAYS = [date(1, 1, 1), date(1, 2, 3), date(1900, 2, 28), date(1969, 12, 31), date(1970, 1, 1), date(2000, 2, 29), date(2024, 12, 31), date(9999, 12, 31)]  # fmt: skip


def periods(rng: random.Random) -> list[Any]:
    """[calendar, day, grain, first day, last day] and [calendar, today, name, from, to]."""
    found: list[Any] = []
    days = [*ODD_DAYS, *(date.fromordinal(rng.randint(600_000, 760_000)) for _ in range(40))]
    for number, calendar in enumerate(CALENDARS):
        for day, grain in itertools.product(days, GRAINS):
            try:
                start = period_start(day, grain, calendar)  # type: ignore[arg-type]
                end = period_end(start, grain)  # type: ignore[arg-type]
                found.append([number, day.isoformat(), grain, start.isoformat(), end.isoformat()])
            except (ValueError, OverflowError):
                found.append([number, day.isoformat(), grain, None, None])
    return found


RELATIVE = ["today", "yesterday", "all_time", "this_week", "last_week", "this_month", "last_month", "this_quarter", "last_quarter", "this_year", "last_year", "this_fiscal_quarter", "last_fiscal_quarter", "this_fiscal_year", "last_fiscal_year", "week_to_date", "month_to_date", "quarter_to_date", "year_to_date", "fiscal_quarter_to_date", "fiscal_year_to_date", "last_1_days", "last_30_days", "last_12_months", "last_4_weeks", "last_6_quarters", "last_3_fiscal_years", "last_9999_years", "last_2_fiscal_quarters"]  # fmt: skip


def ranges(rng: random.Random) -> list[Any]:
    found = []
    days = [date(2024, 2, 29), date(2026, 6, 30), date(2026, 7, 1), date(2027, 1, 1)]
    days += [date(2020, 1, 1) + timedelta(days=rng.randint(0, 4000)) for _ in range(8)]
    for number, calendar in enumerate(CALENDARS):
        for day, name in itertools.product(days, RELATIVE):
            ends = resolve_relative_range(name, day, calendar)
            found.append(
                [number, day.isoformat(), name, *[one and one.isoformat() for one in ends]]
            )
    return found


def selections(rng: random.Random) -> list[Any]:
    """[slicer, selection, conditions or the code of an error]."""
    definition = {
        "dimensions": {
            "word": {"column": "word", "type": "string"},
            "town": {"column": "town", "type": "string"},
            "amount": {"column": "amount", "type": "number"},
            "open": {"column": "open", "type": "boolean"},
            "day": {"column": "day", "type": "time"},
        },
        "measures": {"rows": {"agg": "count"}},
    }
    tables = Tables({"t": semantic.parse_model("t", definition)}, [])
    dated = lambda *grains: [{"field": "t.day", "grain": grain} for grain in grains]  # noqa: E731
    fields: dict[str, list[list[Any]]] = {
        "list": [["t.word"], ["t.amount"], ["t.open"], dated("month"), dated("week"), dated("fiscal_year")],
        "between": [["t.amount"]],
        "date": [["t.day"]],
        "hierarchy": [["t.word", "t.town"], dated("fiscal_year", "fiscal_quarter", "month"), dated("year", "week"), ["t.word", *dated("quarter", "day")], ["t.word", "t.word"]],
    }  # fmt: skip
    values = ["ash", "birch", None, "cedar", 3, 4.5, True, "2026-07-01", "2026-08-01", "2026-09-01", "2025-07-01", "2026-07-19", "0001-01-01", "9999-07-01", "no day", ["x"], ""]  # fmt: skip
    odd: list[Any] = [None, "all", "some", 4, [], {}, {"except": []}, {"except": "x"}, {"min": 3}, {"max": "4"}, {"min": 5, "max": 1}, {"min": 1, "max": 5}, {"min": True}, {"from": "2026-07-01"}, {"to": "2026-08-31"}, {"from": "2026-07-01", "to": "2026-08-31"}, {"from": "2026-09-01", "to": "2026-08-31"}, {"from": "", "to": "2026-08-31"}, {"relative": "this_month"}, {"relative": "all_time"}, {"relative": "soon"}]  # fmt: skip
    many = [[f"w{n}", f"t{n}"] for n in range(201)]
    found = []
    for kind, bindings in fields.items():
        for bound, mode in itertools.product(bindings, slicers.DATE_ENDS if kind == "date" else [None]):  # fmt: skip
            slicer = {"id": "s", "visual": "slicer", "bindings": {"field": bound}, "slicer": {"type": kind, **({"dateMode": mode} if mode else {})}}  # fmt: skip
            asked = list(odd)
            if kind == "date":
                slicer_relative = {**slicer, "slicer": {"type": "date", "dateMode": "relative"}}
                found += [_selected(slicer_relative, one, tables) for one in odd]
            for _ in range(40 if kind in ("list", "hierarchy") else 0):
                listed: list[Any] = rng.choices(values, k=rng.randint(1, 5))
                if kind == "hierarchy":
                    deep = len(bound) + 1
                    listed = [rng.choices(values, k=rng.randint(0, deep)) for _ in listed]
                asked.append(rng.choice([listed, listed, {"except": listed}]))
            if bound == ["t.word", "t.town"]:
                asked += [many, {"except": many[:101]}, many[:200]]
            found += [_selected(slicer, one, tables) for one in asked]
    return found


def _selected(slicer: Spec, selected: Any, tables: Tables) -> list[Any]:
    try:
        return [slicer, selected, slicers.conditions(slicer, selected, tables, AU)]
    except ApiError as exc:
        return [slicer, selected, exc.code]


FORMULAS = [
    "{a} / {b}", "{a} + {b} * 2 - {c}", "{a} % {b}", "{c} % {b}", "-{a}", "({a} + {b}) = 0.3",
    "{a} + 0.1 = {b}", "{a} * 1.1 > {b}", "ROUND({a} / {b}, 2)", "ROUND({a}, 1)", "ROUND({a}, 2)",
    "ROUND({c}, 1)", "ROUND({c}, 2)", "ROUND({a} * 3, -1)", "ROUND({a})", "ROUND({c})",
    "ABS({a}) + FLOOR({c}) + CEIL({a})", "FLOOR({a} / 3) - SIGN({c})", "SQRT({a})", "SQRT(ABS({a}))",
    "POWER({a}, 2)", "POWER({c}, {b})", "LN({a})", "LOG({b})", "LOG(2, ABS({b}) + 1)",
    "GREATEST({a}, {b}, 1)", "LEAST({a}, {c})", "COALESCE({a}, {b}, 0)", "NULLIF({a}, {b})",
    "{a} / NULLIF({b}, 0)", "CASE WHEN {a} > {b} THEN 'more' WHEN {a} = {b} THEN 'same' END",
    "CASE WHEN {a} > 0 THEN SQRT({a}) ELSE 0 END", "CASE {b} WHEN 0 THEN 1 WHEN 2 THEN {a} ELSE {c} END",
    "{a} IN (1, {b}, 2.5)", "{a} NOT IN (1, {b})", "{a} BETWEEN {b} AND 3", "NOT ({a} > 1 AND {b} > 1)",
    "{a} > 1 OR {b} > 1", "{a} IS NULL", "{a} IS NOT NULL AND {b} < 2", "{a} <> {b}", "{a} <= {c}",
    "1e3 * {a}", "CAST({a} AS DOUBLE) + 0.2 = 0.3", "ROUND(CAST({a} AS DOUBLE), 2)", "{a} / {b} > 1",
    "GREATEST({a} / {b}, 1)", "ROUND({a} / {b} * 100, 1)", "{a} * {a} * {a}", "{a} - {a} = 0",
]  # fmt: skip


def worked_out(rng: random.Random) -> list[Any]:
    """[formula, tree, [[a, b, c, what DuckDB gets], ...]]. An error is {"error": text}."""
    columns = {"a": "decimal", "b": "integer", "c": "float"}
    sums = {name: {"agg": "sum", "column": name} for name in columns}
    nowhere = TableRef("t", "t", "s", "")  # they are worked out without data
    values: list[tuple[Any, Any, Any]] = [
        (Decimal("0.1"), 2, 0.2), (Decimal("1.005"), 0, 1.005), (None, 1, 2.5), (Decimal("2.675"), None, None),
        (Decimal("-1.5"), 0, -0.25), (Decimal(0), 0, 0.0), (Decimal("-2.5"), -2, float("nan")),
        (Decimal(2), 2, float("inf")), (Decimal("1.45"), 3, 1e-7),
    ]  # fmt: skip
    for _ in range(12):
        values.append(
            (
                Decimal(rng.randint(-5000, 5000)) / 1000,
                rng.randint(-3, 4),
                rng.choice([rng.uniform(-5, 5), rng.randint(-500, 500) / 100]),
            )
        )
    found = []
    for text in FORMULAS:
        model = semantic.parse_model("t", {"dimensions": {}, "measures": {**sums, "all": {"expr": text}}})  # fmt: skip
        tree = formulas.tree_of("t.all", {"t": Source(model, columns, nowhere)})
        rows = [[*[_plain(one) for one in row], _duck(text, row)] for row in values]
        found.append([text, tree, rows])
    return found


def _plain(value: Any) -> Any:
    """A number as a file has it: those that are not one by their names."""
    number = float(value) if isinstance(value, Decimal) else value
    return str(number) if isinstance(number, float) and number - number != 0 else number


def _duck(text: str, row: tuple[Any, Any, Any]) -> Any:
    import duckdb

    for name, value, kind in zip("abc", row, ("DECIMAL(38,3)", "HUGEINT", "DOUBLE"), strict=True):
        written = "NULL" if value is None else f"'{value}'"
        text = text.replace(f"{{{name}}}", f"(CAST({written} AS {kind}))")
    try:
        found = duckdb.sql(f"SELECT {text}").fetchall()[0][0]
    except duckdb.Error as exc:
        return {"error": str(exc).splitlines()[0]}
    return _plain(found)


def rules(seed: int) -> Spec:
    rng = random.Random(seed)
    return {
        "calendars": [_calendar(calendar) for calendar in CALENDARS],
        "periods": periods(rng),
        "ranges": ranges(rng),
        "selections": selections(rng),
        "formulas": worked_out(rng),
        "nodes": sorted(formulas.NODES),
    }


def make(count: int, seed: int) -> Spec:
    # The numbers that stand for values in a distinct count are random in a file. Not here.
    known = patch.object(build.random, "SystemRandom", lambda: random.Random(seed))
    with known, tempfile.TemporaryDirectory() as folder:
        boards = list(dashboards(count, seed, Path(folder)))
    return {"rules": rules(seed), "dashboards": boards}


def written(cases: Spec) -> bytes:
    text = json.dumps(cases, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return gzip.compress(text.encode(), 9, mtime=0)


if __name__ == "__main__":
    sys.stdout.buffer.write(written(make(int(sys.argv[1]), int(sys.argv[2]))))
