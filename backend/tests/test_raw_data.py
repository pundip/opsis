"""L2: raw data, making a table again from it, and changing a dataset after it was made."""

from __future__ import annotations

import io
import random
import shutil
import tarfile
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from opsis.connectors.base import ColumnSpec, ColumnType
from opsis.connectors.convert import Conversion
from opsis.db.models import AuditLog, Dataset, RawLoad
from opsis.services import backups
from opsis.storage import raw
from tests.test_auth import SIGN_IN, admin_client, person
from tests.test_ingestion import (
    connect,
    make_dataset,
    needs_mysql,
    ok,
    pg_source,
    refresh,
    rows_of,
    run_jobs,
    settings_of,
    snapshot_dirs,
    upload,
)
from tests.test_legacy_data import legacy_mysql, pg_legacy
from tests.test_scripts import fill, make, run, service
from tests.test_transforms import REGION_RULE, SECRET, World, steps, v3, world

__all__ = ["legacy_mysql", "pg_legacy", "pg_source", "service", "v3", "world"]  # fixtures

ClientFor = Callable[..., TestClient]

CSV = (
    "code,amount,day,seen\n"
    "007,12.5,1/2/2026,2026-01-05\n"
    "010,n/a,13/2/2026,2026-01-06\n"
    "abc,7,3/2/2026,0000-00-00\n"
)


def detail(client: TestClient, dataset: str) -> dict[str, Any]:
    found: dict[str, Any] = ok(client.get(f"/api/datasets/{dataset}"))
    return found


def loads(client: TestClient, dataset: str) -> list[str]:
    """The folders with raw data of this dataset."""
    folder = settings_of(client).data_dir / "raw" / dataset
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def made_of(client: TestClient, dataset: str) -> tuple[Any, ...]:
    """What people see of the table: its columns and rows, and what was emptied in it."""
    shown = ok(client.get(f"/api/datasets/{dataset}/preview?limit=1000"))
    report = detail(client, dataset)["snapshot"]["report"]
    return shown["columns"], sorted(shown["rows"], key=repr), report


def rebuild(client: TestClient, dataset: str) -> dict[str, Any]:
    job = ok(client.post(f"/api/datasets/{dataset}/rebuild"), 202)
    assert job["fromRaw"] is True
    run_jobs(client)
    found = detail(client, dataset)
    assert found["lastJob"]["status"] == "succeeded", found["lastJob"]
    return found


def set_types(client: TestClient, dataset: str, **overrides: Any) -> dict[str, Any]:
    chosen = {
        k: v if isinstance(v, dict) or v is None else {"type": v} for k, v in overrides.items()
    }
    return ok(client.put(f"/api/datasets/{dataset}/columns", json={"overrides": chosen}))


def workbook() -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Gifts"
    for row in (
        ["code", "amount", "when", "ok"],
        ["007", 12.5, datetime(2026, 1, 5, 9, 30), True],
        [10, "n/a", datetime(2026, 1, 6), False],
        [None, 7, "soon", None],
    ):
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def num(value: Any) -> float | None:
    return None if value is None else float(value)  # decimals come back as text


# ---- cleaning what was kept is cleaning what came ------------------------------------------------

VALUES: dict[str, list[Any]] = {
    "whole": [0, 1, -3, 2**31, 2**53 + 1],
    "huge": [2**63, 10**30],
    "fraction": [0.5, 1.0, -2.25, 1e15],
    "no number": [float("nan"), float("inf")],
    "exact": [Decimal("10.50"), Decimal("0.000001"), Decimal("12345678901234567890.123")],
    "text": ["", "a", "12", "1.5", "2026-01-05", "true", "0000-00-00", "2026-02-30", "NaN"],
    "day": [date(2026, 1, 5), date(1, 1, 1), date(9999, 12, 31)],
    "clock": [datetime(2026, 1, 5, 10), datetime(1899, 12, 30), datetime(2026, 1, 5, 1, 2, 3, 4)],
    "instant": [datetime(2026, 1, 5, 10, tzinfo=UTC), datetime(1999, 7, 1, tzinfo=UTC)],
    "offset": [datetime(2026, 1, 5, 10, tzinfo=timezone(timedelta(hours=11)))],
    "truth": [True, False],
    "bytes": [b"", b"\x01", b"\x05", b"abc", b"\xff\xfe"],
    "span": [time(1, 30), timedelta(hours=-2)],
    "other": [{"a": 1}, [1, "b"], uuid.UUID(int=5)],
}
COLUMNS = [
    ColumnSpec("c", ColumnType.STRING),
    ColumnSpec("c", ColumnType.JSON),
    ColumnSpec("c", ColumnType.INTEGER),
    ColumnSpec("c", ColumnType.FLOAT),
    ColumnSpec("c", ColumnType.DECIMAL),
    ColumnSpec("c", ColumnType.DECIMAL, scale=2),
    ColumnSpec("c", ColumnType.BOOLEAN),
    ColumnSpec("c", ColumnType.DATE),
    ColumnSpec("c", ColumnType.TIMESTAMP),
    ColumnSpec("c", ColumnType.TIMESTAMP, tz_aware=True),
]


