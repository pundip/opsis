"""Python scripts as sources (v3 L1, ADR-046).

The service that runs scripts is the real one (scriptrunner/server.py), in this process and
not confined: what it keeps scripts from is tested in its container, by its own tests.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
import textwrap
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pyarrow as pa
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from opsis.connectors.convert import Conversion
from opsis.db import locks
from opsis.db.models import AuditLog, Connection, Job, Schedule, Script, User
from opsis.jobs import worker
from opsis.jobs.worker import InlineRunner
from opsis.scripts import runner
from opsis.scripts.mask import SHOWN, Mask
from opsis.services import crypto, schedules, users
from opsis.services.scripts import ScriptTests
from opsis.storage import loading
from tests.conftest import make_settings
from tests.test_auth import SIGN_IN, admin_client, person
from tests.test_ingestion import ok, rows_of, run_jobs, settings_of, snapshot_dirs
from tests.test_mcp import token_for
from tests.test_operations import csv_dataset
from tests.test_transforms import steps

ClientFor = Callable[..., TestClient]
KEY = "key-Zw9/x+4711"  # with characters that look different in an address
SOURCE = Path(os.environ.get("OPSIS_REPO_ROOT", Path(__file__).parents[2])) / "scriptrunner"


def _module(name: str, file: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, SOURCE / file)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """The script service on a socket of its own. Returns the settings that find it."""
    server_module = _module("opsis_scriptrunner", "server.py")
    folder = Path(tempfile.mkdtemp(prefix="scripts"))  # a socket's path must be short
    server = server_module.Server(folder / "s", server_module.Runner(folder / "work", None))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    # Here the database can be reached, of course.
    monkeypatch.setattr(runner, "own_addresses", lambda settings: [["127.0.0.1", 9]])
    yield {"feature_scripts": True, "script_socket": folder / "s"}
    server.shutdown()
    server.server_close()
    shutil.rmtree(folder, ignore_errors=True)


class Api:
    """A source on the web: orders, two to a page, for who has the key."""

    def __init__(self) -> None:
        self.orders: list[dict[str, Any]] = []
        self.asked = 0
        api = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                api.asked += 1
                query = parse_qs(urlsplit(self.path).query)
                allowed = self.headers.get("Authorization") == f"Bearer {KEY}"
                since, page = int(query.get("since", ["0"])[0]), int(query.get("page", ["1"])[0])
                found = [o for o in api.orders if o["changed"] > since]
                body = json.dumps(found[2 * page - 2 : 2 * page]).encode()
                self.send_response(200 if allowed else 401)
                self.end_headers()
                self.wfile.write(body if allowed else b"no")

            def log_message(self, *_: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/orders"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def web() -> Iterator[Api]:
    api = Api()
    yield api
    api.server.shutdown()
    api.server.server_close()


def orders_script(url: str) -> str:
    return textwrap.dedent(
        f"""
        import json, urllib.request
        import opsis

        since = opsis.state.get("since", 0)
        page = 1
        while True:
            request = urllib.request.Request(
                f"{url}?since={{since}}&page={{page}}",
                headers={{"Authorization": "Bearer " + opsis.secret("API_KEY")}},
            )
            rows = json.load(urllib.request.urlopen(request))
            if not rows:
                break
            opsis.save("orders", rows)
            opsis.state["since"] = max(opsis.state.get("since", 0), *[r["changed"] for r in rows])
            page += 1
        print("pages", page - 1, "with", opsis.secret("API_KEY"))
        """
    )


def make(client: TestClient, code: str, **more: Any) -> str:
    body = {"name": more.pop("name", "A script"), "code": textwrap.dedent(code), **more}
    return str(ok(client.post("/api/scripts", json=body), 201)["id"])


def fill(client: TestClient, script: str, table: str, **more: Any) -> str:
    body = {"table": table, "name": more.pop("name", table), **more}
    return str(ok(client.post(f"/api/scripts/{script}/datasets", json=body), 201)["id"])


def run(client: TestClient, script: str, **body: Any) -> dict[str, Any]:
    job = ok(client.post(f"/api/scripts/{script}/runs", json=body), 202)
    run_jobs(client)
    found: dict[str, Any] = ok(client.get(f"/api/scripts/{script}/runs/{job['id']}"))
    return found


def change(client: TestClient, script: str, code: str) -> None:
    ok(client.patch(f"/api/scripts/{script}", json={"code": textwrap.dedent(code)}))


def tried(client: TestClient, **body: Any) -> dict[str, Any]:
    body["code"] = textwrap.dedent(body["code"])
    name = ok(client.post("/api/scripts/tests", json=body), 202)["id"]
    while True:
        found: dict[str, Any] = ok(client.get(f"/api/scripts/tests/{name}?wait=5"))
        if found["status"] == "done":
            return found


# ---- from the code to the tables -------------------------------------------------------------


def test_a_script_pulls_pages_and_loads_each_row_once(
    client_for: ClientFor, service: dict[str, Any], web: Api, db: Session
) -> None:
    client = client_for(**service)
    web.orders = [{"id": n, "changed": n, "paid": n % 2 == 0, "sum": n * 1.5} for n in range(1, 6)]
    script = make(client, orders_script(web.url), keys={"API_KEY": KEY})
    orders = fill(client, script, "orders", refreshMode="merge", primaryKey=["id"])

    first = run(client, script)
    assert first["status"] == "succeeded", first
    assert first["log"] == f"pages 3 with {SHOWN}\n"
    assert first["tables"][0] | {"snapshotId": 0, "sizeBytes": 0} == {
        "table": "orders", "dataset": "orders", "datasetId": orders, "given": 5, "rowCount": 5,
        "mode": "full", "emptiedValues": 0, "snapshotId": 0, "sizeBytes": 0,
    }  # fmt: skip
    rows = {row["id"]: row for row in rows_of(client, orders)}
    assert rows[1] == {"id": 1, "changed": 1, "paid": False, "sum": 1.5} and len(rows) == 5

    # The next run gets what is new and what changed, and nothing twice.
    web.orders += [{"id": 6, "changed": 7, "paid": None, "sum": 9}]
    web.orders[0] = {"id": 1, "changed": 8, "paid": True, "sum": 100}
    second = run(client, script)
    assert (second["tables"][0]["given"], second["tables"][0]["rowCount"]) == (2, 6)
    assert second["tables"][0]["mode"] == "merge"
    rows = {row["id"]: row for row in rows_of(client, orders)}
    assert sorted(rows) == [1, 2, 3, 4, 5, 6]
    assert rows[1]["sum"] == 100.0 and rows[1]["paid"] is True and rows[6]["paid"] is None

    # With nothing new, nothing changes, and the script still knows where it was.
    snapshots = snapshot_dirs(client, orders)
    assert run(client, script)["tables"][0]["note"] == "missing"
    assert snapshot_dirs(client, orders) == snapshots
    found = ok(client.get(f"/api/scripts/{script}"))
    assert found["state"] == {"since": 8} and found["datasets"][0]["rowCount"] == 6
    assert not (settings_of(client).data_dir / "incoming" / first["id"]).exists()

    # From the beginning: everything again, in place of what was there.
    again = run(client, script, fromStart=True)
    assert (again["tables"][0]["mode"], again["tables"][0]["rowCount"]) == ("full", 6)
    assert again["fromStart"] is True


def test_a_key_is_nowhere_to_be_read(
    client_for: ClientFor, service: dict[str, Any], db: Session
) -> None:
    """Not in a log, an error, an answer of the API or the audit log."""
    client = client_for(**service)
    code = """
        import base64, opsis, urllib.parse
        key = opsis.secret("API_KEY")
        print(key, repr({"k": key}), urllib.parse.quote(key, safe=""))
        print(base64.b64encode(key.encode()).decode())
        opsis.save("t", [{"a": 1, "echo": key}])
        opsis.state["token"] = key
        """
    script = make(client, code, keys={"API_KEY": KEY, "OTHER": "other-one-2"})
    fill(client, script, "t")
    seen = [client.get("/api/scripts").text]
    test = ok(
        client.post(
            "/api/scripts/tests",
            json={"scriptId": script, "code": textwrap.dedent(code), "keys": {"NEW": "new-one-3"}},
        ),
        202,
    )
    while '"done"' not in seen[-1]:
        seen.append(client.get(f"/api/scripts/tests/{test['id']}?wait=5").text)
    assert SHOWN in json.loads(seen[-1])["log"] and json.loads(seen[-1])["tables"][0]["sample"]
    good = run(client, script)
    change(client, script, code + "\n        raise ValueError('bad key ' + key)")
    bad = run(client, script)
    assert (good["status"], bad["status"]) == ("succeeded", "failed")
    assert bad["error"]["message"] == f"bad key {SHOWN}"
    for path in ("", f"/{script}", f"/{script}/runs", f"/{script}/runs/{bad['id']}"):
        seen.append(client.get(f"/api/scripts{path}").text)
    seen += [client.get(path).text for path in ("/api/jobs", "/api/audit", "/api/datasets")]
    rows = db.execute(
        text(
            "SELECT row_to_json(r)::text FROM script_runs r UNION ALL "
            "SELECT row_to_json(j)::text FROM jobs j UNION ALL "
            "SELECT row_to_json(a)::text FROM audit_log a UNION ALL "
            "SELECT row_to_json(c)::text FROM connections c"
        )
    ).scalars()
    seen += list(rows)
    forms = [KEY, json.dumps(KEY)[1:-1], "key-Zw9%2Fx%2B4711", "a2V5LVp3OS94KzQ3MTE"]
    for answer in seen:
        assert not [f for f in (*forms, "other-one-2", "new-one-3") if f in answer], answer[:300]


def test_a_key_that_the_script_replaces_is_kept_even_when_it_fails(
    client_for: ClientFor, service: dict[str, Any], db: Session
) -> None:
    client = client_for(**service)
    code = """
        import opsis
        opsis.set_secret("REFRESH_TOKEN", opsis.secret("REFRESH_TOKEN") + "+")
        print(opsis.secret("REFRESH_TOKEN"))
        raise RuntimeError("later on")
        """
    script = make(client, code, keys={"REFRESH_TOKEN": "token-0", "OTHER": "stays"})
    tried(client, scriptId=script, code=code)
    found = run(client, script)
    assert (found["status"], found["log"].splitlines()[0]) == ("failed", SHOWN)
    connection = db.get(Connection, uuid.UUID(script))
    assert connection is not None
    saved = crypto.decrypt(settings_of(client), connection.secrets)
    assert saved == {"REFRESH_TOKEN": "token-0+", "OTHER": "stays"}  # once: the test kept nothing
    entry = db.scalar(select(AuditLog).where(AuditLog.action == "script.keys_replaced"))
    assert entry is not None and entry.detail["keys"] == ["REFRESH_TOKEN"]


def test_all_tables_of_a_run_change_or_none(client_for: ClientFor, service: dict[str, Any]) -> None:
    client = client_for(**service)
    good = """
        import opsis
        opsis.save("a", [{"id": 1, "v": "one"}])
        opsis.save("b", [{"id": 1, "v": 1}])
        opsis.save("unused", [{"x": 1}, {"x": 2}])
        opsis.state["n"] = 1
        """
    script = make(client, good)
    a = fill(client, script, "a")
    b = fill(client, script, "b", refreshMode="merge", primaryKey=["id"])
    first = run(client, script)
    assert first["status"] == "succeeded", first
    # The second table has no key column now, so the first one stays as it was too.
    change(
        client, script,
        """
        import opsis
        opsis.save("a", [{"id": 2, "v": "two"}])
        opsis.save("b", [{"v": 2}])
        opsis.state["n"] = 2
        """,
    )  # fmt: skip
    second = run(client, script)
    assert second["status"] == "failed"
    assert second["error"]["message"] == (
        "The table b could not be loaded. It has no column id, which is its key."
    )
    assert rows_of(client, a) == [{"id": 1, "v": "one"}]
    assert (len(snapshot_dirs(client, a)), len(snapshot_dirs(client, b))) == (1, 1)
    assert ok(client.get(f"/api/scripts/{script}"))["state"] == {"n": 1}


def test_what_a_run_does_not_mention_stays_and_what_is_empty_is_emptied(
    client_for: ClientFor, service: dict[str, Any]
) -> None:
    client = client_for(**service)
    script = make(
        client,
        """
        import opsis
        for name in ("left", "emptied", "added"):
            opsis.save(name, [{"id": 1, "v": "one"}, {"id": 1, "v": "again"}])
        """,
    )
    left = fill(client, script, "left")
    emptied = fill(client, script, "emptied")
    added = fill(client, script, "added", refreshMode="append")
    run(client, script)
    change(client, script, "import opsis\nopsis.save('emptied', [])\nopsis.save('added', [])")
    notes = {t["table"]: t.get("note") for t in run(client, script)["tables"]}
    assert notes == {"left": "missing", "emptied": None, "added": "unchanged"}
    assert len(rows_of(client, left)) == len(rows_of(client, added)) == 2
    assert rows_of(client, emptied) == []
    columns = ok(client.get(f"/api/datasets/{emptied}"))["snapshot"]["columns"]
    assert [c["name"] for c in columns] == ["id", "v"]
    change(client, script, "import opsis\nopsis.save('added', [{'v': 3, 'id': 2.0}])")
    assert run(client, script)["tables"][0]["mode"] == "append"
    assert rows_of(client, added)[-1] == {"id": 2.0, "v": "3"}


def test_a_table_grows_as_if_it_had_come_all_at_once(
    client_for: ClientFor, service: dict[str, Any]
) -> None:
    """Later rows may need a wider type or bring a new column. Nothing is lost for it."""
    client = client_for(**service)
    days = [
        [{"id": 1, "total": 10, "on": "2026-01-01", "late": None, "kind": 7}],
        [{"id": 2, "total": 99.5, "on": "2026-01-02", "late": 4, "kind": "none", "new": True}],
        [{"id": 1, "total": 11, "on": "2026-01-03"}, {"id": 3}],
    ]
    code = f"import opsis\ndays = {days!r}\nn = opsis.state.get('n', 0)\n"
    script = make(client, code + "opsis.save('t', days[n])\nopsis.state['n'] = n + 1")
    added = fill(client, script, "t", name="added", refreshMode="append")
    merged = fill(client, script, "t", name="merged", refreshMode="merge", primaryKey=["id"])
    run(client, script)
    for dataset in (added, merged):  # a type chosen by hand stays; the first day is loaded again
        ok(
            client.put(
                f"/api/datasets/{dataset}/columns", json={"overrides": {"on": {"type": "date"}}}
            )
        )
    run_jobs(client)
    for _ in days[1:]:
        assert run(client, script)["status"] == "succeeded"
    found = ok(client.get(f"/api/datasets/{added}"))["snapshot"]
    assert [(c["name"], c["type"]) for c in found["columns"]] == [
        ("id", "integer"), ("total", "float"), ("on", "date"), ("late", "integer"),
        ("kind", "string"), ("new", "boolean"),
    ]  # fmt: skip
    rows = [tuple(row.values()) for row in rows_of(client, added)]
    assert rows == [
        (1, 10.0, "2026-01-01", None, "7", None), (2, 99.5, "2026-01-02", 4, "none", True),
        (1, 11.0, "2026-01-03", None, None, None), (3, None, None, None, None, None),
    ]  # fmt: skip
    rows = sorted((tuple(row.values()) for row in rows_of(client, merged)), key=lambda r: r[0])
    assert rows[0] == (1, 11.0, "2026-01-03", None, None, None) and len(rows) == 3
    assert rows[1] == (2, 99.5, "2026-01-02", 4, "none", True)
    assert len(snapshot_dirs(client, added)) == len(snapshot_dirs(client, merged)) == 3


def test_a_row_that_comes_twice_is_kept_once_from_the_first_load_on(
    client_for: ClientFor, service: dict[str, Any]
) -> None:
    client = client_for(**service)
    script = make(
        client,
        """
        import opsis
        opsis.save("t", [{"id": 1, "v": "a"}, {"id": 2, "v": "b"}])
        opsis.save("t", [{"id": 2, "v": "moved to the next page"}, {"id": 3, "v": None}])
        """,
    )
    dataset = fill(client, script, "t", refreshMode="merge", primaryKey=["id"])
    run(client, script)
    rows = sorted(rows_of(client, dataset), key=lambda row: row["id"])
    assert [r["v"] for r in rows] == ["a", "moved to the next page", None]


# ---- trying one out, and what went wrong --------------------------------------------------------


def test_a_test_shows_rows_and_loads_nothing(
    client_for: ClientFor, service: dict[str, Any], db: Session
) -> None:
    client = client_for(**service)
    script = make(client, "import opsis\nopsis.state['n'] = 1", keys={"K": "saved-key"})
    dataset = fill(client, script, "t")
    run(client, script)
    code = """
        import opsis
        print(opsis.testing, opsis.state, len(opsis.secret("K")), len(opsis.secret("NEW")))
        opsis.save("t", ({"n": n, "when": None, "x": {"a": [n]}} for n in range(2500)))
        opsis.state["n"] = 2
        """
    found = tried(client, scriptId=script, code=code, keys={"NEW": "typed-key-"})
    assert found["log"] == "True {} 9 10\n" and found["error"] is None
    table = found["tables"][0]
    assert (table["name"], table["rows"], len(table["sample"])) == ("t", 2500, 1000)
    assert [c["type"] for c in table["columns"]] == ["integer", "string", "string"]
    assert table["sample"][1] == [1, None, '{"a": [1]}'] and found["state"] == {"n": 2}
    assert tried(client, scriptId=script, code=code, keys={"NEW": "x" * 5}, goOn=True)[
        "log"
    ].startswith("True {'n': 1}")
    db.expire_all()
    saved = db.get(Script, uuid.UUID(script))
    assert saved is not None and saved.state == {"n": 1}
    assert ok(client.get(f"/api/datasets/{dataset}"))["snapshot"] is None
    assert client.get("/api/scripts/tests/unknown").status_code == 404


def test_errors_say_what_and_where(client_for: ClientFor, service: dict[str, Any]) -> None:
    client = client_for(**service)
    for code, kind, line, says in (
        ("import opsis\n\nopsis.secret('NOPE')", "KeyError", 3, "no key called 'NOPE'"),
        ("x = 1\nif x\n  y", "SyntaxError", 2, "expected ':'"),
        ("import sys\nsys.exit('no data today')", "SystemExit", 2, "no data today"),
        ("import opsis\nopsis.save('t', [[1, 2]])", "TypeError", 2, "This is a list"),
        ("import opsis\nopsis.save('t', 'text')", "TypeError", 2, "This is a str"),
        ("import opsis\nopsis.state['x'] = {1: {2}}\nopsis.state = [1]", "TypeError", None, "dict"),
    ):
        error = tried(client, code=code)["error"]
        assert (error["kind"], error["type"], error["line"]) == ("script", kind, line), error
        assert says in error["message"]
    found = tried(client, code="import requests_is_not_here")
    assert found["error"]["type"] == "ModuleNotFoundError" and "line 1, in <module>" in found["log"]


def test_a_failed_run_says_little_to_who_may_not_see_the_script(
    client_for: ClientFor, service: dict[str, Any]
) -> None:
    admin = admin_client(client_for, **service)
    script = make(admin, "import opsis\nopsis.save('t', [{'a': 1}])\nraise ValueError('inside')")
    dataset = fill(admin, script, "t")
    found = run(admin, script)
    assert found["error"] == {
        "kind": "script", "type": "ValueError", "message": "inside", "line": 3,
    }  # fmt: skip
    assert found["log"].endswith("ValueError: inside\n")
    editor, _ = person(client_for, admin, "ed@example.test", "editor", **service)
    jobs = ok(editor.get("/api/jobs"))
    assert jobs[0]["type"] == "script.run" and jobs[0]["script"] == "A script"
    assert jobs[0]["error"] == (
        "The script stopped with an error in line 3 (ValueError). An admin finds more about it "
        "on the script's page."
    )
    assert "inside" not in editor.get("/api/jobs").text
    last = ok(editor.get(f"/api/datasets/{dataset}"))["lastJob"]
    assert (last["status"], last["scriptId"]) == ("failed", script)


@pytest.mark.parametrize("what", ["run", "backup"])
def test_a_backup_and_a_swap_wait_for_each_other(
    client_for: ClientFor, service: dict[str, Any], db: Session, tmp_path: Path, what: str
) -> None:
    """Scripts have a lane of their own, so one may end while a backup copies the files that
    its dump of the database points to."""
    client = client_for(**service, feature_backups=True, backup_dir=tmp_path)
    script = make(client, "import opsis\nopsis.save('t', [{'a': 1}])")
    dataset = fill(client, script, "t")
    if what == "run":
        locks.for_backup(db)
        job = ok(client.post(f"/api/scripts/{script}/runs", json={}), 202)
    else:
        locks.before_swap(db)
        job = ok(client.post("/api/admin/backups"), 202)
    thread = threading.Thread(target=run_jobs, args=(client,))
    thread.start()
    waiting = text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
    patience = time.monotonic() + 20
    while not db.scalar(waiting):
        assert time.monotonic() < patience
        time.sleep(0.05)
    assert ok(client.get(f"/api/jobs/{job['id']}"))["status"] == "running"
    assert ok(client.get(f"/api/datasets/{dataset}"))["snapshot"] is None
    assert not list(tmp_path.glob("opsis-*.tar"))
    db.rollback()  # the other one is done
    thread.join(timeout=30)
    assert ok(client.get(f"/api/jobs/{job['id']}"))["status"] == "succeeded"
    assert (rows_of(client, dataset) == [{"a": 1}]) if what == "run" else list(tmp_path.iterdir())


def test_limits_and_stopping(
    client_for: ClientFor, service: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = client_for(**service, script_memory_mb=150)
    script = make(client, "import time\nprint('on', flush=True)\ntime.sleep(60)")
    job = ok(client.post(f"/api/scripts/{script}/runs", json={}), 202)
    thread = threading.Thread(target=run_jobs, args=(client,))
    thread.start()
    path = f"/api/scripts/{script}/runs/{job['id']}"
    while ok(client.get(path))["log"] != "on\n":
        time.sleep(0.2)
    assert client.delete(f"/api/scripts/{script}").status_code == 409
    ok(client.post(f"{path}/stop"), 202)
    thread.join(timeout=30)
    found = ok(client.get(path))
    assert (found["status"], found["error"]["kind"]) == ("failed", "stopped")
    assert client.post(f"{path}/stop").status_code == 409
    # One that is stopped while it waits does not start at all.
    job = ok(client.post(f"/api/scripts/{script}/runs", json={}), 202)
    ok(client.post(f"/api/scripts/{script}/runs/{job['id']}/stop"), 202)
    run_jobs(client)
    found = ok(client.get(f"/api/scripts/{script}/runs/{job['id']}"))
    assert (found["status"], found["log"]) == ("failed", "")
    # A test hands over what it has when it is stopped.
    code = "import opsis, time\nopsis.save('t', [{'a': 1}])\nprint('on')\ntime.sleep(60)"
    name = ok(client.post("/api/scripts/tests", json={"code": code}), 202)["id"]
    while ok(client.get(f"/api/scripts/tests/{name}"))["log"] != "on\n":
        time.sleep(0.1)
    someone = uuid.uuid4()
    with monkeypatch.context() as patch:  # while somebody else's runs, one has to wait
        patch.setattr(ScriptTests, "newest_is_of", lambda self, person: person == someone)
        assert client.post("/api/scripts/tests", json={"code": "print(1)"}).status_code == 409
    ok(client.post(f"/api/scripts/tests/{name}/stop"), 202)
    found = ok(client.get(f"/api/scripts/tests/{name}?wait=10"))
    assert found["ended"]["kind"] == "stopped" and found["tables"][0]["sample"] == [[1]]
    # One's own is ended for the next one, as after the page was loaded again.
    ok(client.post("/api/scripts/tests", json={"code": "import time\ntime.sleep(60)"}), 202)
    hungry = tried(client, code="import time\nkept = b'x' * 300_000_000\ntime.sleep(20)")
    assert hungry["error"]["kind"] == "memory" and "150 MB" in hungry["error"]["message"]


def test_no_script_runs_where_opsis_can_be_reached(
    client_for: ClientFor, service: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = client_for(**service)
    script = make(client, "print('ran')")
    monkeypatch.undo()  # the real addresses: the database answers, in this test
    settings = settings_of(client)
    assert [settings.postgres_port] == [p for _, p in runner.own_addresses(settings) if p == 5432]
    found = run(client, script)
    assert (found["status"], found["error"]["kind"], found["log"]) == ("failed", "reach", "")
    assert ":5432" in found["error"]["message"]
    assert "SCRIPT_BLOCKED_NETWORKS" in found["error"]["message"]
    # On a server, its own address on the network counts too.
    addresses = runner.own_addresses(make_settings(**SIGN_IN, bind_address="192.0.2.50"))
    assert ["192.0.2.50", 8080] in addresses and ["127.0.0.1", 8080] not in addresses
    job = ok(client.get(f"/api/jobs/{found['id']}"))
    assert job["error"].startswith("The script was not run, because it could have reached Opsis")


def test_without_the_service_people_hear_what_to_do(client_for: ClientFor) -> None:
    client = client_for(feature_scripts=True, script_socket=Path("/nonexistent/s"))
    script = make(client, "print(1)")
    response = client.post("/api/scripts/tests", json={"code": "print(1)"})
    assert response.status_code == 503 and "COMPOSE_PROFILES" in response.text
    assert run(client, script)["error"]["kind"] == "service"


# ---- who may do what ------------------------------------------------------------------------------


def test_only_admins_who_are_signed_in(
    client_for: ClientFor, service: dict[str, Any], db: Session
) -> None:
    admin = admin_client(client_for, **service)
    script = make(admin, "import opsis\nopsis.save('t', [{'a': 1}])", keys={"K": "secret-1"})
    dataset = fill(admin, script, "t")
    editor, _ = person(client_for, admin, "ed@example.test", "editor", **service)
    viewer, _ = person(client_for, admin, "vi@example.test", "viewer", **service)
    owner = db.scalar(select(User).where(User.role == "admin"))
    assert owner is not None
    scopes = ("read", "edit", "publish", "admin")
    token = token_for(db, users.to_principal(owner, "session"), *scopes)
    with_token = {"Authorization": f"Bearer {token}"}
    routes = [
        ("GET", ""), ("POST", ""), ("GET", "/about"), ("POST", "/tests"), ("GET", "/tests/x"),
        ("POST", "/tests/x/stop"), ("GET", f"/{script}"), ("PATCH", f"/{script}"),
        ("DELETE", f"/{script}"), ("GET", f"/{script}/versions"),
        ("GET", f"/{script}/versions/1"), ("POST", f"/{script}/versions/1/restore"),
        ("DELETE", f"/{script}/state"), ("POST", f"/{script}/datasets"),
        ("PUT", f"/{script}/schedule"), ("GET", f"/{script}/runs"), ("POST", f"/{script}/runs"),
        ("GET", f"/{script}/runs/{uuid.uuid4()}"), ("POST", f"/{script}/runs/{uuid.uuid4()}/stop"),
    ]  # fmt: skip
    app: Any = admin.app
    known = [r for r in app.openapi()["paths"] if r.startswith("/api/scripts")]
    assert sum(len(app.openapi()["paths"][path]) for path in known) == len(routes)
    for method, path in routes:
        body = {"json": {}} if method in ("POST", "PUT", "PATCH") else {}
        for client in (editor, viewer):
            assert client.request(method, f"/api/scripts{path}", **body).status_code == 403, path
        found = admin.request(method, f"/api/scripts{path}", headers=with_token, **body)
        assert found.status_code == 403 and "access token" in found.text, path
    # Where connections are, there is no sign of it, and nothing that changes it.
    assert ok(admin.get("/api/connections")) == []
    for method, path in (("GET", ""), ("PATCH", ""), ("DELETE", ""), ("POST", "/test")):
        found = admin.request(method, f"/api/connections/{script}{path}",
                              **({"json": {"name": "x"}} if method == "PATCH" else {}))  # fmt: skip
        assert found.status_code == 404
    made = {"name": "x", "connectorId": "script", "config": {}}
    assert admin.post("/api/connections", json=made).status_code == 404
    # Editors, and tools with a token, may have its tables filled again.
    response = editor.post(f"/api/datasets/{dataset}/refresh", json={})
    assert ok(response, 202)["type"] == "script.run"
    run_jobs(admin)
    assert ok(editor.get(f"/api/datasets/{dataset}"))["lastJob"]["result"]["rowCount"] == 1
    assert viewer.post(f"/api/datasets/{dataset}/refresh", json={}).status_code == 403
    assert client_for(feature_scripts=False).get("/api/scripts").status_code == 404


def test_a_restricted_dataset_is_not_named_to_others(
    client_for: ClientFor, service: dict[str, Any], db: Session
) -> None:
    admin = admin_client(client_for, **service)
    script = make(admin, "import opsis\nfor n in ('open', 'shut'): opsis.save(n, [{'a': 1}])")
    fill(admin, script, "open")
    shut = fill(admin, script, "shut")
    run(admin, script)
    db.execute(text("UPDATE datasets SET restricted = true WHERE id = :id"), {"id": shut})
    db.commit()
    editor, _ = person(client_for, admin, "ed@example.test", "editor", **service)
    assert [t["table"] for t in ok(editor.get("/api/jobs"))[0]["result"]["tables"]] == ["open"]
    assert len(ok(admin.get("/api/jobs"))[0]["result"]["tables"]) == 2


# ---- versions, schedules, and the rest of Opsis -------------------------------------------------


def test_every_change_of_the_code_is_a_version(
    client_for: ClientFor, service: dict[str, Any]
) -> None:
    client = client_for(**service)
    script = make(client, "print(1)", packages=["paramiko==4.0.0"])
    path = f"/api/scripts/{script}"
    ok(client.patch(path, json={"name": "Renamed", "keys": {"K": "value"}, "timeoutMinutes": 5}))
    assert ok(client.get(path))["version"] == 1
    ok(client.patch(path, json={"code": "print(2)", "baseVersion": 1, "note": "two"}))
    response = client.patch(path, json={"code": "print(3)", "baseVersion": 1})
    assert response.status_code == 409 and "version 2" in response.text
    found = ok(client.post(f"{path}/versions/1/restore"))
    assert (found["version"], found["code"], found["keys"]) == (3, "print(1)", ["K"])
    versions = ok(client.get(f"{path}/versions"))
    assert [v["note"] for v in versions] == ["Version 1 again", "two", None]
    assert ok(client.get(f"{path}/versions/2"))["code"] == "print(2)"
    ok(client.patch(path, json={"keys": {"K": None}}))
    assert ok(client.get(path))["keys"] == []
    assert ok(client.patch(path, json={"code": "if"}))["problem"]["line"] == 1
    for body, where in (
        ({"packages": ["paramiko"]}, "/packages/0"),
        ({"packages": ["git+https://example.com/x==1"]}, "/packages/0"),
        ({"keys": {"a b": "value"}}, "/keys/a b"),
        ({"keys": {"K": "abc"}}, "/keys/K"),
        ({"timeoutMinutes": 100_000}, "/timeoutMinutes"),
    ):
        response = client.patch(path, json=body)
        assert response.status_code == 422, body
        assert response.json()["error"]["details"][0]["path"] == where
    assert client.post("/api/scripts", json={"name": "renamed", "code": ""}).status_code == 409
    ok(client.delete(path), 204)
    assert client.get(path).status_code == 404


def test_a_schedule_runs_it(client_for: ClientFor, service: dict[str, Any], db: Session) -> None:
    settings = {**service, "feature_scheduled_refresh": True}
    client = admin_client(client_for, **settings)
    script = make(client, "import opsis\nopsis.save('t', [{'a': 1}])")
    dataset = fill(client, script, "t")
    ok(client.put(f"/api/scripts/{script}/schedule", json={"cron": "*/15 * * * *"}))
    assert ok(client.get(f"/api/scripts/{script}"))["schedule"]["cron"] == "*/15 * * * *"
    response = client.put(f"/api/datasets/{dataset}/schedule", json={"cron": "0 6 * * *"})
    assert response.status_code == 409 and "script" in response.text
    listed = ok(client.get("/api/schedules"))["schedules"]
    assert [(s["kind"], s["label"]) for s in listed if s["kind"] == "script"] == [
        ("script", "A script")
    ]
    editor, _ = person(client_for, client, "ed@example.test", "editor", **settings)
    assert "script" not in editor.get("/api/schedules").text
    later = datetime.now(UTC) + timedelta(minutes=16)
    assert schedules.tick(db, settings_of(client), later) >= 1
    run_jobs(client)
    job = ok(client.get(f"/api/scripts/{script}/runs"))[0]
    assert (job["status"], job["scheduled"]) == ("succeeded", True)
    assert len(rows_of(client, dataset)) == 1
    ok(client.delete(f"/api/datasets/{dataset}"), 204)
    ok(client.delete(f"/api/scripts/{script}"), 204)
    assert db.scalar(select(Schedule).where(Schedule.kind == "script")) is None


def test_a_slow_script_does_not_hold_up_a_refresh(
    client_for: ClientFor, service: dict[str, Any], db: Session
) -> None:
    client = client_for(**service)
    script = make(client, "import time\nprint('on', flush=True)\ntime.sleep(30)")
    other = csv_dataset(client)
    lane = InlineRunner(settings_of(client))
    lane.start()
    try:
        job = ok(client.post(f"/api/scripts/{script}/runs", json={}), 202)
        path = f"/api/scripts/{script}/runs/{job['id']}"
        while ok(client.get(path))["log"] != "on\n":
            time.sleep(0.1)
        refresh = ok(client.post(f"/api/datasets/{other['id']}/refresh", json={}), 202)
        while ok(client.get(f"/api/jobs/{refresh['id']}"))["status"] in ("queued", "running"):
            time.sleep(0.1)
        assert ok(client.get(f"/api/jobs/{refresh['id']}"))["status"] == "succeeded"
        assert ok(client.get(path))["status"] == "running"
    finally:
        lane.stop()  # as on a restart: the run ends, and says why
    found = ok(client.get(path))
    assert found["status"] == "failed" and "restart" in found["error"]["message"]
    assert not worker.run_one(db, "test", settings_of(client))


def test_a_transform_of_two_tables_is_built_once_after_the_run(
    client_for: ClientFor, service: dict[str, Any], db: Session
) -> None:
    client = client_for(**service)
    script = make(
        client,
        "import opsis\nopsis.save('o', [{'id': 1, 'c': 7}])\nopsis.save('c', [{'id': 7, 'n': 'A'}])",
    )
    fill(client, script, "o", name="orders")
    customers = fill(client, script, "c", name="customers")
    run(client, script)
    sql = "SELECT o.id, c.n FROM orders o JOIN customers c ON c.id = o.c"
    made = client.post("/api/transforms", json={"definition": steps("named", sql)})
    transform = ok(made, 201)["id"]
    run_jobs(client)
    before = db.scalars(select(Job).where(Job.type == "transform.build")).all()
    change(
        client, script,
        "import opsis\nopsis.save('o', [{'id': 1, 'c': 7}])\nopsis.save('c', [{'id': 7, 'n': 'B'}])",
    )  # fmt: skip
    found = run(client, script)
    db.expire_all()
    builds = db.scalars(select(Job).where(Job.type == "transform.build")).all()
    assert len(builds) == len(before) + 1
    assert str({b.chain_id for b in builds} - {b.chain_id for b in before}) == str(
        {uuid.UUID(found["id"])}
    )
    assert rows_of(client, transform) == [{"id": 1, "n": "B"}]
    jobs = ok(client.get(f"/api/jobs?datasetId={customers}"))
    assert [j["type"] for j in jobs] == ["script.run", "script.run"]


def test_a_columns_type_can_be_changed_which_runs_it_from_the_start(
    client_for: ClientFor, service: dict[str, Any]
) -> None:
    client = client_for(**service)
    script = make(
        client,
        """
        import opsis
        opsis.save("t", [{"id": n, "on": f"2026-01-{n:02d}"} for n in range(1, 8)])
        opsis.state["seen"] = opsis.state.get("seen", 0) + 1
        """,
    )
    dataset = fill(client, script, "t", refreshMode="append")
    ok(client.patch(f"/api/datasets/{dataset}", json={"rawKeep": 0}))  # with it, see test_raw_data
    run(client, script)
    report = ok(client.get(f"/api/datasets/{dataset}"))["snapshot"]["report"]
    assert report["suggestions"][0] | {"checked": 7} == {
        "column": "on", "type": "date", "format": None, "checked": 7,
    }  # fmt: skip
    found = client.put(
        f"/api/datasets/{dataset}/columns", json={"overrides": {"on": {"type": "date"}}}
    )
    assert ok(found)["job"]["type"] == "script.run"
    run_jobs(client)
    found = ok(client.get(f"/api/datasets/{dataset}"))
    assert found["snapshot"]["rowCount"] == 7
    assert [c["type"] for c in found["snapshot"]["columns"]] == ["integer", "date"]
    assert ok(client.get(f"/api/scripts/{script}"))["state"] == {"seen": 1}
    run(client, script)  # and the next one adds to it, in the chosen type
    assert ok(client.get(f"/api/datasets/{dataset}"))["snapshot"]["rowCount"] == 14


# ---- the parts ------------------------------------------------------------------------------------


def test_masking() -> None:
    pem = "-----BEGIN KEY-----\nabcdefgh12345678\nxy\n-----END KEY-----"
    mask = Mask(["se/cret&1", "se/cret&1-and-more", pem, "abc"])
    assert mask.text("a se/cret&1-and-more b se/cret&1") == f"a {SHOWN} b {SHOWN}"
    assert mask.text("?k=se%2Fcret%261") == f"?k={SHOWN}"
    assert mask.text("line abcdefgh12345678 xy abc") == f"line {SHOWN} xy abc"
    assert mask.any({"se/cret&1": ["se/cret&1", 5, None]}) == {SHOWN: [SHOWN, 5, None]}


@pytest.fixture
def module(tmp_path: Path) -> Any:
    """The `opsis` that scripts import."""
    found = _module("opsis_for_scripts", "opsis.py")
    found._begin({}, tmp_path)
    return found


def loaded(module: Any, *calls: Any) -> tuple[list[str], list[tuple[Any, ...]]]:
    """What a table holds after these calls of opsis.save(), as it would be loaded."""
    for rows in calls:
        module.save("t", rows)
    module._finish()
    table = loading.look(sorted((module._folder / "tables" / "0").glob("*.parquet")))
    found = pa.Table.from_batches(loading.read(table, Conversion()))
    kinds = [f"{c.type.value}{'(utc)' if c.tz_aware else ''}" for c in table.columns]
    return kinds, [tuple(row.values()) for row in found.to_pylist()]


def test_values_keep_their_types(module: Any) -> None:
    melbourne = timezone(timedelta(hours=11))
    row = {
        "i": 1, "f": 1.5, "b": True, "s": "x", "d": date(2026, 1, 2), "t": datetime(2026, 1, 2, 3),
        "z": datetime(2026, 1, 2, 12, tzinfo=melbourne), "m": Decimal("1.50"), "n": None,
        "j": {"a": [1, float("nan")]}, "l": [1, "é"], "y": b"raw", "nan": float("nan"),
        "big": 2**70, "w": timedelta(hours=30), 5: "five",
    }  # fmt: skip
    kinds, rows = loaded(module, row)
    assert kinds == [
        "integer", "float", "boolean", "string", "date", "timestamp", "timestamp(utc)", "decimal",
        "string", "string", "string", "string", "string", "string", "string", "string",
    ]  # fmt: skip
    assert rows[0] == (
        1, 1.5, True, "x", date(2026, 1, 2), datetime(2026, 1, 2, 3),
        datetime(2026, 1, 2, 1, tzinfo=UTC), Decimal("1.50"), None, '{"a": [1, null]}',
        '[1, "é"]', "raw", None, str(2**70), "30:00:00", "five",
    )  # fmt: skip


@pytest.mark.parametrize(
    ("pages", "kind", "values"),
    [
        ([1, 2.5], "float", [1.0, 2.5]),
        ([2.5, 1], "float", [2.5, 1.0]),
        ([None, 1], "integer", [None, 1]),
        ([1, None, "a"], "string", ["1", None, "a"]),
        ([Decimal("1.5"), 2, Decimal("0.125")], "decimal", ["1.500", "2.000", "0.125"]),
        ([True, 1], "string", ["true", "1"]),
        ([date(2026, 1, 2), datetime(2026, 1, 3, 4)], "timestamp", ["2026-01-02 00:00:00", None]),
        ([[True, 1, None]], "string", ["true", "1", None]),
        ([[1, 2.5, Decimal(3)]], "float", [1.0, 2.5, 3.0]),
    ],
)
def test_one_type_for_all_pages(module: Any, pages: Any, kind: str, values: list[Any]) -> None:
    """Each page on its own (as when pages are far apart), and all of it in one type."""
    calls = [[{"v": v} for v in (page if isinstance(page, list) else [page])] for page in pages]
    for rows in calls:
        module.save("t", rows)
        module._tables["t"]._flush()
    kinds, rows = loaded(module)
    assert kinds == [kind]
    got = [str(v) if isinstance(v, Decimal | datetime) else v for (v,) in rows]
    assert (
        got[: len(values) - (kind == "timestamp")] == values[: len(values) - (kind == "timestamp")]
    )


def test_columns_that_come_and_go(module: Any) -> None:
    kinds, rows = loaded(module, [{"a": 1}], [{"b": "x", "a": 2}], [{"c": 1.5}])
    assert kinds == ["integer", "string", "float"]
    assert rows == [(1, None, None), (2, "x", None), (None, None, 1.5)]
    shared = {"a": 0}
    for n in range(3):  # one dictionary, filled again for each row
        shared["a"] = n
        module.save("same", shared)
    assert module.save("same", pa.table({"a": [7], "A": [8]})) == 1
    module._finish()
    found = loading.look(sorted((module._folder / "tables" / "1").glob("*.parquet")))
    assert ([c.name for c in found.columns], found.rows) == (["a", "A_2"], 4)


def test_a_stored_kind_that_is_not_ours_is_refused(tmp_path: Path) -> None:
    import pyarrow.parquet as pq

    file = tmp_path / "part-00000.parquet"
    pq.write_table(pa.table({"x": pa.array([[1]])}), file)
    with pytest.raises(loading.LoadError, match="does not store"):
        loading.look([file])
    file.write_bytes(b"not parquet")
    with pytest.raises(loading.LoadError, match="cannot be read"):
        loading.look([file])


def test_settings_say_what_is_missing() -> None:
    from opsis.settings import ConfigError

    with pytest.raises(ConfigError) as info:
        make_settings(feature_scripts=True, compose_profiles="render")
    assert "scripts to COMPOSE_PROFILES" in str(info.value)
