"""Python scripts as sources (v3 L1, ADR-046): keeping them, trying them out, running them
as jobs, and loading the tables that they give.

A script is a connection (connector "script") with a row in `scripts`. Its datasets point to
the connection as to any other, with the name of one of its tables as their stream. One run
fills all of them, and they change together or not at all.

Only admins see a script: its code, its log and what it remembers. Its keys are encrypted,
never shown again, and blacked out in everything else that is shown.
"""

from __future__ import annotations

import ast
import logging
import re
import shutil
import threading
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from opsis.auth.principal import Principal
from opsis.connectors.base import ConnectorError, RefreshMode
from opsis.connectors.convert import Conversion
from opsis.db import locks
from opsis.db.models import Connection, Dataset, Job, Script, ScriptRun, ScriptVersion, Snapshot
from opsis.errors import ApiError, JobError
from opsis.jobs import queue
from opsis.scripts import loading
from opsis.scripts.mask import SHORTEST, Mask
from opsis.scripts.runner import ScriptRunner
from opsis.services import audit, connections, crypto, raw_data, schedules
from opsis.settings import Settings
from opsis.storage import raw, snapshots

log = logging.getLogger("opsis.scripts")

CONNECTOR = connections.SCRIPT
RUN_JOB = "script.run"
MAX_CODE = 200_000
MAX_PACKAGES = 30
MAX_KEYS = 50
MAX_KEY = 20_000
DEFAULT_MINUTES = 30
TEST_MINUTES = 5.0
TEST_ROWS = 1_000
FOLLOW_SECONDS = 2.0
KEY_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9._,-]+\])?==[A-Za-z0-9.+!_-]+")
SEE_LOG = "An admin finds more about it on the script's page."


def run_key(script_id: uuid.UUID) -> str:
    return f"script:{script_id}"


# ---- reading -------------------------------------------------------------------------------


def get(db: Session, script_id: uuid.UUID) -> tuple[Connection, Script]:
    connection, script = db.get(Connection, script_id), db.get(Script, script_id)
    if connection is None or script is None:
        raise ApiError(404, "not_found", "Script not found.")
    return connection, script


def _version(db: Session, script_id: uuid.UUID, number: int) -> ScriptVersion:
    found = db.scalar(
        select(ScriptVersion).where(
            ScriptVersion.connection_id == script_id, ScriptVersion.version == number
        )
    )
    if found is None:
        raise ApiError(404, "not_found", "This version of the script does not exist.")
    return found


def _keys(settings: Settings, connection: Connection) -> dict[str, str]:
    return {k: str(v) for k, v in crypto.decrypt(settings, connection.secrets).items()}


def _readable_keys(settings: Settings, connection: Connection) -> dict[str, str] | None:
    """The keys, or None when they were encrypted with another ENCRYPTION_KEY."""
    try:
        return _keys(settings, connection)
    except crypto.SecretsError:
        return None


def syntax_problem(code: str) -> dict[str, Any] | None:
    """Where Python cannot make sense of the code. Nothing of it runs here."""
    try:
        ast.parse(code, "script.py")
    except SyntaxError as exc:
        return {"line": exc.lineno, "message": exc.msg}
    except (ValueError, RecursionError, MemoryError):
        return {"line": None, "message": "This code cannot be read as Python."}
    return None


def _datasets(db: Session, script_id: uuid.UUID) -> list[Dataset]:
    return list(
        db.scalars(select(Dataset).where(Dataset.connection_id == script_id).order_by(Dataset.name))
    )


def _run_dict(job: Job, run: ScriptRun | None) -> dict[str, Any]:
    result = job.result if isinstance(job.result, dict) else {}
    return {
        "id": str(job.id),
        "status": job.status,
        "version": run.version if run else None,
        "fromStart": run.from_start if run else bool(job.payload.get("fromStart")),
        "scheduled": bool(job.payload.get("scheduled")),
        "error": (run.error if run else None)
        or ({"kind": "other", "message": job.error} if job.error else None),
        "stopping": bool(run and run.stop_requested and job.status == "running"),
        "tables": result.get("tables") or [],
        "seconds": result.get("seconds"),
        "createdAt": job.created_at.isoformat(),
        "startedAt": job.started_at.isoformat() if job.started_at else None,
        "finishedAt": job.finished_at.isoformat() if job.finished_at else None,
    }


def _jobs(db: Session, script_id: uuid.UUID, limit: int) -> list[tuple[Job, ScriptRun | None]]:
    rows = db.execute(
        select(Job, ScriptRun)
        .outerjoin(ScriptRun, ScriptRun.job_id == Job.id)
        .where(Job.type == RUN_JOB, Job.dedupe_key == run_key(script_id))
        .order_by(Job.created_at.desc())
        .limit(limit)
    ).all()
    return [(job, run) for job, run in rows]