# Kinds of values that a source may send in one column: text, beside anything, is what does not
# fit the column, such as the date 0000-00-00.
BESIDE = [
    *((kind, "text") for kind in VALUES if kind not in ("text", "no number")),
    ("whole", "fraction"),
    ("whole", "exact"),
    ("whole", "huge"),
    ("whole", "truth"),
    ("whole", "bytes"),
    ("fraction", "exact"),
    ("fraction", "truth"),
    ("day", "clock"),
]


@pytest.mark.parametrize("invalid_dates", ["null", "text"])
def test_what_is_kept_cleans_to_the_same_as_what_came(invalid_dates: str) -> None:
    dice = random.Random(7)
    for column in COLUMNS:
        for main, other in [(kind, None) for kind in VALUES] + BESIDE:
            if column.type is ColumnType.BOOLEAN and (
                main == "huge" or (other and (main, other) != ("truth", "text"))
            ):
                continue
            if column.type in (ColumnType.DATE, ColumnType.TIMESTAMP) and main not in (
                "day", "clock", "instant", "offset", "text",
            ):  # fmt: skip
                continue
            straight = Conversion(invalid_dates=invalid_dates)
            kept = Conversion(invalid_dates=invalid_dates, keep=raw.Natural())
            for _ in range(8):
                values = [dice.choice(VALUES[main]) for _ in range(dice.randint(0, 6))]
                if other is not None:
                    values += [dice.choice(VALUES[other]) for _ in range(dice.randint(0, 2))]
                values += [None] * dice.randint(0, 2)
                dice.shuffle(values)
                want = straight.batch([column], [(value,) for value in values])
                got = kept.batch([column], [(value,) for value in values])
                assert got.schema == want.schema
                assert str(got.to_pydict()) == str(want.to_pydict()), (column, main, other, values)
            assert _counts(kept) == _counts(straight), (column, main, other)


def _counts(conversion: Conversion) -> dict[str, int]:
    return {entry["column"]: entry["count"] for entry in conversion.report()["emptied"]}


def test_mixed_values_are_kept_as_they_came() -> None:
    """Arrow on its own bends them: a date and time beside a date loses its time."""
    column = ColumnSpec("c", ColumnType.TIMESTAMP)
    mixed = [date(2026, 1, 5), datetime(2026, 1, 6, 10, 30), None]
    assert raw.natural(mixed, column).to_pylist() == ["2026-01-05", "2026-01-06 10:30:00", None]
    number = ColumnSpec("c", ColumnType.INTEGER)
    assert raw.natural([5, True, b"\x05"], number).to_pylist() == ["5", "1", "5"]
    # A page without a single value says nothing of the kind of those to come.
    pages = raw.Natural()
    truth = ColumnSpec("c", ColumnType.BOOLEAN)
    assert pages.add([truth], [(None,)]).column(0).type == pa.bool_()
    assert pages.add([truth], [(2,), (0,)]).column(0).to_pylist() == [2, 0]


def test_a_column_changes_its_kind_only_a_few_times(tmp_path: Path) -> None:
    """Values of two kinds in turn must not make a file for every page."""
    from tests.conftest import make_settings

    writer = raw.RawWriter(make_settings(data_dir=tmp_path), uuid.uuid4())
    column = ColumnSpec("c", ColumnType.DATE)
    for page in range(40):
        writer.add([column], [(date(2026, 1, 5),), (None,)] if page % 2 else [("0000-00-00",)])
    kept = writer.finish()
    files = sorted(p.name for p in writer.final.iterdir())
    assert kept.rows == 60 and len(files) <= 2
    found = [v for batch in raw.batches(writer.final) for v in batch.column(0).to_pylist()]
    assert (
        found.count("0000-00-00") == 20
        and found.count("2026-01-05") + found.count(date(2026, 1, 5)) == 20
    )


# ---- with and without raw data -------------------------------------------------------------------


@needs_mysql
def test_keeping_raw_data_changes_no_table(
    client_for: ClientFor, legacy_mysql: dict[str, Any], pg_legacy: dict[str, Any],  # noqa: F811
    pg_source: dict[str, Any],  # noqa: F811
) -> None:  # fmt: skip
    client = client_for()
    csv = upload(client, "gifts.csv", CSV.encode())["file"]
    xlsx = upload(client, "gifts.xlsx", workbook())["file"]
    sources = [
        ("mysql", legacy_mysql["config"], "a_codes"),
        ("mysql", {**legacy_mysql["config"], "invalid_dates": "text"}, "a_codes"),
        ("postgres", pg_legacy["config"], "legacy.events"),
        ("postgres", pg_source["config"], "src.orders"),
        ("file", {"file": csv}, "gifts"),
        ("file", {"file": xlsx}, "Gifts"),
    ]
    for number, (connector, config, stream) in enumerate(sources):
        connection = connect(client, connector, config, name=f"source {number}")
        without = make_dataset(client, connection, stream, name=f"without_{number}", rawKeep=0)
        keeping = make_dataset(client, connection, stream, name=f"keeping_{number}")
        run_jobs(client)
        assert made_of(client, keeping["id"]) == made_of(client, without["id"]), stream
        assert len(loads(client, keeping["id"])) == 1 and loads(client, without["id"]) == []
        before = made_of(client, keeping["id"])
        rebuild(client, keeping["id"])
        assert made_of(client, keeping["id"]) == before, stream


