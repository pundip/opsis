"""L5: history. Which versions of a table stay, looking at and comparing them, bringing one
back, and reading them in SQL."""

from __future__ import annotations

import calendar
import random
import tarfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from opsis.db.models import AuditLog, Dataset, Snapshot
from opsis.services import backups, history
from opsis.services.results_digest import compare
from tests.test_auth import admin_client, person
from tests.test_ingestion import (
    connect,
    make_dataset,
    ok,
    pg_source,
    refresh,
    rows_of,
    run_jobs,
    settings_of,
    snapshot_dirs,
    upload,
)
from tests.test_mcp import Mcp
from tests.test_query_api import source
from tests.test_results_digest import BY_TIER, DONORS_RULE, KPI, TO_DONORS, model
from tests.test_results_digest import World as Boards
from tests.test_transforms import REGION_RULE, SECRET, World, v3, world

__all__ = ["pg_source", "source", "v3", "world"]  # fixtures

ClientFor = Callable[..., TestClient]
MELBOURNE = ZoneInfo("Australia/Melbourne")
DAILY = {"every": 0, "daily": 30, "monthly": 0}


# ---- which versions stay -------------------------------------------------------------------------


@dataclass(frozen=True)
class Made:
    id: int
    created_at: datetime
    kept_as: str | None = None

    @property
    def local(self) -> datetime:
        return self.created_at.astimezone(MELBOURNE)


def staying(made: list[Made], rules: dict[str, int] | None, now: datetime, newest: int) -> set[int]:
    return history.to_keep(made, rules, now=now, timezone="Australia/Melbourne", newest=newest)


def one_by_one(made: list[Made], rules: dict[str, int] | None, newest: int) -> list[Made]:
    """What is left when versions are deleted after each load, as Opsis does it."""
    there: list[Made] = []
    for version in made:
        there.append(version)
        keep = staying(there, rules, version.created_at, newest)
        there = [v for v in there if v.id in keep]
    return there


def test_the_suggested_rules_over_two_and_a_half_years() -> None:
    """Three loads a day: just after midnight, in the morning and just before midnight, which
    are on other days by the clock that the database uses."""
    made: list[Made] = []
    day, last = date(2024, 6, 1), date(2027, 1, 2)
    while day <= last:
        for clock in (time(0, 30), time(9), time(23, 30)):
            at = datetime.combine(day, clock, MELBOURNE).astimezone(UTC)
            kept_as = (
                "Before the clean-up" if (day, clock) == (date(2024, 6, 15), time(9)) else None
            )
            made.append(Made(len(made), at, kept_as))
        day += timedelta(days=1)
    assert len(made) == 946 * 3

    left = one_by_one(made, history.SUGGESTED, newest=3)
    evenings = [last - timedelta(days=n) for n in range(31)]  # 3 December to 2 January
    assert evenings[-1] == date(2026, 12, 3)
    evenings += [date(2026, m, calendar.monthrange(2026, m)[1]) for m in range(1, 12)]
    evenings += [date(2025, m, calendar.monthrange(2025, m)[1]) for m in range(1, 13)]
    assert date(2025, 1, 31) in evenings and date(2024, 12, 31) not in evenings
    expected = {f"{day} 23:30" for day in evenings}
    expected |= {"2027-01-02 00:30", "2027-01-02 09:00"}  # the newest three always stay
    expected |= {"2024-06-15 09:00"}  # and what has a name
    assert {f"{v.local:%Y-%m-%d %H:%M}" for v in left} == expected
    assert len(left) == 31 + 23 + 2 + 1
    # Deleting them day by day leaves the same as deciding about all of them at once.
    assert {v.id for v in left} == staying(made, history.SUGGESTED, made[-1].created_at, 3)

    week = one_by_one(made, {"every": 7, "daily": 0, "monthly": 0}, newest=3)
    assert len(week) == 8 * 3 + 1
    # History is off: the newest few, and what has a name.
    assert [v.id for v in one_by_one(made, None, newest=3)] == [43, *[v.id for v in made[-3:]]]
    assert made[43].kept_as is not None