def list_scripts(db: Session, settings: Settings) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Connection, Script)
        .join(Script, Script.connection_id == Connection.id)
        .order_by(func.lower(Connection.name))
    ).all()
    found = []
    for connection, script in rows:
        last = _jobs(db, connection.id, 1)
        found.append(
            {
                "id": str(connection.id),
                "name": connection.name,
                "version": script.version,
                "datasets": [
                    {"id": str(d.id), "name": d.name, "label": d.label}
                    for d in _datasets(db, connection.id)
                ],
                "schedule": schedules.script_schedule(db, settings, connection.id),
                "lastRun": _run_dict(*last[0]) if last else None,
                "updatedAt": script.updated_at.isoformat(),
            }
        )
    return found


def detail(db: Session, settings: Settings, script_id: uuid.UUID) -> dict[str, Any]:
    connection, script = get(db, script_id)
    version = _version(db, script_id, script.version)
    keys = _readable_keys(settings, connection)
    mask = Mask((keys or {}).values())
    datasets = []
    for dataset in _datasets(db, script_id):
        current = (
            db.get(Snapshot, dataset.current_snapshot_id) if dataset.current_snapshot_id else None
        )
        datasets.append(
            {
                "id": str(dataset.id),
                "name": dataset.name,
                "label": dataset.label,
                "table": dataset.stream,
                "refreshMode": dataset.refresh_mode,
                "primaryKey": dataset.primary_key,
                "rowCount": current.row_count if current else None,
                "emptiedValues": (current.report or {}).get("emptiedValues", 0) if current else 0,
                "loadedAt": current.created_at.isoformat() if current else None,
            }
        )
    last = _jobs(db, script_id, 1)
    return {
        "id": str(script_id),
        "name": connection.name,
        "version": script.version,
        "code": version.code,
        "packages": version.packages,
        "problem": syntax_problem(version.code),
        "timeoutMinutes": script.timeout_minutes,
        "maxMinutes": settings.script_max_minutes,
        "keys": sorted(keys or {}),
        "keysReadable": keys is not None,
        "state": mask.any(script.state) if script.state else None,
        "tables": mask.any(script.tables),
        "datasets": datasets,
        "schedule": schedules.script_schedule(db, settings, script_id),
        "lastRun": _run_dict(*last[0]) if last else None,
        "createdAt": connection.created_at.isoformat(),
        "updatedAt": script.updated_at.isoformat(),
    }


def list_versions(db: Session, script_id: uuid.UUID) -> list[dict[str, Any]]:
    from opsis.db.models import User

    _, script = get(db, script_id)
    rows = db.execute(
        select(ScriptVersion, User.display_name)
        .outerjoin(User, User.id == ScriptVersion.author_id)
        .where(ScriptVersion.connection_id == script_id)
        .order_by(ScriptVersion.version.desc())
    ).all()
    return [
        {
            "version": row.version,
            "current": row.version == script.version,
            "note": row.note,
            "author": name,
            "createdAt": row.created_at.isoformat(),
        }
        for row, name in rows
    ]


def version_detail(db: Session, script_id: uuid.UUID, number: int) -> dict[str, Any]:
    get(db, script_id)
    row = _version(db, script_id, number)
    return {"version": row.version, "code": row.code, "packages": row.packages}


def list_runs(db: Session, script_id: uuid.UUID, limit: int = 30) -> list[dict[str, Any]]:
    get(db, script_id)
    return [_run_dict(job, run) for job, run in _jobs(db, script_id, limit)]


def run_detail(db: Session, script_id: uuid.UUID, job_id: uuid.UUID) -> dict[str, Any]:
    job, run = _job(db, script_id, job_id)
    return {**_run_dict(job, run), "log": run.log if run else ""}


def _job(db: Session, script_id: uuid.UUID, job_id: uuid.UUID) -> tuple[Job, ScriptRun | None]:
    get(db, script_id)
    job = db.get(Job, job_id)
    if job is None or job.type != RUN_JOB or job.payload.get("script_id") != str(script_id):
        raise ApiError(404, "not_found", "Run not found.")
    return job, db.get(ScriptRun, job_id)


# ---- keeping -------------------------------------------------------------------------------


def _check(
    settings: Settings,
    *,
    code: str | None,
    packages: list[str] | None,
    keys: dict[str, str | None] | None,
    minutes: int | None,
) -> None:
    details = []
    if code is not None and len(code) > MAX_CODE:
        details.append({"path": "/code", "message": f"At most {MAX_CODE:,} characters."})
    for index, package in enumerate(packages or []):
        if not PACKAGE.fullmatch(package):
            details.append(
                {
                    "path": f"/packages/{index}",
                    "message": f"Write {package!r} with its exact version, such as "
                    "paramiko==4.0.0.",
                }
            )
    if packages is not None and len(packages) > MAX_PACKAGES:
        details.append({"path": "/packages", "message": f"At most {MAX_PACKAGES} packages."})
    if keys is not None and len(keys) > MAX_KEYS:
        details.append({"path": "/keys", "message": f"At most {MAX_KEYS} keys."})
    for name, value in (keys or {}).items():
        if not KEY_NAME.fullmatch(name):
            details.append(
                {
                    "path": f"/keys/{name}",
                    "message": "Name a key with letters, digits and underscores, such as API_KEY.",
                }
            )
        if value is not None and not SHORTEST <= len(value.strip()) <= MAX_KEY:
            details.append(
                {
                    "path": f"/keys/{name}",
                    "message": f"A key has at least {SHORTEST} characters. Put shorter values, "
                    "which are no secrets, in the code.",
                }
            )
    if minutes is not None and not 1 <= minutes <= settings.script_max_minutes:
        details.append(
            {
                "path": "/timeoutMinutes",
                "message": f"Between 1 and {settings.script_max_minutes} minutes.",
            }
        )
    if details:
        raise ApiError(422, "invalid_script", "The script is not valid.", details)


