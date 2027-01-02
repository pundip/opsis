"""Growing tables (v3 L3, ADR-050): merges that write only the files they touch, rows that the
source deleted, columns that come, go or change their type, and tables made of several files."""

from __future__ import annotations

import io
import json
import random
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import requests
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from opsis.connectors import salesforce
from opsis.connectors.base import RefreshMode
from opsis.db.models import AuditLog, Dataset
from opsis.settings import Settings
from opsis.storage import files as parquet
from opsis.storage import snapshots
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
    upload,
)
from tests.test_raw_data import detail, rebuild, set_types
from tests.test_salesforce import CLIENT, FakeSalesforce, account, session_for
from tests.test_scripts import fill, make, run, service

__all__ = ["pg_source", "service"]  # fixtures

ClientFor = Callable[..., TestClient]
Row = dict[str, Any]
APPEND, FULL, MERGE = RefreshMode.APPEND, RefreshMode.FULL, RefreshMode.MERGE


class Table:
    """One dataset's snapshots, each built from the one before."""

    def __init__(self, tmp_path: Path) -> None:
        self.settings = Settings(_env_file=None, data_dir=tmp_path)
        self.id = uuid.uuid4()
        self.last: snapshots.BuiltSnapshot | None = None

    def load(
        self, rows: list[Row] | pa.Table, mode: RefreshMode = MERGE, size: int = 1000, **more: Any
    ) -> snapshots.BuiltSnapshot:
        table = rows if isinstance(rows, pa.Table) else pa.Table.from_pylist(rows)
        self.last = snapshots.build_snapshot(
            self.settings,
            self.id,
            iter(table.to_batches(max_chunksize=size) or [empty(table.schema)]),
            mode=mode,
            previous=self.last.path if self.last else None,
            **({"primary_key": ("id",), "one_per_key": True} | more if mode != APPEND else more),
        )
        return self.last

    @property
    def files(self) -> list[Path]:
        assert self.last is not None
        return snapshots.parts(self.last.path)

    def rows(self) -> list[Row]:
        found: list[Row] = pa.concat_tables([pq.read_table(f) for f in self.files]).to_pylist()
        return found


def empty(schema: pa.Schema) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist([], schema=schema)


def inodes(files: list[Path]) -> set[int]:
    return {file.stat().st_ino for file in files}


def there(rows: list[Row], *key: str) -> Callable[[], snapshots.SourceKeys]:
    names = key or ("id",)
    found = pa.Table.from_pylist([{k: row[k] for k in names} for row in rows])
    if not rows:
        found = pa.table({k: pa.array([], pa.int64()) for k in names})
    return lambda: snapshots.SourceKeys(iter(found.to_batches() or [empty(found.schema)]), True)


def by_key(rows: list[Row], *key: str) -> dict[Any, Row]:
    found = {tuple(row[k] for k in key or ("id",)): row for row in rows}
    assert len(found) == len(rows)  # one row per key
    return found


# ---- the storage ---------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(6))
def test_step_by_step_is_the_same_as_all_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    """Random inserts, changes and deletes, with keys of two columns, some of them empty, rows
    that come twice and rows that come unchanged. Small files, so that all of it happens often:
    after each step the table is what the model says."""
    monkeypatch.setattr(parquet, "ROWS_PER_FILE", 40)
    monkeypatch.setattr(snapshots, "MOST_SMALL", 5)
    monkeypatch.setattr(snapshots, "COMPARED", [0, 10_000][seed % 2])
    rng = random.Random(seed)
    table = Table(tmp_path)
    key = ("id", "part")
    schema = pa.schema(
        [("id", pa.int64()), ("part", pa.string()), ("n", pa.int64()), ("x", pa.float64())]
    )
    source: dict[Any, Row] = {}

    def fresh(key: tuple[Any, ...]) -> Row:
        x = rng.choice([None, 1.5, float("inf"), rng.random()])
        return {"id": key[0], "part": key[1], "n": rng.randrange(5), "x": x}

    for step in range(45):
        changed: list[Row] = []
        for _ in range(rng.choice([0, 1, 3, 60])):
            picked = (rng.choice([None, *range(150)]), rng.choice([None, "a", "b"]))
            changed.append(fresh(picked))
            if rng.random() < 0.2:
                changed.append(fresh(picked))  # the same row twice: the later one counts
            source[picked] = changed[-1]
        again = rng.sample(list(source.values()), min(2, len(source)))  # sent, but not changed
        deleted = [k for k in source if rng.random() < rng.choice([0, 0, 0.05])]
        for gone in deleted:
            del source[gone]
        incoming = pa.Table.from_pylist(
            [*changed, *(row for row in again if row in changed or tuple(
                row[k] for k in key) in source)], schema=schema,
        )  # fmt: skip
        rng.random()
        built = table.load(
            incoming, size=rng.choice([1, 7, 1000]), primary_key=key,
            source_keys=there(list(source.values()), *key) if step else None,
        )  # fmt: skip
        if step == 0:  # the first load brings every row: nothing to compare yet
            source = by_key(table.rows(), *key)
        assert by_key(table.rows(), *key) == source, step
        assert built.row_count == len(source)
        assert len(table.files) <= 5 + len(source) // 20 + 2