def test_any_rules_on_any_loads() -> None:
    rng = random.Random(5)
    for _ in range(60):
        at = datetime(2026, 3, 1, tzinfo=UTC)
        made = []
        for number in range(rng.randrange(1, 60)):
            at += timedelta(minutes=rng.choice([15, 300, 1440, 9000, 60000]))
            made.append(Made(number, at, "named" if rng.random() < 0.05 else None))
        rules = {
            "every": rng.choice([0, 0, 2, 20]),
            "daily": rng.choice([0, 3, 40]),
            "monthly": rng.choice([0, 1, 5]),
        }
        newest = rng.randrange(1, 4)
        today = made[-1].local.date()

        def stays(version: Made, all_of: list[Made] = made, r: dict[str, int] = rules,
                  today: date = today, newest: int = newest) -> bool:  # fmt: skip
            """The rules once more, in the plainest way."""
            later = [v for v in all_of if v.created_at > version.created_at]
            last_of_day = not any(v.local.date() == version.local.date() for v in later)
            last_of_month = not any(f"{v.local:%Y%m}" == f"{version.local:%Y%m}" for v in later)
            age = (today - version.local.date()).days
            months = (today.year - version.local.year) * 12 + today.month - version.local.month
            return (
                len(later) < newest
                or version.kept_as is not None
                or (r["every"] > 0 and age <= r["every"])
                or (r["daily"] > 0 and last_of_day and age <= r["daily"])
                or (r["monthly"] > 0 and last_of_month and months <= r["monthly"])
            )

        expected = {v.id for v in made if stays(v)}
        assert staying(made, rules, made[-1].created_at, newest) == expected, rules
        assert {v.id for v in one_by_one(made, rules, newest)} == expected, rules


# ---- in the app ------------------------------------------------------------------------------------


def about(client: TestClient, dataset: str) -> dict[str, Any]:
    found: dict[str, Any] = ok(client.get(f"/api/datasets/{dataset}/history"))
    return found


def ids_of(client: TestClient, dataset: str) -> list[str]:
    """The versions of a dataset, newest first."""
    return [version["id"] for version in about(client, dataset)["versions"]]


def set_rules(client: TestClient, dataset: str, rules: Any, status: int = 200, **more: Any) -> Any:
    body = {"rules": rules, **more}
    return ok(client.put(f"/api/datasets/{dataset}/history", json=body), status)


def on_day(client: TestClient, version: str, days_ago: int, clock: time = time(12)) -> str:
    """As if this version was made then. Returns the day."""
    day = datetime.now(MELBOURNE).date() - timedelta(days=days_ago)
    app: Any = client.app
    with app.state.session_factory() as db:
        row = db.get(Snapshot, uuid.UUID(version))
        row.created_at = datetime.combine(day, clock, MELBOURNE)
        db.commit()
    return day.isoformat()


def load(client: TestClient, dataset: str, days_ago: int | None = None, **body: Any) -> str:
    """Refresh the dataset, and give the new version its day."""
    job = refresh(client, dataset, **body)["lastJob"]
    assert job["status"] == "succeeded", job
    version = str(job["result"]["snapshotId"])
    if days_ago is not None:
        on_day(client, version, days_ago)
    return version


def difference(client: TestClient, dataset: str, before: str, after: str, *key: str) -> Any:
    params: dict[str, Any] = {"before": before, "after": after, "key": list(key)}
    return ok(client.get(f"/api/datasets/{dataset}/history/compare", params=params))


def counts(found: dict[str, Any]) -> tuple[int, int, int]:
    return found["added"], found["removed"], found["changed"]


def test_versions_stay_as_the_dataset_says(
    client_for: ClientFor, pg_source: dict[str, Any]
) -> None:
    client = client_for()
    connection = connect(client, "postgres", pg_source["config"])
    dataset = make_dataset(client, connection, "src.orders", name="orders")["id"]
    run_jobs(client)
    assert [c["name"] for c in about(client, dataset)["columns"]][:2] == ["id", "customer"]
    assert about(client, dataset) | {"versions": [], "columns": []} == {
        "rules": None, "suggested": {"every": 0, "daily": 30, "monthly": 24},
        "most": {"every": 92, "daily": 3660, "monthly": 600}, "newest": 3, "sqlName": None,
        "mayRestore": True, "sizeBytes": 0, "columns": [], "versions": [],
    }  # fmt: skip
    for _ in range(4):
        load(client, dataset)
    assert len(ids_of(client, dataset)) == 3  # without history, as before

    set_rules(client, dataset, {"every": 0, "daily": 10, "monthly": 0})
    days: dict[int, str] = {}
    for version, ago in zip(reversed(ids_of(client, dataset)), (20, 5, 5), strict=True):
        on_day(client, version, ago, time(9 + len(days)))
        days[len(days)] = version
    days |= {3: load(client, dataset, 1)}
    for _ in range(3):
        load(client, dataset)
    there = ids_of(client, dataset)
    # The one of 20 days ago is too old, and the first of 5 days ago was not the last of its day.
    assert set(there) == {days[2], days[3], *there[:3]} and len(there) == 5
    assert sorted(there) == snapshot_dirs(client, dataset)
    found = about(client, dataset)
    assert found["sqlName"] == "history.orders" and found["versions"][0]["current"]
    assert found["sizeBytes"] == sum(v["sizeBytes"] for v in found["versions"][1:]) > 0

    # By hand, under a name: that stays when nothing else would keep it.
    path = f"/api/datasets/{dataset}/history"
    ok(client.put(f"{path}/{days[2]}", json={"name": "  Before the clean-up  "}), 204)
    assert "name" in str(ok(client.put(f"{path}/{days[2]}", json={"name": " "}), 422))
    assert [v["keptAs"] for v in about(client, dataset)["versions"]].count(None) == 4

    # What a change would delete is said first. Nothing is changed by asking.
    shorter = {"every": 0, "daily": 0, "monthly": 0}
    for bad in (shorter, {"daily": 1}, {**shorter, "daily": -1}, {**shorter, "monthly": 601}, 7):
        assert ok(client.put(path, json={"rules": bad}), 422)
    asked = set_rules(client, dataset, None, dryRun=True)
    assert asked["goes"] == 1 and len(ids_of(client, dataset)) == 5
    assert set_rules(client, dataset, None)["goes"] == 1
    assert set(ids_of(client, dataset)) == {days[2], *there[:3]}
    assert sorted(ids_of(client, dataset)) == snapshot_dirs(client, dataset)
    ok(client.put(f"{path}/{days[2]}", json={"name": None}), 204)
    load(client, dataset)
    assert days[2] not in ids_of(client, dataset) and len(ids_of(client, dataset)) == 3

    with client.app.state.session_factory() as db:  # type: ignore[attr-defined]
        found_in_log = [
            (entry.action, entry.detail)
            for entry in db.scalars(select(AuditLog).order_by(AuditLog.id)).all()
            if "history" in entry.action or "version_" in entry.action
        ]
    assert [action for action, _ in found_in_log] == [
        "dataset.history_changed", "dataset.version_kept", "dataset.history_changed",
        "dataset.version_let_go",
    ]  # fmt: skip
    assert found_in_log[2][1] == {"name": "orders", "rules": None, "versionsDeleted": 1}


