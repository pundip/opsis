"""REST routes for transforms (BUILD_BRIEF_V2 4.2), the Table view (4.1) and lineage.

Routers only translate HTTP to service calls. All rules live in opsis.services.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from opsis.api.deps import get_db, get_settings, require
from opsis.auth.principal import Permission, Principal
from opsis.db.models import Dataset
from opsis.errors import ApiError
from opsis.services import access, datasets, table_view, transforms
from opsis.settings import Settings
from opsis.transforms import gates

router = APIRouter(prefix="/api")

edit = require(Permission.DATASETS_EDIT)
look = require(Permission.DATASETS_EDIT, read_only=True)


def _transform(db: Session, transform_id: uuid.UUID, principal: Principal) -> Dataset:
    """A transform, if the caller may use it (R6)."""
    dataset = transforms.get(db, transform_id)
    access.require_datasets(db, principal, {dataset.name})
    return dataset


def _dataset(db: Session, dataset_id: uuid.UUID, principal: Principal) -> Dataset:
    dataset = datasets.get(db, dataset_id)
    access.require_datasets(db, principal, {dataset.name})
    return dataset


def _saved(
    db: Session, settings: Settings, principal: Principal, dataset: Dataset, next_: dict[str, Any]
) -> dict[str, Any]:
    found = transforms.detail(db, settings, principal, dataset)
    found["next"] = next_
    return found


# ---- transforms ----------------------------------------------------------------------


class TransformIn(BaseModel):
    definition: dict[str, Any]
    message: str | None = Field(default=None, max_length=500)


class TransformPut(TransformIn):
    baseVersion: int


class PreviewIn(BaseModel):
    definition: dict[str, Any]
    stepId: str | None = None
    limit: int = Field(default=100, ge=1, le=100)


class CheckIn(BaseModel):
    definition: dict[str, Any]
    transformId: uuid.UUID | None = None


class WaiverIn(BaseModel):
    waived: bool


class QuickStepIn(BaseModel):
    # The columns of the step the action reads (name, type), as the grid shows them.
    columns: list[dict[str, str]] = Field(min_length=1, max_length=2000)
    action: dict[str, Any]
    stepIds: list[str] = Field(default_factory=list, max_length=200)


@router.get("/transforms")
def list_transforms(
    db: Session = Depends(get_db), principal: Principal = Depends(edit)
) -> list[dict[str, Any]]:
    blocked = access.blocked_datasets(db, principal)
    return [
        d
        for d in datasets.list_datasets(db)
        if d["kind"] == "transform" and d["name"] not in blocked
    ]


@router.post("/transforms", status_code=201)
def create_transform(
    body: TransformIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(edit),
) -> dict[str, Any]:
    dataset, next_ = transforms.save(db, settings, actor, body.definition, message=body.message)
    return _saved(db, settings, actor, dataset, next_)


@router.post("/transforms/check")
def check_transform(
    body: CheckIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(look),
) -> dict[str, Any]:
    """What saving this definition would refuse, without saving it."""
    dataset = _transform(db, body.transformId, principal) if body.transformId else None
    try:
        checked = transforms.validate(db, settings, principal, body.definition, dataset=dataset)
    except ApiError as exc:
        return {"ok": False, "code": exc.code, "message": exc.message, "problems": exc.details}
    return {
        "ok": True,
        "inputs": list(gates.base_names(checked.inputs)),
        "warnings": [p.as_problem(checked.definition.mode) for p in checked.warnings],
    }


@router.post("/transforms/preview")
def preview_transform(
    body: PreviewIn,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(look),
) -> dict[str, Any]:
    """The first rows of one step of a definition (saved or not), as the caller may see
    them, and how many rows it returns."""
    return transforms.preview_step(
        db,
        settings,
        request.app.state.query_runtime,
        principal,
        body.definition,
        body.stepId,
        limit=body.limit,
    )


@router.post("/transforms/quick-step")
def quick_step(body: QuickStepIn, _: Principal = Depends(look)) -> dict[str, Any]:
    """The step a Table view quick action writes (its SQL reads `prev`)."""
    columns: dict[str, str] = {}
    for item in body.columns:
        name, kind = item.get("name"), item.get("type")
        if not name or not kind:
            raise ApiError(
                422,
                "invalid_request",
                "Each column needs a name and a type.",
                [{"path": "/columns", "message": "Give {name, type} for each column."}],
            )
        columns[name] = kind
    return table_view.quick_step(columns, body.action, body.stepIds)


@router.get("/transforms/{transform_id}")
def get_transform(
    transform_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(edit),
) -> dict[str, Any]:
    return transforms.detail(db, settings, principal, _transform(db, transform_id, principal))


@router.put("/transforms/{transform_id}")
def save_transform(
    transform_id: uuid.UUID,
    body: TransformPut,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(edit),
) -> dict[str, Any]:
    dataset, next_ = transforms.save(
        db,
        settings,
        actor,
        body.definition,
        dataset=_transform(db, transform_id, actor),
        base_version=body.baseVersion,
        message=body.message,
    )
    return _saved(db, settings, actor, dataset, next_)


@router.delete("/transforms/{transform_id}", status_code=204)
def delete_transform(
    transform_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(edit),
) -> None:
    datasets.delete(db, settings, actor, _transform(db, transform_id, actor))


@router.post("/transforms/{transform_id}/build", status_code=202)
def build_transform(
    transform_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(edit),
) -> dict[str, Any]:
    """Check that the newest version binds, then queue its build."""
    return transforms.check_and_build(db, settings, actor, _transform(db, transform_id, actor))


@router.get("/transforms/{transform_id}/versions")
def list_versions(
    transform_id: uuid.UUID, db: Session = Depends(get_db), principal: Principal = Depends(edit)
) -> list[dict[str, Any]]:
    return transforms.list_versions(db, _transform(db, transform_id, principal))


@router.get("/transforms/{transform_id}/versions/{number}")
def get_version(
    transform_id: uuid.UUID,
    number: int,
    db: Session = Depends(get_db),
    principal: Principal = Depends(edit),
) -> dict[str, Any]:
    return transforms.get_version(db, _transform(db, transform_id, principal), number)


@router.get("/transforms/{transform_id}/diff")
def diff_versions(
    transform_id: uuid.UUID,
    from_: int = Query(alias="from"),
    to: int | None = None,
    db: Session = Depends(get_db),
    principal: Principal = Depends(edit),
) -> dict[str, Any]:
    dataset = _transform(db, transform_id, principal)
    return transforms.diff(db, dataset, from_, to or int(dataset.transform_version or 1))


@router.post("/transforms/{transform_id}/versions/{number}/restore")
def restore_version(
    transform_id: uuid.UUID,
    number: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(edit),
) -> dict[str, Any]:
    dataset, next_ = transforms.restore(
        db, settings, actor, _transform(db, transform_id, actor), number
    )
    return _saved(db, settings, actor, dataset, next_)


@router.put("/transforms/{transform_id}/inheritance")
def set_inheritance(
    transform_id: uuid.UUID,
    body: WaiverIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(edit),
) -> dict[str, Any]:
    """An admin lets everyone who may use the transform use it, whatever its restricted
    inputs' lists say (R6), or takes that back."""
    dataset = _transform(db, transform_id, actor)
    access.set_inheritance_waiver(db, actor, dataset, body.waived)
    return transforms.detail(db, settings, actor, dataset)


