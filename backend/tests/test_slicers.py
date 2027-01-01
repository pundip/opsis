"""Slicers, pages and Edit interactions through the API (V4, ADR-033 and ADR-041), each
checked against hand-written SQL over the same rows: the milestone's acceptance check,
the values slicers offer, what people and share links may see of them, highlighting,
and dashboards saved before V4."""

from __future__ import annotations

import copy
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from opsis.db.models import DashboardVersion
from opsis.services import subscriptions
from tests.conftest import make_settings
from tests.test_auth import SERVER_SIGN_IN
from tests.test_ingestion import ok
from tests.test_interactions import bar, dashboard, item, kpi, slicer
from tests.test_row_security import DONORS_REGIONS, DONORS_RULE, GIFTS_DONORS, REGIONS, World, end
from tests.test_row_security import r2 as r2  # noqa: F401  (fixture)

ClientFor = Callable[..., TestClient]

JOINED = "FROM r2.gifts g LEFT JOIN r2.donors d ON d.id = g.donor_id"
MARCH = {"from": "2026-02-01", "to": "2026-02-28"}
IN_MARCH = "g.gift_at >= '2026-02-01' AND g.gift_at < '2026-03-01'"


@pytest.fixture
def world(client_for: ClientFor, r2: dict[str, Any]) -> World:  # noqa: F811
    """gifts to donors to regions, with one donor of no region."""
    r2["conn"].execute("INSERT INTO r2.donors VALUES (13, 'Donor 13', NULL)")
    made = World(client_for, r2)
    made.relate("gifts__donors", GIFTS_DONORS)
    made.relate("donors__regions", DONORS_REGIONS)
    return made


def make(client: TestClient, spec: dict[str, Any]) -> str:
    body = {"title": spec["title"], "spec": spec}
    return str(ok(client.post("/api/dashboards", json=body), 201)["id"])


def rows(client: TestClient, board: str, item_id: str, **state: Any) -> Any:
    body = {"itemId": item_id, "state": state}
    return ok(client.post(f"/api/dashboards/{board}/data", json=body))["rows"]


def options(client: TestClient, board: str, slicer_id: str, status: int = 200, **body: Any) -> Any:
    sent = {"slicerId": slicer_id, **body}
    return ok(client.post(f"/api/dashboards/{board}/slicer-options", json=sent), status)


def sql(world: World, query: str) -> list[list[Any]]:
    """Rows as the API gives them: numbers as floats, and dates as text."""

    def plain(value: Any) -> Any:
        if value is None or isinstance(value, str | int):
            return value
        return value.isoformat() if hasattr(value, "isoformat") else float(value)

    return [[plain(value) for value in row] for row in world.conn.execute(query)]


def unordered(found: list[list[Any]]) -> list[list[Any]]:
    return sorted(found, key=repr)


def share(world: World, board: str, role: str = "viewer") -> None:
    shares = [{"grantee": f"user:{world.vic_id}", "role": role}]
    ok(world.admin.put(f"/api/dashboards/{board}/access", json={"shares": shares}))


# ---- the milestone's acceptance check ------------------------------------------------


