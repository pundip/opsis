"""Many-to-many relationships (ADR-052) where people and agents meet them: the check of two
keys, the model, queries, row-level security, warnings, agents, the older model page and
exported files. Whether the numbers are right is asked at random in test_many_to_many.py."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from opsis.services import model_suggestions
from tests.test_exports import ask, board_of
from tests.test_ingestion import make_dataset, ok, run_jobs
from tests.test_interactions import bar, item, kpi, slicer
from tests.test_mcp import Mcp
from tests.test_query_api import query
from tests.test_relationship_help import check, side
from tests.test_row_security import DONORS_RULE, GIFTS_DONORS, World, rows
from tests.test_row_security import r2 as r2  # noqa: F401  (fixture)

# A gift has the tags of who referred it: none (5, 7, 11 and 12), one (1, 8, 9 and 10) or more.
TAGS = [
    *[(number, "City") for number in (2, 4, 6, 8, 10)],
    *[(number, "Online") for number in (3, 6, 9)],
    *[(number, "Post") for number in (1, 2, 3, 4)],
    (99, "Old"),
]
GIFTS_TAGS = {
    "from": side("gifts", "referrer_id"),
    "to": side("tags", "referrer_id"),
    "cardinality": "many_to_many",
}
BY_TAG = {
    "dimensions": ["tags.tag"],
    "measures": ["gifts.row_count", "gifts.total_amount"],
    "sort": [{"field": "tags.tag", "dir": "asc"}],
}
PLAIN = """
    SELECT tag, count(*), sum(amount)::float FROM (
        SELECT DISTINCT g.id, g.amount, t.tag
        FROM r2.gifts g LEFT JOIN r2.tags t ON t.referrer_id = g.referrer_id {where}
    ) counted GROUP BY tag ORDER BY tag NULLS LAST