def test_a_restored_version_gives_the_same_results_as_on_its_day(
    client_for: ClientFor, source: dict[str, Any], db: Session
) -> None:
    """The digest of every chart for everybody, also for somebody who sees some rows only."""
    boards = Boards(client_for, source, db)
    boards.models(
        gifts=model("fund", "region", joins=[TO_DONORS]),
        donors=model("tier", "region", rls=DONORS_RULE),
    )
    boards.dashboard(KPI, BY_TIER)
    dataset, client = boards.ids["gifts"], boards.admin
    set_rules(client, dataset, DAILY)
    then, version = boards.digest(), ids_of(client, dataset)[0]
    on_day(client, version, 3)
    boards.conn.execute("DELETE FROM src.gifts WHERE id % 3 = 0")
    boards.conn.execute("UPDATE src.gifts SET donor_id = 4 WHERE id % 5 = 0")
    load(client, dataset)
    assert len(compare(then, boards.digest())["changes"]) == len(then["items"]) == 6

    ok(client.post(f"/api/datasets/{dataset}/history/{version}/restore"), 202)
    run_jobs(client)
    now = boards.digest()
    assert compare(then, now)["changes"] == [] and len(now["items"]) == 6
    # It is a new version. The one it came from and the one it took the place of are there.
    found = about(client, dataset)["versions"]
    assert [v["mode"] for v in found] == ["restored", "full", "full"]
    assert found[0]["current"] and found[2]["id"] == version
    assert found[0]["rowCount"] == 2000 > found[1]["rowCount"]
    again = f"/api/datasets/{dataset}/history/{found[0]['id']}/restore"
    assert ok(client.post(again), 409)["error"]["code"] == "already_current"
    with client.app.state.session_factory() as fresh:  # type: ignore[attr-defined]
        logged = fresh.scalar(select(AuditLog).where(AuditLog.action == "dataset.restored"))
        assert logged.detail["version"] == version

    # The next refresh asks the source again.
    load(client, dataset)
    assert about(client, dataset)["versions"][0]["rowCount"] == boards.count(
        "SELECT count(*) FROM src.gifts"
    )