def test_a_merge_writes_only_the_files_it_touches(tmp_path: Path) -> None:
    table = Table(tmp_path)
    rows = 6_000_000
    ids = pa.array(range(rows), pa.int64())
    big = pa.table({"id": ids, "name": pa.array([f"n{i % 1000}" for i in range(1000)] * 6000)})
    table.load(big, FULL, size=100_000)
    before = inodes(table.files)
    assert len(before) == 6

    # Two rows of the last file change, and one is new.
    table.load(
        [{"id": rows - 1, "name": "x"}, {"id": rows - 9, "name": "y"}, {"id": rows, "name": "z"}]
    )
    assert len(before & inodes(table.files)) == 5
    assert table.last is not None and table.last.row_count == rows + 1
    assert sum(1 for file in table.files if parquet.row_count(file) < 10) == 1

    # The same rows once more: nothing is written at all.
    before = inodes(table.files)
    table.load([{"id": rows - 1, "name": "x"}, {"id": 5, "name": "n5"}])
    assert inodes(table.files) == before

    # One row that the source deleted is found by its key, and only its file is written again.
    keys = pa.table({"id": pa.array([i for i in range(rows + 1) if i != 1_500_000], pa.int64())})
    said = snapshots.SourceKeys(iter(keys.to_batches(max_chunksize=500_000)), there=True)
    built = table.load([{"id": 5, "name": "n5"}], source_keys=lambda: said)
    assert (built.gone_rows, built.row_count) == (1, rows)
    assert len(before & inodes(table.files)) == len(before) - 1


def test_many_small_files_become_one(tmp_path: Path) -> None:
    table = Table(tmp_path)
    table.load([{"id": 0, "n": 0}], FULL)
    for n in range(1, 60):
        table.load([{"id": n, "n": n}], APPEND)
        assert len(table.files) <= snapshots.MOST_SMALL
        assert table.rows() == [{"id": i, "n": i} for i in range(n + 1)]  # in their order


def test_columns_that_come_go_and_widen(tmp_path: Path) -> None:
    table = Table(tmp_path)
    table.load([{"id": 1, "n": 1, "old": "x"}, {"id": 2, "n": 2, "old": "y"}], FULL)
    built = table.load([{"id": 2, "n": 2.5, "New": True}, {"id": 3, "n": 3.0, "New": None}])
    assert built.missing == ("old",)
    assert by_key(table.rows()) == by_key([
        {"id": 1, "n": 1.0, "old": "x", "New": None},
        {"id": 2, "n": 2.5, "old": None, "New": True},
        {"id": 3, "n": 3.0, "old": None, "New": None},
    ])  # fmt: skip
    # The same column in another spelling is the same one. Numbers and text together are text.
    built = table.load([{"id": 4, "N": "n/a", "OLD": "z", "new": False}], APPEND)
    assert [c["name"] for c in built.columns] == ["id", "n", "old", "New"]
    assert built.missing == ()
    assert [row["n"] for row in sorted(table.rows(), key=lambda r: r["id"])] == [
        "1.0", "2.5", "3.0", "n/a",
    ]  # fmt: skip
    # A text column without any value so far takes the type of the first ones that come.
    blank = pa.table({"id": [9], "later": pa.array([None], pa.string())})
    other = Table(tmp_path)
    other.load(blank, FULL)
    other.load([{"id": 10, "later": Decimal("1.50")}], APPEND)
    assert [row["later"] for row in other.rows()] == [None, Decimal("1.50")]


def test_keys_as_the_table_has_them(tmp_path: Path) -> None:
    """The key's type may have grown since, and its name may be spelled in another way."""
    table = Table(tmp_path)
    table.load([{"id": 1, "n": 1}, {"id": 2, "n": 2}, {"id": 3, "n": 3}], FULL)
    table.load([{"id": "x4", "n": 4}])
    built = table.load([{"id": "x4", "n": 5}], source_keys=there([{"id": 2}, {"id": "x4"}][:1]))
    assert by_key(table.rows()) == {("2",): {"id": "2", "n": 2}}
    assert built.gone_rows == 3
    with pytest.raises(snapshots.SnapshotError, match="did not say which rows"):
        table.load([{"id": "2", "n": 2}], source_keys=there([{"other": 2}], "other"))
    with pytest.raises(snapshots.SnapshotError, match="no column nope"):
        table.load([{"id": "2", "n": 2}], primary_key=("nope",))
    assert by_key(table.rows()) == {("2",): {"id": "2", "n": 2}}
    # Nothing is left: the table still has its columns.
    built = table.load([{"id": "2", "n": 2}], source_keys=there([]))
    assert (built.row_count, [c["name"] for c in built.columns]) == (0, ["id", "n"])
    table.load([{"id": "7", "n": 7}])
    assert table.rows() == [{"id": "7", "n": 7}]