# ---- the source is switched off ------------------------------------------------------------------


@needs_mysql
def test_a_database_table_is_made_again_without_the_database(
    client_for: ClientFor, legacy_mysql: dict[str, Any]  # noqa: F811
) -> None:  # fmt: skip
    client = client_for()
    connection = connect(client, "mysql", legacy_mysql["config"])
    dataset = make_dataset(client, connection, "a_codes", name="codes")["id"]
    run_jobs(client)
    before = made_of(client, dataset)
    emptied = {e["column"]: e["count"] for e in before[2]["emptied"]}
    assert emptied["start_date"] == 4 and emptied["end_date"] == 3
    with legacy_mysql["conn"].cursor() as cur:
        cur.execute("DROP DATABASE opsis_legacy")
    assert refresh(client, dataset)["lastJob"]["status"] == "failed"

    found = rebuild(client, dataset)
    assert found["snapshot"]["mode"] == "rebuilt" and made_of(client, dataset) == before

    # What was emptied is still there: it comes back when somebody chooses text.
    job = set_types(client, dataset, start_date="text", end_date="text", amount_text="decimal")[
        "job"
    ]
    assert job["type"] == "dataset.refresh" and job["fromRaw"] is True
    run_jobs(client)
    rows = {row["id"]: row for row in rows_of(client, dataset)}
    assert [rows[n]["start_date"] for n in range(1, 7)] == [
        "2020-01-01", "2020-05-00", "2020-00-00", "0000-00-00", None, "2021-02-30",
    ]  # fmt: skip
    assert rows[2]["end_date"] == "0000-00-00 00:00:00"
    assert [num(rows[n]["amount_text"]) for n in range(1, 6)] == [12, None, None, 1234, 7]
    report = detail(client, dataset)["snapshot"]["report"]
    assert {e["column"] for e in report["emptied"]} & {"start_date", "end_date"} == set()

    # And back: everything is as it was at first.
    set_types(client, dataset, start_date=None, end_date=None, amount_text=None)
    run_jobs(client)
    assert made_of(client, dataset) == before


def test_a_file_is_made_again_without_the_file(client_for: ClientFor) -> None:
    client = client_for()
    for name, content, stream in (
        ("gifts.csv", CSV.encode(), "gifts"),
        ("book.xlsx", workbook(), "Gifts"),
    ):
        uploaded = upload(client, name, content)["file"]
        connection = connect(client, "file", {"file": uploaded}, name=name)
        dataset = make_dataset(client, connection, stream, name=f"t_{stream.lower()}_{name[:4]}")[
            "id"
        ]
        run_jobs(client)
        before = made_of(client, dataset)
        kept = settings_of(client).data_dir / "raw" / dataset / loads(client, dataset)[0]
        assert [p.name for p in kept.iterdir()] == [name]
        assert next(kept.iterdir()).read_bytes() == content
        shown = detail(client, dataset)
        assert shown["raw"]["loads"][0]["rowCount"] == shown["snapshot"]["rowCount"] > 0
        shutil.rmtree(settings_of(client).data_dir / "uploads")
        assert refresh(client, dataset)["lastJob"]["status"] == "failed"
        rebuild(client, dataset)
        assert made_of(client, dataset) == before


def test_a_csv_files_text_is_read_as_it_is_written(client_for: ClientFor) -> None:
    client = client_for()
    numbers = "price,day\n12.50,03/04/2026\n7.00,05/06/2026\n"
    connection = connect(
        client, "file", {"file": upload(client, "n.csv", numbers.encode())["file"]}
    )
    dataset = make_dataset(client, connection, "n", name="n")["id"]
    run_jobs(client)
    assert [row["price"] for row in rows_of(client, dataset)] == [12.5, 7.0]
    set_types(client, dataset, price="text", day={"type": "date", "format": "%d/%m/%Y"})
    run_jobs(client)
    assert rows_of(client, dataset) == [
        {"price": "12.50", "day": "2026-04-03"}, {"price": "7.00", "day": "2026-06-05"},
    ]  # fmt: skip
    # A new load does the same as making it again.
    before = made_of(client, dataset)
    refresh(client, dataset)
    assert made_of(client, dataset) == before


