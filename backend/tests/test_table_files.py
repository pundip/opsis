"""L4: tables for other tools, as CSV, JSON and Parquet: what is in the files, whose rows they
are, who may read them with which token, and that a file that broke off is never a whole one."""

from __future__ import annotations

import base64
import csv
import http.client
import io
import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode, urlsplit

import pyarrow.parquet as pq
import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from opsis.query.duckdb_engine import DuckDBRows
from opsis.query.engine import QueryError
from opsis.services.query import TABLE_READS
from opsis.storage import files
from tests.test_auth import SERVER_SIGN_IN, person
from tests.test_ingestion import (
    connect,
    make_dataset,
    ok,
    pg_source,
    refresh,
    run_jobs,
    settings_of,
    upload,
)
from tests.test_transforms import REGION_RULE, SECRET, World, audit, error_of, v3, world

__all__ = ["pg_source", "v3", "world"]  # fixtures

ClientFor = Callable[..., TestClient]
FORMATS = ("csv", "json", "parquet")


def read(client: TestClient, name: str, form: str = "json", **asked: Any) -> list[dict[str, Any]]:
    """The rows of a file, as the format has them."""
    response = client.get(f"/api/tables/{name}.{form}", params=asked)
    assert response.status_code == 200, response.text
    return rows_in(response.content, form)


def rows_in(content: bytes, form: str) -> list[dict[str, Any]]:
    if form == "json":
        found = json.loads(content)
    elif form == "csv":
        found = list(csv.DictReader(io.StringIO(content.decode(), newline="")))
    else:
        found = pq.read_table(io.BytesIO(content)).to_pylist()
    return found  # type: ignore[no-any-return]


def token(client: TestClient, *tables: str, scopes: tuple[str, ...] = ("read",)) -> str:
    """An access token of this person: for these tables only, if any are named."""
    body: dict[str, Any] = {"name": "Report", "scopes": list(scopes), "days": 7}
    if tables:
        known = {t["name"]: t["id"] for t in ok(client.get("/api/tables"))["tables"]}
        body["tables"] = [known[name] for name in tables]
    return str(ok(client.post("/api/tokens", json=body), 201)["token"])


def bearer(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}"}


def basic(secret: str, user: str = "report") -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{secret}".encode()).decode()}


# ---- what is in the files --------------------------------------------------------------------


@pytest.fixture
def kinds(client_for: ClientFor, pg_source: dict[str, Any]) -> TestClient:  # noqa: F811
    """A table with every type, and the values that go wrong most easily."""
    pg_source["conn"].execute(
        """CREATE TABLE src.kinds (id bigint, ratio double precision, amount numeric(12,2),
             yes boolean, day date, at timestamp, seen timestamptz, note text);
           INSERT INTO src.kinds VALUES
             (1, 0.1, 12.30, true, '2026-07-01', '2026-07-01 09:30:00',
              '2026-07-01 09:30:00+10', 'plain'),
             (9007199254740993, 'NaN', -0.05, false, '1999-12-31', '1999-12-31 23:59:59.25',
              '1999-12-31 23:59:59.25+00', E'a "quote", a comma\nand a line'),
             (3, 'Infinity', null, null, null, null, null, ''),
             (4, 1e300, 9999999999.99, null, null, null, null, null),
             (5, null, 0, null, null, null, null, '0800'),
             (6, -2.5, 1, true, '2026-02-28', '2026-02-28 00:00:00', null, 'Zoë =1+1')"""
    )
    client = client_for()
    connection = connect(client, "postgres", pg_source["config"])
    make_dataset(client, connection, "src.kinds", name="kinds")
    run_jobs(client)
    return client


def test_parquet_has_every_value_as_it_is(kinds: TestClient) -> None:
    rows = read(kinds, "kinds", "parquet", sort="id")
    assert rows[0] == {
        "id": 1, "ratio": 0.1, "amount": Decimal("12.30"), "yes": True, "day": date(2026, 7, 1),
        "at": datetime(2026, 7, 1, 9, 30), "seen": datetime(2026, 6, 30, 23, 30, tzinfo=UTC),
        "note": "plain",
    }  # fmt: skip
    assert rows[-1]["id"] == 9007199254740993 and rows[-1]["ratio"] != rows[-1]["ratio"]
    assert rows[1]["ratio"] == float("inf") and rows[1]["note"] == "" and rows[2]["note"] is None


