"""Dashboards as files (V7, ADR-035 and ADR-044): who may export what, what is in a file and
what is not, its size, the audit row, and how a PDF or a PNG is asked for.

The numbers the file works out by itself are checked elsewhere: what a cube holds in
test_cube.py, and the engine in the file against the API in e2e/tests/export.spec.ts.
"""

from __future__ import annotations

import gzip
import json
import re
import socketserver
import struct
import threading
from base64 import b64decode
from collections.abc import Callable, Iterator, Mapping
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from opsis.db.models import AuditLog, Dataset
from opsis.exports import page
from opsis.services import exports, grants
from tests.test_auth import SERVER_SIGN_IN, admin_client, person
from tests.test_ingestion import ok, run_jobs
from tests.test_interactions import bar, dashboard, item, kpi, slicer
from tests.test_row_security import (
    DONORS_REGIONS,
    DONORS_RULE,
    GIFTS_DONORS,
    REGIONS,
    World,
)
from tests.test_row_security import r2 as r2  # noqa: F401  (fixture)
from tests.test_transforms import steps
from tests.test_visual_package import make_package

ClientFor = Callable[..., TestClient]

COUNT = "gifts.row_count"
ITEMS = [
    slicer("s_region", "donors.region"),
    bar("by_channel", "gifts.channel", COUNT),
    bar("by_donor", "donors.name", "gifts.total_amount"),
    kpi("total", COUNT),
]
FILTERS = [{"id": "f_code", "field": "gifts.gift_code", "type": "select", "label": "Gift"}]


@pytest.fixture
def world(client_for: ClientFor, r2: dict[str, Any]) -> World:  # noqa: F811
    """Gifts of donors, of which Vic sees those in VIC."""
    made = World(client_for, r2)
    made.relate("gifts__donors", GIFTS_DONORS)
    made.relate("donors__regions", DONORS_REGIONS)
    made.rule("donors", DONORS_RULE)
    return made


def board_of(client: TestClient, *items: dict[str, Any], **extra: Any) -> str:
    spec = dashboard(*(items or ITEMS), **{"filters": FILTERS, **extra})
    return str(ok(client.post("/api/dashboards", json={"title": "t", "spec": spec}), 201)["id"])


def share(world: World, board: str, user_id: str, role: str = "editor") -> None:
    shares = [{"grantee": f"user:{user_id}", "role": role}]
    ok(world.admin.put(f"/api/dashboards/{board}/access", json={"shares": shares}))


def ask(client: TestClient, board: str, what: str = "export", **body: Any) -> Any:
    path = f"/api/dashboards/{board}/export" + ("" if what == "export" else f"/{what}")
    return client.post(path, json={"source": "draft", **body})