def test_deletions_that_the_source_lists(tmp_path: Path) -> None:
    def listed(*ids: int) -> Callable[[], snapshots.SourceKeys]:
        keys = pa.RecordBatch.from_pydict({"id": pa.array(ids, pa.int64())})
        return lambda: snapshots.SourceKeys(iter([keys]), there=False)

    table = Table(tmp_path)
    table.load([{"id": n, "n": n} for n in range(5)], FULL)
    # 2 was deleted. 3 was deleted and restored: it came with this load, so it stays.
    gone_to = tmp_path / "gone.parquet"
    built = table.load([{"id": 3, "n": 30}], source_keys=listed(2, 3, 99), gone_to=gone_to)
    assert by_key(table.rows()) == by_key(
        [{"id": i, "n": n} for i, n in ((0, 0), (1, 1), (3, 30), (4, 4))]
    )
    assert (built.gone_rows, built.gone_keys) == (1, True)
    assert pq.read_table(gone_to).to_pylist() == [{"id": 2}]
    gone_to.unlink()
    built = table.load([{"id": 3, "n": 30}], source_keys=listed(2), gone_to=gone_to)
    assert (built.gone_rows, built.gone_keys, gone_to.exists()) == (0, False, False)


def test_rows_and_deletions_in_their_order(tmp_path: Path) -> None:
    """As a table is made again from its raw data."""

    def pieces() -> Iterator[pa.RecordBatch | snapshots.Gone]:
        yield pa.RecordBatch.from_pylist([{"id": 1, "n": 1}, {"id": 2, "n": 1}, {"id": 1, "n": 2}])
        yield snapshots.Gone(pa.RecordBatch.from_pylist([{"id": 1}, {"id": 5}]))
        # 1 is back at once, and 3 comes and goes.
        yield pa.RecordBatch.from_pylist([{"id": 1, "n": 3.0}, {"id": 3, "n": 1.5}])
        yield snapshots.Gone(pa.RecordBatch.from_pylist([{"id": 3}]))

    settings = Settings(_env_file=None, data_dir=tmp_path)
    built = snapshots.build_snapshot(
        settings, uuid.uuid4(), pieces(), mode=FULL, previous=None,
        primary_key=("id",), one_per_key=True,
    )  # fmt: skip
    found = pa.concat_tables([pq.read_table(f) for f in snapshots.parts(built.path)]).to_pylist()
    assert by_key(found) == by_key([{"id": 1, "n": 3.0}, {"id": 2, "n": 1.0}])


def test_a_failed_build_leaves_nothing(tmp_path: Path) -> None:
    table = Table(tmp_path)
    table.load([{"id": 1, "n": 1}], FULL)
    before = sorted(tmp_path.rglob("*"))

    def broken() -> Iterator[pa.RecordBatch]:
        yield pa.RecordBatch.from_pylist([{"id": 2, "n": 2}])
        raise RuntimeError("the source went away")

    with pytest.raises(RuntimeError):
        snapshots.build_snapshot(
            table.settings, table.id, broken(), mode=MERGE,
            previous=table.last.path if table.last else None, primary_key=("id",),
        )  # fmt: skip
    assert sorted(tmp_path.rglob("*")) == before


# ---- merging in the app --------------------------------------------------------------------------


def table_of(client: TestClient, dataset: str) -> tuple[list[dict[str, str]], list[Any]]:
    shown = ok(client.get(f"/api/datasets/{dataset}/preview?limit=1000"))
    return shown["columns"], sorted(shown["rows"], key=repr)


