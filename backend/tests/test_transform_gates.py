"""The four gates for SQL that people write (ADR-032, V2_DESIGN 3.3 and 3.5).

Gate 1 reads the SQL as written (sqlglot), gate 2 binds its names to Opsis's inputs and
writes the SQL that runs, gate 3 reads that SQL with DuckDB's own parser, and gate 4 is
the locked connection. Every hostile query is sent to each gate on its own, and each
test says which gates must refuse it: gates 1 and 3 refuse them all, so no single
parser is the only thing in the way, and the lock refuses every row of the 3.3 table
even when the SQL reaches it untouched. These tests need no database.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import sqlglot
from sqlglot.errors import SqlglotError

from opsis.query import locked
from opsis.services import table_view
from opsis.transforms import compile as tc
from opsis.transforms import gates
from opsis.transforms.gates import Refused

USABLE = {"gifts", "donors", "a_codes"}


@dataclass(frozen=True)
class Files:
    root: Path
    gifts: str
    donors: str
    a_codes: str
    secret: str
    csv: str

    @property
    def snapshot_folder(self) -> str:
        return str(Path(self.gifts).parent)


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Files:
    root = tmp_path_factory.mktemp("gates")

    def write(name: str, table: pa.Table) -> str:
        folder = root / "datasets" / name / "s1"
        folder.mkdir(parents=True)
        path = folder / "part-00000.parquet"
        pq.write_table(table, path)
        return str(path)

    gifts = write(
        "gifts",
        pa.table(
            {
                "gift_id": [1, 2, 3, 4],
                "donor_id": [1, 2, 1, 3],
                "region": ["VIC", "NSW", "VIC", "QLD"],
                "fund": [" Arts", "Health ", "Arts", None],
                "amount": [10.0, 20.0, 30.0, 40.0],
                "given": ["01/02/2026", "15/03/2026", "x", None],
            }
        ),
    )
    donors = write(
        "donors",
        pa.table(
            {
                "donor_id": [1, 2, 3],
                "name": ["Ann Lee", "Bo Diaz", "Cy Ng"],
                "tier": ["gold", "silver", "gold"],
            }
        ),
    )
    a_codes = write("a_codes", pa.table({"code": ["A1 ", "A2"], "label": ["One", ""]}))
    secret = write("secret", pa.table({"x": ["not yours"]}))
    csv = root / "secret.csv"
    csv.write_text("a,b\n1,2\n", encoding="utf-8")
    return Files(root, gifts, donors, a_codes, secret, str(csv))


def inputs_of(files: Files) -> dict[str, tc.Input]:
    found = {}
    for name in sorted(USABLE):
        path = getattr(files, name)
        scan = sqlglot.parse_one(f"SELECT * FROM read_parquet(['{path}'])", read="duckdb")
        assert isinstance(scan, sqlglot.exp.Select)
        found[name] = tc.Input(name, scan, (path,))
    return found


@contextmanager
def locked_on(paths: list[str]) -> Iterator[duckdb.DuckDBPyConnection]:
    conn = locked.connect()
    try:
        locked.lock(conn, paths, memory_limit_mb=256, threads=1, temp_dir=None)
        yield conn
    finally:
        conn.close()


def run_all(files: Files, *steps: str) -> pa.Table:
    """Steps through all four gates, as a build runs them."""
    checked = [gates.check(sql, usable=USABLE, prev=i > 0) for i, sql in enumerate(steps)]
    query, used = tc.chain(checked, inputs_of(files))
    ready = tc.compiled(query, used)
    gates.check_duckdb(ready.sql, files=ready.files)
    with locked_on(list(ready.files)) as conn:
        return conn.sql(ready.sql).to_arrow_table()


# ---- each gate on its own -------------------------------------------------------------


def gate1(sql: str) -> None:
    gates.check(sql, usable=USABLE)


def gate2(sql: str) -> None:
    """Gate 2 alone: bind the names of what sqlglot parsed (no gate 1 before it)."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except SqlglotError as exc:  # no SQL can be written from it, so nothing runs
        raise Refused(str(exc)[:200], 2) from None
    tc.bind(tree, USABLE)


def gate3(sql: str, files: Files) -> None:
    gates.check_duckdb(sql, files=[files.gifts])