def _packages(packages: list[str]) -> list[str]:
    return list(dict.fromkeys(p.strip() for p in packages if p.strip()))


def create(
    db: Session,
    settings: Settings,
    actor: Principal,
    *,
    name: str,
    code: str,
    packages: list[str],
    keys: dict[str, str | None],
    minutes: int | None,
) -> uuid.UUID:
    packages = _packages(packages)
    _check(settings, code=code, packages=packages, keys=keys, minutes=minutes)
    connection = Connection(
        name=connections.check_name(db, name, what="script"),
        connector_id=CONNECTOR,
        config={},
        secrets=crypto.encrypt(settings, {k: v for k, v in keys.items() if v is not None}),
        created_by=actor.user_id,
    )
    db.add(connection)
    db.flush()
    db.add(
        Script(
            connection_id=connection.id,
            version=1,
            timeout_minutes=minutes or min(DEFAULT_MINUTES, settings.script_max_minutes),
        )
    )
    db.flush()
    db.add(
        ScriptVersion(
            connection_id=connection.id,
            version=1,
            code=code,
            packages=packages,
            author_id=actor.user_id,
        )
    )
    _record(db, actor, "created", connection, {"packages": packages, "keys": sorted(keys)})
    db.commit()
    return connection.id


def _record(
    db: Session, actor: Principal | None, what: str, connection: Connection, more: dict[str, Any]
) -> None:
    """Into the audit log. Names of keys may go there, and never their values."""
    audit.record(
        db,
        action=f"script.{what}",
        actor=actor,
        target_type="script",
        target_id=str(connection.id),
        detail={"name": connection.name, **more},
    )


def update(
    db: Session,
    settings: Settings,
    actor: Principal,
    script_id: uuid.UUID,
    *,
    base_version: int | None = None,
    name: str | None = None,
    code: str | None = None,
    packages: list[str] | None = None,
    keys: dict[str, str | None] | None = None,
    minutes: int | None = None,
    note: str | None = None,
) -> None:
    """Changes what is given. `keys` adds and replaces keys; None as a value removes one."""
    packages = _packages(packages) if packages is not None else None
    _check(settings, code=code, packages=packages, keys=keys, minutes=minutes)
    get(db, script_id)
    script = db.scalar(select(Script).where(Script.connection_id == script_id).with_for_update())
    connection = db.scalar(select(Connection).where(Connection.id == script_id).with_for_update())
    if script is None or connection is None:
        raise ApiError(404, "not_found", "Script not found.")
    now = _version(db, script_id, script.version)
    new_code = code is not None and code != now.code
    new_packages = packages is not None and packages != now.packages
    if base_version is not None and base_version != script.version and (new_code or new_packages):
        raise ApiError(
            409,
            "version_conflict",
            f"Somebody saved version {script.version} of this script since you opened it. Reload "
            "the page to see it. Copy your changes first.",
        )
    changed: dict[str, Any] = {}
    if name is not None and name.strip() != connection.name:
        changed["before"] = connection.name
        connection.name = connections.check_name(db, name, ignore=script_id, what="script")
    if new_code or new_packages:
        script.version = _next_version(db, script_id)
        db.add(
            ScriptVersion(
                connection_id=script_id,
                version=script.version,
                code=code if code is not None else now.code,
                packages=packages if packages is not None else now.packages,
                note=(note or "").strip()[:500] or None,
                author_id=actor.user_id,
            )
        )
        changed["version"] = script.version
        if new_packages:
            changed["packages"] = packages
    if keys:
        kept: dict[str, str] = dict(_readable_keys(settings, connection) or {})
        for key, value in keys.items():
            if value is None:
                kept.pop(key, None)
            else:
                kept[key] = value.strip()
        if len(kept) > MAX_KEYS:
            raise ApiError(422, "invalid_script", f"A script has at most {MAX_KEYS} keys.")
        connection.secrets = crypto.encrypt(settings, kept)
        changed["keysSet"] = sorted(k for k, v in keys.items() if v is not None)
        changed["keysRemoved"] = sorted(k for k, v in keys.items() if v is None)
    if minutes is not None and minutes != script.timeout_minutes:
        script.timeout_minutes = minutes
        changed["timeoutMinutes"] = minutes
    if changed:
        _record(db, actor, "updated", connection, changed)
    db.commit()


def _next_version(db: Session, script_id: uuid.UUID) -> int:
    newest = db.scalar(
        select(func.max(ScriptVersion.version)).where(ScriptVersion.connection_id == script_id)
    )
    return (newest or 0) + 1