@pytest.mark.parametrize("raw_keep", [0, 1])
def test_merging_gives_the_same_rows_as_loading_them_all(
    client_for: ClientFor, pg_source: dict[str, Any], raw_keep: int
) -> None:
    """Random inserts, changes and deletes in a real table, and columns that come and change."""
    client, conn = client_for(), pg_source["conn"]
    connection = connect(client, "postgres", pg_source["config"])
    conn.execute(
        """CREATE TABLE src.people (id integer, part text, name text, amount numeric(10,2),
             seen timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY (id, part))"""
    )
    rng = random.Random(raw_keep)

    def changes(most: int) -> None:
        for _ in range(rng.randrange(most)):
            conn.execute(
                """INSERT INTO src.people (id, part, name, amount) VALUES (%s, %s, %s, %s)
                   ON CONFLICT (id, part) DO UPDATE SET name = excluded.name,
                     amount = excluded.amount, seen = clock_timestamp()""",
                (rng.randrange(40), rng.choice("ab"), rng.choice(["x", "", None, "é"]),
                 rng.choice([None, 1, "2.50"])),
            )  # fmt: skip
        conn.execute("DELETE FROM src.people WHERE id = ANY(%s)", (rng.sample(range(40), 3),))

    conn.execute("INSERT INTO src.people (id, part, name) VALUES (39, 'z', 'stays')")
    changes(60)
    grown = make_dataset(
        client, connection, "src.people", name="grown", refreshMode="merge", cursorField="seen",
        removeDeleted=True, rawKeep=raw_keep,
    )["id"]  # fmt: skip
    whole = make_dataset(client, connection, "src.people", name="whole", rawKeep=0)["id"]
    run_jobs(client)
    gone = 0
    for step in range(14):
        changes(rng.choice([1, 12]))
        if step == 4:
            conn.execute("ALTER TABLE src.people ADD COLUMN city text")
            conn.execute("UPDATE src.people SET city = 'here', seen = clock_timestamp() "
                         "WHERE id < 5")  # fmt: skip
        if step == 9:
            conn.execute("ALTER TABLE src.people ALTER COLUMN amount TYPE text")
        job = refresh(client, grown)["lastJob"]
        assert job["status"] == "succeeded", job
        assert job["result"]["mode"] == "merge"
        gone += job["result"]["goneRows"]
        refresh(client, whole)
        assert table_of(client, grown) == table_of(client, whole), step
    assert gone > 5
    if raw_keep:
        made = table_of(client, grown)
        raw = detail(client, grown)["raw"]
        assert raw["canRebuild"] and sum(load["goneRows"] for load in raw["loads"]) > 5
        assert rebuild(client, grown)["snapshot"]["mode"] == "rebuilt"
        assert table_of(client, grown) == made


def test_deleted_rows_go_only_if_the_dataset_says_so(
    client_for: ClientFor, pg_source: dict[str, Any]
) -> None:
    client, conn = client_for(), pg_source["conn"]
    connection = connect(client, "postgres", pg_source["config"])
    how = {"refreshMode": "merge", "cursorField": "updated_at"}
    made = make_dataset(client, connection, "src.orders", **how)
    dataset = made["id"]
    assert made["removeDeleted"] is False
    run_jobs(client)
    conn.execute("DELETE FROM src.orders WHERE id = 1")
    kept = refresh(client, dataset)
    assert (kept["snapshot"]["rowCount"], kept["lastJob"]["result"]["goneRows"]) == (3, 0)

    # Switched on later: no need to load it all, as the next refresh compares all keys.
    path = f"/api/datasets/{dataset}"
    changed = ok(client.patch(path, json={"removeDeleted": True}))
    assert changed["removeDeleted"] is True and changed["lastJob"]["status"] == "succeeded"
    after = refresh(client, dataset)
    assert (after["snapshot"]["rowCount"], after["lastJob"]["result"]["goneRows"]) == (2, 1)
    assert after["snapshot"]["mode"] == "merge"
    # Only a merge has to ask. Other ways of loading bring every row, or only add.
    changed = ok(client.patch(path, json={"refreshMode": "full"}))
    assert changed["removeDeleted"] is False
    for mode in ("append", "full"):
        other = {"name": mode, "refreshMode": mode, "removeDeleted": True}
        if mode == "append":
            other["cursorField"] = "updated_at"
        assert make_dataset(client, connection, "src.orders", **other)["removeDeleted"] is False


def test_keys_of_deleted_rows_and_another_type_for_the_key(
    client_for: ClientFor, pg_source: dict[str, Any]
) -> None:
    """The keys are kept as the table had them. Once the key has another type they say nothing
    any more, so the table is loaded afresh instead of being made again."""
    client, conn = client_for(), pg_source["conn"]
    conn.execute("CREATE TABLE src.codes (code text PRIMARY KEY, n integer)")
    conn.execute("INSERT INTO src.codes VALUES ('007', 1), ('08', 2), ('9', 3)")
    connection = connect(client, "postgres", pg_source["config"])
    dataset = make_dataset(
        client, connection, "src.codes", refreshMode="merge", cursorField="n", removeDeleted=True
    )["id"]  # fmt: skip
    run_jobs(client)
    set_types(client, dataset, code="integer")
    run_jobs(client)
    conn.execute("DELETE FROM src.codes WHERE code = '007'")
    assert refresh(client, dataset)["lastJob"]["result"]["goneRows"] == 1
    assert sorted(row["code"] for row in rows_of(client, dataset)) == [8, 9]
    assert detail(client, dataset)["raw"]["canRebuild"] is True
    set_types(client, dataset, code=None)
    run_jobs(client)
    found = detail(client, dataset)
    assert found["lastJob"]["status"] == "succeeded", found["lastJob"]
    assert found["snapshot"]["mode"] == "full"
    assert sorted(row["code"] for row in rows_of(client, dataset)) == ["08", "9"]