@pytest.mark.parametrize("raw_keep", [0, 1])
def test_a_growing_table_is_loaded_afresh_after_a_restore(
    client_for: ClientFor, pg_source: dict[str, Any], raw_keep: int
) -> None:
    client, conn = client_for(), pg_source["conn"]
    connection = connect(client, "postgres", pg_source["config"])
    dataset = make_dataset(
        client, connection, "src.orders", name="orders", refreshMode="merge",
        cursorField="updated_at", rawKeep=raw_keep,
    )["id"]  # fmt: skip
    run_jobs(client)
    first = ids_of(client, dataset)[0]
    set_rules(client, dataset, DAILY)
    conn.execute("UPDATE src.orders SET customer = 'Dee', updated_at = '2026-02-01' WHERE id = 1")
    second = load(client, dataset)
    found = difference(client, dataset, first, second, "id")
    assert counts(found) == (0, 0, 1)
    [row] = found["rows"]
    names = [c["name"] for c in found["columns"]]
    assert names[0] == "id" and row["before"][0] == row["after"][0] == 1
    assert (row["before"][1], row["after"][1]) == ("Ana", "Dee")

    ok(client.post(f"/api/datasets/{dataset}/history/{first}/restore"), 202)
    run_jobs(client)
    assert {row["customer"] for row in rows_of(client, dataset)} == {
        "Ana",
        "Ben",
        "Cy; DROP TABLE x",
    }
    shown = ok(client.get(f"/api/datasets/{dataset}"))
    assert shown["snapshot"]["mode"] == "restored" and shown["lastJob"]["restored"]
    # It was not made of the raw data that is there, so it is not made again from it.
    assert not shown["raw"]["canRebuild"]
    # What changed since is older than the cursor: only a whole load brings it.
    job = refresh(client, dataset)["lastJob"]
    assert job["result"]["rowCount"] == 3
    assert {row["customer"] for row in rows_of(client, dataset)} == {
        "Dee",
        "Ben",
        "Cy; DROP TABLE x",
    }
    assert ok(client.get(f"/api/datasets/{dataset}"))["raw"]["canRebuild"] == bool(raw_keep)


def test_only_tables_from_a_source_are_restored(world: World) -> None:  # noqa: F811
    world.make("arts", "SELECT gift_id, region FROM gifts")
    days = connect(world.admin, "date", {"start": "2026-01-01", "end": "2026-12-31"}, name="days")
    dates = make_dataset(world.admin, days, "dates", name="dates")["id"]
    run_jobs(world.admin)
    for dataset in (world.ids["arts"], dates):
        found = about(world.admin, dataset)
        assert not found["mayRestore"]
        path = f"/api/datasets/{dataset}/history/{found['versions'][0]['id']}/restore"
        assert ok(world.admin.post(path), 409)["error"]["code"] == "not_restorable"


# ---- what differs ----------------------------------------------------------------------------------


def test_what_differs_between_two_versions(
    client_for: ClientFor, pg_source: dict[str, Any]
) -> None:
    client, conn = client_for(), pg_source["conn"]
    conn.execute("CREATE TABLE src.t (id integer, side text, n integer, amount numeric(10,2))")
    conn.execute(
        "INSERT INTO src.t SELECT n, 'a', n, n FROM generate_series(1, 200) n "
        "UNION ALL SELECT NULL, 'a', 0, 0"
    )
    connection = connect(client, "postgres", pg_source["config"])
    dataset = make_dataset(client, connection, "src.t", name="t")["id"]
    run_jobs(client)
    first = ids_of(client, dataset)[0]
    set_rules(client, dataset, {"every": 1, "daily": 0, "monthly": 0})
    same = load(client, dataset)
    for key in ([], ["id"], ["id", "side"]):
        found = difference(client, dataset, first, same, *key)
        assert counts(found) == (0, 0, 0) and found["rows"] == [] and found["key"] == key

    conn.execute("DELETE FROM src.t WHERE id <= 5")
    conn.execute("INSERT INTO src.t SELECT n, 'a', n, n FROM generate_series(201, 260) n")
    conn.execute("UPDATE src.t SET amount = amount + 0.5 WHERE id BETWEEN 11 AND 17")
    conn.execute("UPDATE src.t SET n = NULL WHERE id = 20")
    second = load(client, dataset)
    found = difference(client, dataset, first, second, "id")
    assert counts(found) == (60, 5, 8)
    whats = [row["what"] for row in found["rows"]]
    assert whats == ["changed"] * 8 + ["added"] * 50 + ["removed"] * 5  # no more than 50 of each
    assert [c["name"] for c in found["columns"]] == ["id", "side", "n", "amount"]
    assert found["rows"][0] == {
        "what": "changed", "before": [11, "a", 11, "11.00"], "after": [11, "a", 11, "11.50"],
    }  # fmt: skip
    assert found["rows"][7]["after"] == [20, "a", None, "20.00"]
    assert found["rows"][8] == {"what": "added", "before": None, "after": [201, "a", 201, "201.00"]}
    assert found["rows"][-1] == {"what": "removed", "before": [5, "a", 5, "5.00"], "after": None}
    # The other way round, and without a key: then a changed row is one that went and one that came.
    assert counts(difference(client, dataset, second, first, "id")) == (5, 60, 8)
    loose = difference(client, dataset, first, second)
    assert counts(loose) == (68, 13, 0)
    assert [row["what"] for row in loose["rows"]] == ["added"] * 50 + ["removed"] * 13

    # The same numbers, stored more widely: nothing differs.
    conn.execute("ALTER TABLE src.t ALTER n TYPE bigint, ALTER amount TYPE numeric(20,6)")
    wider = load(client, dataset)
    for key in ([], ["id"]):
        assert counts(difference(client, dataset, second, wider, *key)) == (0, 0, 0)

    # Rows that are the same: how many more there are.
    conn.execute("INSERT INTO src.t SELECT 300, 'b', 1, 1 FROM generate_series(1, 7)")
    conn.execute("INSERT INTO src.t VALUES (301, 'b', 1, 1)")
    repeated = load(client, dataset)
    conn.execute("INSERT INTO src.t SELECT 300, 'b', 1, 1 FROM generate_series(1, 2)")
    more = load(client, dataset)
    found = difference(client, dataset, repeated, more)
    assert counts(found) == (2, 0, 0) and len(found["rows"]) == 2
    found = difference(client, dataset, wider, more)
    assert counts(found) == (10, 0, 0) and len(found["rows"]) == 6  # five of the nine, and one
    params: dict[str, Any] = {"before": wider, "after": more, "key": ["id"]}
    path = f"/api/datasets/{dataset}/history/compare"
    refused = ok(client.get(path, params=params), 422)["error"]
    assert (
        refused["code"] == "not_a_key" and "(1 value is there more than once)" in refused["message"]
    )

    # Columns that came, went, or have another type are said, and not compared.
    conn.execute("ALTER TABLE src.t DROP side, ADD city text DEFAULT 'here', ALTER n TYPE text")
    conn.execute("DELETE FROM src.t WHERE id = 300")
    last = load(client, dataset)
    found = difference(client, dataset, second, last, "id")
    assert (found["newColumns"], found["goneColumns"], found["retypedColumns"]) == (
        ["city"], ["side"], ["n"],
    )  # fmt: skip
    assert counts(found) == (1, 0, 0) and [c["name"] for c in found["columns"]] == ["id", "amount"]
    for bad in ("n", "side", "nothing"):
        params = {"before": second, "after": last, "key": [bad]}
        assert ok(client.get(path, params=params), 422)
    params = {"before": str(uuid.uuid4()), "after": last}
    assert ok(client.get(path, params=params), 404)
    assert ok(client.get(path, params={"before": "x", "after": last}), 404)