def restore(
    db: Session, settings: Settings, actor: Principal, script_id: uuid.UUID, number: int
) -> None:
    old = version_detail(db, script_id, number)
    update(
        db,
        settings,
        actor,
        script_id,
        code=old["code"],
        packages=old["packages"],
        note=f"Version {number} again",
    )


def delete(db: Session, actor: Principal, script_id: uuid.UUID) -> None:
    connection, _ = get(db, script_id)
    used = [d.name for d in _datasets(db, script_id)]
    if used:
        raise ApiError(
            409, "in_use", f"This script fills {', '.join(used)}. Delete these datasets first."
        )
    if db.scalar(select(Job.id).where(Job.dedupe_key == run_key(script_id), _ACTIVE).limit(1)):
        raise ApiError(409, "running", "This script is running. Stop it first.")
    _record(db, actor, "deleted", connection, {})
    schedules.forget(db, script_id)
    db.delete(connection)
    db.commit()


_ACTIVE = Job.status.in_(queue.ACTIVE)


def forget_state(db: Session, settings: Settings, actor: Principal, script_id: uuid.UUID) -> None:
    """The next run starts with an empty opsis.state."""
    connection, script = get(db, script_id)
    script.state = None
    _record(db, actor, "state_cleared", connection, {})
    db.commit()


def add_dataset(
    db: Session,
    actor: Principal,
    script_id: uuid.UUID,
    *,
    table: str,
    name: str,
    label: str | None,
    refresh_mode: str,
    primary_key: list[str],
    raw_keep: int | None = None,
) -> Dataset:
    """A dataset that holds one table of the script. It is loaded by the next run."""
    from opsis.services import datasets  # avoids an import cycle

    connection, script = get(db, script_id)
    details = datasets.name_problems(db, name)
    table = table.strip()
    if not 1 <= len(table) <= 200:
        details.append({"path": "/table", "message": "Name the table, as in opsis.save()."})
    if refresh_mode not in [m.value for m in RefreshMode]:
        details.append({"path": "/refreshMode", "message": "Choose full, append or merge."})
    columns = [c for t in script.tables if t.get("name") == table for c in t.get("columns") or []]
    if refresh_mode == RefreshMode.MERGE.value:
        primary_key = list(dict.fromkeys(k.strip() for k in primary_key if k.strip()))
        if not primary_key:
            details.append({"path": "/primaryKey", "message": "Choose the columns of the key."})
        elif columns and not set(primary_key) <= set(columns):
            wrong = ", ".join(k for k in primary_key if k not in columns)
            details.append({"path": "/primaryKey", "message": f"The table has no column {wrong}."})
    else:
        primary_key = []
    if details:
        raise ApiError(422, "invalid_dataset", "The dataset settings are not valid.", details)
    dataset = Dataset(
        name=name,
        label=(label or "").strip() or table,
        connection_id=connection.id,
        stream=table,
        refresh_mode=refresh_mode,
        primary_key=primary_key,
        raw_keep=raw_data.default_keep(CONNECTOR, refresh_mode) if raw_keep is None else raw_keep,
        created_by=actor.user_id,
    )
    db.add(dataset)
    db.flush()
    audit.record(
        db,
        action="dataset.created",
        actor=actor,
        target_type="dataset",
        target_id=str(dataset.id),
        detail={"name": name, "stream": table, "mode": refresh_mode, "script": connection.name},
    )
    db.commit()
    return dataset


# ---- trying one out ------------------------------------------------------------------------


@dataclass
class _Test:
    mask: Mask
    person: uuid.UUID | None
    at: float = field(default_factory=time.monotonic)


class ScriptTests:
    """The test runs that this process started, the newest last. They are not kept: one that
    nobody looks at any more ends at its time limit."""

    def __init__(self) -> None:
        self._runs: dict[str, _Test] = {}
        self._lock = threading.Lock()

    def add(self, name: str, mask: Mask, person: uuid.UUID | None) -> None:
        with self._lock:
            now = time.monotonic()
            self._runs = {k: t for k, t in self._runs.items() if now - t.at < 3600}
            self._runs[name] = _Test(mask, person)

    def newest_is_of(self, person: uuid.UUID | None) -> bool:
        """Whether a test that still runs may be ended for a new one: only one's own."""
        with self._lock:
            return bool(self._runs) and list(self._runs.values())[-1].person == person

    def mask(self, name: str) -> Mask:
        with self._lock:
            found = self._runs.get(name)
        if found is None:
            raise ApiError(404, "not_found", "This test is no longer there. Start it again.")
        return found.mask