class Recycling(FakeSalesforce):
    """It also says which records were deleted."""

    def __init__(self) -> None:
        super().__init__()
        self.bin: list[tuple[str, datetime]] = []
        self.asked: list[datetime] = []
        self.behind = timedelta(0)  # how far its list is behind
        self.knows = timedelta(days=15)

    def send(self, request: requests.PreparedRequest, **kwargs: Any) -> requests.Response:  # type: ignore[override]
        url = requests.utils.urlparse(str(request.url))
        if not url.path.rstrip("/").endswith("/sobjects/Account/deleted"):
            return super().send(request, **kwargs)
        query = requests.utils.unquote(url.query).split("&")
        since = datetime.fromisoformat(dict(part.split("=", 1) for part in query)["start"])
        self.asked.append(since)
        covered = datetime.now(UTC) - self.behind
        stamp = "%Y-%m-%dT%H:%M:%S.000+0000"
        body = {
            "deletedRecords": [
                {"id": id, "deletedDate": at.strftime(stamp)}
                for id, at in self.bin
                if since <= at <= covered
            ],
            "earliestDateAvailable": (datetime.now(UTC) - self.knows).strftime(stamp),
            "latestDateCovered": covered.strftime(stamp),
        }
        return self.respond(request, 200, body)

    def delete(self, index: int) -> None:
        self.bin.append((self.accounts.pop(index)["Id"], datetime.now(UTC)))


