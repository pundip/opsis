"""Transforms, SQL Lab, the Table view, lineage and the agent's SQL (V3: BUILD_BRIEF_V2
4.1 to 4.4, ADR-032 R3 to R6, V2_DESIGN 3.2 and 3.5), end to end on the test Postgres.

What SQL may run at all (the four gates) is tested without a database in
test_transform_gates.py. Here: saving, building and versioning transforms; chains of
builds after a refresh; failed builds and who sees their details; every row of the 3.2
table and the other 3.5 cases of rules carried onto a transform (R3), replaced (R4),
read as the person (R5) and restrictions inherited (R6); SQL Lab; the Table view;
lineage; the MCP tools; and the assistant writing SQL that only the person saves.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import psycopg
import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from opsis.assistant import loop
from opsis.db.models import AuditLog
from opsis.settings import Settings
from tests.test_assistant import FakeModel, use
from tests.test_auth import SERVER_SIGN_IN, admin_client, person
from tests.test_ingestion import connect, make_dataset, ok, refresh, run_jobs
from tests.test_mcp import Mcp
from tests.test_query_api import query

ClientFor = Callable[..., TestClient]

VIC = {"regions": ["VIC"], "funds": ["Arts"]}
EVERYWHERE = {"regions": ["VIC", "NSW", "QLD"], "funds": ["Arts", "Health"]}
REGION_RULE = [{"filter": "region IN {{ user.attributes.regions }}"}]
FUND_RULE = [{"filter": "fund IN {{ user.attributes.funds }}"}]
# The note of every NSW gift. vic may never see anything of those rows.
SECRET = "SECRET-NSW"


@pytest.fixture
def v3(migrated_db: Settings) -> Iterator[dict[str, Any]]:
    """gifts, donors and a_codes in the test Postgres.

    Gifts 1 to 12 are in VIC (3, 6, 9, 12), NSW (1, 4, 7, 10) and QLD (2, 5, 8, 11), for
    Arts when even and Health when odd, from donors 1 to 4, coded A1 (VIC), A2 (NSW)
    and A3 (QLD), worth 10 times their number. Every NSW gift's note is SECRET-NSW.
    Donors 3 and 6 are in VIC. a_codes' codes have stray spaces, as typed codes do.
    """
    config = {
        "host": migrated_db.postgres_host,
        "port": migrated_db.postgres_port,
        "database": migrated_db.postgres_db,
        "user": migrated_db.postgres_user,
        "password": migrated_db.postgres_password.get_secret_value(),
    }
    conninfo = {k if k != "database" else "dbname": v for k, v in config.items()}
    with psycopg.connect(**conninfo, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS v3 CASCADE")
        conn.execute("CREATE SCHEMA v3")
        conn.execute(
            """CREATE TABLE v3.gifts (gift_id integer PRIMARY KEY, donor_id integer,
                 region text, fund text, code text, amount numeric(10,2), note text)"""
        )
        conn.execute(
            """INSERT INTO v3.gifts
               SELECT n, 1 + n % 4, (ARRAY['VIC','NSW','QLD'])[1 + n % 3],
                      (ARRAY['Arts','Health'])[1 + n % 2], 'A' || (1 + n % 3), n * 10,
                      CASE WHEN n % 3 = 1 THEN 'SECRET-NSW' ELSE 'note ' || n END
               FROM generate_series(1, 12) n"""
        )
        conn.execute(
            "CREATE TABLE v3.donors (donor_id integer PRIMARY KEY, name text, tier text, "
            "region text)"
        )
        conn.execute(
            """INSERT INTO v3.donors
               SELECT n, 'Donor ' || n, (ARRAY['gold','silver'])[1 + n % 2],
                      (ARRAY['VIC','NSW','QLD'])[1 + n % 3]
               FROM generate_series(1, 6) n"""
        )
        conn.execute("CREATE TABLE v3.a_codes (code text, label text)")
        conn.execute(
            "INSERT INTO v3.a_codes VALUES ('A1  ', 'Annual fund'), (' A2', 'Appeal'), "
            "('A3 ', 'Bequest')"
        )
        yield {"config": config, "conn": conn}
        conn.execute("DROP SCHEMA IF EXISTS v3 CASCADE")


class World:
    """The three tables as datasets, an admin, and two editors: vic sees VIC and Arts,
    everywhere sees every region and fund. Server mode, as on the real server."""

    def __init__(self, client_for: ClientFor, v3: dict[str, Any], **settings: Any) -> None:
        self.client_for = client_for
        self.settings = {**SERVER_SIGN_IN, **settings}
        self.conn = v3["conn"]
        self.admin = admin_client(client_for, **self.settings)
        self.connection = connect(self.admin, "postgres", v3["config"])
        self.ids = {
            table: make_dataset(self.admin, self.connection, f"v3.{table}", name=table)["id"]
            for table in ("gifts", "donors", "a_codes")
        }
        run_jobs(self.admin)
        self.vic, self.vic_id = person(
            client_for, self.admin, "vic@example.test", "editor", VIC, **self.settings
        )
        self.everywhere, self.everywhere_id = person(
            client_for, self.admin, "all@example.test", "editor", EVERYWHERE, **self.settings
        )

    def change(
        self, *ops: dict[str, Any], status: int = 200, client: TestClient | None = None
    ) -> Any:
        client = client or self.admin
        version = ok(client.get("/api/model"))["version"]
        body = {"ops": list(ops), "baseVersion": version}
        return ok(client.patch("/api/model", json=body), status)

    def rule(
        self,
        table: str,
        rules: list[dict[str, Any]],
        status: int = 200,
        client: TestClient | None = None,
    ) -> Any:
        op = {"op": "add", "path": f"/tables/{table}/rls", "value": rules}
        return self.change(op, status=status, client=client)

    def relate(self, rid: str, rel: dict[str, Any]) -> Any:
        return self.change({"op": "add", "path": f"/relationships/{rid}", "value": rel})

    def make(self, name: str, *sqls: str, client: TestClient | None = None) -> dict[str, Any]:
        """A transform of these steps, saved and built."""
        body = {"definition": steps(name, *sqls)}
        made = ok((client or self.admin).post("/api/transforms", json=body), 201)
        self.ids[name] = made["id"]
        run_jobs(self.admin)
        return made  # type: ignore[no-any-return]

    def save(self, name: str, *sqls: str, base: int) -> dict[str, Any]:
        """A new version of a transform, built."""
        body = {"definition": steps(name, *sqls), "baseVersion": base}
        saved = ok(self.admin.put(f"/api/transforms/{self.ids[name]}", json=body))
        run_jobs(self.admin)
        return saved  # type: ignore[no-any-return]

    def rows(self, client: TestClient, name: str, **body: Any) -> dict[str, Any]:
        """A page of the Table view: the rows of `name` that `client` may see."""
        path = f"/api/datasets/{self.ids[name]}/rows"
        return ok(client.post(path, json={"limit": 500, **body}))  # type: ignore[no-any-return]

    def count(self, client: TestClient, name: str) -> int:
        return int(self.rows(client, name, limit=1)["rowCount"])

    def column(self, client: TestClient, name: str, column: str, **body: Any) -> list[Any]:
        found = self.rows(client, name, **body)
        index = [c["name"] for c in found["columns"]].index(column)
        return [row[index] for row in found["rows"]]

    def build_jobs(self, name: str) -> list[dict[str, Any]]:
        """The builds of a transform, newest first."""
        jobs = ok(self.admin.get(f"/api/jobs?datasetId={self.ids[name]}&limit=50"))
        return [j for j in jobs if j["type"] == "transform.build"]

    def let_use_workspace_key(self, user_id: str) -> None:
        """An admin lets this person ask the assistant on the workspace's key."""
        grant = {"grantee": f"user:{user_id}", "allowed": True}
        ok(self.admin.put("/api/assistant-access/grants", json=grant))

    def restrict(self, name: str, *user_ids: str) -> Any:
        body = {"restricted": True, "grants": [f"user:{u}" for u in user_ids]}
        return ok(self.admin.put(f"/api/datasets/{self.ids[name]}/access", json=body))


@pytest.fixture
def world(client_for: ClientFor, v3: dict[str, Any]) -> World:
    return World(client_for, v3, feature_sql_lab=True)


def steps(name: str, *sqls: str) -> dict[str, Any]:
    """A definition whose steps are these SELECTs (each may read the one before as prev)."""
    return {
        "name": name,
        "mode": "steps",
        "steps": [
            {"id": f"s{i}", "name": f"Step {i}", "sql": sql} for i, sql in enumerate(sqls, 1)
        ],
    }


def num(values: list[Any]) -> list[float]:
    """Decimals come back as text, so as not to lose digits."""
    return [float(v) for v in values]


def error_of(response: Any, status: int) -> dict[str, Any]:
    assert response.status_code == status, response.text
    return response.json()["error"]  # type: ignore[no-any-return]