def test_a_key_of_choice_is_checked_in_shared_files_too(
    client_for: ClientFor, pg_source: dict[str, Any]
) -> None:
    client, conn = client_for(), pg_source["conn"]
    add = "INSERT INTO src.orders (id, customer, updated_at) VALUES (%s, %s, %s)"
    conn.execute(add, (4, "Ana", "2026-01-08"))
    connection = connect(client, "postgres", pg_source["config"])
    dataset = make_dataset(
        client, connection, "src.orders", name="t", refreshMode="merge", cursorField="updated_at"
    )["id"]
    run_jobs(client)
    first = ids_of(client, dataset)[0]
    conn.execute(add, (5, "Eve", "2026-02-01"))
    second = load(client, dataset)
    folder = settings_of(client).data_dir / "datasets" / dataset
    files = [{f.stat().st_ino for f in (folder / v).glob("*.parquet")} for v in (first, second)]
    assert files[0] < files[1]  # the new row has a file of its own
    assert counts(difference(client, dataset, first, second, "id")) == (1, 0, 0)
    assert counts(difference(client, dataset, first, second)) == (1, 0, 0)
    # Ana is there twice, in the file that both have.
    params = {"before": first, "after": second, "key": ["customer"]}
    path = f"/api/datasets/{dataset}/history/compare"
    assert ok(client.get(path, params=params), 422)["error"]["code"] == "not_a_key"


# ---- who sees what -----------------------------------------------------------------------------------