"""


@pytest.fixture
def world(client_for: Any, r2: dict[str, Any]) -> World:  # noqa: F811
    conn = r2["conn"]
    conn.execute("CREATE TABLE r2.tags (referrer_id integer, tag text)")
    for row in TAGS:
        conn.execute("INSERT INTO r2.tags VALUES (%s, %s)", row)
    made = World(client_for, r2)
    made.ids["tags"] = make_dataset(made.admin, made.connection, "r2.tags", name="tags")["id"]
    run_jobs(made.admin)
    return made


def plain(world: World, where: str = "") -> list[list[Any]]:
    return [list(row) for row in world.conn.execute(PLAIN.format(where=where))]


def warnings_of(client: TestClient) -> list[str]:
    return [warning["code"] for warning in ok(client.get("/api/model"))["warnings"]]


def test_two_keys_that_repeat_are_found_to_be_many_to_many(world: World) -> None:
    found = check(world.admin, side("gifts", "referrer_id"), side("tags", "referrer_id"))
    assert found["relationship"]["cardinality"] == "many_to_many" and not found["swapped"]
    assert found["relationship"]["from"]["table"] == "gifts"
    [warning] = found["warnings"]
    assert warning["code"] == "no_unique_side" and "and once in the total" in warning["message"]

    # Saved, it has no warning about the values that its keys repeat: they are meant to.
    world.relate("gifts__tags", {**GIFTS_TAGS, "cardinality": "many_to_one"})
    assert "duplicate_key" in warnings_of(world.admin)
    world.change({"op": "remove", "path": "/relationships/gifts__tags"})
    world.relate("gifts__tags", GIFTS_TAGS)
    assert warnings_of(world.admin) == []


def test_a_row_counts_once_for_each_value_and_once_in_the_total(world: World) -> None:
    world.relate("gifts__tags", GIFTS_TAGS)
    found = query(world.admin, BY_TAG)
    assert found["rows"] == plain(world)
    assert sum(row[1] for row in found["rows"]) > 60
    assert found["overlap"] == ["tags.tag"]
    assert [column["name"] for column in found["columns"]] == [
        "tags.tag", "gifts.row_count", "gifts.total_amount",
    ]  # fmt: skip
    total = query(world.admin, {"measures": ["gifts.row_count"]})
    assert total["rows"] == [[60]] and "overlap" not in total

    # Nothing counts twice when one value is left, in an average, or where no row has two.
    only = [{"field": "tags.tag", "op": "eq", "values": ["City"]}]
    city = query(world.admin, {**BY_TAG, "filters": only})
    assert city["rows"] == [row for row in plain(world) if row[0] == "City"]
    assert "overlap" not in city
    both = query(world.admin, {"measures": ["gifts.row_count", "gifts.total_amount"], "filters": only})  # fmt: skip
    assert both["rows"] == [city["rows"][0][1:]]
    nine = [{"field": "gifts.referrer_id", "op": "eq", "values": [9]}]
    assert "overlap" not in query(world.admin, {**BY_TAG, "filters": nine})
    mean = {**BY_TAG, "measures": ["gifts.avg_amount"]}
    world.change(
        {
            "op": "add",
            "path": "/tables/gifts/measures/avg_amount",
            "value": {"agg": "avg", "column": "amount"},
        }  # fmt: skip
    )
    assert "overlap" not in query(world.admin, mean)

    # The fields say so, for the editor.
    fields = {f["ref"]: f for f in ok(world.admin.get("/api/models/gifts"))["fields"]}
    assert fields["tags.tag"]["several"] is True and "several" not in fields["gifts.channel"]
    assert "gifts.channel" not in {
        f["ref"] for f in ok(world.admin.get("/api/models/tags"))["fields"]
    }


def test_row_level_security_travels_along_it(world: World) -> None:
    world.relate("gifts__tags", GIFTS_TAGS)
    world.relate("gifts__donors", GIFTS_DONORS)
    world.rule("donors", DONORS_RULE)
    vic = "JOIN r2.donors d ON d.id = g.donor_id AND d.region = 'VIC'"
    assert query(world.vic, BY_TAG)["rows"] == plain(world, vic) != plain(world)

    # A rule on the tags hides the gifts that have none of those left, and the other tags.
    world.rule("tags", [{"filter": "tag = 'Post'"}])
    mail = "JOIN r2.donors d ON d.id = g.donor_id AND d.region = 'VIC' WHERE t.tag = 'Post'"
    found = query(world.vic, BY_TAG)
    assert found["rows"] == plain(world, mail) and "overlap" not in found
    assert rows(world.vic) == [[plain(world, mail)[0][1]]]
    assert query(world.admin, BY_TAG)["rows"] == plain(world)


def test_a_table_in_between_needs_filters_both_ways(world: World) -> None:
    """Donors by who referred their gifts: a donor with two of them counts for both."""
    world.relate("gifts__donors", GIFTS_DONORS)
    by_referrer = {"dimensions": ["gifts.referrer_id"], "measures": ["donors.row_count"]}
    refused = query(world.admin, by_referrer, status=422)
    assert "Or let the relationship filter both ways" in str(refused)
    world.change({"op": "add", "path": "/relationships/gifts__donors/crossFilter", "value": "both"})
    found = query(world.admin, by_referrer)
    expected = world.conn.execute(
        "SELECT g.referrer_id, count(DISTINCT d.id) FROM r2.donors d "
        "JOIN r2.gifts g ON g.donor_id = d.id GROUP BY 1"
    )
    assert {tuple(row) for row in found["rows"]} == set(expected)
    assert found["overlap"] == ["gifts.referrer_id"]


def test_no_path_goes_through_a_restricted_table(world: World) -> None:
    world.conn.execute("CREATE TABLE r2.kinds (tag text, kind text)")
    for row in (("City", "Place"), ("Online", "Way"), ("Post", "Way")):
        world.conn.execute("INSERT INTO r2.kinds VALUES (%s, %s)", row)
    make_dataset(world.admin, world.connection, "r2.kinds", name="kinds")
    run_jobs(world.admin)
    world.relate("gifts__tags", GIFTS_TAGS)
    world.relate("tags__kinds", {"from": side("tags", "tag"), "to": side("kinds", "tag")})
    by_kind = {"dimensions": ["kinds.kind"], "measures": ["gifts.row_count"]}
    way = [{"field": "kinds.kind", "op": "eq", "values": ["Way"]}]
    bars = {row[0]: row[1] for row in query(world.admin, by_kind)["rows"]}
    counted = query(world.admin, {"measures": ["gifts.row_count"], "filters": way})
    assert counted["rows"] == [[bars["Way"]]] and 0 < bars["Way"] < 60

    only_admins = {"restricted": True, "grants": []}
    ok(world.admin.put(f"/api/datasets/{world.ids['tags']}/access", json=only_admins))
    for body in (by_kind, {"measures": ["gifts.row_count"], "filters": way}):
        refused = query(world.admin, body, status=422)
        assert "restricted dataset" in str(refused) and "a path never goes through" in str(refused)
    fields = {f["ref"] for f in ok(world.admin.get("/api/models/gifts"))["fields"]}
    assert "kinds.kind" not in fields


def test_suggestions_and_ambiguous_paths(world: World) -> None:
    world.relate("gifts__tags", GIFTS_TAGS)
    assert all(
        "tags" not in (one["relationship"]["from"]["table"], one["relationship"]["to"]["table"])
        for one in ok(world.admin.post("/api/model/suggestions", json={}))["proposals"]
    )
    # A second one between the same tables starts inactive, and says why.
    again = check(world.admin, side("gifts", "channel"), side("tags", "tag"))
    assert again["relationship"]["active"] is False and "gifts" in again["inactiveBecause"]
    assert model_suggestions.MANY_TO_MANY == "many_to_many"


def test_agents_hear_of_it(world: World) -> None:
    world.relate("gifts__tags", GIFTS_TAGS)
    made = ok(world.admin.post("/api/tokens", json={"name": "a", "scopes": ["read"]}), 201)
    agent = Mcp(world.admin, made["token"])
    told = agent.call("describe_dataset", dataset="gifts")
    joined = {one["ref"]: one for one in told["dimensionsFromJoinedDatasets"]}
    assert joined["tags.tag"]["severalPerRow"] is True and "severalPerRow" in told["usage"]
    found = agent.call("run_query", query={"dataset": "gifts", **BY_TAG})
    assert "more than one value of tags.tag" in found["note"]
    assert [list(row) for row in found["rows"]] == plain(world)


def test_the_older_model_page_leaves_it_alone(world: World) -> None:
    world.relate("gifts__tags", GIFTS_TAGS)
    world.relate("gifts__donors", GIFTS_DONORS)
    before = ok(world.admin.get("/api/model"))["document"]["relationships"]
    page = ok(world.admin.get("/api/models/gifts"))
    assert [join["to"] for join in page["definition"]["joins"]] == ["donors"]
    definition = {**page["definition"], "label": "All gifts"}
    ok(world.admin.put("/api/models/gifts", json={"definition": definition, "baseVersion": page["version"]}))  # fmt: skip
    after = ok(world.admin.get("/api/model"))["document"]
    assert after["tables"]["gifts"]["label"] == "All gifts"
    assert after["relationships"].keys() == before.keys()
    assert after["relationships"]["gifts__tags"] == before["gifts__tags"]


def test_what_an_exported_file_cannot_work_out_stays_as_it_is(world: World) -> None:
    world.relate("gifts__tags", GIFTS_TAGS)
    world.relate("gifts__donors", GIFTS_DONORS)
    items = [
        bar("by_tag", "tags.tag", "gifts.row_count"),
        bar("by_donor", "donors.name", "gifts.row_count"),
        kpi("donors", "donors.row_count"),
        slicer("s_region", "donors.region"),
        slicer("s_channel", "gifts.channel"),
    ]
    off = {"interactions": {"crossFilter": False}, "filters": []}
    board = board_of(world.admin, *items, **off)

    def still(board: str, **keep: Any) -> dict[str, Any]:
        found = ok(ask(world.admin, board, "estimate", keep=keep))
        return {part["id"]: part["still"] for part in found["parts"] if part["kind"] != "control"}

    # Only what is grouped across it. The others can be filtered as before.
    assert still(board) == {
        "by_tag": "several", "by_donor": None, "donors": None, "s_region": None, "s_channel": None,
    }  # fmt: skip

    # With a slicer on a tag, all that it can filter. A click on a tag's bar would do the
    # same, but a tile that stays as it is cannot be chosen from.
    picked = [*items, slicer("s_tag", "tags.tag"), item("t", "table", {"columns": ["tags.tag"]})]
    board = board_of(world.admin, *picked, **off)
    several = {name for name, why in still(board).items() if why == "several"}
    assert several == {"by_tag", "by_donor"}
    # Kept as it is, it is part of the question that each tile asks, and they work again.
    assert {n for n, why in still(board, slicers=["s_tag"]).items() if why} == {"by_tag", "s_tag"}
    clicks = board_of(world.admin, *picked[:3], picked[-1], filters=[])
    assert still(clicks)["by_donor"] == "several"
    assert still(clicks, items=["t"])["by_donor"] is None
    assert ask(world.admin, board).status_code == 200