def test_a_date_and_a_list_slicer_filter_visuals_of_two_tables_and_one_is_left_out(
    world: World,
) -> None:
    items = [
        slicer("s_date", "gifts.gift_at", "date"),
        slicer("s_region", "donors.region"),
        bar("by_channel", "gifts.channel", "gifts.row_count"),
        bar("by_region", "regions.name", "gifts.total_amount"),
        kpi("total", "gifts.row_count"),
        kpi("donors", "donors.row_count"),
    ]
    spec = dashboard(*items)
    board = make(world.admin, spec)
    chosen = {"slicers": {"s_date": MARCH, "s_region": ["VIC", "NSW"]}}

    def shown(item_id: str, **state: Any) -> Any:
        return unordered(rows(world.admin, board, item_id, **state))

    where = f"WHERE {IN_MARCH} AND d.region IN ('VIC', 'NSW')"
    assert shown("by_channel", **chosen) == unordered(
        sql(world, f"SELECT channel, count(*) {JOINED} {where} GROUP BY 1")
    )
    assert shown("by_region", **chosen) == unordered(
        sql(world, "SELECT r.name, sum(g.amount) " + JOINED +
            f" LEFT JOIN r2.regions r ON r.code = d.region {where} GROUP BY 1")
    )  # fmt: skip
    assert shown("total", **chosen) == sql(world, f"SELECT count(*) {JOINED} {where}")
    # Donors are another table: the region filters it, and the gifts' dates do not.
    assert shown("donors", **chosen) == sql(
        world, "SELECT count(*) FROM r2.donors WHERE region IN ('VIC', 'NSW')"
    )
    # Each alone, and neither.
    assert shown("total", slicers={"s_date": MARCH}) == sql(
        world, f"SELECT count(*) {JOINED} WHERE {IN_MARCH}"
    )
    assert shown("total", slicers={"s_region": ["VIC"]}) == sql(
        world, f"SELECT count(*) {JOINED} WHERE d.region = 'VIC'"
    )
    assert shown("total") == shown("total", slicers={"s_region": "all"}) == [[60]]

    # None in Edit interactions: the total keeps all regions, and still follows the dates.
    spec["interactions"]["matrix"] = {"s_region": {"total": "none"}}
    ok(world.admin.put(f"/api/dashboards/{board}", json={"spec": spec, "baseVersion": 1}))
    assert shown("total", **chosen) == sql(world, f"SELECT count(*) {JOINED} WHERE {IN_MARCH}")
    assert shown("donors", **chosen) == sql(
        world, "SELECT count(*) FROM r2.donors WHERE region IN ('VIC', 'NSW')"
    )


def test_every_kind_of_slicer_against_sql(world: World) -> None:
    month = {"field": "gifts.gift_at", "grain": "month"}
    board = make(world.admin, dashboard(
        slicer("region", "donors.region", "tiles"),
        slicer("month", month, "dropdown"),
        slicer("amount", "gifts.amount", "between"),
        slicer("place", ["regions.name", "donors.name"], "hierarchy"),
        slicer("when", [month, {"field": "gifts.gift_at", "grain": "day"}], "hierarchy"),
        kpi("total", "gifts.row_count"),
    ))  # fmt: skip

    def check(condition: str, **chosen: Any) -> None:
        expected = sql(world, f"SELECT count(*) {JOINED} LEFT JOIN r2.regions r ON r.code = d.region "
                              f"WHERE {condition}")  # fmt: skip
        assert rows(world.admin, board, "total", slicers=chosen) == expected
        assert 0 < expected[0][0] < 60

    # The blank value: gifts with no donor, with one that does not exist, or with the one
    # of no region. The chart by region shows them as blank, and this picks the same.
    check("d.region IS NULL", region=[None])
    check("d.region IS NULL OR d.region = 'QLD'", region=["QLD", None])
    check("date_trunc('month', g.gift_at) = '2026-01-01'", month=["2026-01-01"])
    check("date_trunc('month', g.gift_at) IN ('2026-01-01', '2026-03-01')",
          month=["2026-03-01", "2026-01-01"])  # fmt: skip
    check("g.amount BETWEEN 100 AND 250", amount={"min": 100, "max": 250})
    check("g.amount <= 250.5", amount={"max": 250.5})
    check("r.name = 'Victoria' OR (r.name = 'Queensland' AND d.name IN ('Donor 2', 'Donor 5'))",
          place=[["Victoria"], ["Queensland", "Donor 5"], ["Queensland", "Donor 2"]])  # fmt: skip
    check("g.gift_at::date IN ('2026-01-31', '2026-02-01') "
          "OR date_trunc('month', g.gift_at) = '2026-03-01'",
          when=[["2026-01-01", "2026-01-31"], ["2026-02-01", "2026-02-01"], ["2026-03-01"]])  # fmt: skip
    # All but some: a blank is not one of them, so it stays unless it is unticked too.
    check("d.region IS DISTINCT FROM 'VIC'", region={"except": ["VIC"]})
    check("d.region NOT IN ('VIC', 'QLD')", region={"except": ["VIC", None, "QLD"]})
    check("date_trunc('month', g.gift_at) <> '2026-02-01'", month={"except": ["2026-02-01"]})
    check("NOT coalesce(r.name = 'Victoria' OR (r.name = 'Queensland' AND d.name = 'Donor 5'), false)",
          place={"except": [["Victoria"], ["Queensland", "Donor 5"]]})  # fmt: skip
    check("date_trunc('month', g.gift_at) <> '2026-03-01' AND g.gift_at::date <> '2026-01-31'",
          when={"except": [["2026-03-01"], ["2026-01-01", "2026-01-31"]]})  # fmt: skip
    # All of them together.
    check("d.region = 'VIC' AND g.amount >= 100 AND date_trunc('month', g.gift_at) = '2026-01-01'",
          region=["VIC"], amount={"min": 100}, month=["2026-01-01"])  # fmt: skip