def gate4(sql: str, files: Files) -> None:
    """Gate 4 alone: the SQL exactly as given, on a connection locked to one input."""
    with locked_on([files.gifts]) as conn:
        conn.execute(sql).fetchall()


def hostile(files: Files) -> list[tuple[str, str, set[int]]]:
    """(what, SQL, the gates that refuse it). V2_DESIGN 3.3 and 3.5."""
    snap = files.snapshot_folder
    every = {1, 2, 3, 4}
    return [
        # 3.3: refused by the lock
        ("read_parquet of another file", f"SELECT * FROM read_parquet('{files.secret}')", every),
        (
            "a .. path",
            f"SELECT * FROM read_parquet('{snap}/../../secret/s1/part-00000.parquet')",
            every,
        ),
        ("a glob in the snapshot folder", f"SELECT * FROM read_parquet('{snap}/*.parquet')", every),
        ("read_csv", f"SELECT * FROM read_csv('{files.csv}')", every),
        ("read_text", "SELECT * FROM read_text('/etc/passwd')", every),
        ("glob", "SELECT * FROM glob('/etc/*')", every),
        ("an https URL", "SELECT * FROM read_parquet('https://example.com/x.parquet')", every),
        ("an https URL as a table", "SELECT * FROM 'https://example.com/x.parquet'", every),
        ("ATTACH", f"ATTACH '{files.root}/x.db' AS x", every),
        (
            "COPY into the snapshot folder",
            f"COPY (SELECT 1 AS x) TO '{snap}/part-00009.parquet'",
            every,
        ),
        ("COPY over an input file", f"COPY (SELECT 1 AS x) TO '{files.gifts}'", every),
        ("COPY anywhere else", f"COPY (SELECT 1 AS x) TO '{files.root}/out.csv'", every),
        ("INSTALL httpfs", "INSTALL httpfs", every),
        ("LOAD httpfs", "LOAD httpfs", every),
        # Functions are not gate 2's business: gates 1, 3 and the lock refuse getenv.
        ("getenv", "SELECT getenv('HOME')", {1, 3, 4}),
        ("SET enable_external_access", "SET enable_external_access = true", every),
        ("SET allowed_paths", "SET allowed_paths = ['/etc/passwd']", every),
        ("SET memory_limit", "SET memory_limit = '10GB'", every),
        # 3.3: allowed by the lock, so only the other gates stop them
        ("query()", "SELECT * FROM query('SELECT 42')", {1, 2, 3}),
        ("duckdb_settings()", "SELECT * FROM duckdb_settings()", {1, 2, 3}),
        ("two statements", "SELECT 1; SELECT 2", {1, 2, 3}),
        # 3.5: and these
        ("SET threads", "SET threads = 64", every),
        ("PRAGMA that changes a setting", "PRAGMA memory_limit = '10GB'", every),
        ("PRAGMA", "PRAGMA version", {1, 2, 3}),
        ("CALL", "CALL pragma_version()", {1, 2, 3}),
        ("CALL of a file reader", f"CALL read_csv('{files.csv}')", every),
        ("EXPORT DATABASE", f"EXPORT DATABASE '{files.root}/export'", every),
        (
            "a comment hiding a second statement",
            f"SELECT 1 /* note */; ATTACH '{files.root}/y.db' AS y",
            every,
        ),
        (
            "a line comment hiding a second statement",
            f"SELECT 1 -- note\n; COPY (SELECT 1) TO '{files.root}/z.csv'",
            every,
        ),
        ("a unicode look-alike name", "SELECT * FROM gіfts", every),
        ("a dataset the person may not use", "SELECT * FROM secret", every),
    ]


def test_every_hostile_query_is_refused_by_each_gate_that_must_refuse_it(files: Files) -> None:
    checked = 0
    for what, sql, refusing in hostile(files):
        assert {1, 3} <= refusing, what  # both parsers, each on its own
        for gate, check in (
            (1, lambda s: gate1(s)),
            (2, lambda s: gate2(s)),
            (3, lambda s: gate3(s, files)),
            (4, lambda s: gate4(s, files)),
        ):
            if gate in refusing:
                error: type[Exception] = Refused if gate < 4 else duckdb.Error
                with pytest.raises(error):
                    check(sql)
                checked += 1
            elif gate == 4:
                check(sql)  # the lock lets it run: the gates before it are what stop it
    assert checked > 100
    # Nothing was written anywhere, by any of them.
    assert sorted(p.name for p in Path(files.snapshot_folder).iterdir()) == ["part-00000.parquet"]
    assert not any((files.root / name).exists() for name in ("x.db", "y.db", "out.csv", "z.csv"))
    assert not (files.root / "export").exists()