def test_csv_and_json_say_the_same_in_words(kinds: TestClient) -> None:
    got = kinds.get("/api/tables/kinds.csv", params={"sort": "id"})
    assert got.headers["content-type"] == "text/csv; charset=utf-8"
    assert got.headers["content-disposition"] == 'attachment; filename="kinds.csv"'
    assert got.headers["cache-control"] == "no-store"
    assert got.text == (
        '"id","ratio","amount","yes","day","at","seen","note"\n'
        '1,0.1,12.30,true,2026-07-01,"2026-07-01 09:30:00","2026-06-30 23:30:00Z","plain"\n'
        '3,,,,,,,""\n'
        "4,1e+300,9999999999.99,,,,,\n"
        '5,,0.00,,,,,"0800"\n'
        '6,-2.5,1.00,true,2026-02-28,"2026-02-28 00:00:00",,"Zoë =1+1"\n'
        '9007199254740993,,-0.05,false,1999-12-31,"1999-12-31 23:59:59.25",'
        '"1999-12-31 23:59:59.25Z","a ""quote"", a comma\nand a line"\n'
    )
    marked = kinds.get("/api/tables/kinds.csv", params={"bom": "true"})
    assert marked.content[:3] == b"\xef\xbb\xbf" and marked.content[3:7] == b'"id"'

    rows = read(kinds, "kinds", "json", sort="id")
    assert rows[0] == {
        "id": 1, "ratio": 0.1, "amount": 12.3, "yes": True, "day": "2026-07-01",
        "at": "2026-07-01 09:30:00", "seen": "2026-06-30 23:30:00Z", "note": "plain",
    }  # fmt: skip
    assert rows[1]["ratio"] is None and rows[-1]["ratio"] is None  # JSON has no infinity
    assert rows[-1]["id"] == 9007199254740993
    assert rows[-1]["note"] == 'a "quote", a comma\nand a line'


def test_columns_filters_and_order_come_with_the_address(kinds: TestClient) -> None:
    rows = read(kinds, "kinds", columns="note, id", filter=["id:gte:3", "id:lt:100"], sort="-id")
    assert rows == [
        {"note": "Zoë =1+1", "id": 6}, {"note": "0800", "id": 5},
        {"note": None, "id": 4}, {"note": "", "id": 3},
    ]  # fmt: skip

    def ids(*filters: str) -> list[int]:
        found = read(kinds, "kinds", columns="id", filter=list(filters), sort="id")
        return [row["id"] for row in found]

    assert ids("note:null") == [4] and ids("yes:eq:true") == [1, 6]
    assert ids("note:in:plain|0800") == [1, 5] and ids("day:gte:2026-02-28") == [1, 6]
    assert ids("seen:lt:2026-07-01T00:00:00+10:00", "seen:notnull") == [9007199254740993]
    assert ids("seen:gte:2026-07-01T09:30:00+10:00") == [1]
    assert ids("note:contains:ZOË") == [6] and ids("amount:eq:-0.05") == [9007199254740993]

    for asked, says in (
        ({"columns": "id,nope"}, "There is no column 'nope'."),
        ({"sort": "-nope"}, "There is no column 'nope'."),
        ({"filter": "nope:eq:1"}, "does not start with the name of a column"),
        ({"filter": "id:like:1"}, "Use one of: eq"),
        ({"filter": "id:eq:x'; DROP"}, "is not a integer value"),
    ):
        for form in FORMATS:
            wrong = error_of(kinds.get(f"/api/tables/kinds.{form}", params=asked), 422)
            assert says in wrong["details"][0]["message"]
    assert error_of(kinds.get("/api/tables/kinds.xlsx"), 404)
    assert error_of(kinds.get("/api/tables/nope.csv"), 404)
    assert kinds.get("/api/tables/kinds.csv?limit=0").status_code == 422


