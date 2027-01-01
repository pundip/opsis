"""Which items a filter, a slicer or a selection filters (V4, ADR-033 and ADR-041), and
the conditions it puts on them. No data here: `test_slicers.py` runs the same rules
through the API against hand-written SQL.

- `semantic.reach` answers as the compiler does, on 400 models made at random.
- A dashboard saved before V4 asks the same queries after the upgrade as it did before.
- What each kind of slicer selects, page scopes, shared selections, Edit interactions.
- The checks and warnings, each at its path.
"""

from __future__ import annotations

import copy
import random
from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from opsis.dashboards import checks, interactions, slicers
from opsis.dashboards import spec as specs
from opsis.dashboards import upgrade as upgrades
from opsis.dashboards.manifests import load_manifests
from opsis.dashboards.tables import Tables
from opsis.errors import ApiError
from opsis.query.engine import TableRef
from opsis.semantic import model as semantic
from opsis.semantic.calendar import CalendarConfig
from opsis.semantic.compiler import Source, UserContext, Workspace, compile_query
from opsis.semantic.relationships import Relationship, parse_relationship
from opsis.services import demo

SPEC_DIR = Path("/app/spec")
MANIFESTS = load_manifests(Path("/app/visuals"), SPEC_DIR)
AU = CalendarConfig(fiscal_year_start_month=7)
TODAY = date(2026, 11, 14)


def tables_from(
    models: Mapping[str, Mapping[str, Any]],
    relationships: Mapping[str, Mapping[str, Any]],
    restricted: tuple[str, ...] = (),
) -> Tables:
    parsed = {name: semantic.parse_model(name, definition) for name, definition in models.items()}
    return Tables(parsed, [parse_relationship(*r) for r in relationships.items()], restricted)


def rel(many: str, one: str, **extra: Any) -> dict[str, Any]:
    ends = {"from": {"table": many, "columns": [f"{one}_id"]}, "to": {"table": one, "columns": ["id"]}}  # fmt: skip
    return {**ends, **extra}


def text(*names: str, **measures: Any) -> dict[str, Any]:
    return {
        "dimensions": {name: {"column": name, "type": "string"} for name in names},
        "measures": {"rows": {"agg": "count"}, **measures},
    }


# Two facts (gifts and pledges) that share donors and days, donors in a region in a
# country, staff that gifts reach two ways, and notes on donors, one to many.
MODELS: dict[str, dict[str, Any]] = {
    "gifts": {
        "dimensions": {
            "fund": {"column": "fund", "type": "string"},
            "amount": {"column": "amount", "type": "number"},
            "online": {"column": "online", "type": "boolean"},
            "day": {"column": "day", "type": "time"},
        },
        "measures": {
            "rows": {"agg": "count"},
            "total": {"agg": "sum", "column": "amount"},
            "referred": {"agg": "count", "relationship": "gifts__donors_2"},
            "per_pledge": {"expr": "{total} / NULLIF({pledges.rows}, 0)"},
        },
        "segments": {"large": {"filter": "amount >= 500"}},
    },
    "pledges": text("state", promised={"agg": "sum", "column": "amount"}),
    "donors": {
        "dimensions": {
            "tier": {"column": "tier", "type": "string"},
            "joined": {"column": "joined", "type": "time", "grains": ["month", "year"]},
        },
        "measures": {"rows": {"agg": "count"}},
    },
    "regions": text("state"),
    "countries": text("name"),
    "days": {
        "dimensions": {"date": {"column": "date", "type": "time"}},
        "measures": {"rows": {"agg": "count"}},
    },
    "staff": text("name"),
    "events": text("kind"),
    "campaigns": text("kind"),
    "notes": text("author"),
    "alone": text("word"),
}
RELATIONSHIPS: dict[str, dict[str, Any]] = {
    "gifts__donors": rel("gifts", "donors"),
    "gifts__donors_2": {**rel("gifts", "donors"), "from": {"table": "gifts", "columns": ["referrer_id"]}, "active": False},
    "pledges__donors": rel("pledges", "donors"),
    "gifts__days": rel("gifts", "days"),
    "pledges__days": rel("pledges", "days"),
    "donors__regions": rel("donors", "regions"),
    "regions__countries": rel("regions", "countries"),
    "gifts__events": rel("gifts", "events"),
    "gifts__campaigns": rel("gifts", "campaigns"),
    "events__staff": rel("events", "staff"),
    "campaigns__staff": rel("campaigns", "staff"),
    "notes__donors": rel("notes", "donors", crossFilter="both"),
}  # fmt: skip
TABLES = tables_from(MODELS, RELATIONSHIPS)


def item(item_id: str, visual: str, bindings: Mapping[str, Any], **extra: Any) -> dict[str, Any]:
    position = {"x": 0, "y": 0, "w": 3, "h": 3}
    return {"id": item_id, "visual": visual, "position": position, "bindings": dict(bindings), **extra}  # fmt: skip


def kpi(item_id: str, measure: str, **extra: Any) -> dict[str, Any]:
    return item(item_id, "kpi", {"value": [measure]}, **extra)


def bar(item_id: str, category: Any, value: str, **extra: Any) -> dict[str, Any]:
    return item(item_id, "bar", {"category": [category], "value": [value]}, **extra)


def slicer(item_id: str, field: Any, kind: str = "list", **options: Any) -> dict[str, Any]:
    """A slicer; `page` and `filters` go on the item, the rest into `slicer`."""
    extra = {key: options.pop(key) for key in ("page", "filters") if key in options}
    fields = field if isinstance(field, list) else [field]
    return item(item_id, "slicer", {"field": fields}, slicer={"type": kind, **options}, **extra)


def dashboard(*items: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "specVersion": 2,
        "title": "t",
        "layout": {"columns": 12, "rowHeight": 40},
        "items": list(items),
        "interactions": {"crossFilter": True},
        **extra,
    }


def problems(spec: Mapping[str, Any], tables: Tables = TABLES) -> dict[str, str]:
    found = specs.validate(SPEC_DIR, spec, MANIFESTS, tables, AU)
    return {problem["path"]: problem["message"] for problem in found}


def filters_on(
    spec: Mapping[str, Any], item_id: str, state: Mapping[str, Any], tables: Tables = TABLES
) -> Any:
    """The filters of an item's query, and those that pick out what it highlights."""
    target = next(i for i in spec["items"] if i["id"] == item_id)
    applied = interactions.applied(
        spec, target, tables, state, AU,
        highlights=interactions.capability(target, MANIFESTS, "highlight"),
    )  # fmt: skip
    return (applied.filters, applied.highlights) if applied.highlights else applied.filters


# ---- reach: the same answer as the compiler ------------------------------------------


def _compiles(workspace: Workspace, query: Mapping[str, Any]) -> bool:
    try:
        compile_query(query, workspace, UserContext("admin"), AU, TODAY, max_rows=10, timeout_s=1)
    except ApiError as exc:
        assert exc.code == "invalid_query", exc
        return False
    return True