def start_test(
    db: Session,
    settings: Settings,
    actor: Principal,
    tests: ScriptTests,
    *,
    script_id: uuid.UUID | None,
    code: str,
    packages: list[str],
    keys: dict[str, str | None],
    go_on: bool,
) -> str:
    """Runs the code as it is on the screen, and loads nothing. Keys that are typed but not
    saved count; the others are the saved ones."""
    packages = _packages(packages)
    _check(settings, code=code, packages=packages, keys=keys, minutes=None)
    saved: dict[str, str] = {}
    state: dict[str, Any] = {}
    if script_id is not None:
        connection, script = get(db, script_id)
        saved = _readable_keys(settings, connection) or {}
        if go_on:
            state = dict(script.state or {})
        _record(db, actor, "tested", connection, {})
    else:
        audit.record(db, action="script.tested", actor=actor, target_type="script")
    for key, value in keys.items():
        if value is None:
            saved.pop(key, None)
        else:
            saved[key] = value.strip()
    db.commit()
    name = ScriptRunner(settings).start(
        code=code,
        packages=packages,
        secrets=saved,
        state=state,
        minutes=min(TEST_MINUTES, settings.script_max_minutes),
        testing=True,
        replace=tests.newest_is_of(actor.user_id),
    )
    tests.add(name, Mask(saved.values()), actor.user_id)
    return name


def test_status(
    settings: Settings, tests: ScriptTests, name: str, wait: float = 0
) -> dict[str, Any]:
    """How a test is going, and at its end the first rows of each table."""
    mask = tests.mask(name)
    runner = ScriptRunner(settings)
    found = runner.status(name, wait)
    answer: dict[str, Any] = {
        "id": name,
        "status": str(found.get("status")),
        "log": mask.text(str(found.get("log") or "")),
        "seconds": found.get("seconds"),
        "error": _error(found.get("error"), mask),
        "ended": None,
        "tables": [],
        "state": None,
    }
    result = found.get("result")
    if answer["status"] != "done" or not isinstance(result, dict):
        return answer
    answer["ended"] = _error(result.get("ended"), mask)
    answer["state"] = mask.any(_plain(result.get("state"))) or None
    folder = settings.data_dir / "incoming" / f"test-{uuid.uuid4()}"
    try:
        for table in _tables(result):
            answer["tables"].append(_sample(runner, name, table, folder, mask))
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return answer


test_status.__test__ = False  # type: ignore[attr-defined]  # not one of pytest's


def _sample(
    runner: ScriptRunner, name: str, table: _Table, folder: Path, mask: Mask
) -> dict[str, Any]:
    described: dict[str, Any] = {
        "name": mask.text(table.name),
        "rows": table.rows,
        "columns": [],
        "sample": [],
        "problem": None,
    }
    try:
        files = runner.fetch(name, table.index, table.parts, folder / str(table.index))
        found = loading.look(files)
        columns = []
        for c in found.columns:
            zone = {"tz": "UTC"} if c.tz_aware else {}
            columns.append({"name": mask.text(c.name), "type": c.type.value, **zone})
        rows: list[list[Any]] = []
        for batch in loading.read(found, Conversion()):
            values = [column.to_pylist() for column in batch.columns]
            for index in range(min(batch.num_rows, TEST_ROWS - len(rows))):
                rows.append([mask.any(snapshots._jsonable(column[index])) for column in values])
            if len(rows) >= TEST_ROWS:
                break
        return {**described, "columns": columns, "sample": rows}
    except (loading.LoadError, pa.ArrowException) as exc:
        return {**described, "problem": mask.text(str(exc))}


def stop_test(settings: Settings, tests: ScriptTests, name: str) -> None:
    tests.mask(name)
    ScriptRunner(settings).stop(name)


# ---- running one ---------------------------------------------------------------------------


def request_run(
    db: Session,
    connection: Connection,
    actor: Principal | None,
    *,
    from_start: bool = False,
    scheduled: bool = False,
) -> Job:
    """Queue a run. A script has at most one that waits or runs. From the start means with an
    empty opsis.state, and every table replaced."""
    payload: dict[str, Any] = {
        "script_id": str(connection.id),
        "script": connection.name,
        "dataset_ids": [str(d.id) for d in _datasets(db, connection.id)],
    }
    if from_start:
        payload["fromStart"] = True
    if scheduled:
        payload["scheduled"] = True
    job = queue.enqueue(
        db,
        RUN_JOB,
        payload,
        dedupe_key=run_key(connection.id),
        created_by=actor.user_id if actor else None,
    )
    if from_start and job.status == "queued" and not job.payload.get("fromStart"):
        job.payload = {**job.payload, "fromStart": True}  # one was waiting already
        db.commit()
    return job


def start_run(
    db: Session, actor: Principal, script_id: uuid.UUID, *, from_start: bool
) -> dict[str, Any]:
    connection, _ = get(db, script_id)
    job = request_run(db, connection, actor, from_start=from_start)
    _record(db, actor, "run", connection, {"fromStart": from_start} if from_start else {})
    db.commit()
    return _run_dict(job, db.get(ScriptRun, job.id))


def stop_run(db: Session, actor: Principal, script_id: uuid.UUID, job_id: uuid.UUID) -> None:
    job, run = _job(db, script_id, job_id)
    if job.status not in queue.ACTIVE:
        raise ApiError(409, "finished", "This run has ended already.")
    connection, _ = get(db, script_id)
    if run is None:  # still waiting
        run = ScriptRun(job_id=job.id, connection_id=script_id, version=0)
        db.add(run)
    run.stop_requested = True
    _record(db, actor, "stopped", connection, {})
    db.commit()


@dataclass(frozen=True)
class _Table:
    """A table as a run describes it, checked."""

    index: int
    name: str
    rows: int
    parts: int
    columns: list[str]