def test_names_of_columns_that_look_like_something_else(client_for: ClientFor) -> None:
    client = client_for()
    content = b'"Last, first",a:b,-x,"it\'s ""so"""\nSmith,1,2,3\nJones,4,5,6\n'
    config = {"file": upload(client, "odd.csv", content)["file"]}
    make_dataset(client, connect(client, "file", config), "odd", name="odd")
    run_jobs(client)
    for form in FORMATS:
        rows = read(client, "odd", form, sort="-x")
        assert [list(r) for r in rows] == [["Last, first", "a:b", "-x", 'it\'s "so"']] * 2
        rows = read(
            client, "odd", form, columns=["Last, first", "a:b"], filter="a:b:gte:2",
            sort=["Last, first"],
        )  # fmt: skip
        assert [[str(v) for v in r.values()] for r in rows] == [["Jones", "4"]]


def test_an_empty_table_still_has_its_columns(kinds: TestClient) -> None:
    def whole(form: str) -> bytes:
        found = kinds.get(f"/api/tables/kinds.{form}?filter=id:eq:0&columns=id,day")
        assert found.status_code == 200
        return found.content

    assert whole("csv") == b'"id","day"\n' and json.loads(whole("json")) == []
    table = pq.read_table(io.BytesIO(whole("parquet")))
    assert table.num_rows == 0 and table.column_names == ["id", "day"]


def test_the_list_says_what_there_is(kinds: TestClient) -> None:
    found = ok(kinds.get("/api/tables"))["tables"]
    assert [t["name"] for t in found] == ["kinds"]
    assert found[0] == ok(kinds.get("/api/tables/kinds"))
    assert found[0]["addresses"]["csv"] == "http://localhost:8080/api/tables/kinds.csv"
    types = {c["name"]: c["type"] for c in found[0]["columns"]}
    assert types["amount"] == "decimal" and types["day"] == "date" and types["id"] == "integer"
    zones = [c for c in found[0]["columns"] if "timezone" in c]
    assert zones == [{"name": "seen", "type": "timestamp", "timezone": "UTC"}]


# ---- in parts ---------------------------------------------------------------------------------