def _random_model(rng: random.Random) -> tuple[Workspace, Tables]:
    names = [f"t{n}" for n in range(rng.randint(3, 6))]
    relationships: dict[str, dict[str, Any]] = {}
    for number in range(rng.randint(2, 9)):
        many, one = rng.sample(names, 2)
        relationships[f"r{number}"] = rel(
            many, one,
            active=rng.random() < 0.8,
            crossFilter=rng.choice(["single", "single", "both"]),
            joinType=rng.choice(["left", "inner"]),
        )  # fmt: skip
    models: dict[str, dict[str, Any]] = {}
    for name in names:
        other = rng.choice(names)
        ours = [rid for rid, r in relationships.items() if r["from"]["table"] == name]
        through = {"relationship": rng.choice(ours)} if ours and rng.random() < 0.5 else {}
        models[name] = text(
            "word",
            named={"agg": "count", **through},
            ratio={"expr": f"{{rows}} / NULLIF({{{other}.named}}, 0)"},
        )
    restricted = tuple(name for name in names if rng.random() < 0.15)
    tables = tables_from(models, relationships, restricted)
    columns = {"id": "integer", "word": "string", **{f"{name}_id": "integer" for name in names}}
    sources = {
        name: Source(
            tables[name], columns, TableRef(name, name, "s", "/nowhere"), restricted=name in restricted
        )
        for name in names
    }  # fmt: skip
    return Workspace(sources, tables.relationships), tables


def test_the_model_relates_a_field_to_a_query_exactly_when_the_compiler_accepts_it() -> None:
    rng = random.Random(20261215)
    answers = {True: 0, False: 0}
    for _ in range(400):
        workspace, tables = _random_model(rng)
        for _ in range(6):
            measures = [
                f"{rng.choice(list(tables))}.{rng.choice(['rows', 'named', 'ratio'])}"
                for _ in range(rng.choice([1, 1, 2]))
            ]
            query: dict[str, Any] = {"measures": list(dict.fromkeys(measures))}
            blocks = tables.reaches.blocks(measures)
            assert blocks and _compiles(workspace, query)
            fields = [f"{t}.word" for t in rng.sample(list(tables), rng.choice([1, 1, 2]))]
            tests = [{"field": ref, "op": "eq", "values": ["x"]} for ref in fields]
            condition = tests[0] if len(tests) == 1 else {"or": [tests, tests[:1]]}
            related = tables.related(blocks, fields)
            assert related == _compiles(workspace, {**query, "filters": [condition]}), (
                f"{measures} filtered by {fields}: {workspace.relationships}"
            )
            answers[related] += 1
    assert min(answers.values()) > 300  # both answers were tried, many times


def test_what_the_model_relates() -> None:
    def related(measure: str, *fields: str) -> bool:
        return TABLES.related(TABLES.reaches.blocks([measure]), fields)

    assert related("gifts.rows", "gifts.fund") and related("gifts.rows", "donors.tier")
    assert related("gifts.rows", "countries.name")  # three steps
    assert not related("gifts.rows", "staff.name")  # two ways there, as short as each other
    assert not related("donors.rows", "gifts.fund")  # filters go from the one side to the many
    assert related("donors.rows", "notes.author")  # unless the relationship says both
    assert not related("gifts.rows", "pledges.state") and not related("gifts.rows", "alone.word")
    assert related("gifts.per_pledge", "gifts.fund")  # reaches one of its two tables
    assert related("gifts.referred", "donors.tier")  # by the relationship the measure names
    # A hierarchy is one condition: every level must reach, and be joined.
    assert related("gifts.rows", "countries.name", "regions.state")
    assert not related("gifts.rows", "countries.name", "staff.name")
    assert not related("donors.rows", "notes.author", "donors.tier")
    assert not related("gifts.rows", "gifts.nope") and not related("gifts.rows")
    # A path never goes through a restricted table, but may end at one.
    closed = tables_from(MODELS, RELATIONSHIPS, ("regions",))
    blocks = closed.reaches.blocks(["gifts.rows"])
    assert closed.related(blocks, ["regions.state"])
    assert not closed.related(blocks, ["countries.name"])


# ---- what a slicer selects -----------------------------------------------------------

FY = {"field": "gifts.day", "grain": "fiscal_year"}
QUARTER = {"field": "gifts.day", "grain": "fiscal_quarter"}
MONTH = {"field": "gifts.day", "grain": "month"}


def days(field: str, start: str, end: str) -> dict[str, Any]:
    return {"field": field, "op": "in_range", "range": {"from": start, "to": end}}


def one_of(field: str, *values: Any) -> dict[str, Any]:
    return {"field": field, "op": "in", "values": list(values)}


def blank(field: str) -> dict[str, Any]:
    return {"field": field, "op": "is_null"}


PLACE = ["countries.name", "regions.state"]


