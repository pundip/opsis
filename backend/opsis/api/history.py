"""The history of a dataset or transform (v3 L5, ADR-051).

GET  /api/datasets/{id}/history                       for how long versions stay, and each one
PUT  /api/datasets/{id}/history                       change that, or see first what would go
GET  /api/datasets/{id}/history/compare               what differs between two versions
PUT  /api/datasets/{id}/history/{version}             keep a version by hand, or let it go
POST /api/datasets/{id}/history/{version}/restore     bring it back, as a new version

The rows of an earlier version come from POST /api/datasets/{id}/rows, with `version`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from opsis.api.deps import get_db, get_settings, require
from opsis.auth.principal import Permission, Principal
from opsis.db.models import Dataset
from opsis.services import access, datasets, history
from opsis.settings import Settings

router = APIRouter(prefix="/api/datasets/{dataset_id}/history")
edit = require(Permission.DATASETS_EDIT)


def allowed(
    dataset_id: uuid.UUID, db: Session = Depends(get_db), principal: Principal = Depends(edit)
) -> Dataset:
    dataset = datasets.get(db, dataset_id)
    access.require_datasets(db, principal, {dataset.name})
    return dataset


class RulesIn(BaseModel):
    rules: dict[str, int] | None
    dryRun: bool = False


class NameIn(BaseModel):
    name: str | None


@router.get("")
def get_history(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    dataset: Dataset = Depends(allowed),
) -> dict[str, Any]:
    return history.describe(db, settings, dataset)


@router.put("")
def change_history(
    body: RulesIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(edit),
    dataset: Dataset = Depends(allowed),
) -> dict[str, Any]:
    now = datetime.now(UTC)
    return history.change(
        db, settings, principal, dataset, body.rules, now=now, dry_run=body.dryRun
    )


@router.get("/compare")
def compare_versions(
    request: Request,
    before: str,
    after: str,
    key: Annotated[list[str], Query(max_length=20)] = [],  # noqa: B006 - FastAPI copies it
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(edit),
    dataset: Dataset = Depends(allowed),
) -> dict[str, Any]:
    runtime = request.app.state.query_runtime
    return history.compare(db, settings, runtime, principal, dataset, before, after, key)


@router.put("/{version}", status_code=204)
def keep_version(
    version: str,
    body: NameIn,
    db: Session = Depends(get_db),
    principal: Principal = Depends(edit),
    dataset: Dataset = Depends(allowed),
) -> None:
    history.keep(db, principal, dataset, version, body.name)


@router.post("/{version}/restore", status_code=202)
def restore_version(
    version: str,
    db: Session = Depends(get_db),
    principal: Principal = Depends(edit),
    dataset: Dataset = Depends(allowed),
) -> dict[str, Any]:
    return datasets.job_dict(history.request_restore(db, principal, dataset, version))