def test_parts_fit_together(world: World, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """Read a part at a time, a table has each row once: also in a table of many files, for
    somebody whose rows come through a relationship, and in an order with many equals."""
    monkeypatch.setattr(files, "ROWS_PER_FILE", 1_500)
    world.conn.execute(
        """CREATE TABLE v3.visits AS SELECT n AS visit, 1 + n % 6 AS donor_id, n % 5 AS many,
             md5(n::text) AS words FROM generate_series(1, 20000) n"""
    )
    made = make_dataset(world.admin, world.connection, "v3.visits", name="visits")
    world.ids["visits"] = made["id"]
    run_jobs(world.admin)
    world.relate(
        "visit_donor",
        {
            "from": {"table": "visits", "columns": ["donor_id"]},
            "to": {"table": "donors", "columns": ["donor_id"]},
        },
    )
    world.rule("donors", REGION_RULE)
    whole = read(world.vic, "visits")
    assert 0 < len(whole) < 20_000 and {r["donor_id"] for r in whole} == {3, 6}
    for sort, form in (("", "json"), ("many", "csv"), ("-many,words", "parquet")):
        found: list[dict[str, Any]] = []
        version = ""
        while True:
            asked = {"limit": 777, "offset": len(found), "sort": sort, "version": version}
            got = world.vic.get(f"/api/tables/visits.{form}", params=asked)
            assert got.status_code == 200, got.text
            version = got.headers["opsis-version"]
            rows = rows_in(got.content, form)
            found += rows
            if len(rows) < 777:
                break
        assert sorted(int(r["visit"]) for r in found) == sorted(r["visit"] for r in whole)
        if sort:
            order = [int(r["many"]) * (-1 if sort.startswith("-") else 1) for r in found]
            assert order == sorted(order)

    world.conn.execute("DELETE FROM v3.visits WHERE visit < 10")
    refresh(world.admin, world.ids["visits"])
    late = world.vic.get(f"/api/tables/visits.csv?limit=777&offset=777&version={version}")
    assert error_of(late, 409)["code"] == "data_changed"


# ---- whose rows ---------------------------------------------------------------------------------


def test_everybody_gets_their_own_rows_in_every_format(world: World) -> None:  # noqa: F811
    """Row-level security holds for the table, for a transform of it, for whoever asks with a
    filter for what they may not see, and for every way to sign in."""
    world.rule("gifts", REGION_RULE)
    world.make("arts", "SELECT gift_id, region, note, amount FROM gifts")
    keys = bearer(token(world.vic)), basic(token(world.vic, "gifts", "arts"))
    for table in ("gifts", "arts"):
        for form in FORMATS:
            own = [3, 6, 9, 12]
            assert [int(r["gift_id"]) for r in read(world.vic, table, form, sort="gift_id")] == own
            assert len(read(world.everywhere, table, form)) == 12
            for asked in ({}, {"filter": "region:ne:VIC"}, {"sort": "-note", "limit": 50}):
                for headers in ({}, *keys):
                    got = world.vic.get(
                        f"/api/tables/{table}.{form}", params=asked, headers=headers
                    )
                    assert got.status_code == 200, got.text
                    assert SECRET.encode() not in got.content
                    assert len(rows_in(got.content, form)) == (0 if "filter" in asked else 4)
    # The role has to be in the rule for it to count: an admin has every row.
    assert len(read(world.admin, "gifts", "csv")) == 12


def test_who_may_read(client_for: ClientFor, world: World) -> None:  # noqa: F811
    # A viewer reads no tables, also with the right to export, which is then for dashboards.
    viewer, viewer_id = person(
        client_for, world.admin, "view@example.test", "viewer", **SERVER_SIGN_IN
    )
    for allowed in (False, True):
        grant = {"grantee": f"user:{viewer_id}", "allowed": allowed}
        ok(world.admin.put("/api/export-access/grants", json=grant))
        for path in ("/api/tables", "/api/tables/gifts", "/api/tables/gifts.csv"):
            assert error_of(viewer.get(path), 403)["code"] == "forbidden"
    assert ok(world.vic.get("/api/tables"))["tables"]

    # Restricted data is used by those on its list, and taken out by its owner and admins only,
    # as with a dashboard. A transform that reads it is no way around that.
    world.make("arts", "SELECT gift_id, region FROM gifts")
    assert len(read(world.everywhere, "arts")) == 12
    world.restrict("gifts", world.everywhere_id)
    for table in ("gifts", "arts"):
        for path in (f"/api/tables/{table}.csv", f"/api/tables/{table}"):
            assert error_of(world.vic.get(path), 403)["code"] == "dataset_forbidden"
            held = error_of(world.everywhere.get(path), 403)
            assert held["code"] == "restricted_data"
            assert held["message"].startswith(f"The table {table} uses restricted data: 'gifts'")
        assert len(read(world.admin, table)) == 12
    for client in (world.vic, world.everywhere):
        open_to_them = [t["name"] for t in ok(client.get("/api/tables"))["tables"]]
        assert open_to_them == ["a_codes", "donors"]
    assert world.count(world.everywhere, "gifts") == 12

    # An admin decides who takes data out of Opsis, with a token too.
    key = bearer(token(world.vic, "donors"))
    assert world.vic.get("/api/tables/donors.csv", headers=key).status_code == 200
    grant = {"grantee": f"user:{world.vic_id}", "allowed": False}
    ok(world.admin.put("/api/export-access/grants", json=grant))
    for headers in ({}, key):
        for path in ("/api/tables", "/api/tables/donors.csv"):
            refused = error_of(world.vic.get(path, headers=headers), 403)
            assert refused["code"] == "export_forbidden"


def test_the_address_can_be_switched_off(client_for: ClientFor) -> None:
    client = client_for(feature_table_api=False)
    assert ok(client.get("/api/config"))["features"]["tableApi"] is False
    assert client.get("/api/tables").status_code == 404
    assert client.get("/api/tables/gifts.csv").status_code == 404


# ---- tokens ------------------------------------------------------------------------------------


def test_a_token_for_chosen_tables_opens_nothing_else(
    client_for: ClientFor, world: World, db: Session  # noqa: F811
) -> None:  # fmt: skip
    limited = token(world.vic, "gifts")
    fresh = client_for(csrf=False, **world.settings)  # a tool, without a session
    for key in (bearer(limited), basic(limited), basic(limited, "")):
        assert [t["name"] for t in ok(fresh.get("/api/tables", headers=key))["tables"]] == ["gifts"]
        assert fresh.get("/api/tables/gifts.parquet", headers=key).status_code == 200
        for name in ("donors", "nope"):  # no word on whether there is such a table
            no = error_of(fresh.get(f"/api/tables/{name}.csv", headers=key), 403)
            assert no["message"] == f"This access token does not open the table {name!r}."

    everywhere_else = ["/api/me", "/api/datasets", f"/api/datasets/{world.ids['gifts']}/preview",
                       "/api/dashboards", "/api/model", "/api/tokens"]  # fmt: skip
    for path in everywhere_else:
        assert error_of(fresh.get(path, headers=bearer(limited)), 401)["code"] == "invalid_token"
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert fresh.post("/mcp", json=body, headers=bearer(limited)).status_code == 401
    # A basic sign-in works for tables and nowhere else.
    unlimited = token(world.vic, scopes=("read", "edit"))
    assert fresh.get("/api/datasets", headers=bearer(unlimited)).status_code == 200
    assert fresh.get("/api/datasets", headers=basic(unlimited)).status_code == 401
    assert fresh.get("/api/tables/donors.csv", headers=basic(unlimited)).status_code == 200
    no_read = token(world.vic, scopes=("edit",))
    assert error_of(fresh.get("/api/tables/gifts.csv", headers=bearer(no_read)), 403)

    made = audit(db, "token.created")[0]
    assert made.detail["tables"] == ["gifts"] and made.detail["scopes"] == ["read"]
    mine = ok(world.vic.get("/api/tokens"))["tokens"]
    by_tables = {json.dumps(t["tables"]): t["id"] for t in mine}
    assert set(by_tables) == {json.dumps([{"id": world.ids["gifts"], "name": "gifts"}]), "null"}

    # Another table of the same name is another table.
    ok(world.admin.delete(f"/api/datasets/{world.ids['gifts']}"), 204)
    make_dataset(world.admin, world.connection, "v3.gifts", name="gifts")
    run_jobs(world.admin)
    assert error_of(fresh.get("/api/tables/gifts.csv", headers=bearer(limited)), 403)
    gone = [t["tables"] for t in ok(world.vic.get("/api/tokens"))["tokens"] if t["tables"]]
    assert gone == [[{"id": world.ids["gifts"], "name": None}]]
    ids = {json.dumps(t["tables"]): t["id"] for t in ok(world.vic.get("/api/tokens"))["tokens"]}
    revoked = next(ids[k] for k in ids if k != "null")
    ok(world.vic.post(f"/api/tokens/{revoked}/revoke"))
    assert fresh.get("/api/tables", headers=bearer(limited)).status_code == 401


def test_only_tables_that_the_owner_may_use(world: World) -> None:  # noqa: F811
    world.restrict("donors", world.everywhere_id)
    body: dict[str, Any] = {"name": "Report", "scopes": ["read"], "days": 7}
    for change in (
        {"tables": [world.ids["donors"]]},
        {"tables": ["00000000-0000-0000-0000-000000000000"]},
        {"tables": []},
        {"tables": [world.ids["gifts"]], "scopes": ["read", "edit"]},
    ):
        assert world.vic.post("/api/tokens", json={**body, **change}).status_code == 422
    # Losing the table closes the token.
    key = bearer(token(world.vic, "gifts"))
    assert world.vic.get("/api/tables/gifts.csv", headers=key).status_code == 200
    world.restrict("gifts", world.everywhere_id)
    assert error_of(world.vic.get("/api/tables/gifts.csv", headers=key), 403)
    assert ok(world.vic.get("/api/tables", headers=key))["tables"] == []


def test_a_tool_is_told_how_to_sign_in_and_a_browser_is_not(
    client_for: ClientFor, world: World  # noqa: F811
) -> None:  # fmt: skip
    """A browser that is told opens a window of its own that asks for a name and a password."""
    nobody = client_for(csrf=False, **world.settings)
    path = "/api/tables/gifts.csv"
    wrong = [{}, bearer("opsis_pat_wrong"), basic("opsis_pat_wrong"),
             {"Authorization": "Basic %%%"}, {"Authorization": "Digest x"}]  # fmt: skip
    for headers in wrong:
        refused = nobody.get(path, headers=headers)
        assert refused.status_code == 401
        assert refused.headers["www-authenticate"].startswith("Basic ")
        page = nobody.get(path, headers={**headers, "User-Agent": "Mozilla/5.0 (X11) Firefox/140"})
        assert page.status_code == 401 and "www-authenticate" not in page.headers


# ---- the audit log -------------------------------------------------------------------------------


def test_every_file_is_in_the_audit_log(world: World, db: Session) -> None:  # noqa: F811
    world.rule("gifts", REGION_RULE)
    secret = token(world.vic, "gifts")
    ok(world.vic.get("/api/tables"))
    read(world.vic, "gifts", "csv")
    asked = {"columns": "gift_id", "filter": "note:eq:about a person", "limit": 5}
    got = world.vic.get("/api/tables/gifts.parquet", params=asked, headers=bearer(secret))
    assert got.status_code == 200
    error_of(world.vic.get("/api/tables/gifts.csv?columns=nope"), 422)
    entries = audit(db, "table.read")
    assert [e.detail for e in entries] == [
        {"table": "gifts", "format": "csv"},
        {"table": "gifts", "format": "parquet", "columns": ["gift_id"], "filters": ["note:eq"],
         "limit": 5, "offset": 0, "token": secret[:16]},
    ]  # fmt: skip
    assert all(str(e.actor_id) == world.vic_id for e in entries)
    assert entries[0].target_id == world.ids["gifts"] and entries[0].ip


# ---- a real server ----------------------------------------------------------------------------------


@contextmanager
def serving(client: TestClient) -> Iterator[str]:
    """The same app on a port: the test client does not show how an answer ends."""
    config = uvicorn.Config(
        client.app, host="127.0.0.1", port=0, lifespan="off", log_level="critical"
    )  # type: ignore[arg-type]
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.02)
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=20)