def audit(db: Session, action: str) -> list[AuditLog]:
    db.rollback()  # see what the app committed since
    found = db.scalars(select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.id))
    return list(found.all())


def ask_sql(client: TestClient, **body: Any) -> list[tuple[str, Any]]:
    """Ask the agent for SQL (POST /api/assistant/sql) and read the whole stream."""
    response = client.post("/api/assistant/sql", json=body)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = []
    for chunk in response.text.split("\n\n"):
        lines = [line for line in chunk.split("\n") if line and not line.startswith(":")]
        if lines:
            name = lines[0].removeprefix("event: ")
            events.append((name, json.loads(lines[1].removeprefix("data: "))))
    return events


def proposes(sql: str, why: str) -> Callable[[dict[str, Any]], Any]:
    """A model turn that proposes SQL."""
    return lambda body: ([("call", "propose_sql", {"sql": sql, "explanation": why})], "tool_use")


def kpi_dashboard(client: TestClient, table: str, title: str) -> str:
    item = {"id": "k", "visual": "kpi", "position": {"x": 0, "y": 0, "w": 3, "h": 3},
            "dataset": table, "bindings": {"value": [f"{table}.row_count"]}}  # fmt: skip
    spec = {"specVersion": 2, "title": title, "layout": {"columns": 12, "rowHeight": 40},
            "filters": [], "items": [item]}  # fmt: skip
    made = ok(client.post("/api/dashboards", json={"title": title, "spec": spec}), 201)
    return str(made["id"])


# ---- saving, building, versions ----------------------------------------------------------


def test_a_transform_is_saved_built_read_versioned_and_restored(world: World) -> None:
    admin = world.admin
    first = steps(
        "gifts_clean",
        "SELECT * FROM gifts",
        "SELECT gift_id, fund, amount FROM prev WHERE amount > 50",
    )
    made = ok(
        admin.post("/api/transforms", json={"definition": first, "message": "Big gifts"}), 201
    )
    assert made["kind"] == "transform" and made["version"] == 1 and made["inputs"] == ["gifts"]
    assert made["next"]["problem"] is None and made["next"]["job"]["status"] == "queued"
    assert made["versionEntry"]["message"] == "Big gifts" and made["builtVersion"] is None
    tid = world.ids["gifts_clean"] = made["id"]
    run_jobs(admin)

    # Built from the version saved, from the snapshot of gifts it read (provenance).
    found = ok(admin.get(f"/api/transforms/{tid}"))
    assert found["builtVersion"] == 1 and found["snapshot"]["rowCount"] == 7
    gifts_snapshot = ok(admin.get(f"/api/datasets/{world.ids['gifts']}"))["snapshot"]["id"]
    assert found["builtInputs"] == {"gifts": gifts_snapshot}
    assert [c["name"] for c in found["snapshot"]["columns"]] == ["gift_id", "fund", "amount"]
    assert found["lastJob"]["type"] == "transform.build"
    assert found["lastJob"]["status"] == "succeeded"

    # It reads as any dataset does: the Table view, previews, queries and the list.
    biggest = world.column(
        admin, "gifts_clean", "amount", sort=[{"column": "amount", "desc": True}]
    )
    assert num(biggest[:3]) == [120, 110, 100]
    assert len(ok(admin.get(f"/api/datasets/{tid}/preview"))["rows"]) == 7
    counted = query(admin, {"dataset": "gifts_clean", "measures": ["gifts_clean.row_count"]})
    assert counted["rows"] == [[7]]
    assert [t["name"] for t in ok(admin.get("/api/transforms"))] == ["gifts_clean"]

    # Each save is a version; a save over a newer version is refused.
    whole = "SELECT gift_id, fund, CAST(amount AS INTEGER) AS amount FROM prev"
    second = {**first, "steps": [*first["steps"], {"id": "s3", "name": "Whole", "sql": whole}]}
    body = {"definition": second, "baseVersion": 1, "message": "Whole dollars"}
    saved = ok(admin.put(f"/api/transforms/{tid}", json=body))
    assert saved["version"] == 2 and saved["builtVersion"] == 1
    stale = admin.put(f"/api/transforms/{tid}", json={"definition": first, "baseVersion": 1})
    assert error_of(stale, 409)["code"] == "version_conflict"
    run_jobs(admin)
    assert ok(admin.get(f"/api/transforms/{tid}"))["builtVersion"] == 2
    versions = ok(admin.get(f"/api/transforms/{tid}/versions"))
    assert [(v["version"], v["message"], v["authorType"]) for v in versions] == [
        (2, "Whole dollars", "user"),
        (1, "Big gifts", "user"),
    ]
    diff = ok(admin.get(f"/api/transforms/{tid}/diff", params={"from": 1, "to": 2}))
    assert diff["changes"] == [{"step": "s3", "name": "Whole", "change": "added"}]
    old = ok(admin.get(f"/api/transforms/{tid}/versions/1"))
    assert [s["sql"] for s in old["definition"]["steps"]] == [s["sql"] for s in first["steps"]]

    # Restoring saves the old version again, as the newest, and builds it.
    restored = ok(admin.post(f"/api/transforms/{tid}/versions/1/restore"))
    assert restored["version"] == 3
    assert restored["versionEntry"]["message"] == "Restored version 1"
    run_jobs(admin)
    rebuilt = ok(admin.get(f"/api/transforms/{tid}"))
    assert rebuilt["builtVersion"] == 3
    undone = ok(admin.get(f"/api/transforms/{tid}/diff", params={"from": 2}))
    assert undone["changes"] == [{"step": "s3", "name": "Whole", "change": "removed"}]

    # A transform keeps its name; names are unique among datasets and transforms.
    other = {**first, "name": "other"}
    renamed = admin.put(f"/api/transforms/{tid}", json={"definition": other, "baseVersion": 3})
    assert error_of(renamed, 422)["details"][0]["path"] == "/name"
    taken = admin.post("/api/transforms", json={"definition": steps("gifts", "SELECT 1 AS x")})
    assert error_of(taken, 409)["code"] == "name_taken"
    kept = admin.post("/api/transforms", json={"definition": steps("prev", "SELECT 1 AS x")})
    assert error_of(kept, 422)["details"][0]["path"] == "/name"


def test_saves_that_cannot_work_are_refused_at_the_place_they_fail(
    world: World, client_for: ClientFor
) -> None:
    admin = world.admin
    # Gate 1: one SELECT, over datasets and transforms only, at the step it is in.
    for sql in (
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM nowhere",
        "DELETE FROM gifts",
        "SELECT 1; SELECT 2",
    ):
        definition = steps("bad", "SELECT * FROM gifts", sql)
        error = error_of(admin.post("/api/transforms", json={"definition": definition}), 422)
        assert error["code"] == "invalid_transform", sql
        assert error["details"][0]["path"] == "/steps/1/sql", sql
    assert ok(admin.get("/api/transforms")) == []

    # A step DuckDB cannot bind is saved but not built, and its place is shown.
    typo = steps("typo", "SELECT gift_id,\n  amout FROM gifts")
    made = ok(admin.post("/api/transforms", json={"definition": typo}), 201)
    world.ids["typo"] = made["id"]
    problem = made["next"]["problem"]
    assert made["next"]["job"] is None and made["lastJob"] is None
    assert (problem["stepId"], problem["stepName"], problem["kind"]) == ("s1", "Step 1", "binder")
    assert (problem["line"], problem["column"]) == (2, 3) and "amout" in problem["message"]
    assert problem["sql"] == "SELECT gift_id,\n  amout FROM gifts"
    built = ok(admin.post(f"/api/transforms/{made['id']}/build"), 202)
    assert built["job"] is None and built["problem"]["kind"] == "binder"

    # Transforms may not read each other in a loop, nor themselves.
    world.make("one", "SELECT * FROM gifts")
    world.make("two", "SELECT * FROM one")
    world.make("three", "SELECT * FROM two")
    for sql, loop_text in (
        ("SELECT * FROM three", "one reads three reads two reads one"),
        ("SELECT * FROM two", "one reads two reads one"),
        ("SELECT * FROM one", "one reads one"),
    ):
        body = {"definition": steps("one", sql), "baseVersion": 1}
        error = error_of(admin.put(f"/api/transforms/{world.ids['one']}", json=body), 422)
        assert error["code"] == "transform_cycle" and loop_text in error["message"], sql
    check = ok(
        admin.post(
            "/api/transforms/check",
            json={
                "definition": steps("one", "SELECT * FROM three"),
                "transformId": world.ids["one"],
            },
        )
    )
    assert check["ok"] is False and check["code"] == "transform_cycle"
    fine = ok(
        admin.post("/api/transforms/check", json={"definition": steps("four", "SELECT 1 AS x")})
    )
    assert fine == {"ok": True, "inputs": [], "warnings": []}

    # Nothing a transform reads is deleted under it.
    assert error_of(admin.delete(f"/api/datasets/{world.ids['gifts']}"), 409)["code"] == (
        "dataset_in_use"
    )
    in_use = admin.delete(f"/api/transforms/{world.ids['one']}")
    assert (
        error_of(in_use, 409)["code"] == "dataset_in_use"
        and "two" in in_use.json()["error"]["message"]
    )
    for name in ("three", "two", "one", "typo"):
        ok(admin.delete(f"/api/transforms/{world.ids[name]}"), 204)
    ok(admin.delete(f"/api/datasets/{world.ids['gifts']}"), 204)

    # Viewers do not write SQL.
    viewer, _ = person(client_for, admin, "viewer@example.test", "viewer", **world.settings)
    refused = viewer.post("/api/transforms", json={"definition": steps("v", "SELECT 1 AS x")})
    assert refused.status_code == 403
    assert viewer.get("/api/transforms").status_code == 403