def refused(response: Any, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    error: dict[str, Any] = response.json()["error"]
    assert error["code"] == code, error
    return error


# ---- reading a file ------------------------------------------------------------------


class Opened:
    """An exported file, and everything in it unpacked."""

    def __init__(self, content: bytes) -> None:
        self.html = content.decode()
        found = re.search(
            r'<script type="application/json" id="opsis-export">(.*?)</script>', self.html, re.S
        )
        assert found
        self.data = json.loads(found[1])
        self.model = _unpacked(self.data["model"])
        self.values = [_unpacked(text)["values"] for text in self.data["values"]]
        self.cubes = [_Cube(made, self.values) for made in self.data["cubes"]]

    def everything(self) -> str:
        """All the text there is in the file, to look for what must not be there."""
        frames = [gzip.decompress(b64decode(f)).decode() for f in self.data["frames"].values()]
        shown = {k: v for k, v in self.data.items() if k not in ("model", "values", "frames")}
        return "\n".join([json.dumps(shown), json.dumps(self.model), json.dumps(self.values), *frames])  # fmt: skip

    def cube(self, item_id: str) -> _Cube:
        [number] = self.model["parts"]["tile"][item_id]["cubes"]
        return self.cubes[number]


def _unpacked(text: str) -> Any:
    return json.loads(gzip.decompress(b64decode(text)))


class _Cube:
    """A cube read as `exports/pack.py` says it is kept: as the browser does, in Python."""

    def __init__(self, made: Mapping[str, Any], values: list[list[Any]]) -> None:
        self.made, self.values = made, values
        data = gzip.decompress(b64decode(made["data"]))
        self.streams: list[list[int]] = []
        at = 0
        for width, count, stepped in made["streams"]:
            planes = [data[at + count * place : at + count * (place + 1)] for place in range(width)]
            at += width * count
            numbers = [
                sum(planes[place][row] << (8 * place) for place in range(width))
                for row in range(count)
            ]
            if stepped:
                total = 0
                for row, step in enumerate(numbers):
                    total += (step >> 1) ^ -(step & 1)
                    numbers[row] = total
            self.streams.append(numbers)
        assert at == len(data)

    def column(self, name: str) -> list[Any]:
        about = self.made["columns"][name]
        if "number" in about:
            return [
                None
                if about["blanks"] and code == 0
                else (code - about["blanks"] + about["low"]) / 10 ** about["digits"]
                for code in self.streams[about["number"]]
            ]
        if "float" in about:
            found = [struct.unpack("<d", struct.pack("<Q", n))[0] for n in self.streams[about["float"]]]  # fmt: skip
            return [None if value != value else value for value in found]
        if "members" in about:
            lists: list[list[tuple[Any, ...]]] = [[]]
            members = [self._values(one) for one in about["members"].values()]
            rows = iter(self.streams[about["rows"]])
            for length in self.streams[about["lengths"]]:
                lists.append([tuple(m[row] for m in members) for row in (next(rows) for _ in range(length))])  # fmt: skip
            return [lists[number] for number in self.streams[about["codes"]]]
        if "ids" in about:
            ids = iter(self.streams[about["ids"]])
            return [[next(ids) for _ in range(n)] for n in self.streams[about["lengths"]]]
        return self._values(about)

    def _values(self, about: Mapping[str, Any]) -> list[Any]:
        listed = ["<blank>", "<other>", "<none>", *self.values[about["values"]]]
        return [listed[code] for code in self.streams[about["codes"]]]

    def field(self, ref: str) -> list[Any]:
        return self.column(self.made["fields"][ref][0])

    def total(self, measure: str) -> float:
        [[_, column]] = self.made["parts"][measure]
        return float(sum(value or 0 for value in self.column(column)))

    def by(self, ref: str, measure: str) -> dict[Any, float]:
        [[_, column]] = self.made["parts"][measure]
        found: dict[Any, float] = {}
        for key, value in zip(self.field(ref), self.column(column), strict=True):
            found[key] = found.get(key, 0) + (value or 0)
        return found


# ---- what is in a file ---------------------------------------------------------------


def test_a_file_has_what_the_person_sees_and_nothing_else(world: World) -> None:
    board = board_of(world.admin)
    share(world, board, world.vic_id)
    whole = Opened(ask(world.admin, board).content)
    mine = Opened(ask(world.vic, board).content)

    # An admin's file has every gift. Vic's has the gifts of donors in Vic's region.
    assert whole.cube("total").total(COUNT) == 60
    vic = world.count("SELECT count(*) FROM r2.gifts g JOIN r2.donors d ON d.id = g.donor_id "
                      "WHERE d.region = 'VIC'")  # fmt: skip
    assert mine.cube("total").total(COUNT) == vic
    by_donor = {
        name: float(total)
        for name, total in world.conn.execute(
            "SELECT d.name, sum(g.amount) FROM r2.gifts g JOIN r2.donors d ON d.id = g.donor_id "
            "WHERE d.region = 'VIC' GROUP BY 1"
        )
    }
    assert mine.cube("by_donor").by("donors.name", "gifts.total_amount") == by_donor

    # Nothing of anyone else is anywhere in Vic's file, by name or by code.
    text = mine.everything()
    hidden = world.codes(
        "SELECT g.gift_code FROM r2.gifts g LEFT JOIN r2.donors d ON d.id = g.donor_id "
        "WHERE d.region IS DISTINCT FROM 'VIC'"
    )
    others = world.codes("SELECT name FROM r2.donors WHERE region <> 'VIC'")
    found = {word for word in (*hidden, *others, "NSW", "QLD") if f'"{word}"' in text}
    assert hidden and others and not found
    assert all(f'"{word}"' in whole.everything() for word in (*hidden, "NSW"))

    # What the file shows first is what the dashboard shows.
    shown = ok(world.vic.post(f"/api/dashboards/{board}/data", json={"itemId": "by_donor"}))
    assert mine.model["answers"]["tile"]["by_donor"]["rows"] == shown["rows"]
    offered = mine.model["answers"]["slicer"]["s_region"]
    assert offered["values"] == ["VIC"] and not offered["truncated"]


def test_how_opsis_got_the_numbers_stays_in_opsis(world: World) -> None:
    """No SQL, no formulas as text, no fixed filters of a tile, no names of snapshots."""
    world.change(
        {"op": "add", "path": "/tables/gifts/measures/big",
         "value": {"agg": "count", "filter": "amount >= 431"}},
        {"op": "add", "path": "/tables/gifts/measures/part",
         "value": {"expr": "{big} / nullif({row_count}, 0)", "label": "Big ones"}},
        {"op": "add", "path": "/tables/gifts/measures/words",
         "value": {"expr": "length(cast({row_count} as varchar)) + 269", "label": "Odd"}},
    )  # fmt: skip
    only = [{"field": "gifts.amount", "op": "gte", "values": [137]}]
    board = board_of(
        world.admin,
        bar("by_channel", "gifts.channel", "gifts.part", filters=only),
        kpi("odd", "gifts.words"),  # something a file cannot work out, so it stays as it is
        slicer("s_region", "donors.region"),
    )
    made = Opened(ask(world.admin, board).content)
    assert made.model["still"] == {"odd": "formula"}
    assert made.model["answers"]["tile"]["odd"]["rows"] == [[271]]
    text = made.everything()
    assert made.model["parts"]["tile"]["by_channel"]["measures"] == [
        ["gifts.part", ["/", ["of", "gifts.big"], ["nullif", ["of", COUNT], 0]]]
    ]
    for word in (
        "SELECT",
        "sql",
        "431",
        "137",
        "269",
        "{big}",
        "length",
        "snapshot",
        "parquet",
        "rls",
    ):
        assert word not in text, word
    for one in made.model["spec"]["items"]:
        assert not {"filters", "segments", "dataset"} & set(one)


def test_about_the_file(world: World) -> None:
    board = board_of(world.admin, title="Gifts: Q1/Q2 <draft> \U0001f600")
    response = ask(world.admin, board)
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    day = world.admin.app.state.settings.today().isoformat()  # type: ignore[attr-defined]
    assert f'filename="Gifts Q1 Q2 draft {day}.html"' in response.headers["content-disposition"]
    assert response.headers["content-security-policy"] == "sandbox; default-src 'none'"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"

    made = Opened(response.content)
    about = made.data["about"]
    me = ok(world.admin.get("/api/me"))
    assert (about["by"], about["today"], about["version"]) == (me["displayName"], day, 1)
    assert me["email"] not in made.everything() or me["email"] == me["displayName"]
    assert about["branding"]["name"] == "Opsis"
    assert set(made.model["asAt"]) == {"by_channel", "by_donor", "total"}
    # A page that asks for nothing from anywhere, and lets nothing in or out.
    policy = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', made.html)
    assert policy
    rules = dict(part.split(" ", 1) for part in policy[1].split("; "))
    assert rules["default-src"] == rules["connect-src"] == rules["form-action"] == "'none'"
    assert rules["script-src"].startswith("'sha256-") and "blob:" not in rules["script-src"]
    assert "<title>Gifts: Q1/Q2 &lt;draft&gt;" in made.html
    assert not re.search(r"(src|href)=\"?https?:", made.html)


def test_text_in_the_data_cannot_end_the_script(world: World) -> None:
    world.conn.execute("UPDATE r2.gifts SET channel = '</script><script>alert(1)//' WHERE id = 1")
    ok(world.admin.post(f"/api/datasets/{world.ids['gifts']}/refresh", json={}), 202)
    run_jobs(world.admin)
    made = Opened(ask(world.admin, board_of(world.admin)).content)
    assert made.html.count("</script>") == 2 and "alert(1)" not in made.html
    assert any("</script><script>alert(1)//" in values for values in made.values)


def test_an_imported_visual_goes_with_its_page(world: World) -> None:
    sent = make_package({})
    made = ok(
        world.admin.post("/api/visual-packages/uploads", files={"file": ("v.opsisviz", sent)}), 201
    )
    ok(world.admin.post(f"/api/visual-packages/uploads/{made['id']}/install"))
    bound = {"category": ["donors.region"], "value": [COUNT]}
    board = board_of(world.admin, item("bars", "test_bars", bound), kpi("total", COUNT))
    file = Opened(ask(world.admin, board).content)
    [[name, packed]] = file.data["frames"].items()
    frame = gzip.decompress(b64decode(packed)).decode()
    assert name.startswith("test_bars@") and "<script" in frame
    [used] = file.model["packages"]
    assert used["id"] == "test_bars" and used["package"]["frame"] == ""
    script = re.search(r"script-src ([^;]+);", file.html)
    assert script and script[1].count("sha256-") == 2 and "blob:" in script[1]
    assert file.cube("bars").total(COUNT) == 60


# ---- who may -------------------------------------------------------------------------


def test_editors_and_admins_may_and_viewers_only_when_allowed(world: World, db: Session) -> None:
    board = board_of(world.admin)
    ok(world.admin.post(f"/api/dashboards/{board}/publish"))
    viewer, viewer_id = person(
        world.client_for, world.admin, "see@example.test", "viewer", REGIONS, **SERVER_SIGN_IN
    )
    share(world, board, viewer_id, "viewer")

    def offered(client: TestClient) -> dict[str, bool]:
        return dict(ok(client.get(f"/api/dashboards/{board}"))["export"])

    def set_grant(grantee: str, allowed: bool | None, status: int = 200) -> Any:
        body = {"grantee": grantee, "allowed": allowed}
        return ok(world.admin.put("/api/export-access/grants", json=body), status)

    nothing = {"interactive": False, "static": False}
    assert offered(world.admin) == {"interactive": True, "static": False}
    assert offered(viewer) == nothing
    for what in ("export", "estimate"):
        refused(ask(viewer, board, what, source="published"), 403, "forbidden")

    # A yes for a group of theirs, which a no for the person, or for another group, wins over.
    members = {"name": "Fundraising", "memberIds": [viewer_id]}
    group = ok(world.admin.post("/api/groups", json=members), 201)["id"]
    set_grant(f"group:{group}", True)
    assert offered(viewer)["interactive"] is True
    assert ask(viewer, board, source="published").status_code == 200
    set_grant(f"user:{viewer_id}", False)
    assert offered(viewer) == nothing
    set_grant(f"user:{viewer_id}", None)
    set_grant(f"group:{group}", False)
    assert offered(viewer) == nothing
    set_grant(f"user:{viewer_id}", True)
    assert offered(viewer)["interactive"] is True

    # An editor can be told no. Admins see what everyone may, and why.
    share(world, board, world.vic_id)
    assert offered(world.vic)["interactive"] is True
    set_grant(f"user:{world.vic_id}", False)
    refused(ask(world.vic, board), 403, "forbidden")
    access = ok(world.admin.get("/api/export-access"))
    people = {p["email"]: (p["grant"], p["may"]) for p in access["people"]}
    assert people["vic@example.test"] == (False, False)
    assert people["see@example.test"] == (True, True)
    assert people["all@example.test"] == (None, True)
    assert access["groups"] == [{"id": group, "name": "Fundraising", "grant": False}]
    assert access["interactive"] is True and access["maxMb"] == access["defaultMaxMb"] == 25

    set_grant("user:nobody", True, 404)
    for path, body in (("grants", {"grantee": f"user:{viewer_id}", "allowed": True}), ("settings", {})):  # fmt: skip
        assert world.vic.put(f"/api/export-access/{path}", json=body).status_code == 403
    assert world.vic.get("/api/export-access").status_code == 403
    rows = db.scalars(select(AuditLog).where(AuditLog.action == "grant.changed")).all()
    assert len(rows) == 6 and {row.detail["capability"] for row in rows} == {grants.EXPORT}


def test_a_token_a_link_and_a_stranger_may_not(world: World) -> None:
    board = board_of(world.admin)
    ok(world.admin.post(f"/api/dashboards/{board}/publish"))
    body = {"name": "script", "scopes": ["read", "edit", "publish", "admin"]}
    token = ok(world.admin.post("/api/tokens", json=body), 201)["token"]
    script = world.client_for(**SERVER_SIGN_IN)
    script.headers["Authorization"] = f"Bearer {token}"
    assert ok(script.get(f"/api/dashboards/{board}"))["export"]["interactive"] is False
    for what in ("export", "estimate"):
        refused(ask(script, board, what), 403, "forbidden")
    stranger = world.client_for(**SERVER_SIGN_IN)
    refused(ask(stranger, board), 401, "not_authenticated")
    # Someone it is not shared with is told no more than that it is not there.
    assert ask(world.vic, board).status_code in (403, 404)


def test_interactive_files_can_be_switched_off(world: World, db: Session) -> None:
    board = board_of(world.admin)
    put = "/api/export-access/settings"
    assert ok(world.admin.put(put, json={"interactive": False}))["interactive"] is False
    assert ok(world.admin.get(f"/api/dashboards/{board}"))["export"]["interactive"] is False
    for what in ("export", "estimate"):
        refused(ask(world.admin, board, what), 403, "forbidden")
    ok(world.admin.put(put, json={"interactive": True}))
    assert ask(world.admin, board).status_code == 200
    changed = db.scalars(select(AuditLog).where(AuditLog.action == "settings.changed")).all()
    assert [(row.detail["from"], row.detail["to"]) for row in changed] == [(True, False), (False, True)]  # fmt: skip


def test_restricted_data_goes_only_with_its_owner_or_an_admin(world: World, db: Session) -> None:
    board = board_of(world.admin, kpi("total", COUNT))
    share(world, board, world.vic_id)
    assert ask(world.vic, board).status_code == 200
    two_steps = board_of(world.admin, bar("names", "regions.name", COUNT), filters=[])
    share(world, two_steps, world.vic_id)

    def restrict(table: str, on: bool = True) -> None:
        allowed = [f"user:{world.vic_id}"] if on else []
        body = {"restricted": on, "grants": allowed}
        ok(world.admin.put(f"/api/datasets/{world.ids[table]}/access", json=body))

    # Vic may use the data, and see it in the dashboard. Taking it out is another matter.
    restrict("gifts")
    assert ok(world.vic.post(f"/api/dashboards/{board}/data", json={"itemId": "total"}))["rows"]
    for what in ("export", "estimate"):
        error = refused(ask(world.vic, board, what), 403, "restricted_data")
        assert "'gifts'" in error["message"] and "owner" in error["message"]
    assert ask(world.admin, board).status_code == 200
    owned = select(Dataset).where(Dataset.name == "gifts")
    before = db.scalars(owned).one().created_by
    for owner, status in ((world.vic_id, 200), (before, 403)):  # its owner, who is no admin
        db.scalars(owned).one().created_by = owner
        db.commit()
        assert ask(world.vic, board).status_code == status
    restrict("gifts", False)
    assert ask(world.vic, board).status_code == 200

    # A rule of row-level security reads donors. Nothing of donors is in the file.
    restrict("donors")
    made = Opened(ask(world.vic, board).content)
    assert "donors" not in made.everything()
    # Gifts by the name of their donor's region go through donors, which the dashboard does
    # not name. Such a tile stopped working when donors became restricted, for everyone.
    made = Opened(ask(world.vic, two_steps).content)
    assert made.model["still"] == {"names": "error"} and not made.cubes
    assert "Victoria" not in made.everything()


def test_a_transform_of_restricted_data_is_restricted_too(world: World) -> None:
    sql = "SELECT channel, sum(amount) AS raised FROM gifts GROUP BY 1"
    made = steps("by_channel", sql)
    ok(world.admin.post("/api/transforms", json={"definition": made}), 201)
    run_jobs(world.admin)
    shown = bar("raised", "by_channel.channel", "by_channel.total_raised")
    board = board_of(world.admin, shown, filters=[])
    share(world, board, world.vic_id)
    body = {"restricted": True, "grants": [f"user:{world.vic_id}"]}
    ok(world.admin.put(f"/api/datasets/{world.ids['gifts']}/access", json=body))
    error = refused(ask(world.vic, board), 403, "restricted_data")
    assert "gifts" in error["message"] or "by_channel" in error["message"]
    assert ask(world.admin, board).status_code == 200


# ---- size ----------------------------------------------------------------------------


def test_the_size_is_measured_and_what_takes_it_is_named(world: World) -> None:
    board = board_of(world.admin)
    found = ok(ask(world.admin, board, "estimate"))
    size = len(ask(world.admin, board).content)
    assert abs(found["bytes"] - size) < 200 and found["capBytes"] == 25_000_000
    assert found["over"] is False and found["rlsBypassed"] is True and found["approximate"] == []
    parts = {(part["kind"], part["id"]): part for part in found["parts"]}
    assert set(parts) == {
        ("tile", "by_channel"), ("tile", "by_donor"), ("tile", "total"),
        ("slicer", "s_region"), ("control", "f_code"),
    }  # fmt: skip
    assert [part["bytes"] for part in found["parts"]] == sorted(
        (part["bytes"] for part in found["parts"]), reverse=True
    )
    # The filter by gift is what makes the file large: a row for each gift.
    widest = parts["tile", "total"]["fields"][0]
    assert (widest["field"], widest["values"]) == ("gifts.gift_code", 60)
    assert widest["for"] == [{"kind": "control", "id": "f_code"}]

    # Kept as it is now, its field is gone from every tile, and the file is smaller.
    state = {"filters": {"f_code": "G001"}}
    keep = {"filters": ["f_code"]}
    smaller = ok(ask(world.admin, board, "estimate", state=state, keep=keep))
    assert smaller["bytes"] < found["bytes"]
    kept = Opened(ask(world.admin, board, state=state, keep=keep).content)
    assert kept.cube("total").total(COUNT) == 1
    assert all("gifts.gift_code" not in cube.made["fields"] for cube in kept.cubes)
    assert kept.model["kept"] == {"controls": ["f_code"], "slicers": [], "items": []}
    assert kept.model["state"]["filters"] == state["filters"]
    assert "G002" not in kept.everything()  # not even as a value to choose

    # A tile kept as it is has its answer and no data.
    still = Opened(ask(world.admin, board, keep={"items": ["by_donor"]}).content)
    assert still.model["still"] == {"by_donor": "kept"}
    assert "by_donor" not in still.model["parts"]["tile"]
    assert len(still.model["answers"]["tile"]["by_donor"]["rows"]) == 13


def test_over_the_cap_nothing_is_made(world: World, db: Session, monkeypatch: Any) -> None:
    board = board_of(world.admin)
    monkeypatch.setattr(exports, "MEGABYTE", 1_000)
    ok(world.admin.put("/api/export-access/settings", json={"maxMb": 1}))
    found = ok(ask(world.admin, board, "estimate"))
    assert found["over"] is True and found["capBytes"] == 1_000 < found["bytes"]
    error = refused(ask(world.admin, board), 422, "export_too_big")
    assert "larger than 1 MB" in error["message"]
    db.rollback()
    assert not db.scalars(select(AuditLog).where(AuditLog.action == "dashboard.exported")).all()
    for wrong in (0, 201):
        put = world.admin.put("/api/export-access/settings", json={"maxMb": wrong})
        assert put.status_code == 422
    # Back to what .env says.
    assert ok(world.admin.put("/api/export-access/settings", json={"maxMb": None}))["maxMb"] == 25
    assert ask(world.admin, board).status_code == 200


def test_few_are_made_at_once(world: World, db: Session, monkeypatch: Any) -> None:
    board = board_of(world.admin)
    monkeypatch.setattr(exports, "WAIT_SECONDS", 0.05)
    monkeypatch.setattr(exports, "_making", threading.BoundedSemaphore(1))
    db.scalar(select(AuditLog.id).limit(1))
    with exports._turn(db):
        assert not db.in_transaction()  # who waits has no connection to the database
        refused(ask(world.admin, board), 503, "busy")
    assert ask(world.admin, board).status_code == 200


def test_few_wait_for_their_turn(world: World, db: Session, monkeypatch: Any) -> None:
    board = board_of(world.admin)
    monkeypatch.setattr(exports, "_line", threading.BoundedSemaphore(1))
    with exports._turn(db):  # another could be made at once, but there is no room to wait
        refused(ask(world.admin, board), 503, "busy")
    assert ask(world.admin, board).status_code == 200


# ---- the audit log -------------------------------------------------------------------


def test_every_file_is_audited(world: World, db: Session) -> None:
    board = board_of(world.admin)
    share(world, board, world.vic_id)
    ok(ask(world.vic, board, "estimate"))
    body = {"state": {"slicers": {"s_region": ["VIC"]}}, "keep": {"slicers": ["s_region"]}}
    response = ask(world.vic, board, **body)
    db.rollback()
    [row] = db.scalars(select(AuditLog).where(AuditLog.action == "dashboard.exported")).all()
    assert str(row.actor_id) == world.vic_id and row.target_id == board
    rows = sum(cube.made["rows"] for cube in Opened(response.content).cubes)
    assert row.detail == {
        "title": "t",
        "version": 1,
        "source": "draft",
        "format": "html",
        "layout": "desktop",
        "rows": rows,
        "bytes": len(response.content),
        "datasets": ["donors", "gifts"],
        "rlsBypassed": False,
        "kept": {"filters": [], "slicers": ["s_region"], "items": []},
    }


# ---- what an old link may have -------------------------------------------------------


def test_what_is_gone_from_the_dashboard_is_left_out(world: World) -> None:
    board = board_of(world.admin)
    state = {
        "filters": {"gone": 1, "f_code": "G003"},
        "slicers": {"gone": ["x"], "s_region": ["VIC", {"a": 1}]},
        "cross": [
            {"field": "gifts.channel", "values": ["web"], "source": "by_channel", "label": "web"},
            {"field": "gifts.amount", "values": [1], "source": "by_channel"},
            {"field": "gifts.channel", "values": ["web"], "source": "gone"},
        ],
        "grains": {"gone": "day", "by_channel": "day"},
        "page": "gone",
    }
    made = Opened(ask(world.admin, board, state=state).content)
    assert made.model["state"] == {
        "filters": {"f_code": "G003"},
        "slicers": {"s_region": ["VIC", {"a": 1}]},
        "cross": [
            {"field": "gifts.channel", "values": ["web"], "source": "by_channel", "label": "web"}
        ],
        "grains": {},
    }


def test_a_tile_that_cannot_be_read_keeps_its_message(world: World) -> None:
    board = board_of(world.admin)
    world.change({"op": "remove", "path": "/tables/gifts/measures/total_amount"})
    made = Opened(ask(world.admin, board).content)
    assert made.model["still"] == {"by_donor": "error"}
    answer = made.model["answers"]["tile"]["by_donor"]["error"]
    shown = world.admin.post(f"/api/dashboards/{board}/data", json={"itemId": "by_donor"})
    assert answer["message"] == shown.json()["error"]["message"]
    assert made.cube("total").total(COUNT) == 60


# ---- PDF and PNG ---------------------------------------------------------------------


class _Renderer(socketserver.ThreadingUnixStreamServer):
    """Stands in for the renderer: answers as it is told, and keeps what it was asked."""

    daemon_threads = True

    def __init__(self, path: str) -> None:
        self.answers: list[tuple[int, bytes]] = []
        self.asked: list[tuple[str, bytes]] = []
        super().__init__(path, _Handler)


class _Handler(BaseHTTPRequestHandler):
    def address_string(self) -> str:
        return "socket"

    def log_message(self, *_: Any) -> None:
        pass

    def do_POST(self) -> None:
        server: Any = self.server
        length = int(self.headers["Content-Length"])
        server.asked.append((self.path, self.rfile.read(length)))
        status, body = server.answers.pop(0)
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def renderer(tmp_path: Path) -> Iterator[_Renderer]:
    server = _Renderer(str(tmp_path / "render.sock"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def test_a_pdf_and_a_png(world: World, renderer: _Renderer, db: Session) -> None:
    board = board_of(world.admin)
    refused(ask(world.admin, board, format="pdf"), 404, "not_found")  # not switched on

    settings = {
        "feature_static_export": True,
        "compose_profiles": "server,render",
        "renderer_socket": renderer.server_address,
    }
    admin = admin_client(world.client_for, **{**SERVER_SIGN_IN, **settings})
    offered = ok(admin.get(f"/api/dashboards/{board}"))["export"]
    assert offered == {"interactive": True, "static": True}

    pdf, png = b"%PDF-1.7 made", b"\x89PNG\r\n\x1a\n made"
    renderer.answers += [(200, pdf), (200, png)]
    response = ask(admin, board, format="pdf")
    assert response.content == pdf and response.headers["content-type"] == "application/pdf"
    response = ask(admin, board, format="png", layout="phone", page="p2")
    assert response.content == png and '.png"' in response.headers["content-disposition"]
    [(first, sent), (second, other)] = renderer.asked
    assert first == "/render?format=pdf&width=1280&seconds=60.0"
    assert second == "/render?format=png&width=390&seconds=60.0"
    made, phone = Opened(sent), Opened(other)
    # Only what is shown goes to it: no cubes, and nothing it could work out.
    assert made.data["cubes"] == made.data["values"] == [] and made.data["view"]["pages"] == "all"
    assert made.model["answers"]["tile"]["total"]["rows"] == [[60]]
    assert phone.data["view"] == {"interactive": False, "layout": "phone", "page": "p2", "pages": "one"}  # fmt: skip
    db.rollback()
    rows = db.scalars(select(AuditLog).where(AuditLog.action == "dashboard.exported")).all()
    assert [(r.detail["format"], r.detail["layout"], r.detail["bytes"]) for r in rows] == [
        ("pdf", "desktop", len(pdf)), ("png", "phone", len(png)),
    ]  # fmt: skip

    # What comes back is believed only when it is what was asked for.
    for answer, status, code in (
        ((200, png), 502, "render_failed"),
        ((500, b'{"message": "The page did not draw."}'), 502, "render_failed"),
        ((503, b""), 503, "busy"),
        ((504, b""), 504, "render_timeout"),
    ):
        renderer.answers.append(answer)
        refused(ask(admin, board, format="pdf"), status, code)
    renderer.shutdown()
    renderer.server_close()
    refused(ask(admin, board, format="pdf"), 503, "renderer_unavailable")
    db.rollback()
    assert (
        len(db.scalars(select(AuditLog).where(AuditLog.action == "dashboard.exported")).all()) == 2
    )


# ---- the viewer ----------------------------------------------------------------------


def test_without_a_viewer_or_with_one_that_cannot_be_in_a_page(
    world: World, tmp_path: Path
) -> None:
    board = board_of(world.admin)
    bare = admin_client(world.client_for, **{**SERVER_SIGN_IN, "offline_dir": tmp_path / "none"})
    refused(ask(bare, board), 503, "not_available")
    for script, style in (("x = '</script>'", ""), ("x = '<!--'", ""), ("", "a::after{content:'</style>'}")):  # fmt: skip
        folder = tmp_path / str(len(list(tmp_path.iterdir())))
        folder.mkdir()
        (folder / "viewer.js").write_text(script)
        (folder / "viewer.css").write_text(style)
        with pytest.raises(ValueError, match="cannot be put in a page"):
            page.read_viewer(folder)