# ---- the values a slicer offers ------------------------------------------------------


def test_what_slicers_offer(world: World) -> None:
    fiscal = {"field": "gifts.gift_at", "grain": "fiscal_quarter"}
    month = {"field": "gifts.gift_at", "grain": "month"}
    spec = dashboard(
        slicer("region", "donors.region"),
        slicer("channel", "gifts.channel", sort="desc",
               filters=[{"field": "gifts.channel", "op": "neq", "values": ["mail"]}]),
        slicer("period", fiscal, "dropdown", sort="desc"),
        slicer("amount", "gifts.amount", "between"),
        slicer("day", "gifts.gift_at", "date"),
        slicer("place", ["regions.name", "donors.region", "donors.name"], "hierarchy"),
        slicer("when", [fiscal, month], "hierarchy"),
        kpi("total", "gifts.row_count"),
        filters=[{"id": "f", "type": "multiSelect", "field": "regions.name"}],
    )  # fmt: skip
    board = make(world.admin, spec)

    def values(slicer_id: str, **body: Any) -> Any:
        found = options(world.admin, board, slicer_id, **body)
        assert (found["kind"], found["truncated"]) == ("values", False)
        return found["values"]

    # In order, the blank one last (asc) as the database sorts it, and with its label.
    assert values("region") == ["NSW", "QLD", "VIC", None]
    assert options(world.admin, board, "region")["label"] == "Region"
    assert values("region", search="c") == ["VIC"] and values("region", search="zz") == []
    assert values("channel") == ["web", "event"]  # its own filter leaves mail out
    assert values("period") == ["2026-04-01", "2026-01-01"][1:]  # gifts stop on 1 March
    assert options(world.admin, board, "period")["grain"] == "fiscal_quarter"
    # A hierarchy, one level at a time.
    assert values("place") == ["New South Wales", "Queensland", "Victoria", None]
    assert values("place", path=["Victoria"]) == ["VIC"]
    assert values("place", path=["Victoria", "VIC"]) == [
        "Donor 12",
        "Donor 3",
        "Donor 6",
        "Donor 9",
    ]
    assert values("place", path=[None, None]) == ["Donor 13"]
    assert values("when", path=["2026-01-01"]) == ["2026-01-01", "2026-02-01", "2026-03-01"]
    for path in (["a", "b", "c"], [["a"]]):  # below the last level, and not a path
        assert options(world.admin, board, "place", 422, path=path)["error"]["code"]
    assert options(world.admin, board, "when", 422, path=["someday"])["error"]["code"]
    # Searching one finds what is below each value too.
    assert values("place", search="donor 1") == [
        row[0]
        for row in sql(
            world,
            "SELECT r.name FROM r2.donors d LEFT JOIN r2.regions r ON r.code = d.region "
            "WHERE d.name ILIKE '%donor 1%' GROUP BY 1 ORDER BY 1 NULLS LAST",
        )
    ]
    assert values("place", search="vic") == ["Victoria"]
    assert values("place", path=["Victoria"], search="donor 1") == ["VIC"]
    assert values("place", path=["Victoria", "VIC"], search="donor 1") == ["Donor 12"]
    assert values("place", path=["Queensland"], search="donor 1") == ["QLD"]
    assert values("place", path=["Queensland"], search="donor 12") == []
    # The answer says whether the values were searched: dates and numbers are not, and
    # the browser looks through their labels instead.
    assert options(world.admin, board, "place", search="vic")["searched"] is True
    assert options(world.admin, board, "region", search="vic")["searched"] is True
    assert "searched" not in options(world.admin, board, "region")
    found = options(world.admin, board, "when", search="2026")
    assert found["searched"] is False and found["values"] == ["2026-01-01"]
    # The lowest and the highest.
    bounds = options(world.admin, board, "amount")
    assert (bounds["kind"], bounds["min"], bounds["max"]) == ("bounds", 10, 600)
    days = options(world.admin, board, "day")
    assert (days["min"], days["max"]) == ("2026-01-02", "2026-03-02")

    # The filter bar and other slicers narrow them, where the model relates their fields.
    vic = {"filters": {"f": ["Victoria"]}}
    assert values("region", state=vic) == ["VIC"]
    assert values("place", state={"slicers": {"region": ["QLD", None]}}) == ["Queensland", None]
    low = options(world.admin, board, "amount", state={"slicers": {"region": ["VIC"]}})
    [[least, most]] = sql(
        world, f"SELECT min(g.amount), max(g.amount) {JOINED} WHERE d.region = 'VIC'"
    )
    assert (low["min"], low["max"]) == (least, most)
    # Gifts do not filter donors (filters go from the one side to the many).
    assert values("region", state={"slicers": {"amount": {"max": 20}}}) == values("region")
    # Its own selection leaves the rest of its values there to be chosen.
    assert values("region", state={"slicers": {"region": ["VIC"]}}) == values("region")
    nothing = options(world.admin, board, "amount", state={"slicers": {"channel": ["nope"]}})
    assert (nothing["min"], nothing["max"]) == (None, None)

    for missing in ("nope", "total"):
        assert options(world.admin, board, missing, 404)["error"]["code"] == "not_found"
    asked = world.admin.post(f"/api/dashboards/{board}/data", json={"itemId": "region"})
    assert asked.status_code == 422 and "is a slicer" in asked.json()["error"]["message"]