def test_salesforce_says_what_it_deleted(
    client_for: ClientFor, monkeypatch: pytest.MonkeyPatch, db: Session
) -> None:
    fake = Recycling()
    monkeypatch.setattr(salesforce, "DEFAULT_SESSION", lambda: session_for(fake))
    client = client_for()
    connection = connect(client, "salesforce", CLIENT)
    dataset = make_dataset(
        client, connection, "Account", name="accounts", refreshMode="merge",
        cursorField="SystemModstamp", primaryKey=["Id"], removeDeleted=True,
    )["id"]  # fmt: skip
    run_jobs(client)

    def names() -> list[str]:
        return sorted(row["Name"] for row in rows_of(client, dataset))

    fake.delete(0)
    fake.queries.clear()
    found = refresh(client, dataset)
    assert (names(), found["lastJob"]["result"]["goneRows"]) == (["Beta", "Gamma"], 1)
    assert len(fake.queries) == 1  # the new rows; nobody had to read every key
    assert datetime.now(UTC) - fake.asked[-1] < timedelta(minutes=11)

    # Its list is behind. The next refresh asks from there on, and misses nothing.
    fake.behind = timedelta(hours=2)
    fake.delete(0)
    refresh(client, dataset)
    assert names() == ["Beta", "Gamma"]
    fake.behind = timedelta(0)
    refresh(client, dataset)
    assert names() == ["Gamma"]
    assert datetime.now(UTC) - fake.asked[-1] > timedelta(hours=2)

    # Restored: it comes back, although the list still has it.
    restored = account(2, "Beta", datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000+0000"))
    fake.accounts.append(restored)
    refresh(client, dataset)
    assert names() == ["Beta", "Gamma"]
    made = table_of(client, dataset)
    rebuild(client, dataset)
    assert table_of(client, dataset) == made

    # Too long ago for its list: the keys are compared.
    with client.app.state.session_factory() as other:  # type: ignore[attr-defined]
        row = other.get(Dataset, uuid.UUID(dataset))
        then = (datetime.now(UTC) - timedelta(days=40)).isoformat()
        row.state = {**row.state, "deletedUntil": then}
        other.commit()
    fake.accounts, fake.bin = [a for a in fake.accounts if a["Name"] != "Gamma"], []
    fake.queries.clear()
    refresh(client, dataset)
    assert names() == ["Beta"] and len(fake.queries) == 2


# ---- a table made of several files ---------------------------------------------------------------


def files_of(client: TestClient, connection: str) -> list[str]:
    """The folders of uploads that are there, and the names in the connection."""
    config = ok(client.get(f"/api/connections/{connection}"))["config"]
    return [config["file"], *config.get("more_files", [])]


def change(client: TestClient, connection: str, status: int = 200, **body: Any) -> Any:
    answer = client.post(f"/api/connections/{connection}/files", json=body)
    run_jobs(client)
    return ok(answer, status)


def csv(client: TestClient, name: str, text: str) -> str:
    return str(upload(client, name, text.encode())["file"])


def uploads(client: TestClient) -> set[str]:
    return {path.name for path in (settings_of(client).data_dir / "uploads").glob("*/*")}


JANUARY = "id,Donor,amount,rate,note\n1,Ana,10,1.50,\n2,Ben,20,3.00,\n"
# Another order, other letter case, another column, a fraction, text among the rates.
FEBRUARY = "ID, donor ,rate,amount,fund\n3,Cy,N/A,7.5,Arts\n"


def test_files_with_different_columns_are_one_table(client_for: ClientFor) -> None:
    client = client_for()
    connection = connect(client, "file", {"file": csv(client, "jan.csv", JANUARY)})
    dataset = make_dataset(client, connection, "jan", name="gifts")["id"]
    run_jobs(client)
    first = detail(client, dataset)
    assert [f["name"] for f in first["files"]["items"]] == ["jan.csv"]
    assert first["files"]["items"][0]["sizeBytes"] == len(JANUARY)
    assert rows_of(client, dataset)[0]["rate"] == 1.5  # alone it looks like a number

    answer = change(client, connection, add=[csv(client, "feb.csv", FEBRUARY)])
    assert [f["name"] for f in answer["items"]] == ["jan.csv", "feb.csv"]
    assert [job["datasetId"] for job in answer["jobs"]] == [dataset]
    found = detail(client, dataset)
    assert found["lastJob"]["status"] == "succeeded", found["lastJob"]
    assert found["stream"] == "jan"
    assert rows_of(client, dataset) == [
        # 1.50 is as it is written, now that the column is text.
        {"id": 1, "Donor": "Ana", "amount": 10.0, "rate": "1.50", "note": None, "fund": None},
        {"id": 2, "Donor": "Ben", "amount": 20.0, "rate": "3.00", "note": None, "fund": None},
        {"id": 3, "Donor": "Cy", "amount": 7.5, "rate": "N/A", "note": None, "fund": "Arts"},
    ]
    log = found["columnChanges"]["log"][0]
    assert (log["new"], log["gone"]) == (["fund"], [])
    assert {(c["name"], c["from"], c["to"]) for c in log["types"]} == {
        ("amount", "integer", "float"), ("rate", "float", "string"),
    }  # fmt: skip

    # A file with the same name, in any letter case, takes the place of its own rows.
    again = JANUARY.replace("Ana", "Anna")
    change(client, connection, add=[csv(client, "Jan.csv", again)], named=True)
    rows = rows_of(client, dataset)
    assert [(r["Donor"], r["source_file"]) for r in rows] == [
        ("Anna", "Jan.csv"), ("Ben", "Jan.csv"), ("Cy", "feb.csv"),
    ]  # fmt: skip
    assert uploads(client) == {"Jan.csv", "feb.csv"}  # the one before is gone from the disk

    # The first file goes, and the table keeps its name.
    change(client, connection, remove=["JAN.csv"], named=False)
    assert [list(r) for r in rows_of(client, dataset)] == [
        ["ID", "donor", "rate", "amount", "fund"]
    ]
    streams = ok(client.get(f"/api/connections/{connection}/streams"))
    assert [s["name"] for s in streams] == ["jan"]
    made = table_of(client, dataset)
    # It was all kept, also as raw data.
    change(client, connection, add=[csv(client, "mar.csv", JANUARY)])
    both = table_of(client, dataset)
    assert both != made
    rebuild(client, dataset)
    assert table_of(client, dataset) == both

    # The connection's own form knows nothing of the other files, and does not lose them.
    form = {"file": files_of(client, connection)[0], "has_header": True}
    ok(client.patch(f"/api/connections/{connection}", json={"config": form}))
    assert len(files_of(client, connection)) == 2
    refresh(client, dataset)
    assert table_of(client, dataset) == both
    # Nor can it bring in one of them a second time.
    form["file"] = csv(client, "MAR.csv", JANUARY)
    ok(client.patch(f"/api/connections/{connection}", json={"config": form}))
    assert [name.split("/")[1] for name in files_of(client, connection)] == ["MAR.csv"]

    ok(client.delete(f"/api/datasets/{dataset}"), 204)
    ok(client.delete(f"/api/connections/{connection}"), 204)


def book(**sheets: list[list[Any]]) -> bytes:
    workbook = Workbook()
    workbook.remove(workbook.active)  # type: ignore[arg-type]
    for title, rows in sheets.items():
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def test_workbooks_are_one_table_for_each_sheet(client_for: ClientFor) -> None:
    client = client_for()

    def sent(name: str, **sheets: list[list[Any]]) -> str:
        return str(upload(client, name, book(**sheets))["file"])

    gifts = [["id", "amount"], [1, 10], [2, 20]]
    first = sent("2025.xlsx", Gifts=gifts, Funds=[["fund"], ["Arts"]])
    connection = connect(client, "file", {"file": first})
    dataset = make_dataset(client, connection, "Gifts", name="gifts")["id"]
    run_jobs(client)
    # By the sheet's name. A workbook without the sheet is not a part of the table.
    other = sent("2026.xlsx", gifts=[["AMOUNT", "id", "by"], [7.5, 3, "Cy"]], More=[["x"], [1]])
    change(client, connection, add=[other])
    assert rows_of(client, dataset) == [
        {"id": 1, "amount": 10.0, "by": None},
        {"id": 2, "amount": 20.0, "by": None},
        {"id": 3, "amount": 7.5, "by": "Cy"},
    ]
    streams = ok(client.get(f"/api/connections/{connection}/streams"))
    assert [s["name"] for s in streams] == ["Gifts", "Funds", "More"]
    before = files_of(client, connection)
    for body, message in (
        ({"add": [sent("x.xlsx", Other=gifts)]}, "x.xlsx has no sheet called Gifts"),
        ({"add": [csv(client, "x.csv", JANUARY)]}, "cannot be one table"),
        ({"remove": ["2024.xlsx"]}, "no file called 2024.xlsx"),
        ({"remove": ["2025.xlsx", "2026.xlsx"]}, "at least one file"),
        ({"add": ["../../etc/passwd"]}, "Upload it again"),
        ({"add": ["nothing/here.xlsx"]}, "Upload it again"),
    ):
        answer = change(client, connection, 422, **body)
        assert message in answer["error"]["message"], answer
    assert files_of(client, connection) == before

    # One sheet in each file, called after its month: the same table.
    months = connect(client, "file", {"file": sent("a.xlsx", January=gifts)}, name="months")
    monthly = make_dataset(client, months, "January", name="monthly")["id"]
    run_jobs(client)
    change(client, months, add=[sent("b.xlsx", February=[["id", "amount"], [3, 30]])])
    assert [row["id"] for row in rows_of(client, monthly)] == [1, 2, 3]
    # A third with several sheets: the other files' rows stay where they are, and so does the
    # table's name when its first file goes.
    change(client, months, add=[sent("c.xlsx", JANUARY=[["id"], [4]], February=[["id"], [5]])])
    assert [row["id"] for row in rows_of(client, monthly)] == [1, 2, 3, 4]
    change(client, months, remove=["a.xlsx"])
    change(client, months, remove=["b.xlsx"])
    assert [row["id"] for row in rows_of(client, monthly)] == [4]
    streams = ok(client.get(f"/api/connections/{months}/streams"))
    assert [s["name"] for s in streams] == ["January", "February"]


def test_who_may_change_the_files(client_for: ClientFor, db: Session) -> None:
    admin = admin_client(client_for)
    connection = connect(admin, "file", {"file": csv(admin, "jan.csv", JANUARY)})
    dataset = make_dataset(admin, connection, "jan", name="gifts")["id"]
    run_jobs(admin)
    path = f"/api/connections/{connection}/files"
    for role in ("viewer", "editor"):
        somebody, _ = person(client_for, admin, f"{role}@example.org", role=role)
        answer = somebody.post(path, json={"remove": ["jan.csv"]})
        assert answer.status_code == 403, (role, answer.text)
    # Not while the table is being loaded.
    ok(admin.post(f"/api/datasets/{dataset}/refresh", json={}), 202)
    busy = admin.post(path, json={"add": [csv(admin, "feb.csv", FEBRUARY)]})
    assert (busy.status_code, busy.json()["error"]["code"]) == (409, "refresh_running")
    run_jobs(admin)
    change(admin, connection, add=[csv(admin, "feb.csv", FEBRUARY)])
    entry = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(5)).all()
    made = next(e for e in entry if e.action == "connection.files_changed")
    assert made.detail == {"name": "src", "added": ["feb.csv"], "removed": []}
    # Of two with the same name the later one counts. Another connection's file is its own.
    both = [csv(admin, "mar.csv", JANUARY), csv(admin, "mar.csv", FEBRUARY)]
    change(admin, connection, add=both)
    assert sorted(uploads(admin)) == ["feb.csv", "jan.csv", "mar.csv"]
    assert len(list((settings_of(admin).data_dir / "uploads").iterdir())) == 3
    second = connect(admin, "file", {"file": csv(admin, "x.csv", JANUARY)}, name="second")
    theirs = files_of(admin, second)[0]
    for taken in (theirs, theirs.split("/")[0] + "/y.csv"):
        answer = change(admin, connection, 422, add=[taken], remove=["jan.csv"])
        assert "Another connection" in answer["error"]["message"]
    own = files_of(admin, connection)[0].split("/")[0]
    change(admin, connection, 422, add=[f"{own}/y.csv"])
    assert sorted(uploads(admin)) == ["feb.csv", "jan.csv", "mar.csv", "x.csv"]
    # Other connections have no files.
    dates = connect(admin, "date", {"start": "2026-01-01", "end": "2026-12-31"}, name="dates")
    answer = admin.post(f"/api/connections/{dates}/files", json={"remove": ["x"]})
    assert answer.status_code == 422


