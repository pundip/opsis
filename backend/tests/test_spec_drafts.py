"""The schemas in spec/, and the examples in spec/drafts/v2 where they began (milestone V0
of BUILD_BRIEF_V2.md; the last drafts moved into spec/ in V5).

Every schema is a valid JSON Schema whose references resolve, every example validates,
documents made by today's code (the demo data) survive the migrations described in
spec/drafts/v2/README.md, and the schemas refuse what the designs say they refuse.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from opsis.dashboards import spec as specs
from opsis.dashboards import upgrade as upgrades
from opsis.dashboards.manifests import load_manifests
from opsis.semantic import model as semantic
from opsis.semantic.calendar import CalendarConfig
from opsis.services import demo

SPEC_DIR = Path("/app/spec")
DRAFTS = SPEC_DIR / "drafts" / "v2"
EXAMPLES = DRAFTS / "examples"
VISUALS_DIR = Path("/app/visuals")
# The schemas that began as drafts, and have examples there.
WITH_EXAMPLES = {
    "dashboard.schema.json",
    "semantic-query.schema.json",
    "transform.schema.json",
    "visual-package.schema.json",
    "workspace-model.schema.json",
}
CALENDAR = CalendarConfig(fiscal_year_start_month=7)


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


SCHEMAS: dict[str, dict[str, Any]] = {
    path.name: _load(path) for path in SPEC_DIR.glob("*.schema.json")
}
REGISTRY: Registry[Any] = Registry().with_resources(
    (schema["$id"], Resource.from_contents(schema)) for schema in SCHEMAS.values()
)


def problems(name: str, document: Any) -> list[str]:
    validator = Draft202012Validator(SCHEMAS[name], registry=REGISTRY)
    return sorted(
        "/" + "/".join(str(part) for part in error.absolute_path)
        for error in validator.iter_errors(document)
    )


def _references(node: Any) -> list[str]:
    if isinstance(node, dict):
        found = [node["$ref"]] if isinstance(node.get("$ref"), str) else []
        return found + [ref for value in node.values() for ref in _references(value)]
    if isinstance(node, list):
        return [ref for value in node for ref in _references(value)]
    return []


def test_no_draft_is_left() -> None:
    assert list(DRAFTS.glob("*.schema.json")) == []
    assert set(SCHEMAS) >= WITH_EXAMPLES


@pytest.mark.parametrize("name", sorted(SCHEMAS))
def test_every_schema_is_valid_and_its_references_resolve(name: str) -> None:
    schema = SCHEMAS[name]
    Draft202012Validator.check_schema(schema)
    assert schema["$id"] == f"https://opsis.invalid/spec/{name}"
    assert "DRAFT" not in schema["description"]
    resolver = REGISTRY.resolver(base_uri=schema["$id"])
    for reference in _references(schema):
        resolver.lookup(reference)  # raises when it points nowhere


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.json")), ids=lambda p: p.name)
def test_every_example_validates(path: Path) -> None:
    schema = f"{path.name.split('.')[0]}.schema.json"
    assert schema in WITH_EXAMPLES
    assert problems(schema, _load(path)) == []


def test_examples_cover_every_schema_that_was_a_draft() -> None:
    covered = {f"{path.name.split('.')[0]}.schema.json" for path in EXAMPLES.glob("*.json")}
    assert covered == WITH_EXAMPLES


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("dashboard.*.json")), ids=lambda p: p.name)
def test_example_dashboards_could_be_saved(path: Path) -> None:
    """The structure is right (above), and so is everything else: fields, pages, slicers
    and interactions, on the demo tables."""
    models = {name: semantic.parse_model(name, d) for name, d in demo.MODELS.items()}
    manifests = load_manifests(VISUALS_DIR, SPEC_DIR)
    assert specs.validate(SPEC_DIR, _load(path), manifests, models, CALENDAR) == []


def test_queries_the_demo_dashboard_makes_are_valid() -> None:
    models = {name: semantic.parse_model(name, d) for name, d in demo.MODELS.items()}
    manifests = load_manifests(VISUALS_DIR, SPEC_DIR)
    spec = demo.dashboard_spec()
    states: list[dict[str, Any]] = [
        {},
        {
            "filters": {"fund": ["Library", "Sport"], "period": {"from": "2025-07-01"}},
            "cross": [
                {"field": "demo_regions.state", "values": ["Victoria"], "source": "by_state"}
            ],
            "grains": {"by_month": "fiscal_quarter"},
        },
    ]
    visuals = [item for item in spec["items"] if item["visual"] != "slicer"]
    derived = 0
    for state in states:
        for item in visuals:
            query = specs.item_query(
                spec, item, manifests[item["visual"]], models, state, calendar=CALENDAR
            )
            if query is not None:
                derived += 1
                assert problems("semantic-query.schema.json", query) == [], item["id"]
    assert derived == 2 * len(visuals)


def test_the_demo_dashboard_migrates_by_changing_only_its_version() -> None:
    # As the demo command made it in v1. It has slicers since V6, which v1 did not know.
    v1 = {**_load(EXAMPLES / "dashboard.demo.json"), "specVersion": 1}
    assert problems("dashboard.schema.json", v1) == ["/specVersion"]
    models = {name: semantic.parse_model(name, d) for name, d in demo.MODELS.items()}
    manifests = load_manifests(VISUALS_DIR, SPEC_DIR)
    tables = specs.tables_of(models)
    new, notes = upgrades.upgrade(v1, manifests, lambda: tables, lambda _: True)
    assert new == _load(EXAMPLES / "dashboard.demo.json") == {**v1, "specVersion": 2}
    assert notes == []


def _planned_model_migration(models: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The join-to-relationship rules of ADR-031, written out. V2 replaces this with
    the real migration, which must give the same answers for these cases."""
    tables = {
        name: {"source": {"dataset": name}, **{k: v for k, v in d.items() if k != "joins"}}
        for name, d in models.items()
    }
    relationships: dict[str, dict[str, Any]] = {}
    for name, definition in models.items():
        for join in definition.get("joins") or []:
            local, remote = list(join["on"]), list(join["on"].values())
            if join.get("relationship", "many_to_one") == "one_to_many":
                many, one, active = (join["to"], remote), (name, local), False
                cardinality = "many_to_one"
            else:
                many, one, active = (name, local), (join["to"], remote), True
                cardinality = join.get("relationship", "many_to_one")
            entry = {
                "from": {"table": many[0], "columns": many[1]},
                "to": {"table": one[0], "columns": one[1]},
                "cardinality": cardinality,
                "crossFilter": "single",
                "securityFilter": "single",
                "active": active,
                "joinType": join.get("type", "left"),
            }
            same = next(
                (
                    key
                    for key, other in relationships.items()
                    if (other["from"], other["to"]) == (entry["from"], entry["to"])
                ),
                None,
            )
            if same is not None:  # declared on both sides: keep one, the active one
                relationships[same]["active"] = relationships[same]["active"] or active
                continue
            base = rid = f"{many[0]}__{one[0]}"
            number = 2
            while rid in relationships:
                rid, number = f"{base}_{number}", number + 1
            relationships[rid] = entry
    return {"tables": tables, "relationships": relationships}