@pytest.mark.parametrize(
    ("field", "kind", "selected", "expected"),
    [
        # Values. Nothing, everything, and what cannot be a selection of it filter nothing.
        ("donors.tier", "list", ["Major"], [one_of("donors.tier", "Major")]),
        ("donors.tier", "tiles", ["a", "b", "a"], [one_of("donors.tier", "a", "b")]),
        ("donors.tier", "dropdown", [], []),
        ("donors.tier", "list", None, []),
        ("donors.tier", "list", "all", []),
        ("donors.tier", "list", {"from": "2026-01-01"}, []),
        ("donors.tier", "list", [["a"], {"b": 1}], []),
        # The blank value, alone and with others.
        ("donors.tier", "list", [None], [blank("donors.tier")]),
        ("donors.tier", "list", ["a", None],
         [{"or": [[one_of("donors.tier", "a")], [blank("donors.tier")]]}]),
        # Values that the field cannot have are passed over (a link made before it changed).
        ("gifts.amount", "list", [5, "x", 7.5, True, float("nan")], [one_of("gifts.amount", 5, 7.5)]),
        ("gifts.online", "tiles", [True, "true"], [one_of("gifts.online", True)]),
        # A date shown by period: named by its first day, and joined when they touch.
        (FY, "list", ["2025-07-01"], [days("gifts.day", "2025-07-01", "2026-06-30")]),
        (FY, "dropdown", ["2025-07-01", "2024-07-01"], [days("gifts.day", "2024-07-01", "2026-06-30")]),
        (MONTH, "tiles", ["2026-01-01", "2026-03-01"],
         [{"or": [[days("gifts.day", "2026-01-01", "2026-01-31")],
                  [days("gifts.day", "2026-03-01", "2026-03-31")]]}]),
        (MONTH, "list", ["2026-02-01T00:00:00", "nonsense", None],
         [{"or": [[days("gifts.day", "2026-02-01", "2026-02-28")], [blank("gifts.day")]]}]),
        # All but some, after Select all. A blank is not one of them, so it stays.
        ("donors.tier", "list", {"except": ["a", "b"]},
         [{"or": [[{"field": "donors.tier", "op": "not_in", "values": ["a", "b"]}], [blank("donors.tier")]]}]),
        ("donors.tier", "tiles", {"except": [None]}, [{"field": "donors.tier", "op": "is_not_null"}]),
        ("gifts.amount", "dropdown", {"except": [5, "x", None]},
         [{"or": [[{"field": "gifts.amount", "op": "not_in", "values": [5]}], [blank("gifts.amount")]]},
          {"field": "gifts.amount", "op": "is_not_null"}]),
        (FY, "list", {"except": ["2025-07-01", "2024-07-01"]},
         [{"or": [[{"field": "gifts.day", "op": "in_range", "range": {"to": "2024-06-30"}}],
                  [{"field": "gifts.day", "op": "in_range", "range": {"from": "2026-07-01"}}],
                  [blank("gifts.day")]]}]),
        (PLACE, "hierarchy", {"except": [["Australia", "VIC"], ["Japan"]]},
         [{"or": [[{"field": "countries.name", "op": "not_in", "values": ["Australia"]}], [blank("countries.name")],
                  [{"field": "regions.state", "op": "not_in", "values": ["VIC"]}], [blank("regions.state")]]},
          {"or": [[{"field": "countries.name", "op": "not_in", "values": ["Japan"]}], [blank("countries.name")]]}]),
        *[("donors.tier", "list", {"except": nothing}, []) for nothing in ([], None, "a", [["a"]])],
        # A number between two others, or beyond one.
        ("gifts.amount", "between", {"min": 5, "max": 10},
         [{"field": "gifts.amount", "op": "between", "values": [5, 10]}]),
        ("gifts.amount", "between", {"min": 5}, [{"field": "gifts.amount", "op": "gte", "values": [5]}]),
        ("gifts.amount", "between", {"min": None, "max": 10},
         [{"field": "gifts.amount", "op": "lte", "values": [10]}]),
        ("gifts.amount", "between", {"min": 5, "max": 5},
         [{"field": "gifts.amount", "op": "between", "values": [5, 5]}]),
        ("gifts.amount", "between", {"min": 10, "max": 5}, []),
        ("gifts.amount", "between", {"min": "x", "max": True}, []),
        ("gifts.amount", "between", [5], []),
        # Days. An end that is not filled in yet is open.
        ("gifts.day", "date", {"from": "2026-01-01", "to": "2026-01-31"},
         [days("gifts.day", "2026-01-01", "2026-01-31")]),
        ("gifts.day", "date", {"from": "2026-01-01", "to": ""},
         [{"field": "gifts.day", "op": "in_range", "range": {"from": "2026-01-01"}}]),
        ("gifts.day", "date", {}, []),
        ("gifts.day", "date", ["2026-01-01"], []),
        # A hierarchy: paths from the top level. Values below one parent go together.
        (PLACE, "hierarchy", [["Australia"]], [one_of("countries.name", "Australia")]),
        (PLACE, "hierarchy", [["Australia", "VIC"], ["Australia", "NSW"]],
         [one_of("countries.name", "Australia"), one_of("regions.state", "VIC", "NSW")]),
        (PLACE, "hierarchy", [["Australia", "VIC"], ["Japan"], ["Fiji"]],
         [{"or": [[one_of("countries.name", "Australia"), one_of("regions.state", "VIC")],
                  [one_of("countries.name", "Japan", "Fiji")]]}]),
        (PLACE, "hierarchy", [[None, "VIC"]], [blank("countries.name"), one_of("regions.state", "VIC")]),
        (PLACE, "hierarchy", [["a", "b", "c"], [], "x", ["ok"]], [one_of("countries.name", "ok")]),
        # A date hierarchy: the days that all of a path's periods have.
        ([FY, QUARTER, MONTH], "hierarchy", [["2025-07-01", "2025-10-01"]],
         [days("gifts.day", "2025-10-01", "2025-12-31")]),
        ([FY, QUARTER, MONTH], "hierarchy",
         [["2025-07-01", "2025-10-01", "2025-12-01"], ["2025-07-01", "2026-01-01"]],
         [days("gifts.day", "2025-12-01", "2026-03-31")]),
        ([FY, QUARTER], "hierarchy", [["2024-07-01", "2026-01-01"]], []),  # not in that year
        (["donors.tier", FY], "hierarchy", [["Major", "2025-07-01"], ["Minor", "2025-07-01"]],
         [one_of("donors.tier", "Major", "Minor"), days("gifts.day", "2025-07-01", "2026-06-30")]),
        (["donors.tier", FY], "hierarchy", [["Major", "2025-07-01"], ["Minor", "2024-07-01"]],
         [{"or": [[one_of("donors.tier", "Major"), days("gifts.day", "2025-07-01", "2026-06-30")],
                  [one_of("donors.tier", "Minor"), days("gifts.day", "2024-07-01", "2025-06-30")]]}]),
    ],
)  # fmt: skip
def test_selections_as_conditions(field: Any, kind: str, selected: Any, expected: Any) -> None:
    assert slicers.conditions(slicer("s", field, kind), selected, TABLES, AU) == expected


@pytest.mark.parametrize(
    ("mode", "selected", "expected"),
    [
        ("relative", {"relative": "last_7_days"}, {"relative": "last_7_days"}),
        ("relative", {"relative": "all_time"}, None),
        ("before", {"to": "2026-01-31"}, {"to": "2026-01-31"}),
        ("after", {"from": "2026-01-01"}, {"from": "2026-01-01"}),
        # A link from before the slicer's mode was changed: what it no longer shows does
        # not filter, where nobody could see it.
        ("between", {"relative": "last_7_days"}, None),
        ("relative", {"from": "2026-01-01", "to": "2026-01-31"}, None),
        ("before", {"from": "2026-01-01", "to": "2026-01-31"}, {"to": "2026-01-31"}),
        ("after", {"to": "2026-01-31"}, None),
        # What no query would take filters nothing either, and breaks no visual.
        ("relative", {"relative": "last_week_of_never"}, None),
        ("relative", {"relative": 7}, None),
        ("between", {"from": "2026-02-30", "to": "2026-03-01"}, {"to": "2026-03-01"}),
        ("between", {"from": 20260101, "to": ["2026-03-01"]}, None),
        ("between", {"from": "2026-03-01", "to": "2026-01-01"}, None),
    ],
)
def test_a_date_slicer_filters_by_what_its_mode_shows(
    mode: str, selected: Any, expected: Any
) -> None:
    made = slicer("s", "gifts.day", "date", dateMode=mode)
    found = slicers.conditions(made, selected, TABLES, AU)
    assert found == (
        [] if expected is None else [{"field": "gifts.day", "op": "in_range", "range": expected}]
    )


def test_the_conditions_of_many_selections_are_valid_queries_up_to_a_limit() -> None:
    chosen = [[f"c{n}", f"s{n}"] for n in range(200)]
    found = slicers.conditions(slicer("s", PLACE, "hierarchy"), chosen, TABLES, AU)
    validator = semantic.schema_validator(SPEC_DIR, "semantic-query.schema.json")
    query = {"measures": ["gifts.rows"], "filters": found}
    assert semantic.schema_problems(validator, query) == [] and len(found[0]["or"]) == 200
    but = slicers.conditions(slicer("s", PLACE, "hierarchy"), {"except": chosen[:100]}, TABLES, AU)
    query = {"measures": ["gifts.rows"], "filters": but}
    assert semantic.schema_problems(validator, query) == [] and len(but) == 100
    for too_many in ([*chosen, ["a", "b"]], {"except": chosen[:101]}):
        with pytest.raises(ApiError) as info:
            slicers.conditions(slicer("s", PLACE, "hierarchy"), too_many, TABLES, AU)
        assert (info.value.status, info.value.code) == (422, "too_many_selections")
    # However long a list is, all but a few of it is one condition.
    many = slicers.conditions(
        slicer("s", "donors.tier"), {"except": [f"t{n}" for n in range(900)]}, TABLES, AU
    )
    query = {"measures": ["gifts.rows"], "filters": many}
    assert semantic.schema_problems(validator, query) == [] and len(many) == 1