# ---- columns that change in the source -----------------------------------------------------------


def test_columns_that_go_are_named_with_what_uses_them(
    client_for: ClientFor, pg_source: dict[str, Any]
) -> None:
    client, conn = client_for(), pg_source["conn"]
    connection = connect(client, "postgres", pg_source["config"])
    grown = make_dataset(
        client, connection, "src.orders", name="grown", refreshMode="merge",
        cursorField="updated_at",
    )["id"]  # fmt: skip
    chosen = make_dataset(
        client, connection, "src.orders", name="chosen", columns=["id", "ratio", "paid"]
    )["id"]  # fmt: skip
    run_jobs(client)
    assert detail(client, grown)["columnChanges"] is None

    for name in ("grown", "chosen"):
        measures = {
            "best": {"agg": "max", "column": "ratio"},
            "share": {"expr": "{best} / 2", "label": "Half of it"},
            "rows": {"agg": "count"},
        }
        made = {"dataset": name, "measures": measures}
        ok(client.put(f"/api/models/{name}", json={"yaml": json.dumps(made)}))
    spec = {
        "specVersion": 2,
        "title": "Ratios",
        "layout": {"columns": 12, "rowHeight": 40},
        "items": [
            {"id": name, "visual": "kpi", "position": {"x": x, "y": 0, "w": 3, "h": 3},
             "dataset": name, "bindings": {"value": [f"{name}.best"]}}
            for x, name in ((0, "grown"), (3, "chosen"))
        ],
    }  # fmt: skip
    board = ok(client.post("/api/dashboards", json={"title": "Ratios", "spec": spec}), 201)
    used = [
        {"kind": "measure", "name": "best"},
        {"kind": "measure", "name": "Half of it"},
        {"kind": "dashboard", "name": "Ratios", "id": board["id"]},
    ]

    conn.execute("ALTER TABLE src.orders DROP COLUMN ratio")
    conn.execute("ALTER TABLE src.orders ADD COLUMN city text DEFAULT 'here'")
    conn.execute("UPDATE src.orders SET updated_at = now() WHERE id = 1")
    for dataset, kept in ((grown, True), (chosen, False)):
        found = refresh(client, dataset)
        assert found["lastJob"]["status"] == "succeeded", found["lastJob"]
        changes = found["columnChanges"]
        assert [(m["column"], m["kept"]) for m in changes["missing"]] == [("ratio", kept)]
        assert changes["missing"][0]["uses"] == used
        assert changes["log"][0]["gone"] == ["ratio"]
        assert changes["log"][0]["new"] == (["city"] if kept else [])
        # It is said once, and stays until the column is back.
        again = refresh(client, dataset)["columnChanges"]
        assert again["log"] == changes["log"] and again["missing"] == changes["missing"]
    rows = {row["id"]: row for row in rows_of(client, grown)}
    assert (rows[1]["ratio"], rows[1]["city"]) == (None, "here")
    assert (rows[2]["ratio"], rows[2]["city"]) == (1.5, None)  # not sent again

    conn.execute("ALTER TABLE src.orders ADD COLUMN ratio double precision DEFAULT 9")
    for dataset in (grown, chosen):
        found = refresh(client, dataset)["columnChanges"]
        assert found["missing"] == [] and found["log"][0]["new"] == ["ratio"]
    # A chosen column that is gone does not stand in the way of another change.
    conn.execute("ALTER TABLE src.orders DROP COLUMN paid")
    ok(client.patch(f"/api/datasets/{chosen}", json={"refreshMode": "append", "cursorField": "id"}))
    run_jobs(client)
    assert detail(client, chosen)["columns"] == ["id", "ratio"]
    ok(client.patch(f"/api/datasets/{chosen}", json={"refreshMode": "full"}))
    # Columns that somebody takes out of the dataset are no news.
    ok(client.patch(f"/api/datasets/{chosen}", json={"columns": ["id"]}))
    run_jobs(client)
    found = detail(client, chosen)["columnChanges"]
    assert found["missing"] == [] and len(found["log"]) == 2
    # None of the chosen columns is left.
    conn.execute("ALTER TABLE src.orders DROP COLUMN id")
    failed = refresh(client, chosen)
    assert failed["lastJob"]["status"] == "failed", failed["lastJob"]
    assert failed["snapshot"]["rowCount"] == 3