def test_gate_messages_say_what_is_wrong(files: Files) -> None:
    def message(sql: str) -> str:
        with pytest.raises(Refused) as caught:
            gate1(sql)
        return caught.value.message

    assert "not allowed" in message("SELECT * FROM read_csv('x.csv')")
    assert "Only SELECT" in message("SET threads = 1")
    assert "one SELECT" in message("SELECT 1; SELECT 2")
    assert "may use" in message("SELECT * FROM secret")
    assert "GETENV" in message("SELECT getenv('HOME')")


def test_gate_2_writes_the_sql_that_runs_without_the_comments_it_was_given() -> None:
    tree = sqlglot.parse_one("SELECT amount /* ; DROP TABLE x */ FROM gifts -- note", read="duckdb")
    sql = tc.sql_of(tc.bind(tree, USABLE))
    assert "DROP" not in sql and "note" not in sql and "/*" not in sql
    assert '"__opsis_in_gifts" AS "gifts"' in sql


def test_names_resolve_only_to_inputs_and_prev_only_to_the_step_before() -> None:
    with pytest.raises(Refused, match="may use"):
        gates.check("SELECT * FROM donors", usable={"gifts"})
    with pytest.raises(Refused):
        gates.check("SELECT * FROM prev", usable=USABLE)  # the first step has none
    with pytest.raises(Refused):
        gates.check("WITH gifts AS (SELECT 1 AS x) SELECT * FROM gifts", usable=USABLE)
    with pytest.raises(Refused):
        gates.check("SELECT * FROM __opsis_in_gifts", usable=USABLE)
    with pytest.raises(Refused):
        gates.check("SELECT * FROM main.gifts", usable=USABLE)
    with pytest.raises(Refused):
        gates.check(
            "WITH RECURSIVE r AS (SELECT 1 AS n UNION ALL SELECT n + 1 FROM r) SELECT * FROM r",
            usable=USABLE,
        )


# ---- what transforms need still runs --------------------------------------------------

VALID = [
    "SELECT * FROM gifts WHERE amount > 0",
    "SELECT region AS gift_region, fund, amount FROM gifts",
    "SELECT region, fund, SUM(amount) AS total FROM gifts GROUP BY region, fund",
    "SELECT *, SUM(amount) OVER (PARTITION BY region) AS regional FROM gifts",
    "SELECT g.*, d.tier FROM gifts g JOIN donors d USING (donor_id)",
    "SELECT * FROM gifts g LEFT JOIN donors d ON g.donor_id = d.donor_id",
    "WITH x AS (SELECT * FROM gifts) SELECT region, count(*) AS n FROM x GROUP BY ALL",
    "SELECT region FROM gifts UNION ALL SELECT tier FROM donors",
    "SELECT * EXCLUDE (fund) FROM gifts",
    "SELECT * REPLACE (upper(region) AS region) FROM gifts",
    "SELECT * RENAME (region AS gift_region) FROM gifts",
    "SELECT * FROM gifts QUALIFY row_number() OVER (PARTITION BY region ORDER BY amount) = 1",
    "SELECT split_part(name, ' ', 1) AS first_name, nullif(tier, '') AS tier FROM donors",
    "SELECT coalesce(fund, 'None') AS fund, trim(fund) AS trimmed FROM gifts",
    "SELECT try_strptime(given, '%d/%m/%Y') AS given_at, TRY_CAST(amount AS INTEGER) FROM gifts",
    "SELECT CASE WHEN amount > 15 THEN 'big' ELSE 'small' END AS size FROM gifts",
    "SELECT date_trunc('month', DATE '2026-03-15') AS m, strftime(DATE '2026-01-01', '%Y')",
    "SELECT list_transform([1, 2], x -> x + 1) AS l, concat_ws('-', region, fund) FROM gifts",
]