def test_a_default_holds_until_something_or_nothing_is_chosen() -> None:
    spec = dashboard(slicer("s", "donors.tier", default=["Major"]), kpi("k", "gifts.rows"))
    assert filters_on(spec, "k", {}) == [one_of("donors.tier", "Major")]
    assert filters_on(spec, "k", {"slicers": {"s": ["Minor"]}}) == [one_of("donors.tier", "Minor")]
    for cleared in (None, [], "all"):
        assert filters_on(spec, "k", {"slicers": {"s": cleared}}) == []


def test_a_link_can_carry_anything_without_breaking_the_page() -> None:
    spec = dashboard(
        slicer("s", "donors.tier"), kpi("k", "gifts.rows"), bar("b", "gifts.fund", "gifts.rows")
    )
    for state in (None, [], "x", {"slicers": 3, "filters": ["s"], "cross": "y", "grains": None},
                  {"cross": [1, {"field": 3, "values": []}, {"field": "gifts.fund", "values": "x"}]}):  # fmt: skip
        tidy = interactions.view_state(state)
        assert tidy == {"filters": {}, "slicers": {}, "grains": {}, "cross": []}
        assert filters_on(spec, "k", tidy) == []
    cross = [{"field": "gifts.fund", "values": ["a"], "source": "b"}]
    assert interactions.view_state({"cross": cross, "slicers": {"s": [1]}}) == {
        "filters": {}, "slicers": {"s": [1]}, "grains": {}, "cross": cross,
    }  # fmt: skip


# ---- scope, shared selections, Edit interactions -------------------------------------


def test_scope_one_page_some_or_all() -> None:
    pages = [{"id": p, "title": p} for p in ("one", "two", "three")]
    visuals = [kpi(f"k_{p}", "gifts.rows", page=p) for p in ("one", "two", "three")]

    def filtered(**options: Any) -> list[str]:
        spec = dashboard(slicer("s", "donors.tier", page="one", **options), *visuals, pages=pages)
        assert problems(spec) == {}
        state = {"slicers": {"s": ["Major"]}}
        return [i["id"] for i in visuals if filters_on(spec, i["id"], state)]

    assert filtered() == filtered(scope="page") == ["k_one"]
    assert filtered(scope="dashboard") == ["k_one", "k_two", "k_three"]
    assert filtered(scope={"pages": ["two", "three"]}) == ["k_two", "k_three"]


def test_a_selection_in_a_visual_filters_its_own_page_and_no_slicer() -> None:
    pages = [{"id": "one", "title": "One"}, {"id": "two", "title": "Two"}]
    spec = dashboard(
        bar("b", "gifts.fund", "gifts.rows", page="one"),
        kpi("near", "gifts.total", page="one"),
        kpi("far", "gifts.total", page="two"),
        kpi("other", "pledges.rows", page="one"),
        slicer("s", "gifts.fund", page="one"),
        pages=pages,
    )
    clicked = {"cross": [{"field": "gifts.fund", "values": ["Arts"], "source": "b"}]}
    assert filters_on(spec, "near", clicked) == [one_of("gifts.fund", "Arts")]
    assert [filters_on(spec, i, clicked) for i in ("b", "far", "other", "s")] == [[], [], [], []]
    # A link whose source is gone still filters what its field reaches.
    gone = {"cross": [{"field": "gifts.fund", "values": ["Arts"], "source": "deleted"}]}
    assert filters_on(spec, "far", gone) == [one_of("gifts.fund", "Arts")]
    off = {**spec, "interactions": {"crossFilter": False}}
    assert filters_on(off, "near", clicked) == []


def test_slicers_of_a_sync_group_share_one_selection() -> None:
    pages = [{"id": "one", "title": "One"}, {"id": "two", "title": "Two"}]
    spec = dashboard(
        slicer("s1", "donors.tier", page="one", syncGroup="tier", default=["Major"], scope="dashboard"),
        slicer("s2", "donors.tier", "dropdown", page="two", syncGroup="tier"),
        kpi("k1", "gifts.rows", page="one"),
        kpi("k2", "gifts.rows", page="two"),
        pages=pages,
    )  # fmt: skip
    assert problems(spec) == {}
    for target in ("k1", "k2"):  # k2 is in the scope of both, and filtered once
        assert filters_on(spec, target, {}) == [one_of("donors.tier", "Major")]
        chosen = {"slicers": {"tier": ["Minor"]}}
        assert filters_on(spec, target, chosen) == [one_of("donors.tier", "Minor")]
        assert filters_on(spec, target, {"slicers": {"tier": None}}) == []
    # They do not narrow each other's values.
    assert filters_on(spec, "s1", {}) == filters_on(spec, "s2", {}) == []


def test_slicers_narrow_the_values_of_other_slicers() -> None:
    spec = dashboard(
        slicer("state", "regions.state"),
        slicer("tier", "donors.tier"),
        slicer("fund", "gifts.fund"),
        filters=[{"id": "f", "type": "multiSelect", "field": "countries.name"}],
    )
    state = {"slicers": {"state": ["VIC"], "fund": ["Arts"]}, "filters": {"f": ["Australia"]}}
    assert filters_on(spec, "tier", state) == [
        one_of("countries.name", "Australia"), one_of("regions.state", "VIC"),
    ]  # fmt: skip
    # Filters do not go from the many side to the one, so a fund leaves every state there.
    assert filters_on(spec, "state", state) == [one_of("countries.name", "Australia")]
    alone = {**spec, "interactions": {"matrix": {"state": {"tier": "none"}}}}
    assert filters_on(alone, "tier", state) == [one_of("countries.name", "Australia")]


def test_edit_interactions_filter_highlight_or_none() -> None:
    spec = dashboard(
        slicer("s", "donors.tier"),
        bar("b", "gifts.fund", "gifts.rows"),
        kpi("k", "gifts.rows"),
        item("p", "pie", {"category": ["donors.tier"], "value": ["gifts.total"]}),
        interactions={
            "crossFilter": True,
            "matrix": {
                "s": {"k": "none", "b": "highlight"},
                "b": {"p": "highlight", "k": "filter"},
            },
        },
    )
    assert problems(spec) == {}
    major, arts = one_of("donors.tier", "Major"), one_of("gifts.fund", "Arts")
    state = {
        "slicers": {"s": ["Major"]},
        "cross": [{"field": "gifts.fund", "values": ["Arts"], "source": "b"}],
    }
    assert filters_on(spec, "k", state) == [arts]  # none for the slicer, filter for the bar
    assert filters_on(spec, "b", state) == ([], [major])
    assert filters_on(spec, "p", state) == ([major], [arts])
    # A visual that cannot draw a highlight is filtered (a slicer's values too).
    target = next(i for i in spec["items"] if i["id"] == "b")
    assert interactions.applied(spec, target, TABLES, state, AU).filters == [major]

    def queries(item_id: str) -> Any:
        found = next(i for i in spec["items"] if i["id"] == item_id)
        manifest = MANIFESTS[found["visual"]]
        return specs.item_queries(spec, found, manifest, TABLES, state, calendar=AU)

    shown, part = queries("b")
    assert shown == {"dimensions": ["gifts.fund"], "measures": ["gifts.rows"], "limit": 1000}
    assert part == {**shown, "filters": [major], "limit": 10_000}
    assert queries("k")[1] is None