def test_a_refresh_rebuilds_everything_downstream_once_in_order_as_one_chain(
    world: World,
) -> None:
    admin = world.admin
    world.make("funds", "SELECT fund, amount FROM gifts")
    world.make("fund_totals", "SELECT fund, SUM(amount) AS total FROM funds GROUP BY fund")
    world.make(
        "both",
        "SELECT fund, amount AS value FROM funds UNION ALL SELECT fund, total FROM fund_totals",
    )
    world.make("coded", "SELECT t.fund, t.total, c.label FROM fund_totals t CROSS JOIN a_codes c")
    by_fund = {"sort": [{"column": "fund"}]}
    assert num(world.column(admin, "fund_totals", "total", **by_fund)) == [420, 360]

    world.conn.execute("INSERT INTO v3.gifts VALUES (13, 1, 'VIC', 'Arts', 'A1', 130, 'note 13')")
    refresh(admin, world.ids["gifts"])

    # One chain: the refresh, then each transform downstream once, after what it reads.
    jobs = sorted(ok(admin.get("/api/jobs?limit=100")), key=lambda j: j["createdAt"])
    refreshed = [j for j in jobs if j["type"] == "dataset.refresh"][-1]
    assert refreshed["datasetId"] == world.ids["gifts"] and refreshed["chainId"] == refreshed["id"]
    names = {v: k for k, v in world.ids.items()}
    order = [names[j["datasetId"]] for j in jobs if j["chainId"] == refreshed["id"]]
    assert order[0] == "gifts" and sorted(order[1:]) == ["both", "coded", "fund_totals", "funds"]
    assert order.index("funds") < order.index("fund_totals") < order.index("both")
    assert order.index("fund_totals") < order.index("coded")
    assert all(j["status"] == "succeeded" for j in jobs if j["chainId"] == refreshed["id"])
    assert num(world.column(admin, "fund_totals", "total", **by_fund)) == [550, 360]
    assert world.count(admin, "both") == 15 and world.count(admin, "coded") == 6
    for name in ("funds", "fund_totals", "both", "coded"):
        detail = ok(admin.get(f"/api/transforms/{world.ids[name]}"))
        assert detail["builtVersion"] == 1 and detail["lastJob"]["chainId"] == refreshed["id"]

    # A refresh of what no transform reads starts no chain.
    refresh(admin, world.ids["donors"])
    assert ok(admin.get(f"/api/datasets/{world.ids['donors']}"))["lastJob"]["chainId"] is None


# ---- failed builds ---------------------------------------------------------------------------


def test_a_failed_build_names_its_step_and_shows_details_only_to_who_may_see_every_row(
    world: World,
) -> None:
    admin = world.admin
    world.rule("gifts", REGION_RULE)
    definition = steps(
        "as_numbers",
        "SELECT gift_id, region, note FROM gifts",
        "SELECT gift_id, region, CAST(note AS INTEGER) AS n FROM prev",
    )
    made = ok(admin.post("/api/transforms", json={"definition": definition}), 201)
    world.ids["as_numbers"] = made["id"]
    run_jobs(admin)
    job_id = made["next"]["job"]["id"]

    # The admin sees every row, so every detail: the step, its SQL, DuckDB's words.
    seen = ok(admin.get(f"/api/jobs/{job_id}"))
    assert (
        seen["status"] == "failed" and seen["error"] == "Step 2 (Step 2) failed: Conversion error"
    )
    failure = seen["result"]["failure"]
    assert (failure["step"], failure["stepId"], failure["stepName"]) == (1, "s2", "Step 2")
    assert failure["sql"] == "SELECT gift_id, region, CAST(note AS INTEGER) AS n FROM prev"
    assert (failure["kind"], failure["title"], failure["dataFree"]) == (
        "conversion",
        "Conversion error",
        False,
    )
    assert not failure.get("hidden") and SECRET in failure["message"]
    assert seen["result"]["transformVersion"] == 1

    # DuckDB's message quotes a value from a row: vic, whose rows are limited, sees which
    # step failed and how, never the value. So does any list that does not ask who looks.
    token = ok(world.vic.post("/api/tokens", json={"name": "agent", "scopes": ["read"]}), 201)
    agent = Mcp(world.vic, token["token"])
    for shown in (
        ok(world.vic.get(f"/api/jobs/{job_id}")),
        ok(world.vic.get(f"/api/transforms/{made['id']}"))["lastJob"],
        next(j for j in ok(world.vic.get("/api/jobs")) if j["id"] == job_id),
        next(d for d in ok(world.vic.get("/api/datasets")) if d["id"] == made["id"])["lastJob"],
        next(d for d in ok(admin.get("/api/datasets")) if d["id"] == made["id"])["lastJob"],
    ):
        hidden = shown["result"]["failure"]
        assert hidden["hidden"] is True and hidden["kind"] == "conversion", shown
        assert hidden["line"] is None and SECRET not in json.dumps(shown)
        assert shown["error"] == "Step 2 (Step 2) failed: Conversion error"
    failed_step = agent.call("get_transform", transform="as_numbers")["lastBuild"]["failedStep"]
    assert failed_step["hidden"] is True and SECRET not in json.dumps(failed_step)

    # Fixed in a new version, it builds; the rule carries onto its region.
    world.save(
        "as_numbers",
        "SELECT gift_id, region, note FROM gifts",
        "SELECT gift_id, region, TRY_CAST(note AS INTEGER) AS n FROM prev",
        base=1,
    )
    assert world.column(admin, "as_numbers", "n") == [None] * 12
    assert world.count(world.vic, "as_numbers") == 4

    # A step that no longer binds after what it reads changed: named, with its place.
    world.make("codes_base", "SELECT code, label FROM a_codes")
    world.make("labels", "SELECT code,\n  label FROM codes_base")
    world.save("codes_base", "SELECT code, label AS title FROM a_codes", base=1)
    job = world.build_jobs("labels")[0]
    assert job["status"] == "failed" and job["error"].startswith("Step 1 (Step 1) failed: ")
    failure = job["result"]["failure"]
    assert failure["kind"] == "binder" and failure["stepName"] == "Step 1"
    assert (failure["line"], failure["column"]) == (2, 3)
    # The data it was built from stays.
    assert world.count(admin, "labels") == 3


# ---- R3: rules carried onto a transform's columns (V2_DESIGN 3.2) --------------------------

# Each query over gifts (rule: region IN the person's regions), the rows vic sees (the
# rule carried, or the table denying) and the rows the admin sees (exempt).
TABLE_3_2 = [
    ("filtered", "SELECT * FROM gifts WHERE amount > 0", 4, 12),
    ("renamed", "SELECT region AS gift_region, fund, amount FROM gifts", 4, 12),
    (
        "by_region_fund",
        "SELECT region, fund, SUM(amount) AS total FROM gifts GROUP BY region, fund",
        2,
        6,
    ),
    ("by_fund", "SELECT fund, SUM(amount) AS total FROM gifts GROUP BY fund", 0, 2),
    ("grand_total", "SELECT *, SUM(amount) OVER () AS grand_total FROM gifts", 0, 12),
    (
        "region_total",
        "SELECT *, SUM(amount) OVER (PARTITION BY region) AS region_total FROM gifts",
        4,
        12,
    ),
    ("top_ten", "SELECT * FROM gifts ORDER BY amount DESC LIMIT 10", 0, 10),
    ("above_average", "SELECT * FROM gifts WHERE amount > (SELECT AVG(amount) FROM gifts)", 0, 6),
    ("with_tier", "SELECT g.*, d.tier FROM gifts g JOIN donors d USING (donor_id)", 4, 12),
]