def test_the_rules_of_today_hold_for_earlier_versions(
    world: World,  # noqa: F811
    v3: dict[str, Any],  # noqa: F811
) -> None:
    gifts, conn = world.ids["gifts"], v3["conn"]
    set_rules(world.admin, gifts, {"every": 1, "daily": 0, "monthly": 0})
    first = ids_of(world.admin, gifts)[0]
    conn.execute("UPDATE v3.gifts SET amount = amount + 1 WHERE gift_id IN (1, 3)")  # NSW, VIC
    conn.execute("DELETE FROM v3.gifts WHERE gift_id IN (4, 6)")  # NSW, VIC
    second = load(world.admin, gifts)
    assert len(world.rows(world.vic, "gifts", version=first)["rows"]) == 12  # no rule yet

    world.rule("gifts", REGION_RULE)  # made after both versions
    for version, mine, everybodys in ((first, 4, 12), (second, 3, 10)):
        seen = world.rows(world.vic, "gifts", version=version)
        assert len(seen["rows"]) == seen["rowCount"] == mine and seen["rlsApplied"]
        assert SECRET not in str(seen)
        assert world.rows(world.admin, "gifts", version=version)["rowCount"] == everybodys
    assert counts(difference(world.admin, gifts, first, second, "gift_id")) == (0, 2, 2)
    for key in (["gift_id"], []):
        found = difference(world.vic, gifts, first, second, *key)
        assert counts(found) == ((0, 1, 1) if key else (1, 2, 0)) and found["rlsApplied"]
        assert SECRET not in str(found)

    # A rule of another table reaches earlier versions by way of a relationship.
    world.change({"op": "remove", "path": "/tables/gifts/rls"})
    assert world.rows(world.vic, "gifts", version=first)["rowCount"] == 12
    world.rule("donors", REGION_RULE)
    world.relate(
        "r1",
        {
            "from": {"table": "gifts", "columns": ["donor_id"]},
            "to": {"table": "donors", "columns": ["donor_id"]},
        },
    )
    assert set(world.column(world.vic, "gifts", "donor_id", version=first)) == {3}
    found = difference(world.vic, gifts, first, second, "gift_id")
    assert counts(found) == (0, 1, 0) and found["rows"][0]["before"][0] == 6

    # A version without the column that a rule needs, or with another type of it, is shown to
    # those alone whom the rule does not limit.
    world.change({"op": "remove", "path": "/relationships/r1"})
    conn.execute("ALTER TABLE v3.gifts ADD city text DEFAULT 'VIC', ALTER code TYPE text")
    third = load(world.admin, gifts)
    world.rule("gifts", [{"filter": "city IN {{ user.attributes.regions }}"}])
    assert world.rows(world.vic, "gifts", version=third)["rowCount"] == 10
    conn.execute("UPDATE v3.gifts SET city = NULL")
    conn.execute("ALTER TABLE v3.gifts ALTER city DROP DEFAULT, ALTER city TYPE integer USING NULL")
    fourth = load(world.admin, gifts)
    conn.execute("ALTER TABLE v3.gifts ALTER city TYPE text")
    conn.execute("UPDATE v3.gifts SET city = region")
    load(world.admin, gifts)
    assert world.count(world.vic, "gifts") == 3
    for version in (first, fourth):
        path = f"/api/datasets/{gifts}/rows"
        refused = ok(world.vic.post(path, json={"version": version}), 403)["error"]
        assert refused["code"] == "version_hidden"
        path = f"/api/datasets/{gifts}/history/compare"
        for params in ({"before": version, "after": third}, {"before": third, "after": version}):
            assert ok(world.vic.get(path, params=params), 403)["error"]["code"] == "version_hidden"
        assert world.rows(world.admin, "gifts", version=version)["rowCount"] in (12, 10)


def test_earlier_versions_of_a_transform(world: World) -> None:  # noqa: F811
    """They inherit by the way in which they were built."""
    world.rule("gifts", REGION_RULE)
    world.make("arts", "SELECT gift_id, region AS place FROM gifts")
    arts = world.ids["arts"]
    set_rules(world.admin, arts, DAILY)
    first = ids_of(world.admin, arts)[0]
    world.save(
        "arts", "SELECT gift_id, region AS area, amount FROM gifts WHERE gift_id > 3", base=1
    )
    second = ids_of(world.admin, arts)[0]
    assert first != second
    for version, mine in ((first, [3, 6, 9, 12]), (second, [6, 9, 12])):
        assert sorted(world.column(world.vic, "arts", "gift_id", version=version)) == mine
    found = difference(world.vic, arts, first, second, "gift_id")
    assert counts(found) == (0, 1, 0)
    assert (found["newColumns"], found["goneColumns"]) == (["area", "amount"], ["place"])


def test_who_may_use_history(client_for: ClientFor, world: World) -> None:  # noqa: F811
    gifts = world.ids["gifts"]
    version = ids_of(world.admin, gifts)[0]
    viewer, _ = person(client_for, world.admin, "view@example.test", "viewer", **world.settings)
    world.restrict("gifts", world.everywhere_id)
    path = f"/api/datasets/{gifts}/history"
    calls: list[tuple[str, str, Any]] = [
        ("GET", path, None),
        ("PUT", path, {"rules": DAILY}),
        ("GET", f"{path}/compare?before={version}&after={version}", None),
        ("PUT", f"{path}/{version}", {"name": "x"}),
        ("POST", f"{path}/{version}/restore", None),
        ("POST", f"/api/datasets/{gifts}/rows", {"version": version}),
    ]
    for method, url, body in calls:
        for client, code in ((viewer, "forbidden"), (world.vic, "dataset_forbidden")):
            refused = ok(client.request(method, url, json=body), 403)
            assert refused["error"]["code"] == code, url
    assert ids_of(world.everywhere, gifts) == [version]
    # A version is found by its own dataset only.
    other = f"/api/datasets/{world.ids['donors']}"
    assert ok(world.admin.post(f"{other}/rows", json={"version": version}), 404)
    assert ok(world.admin.put(f"{other}/history/{version}", json={"name": "x"}), 404)
    assert ok(world.admin.post(f"{other}/history/{version}/restore"), 404)