def test_when_slicers_that_share_a_selection_disagree_filtering_wins() -> None:
    spec = dashboard(
        slicer("s1", "donors.tier", syncGroup="tier"),
        slicer("s2", "donors.tier", syncGroup="tier"),
        bar("b", "gifts.fund", "gifts.rows"),
        kpi("k", "gifts.rows"),
        interactions={"matrix": {"s1": {"b": "highlight", "k": "none"}}},
    )
    state = {"slicers": {"tier": ["Major"]}}
    assert filters_on(spec, "b", state) == [one_of("donors.tier", "Major")]
    assert filters_on(spec, "k", state) == [one_of("donors.tier", "Major")]


def test_a_filter_of_the_bar_reaches_its_targets_or_everything_related() -> None:
    control = {"id": "f", "type": "dateRange", "field": "days.date",
               "default": {"relative": "this_fiscal_year"}}  # fmt: skip
    spec = dashboard(
        kpi("g", "gifts.rows"), kpi("p", "pledges.rows"), kpi("d", "donors.rows"),
        kpi("r", "gifts.per_pledge"), filters=[control],
    )  # fmt: skip
    period = {"field": "days.date", "op": "in_range", "range": {"relative": "this_fiscal_year"}}
    assert [filters_on(spec, i, {}) for i in "gprd"] == [[period], [period], [period], []]
    listed = {**spec, "filters": [{**control, "targets": ["p", "d"]}]}
    assert [filters_on(listed, i, {}) for i in "gprd"] == [[], [period], [], []]
    # The ends of a custom range that are not filled in yet do not filter.
    empty = {"filters": {"f": {"from": "", "to": ""}}}
    assert filters_on(spec, "g", empty) == []


# ---- items without a dataset ---------------------------------------------------------


def test_an_item_reads_the_tables_of_its_measures_or_the_one_that_reaches_its_fields() -> None:
    both = item("t", "table", {"columns": ["donors.tier", "gifts.total", "pledges.promised"]})
    listing = item("l", "table", {"columns": ["regions.state", "donors.tier"]})
    assert problems(dashboard(both, listing)) == {}
    query = specs.item_query(
        dashboard(both), both, MANIFESTS["table"], TABLES, {"slicers": {}}, calendar=AU
    )
    assert query == {
        "dimensions": ["donors.tier"],
        "measures": ["gifts.total", "pledges.promised"],
        "limit": 1000,
    }
    # A field must suit every table whose measures the item shows.
    wrong = item("t", "table", {"columns": ["gifts.fund", "gifts.total", "pledges.promised"]})
    found = problems(dashboard(wrong))
    assert "'gifts' and 'pledges' can use" in found["/items/0/bindings/columns/0"]
    apart = item("t", "table", {"columns": ["gifts.fund", "pledges.state"]})
    message = problems(dashboard(apart))["/items/0"]
    assert "none of these tables reaches the others" in message and "'gifts', 'pledges'" in message
    # The fixed filters of an item may be alternatives.
    either = {"or": [[one_of("gifts.fund", "Arts")], [one_of("donors.tier", "Major")]]}
    fixed = kpi("k", "gifts.rows", filters=[either, {"field": "gifts.total", "op": "gt", "values": [5]}])  # fmt: skip
    assert problems(dashboard(fixed)) == {}
    fixed["filters"][0]["or"][1] = [{"field": "gifts.total", "op": "gt", "values": [5]}]
    fixed["filters"].append({"or": [[one_of("pledges.state", "open")]]})
    found = problems(dashboard(fixed))
    assert "filter on dimensions only" in found["/items/0/filters/0/or/1/0/field"]
    assert "not a field that 'gifts' can use" in found["/items/0/filters/2/or/0/0/field"]


def test_a_spec_reads_every_table_it_names_even_to_filter_by() -> None:
    """A filter on a field tells something about it, so its table counts as read: access
    to restricted datasets is checked against this list."""
    spec = dashboard(
        kpi("k", "gifts.rows", filters=[one_of("countries.name", "x")], segments=["events.big"]),
        kpi("m", "pledges.rows", filters=[{"or": [[one_of("notes.author", "x")], []]}]),
        slicer("s", ["donors.tier", "staff.name"], "hierarchy", filters=[one_of("days.date", "x")]),
        filters=[{"id": "f", "type": "select", "field": "regions.state"}],
    )
    assert specs.spec_datasets(spec) == {
        "gifts", "pledges", "countries", "events", "notes", "donors", "staff", "days", "regions",
    }  # fmt: skip
    # Selections are limited to the fields it shows, which the fixed filters are not.
    assert "countries.name" not in specs.spec_fields(spec)
    broken = {
        "items": [3, {"bindings": 4, "filters": 5}, {"bindings": {"x": [None]}}],
        "filters": 6,
    }
    assert specs.spec_datasets(broken) == set() == specs.spec_fields(broken)


# ---- a KPI compared with the period before -------------------------------------------


def test_a_comparison_moves_every_range_on_the_first_dated_field() -> None:
    bar_filter = days("gifts.day", "2025-07-01", "2026-06-30")
    picked = days("gifts.day", "2026-01-01", "2026-12-31")
    other = days("donors.joined", "2020-01-01", "2020-12-31")
    query = {"filters": [bar_filter, other, picked]}
    found = specs.comparison_query(query, "previous_year", AU, TODAY)
    assert found == (
        {"filters": [days("gifts.day", "2025-01-01", "2025-06-30"), other]},
        {"from": "2025-01-01", "to": "2025-06-30"},
    )
    apart = {"filters": [bar_filter, days("gifts.day", "2027-01-01", "2027-02-01")]}
    assert specs.comparison_query(apart, "previous_period", AU, TODAY) is None
    half = {"filters": [{"field": "d", "op": "in_range", "range": {"from": "2026-01-01"}},
                        {"field": "d", "op": "in_range", "range": {"to": "2026-01-31"}}]}  # fmt: skip
    assert specs.comparison_query(half, "previous_period", AU, TODAY)[1] == {  # type: ignore[index]
        "from": "2025-12-01", "to": "2025-12-31",
    }  # fmt: skip
    # Separate months picked beside a range are not one run of days, so there is no one
    # period before them. (Left where they are, they would empty the comparison.)
    january, march = (
        days("gifts.day", "2026-01-01", "2026-01-31"),
        days("gifts.day", "2026-03-01", "2026-03-31"),
    )
    months = {"filters": [bar_filter, {"or": [[january], [march]]}]}
    within = {
        "filters": [
            {"or": [[one_of("gifts.fund", "Arts")], [one_of("gifts.fund", "Law"), march]]},
            bar_filter,
        ]
    }
    for mixed in (months, within):
        assert specs.comparison_query(mixed, "previous_year", AU, TODAY) is None
    elsewhere = {"or": [[other], [blank("donors.joined")]]}
    found = specs.comparison_query({"filters": [bar_filter, elsewhere]}, "previous_year", AU, TODAY)
    assert found is not None
    assert found[0]["filters"] == [days("gifts.day", "2024-07-01", "2025-06-30"), elsewhere]
    dawn = {"filters": [days("gifts.day", "0001-01-01", "0001-12-31")]}
    for mode in ("previous_year", "previous_period"):
        assert specs.comparison_query(dawn, mode, AU, TODAY) is None