# ---- lineage -------------------------------------------------------------------------


@router.get("/lineage")
def get_lineage(
    db: Session = Depends(get_db), principal: Principal = Depends(edit)
) -> dict[str, Any]:
    return transforms.lineage(db, principal)


@router.get("/lineage/{name}")
def get_lineage_of(
    name: str, db: Session = Depends(get_db), principal: Principal = Depends(edit)
) -> dict[str, Any]:
    return transforms.lineage_of(db, principal, name)


# ---- the Table view ------------------------------------------------------------------


class RowsIn(BaseModel):
    offset: int = Field(default=0, ge=0, le=table_view.MAX_OFFSET)
    limit: int = Field(default=100, ge=1, le=table_view.MAX_PAGE)
    sort: list[dict[str, Any]] = Field(default_factory=list, max_length=10)
    filters: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    search: str | None = Field(default=None, max_length=200)
    version: str | None = None  # an earlier version of the table (services/history.py)


@router.post("/datasets/{dataset_id}/rows")
def dataset_rows(
    dataset_id: uuid.UUID,
    body: RowsIn,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(look),
) -> dict[str, Any]:
    """A page of the caller's rows of a dataset or transform, sorted, filtered and
    searched, and how many rows match."""
    return table_view.rows(
        db,
        settings,
        request.app.state.query_runtime,
        principal,
        _dataset(db, dataset_id, principal),
        offset=body.offset,
        limit=body.limit,
        sort=body.sort,
        filters=body.filters,
        search=body.search,
        version=body.version,
    )


@router.get("/datasets/{dataset_id}/profile/{column}")
def column_profile(
    dataset_id: uuid.UUID,
    column: str,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(edit),
) -> dict[str, Any]:
    """One column over the caller's rows: nulls, distinct values, range, most common
    values, a distribution and the last refresh's data quality notes."""
    return table_view.profile(
        db,
        settings,
        request.app.state.query_runtime,
        principal,
        _dataset(db, dataset_id, principal),
        column,
    )