def test_people_and_links_are_offered_only_what_they_may_see(world: World) -> None:
    world.rule("donors", DONORS_RULE)
    pages = [{"id": "one", "title": "One"}, {"id": "two", "title": "Two"}]
    spec = dashboard(
        slicer("region", "donors.region", page="one", default=["VIC", "NSW"], scope="dashboard"),
        slicer("place", ["regions.name", "donors.name"], "hierarchy", page="one"),
        slicer("amount", "gifts.amount", "between", page="two"),
        kpi("total", "gifts.row_count", page="two"),
        pages=pages,
    )
    board = make(world.admin, spec)
    share(world, board)
    assert world.vic.get(f"/api/dashboards/{board}").status_code == 404  # not published yet
    ok(world.admin.post(f"/api/dashboards/{board}/publish"))

    vic = sql(
        world, f"SELECT min(g.amount), max(g.amount), count(*) {JOINED} WHERE d.region = 'VIC'"
    )

    def check(ask: Callable[..., Any]) -> None:
        assert ask("region")["values"] == ["VIC"]
        assert (
            ask("place")["values"] == ["Victoria"] or ask("place")["values"][0] == "New South Wales"
        )
        assert ask("place", path=["Victoria"])["values"] == [
            "Donor 12",
            "Donor 3",
            "Donor 6",
            "Donor 9",
        ]
        assert ask("place", path=["Queensland"])["values"] == []
        bounds = ask("amount")
        assert [bounds["min"], bounds["max"]] == vic[0][:2]
        assert not ask("region")["rlsBypassed"]

    check(
        lambda slicer_id, **body: options(world.vic, board, slicer_id, source="published", **body)
    )
    assert rows(world.vic, board, "total") == [[vic[0][2]]]
    exempt = options(world.admin, board, "region")
    assert exempt["values"] == ["NSW", "QLD", "VIC", None] and exempt["rlsBypassed"] is True
    # An admin who views as someone is offered what they are.
    check(lambda slicer_id, **body: options(
        world.admin, board, slicer_id, viewAs={"role": "viewer", "attributes": REGIONS}, **body
    ))  # fmt: skip

    def link(attributes: dict[str, Any] | None) -> Callable[..., Any]:
        body = {"attributes": attributes} if attributes is not None else {}
        made = ok(world.admin.post(f"/api/dashboards/{board}/links", json=body), 201)
        token = made["url"].rsplit("/", 1)[1]
        visitor = world.client_for(**SERVER_SIGN_IN)

        def ask(slicer_id: str, **extra: Any) -> Any:
            sent = {"slicerId": slicer_id, **extra}
            return ok(visitor.post(f"/api/public/links/{token}/slicer-options", json=sent))

        return ask

    check(link(REGIONS))
    nobody = link(None)
    assert nobody("region")["values"] == [] and nobody("amount")["min"] is None