def fetch(host: str, path: str, **asked: Any) -> bytes:
    """Raises http.client.IncompleteRead when the answer breaks off."""
    connection = http.client.HTTPConnection(host, timeout=60)
    try:
        connection.request("GET", f"{path}?{urlencode(asked)}" if asked else path)
        response = connection.getresponse()
        content = response.read()
        assert response.status == 200, content
        return content
    finally:
        connection.close()


def free_slots(client: TestClient) -> int:
    readers = client.app.state.query_runtime.readers  # type: ignore[attr-defined]
    taken = 0
    while readers.acquire(blocking=False):
        taken += 1
    for _ in range(taken):
        readers.release()
    return taken


@pytest.fixture
def large(client_for: ClientFor, pg_source: dict[str, Any]) -> TestClient:  # noqa: F811
    """250,000 rows, about 35 MB as CSV: more than what fits into the buffers on the way."""
    pg_source["conn"].execute(
        """CREATE TABLE src.large AS SELECT n AS id, n % 97 AS part, repeat(md5(n::text), 4)
             AS words FROM generate_series(1, 250000) n"""
    )
    client = client_for()
    connection = connect(client, "postgres", pg_source["config"])
    make_dataset(client, connection, "src.large", name="large")
    run_jobs(client)
    return client


def test_a_whole_table_arrives_and_a_broken_one_never_looks_whole(
    large: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    with serving(large) as host:
        for form in FORMATS:
            rows = rows_in(fetch(host, f"/api/tables/large.{form}"), form)
            assert len(rows) == 250_000
            assert sum(int(r["id"]) for r in rows) == 250_000 * 250_001 // 2
        taken = iter(range(10_000))
        original = DuckDBRows.next

        def breaks(self: DuckDBRows) -> Any:
            if next(taken) % 3 == 2:
                raise QueryError("the disk went away")
            return original(self)

        monkeypatch.setattr(DuckDBRows, "next", breaks)
        for form in FORMATS:
            with pytest.raises(http.client.IncompleteRead):
                fetch(host, f"/api/tables/large.{form}")
        monkeypatch.undo()
        assert free_slots(large) == TABLE_READS
        # The end of an HTTP/1.0 answer is the end of the connection, broken or not.
        address, port = host.split(":")
        with socket.create_connection((address, int(port)), timeout=30) as old:
            old.sendall(b"GET /api/tables/large.csv HTTP/1.0\r\n\r\n")
            assert b" 505 " in old.recv(1000)
        assert len(fetch(host, "/api/tables/large.csv", limit=10).splitlines()) == 11


def test_reading_stops_when_nobody_takes_it(large: TestClient) -> None:
    """More than one file at a time waits for a slot, and a slot is free again soon after
    the other side is gone."""
    with serving(large) as host:
        address, port = host.split(":")
        readers = []
        for _ in range(TABLE_READS):
            reader = socket.create_connection((address, int(port)), timeout=30)
            reader.sendall(f"GET /api/tables/large.json HTTP/1.1\r\nHost: {host}\r\n\r\n".encode())
            assert reader.recv(1000).startswith(b"HTTP/1.1 200")
            readers.append(reader)
        assert free_slots(large) == 0
        waiting: list[bytes] = []
        late = threading.Thread(
            target=lambda: waiting.append(fetch(host, "/api/tables/large.csv", limit=5))
        )
        late.start()
        time.sleep(1)
        assert not waiting
        for reader in readers:
            reader.close()
        late.join(timeout=20)
        assert waiting and len(waiting[0].splitlines()) == 6
        end = time.monotonic() + 20
        while free_slots(large) < TABLE_READS and time.monotonic() < end:
            time.sleep(0.1)
        assert free_slots(large) == TABLE_READS


def test_a_busy_server_says_when_to_come_back(
    kinds: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("opsis.api.tables.TURN_SECONDS", 0.3)
    readers = kinds.app.state.query_runtime.readers  # type: ignore[attr-defined]
    for _ in range(TABLE_READS):
        assert readers.acquire(blocking=False)
    busy = kinds.get("/api/tables/kinds.csv")
    assert error_of(busy, 503)["code"] == "busy" and busy.headers["retry-after"] == "15"
    for _ in range(TABLE_READS):
        readers.release()
    assert len(read(kinds, "kinds")) == 6 and free_slots(kinds) == TABLE_READS


def test_a_reading_has_a_time_limit(large: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Before the first row that is an answer with a reason; after it, a file without an end."""
    settings = settings_of(large)
    original = DuckDBRows.open

    def slow(self: DuckDBRows) -> Any:
        self._sql = "SELECT count(*) AS n FROM range(100000000000) a"
        return original(self)

    monkeypatch.setattr(settings, "table_read_max_minutes", 0.01)
    with serving(large) as host:
        monkeypatch.setattr(DuckDBRows, "open", slow)
        started = time.monotonic()
        with pytest.raises(AssertionError, match="took longer than 0.01 minutes"):
            fetch(host, "/api/tables/large.csv")
        assert time.monotonic() - started < 15
        monkeypatch.setattr(DuckDBRows, "open", original)

        address, port = host.split(":")
        reader = socket.create_connection((address, int(port)), timeout=30)
        reader.sendall(f"GET /api/tables/large.csv HTTP/1.1\r\nHost: {host}\r\n\r\n".encode())
        time.sleep(2)
        content = b""
        while piece := reader.recv(1_000_000):
            content += piece
        reader.close()
        assert content.startswith(b"HTTP/1.1 200") and not content.endswith(b"0\r\n\r\n")
    assert free_slots(large) == TABLE_READS
    assert urlsplit(settings.public_base_url).hostname