def test_the_demo_models_migrate_to_the_example() -> None:
    example = _load(EXAMPLES / "workspace-model.demo.json")
    migrated = _planned_model_migration(demo.MODELS)
    assert example["tables"] == migrated["tables"]
    assert example["relationships"] == migrated["relationships"]
    assert set(example["layout"]["tables"]) == set(demo.MODELS)


@pytest.mark.parametrize(
    ("models", "expected"),
    [
        (  # only the one_to_many side declared: turned round, inactive (v1 never used it)
            {
                "a": {"joins": [{"to": "b", "on": {"x": "y"}, "relationship": "one_to_many"}]},
                "b": {},
            },
            {"b__a": ("b", ["y"], "a", ["x"], "many_to_one", False, "left")},
        ),
        (  # declared on both sides: one relationship, active
            {
                "a": {"joins": [{"to": "b", "on": {"x": "y"}, "relationship": "one_to_many"}]},
                "b": {"joins": [{"to": "a", "on": {"y": "x"}}]},
            },
            {"b__a": ("b", ["y"], "a", ["x"], "many_to_one", True, "left")},
        ),
        (  # an inner one-to-one join keeps its type
            {
                "a": {
                    "joins": [
                        {"to": "b", "on": {"x": "y"}, "type": "inner", "relationship": "one_to_one"}
                    ]
                },
                "b": {},
            },
            {"a__b": ("a", ["x"], "b", ["y"], "one_to_one", True, "inner")},
        ),
    ],
)
def test_planned_join_rules(models: dict[str, Any], expected: dict[str, tuple[Any, ...]]) -> None:
    migrated = _planned_model_migration(models)
    found = {
        rid: (
            r["from"]["table"],
            r["from"]["columns"],
            r["to"]["table"],
            r["to"]["columns"],
            r["cardinality"],
            r["active"],
            r["joinType"],
        )
        for rid, r in migrated["relationships"].items()
    }
    assert found == expected
    document = {"modelVersion": 2, **migrated}
    assert problems("workspace-model.schema.json", document) == []