# ---- in SQL ------------------------------------------------------------------------------------------


def lab(client: TestClient, sql: str, status: int = 200) -> Any:
    return ok(client.post("/api/sql-lab/run", json={"sql": sql}), status)


def test_history_in_sql(world: World, v3: dict[str, Any]) -> None:  # noqa: F811
    gifts, conn = world.ids["gifts"], v3["conn"]
    refused = lab(world.admin, "SELECT * FROM history.gifts")["error"]
    assert "There is no history of gifts" in refused["message"]
    set_rules(world.admin, gifts, DAILY)
    first = on_day(world.admin, ids_of(world.admin, gifts)[0], 9)
    on_day(world.admin, load(world.admin, gifts), 5, time(8))  # not the last of its day
    conn.execute("DELETE FROM v3.gifts WHERE gift_id > 10")
    conn.execute("ALTER TABLE v3.gifts ADD city text DEFAULT 'here', DROP note")
    second = on_day(world.admin, load(world.admin, gifts), 5, time(18))
    conn.execute("UPDATE v3.gifts SET amount = 0")
    load(world.admin, gifts)
    today = datetime.now(MELBOURNE).date().isoformat()

    per_day = (
        "SELECT version_date, count(*) AS n, sum(amount) AS total, count(city) AS cities, "
        "count(note) AS notes FROM history.gifts GROUP BY ALL ORDER BY 1"
    )
    found = lab(world.admin, per_day)
    assert [[row[0], int(row[1]), float(row[2]), *map(int, row[3:])] for row in found["rows"]] == [
        [first, 12, 780, 0, 12], [second, 10, 550, 10, 0], [today, 10, 0, 10, 0],
    ]  # fmt: skip
    assert found["columns"][0] == {"name": "version_date", "type": "date"}
    # It is called gifts in the rest of the query, and reads beside the table itself.
    joined = (
        "SELECT count(*) FROM history.gifts JOIN gifts AS now USING (gift_id) "
        "WHERE gifts.amount <> now.amount"
    )
    assert int(lab(world.admin, joined)["rows"][0][0]) == 20
    schema = ok(world.admin.get("/api/sql-lab/schema"))
    assert {t["name"]: t["history"] for t in schema} == {
        "gifts": True, "donors": False, "a_codes": False,
    }  # fmt: skip
    for sql in ("SELECT * FROM history.donors", "SELECT * FROM history.nothing",
                "SELECT * FROM other.gifts", "SELECT * FROM opsis.history.gifts"):  # fmt: skip
        assert lab(world.admin, sql)["error"], sql

    # A transform over time. The dataset's rules carry over to it, by columns that every version has.
    world.make("over_time", "SELECT version_date, gift_id, region, amount FROM history.gifts")
    world.make("cities", "SELECT version_date, gift_id, city FROM history.gifts")
    assert world.count(world.vic, "over_time") == 32
    world.rule("gifts", REGION_RULE)
    assert world.count(world.admin, "over_time") == 32
    assert world.rows(world.vic, "over_time")["rowCount"] == 4 + 3 + 3
    assert set(world.column(world.vic, "over_time", "region")) == {"VIC"}
    assert world.count(world.vic, "cities") == 0  # nothing in it tells whose rows they are
    refused = ok(world.vic.post("/api/sql-lab/run", json={"sql": per_day}), 403)["error"]
    assert refused["code"] == "history_limited"
    world.rule("gifts", [{"filter": "city = 'here'"}])  # the first version does not have it
    world.save("cities", "SELECT version_date, gift_id, city FROM history.gifts ORDER BY 1", base=1)
    assert world.count(world.vic, "cities") == 0
    assert world.count(world.admin, "cities") == 32

    # History stays on while something reads it, and a refresh builds what reads it again.
    refused = set_rules(world.admin, gifts, None, 409)["error"]
    assert refused["code"] == "history_used"
    assert "over_time" in refused["message"] and "cities" in refused["message"]
    conn.execute("DELETE FROM v3.gifts WHERE gift_id > 5")
    load(world.admin, gifts)
    assert world.count(world.admin, "over_time") == 12 + 10 + 5
    for name in ("over_time", "cities"):
        ok(world.admin.delete(f"/api/transforms/{world.ids[name]}"), 204)
    assert set_rules(world.admin, gifts, None)["goes"] == 1  # the newest three stay


def test_a_column_with_the_name_of_the_date(client_for: ClientFor) -> None:
    client = admin_client(client_for, feature_sql_lab=True)
    file = upload(client, "a.csv", b"Version_Date,n\nx,1\n")["file"]
    connection = connect(client, "file", {"file": file})
    dataset = make_dataset(client, connection, "a", name="a")["id"]
    run_jobs(client)
    set_rules(client, dataset, DAILY)
    found = lab(client, "SELECT * FROM history.a")
    names = [c["name"].lower() for c in found["columns"]]
    assert names == ["version_date_", "version_date", "n"] and found["rows"][0][1] == "x"