def test_only_people_who_may_open_a_dashboard_get_values(world: World) -> None:
    board = make(
        world.admin, dashboard(slicer("region", "donors.region"), kpi("k", "gifts.row_count"))
    )
    asked = {"slicerId": "region"}
    assert world.vic.post(f"/api/dashboards/{board}/slicer-options", json=asked).status_code == 404
    anyone = world.client_for(**SERVER_SIGN_IN)
    assert anyone.post(f"/api/dashboards/{board}/slicer-options", json=asked).status_code == 401
    # A viewer's questions are about what is published, whatever they send.
    ok(world.admin.post(f"/api/dashboards/{board}/publish"))
    share(world, board)
    changed = dashboard(slicer("region", "donors.name"))
    sent = {**asked, "source": "inline", "spec": changed}
    assert world.vic.post(f"/api/dashboards/{board}/slicer-options", json=sent).status_code == 403
    unsaved = options(world.admin, board, "region", source="inline", spec=changed, search="donor 1")
    assert unsaved["values"] == ["Donor 1", "Donor 10", "Donor 11", "Donor 12", "Donor 13"]


def test_a_spec_cannot_ask_about_a_restricted_table_by_filtering_on_it(world: World) -> None:
    """The gap closed in V4: the fixed filters of an unsaved spec were not checked, so an
    editor could count gifts by the fields of donors they may not use."""
    ok(world.admin.put(f"/api/datasets/{world.ids['donors']}/access", json={"restricted": True}))
    board = make(world.vic, dashboard(kpi("k", "gifts.row_count")))
    vic = [{"field": "donors.region", "op": "eq", "values": ["VIC"]}]
    nested = [{"or": [[{"field": "gifts.channel", "op": "is_null"}], vic]}]
    for spec in (
        dashboard(kpi("k", "gifts.row_count", filters=vic)),
        dashboard(kpi("k", "gifts.row_count", filters=nested)),
        dashboard(kpi("k", "gifts.row_count"), slicer("s", "donors.region")),
        dashboard(kpi("k", "gifts.row_count"), slicer("s", "gifts.channel", filters=vic)),
    ):
        sent = {"itemId": "k", "source": "inline", "spec": spec,
                "state": {"slicers": {"s": ["VIC"]}}}  # fmt: skip
        refused = world.vic.post(f"/api/dashboards/{board}/data", json=sent)
        assert (refused.status_code, refused.json()["error"]["code"]) == (403, "dataset_forbidden")
        saved = world.vic.put(f"/api/dashboards/{board}", json={"spec": spec})
        assert saved.status_code == 422  # there is no such table, as far as they may know
        asked = {"slicerId": "s", "source": "inline", "spec": spec}
        assert (
            world.vic.post(f"/api/dashboards/{board}/slicer-options", json=asked).status_code == 403
        )
    # Selecting is limited to what the dashboard shows, as before.
    cross = [{"field": "donors.region", "values": ["VIC"], "source": "x"}]
    assert rows(world.vic, board, "k", cross=cross) == [[60]]


# ---- Edit interactions ---------------------------------------------------------------


def test_highlighting_keeps_the_whole_and_returns_the_selected_part(world: World) -> None:
    spec = dashboard(
        slicer("s", "donors.region"),
        bar("b", "gifts.channel", "gifts.row_count", sort=[{"field": "gifts.row_count", "dir": "desc"}], limit=2),
        item("p", "pie", {"category": ["donors.region"], "value": ["gifts.total_amount"]}),
        interactions={"crossFilter": True, "matrix": {"s": {"b": "highlight"}, "b": {"p": "highlight"}}},
    )  # fmt: skip
    board = make(world.admin, spec)

    def data(item_id: str, **state: Any) -> Any:
        sent = {"itemId": item_id, "state": state}
        return ok(world.admin.post(f"/api/dashboards/{board}/data", json=sent))

    whole = data("b")
    assert "highlight" not in whole and len(whole["rows"]) == 2
    part = data("b", slicers={"s": ["VIC"]})
    assert part["rows"] == whole["rows"]
    # The part of every category, so that those shown can be matched to theirs.
    assert unordered(part["highlight"]["rows"]) == unordered(
        sql(world, f"SELECT channel, count(*) {JOINED} WHERE d.region = 'VIC' GROUP BY 1")
    )
    clicked = data("p", cross=[{"field": "gifts.channel", "values": ["web"], "source": "b"}])
    assert unordered(clicked["highlight"]["rows"]) == unordered(
        sql(world, f"SELECT d.region, sum(g.amount) {JOINED} WHERE channel = 'web' GROUP BY 1")
    )
    # The slicer filters the pie, and the bar's click highlights within that: no donor in
    # Victoria gave on the web.
    both = data("p", slicers={"s": ["VIC", "NSW"]},
                cross=[{"field": "gifts.channel", "values": ["web"], "source": "b"}])  # fmt: skip
    assert {row[0] for row in both["rows"]} == {"VIC", "NSW"}
    assert [row[0] for row in both["highlight"]["rows"]] == ["NSW"]