def test_built_in_manifests_are_valid_and_are_not_packages() -> None:
    paths = sorted(VISUALS_DIR.glob("*/manifest.json"))
    assert len(paths) >= 9
    for path in paths:
        manifest = _load(path)
        assert problems("visual-manifest.schema.json", manifest) == [], path.parent.name
        assert manifest["author"] == "Opsis"
        assert isinstance(manifest["capabilities"], list)
        assert problems("visual-package.schema.json", manifest) != []


SLICER = {
    "id": "s",
    "visual": "slicer",
    "position": {"x": 0, "y": 0, "w": 3, "h": 4},
    "bindings": {"field": ["demo_regions.state"]},
    "slicer": {"type": "list"},
}

IMPORTED = {
    "id": "i",
    "visual": "acme_gauge",
    "position": {"x": 0, "y": 0, "w": 3, "h": 4},
    "bindings": {"value": ["demo_gifts.total"]},
}


def _dashboard(*items: dict[str, Any]) -> dict[str, Any]:
    layout = {"columns": 12, "rowHeight": 40}
    return {"specVersion": 2, "title": "t", "layout": layout, "items": list(items)}


def _relationship(**extra: Any) -> dict[str, Any]:
    ends = {"from": {"table": "a", "columns": ["x"]}, "to": {"table": "b", "columns": ["y"]}}
    return {"modelVersion": 2, "relationships": {"a__b": {**ends, **extra}}}


@pytest.mark.parametrize(
    ("schema", "document"),
    [
        ("workspace-model.schema.json", _relationship(securityFilter="both")),
        ("workspace-model.schema.json", _relationship(cardinality="many_to_many")),
        ("workspace-model.schema.json", {"modelVersion": 2, "tables": {"a": {"label": "A"}}}),
        ("workspace-model.schema.json", {"modelVersion": 1}),
        ("dashboard.schema.json", _dashboard({k: v for k, v in SLICER.items() if k != "slicer"})),
        ("dashboard.schema.json", _dashboard({**SLICER, "config": {}})),
        (
            "dashboard.schema.json",
            _dashboard({**SLICER, "slicer": {"type": "list", "default": "VIC"}}),
        ),
        ("dashboard.schema.json", _dashboard({**SLICER, "visual": "bar"})),
        ("dashboard.schema.json", _dashboard({**SLICER, "visualVersion": "1.0.0"})),
        ("dashboard.schema.json", _dashboard({**IMPORTED, "visualVersion": "1.0"})),
        (
            "dashboard.schema.json",
            {**_dashboard(), "interactions": {"matrix": {"s": {"t": "dim"}}}},
        ),
        ("transform.schema.json", {"name": "t", "mode": "steps", "query": "SELECT 1"}),
        ("transform.schema.json", {"name": "t", "mode": "query"}),
        (
            "visual-package.schema.json",
            {**_load(EXAMPLES / "visual-package.candlestick.json"), "entry": "../x.js"},
        ),
        (
            "visual-package.schema.json",
            {
                k: v
                for k, v in _load(EXAMPLES / "visual-package.candlestick.json").items()
                if k != "sdkVersion"
            },
        ),
        ("semantic-query.schema.json", {"measures": ["a.b"], "filters": [{"or": []}]}),
    ],
)
def test_schemas_refuse(schema: str, document: Any) -> None:
    assert problems(schema, document) != []


def test_a_relationship_with_both_directions_is_accepted() -> None:
    both = _relationship(crossFilter="both", securityFilter="both")
    assert problems("workspace-model.schema.json", both) == []
    assert problems("dashboard.schema.json", _dashboard(SLICER)) == []
    assert (
        problems("dashboard.schema.json", _dashboard({**IMPORTED, "visualVersion": "1.10.0"})) == []
    )