def _tables(result: dict[str, Any]) -> list[_Table]:
    found = []
    for index, table in enumerate(result.get("tables") or []):
        try:
            rows, parts = int(table["rows"]), int(table["parts"])
            name, columns = str(table["name"]), [str(c) for c in table.get("columns") or []]
        except (KeyError, TypeError, ValueError):
            raise JobError("The script's tables could not be read.") from None
        if not 0 <= parts <= 100_000 or rows < 0 or len(name) > 200:
            raise JobError("The script's tables could not be read.")
        found.append(_Table(index, _plain(name), rows, parts, _plain(columns[:2_000])))
    return found


def _plain(value: Any) -> Any:
    """JSON that Postgres takes: without zero characters and broken Unicode."""
    if isinstance(value, str):
        return value.replace("\0", "").encode("utf-8", "replace").decode()
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {_plain(str(key)): _plain(item) for key, item in value.items()}
    return value


def _error(found: Any, mask: Mask) -> dict[str, Any] | None:
    """Why a run ended, as the service says it."""
    if not isinstance(found, dict):
        return None
    line = found.get("line")
    return {
        "kind": str(found.get("kind") or "internal")[:30],
        "type": mask.text(_plain(str(found.get("type") or ""))[:200]) or None,
        "message": mask.text(_plain(str(found.get("message") or ""))[:4000]),
        "line": line if isinstance(line, int) else None,
    }


def _for_everybody(error: dict[str, Any]) -> str:
    """The same for the Jobs page, where people read it who may not see the script."""
    kind, line = error["kind"], error["line"]
    if kind == "script":
        where = f" in line {line}" if line else ""
        return f"The script stopped with an error{where} ({error['type']}). {SEE_LOG}"
    if kind == "reach":
        return f"The script was not run, because it could have reached Opsis itself. {SEE_LOG}"
    if kind == "packages":
        return f"The script's packages could not be installed. {SEE_LOG}"
    if kind == "stopped":
        return "An admin stopped the script. Nothing was loaded."
    if kind in ("time", "memory", "disk", "ended"):
        return f"The script was ended. {error['message']} Nothing was loaded."
    return f"The script could not be run. {SEE_LOG}"


class _Interrupted(JobError):
    pass


def run_script(db: Session, job: Job, settings: Settings) -> dict[str, Any]:
    """The job: runs the script, and loads its tables into their datasets."""
    started = time.monotonic()
    if not settings.feature_scripts:
        raise JobError("Scripts are switched off (FEATURE_SCRIPTS).")
    script_id = uuid.UUID(str(job.payload["script_id"]))
    connection, script = db.get(Connection, script_id), db.get(Script, script_id)
    if connection is None or script is None:
        raise JobError("The script no longer exists.")
    version = _version(db, script_id, script.version)
    datasets = _datasets(db, script_id)
    try:
        keys = _keys(settings, connection)
    except crypto.SecretsError as exc:
        raise JobError(str(exc)) from None
    # A table that is only added to, and has nothing yet, needs all rows, not the newest.
    # So does one whose settings changed.
    from_start = bool(job.payload.get("fromStart")) or any(
        d.full_next or (d.refresh_mode != RefreshMode.FULL.value and d.current_snapshot_id is None)
        for d in datasets
    )
    run = db.get(ScriptRun, job.id) or ScriptRun(job_id=job.id, connection_id=script_id, version=0)
    run.version, run.from_start = version.version, from_start
    db.add(run)
    job.payload = {**job.payload, "dataset_ids": [str(d.id) for d in datasets]}
    state = {} if from_start else dict(script.state or {})
    minutes = script.timeout_minutes
    code, packages = version.code, list(version.packages)
    stopped = run.stop_requested
    db.commit()  # no transaction is open while it runs
    if stopped:  # while it waited
        raise JobError("An admin stopped the script. Nothing was loaded.")

    mask = Mask(keys.values())
    runner = ScriptRunner(settings)
    name = None
    try:
        name = runner.start(
            code=code, packages=packages, secrets=keys, state=state, minutes=minutes, testing=False
        )
        found = _follow(db, runner, name, job.id, mask)
        replaced = found.get("replacedKeys")
        if isinstance(replaced, dict) and replaced:
            mask = Mask([*keys.values(), *map(str, replaced.values())])
            _replace_keys(db, settings, script_id, replaced)
        _write_log(db, job.id, mask.text(_plain(str(found.get("log") or ""))))
        error, result = _error(found.get("error"), mask), found.get("result")
        if error is not None or not isinstance(result, dict):
            error = error or {"kind": "internal", "type": None, "message": "", "line": None}
            _write_error(db, job.id, error)
            raise JobError(_for_everybody(error))
        try:
            return _load(
                db, settings, job, script_id, datasets, runner, name, result,
                from_start=from_start, started=started,
            )  # fmt: skip
        except JobError as exc:
            db.rollback()
            _write_error(db, job.id, {"kind": "load", "message": mask.text(str(exc))})
            raise
    except ApiError as exc:
        db.rollback()
        _write_error(db, job.id, {"kind": "service", "message": mask.text(exc.message)})
        raise JobError(exc.message) from None
    finally:
        if name is not None:
            runner.forget(name)