def test_every_row_of_the_3_2_table(world: World) -> None:
    world.rule("gifts", REGION_RULE)
    for name, sql, _, _ in TABLE_3_2:
        world.make(name, sql)
    for name, _, vic, everyone in TABLE_3_2:
        assert world.count(world.vic, name) == vic, name
        assert world.count(world.admin, name) == everyone, name
        assert world.rows(world.vic, name)["rlsApplied"] is True, name

    # Carried, the rule is on the column as the transform names it.
    assert set(world.column(world.vic, "renamed", "gift_region")) == {"VIC"}
    assert num(world.column(world.vic, "region_total", "region_total")) == [300] * 4
    assert sorted(world.column(world.vic, "by_region_fund", "fund")) == ["Arts", "Health"]
    # Where it cannot be carried the table denies everyone it applies to, even someone
    # who may see every region, until a rule replaces it (R4).
    assert world.count(world.everywhere, "by_region_fund") == 6
    assert world.count(world.everywhere, "by_fund") == 0
    assert world.count(world.everywhere, "top_ten") == 0

    # A quick action's rename, in a chain of steps.
    world.make("area", "SELECT * FROM gifts", 'SELECT * RENAME ("region" AS "area") FROM prev')
    assert set(world.column(world.vic, "area", "area")) == {"VIC"}
    assert world.count(world.vic, "area") == 4

    # The joined table's rules come too, when their columns are kept.
    world.rule("donors", REGION_RULE)
    world.make(
        "with_donor_region",
        "SELECT g.gift_id, g.region, d.region AS donor_region, d.tier "
        "FROM gifts g JOIN donors d USING (donor_id)",
    )
    # Gift 6 is the one VIC gift from a VIC donor.
    assert world.column(world.vic, "with_donor_region", "gift_id") == [6]
    assert world.count(world.admin, "with_donor_region") == 12
    # with_tier keeps no column of donors' rule, so it denies now.
    assert world.count(world.vic, "with_tier") == 0
    assert world.count(world.everywhere, "with_tier") == 0


def test_rules_carry_through_self_joins_and_unions(world: World) -> None:
    world.rule("gifts", REGION_RULE)
    # A self-join reads gifts twice: the rule holds on both sides.
    world.make(
        "pairs",
        "SELECT a.gift_id, a.region, b.gift_id AS other_id, b.region AS other_region "
        "FROM gifts a JOIN gifts b ON a.donor_id = b.donor_id",
    )
    assert world.count(world.admin, "pairs") == 36
    # vic's gifts all have different donors: each pairs only with itself.
    assert world.count(world.vic, "pairs") == 4
    assert set(world.column(world.vic, "pairs", "other_region")) == {"VIC"}
    # One side's region dropped: that side's rule cannot be carried.
    world.make(
        "one_side",
        "SELECT a.gift_id, a.region, b.gift_id AS other_id "
        "FROM gifts a JOIN gifts b ON a.donor_id = b.donor_id",
    )
    assert world.count(world.vic, "one_side") == 0 and world.count(world.admin, "one_side") == 36

    # UNION ALL with an input that has no rule: the rule holds on the column they share,
    # so donors' rows outside vic's regions are hidden too (safe: never more).
    world.make(
        "stacked",
        "SELECT region, amount FROM gifts UNION ALL SELECT region, 0 AS amount FROM donors",
    )
    assert world.count(world.admin, "stacked") == 18
    assert world.count(world.vic, "stacked") == 6
    assert set(world.column(world.vic, "stacked", "region")) == {"VIC"}


def test_a_rule_reaching_an_input_through_a_relationship_and_rules_edited_after_the_build(
    world: World,
) -> None:
    rel = {
        "from": {"table": "gifts", "columns": ["donor_id"]},
        "to": {"table": "donors", "columns": ["donor_id"]},
    }
    world.relate("gifts_donors", rel)
    world.rule("donors", REGION_RULE)
    # Through the relationship vic sees the gifts of VIC donors: donor 3's, 2, 6 and 10.
    assert sorted(world.column(world.vic, "gifts", "gift_id")) == [2, 6, 10]
    world.make("kept", "SELECT gift_id, donor_id, amount FROM gifts")
    world.make("dropped", "SELECT gift_id, amount FROM gifts")
    assert sorted(world.column(world.vic, "kept", "gift_id")) == [2, 6, 10]
    assert world.count(world.vic, "dropped") == 0
    assert world.count(world.admin, "dropped") == 12

    # Rules are worked out when rows are read, not when they are built: an edit to the
    # input's rules holds at once, with no rebuild.
    world.make("both_kept", "SELECT gift_id, region, fund FROM gifts")
    builds = len(world.build_jobs("both_kept"))
    world.rule("donors", [])
    assert world.count(world.vic, "both_kept") == 12
    assert world.count(world.vic, "dropped") == 12  # nothing limits gifts now
    world.rule("gifts", REGION_RULE)
    assert sorted(world.column(world.vic, "both_kept", "gift_id")) == [3, 6, 9, 12]
    world.rule("gifts", FUND_RULE)
    assert sorted(world.column(world.vic, "both_kept", "gift_id")) == [2, 4, 6, 8, 10, 12]
    assert world.count(world.vic, "dropped") == 0
    assert len(world.build_jobs("both_kept")) == builds


# ---- R4: a rule that replaces an inherited one ---------------------------------------------


def test_a_replacement_rule_is_checked_audited_warned_about_and_goes_stale(
    world: World, db: Session
) -> None:
    world.rule("gifts", REGION_RULE)  # an admin sets it
    world.make("by_fund", "SELECT fund, SUM(amount) AS total FROM gifts GROUP BY fund")
    assert world.count(world.vic, "by_fund") == 0

    # The Model view says what is inherited, and why it cannot be carried.
    tables = {t["name"]: t for t in ok(world.admin.get("/api/model"))["tables"]}
    assert tables["gifts"]["kind"] == "source" and "inheritance" not in tables["gifts"]
    note = tables["by_fund"]["inheritance"][0]
    assert note["input"] == "gifts" and note["via"] == "gifts" and note["carriedTo"] is None
    assert note["rule"] == "rule 1 of gifts: region IN {{ user.attributes.regions }}"
    assert note["reason"] and note["replacedBy"] == [] and note["staleReplacements"] == []

    # A table with more columns than the model takes is beside it, and is no reason to refuse.
    columns = ", ".join(f"c{n} integer" for n in range(501))
    world.conn.execute(f"CREATE TABLE v3.wide ({columns})")
    make_dataset(world.admin, world.connection, "v3.wide", name="wide")
    run_jobs(world.admin)

    # Would it show anyone more? vic's own rows make Arts 180; the built table says 420.
    replacement = {"filter": "fund IN {{ user.attributes.funds }}", "replaces": {"table": "gifts"}}
    body = {"table": "by_fund", "rule": replacement}
    check = ok(world.admin.post("/api/model/replacement-check", json=body))
    assert check["replaces"] == "gifts" and len(check["wider"]) == 1
    assert check["wider"][0].endswith("(editor)") and "vic" in check["wider"][0]
    vic_check = next(p for p in check["people"] if p["who"] == check["wider"][0])
    assert vic_check["notFromInputs"] == 1 and vic_check["withReplacement"] == 1
    assert not any(p.get("error") for p in check["people"]), check

    # An admin set the rule, so only an admin may replace it.
    refused = world.rule("by_fund", [replacement], status=403, client=world.vic)
    assert refused["error"]["code"] == "forbidden"
    assert "an admin set the rules of gifts" in refused["error"]["message"]
    world.rule("by_fund", [replacement])
    stored = ok(world.admin.get("/api/model"))["document"]["tables"]["by_fund"]["rls"][0]
    assert stored["replaces"]["table"] == "gifts"
    assert stored["replaces"]["rulesHash"].startswith("sha256:")
    assert world.column(world.vic, "by_fund", "fund") == ["Arts"]
    assert world.count(world.everywhere, "by_fund") == 2
    (row,) = audit(db, "model.rls_redeclared")
    assert row.detail["table"] == "by_fund" and row.detail["replaces"] == "gifts"
    assert row.detail["filter"] == replacement["filter"] and row.detail["inputRules"]

    # When the input's rules change, the replacement stops counting until confirmed.
    world.rule("gifts", [{"filter": "region IN {{ user.attributes.regions }} AND amount > 0"}])
    assert world.count(world.vic, "by_fund") == 0
    tables = {t["name"]: t for t in ok(world.admin.get("/api/model"))["tables"]}
    assert tables["by_fund"]["inheritance"][0]["staleReplacements"] == [0]
    confirm = {
        "op": "replace",
        "path": "/tables/by_fund/rls/0/replaces",
        "value": {"table": "gifts"},
    }
    world.change(confirm)
    assert world.column(world.vic, "by_fund", "fund") == ["Arts"]
    assert len(audit(db, "model.rls_redeclared")) == 2

    # Rules an editor set, an editor may replace.
    world.rule("donors", REGION_RULE, client=world.everywhere)
    world.make("tiers", "SELECT tier, COUNT(*) AS donors FROM donors GROUP BY tier")
    assert world.count(world.vic, "tiers") == 0
    tier_rule = {"filter": "tier = 'gold'", "replaces": {"table": "donors"}}
    world.rule("tiers", [tier_rule], client=world.vic)
    assert world.column(world.vic, "tiers", "tier") == ["gold"]
    # A replacement names an input the transform reads, on a transform's table only.
    wrong = {"filter": "tier = 'gold'", "replaces": {"table": "gifts"}}
    assert world.rule("tiers", [tier_rule, wrong], status=422)["error"]["code"] == "invalid_model"
    on_source = {"filter": "region = 'VIC'", "replaces": {"table": "donors"}}
    assert world.rule("gifts", [on_source], status=422)["error"]["code"] == "invalid_model"