def test_a_scripts_tables_are_made_again_without_running_it(
    client_for: ClientFor, service: dict[str, Any]  # noqa: F811
) -> None:  # fmt: skip
    client = client_for(**service)
    code = """
        import opsis
        n = opsis.state.get("n", 0) + 1
        opsis.save("t", [{"id": 1, "n": n, "x": "soon" if n == 2 else n}, {"id": n + 1, "n": n}])
        opsis.state["n"] = n
        """
    script = make(client, code)
    merged = fill(client, script, "t", name="merged", refreshMode="merge", primaryKey=["id"])
    added = fill(client, script, "t", name="added", refreshMode="append")
    replaced = fill(client, script, "t", name="replaced")
    for _ in range(4):
        run(client, script)
    assert [len(loads(client, d)) for d in (merged, added, replaced)] == [4, 4, 3]
    before = {d: made_of(client, d) for d in (merged, added, replaced)}
    assert [detail(client, d)["snapshot"]["rowCount"] for d in before] == [5, 8, 2]
    for dataset in before:
        rebuild(client, dataset)
        assert made_of(client, dataset)[:2] == before[dataset][:2]
    assert ok(client.get(f"/api/scripts/{script}"))["state"] == {"n": 4}

    # SQL reads what the runs brought, whatever kinds of values they had.
    found = lab(client, "SELECT id, n, x FROM raw.added ORDER BY n, id")
    assert found["error"] is None and [row[1:] for row in found["rows"]] == [
        [1, "1"], [1, None], [2, "soon"], [2, None], [3, "3"], [3, None], [4, "4"], [4, None],
    ]  # fmt: skip

    # A type chosen for a column does not run the script from the beginning any more.
    assert set_types(client, added, x="decimal")["job"]["fromRaw"] is True
    run_jobs(client)
    assert sorted(num(r["x"]) for r in rows_of(client, added) if r["x"] is not None) == [1, 3, 4]
    run(client, script)  # and the next run goes on from where it was
    assert ok(client.get(f"/api/scripts/{script}"))["state"] == {"n": 5}
    assert detail(client, added)["snapshot"]["rowCount"] == 10
    before_last = made_of(client, added)
    rebuild(client, added)
    assert made_of(client, added)[:2] == before_last[:2]


# ---- growing tables ------------------------------------------------------------------------------


def test_a_growing_table_is_made_of_every_load_since_the_last_full_one(
    client_for: ClientFor, pg_source: dict[str, Any], db: Session  # noqa: F811
) -> None:  # fmt: skip
    client = client_for()
    conn = pg_source["conn"]
    connection = connect(client, "postgres", pg_source["config"])
    growing = {"cursorField": "updated_at"}
    merged = make_dataset(
        client, connection, "src.orders", name="merged", refreshMode="merge",
        primaryKey=["id"], **growing,
    )["id"]  # fmt: skip
    added = make_dataset(
        client, connection, "src.orders", name="added", refreshMode="append", **growing
    )["id"]
    run_jobs(client)
    for day in (8, 9, 10):
        conn.execute(
            "UPDATE src.orders SET amount = amount + 1, updated_at = %s WHERE id = 1",
            (f"2026-01-{day:02d} 10:00+00",),
        )
        conn.execute(
            "INSERT INTO src.orders (id, customer, updated_at) VALUES (%s, 'New', %s)",
            (day, f"2026-01-{day:02d} 11:00+00"),
        )
        for dataset in (merged, added):
            assert refresh(client, dataset)["lastJob"]["status"] == "succeeded"
    refresh(client, added)  # brings nothing, so there is nothing to keep
    assert [len(loads(client, d)) for d in (merged, added)] == [4, 4]
    before = {d: made_of(client, d) for d in (merged, added)}
    assert [len(before[d][1]) for d in (merged, added)] == [6, 9]
    conn.execute("ALTER TABLE src.orders RENAME TO gone")
    for dataset, want in before.items():
        rebuild(client, dataset)
        assert made_of(client, dataset)[:2] == want[:2]
    conn.execute("ALTER TABLE src.gone RENAME TO orders")

    # The next load goes on where the last one stopped, and a full one starts again.
    conn.execute(
        "INSERT INTO src.orders (id, customer, updated_at) VALUES (11, 'L', '2026-01-11 10:00+00')"
    )
    found = refresh(client, merged)
    assert found["snapshot"]["mode"] == "merge" and found["snapshot"]["rowCount"] == 7
    raw_loads = found["raw"]
    assert raw_loads["canRebuild"] and len(raw_loads["loads"]) == 5
    assert [load["starts"] for load in raw_loads["loads"]] == [False] * 4 + [True]
    assert raw_loads["loads"][0]["rowCount"] == 1
    refresh(client, merged, full=True)
    assert len(loads(client, merged)) == 1
    assert db.scalar(select(RawLoad.row_count).where(RawLoad.dataset_id == uuid.UUID(merged))) == 7