def test_a_script_need_not_mention_every_column(
    client_for: ClientFor, service: dict[str, Any]
) -> None:
    """Only a run that fills the table says which columns there are. What is gone is not
    forgotten after a run that adds a few rows."""
    client = client_for(**service)
    code = "import opsis\nopsis.save('notes', {rows})\n"
    script = make(client, code.format(rows="[{'id': 1, 'text': 'a', 'by': 'Ana'}]"))
    dataset = fill(client, script, "notes", refreshMode="merge", primaryKey=["id"])

    def save(rows: str, **body: Any) -> dict[str, Any] | None:
        ok(client.patch(f"/api/scripts/{script}", json={"code": code.format(rows=rows)}))
        assert run(client, script, **body)["status"] == "succeeded"
        found: dict[str, Any] | None = detail(client, dataset)["columnChanges"]
        return found

    assert save("[{'id': 1, 'text': 'a', 'by': 'Ana'}]") is None
    assert save("[{'id': 2, 'text': 'b'}]") is None
    found = save("[{'id': 3, 'text': 'c'}]", fromStart=True)
    assert found is not None and [m["column"] for m in found["missing"]] == ["by"]
    found = save("[{'id': 4}]")
    assert found is not None and [m["column"] for m in found["missing"]] == ["by"]
    found = save("[{'id': 5, 'by': 'Ben'}]")
    assert found is not None and found["missing"] == [] and found["log"][0]["new"] == ["by"]