def test_a_replacement_that_gives_wider_access_warns_wherever_it_is_saved_from(
    world: World, db: Session, client_for: ClientFor
) -> None:
    world.rule("gifts", REGION_RULE)
    world.make("by_fund", "SELECT fund, SUM(amount) AS total FROM gifts GROUP BY fund")
    wide = {"filter": "fund IN {{ user.attributes.funds }}", "replaces": {"table": "gifts"}}
    none = {"filter": "total < 0", "replaces": {"table": "gifts"}}

    def warnings(body: dict[str, Any], code: str = "wider_access") -> list[dict[str, Any]]:
        return [w for w in body["warnings"] if w["code"] == code]

    def checks() -> list[dict[str, Any]]:
        return [row.detail for row in audit(db, "model.rls_replacement_checked")]

    # The YAML tab: Check says it before anything is saved, and the save says it again.
    model = ok(world.admin.get("/api/model"))
    document = model["document"]
    document["tables"]["by_fund"]["rls"] = [wide]
    checked = ok(world.admin.post("/api/model/validate", json={"document": document}))
    assert checked["valid"], checked
    (warning,) = warnings(checked)
    assert warning["path"] == "/tables/by_fund/rls/0" and "vic" in warning["people"][0]
    assert "gives wider access: " in warning["message"] and "gifts" in warning["message"]
    assert checks() == []  # nothing was saved
    body = {"document": document, "baseVersion": model["version"]}
    saved = ok(world.admin.put("/api/model", json=body))
    assert [w["people"] for w in warnings(saved)] == [warning["people"]]
    (found,) = checks()
    assert found == {
        "table": "by_fund",
        "rule": 1,
        "replaces": "gifts",
        "version": saved["version"],
        "widerAccess": warning["people"],
    }
    # It is about the save: a model that was already so is read without checking again.
    assert warnings(ok(world.admin.get("/api/model"))) == []

    # One that shows nobody more: no warning, and the log says it was checked.
    narrowed = world.rule("by_fund", [none])
    assert warnings(narrowed) == [] and checks()[-1]["widerAccess"] == []

    # An MCP client hears it too, from the check and from the save.
    token = ok(world.admin.post("/api/tokens", json={"name": "t", "scopes": ["read", "edit"]}), 201)
    mcp = Mcp(client_for(csrf=False, **world.settings), token["token"])
    op = {"op": "add", "path": "/tables/by_fund/rls", "value": [wide]}
    told = mcp.call("validate_workspace_model", ops=[op])
    assert told["valid"] and [w["code"] for w in warnings(told)] == ["wider_access"]
    version = mcp.call("get_workspace_model")["version"]
    patched = mcp.call("patch_workspace_model", base_version=version, ops=[op])
    assert patched["saved"] and "vic" in warnings(patched)[0]["people"][0]
    assert patched["note"].startswith("Saved, but tell the user")
    last = audit(db, "model.rls_replacement_checked")[-1]
    assert last.actor_type == "agent" and last.detail["widerAccess"] == warning["people"]

    # A folder of model files: the dry run says it, and so does the import.
    world.rule("by_fund", [none])
    name = "models/by_fund.yml"
    entry = ok(world.admin.get("/api/model"))["document"]["tables"]["by_fund"]
    text = yaml.safe_dump({"table": "by_fund", **entry, "rls": [wide]})
    for dry_run in (True, False):
        files = [("files", (name, text.encode(), "application/yaml"))]
        report = ok(world.admin.post(f"/api/model-files?dryRun={dry_run}", files=files))
        assert report["valid"] and report["applied"] is not dry_run, report
        assert [w["code"] for w in report["warnings"]] == ["wider_access"]
    assert checks()[-1]["widerAccess"] == warning["people"]

    # Without data to compare, it says it could not check.
    draft = {"definition": steps("unbuilt", "SELECT fund, COUNT(*) AS n FROM gifts GROUP BY fund")}
    world.ids["unbuilt"] = ok(world.admin.post("/api/transforms", json=draft), 201)["id"]
    op = {"op": "add", "path": "/tables/unbuilt", "value": {"rls": [none], "source": {"transform": "unbuilt"}}}  # fmt: skip
    refused = world.change(op, status=422)  # a table needs data first
    assert refused["error"]["code"] == "invalid_model"


def test_the_roles_of_a_replacement_are_part_of_it(world: World, db: Session) -> None:
    """Changing whom a replacement applies to is a new declaration: only those who may
    write it may do it, it is audited, and the check uses the roles it has."""
    world.rule("gifts", REGION_RULE)  # an admin set it, so only an admin may replace it
    world.make("by_fund", "SELECT fund, SUM(amount) AS total FROM gifts GROUP BY fund")
    rule = {"filter": "fund = 'Arts'", "replaces": {"table": "gifts"}}
    world.rule("by_fund", [{**rule, "applies_to_roles": ["viewer"]}])
    assert world.count(world.vic, "by_fund") == 0  # an editor: it is not for them
    (first,) = audit(db, "model.rls_redeclared")
    assert first.detail["roles"] == ["viewer"]

    # An editor cannot widen the admin's replacement to editors, nor does a check say so.
    path = "/tables/by_fund/rls/0/applies_to_roles"
    widen = {"op": "replace", "path": path, "value": ["viewer", "editor"]}
    refused = world.change(widen, status=403, client=world.vic)
    assert "an admin set the rules of gifts" in refused["error"]["message"]
    told = ok(world.vic.post("/api/model/validate", json={"ops": [widen]}))
    assert told["valid"] is False
    assert "Only an admin can replace the rules" in told["problems"][0]["message"]
    assert world.count(world.vic, "by_fund") == 0

    # An admin can: declared, audited and checked again.
    world.change(widen)
    assert world.column(world.vic, "by_fund", "fund") == ["Arts"]
    assert [r.detail["roles"] for r in audit(db, "model.rls_redeclared")] == [
        ["viewer"],
        ["editor", "viewer"],
    ]
    last = audit(db, "model.rls_replacement_checked")[-1].detail
    assert any("vic" in who for who in last["widerAccess"])

    # The Model view's form sends the roles as the model stores them.
    for roles, wider in ((["viewer"], False), (["viewer", "editor"], True)):
        body = {"table": "by_fund", "rule": {**rule, "applies_to_roles": roles}}
        world.rule("by_fund", [])
        check = ok(world.admin.post("/api/model/replacement-check", json=body))
        assert any("vic" in who for who in check["wider"]) is wider, check
    unknown = {"table": "by_fund", "rule": {**rule, "roles": ["viewer"]}}
    response = world.admin.post("/api/model/replacement-check", json=unknown)
    assert error_of(response, 422)["code"] == "invalid_model"


# ---- R6: restrictions inherited ----------------------------------------------------------


def test_restricted_inputs_restrict_the_transform_unless_an_admin_waives_it(
    world: World, db: Session
) -> None:
    admin = world.admin
    world.make("with_tier", "SELECT g.*, d.tier FROM gifts g JOIN donors d USING (donor_id)")
    world.make("copy", "SELECT * FROM gifts")
    world.restrict("gifts", world.vic_id, world.everywhere_id)
    world.restrict("donors", world.everywhere_id)
    tid = world.ids["with_tier"]

    # vic is on gifts' list only: copy is theirs to use, with_tier is not.
    assert world.count(world.vic, "copy") == 12
    for response in (
        world.vic.get(f"/api/transforms/{tid}"),
        world.vic.post(f"/api/datasets/{tid}/rows", json={}),
        world.vic.get(f"/api/datasets/{tid}/profile/tier"),
        world.vic.get("/api/lineage/with_tier"),
    ):
        assert response.status_code in (403, 404), response.text
    assert "with_tier" not in {t["name"] for t in ok(world.vic.get("/api/transforms"))}
    draft = steps("mine", "SELECT * FROM with_tier")
    preview = world.vic.post("/api/transforms/preview", json={"definition": draft})
    assert error_of(preview, 422)["code"] == "invalid_transform"
    assert world.count(world.everywhere, "with_tier") == 12
    granted = ok(admin.get(f"/api/datasets/{tid}/access"))
    assert granted["inherited"] == ["donors", "gifts"] and granted["inheritanceWaived"] is False

    # Only an admin lifts it, and that is audited.
    refused = world.everywhere.put(f"/api/transforms/{tid}/inheritance", json={"waived": True})
    assert error_of(refused, 403)["code"] == "forbidden"
    waived = ok(admin.put(f"/api/transforms/{tid}/inheritance", json={"waived": True}))
    assert waived["inheritanceWaived"] is True
    assert world.count(world.vic, "with_tier") == 12
    (row,) = audit(db, "transform.inheritance_waived")
    assert row.detail == {"transform": "with_tier", "restrictedInputs": ["donors", "gifts"]}
    ok(admin.put(f"/api/transforms/{tid}/inheritance", json={"waived": False}))
    assert world.vic.get(f"/api/transforms/{tid}").status_code == 403
    assert len(audit(db, "transform.inheritance_restored")) == 1