# ---- dashboards saved before V4 ------------------------------------------------------


def v1_spec(*items: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {**dashboard(*items, **extra), "specVersion": 1}


def upgraded(spec: Any, tables: Tables = TABLES) -> tuple[Any, list[Any]]:
    return upgrades.upgrade(spec, MANIFESTS, lambda: tables, lambda _: True)


def _two_steps(tables: Tables, dataset: str, ref: str) -> bool:
    """v1's rule, written out: the item's own table, or one it reaches in one active
    many-to-one step, or in two by only one way, never through a restricted table."""
    table = ref.partition(".")[0]
    if tables.dimension(ref) is None:
        return False
    active = [r for r in tables.relationships if r.active and r.from_table != r.to_table]
    one = {r.to_table for r in active if r.from_table == dataset} - {dataset}
    ways = {r.from_table for r in active if r.to_table == table} & (one - tables.restricted)
    return table == dataset or table in one or len(ways) == 1


def _v1_filters(
    spec: Mapping[str, Any], target: Mapping[str, Any], state: Mapping[str, Any], tables: Tables
) -> list[dict[str, Any]]:
    """The filters v1 put on an item's query (as `item_query` did before V4)."""
    found = []
    for control in spec["filters"]:
        if "targets" in control and target["id"] not in control["targets"]:
            continue
        if _two_steps(tables, target["dataset"], control["field"]):
            found.append(one_of(control["field"], *state["filters"][control["id"]]))
    if spec["interactions"]["crossFilter"]:
        for cross in state["cross"]:
            if cross["source"] != target["id"] and _two_steps(
                tables, target["dataset"], cross["field"]
            ):
                found.append(one_of(cross["field"], *cross["values"]))
    return found


def test_old_dashboards_ask_the_same_queries_after_the_upgrade() -> None:
    """On models made at random: whatever is filtered and clicked, each item gets the
    filters it got before, unless the query they were in is refused now (reported)."""
    rng = random.Random(4)
    tried = {"same": 0, "targets": 0, "none": 0, "refused": 0}
    for _ in range(300):
        workspace, tables = _random_model(rng)
        names = list(tables)
        items = [
            bar(f"i{n}", f"{table}.word", f"{table}.rows", dataset=table)
            for n, table in enumerate(rng.choices(names, k=4))
        ]
        controls = [
            {"id": f"f{n}", "type": "multiSelect", "field": f"{rng.choice(names)}.word",
             **({"targets": ["i0", "i2"]} if rng.random() < 0.3 else {})}
            for n in range(2)
        ]  # fmt: skip
        old = v1_spec(*items, filters=controls)
        before = copy.deepcopy(old)
        new, notes = upgraded(old, tables)
        assert old == before  # what is stored is never changed
        assert problems(new, tables) == {} and upgraded(new, tables) == (new, [])
        assert [i for i in new["items"]] == items
        tried["targets"] += sum("targets" in c for c in new["filters"])
        tried["none"] += len((new["interactions"].get("matrix") or {}).items())
        source = rng.choice(items)
        state = {
            "filters": {"f0": ["a"], "f1": ["b"]},
            "cross": [
                {"field": f"{source['dataset']}.word", "values": ["c"], "source": source["id"]}
            ],
        }
        for target in items:
            wanted = _v1_filters(old, target, state, tables)
            got = filters_on(new, target["id"], state, tables)
            asked = {"dataset": target["dataset"], "measures": [f"{target['dataset']}.rows"]}
            if got == wanted:
                tried["same"] += 1
                continue
            assert not _compiles(workspace, {**asked, "filters": wanted})
            assert notes or state["cross"][0]["field"] in {f["field"] for f in wanted}
            tried["refused"] += 1
    assert min(tried.values()) > 20, tried


def test_the_upgrade_writes_down_what_v1_did() -> None:
    items = [
        bar("gifts", "countries.name", "gifts.rows", dataset="gifts"),
        bar("donors", "donors.tier", "donors.rows", dataset="donors"),
        item("words", "text", {}, config={"markdown": "x"}),
    ]
    del items[2]["bindings"]
    controls = [
        {"id": "country", "type": "select", "field": "countries.name"},
        {"id": "state", "type": "select", "field": "regions.state"},
        {"id": "fund", "type": "select", "field": "gifts.fund"},
    ]
    new, notes = upgraded(v1_spec(*items, filters=controls))
    assert new["specVersion"] == 2 and problems(new) == {}
    # countries is three steps from gifts, further than v1 went, and two from donors.
    assert [c.get("targets") for c in new["filters"]] == [["donors"], None, None]
    # A country clicked in the first chart reached donors; a tier clicked reaches both.
    assert "matrix" not in new["interactions"] and notes == []
    far = [
        bar("by_country", "countries.name", "countries.rows", dataset="countries"),
        bar("by_fund", "gifts.fund", "gifts.rows", dataset="gifts"),
    ]
    new, notes = upgraded(v1_spec(*far))
    assert new["interactions"] == {
        "crossFilter": True,
        "matrix": {"by_country": {"by_fund": "none"}},
    }
    assert notes == [] and problems(new) == {}
    # Nothing is written when selections are off.
    off = v1_spec(*far, interactions={"crossFilter": False})
    assert upgraded(off) == ({**off, "specVersion": 2}, [])


def test_the_upgrade_reports_what_it_cannot_write_down() -> None:
    # Two fields to click in one visual, of which v1 sent only one on.
    grid = item("grid", "table", {"columns": ["donors.tier", "countries.name", "donors.rows"]},
                dataset="donors", title="Donors")  # fmt: skip
    new, [note] = upgraded(v1_spec(grid, kpi("k", "gifts.rows", dataset="gifts")))
    assert "matrix" not in new["interactions"]
    assert note["path"] == "/items/0" and "'countries.name' in 'Donors' now also" in note["message"]
    # A filter that the model no longer relates: v1's query for it would be refused now.
    twice = {
        **RELATIONSHIPS,
        "gifts__donors_2": {**RELATIONSHIPS["gifts__donors_2"], "active": True},
    }
    tier = {"id": "f", "type": "select", "field": "donors.tier", "label": "Tier"}
    spec = v1_spec(kpi("k", "gifts.rows", dataset="gifts"), filters=[tier])
    new, [note] = upgraded(spec, tables_from(MODELS, twice))
    assert new["filters"] == [tier] and note["path"] == "/filters/0"
    assert "'Tier' no longer filters k" in note["message"]


def test_what_is_not_an_old_dashboard_is_left_alone() -> None:
    def never() -> Tables:
        raise AssertionError("the model is not needed")

    def up(spec: Any, sound: Callable[[Any], bool] = lambda _: True) -> Any:
        return upgrades.upgrade(spec, MANIFESTS, never, sound)

    current = dashboard(kpi("k", "gifts.rows"))
    assert up(current) == (current, [])
    for odd in (None, [], "x", {}, {"specVersion": 3}):
        assert up(odd) == (odd, [])
    # Written for V4 under the old number (an agent's habit): only the number changes.
    for extra in ({"pages": [{"id": "p", "title": "P"}]}, {"interactions": {"matrix": {}}}):
        spec = {**current, **extra, "specVersion": 1}
        assert up(spec) == ({**spec, "specVersion": 2}, [])
    sliced = v1_spec(slicer("s", "donors.tier"), filters=[{"id": "f"}])
    assert up(sliced) == ({**sliced, "specVersion": 2}, [])
    # One with mistakes gets its number, and the checks say what is wrong.
    wrong = v1_spec(filters=[{"id": "f"}])
    assert up(wrong, lambda _: False) == ({**wrong, "specVersion": 2}, [])


def test_the_demo_dashboard_reaches_the_same_items() -> None:
    parsed = {name: semantic.parse_model(name, d) for name, d in demo.MODELS.items()}
    tables = Tables(parsed)
    old = {**demo.dashboard_spec(), "specVersion": 1}
    assert upgraded(old, tables) == ({**old, "specVersion": 2}, [])
    for target in old["items"]:
        assert {interactions.reaction(old, s["id"], target["id"]) for s in old["items"]} == {
            "filter"
        }


# ---- checks, each at its path --------------------------------------------------------


def test_pages_are_checked() -> None:
    page = {"id": "one", "title": "One"}
    spec = dashboard(kpi("k", "gifts.rows", page="two"), kpi("m", "gifts.rows"), pages=[page, page])
    found = problems(spec)
    assert "already used at /pages/0" in found["/pages/1/id"]
    assert "no page with the id 'two'" in found["/items/0/page"]
    assert "Say which page" in found["/items/1"]
    assert (
        "has no `pages`" in problems(dashboard(kpi("k", "gifts.rows", page="one")))["/items/0/page"]
    )
    shared = dashboard(kpi("one", "gifts.rows", page="one"), pages=[page])
    assert "already used at /pages/0" in problems(shared)["/items/0/id"]
    assert "/pages" in problems(dashboard(pages=[]))


@pytest.mark.parametrize(
    ("made", "path", "message"),
    [
        (slicer("s", "gifts.total"), "/bindings/field/0", "is a measure"),
        (slicer("s", "donors.teir"), "/bindings/field/0", "Did you mean 'donors.tier'"),
        (slicer("s", "donors.tier", "between"), "/bindings/field/0", "needs a number. Use a list"),
        (slicer("s", "gifts.day", "between"), "/bindings/field/0", "Use a date slicer"),
        (slicer("s", "donors.tier", "date"), "/bindings/field/0", "needs a date field"),
        (slicer("s", FY, "date"), "/bindings/field/0/grain", "has no grain"),
        (slicer("s", "gifts.day"), "/bindings/field/0", "Give it a grain"),
        (slicer("s", {"field": "donors.tier", "grain": "month"}), "/bindings/field/0/grain", "Only a time"),
        (slicer("s", {"field": "donors.joined", "grain": "week"}), "/bindings/field/0/grain", "allows: month, year"),
        (slicer("s", {"field": "donors.tier", "axis": "right"}), "/bindings/field/0/axis", "Remove `axis`"),
        (slicer("s", ["donors.tier", "regions.state"]), "/bindings/field", "exactly 1 field, but has 2"),
        (slicer("s", [], "hierarchy"), "/bindings/field", "1 to 6 fields, top level first"),
        (slicer("s", [MONTH, FY], "hierarchy"), "/bindings/field/1/grain", "longest period first"),
        (slicer("s", [FY, FY], "hierarchy"), "/bindings/field/1", "already a level"),
        (slicer("s", ["gifts.fund", "pledges.state"], "hierarchy"), "/bindings/field", "none of these tables reaches"),
        (item("s", "slicer", {"field": ["donors.tier"], "value": []}, slicer={"type": "list"}), "/bindings/value", "one role, `field`"),
        (slicer("s", "donors.tier", scope={"pages": ["x"]}), "/slicer/scope/pages/0", "has no `pages`"),
        (slicer("s", "donors.tier", scope="everything"), "/slicer/scope", '`scope` is "page", "dashboard"'),
        (slicer("s", "donors.tier", filters=[one_of("gifts.fund", "x")]), "/filters/0/field", "not a dimension that 'donors' can use"),
        (slicer("s", "gifts.fund", filters=[{"field": "gifts.total", "op": "gt", "values": [1]}]), "/filters/0/field", "not a dimension"),
        (slicer("s", "donors.tier", multi=False, default=["a", "b"]), "/slicer/default", "one value at a time"),
        (slicer("s", "gifts.amount", default=["a"]), "/slicer/default/0", "Expected a number"),
        (slicer("s", "gifts.online", default=["yes"]), "/slicer/default/0", "Expected true or false"),
        (slicer("s", FY, default=["2025-08-01"]), "/slicer/default/0", "by its first day: 2025-07-01"),
        (slicer("s", FY, default=["20250701"]), "/slicer/default/0", "by its first day, such as"),
        (slicer("s", FY, default=["FY26"]), "/slicer/default/0", "by its first day, such as"),
        (slicer("s", PLACE, "hierarchy", default=[["a", "b", "c"]]), "/slicer/default/0", "has 3 values, but the hierarchy has 2"),
        (slicer("s", [FY, MONTH], "hierarchy", default=[["2025-07-01", "2025-07-02"]]), "/slicer/default/0/1", "by its first day"),
        (slicer("s", "donors.tier", default="Major"), "/slicer/default", 'of a list slicer is an array of values, such as ["VIC"'),
        (slicer("s", "donors.tier", default={"except": []}), "/slicer/default", 'all but some: {"except"'),
        (slicer("s", "donors.tier", multi=False, default={"except": ["a"]}), "/slicer/default/except", "one value at a time"),
        (slicer("s", "gifts.amount", default={"except": [1, "a"]}), "/slicer/default/except/1", "Expected a number"),
        (slicer("s", PLACE, "hierarchy", default=["VIC"]), "/slicer/default", "an array of paths from the top level"),
        (slicer("s", PLACE, "hierarchy", default={"except": [["a", "b", "c"]]}), "/slicer/default/except/0", "has 3 values"),
        (slicer("s", "gifts.amount", "between", default=[1, 5]), "/slicer/default", 'is {"min": 0, "max": 500}'),
        (slicer("s", "gifts.day", "date", default={"since": "2025"}), "/slicer/default", 'is {"from": "2025-07-01"'),
        (slicer("s", "gifts.day", "date", default={"from": "20250701"}), "/slicer/default/from", "Expected a date such as"),
        (slicer("s", "gifts.amount", "between", default={"min": 5, "max": 1}), "/slicer/default", "`min` is greater"),
        (slicer("s", "gifts.day", "date", default={"relative": "this_year"}), "/slicer/default", "in between mode has a default such as"),
        (slicer("s", "gifts.day", "date", dateMode="relative", default={"from": "2025-01-01"}), "/slicer/default", "in relative mode"),
        (slicer("s", "gifts.day", "date", dateMode="after", default={"to": "2025-01-01"}), "/slicer/default", "in after mode"),
        (slicer("s", "gifts.day", "date", default={"from": "2025-02-01", "to": "2025-01-01"}), "/slicer/default", "`from` is after `to`"),
        ({**slicer("s", "donors.tier"), "config": {"a": 1}}, "/config", "A slicer has no `config`. Its options are in `slicer`"),
        ({**slicer("s", "donors.tier"), "dataset": "donors"}, "/dataset", "A slicer has no `dataset`"),
        ({**kpi("s", "gifts.rows"), "slicer": {"type": "list"}}, "/slicer", 'Only an item with "visual": "slicer"'),
        ({**kpi("s", "gifts.rows"), "visual": "slicr"}, "/visual", "scatter, slicer, table"),
    ],
)  # fmt: skip
def test_slicers_are_checked(made: dict[str, Any], path: str, message: str) -> None:
    found = problems(dashboard(made))
    assert list(found) == [f"/items/0{path}"], found
    assert message in found[f"/items/0{path}"]


def test_good_slicers_of_every_kind() -> None:
    pages = [{"id": "one", "title": "One"}, {"id": "two", "title": "Two"}]
    good = [
        slicer("a", "donors.tier", default=["Major", None], scope={"pages": ["one", "two"]}),
        slicer("b", FY, "dropdown", default=["2025-07-01"], sort="desc", search=True),
        slicer("c", "gifts.online", "tiles", multi=False, default=[True], orientation="vertical"),
        slicer("d", "gifts.amount", "between", default={"min": 0}),
        slicer("e", "gifts.day", "date", default={"from": "2025-07-01", "to": "2026-06-30"}),
        slicer("f", "gifts.day", "date", dateMode="relative", default={"relative": "last_90_days"}),
        slicer("g", "gifts.day", "date", dateMode="before", default={"to": "2026-06-30"}),
        slicer("h", [FY, QUARTER, MONTH], "hierarchy", default=[["2025-07-01", "2026-01-01"]]),
        slicer("i", [*PLACE, "donors.tier"], "hierarchy", scope="dashboard",
               filters=[one_of("countries.name", "Australia")]),
        slicer("j", "donors.tier", "dropdown", default={"except": ["Test", None]}),
        slicer("k", PLACE, "hierarchy", default={"except": [["Australia", "VIC"]]}),
    ]  # fmt: skip
    spec = dashboard(*[{**made, "page": "one"} for made in good], pages=pages)
    assert problems(spec) == {}


def test_shared_selections_are_checked() -> None:
    def found(first: dict[str, Any], second: dict[str, Any]) -> dict[str, str]:
        return problems(dashboard(first, second))

    share = {"syncGroup": "g"}
    tier = slicer("a", "donors.tier", **share)
    assert found(tier, slicer("b", "donors.tier", "tiles", **share)) == {}
    other = found(tier, slicer("b", "gifts.fund", **share))
    assert "need the same fields" in other["/items/1/slicer/syncGroup"]
    kinds = found(slicer("a", "gifts.day", "date", **share),
                  slicer("b", "gifts.day", "date", dateMode="after", **share))  # fmt: skip
    assert "also needs the same mode" in kinds["/items/1/slicer/syncGroup"]
    defaults = found(slicer("a", "donors.tier", default=["x"], **share),
                     slicer("b", "donors.tier", default=["y"], **share))  # fmt: skip
    assert "same default as 'a'" in defaults["/items/1/slicer/default"]
    named = found(slicer("g", "donors.tier"), slicer("b", "donors.tier", **share))
    assert "'g' is the id of another slicer" in named["/items/1/slicer/syncGroup"]


def test_the_matrix_is_checked() -> None:
    spec = dashboard(
        slicer("s", "donors.tier"), kpi("k", "gifts.rows"), bar("b", "gifts.fund", "gifts.rows"),
        interactions={"matrix": {
            "nope": {"k": "none"},
            "k": {"b": "none"},
            "s": {"gone": "none", "s": "none", "k": "highlight", "b": "highlight"},
        }},
    )  # fmt: skip
    found = problems(spec)
    assert set(found) == {
        f"/interactions/matrix/{p}" for p in ("nope", "k", "s/gone", "s/s", "s/k")
    }
    assert "does not filter other items" in found["/interactions/matrix/k"]
    assert "bar, combo, pie, table" in found["/interactions/matrix/k"]
    assert "cannot highlight" in found["/interactions/matrix/s/k"]
    assert "These visuals can: bar, pie" in found["/interactions/matrix/s/k"]


# ---- what reacts to what, and what to look at ----------------------------------------


def test_effects_for_the_editor() -> None:
    pages = [{"id": "one", "title": "One"}, {"id": "two", "title": "Two"}]
    spec = dashboard(
        slicer("s", "donors.tier", page="one", scope="dashboard", syncGroup="g"),
        slicer("s2", "donors.tier", page="two", syncGroup="g"),
        slicer("fund", "gifts.fund", page="one"),
        kpi("k", "gifts.rows", page="one"),
        kpi("r", "regions.rows", page="one"),
        bar("b", "gifts.fund", "gifts.rows", page="one"),
        item("words", "text", {}, page="one", config={"markdown": "x"}),
        kpi("far", "pledges.rows", page="two"),
        pages=pages,
        interactions={"crossFilter": True, "matrix": {"s": {"k": "none"}, "fund": {"b": "highlight"}}},
    )  # fmt: skip
    assert interactions.effects(spec, MANIFESTS, TABLES) == {
        # Filters go from donors to gifts, and not back up to regions.
        "s": {"fund": "filter", "k": "none", "r": "unrelated", "b": "filter", "far": "filter"},
        "s2": {"far": "filter"},
        "fund": {"s": "unrelated", "k": "filter", "r": "unrelated", "b": "highlight"},
        "b": {"k": "filter", "r": "unrelated"},
    }
    off = {**spec, "interactions": {"crossFilter": False}}
    assert list(interactions.effects(off, MANIFESTS, TABLES)) == ["s", "s2", "fund"]


def test_warnings_about_filters_that_filter_nothing() -> None:
    spec = dashboard(
        kpi("k", "gifts.rows"), kpi("d", "donors.rows"),
        slicer("lost", "alone.word"), slicer("fine", "donors.tier"),
        filters=[
            {"id": "f1", "type": "select", "field": "alone.word", "label": "Word"},
            {"id": "f2", "type": "select", "field": "gifts.fund", "targets": ["k", "d"]},
            {"id": "f3", "type": "select", "field": "gifts.fund"},
            {"id": "f4", "type": "select", "field": "gifts.fund", "label": "Gone", "targets": []},
        ],
    )  # fmt: skip
    assert problems(spec) == {}
    found = {w["path"]: w["message"] for w in checks.warnings(spec, MANIFESTS, TABLES)}
    assert set(found) == {"/filters/0", "/filters/1/targets", "/filters/3/targets", "/items/2"}
    assert "'Gone' applies to no visual" in found["/filters/3/targets"]
    assert "'Word' filters no visual" in found["/filters/0"]  # it only narrows a slicer
    assert "does not filter d" in found["/filters/1/targets"]
    assert "The slicer 'lost' filters no visual" in found["/items/2"]
    assert checks.warnings(dashboard(slicer("lost", "alone.word")), MANIFESTS, TABLES) == []


def test_relationships_are_read_once_for_each_table() -> None:
    """A page of many items asks about the same pairs many times."""
    tables = tables_from(MODELS, RELATIONSHIPS)
    items = [kpi(f"k{n}", "gifts.rows") for n in range(150)]
    sources = [slicer(f"s{n}", "countries.name") for n in range(50)]
    found = interactions.effects(dashboard(*items, *sources), MANIFESTS, tables)
    assert len(found) == 50 and set(found["s0"].values()) == {"filter"}
    assert len(tables.reaches._grouping) <= 2 and isinstance(tables.relationships[0], Relationship)
