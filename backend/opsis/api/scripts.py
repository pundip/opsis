"""REST routes for Python scripts (FEATURE_SCRIPTS, ADR-046).

For admins who are signed in. An access token never gets here: one that leaked must not be
able to run code, nor to read it.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from opsis.api.deps import get_db, get_settings, require, signed_in_person
from opsis.auth.principal import Permission, Principal
from opsis.scripts.runner import ScriptRunner
from opsis.services import datasets, scripts
from opsis.settings import Settings

router = APIRouter(prefix="/api/scripts", dependencies=[Depends(signed_in_person)])
manage = require(Permission.SCRIPTS_MANAGE)

Keys = dict[str, str | None]


class ScriptIn(BaseModel):
    name: str = Field(max_length=200)
    code: str
    packages: list[str] = Field(default_factory=list)
    keys: Keys = Field(default_factory=dict)
    timeoutMinutes: int | None = None


class ScriptPatch(BaseModel):
    """What is left out stays. In `keys`, null removes a key."""

    baseVersion: int | None = None
    name: str | None = Field(default=None, max_length=200)
    code: str | None = None
    packages: list[str] | None = None
    keys: Keys | None = None
    timeoutMinutes: int | None = None
    note: str | None = Field(default=None, max_length=500)


class TestIn(BaseModel):
    scriptId: uuid.UUID | None = None
    code: str
    packages: list[str] = Field(default_factory=list)
    keys: Keys = Field(default_factory=dict)
    # Start with what the last run remembered, as the next one will. Else with nothing.
    goOn: bool = False


class RunIn(BaseModel):
    fromStart: bool = False


class DatasetIn(BaseModel):
    table: str
    name: str
    label: str | None = Field(default=None, max_length=200)
    refreshMode: str = "full"
    primaryKey: list[str] = Field(default_factory=list)


class CronIn(BaseModel):
    cron: str | None = Field(default=None, max_length=100)


def _tests(request: Request) -> scripts.ScriptTests:
    tests: scripts.ScriptTests = request.app.state.script_tests
    return tests


@router.get("")
def list_scripts(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(manage),
) -> list[dict[str, Any]]:
    return scripts.list_scripts(db, settings)


@router.post("", status_code=201)
def create(
    body: ScriptIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    script_id = scripts.create(
        db, settings, actor, name=body.name, code=body.code, packages=body.packages,
        keys=body.keys, minutes=body.timeoutMinutes,
    )  # fmt: skip
    return scripts.detail(db, settings, script_id)


@router.get("/about")
def about(
    settings: Settings = Depends(get_settings), _: Principal = Depends(manage)
) -> dict[str, Any]:
    """Which Python runs scripts, and which packages they have without asking."""
    return {**ScriptRunner(settings).about(), "maxMinutes": settings.script_max_minutes}


@router.post("/tests", status_code=202)
def start_test(
    body: TestIn,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    name = scripts.start_test(
        db, settings, actor, _tests(request), script_id=body.scriptId, code=body.code,
        packages=body.packages, keys=body.keys, go_on=body.goOn,
    )  # fmt: skip
    return {"id": name}


@router.get("/tests/{name}")
def test_status(
    name: str,
    request: Request,
    wait: float = Query(default=0, ge=0, le=10),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(manage),
) -> dict[str, Any]:
    return scripts.test_status(settings, _tests(request), name, wait)


@router.post("/tests/{name}/stop", status_code=202)
def stop_test(
    name: str,
    request: Request,
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(manage),
) -> dict[str, Any]:
    scripts.stop_test(settings, _tests(request), name)
    return {}


@router.get("/{script_id}")
def read(
    script_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(manage),
) -> dict[str, Any]:
    return scripts.detail(db, settings, script_id)


@router.patch("/{script_id}")
def update(
    script_id: uuid.UUID,
    body: ScriptPatch,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    scripts.update(
        db, settings, actor, script_id, base_version=body.baseVersion, name=body.name,
        code=body.code, packages=body.packages, keys=body.keys, minutes=body.timeoutMinutes,
        note=body.note,
    )  # fmt: skip
    return scripts.detail(db, settings, script_id)


@router.delete("/{script_id}", status_code=204)
def delete(
    script_id: uuid.UUID, db: Session = Depends(get_db), actor: Principal = Depends(manage)
) -> None:
    scripts.delete(db, actor, script_id)


@router.get("/{script_id}/versions")
def versions(
    script_id: uuid.UUID, db: Session = Depends(get_db), _: Principal = Depends(manage)
) -> list[dict[str, Any]]:
    return scripts.list_versions(db, script_id)


@router.get("/{script_id}/versions/{number}")
def version(
    script_id: uuid.UUID,
    number: int,
    db: Session = Depends(get_db),
    _: Principal = Depends(manage),
) -> dict[str, Any]:
    return scripts.version_detail(db, script_id, number)


@router.post("/{script_id}/versions/{number}/restore")
def restore(
    script_id: uuid.UUID,
    number: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    scripts.restore(db, settings, actor, script_id, number)
    return scripts.detail(db, settings, script_id)


@router.delete("/{script_id}/state", status_code=204)
def forget_state(
    script_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> None:
    scripts.forget_state(db, settings, actor, script_id)


@router.post("/{script_id}/datasets", status_code=201)
def add_dataset(
    script_id: uuid.UUID,
    body: DatasetIn,
    db: Session = Depends(get_db),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    dataset = scripts.add_dataset(
        db, actor, script_id, table=body.table, name=body.name, label=body.label,
        refresh_mode=body.refreshMode, primary_key=body.primaryKey,
    )  # fmt: skip
    return datasets.detail(db, dataset)


@router.put("/{script_id}/schedule")
def set_schedule(
    script_id: uuid.UUID,
    body: CronIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    return {"schedule": scripts.schedule(db, settings, actor, script_id, body.cron)}


@router.get("/{script_id}/runs")
def runs(
    script_id: uuid.UUID, db: Session = Depends(get_db), _: Principal = Depends(manage)
) -> list[dict[str, Any]]:
    return scripts.list_runs(db, script_id)


@router.post("/{script_id}/runs", status_code=202)
def run(
    script_id: uuid.UUID,
    body: RunIn,
    db: Session = Depends(get_db),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    return scripts.start_run(db, actor, script_id, from_start=body.fromStart)


@router.get("/{script_id}/runs/{job_id}")
def run_detail(
    script_id: uuid.UUID,
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: Principal = Depends(manage),
) -> dict[str, Any]:
    return scripts.run_detail(db, script_id, job_id)


@router.post("/{script_id}/runs/{job_id}/stop", status_code=202)
def stop_run(
    script_id: uuid.UUID,
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    scripts.stop_run(db, actor, script_id, job_id)
    return {}