def test_the_editor_asks_what_reacts_to_what(world: World) -> None:
    spec = dashboard(
        slicer("s", "donors.region"), kpi("k", "gifts.row_count"), kpi("d", "days.row_count")
    )
    asked = world.admin.post("/api/dashboards/interactions", json={"spec": spec})
    assert ok(asked)["effects"] == {"s": {"k": "filter", "d": "unrelated"}}
    # It need not be finished: a slicer with no field yet relates to nothing.
    empty = dashboard(slicer("s", []), kpi("k", "gifts.row_count"))
    found = ok(world.admin.post("/api/dashboards/interactions", json={"spec": empty}))
    assert found["effects"] == {"s": {"k": "unrelated"}}
    broken = world.admin.post("/api/dashboards/interactions", json={"spec": {"title": "x"}})
    assert (broken.status_code, broken.json()["error"]["code"]) == (422, "invalid_spec")
    # Someone who may not use a table learns nothing about its relationships.
    ok(world.admin.put(f"/api/datasets/{world.ids['donors']}/access", json={"restricted": True}))
    found = ok(world.vic.post("/api/dashboards/interactions", json={"spec": spec}))
    assert found["effects"] == {"s": {"k": "unrelated", "d": "unrelated"}}


def test_warnings_come_with_the_draft_and_the_check(world: World) -> None:
    spec = dashboard(slicer("s", "days.is_open"), kpi("k", "gifts.row_count"))
    checked = ok(world.admin.post("/api/dashboards/validate", json={"spec": spec}))
    assert checked["valid"] and checked["spec"] == spec
    [warning] = checked["warnings"]
    assert warning["path"] == "/items/0" and "filters no visual" in warning["message"]
    board = make(world.admin, spec)
    assert ok(world.admin.get(f"/api/dashboards/{board}"))["warnings"] == [warning]
    ok(world.admin.post(f"/api/dashboards/{board}/publish"))
    share(world, board)
    assert "warnings" not in ok(world.vic.get(f"/api/dashboards/{board}"))  # for editors
    broken = ok(world.admin.post("/api/dashboards/validate", json={"spec": {**spec, "items": 3}}))
    assert not broken["valid"] and broken["warnings"] == [] and broken["spec"] is None


def test_an_item_with_no_dataset_and_tables_without_data(world: World) -> None:
    listing = item("t", "table", {"columns": ["donors.name", "regions.name"]})
    apart = item("a", "table", {"columns": ["gifts.channel", "days.is_open"]})
    board = make(world.admin, dashboard(listing))
    assert len(rows(world.admin, board, "t")) == 13

    def asked(shown: dict[str, Any]) -> Any:
        sent = {"itemId": shown["id"], "source": "inline", "spec": dashboard(shown)}
        return world.admin.post(f"/api/dashboards/{board}/data", json=sent)

    # While it is edited, what is wrong is said in the visual.
    refused = asked(apart)
    assert refused.status_code == 422
    assert "reaches all the others" in refused.json()["error"]["details"][0]["message"]
    gone = asked(item("g", "table", {"columns": ["nowhere.name"]}))
    assert (gone.status_code, gone.json()["error"]["code"]) == (409, "no_data")
    assert ok(asked(item("e", "table", {"columns": []})))["empty"] is True


# ---- dashboards saved before V4 ------------------------------------------------------