def test_how_much_is_kept(client_for: ClientFor, db: Session) -> None:
    client = client_for()
    connection = connect(client, "file", {"file": upload(client, "a.csv", b"x\n1\n")["file"]})
    bad = client.post(
        "/api/datasets",
        json={"name": "a", "connectionId": connection, "stream": "a", "rawKeep": 101},
    )
    assert bad.status_code == 422
    dataset = make_dataset(client, connection, "a", name="a")["id"]
    for _ in range(4):
        refresh(client, dataset)
    assert len(loads(client, dataset)) == 3 and detail(client, dataset)["raw"]["keep"] == 3
    keep = lambda n: ok(client.patch(f"/api/datasets/{dataset}", json={"rawKeep": n}))  # noqa: E731
    keep(1)
    assert len(loads(client, dataset)) == 1
    keep(-1)
    for _ in range(4):
        refresh(client, dataset)
    assert len(loads(client, dataset)) == 5
    found = keep(0)
    assert loads(client, dataset) == [] and found["raw"] == {
        "keep": 0, "suggested": 3, "canRebuild": False, "sqlName": None, "sizeBytes": 0, "count": 0, "loads": [],
    }  # fmt: skip
    refused = client.post(f"/api/datasets/{dataset}/rebuild")
    assert refused.status_code == 409 and "No raw data is kept" in refused.text

    # All at once, for every dataset that keeps none.
    transform = client.post("/api/transforms", json={"definition": steps("tt", "SELECT x FROM a")})
    reader = ok(transform, 201)["id"]
    run_jobs(client)
    assert ok(client.post("/api/datasets/raw-data")) == {"changed": 1}
    assert ok(client.post("/api/datasets/raw-data")) == {"changed": 0}
    refresh(client, dataset)
    assert len(loads(client, dataset)) == 1
    actions = [row.action for row in db.scalars(select(AuditLog).order_by(AuditLog.id)).all()]
    assert "datasets.raw_data_switched_on" in actions and "dataset.changed" in actions

    # A dataset that goes takes its raw data along.
    folder = settings_of(client).data_dir / "raw" / dataset
    ok(client.delete(f"/api/transforms/{reader}"), 204)
    assert folder.is_dir() and client.delete(f"/api/datasets/{dataset}").status_code == 204
    assert not folder.exists() and db.scalars(select(RawLoad)).all() == []


def test_a_failed_load_leaves_nothing_behind(
    client_for: ClientFor, pg_source: dict[str, Any]  # noqa: F811
) -> None:  # fmt: skip
    client = client_for()
    connection = connect(client, "postgres", pg_source["config"])
    dataset = make_dataset(client, connection, "src.orders", name="orders")["id"]
    run_jobs(client)
    pg_source["conn"].execute("ALTER TABLE src.orders RENAME TO gone")
    assert refresh(client, dataset)["lastJob"]["status"] == "failed"
    assert len(loads(client, dataset)) == 1 and len(snapshot_dirs(client, dataset)) == 1


# ---- raw data in SQL ---------------------------------------------------------------------------


def lab(client: TestClient, sql: str) -> dict[str, Any]:
    found: dict[str, Any] = ok(client.post("/api/sql-lab/run", json={"sql": sql}))
    return found


def test_sql_reads_raw_data_by_name(
    client_for: ClientFor, pg_source: dict[str, Any]
) -> None:  # fmt: skip
    client = client_for()
    conn = pg_source["conn"]
    connection = connect(client, "postgres", pg_source["config"])
    dataset = make_dataset(
        client, connection, "src.orders", name="orders", refreshMode="merge",
        primaryKey=["id"], cursorField="updated_at",
    )["id"]  # fmt: skip
    plain = make_dataset(client, connection, "src.orders", name="plain", rawKeep=0)["id"]
    run_jobs(client)
    conn.execute("UPDATE src.orders SET amount = 99, updated_at = '2026-02-01' WHERE id = 1")
    refresh(client, dataset)
    # The table has the newest state of each row, its raw data every state that came.
    found = lab(client, "SELECT amount FROM raw.orders WHERE orders.id = 1 ORDER BY updated_at")
    assert found["error"] is None and [num(r[0]) for r in found["rows"]] == [10.5, 99]
    both = "SELECT count(*) FROM RAW.Orders AS r JOIN orders ON orders.id = r.id"
    assert lab(client, both)["rows"] == [[4]]

    tables = {t["name"]: t["raw"] for t in ok(client.get("/api/sql-lab/schema"))}
    assert tables == {"orders": True, "plain": False}
    for sql, says in (
        ("SELECT * FROM raw.plain", "no raw data of plain"),
        ("SELECT * FROM raw.nope", "no dataset called 'nope'"),
        ("SELECT * FROM main.orders", "no schema or database"),
        ("SELECT * FROM x.raw.orders", "no schema or database"),
        ('SELECT * FROM "raw.orders"', "Files and URLs"),
    ):
        refused = lab(client, sql)["error"]
        assert refused and says in refused["message"], (sql, refused)
    wrong = lab(client, "SELECT nope FROM raw.orders")["error"]
    assert wrong and "nope" in wrong["message"] and wrong["line"] == 1

    # A transform reads it, and is built again when it changes.
    sql = "SELECT id, max(amount) AS most FROM raw.orders GROUP BY id"
    made = ok(client.post("/api/transforms", json={"definition": steps("most", sql)}), 201)
    run_jobs(client)
    assert made["inputs"] == ["orders"]
    assert {r["id"]: num(r["most"]) for r in rows_of(client, made["id"])} == {1: 99, 2: 20, 3: None}
    conn.execute("UPDATE src.orders SET amount = 50, updated_at = '2026-02-02' WHERE id = 1")
    conn.execute("UPDATE src.orders SET amount = 70, updated_at = '2026-02-02' WHERE id = 2")
    refresh(client, dataset)
    assert {r["id"]: num(r["most"]) for r in rows_of(client, made["id"])} == {1: 99, 2: 70, 3: None}
    builds = [j for j in ok(client.get("/api/jobs")) if j["type"] == "transform.build"]
    assert len(builds) == 2  # one per change, not one after the other for ever

    # Whoever stops keeping it hears who reads it, and the next build says what is missing.
    plan = ok(client.post(f"/api/datasets/{dataset}/plan", json={"rawKeep": 0}))
    assert plan["rawDeleted"] > 0 and plan["load"] == "none"
    assert [use["name"] for use in plan["rawUsedBy"]["uses"]] == ["most"]
    ok(client.patch(f"/api/datasets/{dataset}", json={"rawKeep": 0}))
    refresh(client, dataset)
    found = ok(client.get(f"/api/transforms/{made['id']}"))
    assert found["lastJob"]["status"] == "failed"
    assert "no raw data of orders" in found["lastJob"]["error"]
    assert detail(client, plain)["raw"]["keep"] == 0