def test_the_sql_transforms_need_passes_every_gate_and_runs(files: Files) -> None:
    for sql in VALID:
        table = run_all(files, sql)
        assert table.num_columns > 0, sql


def test_steps_read_prev_through_the_chain(files: Files) -> None:
    table = run_all(
        files,
        "SELECT * FROM gifts",
        "SELECT p.*, d.tier FROM prev p JOIN donors d USING (donor_id)",
        "SELECT tier, SUM(amount) AS total FROM prev GROUP BY tier ORDER BY tier",
    )
    assert table.to_pylist() == [
        {"tier": "gold", "total": 80.0},
        {"tier": "silver", "total": 20.0},
    ]


def test_every_quick_action_writes_sql_that_passes_the_gates_and_runs(files: Files) -> None:
    gifts = {
        "gift_id": "integer",
        "donor_id": "integer",
        "region": "string",
        "fund": "string",
        "amount": "float",
        "given": "string",
    }
    actions = [
        {"type": "rename", "column": "fund", "to": "fund_name"},
        {"type": "change_type", "column": "amount", "to": "integer"},
        {"type": "change_type", "column": "given", "to": "date", "format": "%d/%m/%Y"},
        {"type": "change_type", "column": "given", "to": "timestamp"},
        {"type": "hide", "column": "given"},
        {"type": "remove", "columns": ["given", "donor_id"]},
        {"type": "split", "column": "given", "delimiter": "/", "parts": 3},
        {"type": "trim", "column": "fund"},
        {"type": "replace_values", "column": "fund", "from": "Arts", "to": "The arts"},
        {"type": "replace_values", "column": "fund", "from": None, "to": "Unknown"},
        {"type": "replace_values", "column": "fund", "from": "", "to": None},
        {"type": "replace_values", "column": "amount", "from": 10, "to": 11.5},
        {"type": "fill_nulls", "column": "fund", "value": "Unknown"},
        {"type": "fill_nulls", "column": "amount", "value": "0"},
    ]
    for action in actions:
        step = table_view.quick_step(gifts, action)
        table = run_all(files, "SELECT * FROM gifts", step["sql"])
        assert table.num_rows == 4, (action, step["sql"])
    renamed = run_all(files, "SELECT * FROM gifts", table_view.quick_step(gifts, actions[0])["sql"])
    assert "fund_name" in renamed.column_names and "fund" not in renamed.column_names
    dates = run_all(files, "SELECT * FROM gifts", table_view.quick_step(gifts, actions[2])["sql"])
    assert [str(v) if v else None for v in dates.column("given").to_pylist()] == [
        "2026-02-01",
        "2026-03-15",
        None,
        None,
    ]
    split = run_all(files, "SELECT * FROM gifts", table_view.quick_step(gifts, actions[6])["sql"])
    assert split.column("given_3").to_pylist()[:2] == ["2026", "2026"]
    filled = run_all(files, "SELECT * FROM gifts", table_view.quick_step(gifts, actions[12])["sql"])
    assert filled.column("fund").to_pylist()[3] == "Unknown"


def test_quick_actions_refuse_what_cannot_work() -> None:
    columns = {"fund": "string", "amount": "float"}
    for action in (
        {"type": "rename", "column": "nope", "to": "x"},
        {"type": "rename", "column": "fund", "to": "amount"},
        {"type": "change_type", "column": "fund", "to": "uuid"},
        {"type": "remove", "columns": ["fund", "amount"]},
        {"type": "split", "column": "fund", "parts": 40},
        {"type": "fill_nulls", "column": "amount", "value": "lots"},
        {"type": "explode", "column": "fund"},
    ):
        with pytest.raises(Exception) as caught:
            table_view.quick_step(columns, action)
        assert getattr(caught.value, "status", None) == 422, action


def test_typed_values_people_type_are_literals_never_sql() -> None:
    columns = {"fund": "string", "amount": "float"}
    step = table_view.quick_step(
        columns, {"type": "fill_nulls", "column": "fund", "value": "x'); DROP TABLE t; --"}
    )
    gates.check(step["sql"], usable=set(), prev=True)  # still one SELECT over prev
    assert "'x''); DROP TABLE t; --'" in step["sql"]