def test_sharing_a_dashboard_that_reads_a_transform_is_checked_against_its_inputs(
    world: World,
) -> None:
    # vic (an editor) owns a published dashboard on a copy of gifts, seen by everywhere.
    vic = world.vic
    world.make("copy", "SELECT * FROM gifts", client=vic)
    dashboard = kpi_dashboard(vic, "copy", "Copy")
    ok(vic.post(f"/api/dashboards/{dashboard}/publish"))
    shares = [{"grantee": f"user:{world.everywhere_id}", "role": "viewer"}]
    ok(vic.put(f"/api/dashboards/{dashboard}/access", json={"shares": shares}))

    # Restricting gifts to vic shows the dashboard that reads it through the transform,
    # and everywhere outside the list.
    access = world.restrict("gifts", world.vic_id)
    assert [e["title"] for e in access["exposures"]] == ["Copy"]
    assert len(access["exposures"][0]["outside"]) == 1

    # The share dialog names gifts as read by the published dashboard, which vic, not
    # its owner, may not open up.
    context = ok(vic.get(f"/api/dashboards/{dashboard}/access"))["restricted"]
    assert [(r["dataset"], r["inPublished"], r["canOpenUp"]) for r in context] == [
        ("gifts", True, False)
    ]
    # Sharing it further is checked as if it read gifts itself.
    wider = [*shares, {"grantee": "everyone", "role": "viewer"}]
    refused = error_of(vic.put(f"/api/dashboards/{dashboard}/access", json={"shares": wider}), 403)
    assert refused["code"] == "restricted_data" and "'gifts'" in refused["message"]
    # Its owner (here the admin) may.
    ok(world.admin.put(f"/api/dashboards/{dashboard}/access", json={"shares": wider}))


# ---- R5: previews and SQL Lab read inputs as the person ---------------------------------


def test_previews_and_sql_lab_read_each_input_as_the_person(
    world: World, client_for: ClientFor
) -> None:
    world.rule("gifts", REGION_RULE)
    vic = world.vic
    draft = steps(
        "draft",
        "SELECT * FROM gifts",
        "SELECT region, COUNT(*) AS gifts FROM prev GROUP BY region",
    )
    first = ok(vic.post("/api/transforms/preview", json={"definition": draft, "stepId": "s1"}))
    assert first["rowCount"] == 4 and first["rlsApplied"] is True and first["step"]["id"] == "s1"
    last = ok(vic.post("/api/transforms/preview", json={"definition": draft}))
    assert last["rows"] == [["VIC", 4]] and last["step"] == {
        "index": 1,
        "id": "s2",
        "name": "Step 2",
    }
    everything = ok(world.admin.post("/api/transforms/preview", json={"definition": draft}))
    assert everything["rowCount"] == 3 and everything["rlsApplied"] is False
    assert everything["rlsBypassed"] is True  # admins are exempt, and are told so
    small = ok(
        vic.post("/api/transforms/preview", json={"definition": draft, "stepId": "s1", "limit": 2})
    )
    assert len(small["rows"]) == 2 and small["truncated"] is True and small["rowCount"] == 4
    off = {**draft, "steps": [draft["steps"][0], {**draft["steps"][1], "enabled": False}]}
    switched = vic.post("/api/transforms/preview", json={"definition": off, "stepId": "s2"})
    assert error_of(switched, 409)["code"] == "step_off"
    assert ok(vic.post("/api/transforms/preview", json={"definition": off}))["step"]["id"] == "s1"

    # A row the rules hide never reaches the person's SQL, so no error can show it. The
    # admin's preview shows what the same SQL says over every row.
    probe = steps("probe", "SELECT * FROM gifts WHERE region = 'NSW' AND CAST(note AS INTEGER) > 0")
    hidden = ok(vic.post("/api/transforms/preview", json={"definition": probe}))
    assert SECRET not in json.dumps(hidden) and (hidden["error"] or hidden["rowCount"] == 0)
    exempt = ok(world.admin.post("/api/transforms/preview", json={"definition": probe}))
    assert SECRET in exempt["error"]["message"]
    cast = steps("probe", "SELECT CAST(note AS INTEGER) AS n FROM gifts")
    failed = ok(vic.post("/api/transforms/preview", json={"definition": cast}))
    assert failed["error"]["kind"] == "conversion" and SECRET not in json.dumps(failed)

    # SQL Lab: the same, for one query of the person's own.
    def run(client: TestClient, sql: str, **extra: Any) -> dict[str, Any]:
        return ok(client.post("/api/sql-lab/run", json={"sql": sql, **extra}))  # type: ignore[no-any-return]

    ran = run(vic, "SELECT region, COUNT(*) AS n FROM gifts GROUP BY region")
    assert ran["rows"] == [["VIC", 4]] and ran["rlsApplied"] is True and ran["limit"] == 1000
    leak = run(vic, "SELECT * FROM gifts WHERE region = 'NSW' AND CAST(note AS INTEGER) > 0")
    assert SECRET not in json.dumps(leak)
    refused = run(vic, "SELECT * FROM read_text('/etc/passwd')")
    assert refused["error"]["kind"] == "gate" and "rows" not in refused
    joined = run(
        vic,
        "SELECT g.gift_id, g.region, c.label FROM gifts g\n"
        "JOIN a_codes c ON trim(c.code) = g.code ORDER BY g.gift_id",
    )
    assert [r[0] for r in joined["rows"]] == [3, 6, 9, 12]
    assert {r[2] for r in joined["rows"]} == {"Annual fund"}
    typo = run(vic, "SELECT gift_id,\n  amout FROM gifts")
    assert typo["error"]["kind"] == "binder" and (
        typo["error"]["line"],
        typo["error"]["column"],
    ) == (2, 3)
    capped = run(world.admin, "SELECT * FROM gifts", limit=5)
    assert len(capped["rows"]) == 5 and capped["truncated"] is True

    # History: each person's own, newest first; one entry or all can be forgotten.
    history = ok(vic.get("/api/sql-lab/history"))
    assert len(history) == 5 and history[0]["sql"].startswith("SELECT gift_id,\n")
    assert history[1]["rowCount"] == 4 and history[2]["error"] and history[4]["rowCount"] == 1
    ok(vic.delete(f"/api/sql-lab/history/{history[0]['id']}"), 204)
    assert len(ok(vic.get("/api/sql-lab/history"))) == 4
    assert len(ok(world.admin.get("/api/sql-lab/history"))) == 1
    other = world.everywhere.delete(f"/api/sql-lab/history/{history[1]['id']}")
    assert other.status_code == 204 and len(ok(vic.get("/api/sql-lab/history"))) == 4
    ok(vic.delete("/api/sql-lab/history"), 204)
    assert ok(vic.get("/api/sql-lab/history")) == []

    # The editor's autocomplete: what vic may query, with columns.
    schema = {t["name"]: t for t in ok(vic.get("/api/sql-lab/schema"))}
    assert {"gifts", "donors", "a_codes"} <= set(schema)
    assert {"name": "region", "type": "string"} in schema["gifts"]["columns"]

    # Save as transform: built from every row (R5), read through the rules (R3).
    sql = "SELECT g.gift_id, g.region, c.label FROM gifts g JOIN a_codes c ON trim(c.code) = g.code"
    saved = ok(vic.post("/api/sql-lab/save", json={"name": "gift_labels", "sql": sql}), 201)
    assert saved["definition"]["steps"][0]["sql"] == sql and saved["next"]["job"]
    world.ids["gift_labels"] = saved["id"]
    run_jobs(world.admin)
    assert world.count(vic, "gift_labels") == 4 and world.count(world.admin, "gift_labels") == 12
    bad = vic.post("/api/sql-lab/save", json={"name": "Gift Labels", "sql": sql})
    assert error_of(bad, 422)["details"][0]["path"] == "/name"

    # The agent explains a query without running anything.
    fake = FakeModel("anthropic", [lambda body: ([("text", "It counts your gifts.")], "end_turn")])
    use(vic, fake)
    world.let_use_workspace_key(world.vic_id)
    counting = "SELECT region, COUNT(*) AS n FROM gifts GROUP BY region"
    events = ask_sql(vic, where="sql_lab", request="What does it do?", sql=counting, explain=True)
    done = events[-1][1]
    assert [name for name, _ in events] == ["done"]
    assert done["proposal"] is None and done["answer"] == "It counts your gifts."
    assert counting in json.dumps(fake.requests[0]["messages"][0])
    assert "Explain this SQL: What does it do?" in json.dumps(fake.requests[0]["messages"][0])

    # SQL Lab is for editors and admins.
    viewer, _ = person(client_for, world.admin, "viewer@example.test", "viewer", **world.settings)
    assert viewer.post("/api/sql-lab/run", json={"sql": "SELECT 1 AS x"}).status_code == 403