def test_rules_hold_for_raw_data(world: World) -> None:
    """Whoever sees only some of the rows cannot read the raw data. Of a transform that read it
    they see what the table's rule lets them see, by columns that hold the same in both."""
    world.rule("gifts", REGION_RULE)
    refused = world.vic.post("/api/sql-lab/run", json={"sql": "SELECT * FROM raw.gifts"})
    assert refused.status_code == 403 and "cannot read its raw data" in refused.text
    assert SECRET not in refused.text
    found = lab(world.admin, "SELECT count(*) FROM raw.gifts")
    assert found["rows"] == [[12]] and found["rlsBypassed"] is True
    assert lab(world.vic, "SELECT count(*) FROM raw.donors")["rows"] == [[6]]  # no rule on donors

    world.make("kept", "SELECT gift_id, region, note FROM raw.gifts")
    world.make("dropped", "SELECT gift_id, note FROM raw.gifts")
    world.make("both", "SELECT g.gift_id, g.region FROM raw.gifts g JOIN gifts USING (gift_id)")
    assert sorted(world.column(world.vic, "kept", "gift_id")) == [3, 6, 9, 12]
    assert SECRET not in str(world.rows(world.vic, "kept"))
    assert world.count(world.admin, "kept") == world.count(world.admin, "dropped") == 12
    assert world.count(world.vic, "dropped") == world.count(world.vic, "both") == 0

    # A column that came as another type than the table has it in says nothing for the rule.
    world.rule("gifts", [{"filter": "gift_id = 3"}])
    assert world.column(world.vic, "kept", "gift_id") == [3]
    set_types(world.admin, world.ids["gifts"], gift_id="text")
    run_jobs(world.admin)
    world.rule("gifts", [{"filter": "gift_id = '3'"}])
    assert world.column(world.vic, "gifts", "gift_id") == ["3"]
    assert world.count(world.vic, "kept") == 0 and world.count(world.admin, "kept") == 12

    # A dataset that somebody may not use does not give them its raw data either.
    world.rule("gifts", [])
    world.restrict("gifts")
    found = lab(world.vic, "SELECT * FROM raw.gifts")["error"]
    assert found and "no dataset called 'gifts'" in found["message"]


# ---- a backup ------------------------------------------------------------------------------------