def _follow(
    db: Session, runner: ScriptRunner, name: str, job_id: uuid.UUID, mask: Mask
) -> dict[str, Any]:
    """Waits for the end, and keeps the log up to date for whoever watches."""
    from opsis.jobs import worker

    shown, asked_to_stop = "", False
    while True:
        found = runner.status(name, wait=FOLLOW_SECONDS)
        if found.get("status") == "done":
            return found
        said = mask.text(_plain(str(found.get("log") or "")))
        if said != shown:
            shown = said
            _write_log(db, job_id, said)
        wanted = db.scalar(select(ScriptRun.stop_requested).where(ScriptRun.job_id == job_id))
        db.commit()
        if worker.stopping():
            raise _Interrupted("Interrupted by a restart. Run it again.")
        if wanted and not asked_to_stop:
            asked_to_stop = True
            runner.stop(name)


def _write_log(db: Session, job_id: uuid.UUID, text: str) -> None:
    run = db.get(ScriptRun, job_id)
    if run is not None and run.log != text:
        run.log = text
        db.commit()


def _write_error(db: Session, job_id: uuid.UUID, error: dict[str, Any]) -> None:
    run = db.get(ScriptRun, job_id)
    if run is not None:
        run.error = error
        db.commit()


def _replace_keys(
    db: Session, settings: Settings, script_id: uuid.UUID, replaced: dict[str, Any]
) -> None:
    """Keys that the script replaced, for an API that hands out a new one each time. They are
    kept even when the run fails later on, as the old ones may be void by now."""
    connection = db.scalar(select(Connection).where(Connection.id == script_id).with_for_update())
    if connection is None:
        return
    kept = _keys(settings, connection)
    known = {k: str(v) for k, v in replaced.items() if k in kept and len(str(v)) <= MAX_KEY}
    connection.secrets = crypto.encrypt(settings, {**kept, **known})
    _record(db, None, "keys_replaced", connection, {"keys": sorted(known)})
    db.commit()


@dataclass
class _Built:
    dataset: Dataset
    entry: dict[str, Any]
    before: tuple[Any, ...]  # the snapshot and the settings that the new one was built with
    snapshot: snapshots.BuiltSnapshot
    report: dict[str, Any]
    mode: RefreshMode
    kept: raw.Kept | None = None  # the files that the script wrote, as raw data


def _load(
    db: Session,
    settings: Settings,
    job: Job,
    script_id: uuid.UUID,
    datasets: Sequence[Dataset],
    runner: ScriptRunner,
    name: str,
    result: dict[str, Any],
    *,
    from_start: bool,
    started: float,
) -> dict[str, Any]:
    """Every table into its datasets. All are built before the first one changes, and they
    change in one transaction (which the job runner commits)."""
    tables = {t.name: t for t in _tables(result)}
    folder = settings.data_dir / "incoming" / str(job.id)
    fetched: dict[int, list[Path]] = {}
    built: list[_Built] = []
    entries: list[dict[str, Any]] = []
    try:
        for dataset in datasets:
            entry: dict[str, Any] = {
                "table": dataset.stream, "dataset": dataset.name, "datasetId": str(dataset.id),
            }  # fmt: skip
            entries.append(entry)
            table = tables.get(dataset.stream)
            if table is None:
                entry["note"] = "missing"  # this run did not mention it: it stays as it was
                continue
            if table.index not in fetched:
                files = runner.fetch(name, table.index, table.parts, folder / str(table.index))
                fetched[table.index] = files
            entry["given"] = table.rows
            mode = RefreshMode.FULL if from_start else RefreshMode(dataset.refresh_mode)
            try:
                done = _build(settings, dataset, fetched[table.index], mode)
            except (loading.LoadError, snapshots.SnapshotError, ConnectorError) as exc:
                raise JobError(f"The table {dataset.stream} could not be loaded. {exc}") from None
            if done is None:
                entry["note"] = "unchanged"  # nothing to add
                continue
            before = (dataset.current_snapshot_id, dataset.how_loaded)
            item = _Built(dataset, entry, before, *done)
            built.append(item)
            writer = raw_data.writer_for(db, settings, dataset, item.mode)
            if writer is not None:
                writer.keep_parts(fetched[table.index], table.rows)
                item.kept = writer.finish()
        locks.before_swap(db)
        for item in built:
            _swap(db, settings, job, item)
        script = db.scalar(
            select(Script).where(Script.connection_id == script_id).with_for_update()
        )
        if script is None:
            raise JobError("The script was deleted while it ran.")
        script.state = _plain(result.get("state")) or None
        if tables:
            script.tables = [
                {"name": t.name, "rows": t.rows, "columns": t.columns} for t in tables.values()
            ]
        db.flush()
    except BaseException:
        for item in built:
            snapshots.remove_snapshot(settings, item.dataset.id, item.snapshot.snapshot_id)
            if item.kept is not None:
                raw.remove_load(settings, item.dataset.id, item.kept.load_id)
        raise
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    others = [t for t in tables.values() if t.name not in {d.stream for d in datasets}]
    return {
        "tables": entries,
        "others": [{"table": t.name, "given": t.rows} for t in others],
        "seconds": round(time.monotonic() - started, 2),
    }