def test_sql_lab_is_off_on_a_server_unless_switched_on(
    client_for: ClientFor, v3: dict[str, Any]
) -> None:
    world = World(client_for, v3)  # server mode, FEATURE_SQL_LAB not set
    assert ok(world.vic.get("/api/config"))["features"]["sqlLab"] is False
    assert world.vic.post("/api/sql-lab/run", json={"sql": "SELECT 1 AS x"}).status_code == 404
    assert world.vic.get("/api/sql-lab/schema").status_code == 404
    asked = world.vic.post("/api/assistant/sql", json={"where": "sql_lab", "request": "Count"})
    assert asked.status_code == 404
    token = ok(world.vic.post("/api/tokens", json={"name": "a", "scopes": ["read", "edit"]}), 201)
    names = Mcp(world.vic, token["token"]).tool_names()
    assert "run_sql" not in names and "list_transforms" in names
    # Transforms and the Table view do not need SQL Lab.
    world.make("copy", "SELECT * FROM gifts")
    assert world.count(world.vic, "copy") == 12


# ---- the Table view ----------------------------------------------------------------------


def test_the_table_view_pages_sorts_filters_searches_and_profiles_the_persons_rows(
    world: World,
) -> None:
    world.rule("gifts", REGION_RULE)
    admin, vic = world.admin, world.vic
    gifts = world.ids["gifts"]
    page = world.rows(admin, "gifts", offset=2, limit=3, sort=[{"column": "gift_id"}])
    assert page["rowCount"] == 12 and [r[0] for r in page["rows"]] == [3, 4, 5]
    assert [c["name"] for c in page["columns"]] == [
        "gift_id", "donor_id", "region", "fund", "code", "amount", "note",
    ]  # fmt: skip
    assert page["rlsApplied"] is False and (page["offset"], page["limit"]) == (2, 3)
    newest = world.column(admin, "gifts", "amount", sort=[{"column": "amount", "desc": True}])
    assert num(newest[:2]) == [120, 110]
    two_keys = world.rows(
        admin, "gifts", sort=[{"column": "fund"}, {"column": "gift_id", "desc": True}]
    )
    assert [r[0] for r in two_keys["rows"][:3]] == [12, 10, 8]

    def matching(client: TestClient, *filters: dict[str, Any], search: str | None = None) -> int:
        return int(world.rows(client, "gifts", filters=list(filters), search=search)["rowCount"])

    assert matching(admin, {"column": "fund", "op": "eq", "value": "Arts"}) == 6
    assert matching(admin, {"column": "amount", "op": "gte", "value": 100}) == 3
    assert matching(admin, {"column": "fund", "op": "eq", "value": "Arts"},
                    {"column": "amount", "op": "gte", "value": 100}) == 2  # fmt: skip
    assert matching(admin, {"column": "region", "op": "in", "values": ["VIC", "QLD"]}) == 8
    assert matching(admin, {"column": "note", "op": "starts", "value": "NOTE"}) == 8
    assert matching(admin, {"column": "gift_id", "op": "ne", "value": 1}) == 11
    assert matching(admin, {"column": "note", "op": "null"}) == 0
    assert matching(admin, search="secret") == 4
    assert matching(vic, search="secret") == 0
    assert matching(vic, search="note") == 4
    # What people type is a value of the column's type, never SQL.
    assert matching(admin, {"column": "fund", "op": "eq", "value": "Arts' OR '1'='1"}) == 0
    for bad in (
        {"filters": [{"column": "nope", "op": "eq", "value": 1}]},
        {"filters": [{"column": "fund", "op": "like", "value": "A%"}]},
        {"filters": [{"column": "amount", "op": "gt", "value": "lots"}]},
        {"sort": [{"column": "region; DROP TABLE gifts"}]},
        {"limit": 501},
    ):
        assert admin.post(f"/api/datasets/{gifts}/rows", json=bad).status_code == 422, bad

    # vic's rows only, and they are told rules apply.
    mine = world.rows(vic, "gifts")
    assert mine["rowCount"] == 4 and mine["rlsApplied"] is True
    assert {r[2] for r in mine["rows"]} == {"VIC"}

    # A column's profile, over the person's rows.
    region = ok(vic.get(f"/api/datasets/{gifts}/profile/region"))
    assert (region["rows"], region["nulls"], region["distinctValues"]) == (4, 0, 1)
    assert region["mostCommon"] == [{"value": "VIC", "rows": 4}] and region["rlsApplied"] is True
    amount = ok(vic.get(f"/api/datasets/{gifts}/profile/amount"))
    assert (float(amount["min"]), float(amount["max"])) == (30, 120)
    assert sum(b["rows"] for b in amount["distribution"]) == 4
    everyone = ok(admin.get(f"/api/datasets/{gifts}/profile/region"))
    assert everyone["distinctValues"] == 3 and everyone["rows"] == 12
    assert "dataQuality" in everyone
    assert admin.get(f"/api/datasets/{gifts}/profile/nope").status_code == 404

    # Quick actions write a step people can read and change.
    columns = [{"name": "code", "type": "string"}, {"name": "label", "type": "string"}]
    trim = ok(admin.post("/api/transforms/quick-step", json={
        "columns": columns, "action": {"type": "trim", "column": "code"}, "stepIds": ["trim"],
    }))  # fmt: skip
    assert trim["sql"] == 'SELECT * REPLACE (trim("code") AS "code") FROM prev'
    assert trim["id"] == "trim_2" and trim["name"] == "Trim code"
    assert trim["action"] == {"type": "trim", "column": "code"}
    for action in (
        {"type": "split", "column": "code", "parts": "lots"},
        {"type": "rename", "column": "code", "to": "label"},
        {"type": "drop_table"},
    ):
        response = admin.post(
            "/api/transforms/quick-step", json={"columns": columns, "action": action}
        )
        assert response.status_code == 422, action


# ---- lineage -----------------------------------------------------------------------------


def test_lineage_runs_from_sources_through_transforms_to_dashboards(world: World) -> None:
    admin = world.admin
    world.make("by_fund", "SELECT fund, SUM(amount) AS total FROM gifts GROUP BY fund")
    world.make("fund_codes", "SELECT f.fund, f.total, c.label FROM by_fund f CROSS JOIN a_codes c")
    dashboard = kpi_dashboard(admin, "fund_codes", "Funds")

    graph = ok(admin.get("/api/lineage"))
    ids = {n["id"] for n in graph["nodes"]}
    edges = {(e["from"], e["to"]) for e in graph["edges"]}
    source = f"connection:{world.connection}"
    assert {source, "dataset:gifts", "dataset:by_fund", "dataset:fund_codes",
            "table:fund_codes", f"dashboard:{dashboard}"} <= ids  # fmt: skip
    assert {
        (source, "dataset:gifts"),
        ("dataset:gifts", "dataset:by_fund"),
        ("dataset:by_fund", "dataset:fund_codes"),
        ("dataset:a_codes", "dataset:fund_codes"),
        ("dataset:fund_codes", "table:fund_codes"),
        ("table:fund_codes", f"dashboard:{dashboard}"),
    } <= edges
    kinds = {n["id"]: n["kind"] for n in graph["nodes"]}
    assert kinds["dataset:gifts"] == "source" and kinds["dataset:by_fund"] == "transform"

    one = ok(admin.get("/api/lineage/by_fund"))
    assert one == {
        "name": "by_fund",
        "kind": "transform",
        "reads": ["gifts"],
        "readBy": ["fund_codes"],
        "dashboards": [{"id": dashboard, "title": "Funds"}],
    }
    assert ok(admin.get("/api/lineage/gifts"))["readBy"] == ["by_fund", "fund_codes"]
    assert admin.get("/api/lineage/nothing").status_code == 404

    # What vic may not use is not in their lineage, nor dashboards not shared with them.
    world.restrict("a_codes")
    mine = ok(world.vic.get("/api/lineage"))
    seen = {n["id"] for n in mine["nodes"]}
    assert "dataset:by_fund" in seen and "dataset:a_codes" not in seen
    assert "dataset:fund_codes" not in seen and f"dashboard:{dashboard}" not in seen
    assert ok(world.vic.get("/api/lineage/gifts"))["readBy"] == ["by_fund"]
    assert world.vic.get("/api/lineage/fund_codes").status_code == 404


# ---- the agent's tools (MCP) ----------------------------------------------------------------