def test_a_backup_holds_the_raw_data_of_the_current_table(
    client_for: ClientFor, db: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = client_for(backup_dir=tmp_path / "backups")
    connection = connect(client, "file", {"file": upload(client, "a.csv", b"x\n1\n")["file"]})
    dataset = make_dataset(client, connection, "a", name="a")["id"]
    for _ in range(3):
        refresh(client, dataset)
    settings = settings_of(client)
    newest = detail(client, dataset)["raw"]["loads"][0]["id"]
    # Somebody deletes another dataset while the backup is written: it is in there, whole.
    other = make_dataset(client, connection, "a", name="b")["id"]
    run_jobs(client)
    lost = detail(client, other)["raw"]["loads"][0]["id"]
    dump = backups._run

    def deleting(*args: Any) -> None:
        dump(*args)
        ok(client.delete(f"/api/datasets/{other}"), 204)

    monkeypatch.setattr(backups, "_run", deleting)
    made = backups.create(db, settings)
    monkeypatch.undo()
    with tarfile.open(settings.backup_dir / made["file"]) as tar:
        names = {n for n in tar.getnames() if n.startswith(("raw/", "datasets/"))}
    assert {n for n in names if n.endswith(".csv")} == {
        f"raw/{dataset}/{newest}/a.csv", f"raw/{other}/{lost}/a.csv",
    }  # fmt: skip
    assert len([n for n in names if n.startswith(f"datasets/{other}/") and "part" in n]) == 1

    target = "opsis_restore_raw"
    server = settings.sqlalchemy_url.set(database="postgres")
    admin = create_engine(server, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {target} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {target}"))
    elsewhere = settings.model_copy(update={"data_dir": tmp_path / "restored"})
    (elsewhere.data_dir / "raw" / "stale").mkdir(parents=True)
    done = backups.restore(elsewhere, settings.backup_dir / made["file"], database=target)
    assert (Path(done["previousDataMovedTo"]) / "raw" / "stale").is_dir()
    engine = create_engine(settings.sqlalchemy_url.set(database=target))
    with sessionmaker(engine)() as restored:
        from opsis.services import raw_data

        found = restored.get(Dataset, uuid.UUID(dataset))
        assert found is not None
        raw_data.forget_missing(restored, elsewhere)  # as the worker does when it starts
        about = raw_data.describe(restored, elsewhere, found)
        assert about["canRebuild"] is True and [n["id"] for n in about["loads"]] == [newest]
    engine.dispose()
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE {target} WITH (FORCE)"))
    admin.dispose()


# ---- changing a dataset --------------------------------------------------------------------------


def test_from_replacing_to_merging_without_making_it_again(
    client_for: ClientFor, pg_source: dict[str, Any], db: Session  # noqa: F811
) -> None:  # fmt: skip
    client = client_for()
    conn = pg_source["conn"]
    connection = connect(client, "postgres", pg_source["config"])
    dataset = make_dataset(client, connection, "src.orders", name="orders", label="Orders")["id"]
    run_jobs(client)
    before = made_of(client, dataset)
    path = f"/api/datasets/{dataset}"

    incomplete = client.patch(path, json={"refreshMode": "merge"})
    assert incomplete.status_code == 422
    assert {p["path"] for p in incomplete.json()["error"]["details"]} <= {
        "/primaryKey", "/cursorField",
    }  # fmt: skip
    wanted = {"refreshMode": "merge", "primaryKey": ["id"], "cursorField": "updated_at"}
    plan = ok(client.post(f"{path}/plan", json=wanted))
    assert plan["load"] == "full" and plan["columnsGone"] == plan["columnsNew"] == []
    # It keeps what is usual for a table that grows from now on.
    assert plan["changes"] == ["cursorField", "primaryKey", "rawKeep", "refreshMode"]
    assert plan["rawKeep"] == 1 and plan["rawDeleted"] == 0
    assert detail(client, dataset)["refreshMode"] == "full"  # a plan changes nothing

    found = ok(client.patch(path, json=wanted))
    assert found["id"] == dataset and found["job"]["full"] is True
    busy = client.patch(path, json={"refreshMode": "full"})
    assert busy.status_code == 409 and "refreshing now" in busy.text
    ok(client.patch(path, json={"label": "All orders"}))  # its label can change all the same
    run_jobs(client)
    assert made_of(client, dataset) == before
    conn.execute("UPDATE src.orders SET customer = 'Bea', updated_at = now() WHERE id = 2")
    found = refresh(client, dataset)
    assert found["snapshot"]["mode"] == "merge" and found["label"] == "All orders"
    assert {r["id"]: r["customer"] for r in rows_of(client, dataset)}[2] == "Bea"
    assert [(load["rowCount"], load["used"]) for load in found["raw"]["loads"]] == [
        (1, True), (3, True),
    ]  # fmt: skip
    assert found["raw"]["sqlName"] == "raw.orders"

    # Back to replacing needs no load of its own.
    assert ok(client.post(f"{path}/plan", json={"refreshMode": "full"}))["load"] == "none"
    assert ok(client.patch(path, json={"refreshMode": "full"}))["job"] is None
    conn.execute("DELETE FROM src.orders WHERE id = 1")
    found = refresh(client, dataset)
    assert found["snapshot"]["mode"] == "full" and found["snapshot"]["rowCount"] == 2

    log = db.scalars(select(AuditLog).where(AuditLog.action == "dataset.changed")).all()
    assert log[0].detail["before"] == {
        "cursorField": None, "primaryKey": [], "refreshMode": "full", "rawKeep": 3,
    }  # fmt: skip
    assert log[0].detail["after"] == {**wanted, "rawKeep": 1}


def test_a_change_says_what_goes_and_what_uses_it(
    client_for: ClientFor, pg_source: dict[str, Any]  # noqa: F811
) -> None:  # fmt: skip
    client = client_for()
    connection = connect(client, "postgres", pg_source["config"])
    dataset = make_dataset(
        client, connection, "src.orders", name="orders", columns=["id", "customer", "amount"]
    )["id"]
    run_jobs(client)
    sql = "SELECT customer, amount FROM orders"
    transform = client.post("/api/transforms", json={"definition": steps("per_customer", sql)})
    reader = ok(transform, 201)["id"]
    run_jobs(client)
    path = f"/api/datasets/{dataset}"
    plan = ok(client.post(f"{path}/plan", json={"columns": ["id", "customer", "paid"]}))
    assert plan["load"] == "full" and plan["columnsNew"] == ["paid"]
    assert [c["column"] for c in plan["columnsGone"]] == ["amount"]
    used = plan["columnsGone"][0]["uses"]
    # Nobody made a measure of it: those that every table has are not named.
    assert used == [{"kind": "transform", "name": "per_customer", "id": reader}]
    assert plan["columnsGone"][0]["hidden"] == 0

    wrong = client.patch(path, json={"columns": ["id", "nope"], "stream": "src.nowhere"})
    assert wrong.status_code == 422
    set_types(client, dataset, amount="text")
    run_jobs(client)
    ok(client.patch(path, json={"columns": ["id", "customer", "paid"]}))
    run_jobs(client)
    found = detail(client, dataset)
    assert [c["name"] for c in found["snapshot"]["columns"]] == ["id", "customer", "paid"]
    assert found["columnOverrides"] == {}  # the choice went with the column
    ok(client.patch(path, json={"columns": None}))
    run_jobs(client)
    assert len(detail(client, dataset)["snapshot"]["columns"]) == 9


def test_raw_data_of_other_settings_is_not_used(
    client_for: ClientFor, pg_source: dict[str, Any]  # noqa: F811
) -> None:  # fmt: skip
    """Another table was chosen, and then its first load failed: the old raw data is of no use
    for it, and the next load starts afresh."""
    client = client_for()
    conn = pg_source["conn"]
    conn.execute("CREATE TABLE src.more AS SELECT * FROM src.orders WHERE id < 3")
    connection = connect(client, "postgres", pg_source["config"])
    dataset = make_dataset(
        client, connection, "src.orders", name="orders", refreshMode="append",
        cursorField="updated_at",
    )["id"]  # fmt: skip
    run_jobs(client)
    ok(client.patch(f"/api/datasets/{dataset}", json={"stream": "src.more"}))
    conn.execute("ALTER TABLE src.more RENAME TO hidden")
    run_jobs(client)
    found = detail(client, dataset)
    assert found["lastJob"]["status"] == "failed" and found["snapshot"]["rowCount"] == 3
    assert found["raw"]["canRebuild"] is False
    assert client.post(f"/api/datasets/{dataset}/rebuild").status_code == 409
    conn.execute("ALTER TABLE src.hidden RENAME TO more")
    found = refresh(client, dataset)  # nobody asked for a full one
    assert found["snapshot"]["mode"] == "full" and found["snapshot"]["rowCount"] == 2
    assert found["raw"]["canRebuild"] is True
    assert refresh(client, dataset)["snapshot"]["mode"] == "append"


def test_a_scripts_dataset_changes_how_it_is_loaded(
    client_for: ClientFor, service: dict[str, Any]  # noqa: F811
) -> None:  # fmt: skip
    client = client_for(**service)
    code = "import opsis\nopsis.save('t', [{'id': 1, 'n': opsis.state.setdefault('n', 1)}])"
    script = make(client, code)
    dataset = fill(client, script, "t", refreshMode="append")
    run(client, script)
    run(client, script)
    path = f"/api/datasets/{dataset}"
    assert detail(client, dataset)["snapshot"]["rowCount"] == 2
    refused = client.patch(path, json={"stream": "other"})
    assert refused.status_code == 422 and "change the script instead" in refused.text
    assert client.patch(path, json={"refreshMode": "merge"}).status_code == 422
    wanted = {"refreshMode": "merge", "primaryKey": ["id"]}
    assert ok(client.post(f"{path}/plan", json=wanted))["load"] == "script"
    assert ok(client.patch(path, json=wanted))["job"]["type"] == "script.run"
    run_jobs(client)
    assert detail(client, dataset)["snapshot"]["rowCount"] == 1


def test_who_may_change_a_dataset(client_for: ClientFor, db: Session) -> None:
    admin = admin_client(client_for)
    connection = connect(admin, "file", {"file": upload(admin, "a.csv", b"x,y\n1,2\n")["file"]})
    dataset = make_dataset(admin, connection, "a", name="a")["id"]
    run_jobs(admin)
    sql = "SELECT y FROM a"
    hidden = ok(admin.post("/api/transforms", json={"definition": steps("hidden", sql)}), 201)["id"]
    run_jobs(admin)
    viewer, _ = person(client_for, admin, "v@example.test", "viewer", **SIGN_IN)
    editor, _ = person(client_for, admin, "e@example.test", "editor", **SIGN_IN)
    path = f"/api/datasets/{dataset}"
    for call in (
        viewer.patch(path, json={"label": "B"}),
        viewer.post(f"{path}/plan", json={"label": "B"}),
        viewer.post(f"{path}/rebuild"),
        viewer.post("/api/datasets/raw-data"),
    ):
        assert call.status_code == 403
    ok(admin.put(f"/api/datasets/{hidden}/access", json={"restricted": True, "grants": []}))
    gone = ok(editor.post(f"{path}/plan", json={"columns": ["x"]}))["columnsGone"]
    assert gone == [{"column": "y", "uses": [], "hidden": 1}]
    assert ok(editor.patch(path, json={"label": "B"}))["label"] == "B"
    ok(admin.put(f"{path}/access", json={"restricted": True, "grants": []}))
    for call in (
        editor.patch(path, json={"label": "C"}),
        editor.post(f"{path}/plan", json={"label": "C"}),
        editor.post(f"{path}/rebuild"),
    ):
        assert call.status_code in (403, 404)
    ok(admin.patch(path, json={"rawKeep": 0}))
    assert ok(editor.post("/api/datasets/raw-data")) == {"changed": 0}
    assert ok(admin.post("/api/datasets/raw-data")) == {"changed": 1}