def _build(
    settings: Settings, dataset: Dataset, files: list[Path], mode: RefreshMode
) -> tuple[snapshots.BuiltSnapshot, dict[str, Any], RefreshMode] | None:
    """A new snapshot of the dataset with these rows. None when there is nothing to do."""
    previous, stored = None, None
    if dataset.current_snapshot_id is not None:
        previous = snapshots.snapshot_dir(settings, dataset.id, dataset.current_snapshot_id)
        have = snapshots.parts(previous)
        stored = pq.read_schema(have[0]) if have else None
    if stored is None:
        mode = RefreshMode.FULL
    conversion = Conversion(table=dataset.stream)
    overrides = dict(dataset.column_overrides or {})
    table = loading.look(files)
    wider = None
    key = tuple(dataset.primary_key) if dataset.refresh_mode == RefreshMode.MERGE.value else ()
    if not table.columns or (table.rows == 0 and mode != RefreshMode.FULL):
        # Saved without a single row: the table is empty now, or nothing is added to it.
        if mode != RefreshMode.FULL or stored is None:
            return None
        batches = iter([pa.RecordBatch.from_pylist([], schema=stored)])
    else:
        missing = [k for k in key if k not in {c.name for c in table.columns}]
        if missing:
            raise loading.LoadError(f"It has no column {', '.join(missing)}, which is its key.")
        batches = conversion.shape(loading.read(table, conversion), overrides)
        if mode != RefreshMode.FULL:
            assert previous is not None and stored is not None
            whole = loading.grow(snapshots.parts(previous), table, overrides)
            batches = loading.fit(batches, whole, conversion)
            if whole.schema.types != stored.types or whole.schema.names != stored.names:
                # The rows that are there already, in wider types or with new, empty columns.
                old = loading.read(whole, Conversion())
                wider = snapshots.build_snapshot(
                    settings, dataset.id, old, mode=RefreshMode.FULL, previous=None
                )
                previous = snapshots.snapshot_dir(settings, dataset.id, wider.snapshot_id)
    try:
        built = snapshots.build_snapshot(
            settings,
            dataset.id,
            batches,
            mode=mode,
            previous=previous,
            primary_key=key,
            one_per_key=bool(key),
        )
    finally:
        if wider is not None:
            snapshots.remove_snapshot(settings, dataset.id, wider.snapshot_id)
    return built, conversion.report(), mode


def _swap(db: Session, settings: Settings, job: Job, item: _Built) -> None:
    dataset_id, name = item.dataset.id, item.dataset.name
    locked = db.scalar(
        select(Dataset)
        .where(Dataset.id == dataset_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        item.entry["note"] = "deleted"
        snapshots.remove_dataset(settings, dataset_id)
        raw.remove_dataset(settings, dataset_id)
        return
    # It may have been made again from its raw data while the script ran.
    if (locked.current_snapshot_id, locked.how_loaded) != item.before:
        raise JobError(
            f"The dataset {name} changed while the script ran, so nothing was loaded. Run it again."
        )
    built = item.snapshot
    if item.mode == RefreshMode.FULL:
        locked.full_next = False
    if item.kept is not None:
        starts = item.mode == RefreshMode.FULL
        raw_data.record(db, job, locked, item.kept, built, starts=starts)
    db.add(
        Snapshot(
            id=built.snapshot_id,
            dataset_id=locked.id,
            row_count=built.row_count,
            size_bytes=built.size_bytes,
            columns=built.columns,
            report=item.report,
            mode=item.mode.value,
            job_id=job.id,
        )
    )
    locked.current_snapshot_id = built.snapshot_id
    item.entry |= {
        "snapshotId": str(built.snapshot_id),
        "rowCount": built.row_count,
        "sizeBytes": built.size_bytes,
        "mode": item.mode.value,
        "emptiedValues": item.report["emptiedValues"],
    }


def after_run(db: Session, job: Job, settings: Settings) -> None:
    """Old snapshots go, and the transforms that read a changed table are built again."""
    from opsis.services import refresh, transforms

    for entry in (job.result or {}).get("tables") or []:
        if entry.get("snapshotId"):
            refresh.prune(db, uuid.UUID(entry["datasetId"]), settings)
    transforms.continue_chain(db, job, settings, succeeded=True)


def schedule(
    db: Session, settings: Settings, actor: Principal, script_id: uuid.UUID, cron: str | None
) -> dict[str, Any] | None:
    connection, _ = get(db, script_id)
    found = schedules.set_script(db, settings, actor, script_id, cron)
    _record(db, actor, "schedule_changed", connection, {"cron": found["cron"] if found else None})
    db.commit()
    return found


def names_of(db: Session, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
    rows = db.execute(
        select(Connection.id, Connection.name).where(
            Connection.id.in_(ids), Connection.connector_id == CONNECTOR
        )
    )
    return {row.id: row.name for row in rows}