def test_a_stored_dashboard_is_upgraded_when_it_is_read_and_never_rewritten(
    world: World, db: Session
) -> None:
    """countries are three steps from gifts: v1 did not filter gifts by them, v2 would."""
    world.conn.execute("CREATE TABLE r2.countries (id text PRIMARY KEY, name text)")
    world.conn.execute(
        "INSERT INTO r2.countries VALUES ('Victoria', 'South'), ('Queensland', 'North')"
    )
    from tests.test_ingestion import make_dataset, run_jobs

    make_dataset(world.admin, world.connection, "r2.countries", name="countries")
    run_jobs(world.admin)
    world.relate(
        "regions__countries", {"from": end("regions", "name"), "to": end("countries", "id")}
    )

    old = dashboard(
        kpi("gifts", "gifts.row_count", dataset="gifts"),
        kpi("donors", "donors.row_count", dataset="donors"),
        bar("countries", "countries.name", "countries.row_count", dataset="countries"),
        filters=[{"id": "f", "type": "select", "field": "countries.name", "default": "South"}],
    )
    old["specVersion"] = 1
    before = copy.deepcopy(old)
    board = make(world.admin, {**dashboard(kpi("x", "gifts.row_count")), "title": "Old"})
    db.execute(
        update(DashboardVersion)
        .where(DashboardVersion.dashboard_id == uuid.UUID(board))
        .values(spec=old)
    )
    db.commit()

    shown = ok(world.admin.get(f"/api/dashboards/{board}"))
    assert shown["spec"]["specVersion"] == 2 and shown["version"] == 1
    assert shown["spec"]["filters"][0]["targets"] == ["donors", "countries"]
    # Clicking a country did not reach the gifts either.
    assert shown["spec"]["interactions"]["matrix"] == {"countries": {"gifts": "none"}}
    assert shown["warnings"] == []
    # What it shows is what v1 showed: every gift, and the donors of the South.
    assert rows(world.admin, board, "gifts") == [[60]]
    assert rows(world.admin, board, "donors") == sql(
        world, "SELECT count(*) FROM r2.donors WHERE region = 'VIC'"
    )
    clicked = [{"field": "countries.name", "values": ["North"], "source": "countries"}]
    assert rows(world.admin, board, "gifts", filters={"f": None}, cross=clicked) == [[60]]
    assert rows(world.admin, board, "donors", filters={"f": None}, cross=clicked) == sql(
        world, "SELECT count(*) FROM r2.donors WHERE region = 'QLD'"
    )
    versions = ok(world.admin.get(f"/api/dashboards/{board}/versions/1"))
    assert versions["spec"] == shown["spec"]

    def stored() -> list[dict[str, Any]]:
        db.expire_all()
        query = select(DashboardVersion.spec).where(
            DashboardVersion.dashboard_id == uuid.UUID(board)
        )
        return list(db.scalars(query.order_by(DashboardVersion.version)).all())

    assert stored() == [before]
    # A check gives the spec to save; saving (or an agent's patch, or restoring the old
    # version) stores the new format as a new version.
    checked = ok(world.admin.post("/api/dashboards/validate", json={"spec": old}))
    assert checked["valid"] and checked["spec"] == shown["spec"]
    ok(world.admin.put(f"/api/dashboards/{board}", json={"spec": old, "baseVersion": 1}))
    ok(world.admin.post(f"/api/dashboards/{board}/versions/1/restore"))
    assert stored() == [before, shown["spec"], shown["spec"]]


# ---- emailed dashboards --------------------------------------------------------------


def test_an_emailed_dashboard_goes_page_by_page_and_leaves_slicers_out() -> None:
    pages = [{"id": "two", "title": "Money & donors"}, {"id": "one", "title": "Notes"}]
    note = item("n", "text", {}, page="one", config={"markdown": "The end"})
    spec = dashboard(
        note, slicer("s", "donors.tier", page="two"),
        kpi("k", "gifts.total", page="two", title="Total"), pages=pages,
    )  # fmt: skip
    column = {"name": "gifts.total", "kind": "measure", "label": "Total", "type": "number"}
    results: dict[str, Any] = {"k": {"columns": [column], "rows": [[1200]], "rowCount": 1}}
    settings = make_settings()
    message = subscriptions.render(settings, uuid.uuid4(), spec, results, "Vera", "0 7 * * *")
    assert "with the filters and slicers at their defaults" in message.text
    order = [
        message.text.index(part)
        for part in ("MONEY & DONORS", "Total", "1,200", "NOTES", "The end")
    ]
    assert order == sorted(order) and "could not be loaded" not in message.text
    assert "Money &amp; donors" in message.html
    # One page needs no heading.
    single = {**spec, "pages": pages[:1], "items": [i for i in spec["items"] if i["page"] == "two"]}
    assert (
        "MONEY"
        not in subscriptions.render(
            settings, uuid.uuid4(), single, results, "Vera", "0 7 * * *"
        ).text
    )