def test_raw_data_and_history_side_by_side(world: World) -> None:  # noqa: F811
    """One query may read all three of a dataset, in a build too."""
    gifts = world.ids["gifts"]
    ok(world.admin.patch(f"/api/datasets/{gifts}", json={"rawKeep": 2}))
    set_rules(world.admin, gifts, DAILY)
    load(world.admin, gifts)
    sql = (
        "SELECT (SELECT count(*) FROM raw.gifts) AS raw, count(*) AS n "
        "FROM history.gifts AS h JOIN gifts USING (gift_id)"
    )
    world.make("sides", sql)
    found = world.rows(world.admin, "sides")["rows"]
    assert found == [[lab(world.admin, "SELECT count(*) FROM raw.gifts")["rows"][0][0], 12]]


# ---- backups -----------------------------------------------------------------------------------------


def test_a_backup_holds_the_versions_that_are_kept(
    client_for: ClientFor, pg_source: dict[str, Any], db: Session, tmp_path: Path
) -> None:
    client = client_for(backup_dir=tmp_path / "backups")
    connection = connect(client, "postgres", pg_source["config"])
    ids = {
        name: make_dataset(client, connection, "src.orders", name=name)["id"]
        for name in ("kept", "named", "plain")
    }
    run_jobs(client)
    set_rules(client, ids["kept"], DAILY)
    for name, days in (("kept", (3, 2, 1)), ("named", (3, 2)), ("plain", (3, 2))):
        for version, ago in zip(ids_of(client, ids[name]), days, strict=False):
            on_day(client, version, ago)
        load(client, ids[name], 1)
        load(client, ids[name])
    [_, _, oldest] = ids_of(client, ids["named"])
    path = f"/api/datasets/{ids['named']}/history/{oldest}"
    ok(client.put(path, json={"name": "As it was"}), 204)
    there = {name: ids_of(client, dataset) for name, dataset in ids.items()}
    assert [len(there[name]) for name in ids] == [3, 3, 3]

    settings = settings_of(client)
    made = backups.create(db, settings)
    with tarfile.open(settings.backup_dir / made["file"]) as tar:
        inside = {n for n in tar.getnames() if n.endswith(".parquet") and n.startswith("datasets/")}
    assert {tuple(name.split("/")[1:3]) for name in inside} == {
        *((ids["kept"], version) for version in there["kept"]),
        (ids["named"], there["named"][0]), (ids["named"], oldest), (ids["plain"], there["plain"][0]),
    }  # fmt: skip

    target = "opsis_restore_history"
    server = settings.sqlalchemy_url.set(database="postgres")
    admin = create_engine(server, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {target} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {target}"))
    elsewhere = settings.model_copy(update={"data_dir": tmp_path / "restored"})
    elsewhere.data_dir.mkdir()
    backups.restore(elsewhere, settings.backup_dir / made["file"], database=target)
    engine = create_engine(settings.sqlalchemy_url.set(database=target))
    with sessionmaker(engine)() as restored:
        history.forget_missing(restored, elsewhere)  # as the worker does when it starts
        for name, expected in (("kept", 3), ("named", 2), ("plain", 1)):
            dataset = restored.scalar(select(Dataset).where(Dataset.name == name))
            assert dataset is not None
            rows = restored.scalars(select(Snapshot.id).where(Snapshot.dataset_id == dataset.id))
            found = history.describe(restored, elsewhere, dataset)["versions"]
            assert len(rows.all()) == len(found) == expected and found[0]["current"], name
    engine.dispose()
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE {target} WITH (FORCE)"))
    admin.dispose()


def test_agents_hear_of_history(world: World) -> None:  # noqa: F811
    set_rules(world.admin, world.ids["gifts"], DAILY)
    body = {"name": "x", "scopes": ["read", "edit"]}
    keys = [
        ok(client.post("/api/tokens", json=body), 201)["token"]
        for client in (world.admin, world.vic)
    ]
    asking = Mcp(world.admin, keys[0])
    assert asking.call("describe_dataset", dataset="gifts")["history"] == "history.gifts"
    assert "history" not in asking.call("describe_dataset", dataset="donors")
    sql = "SELECT max(version_date) AS d, count(*) AS n FROM history.gifts"
    [row] = asking.call("run_sql", sql=sql)["rows"]
    assert row[1] == 12
    # Somebody whom a rule limits cannot read it, so they are not told of it.
    world.rule("gifts", REGION_RULE)
    limited = Mcp(world.vic, keys[1])
    assert "history" not in limited.call("describe_dataset", dataset="gifts")
    assert "you cannot read its history in SQL" in limited.fail("run_sql", sql=sql)