def test_the_agent_tools_build_and_read_transforms_as_the_person(world: World, db: Session) -> None:
    world.rule("gifts", REGION_RULE)
    token = ok(
        world.vic.post("/api/tokens", json={"name": "agent", "scopes": ["read", "edit"]}), 201
    )
    agent = Mcp(world.vic, token["token"])
    assert {"list_transforms", "get_transform", "create_transform", "patch_transform",
            "preview_transform_step", "run_sql", "get_lineage"} <= set(agent.tool_names())  # fmt: skip

    draft = steps(
        "by_region",
        "SELECT region, fund, amount FROM gifts",
        "SELECT region, SUM(amount) AS total FROM prev GROUP BY region",
    )
    preview = agent.call("preview_transform_step", definition=draft, limit=5)
    assert [(r[0], float(r[1])) for r in preview["rows"]] == [("VIC", 300.0)]
    assert preview["rowCount"] == 1 and "Row-level security" in preview["note"]

    made = agent.call("create_transform", definition=draft, message="Totals by region")
    assert made["transform"] == "by_region" and made["version"] == 1 and made["buildJobId"]
    world.ids["by_region"] = made["id"]
    run_jobs(world.admin)
    got = agent.call("get_transform", transform="by_region")
    assert (got["version"], got["builtFromVersion"], got["reads"]) == (1, 1, ["gifts"])
    assert [c["name"] for c in got["columns"]] == ["region", "total"]
    assert got["lastBuild"]["status"] == "succeeded"
    listed = agent.call("list_transforms")["transforms"]
    assert [(t["transform"], t["version"], t["reads"]) for t in listed] == [
        ("by_region", 1, ["gifts"])
    ]

    by_fund = "SELECT region, fund, SUM(amount) AS total FROM prev GROUP BY region, fund"
    ops = [{"op": "replace", "path": "/steps/1/sql", "value": by_fund}]
    patched = agent.call("patch_transform", transform="by_region", base_version=1, ops=ops)
    assert patched["version"] == 2 and patched["buildJobId"]
    assert "version_conflict" in agent.fail(
        "patch_transform", transform="by_region", base_version=1, ops=ops
    )
    run_jobs(world.admin)
    versions = ok(world.admin.get(f"/api/transforms/{made['id']}/versions"))
    assert [v["authorType"] for v in versions] == ["agent", "agent"]
    assert world.count(world.vic, "by_region") == 2 and world.count(world.admin, "by_region") == 6

    first = agent.call("preview_transform_step", transform="by_region", step_id="s1", limit=3)
    assert first["rowsShown"] == 3 and first["rowCount"] == 4
    ran = agent.call(
        "run_sql", sql="SELECT fund, COUNT(*) AS gifts FROM gifts GROUP BY fund ORDER BY fund"
    )
    assert ran["rows"] == [["Arts", 2], ["Health", 2]] and "Row-level security" in ran["note"]
    assert "sql_failed" in agent.fail("run_sql", sql="SELECT * FROM read_text('/etc/passwd')")
    failed = agent.fail(
        "preview_transform_step", definition=steps("x", "SELECT CAST(note AS INTEGER) FROM gifts")
    )
    assert "sql_failed" in failed and SECRET not in failed
    lineage = agent.call("get_lineage", name="gifts")
    assert lineage["kind"] == "source" and lineage["readBy"] == ["by_region"]
    assert "by_region" in agent.fail("get_transform", transform="by_regoin")

    # A read-only token reads but does not write.
    reader = ok(world.vic.post("/api/tokens", json={"name": "r", "scopes": ["read"]}), 201)
    names = Mcp(world.vic, reader["token"]).tool_names()
    assert "get_transform" in names and "create_transform" not in names
    assert audit(db, "agent.create_transform") and audit(db, "agent.patch_transform")


# ---- the assistant -------------------------------------------------------------------------


def test_the_assistant_reads_transforms_but_saves_none() -> None:
    reads = {"list_transforms", "get_transform", "preview_transform_step", "run_sql", "get_lineage"}
    assert reads <= set(loop.TOOL_NAMES)
    assert not {"create_transform", "patch_transform"} & set(loop.TOOL_NAMES)


def test_done_when_a_codes_is_joined_cleaned_and_calculated_by_quick_actions_and_the_agent(
    world: World, db: Session
) -> None:
    """BUILD_BRIEF_V2 4.4's done-when: a transform that joins a_codes with another table,
    cleans a column and adds a calculated column, built mostly through quick actions and
    the agent, and rebuilt when its source refreshes."""
    world.rule("gifts", REGION_RULE)
    vic = world.vic
    draft: dict[str, Any] = {
        "name": "coded_gifts",
        "label": "Gifts with their code",
        "mode": "steps",
        "steps": [{"id": "codes", "name": "Codes", "sql": "SELECT * FROM a_codes"}],
    }

    def preview() -> dict[str, Any]:
        found = ok(vic.post("/api/transforms/preview", json={"definition": draft}))
        assert found["error"] is None, found
        return found  # type: ignore[no-any-return]

    def quick(action: dict[str, Any]) -> None:
        body = {"columns": preview()["columns"], "action": action,
                "stepIds": [s["id"] for s in draft["steps"]]}  # fmt: skip
        draft["steps"].append(ok(vic.post("/api/transforms/quick-step", json=body)))

    # Clean: a quick action trims the codes typed with stray spaces.
    assert sorted(r[0] for r in preview()["rows"]) == [" A2", "A1  ", "A3 "]
    quick({"type": "trim", "column": "code"})
    assert sorted(r[0] for r in preview()["rows"]) == ["A1", "A2", "A3"]

    # Join: the agent writes the step, seeing what prev holds; it tries it, as vic.
    draft["steps"].append({"id": "join", "name": "Join gifts", "sql": "SELECT * FROM prev"})
    join = (
        "SELECT g.gift_id, g.region, g.amount, c.label\nFROM gifts AS g\n"
        "JOIN prev AS c ON c.code = g.code"
    )

    def tries(body: dict[str, Any]) -> Any:
        context = json.dumps(body["messages"][0])
        assert "Trim code" in context and "label" in context and "- gifts (source)" in context
        return [("call", "try_sql", {"sql": join})], "tool_use"

    fake = FakeModel("anthropic", [tries, proposes(join, "Each gift with its code's label.")])
    use(vic, fake)
    world.let_use_workspace_key(world.vic_id)
    events = ask_sql(vic, where="transform", request="Add each gift's code label",
                     definition=draft, stepId="join")  # fmt: skip
    assert [name for name, _ in events] == ["step", "done"]
    assert events[0][1]["tool"] == "try_sql" and events[0][1]["ok"] is True
    done = events[1][1]
    assert done["outcome"] == "done" and done["proposal"]["sql"] == join
    assert done["preview"]["rowCount"] == 4 and done["preview"]["rlsApplied"] is True
    assert ok(vic.get("/api/transforms")) == []  # nothing is saved by the agent
    draft["steps"][-1]["sql"] = done["proposal"]["sql"]

    # Calculate: the agent adds the column asked for.
    draft["steps"].append({"id": "gst", "name": "Add GST", "sql": "SELECT * FROM prev"})
    gst = "SELECT *, round(amount * 1.1, 2) AS amount_with_gst FROM prev"
    fake.turns = [proposes(gst, "Each amount with 10% GST.")]
    done = ask_sql(vic, where="transform", request="Add the amount with GST",
                   definition=draft, stepId="gst")[-1][1]  # fmt: skip
    assert done["proposal"]["sql"] == gst and done["preview"]["error"] is None
    draft["steps"][-1]["sql"] = gst
    # And a quick action names the label better.
    quick({"type": "rename", "column": "label", "to": "code_label"})

    saved = ok(vic.post("/api/transforms", json={"definition": draft, "message": "Coded"}), 201)
    world.ids["coded_gifts"] = saved["id"]
    run_jobs(world.admin)
    built = ok(world.admin.get(f"/api/transforms/{saved['id']}"))
    assert [c["name"] for c in built["snapshot"]["columns"]] == [
        "gift_id", "region", "amount", "code_label", "amount_with_gst",
    ]  # fmt: skip
    assert built["label"] == "Gifts with their code"
    assert world.count(world.admin, "coded_gifts") == 12 and world.count(vic, "coded_gifts") == 4
    assert set(world.column(vic, "coded_gifts", "code_label")) == {"Annual fund"}
    in_order = {"sort": [{"column": "gift_id"}]}
    assert num(world.column(vic, "coded_gifts", "amount_with_gst", **in_order)) == [33, 66, 99, 132]
    assert ok(world.admin.get(f"/api/transforms/{saved['id']}/versions"))[0]["authorType"] == "user"
    asked = audit(db, "assistant.sql_request")
    assert [(r.detail["where"], r.detail["outcome"], r.detail["tries"]) for r in asked] == [
        ("transform", "done", 1),
        ("transform", "done", 0),
    ]
    assert asked[0].target_id == "coded_gifts" and asked[0].detail["proposed"] is True

    # It is rebuilt when its source refreshes.
    world.conn.execute("UPDATE v3.a_codes SET label = 'Annual giving' WHERE code = 'A1  '")
    refresh(world.admin, world.ids["a_codes"])
    assert set(world.column(vic, "coded_gifts", "code_label")) == {"Annual giving"}
    assert world.build_jobs("coded_gifts")[0]["status"] == "succeeded"
    assert len(world.build_jobs("coded_gifts")) == 2
