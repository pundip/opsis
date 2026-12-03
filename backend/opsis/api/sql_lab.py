"""REST routes for SQL Lab (BUILD_BRIEF_V2 4.3). Registered only when FEATURE_SQL_LAB
is on (main.register_feature_routers), for editors and admins.

Routers only translate HTTP to service calls. All rules live in opsis.services.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from opsis.api.deps import get_db, get_settings, require
from opsis.auth.principal import Permission, Principal
from opsis.services import sql_lab, transforms
from opsis.settings import Settings
from opsis.transforms import gates

router = APIRouter(prefix="/api/sql-lab")

edit = require(Permission.DATASETS_EDIT)
run_only = require(Permission.DATASETS_EDIT, read_only=True)


class RunIn(BaseModel):
    sql: str = Field(min_length=1, max_length=gates.MAX_LENGTH)
    limit: int | None = Field(default=None, ge=1)
    previewAs: dict[str, Any] | None = None


class SaveIn(BaseModel):
    name: str = Field(min_length=1, max_length=63)
    label: str | None = Field(default=None, max_length=200)
    sql: str = Field(min_length=1, max_length=gates.MAX_LENGTH)


@router.post("/run")
def run_query(
    body: RunIn,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(run_only),
) -> dict[str, Any]:
    """Run one read-only query as the caller (their row-level security and access
    lists), at most SQL_LAB_MAX_ROWS rows. Kept in their history."""
    return sql_lab.run(
        db,
        settings,
        request.app.state.query_runtime,
        principal,
        body.sql,
        limit=body.limit,
        preview_as=body.previewAs,
    )


@router.get("/schema")
def get_schema(
    db: Session = Depends(get_db), principal: Principal = Depends(edit)
) -> list[dict[str, Any]]:
    """The datasets and transforms the caller may query, with their columns."""
    return sql_lab.schema(db, principal)


@router.get("/history")
def get_history(
    db: Session = Depends(get_db), principal: Principal = Depends(edit)
) -> list[dict[str, Any]]:
    return sql_lab.history(db, principal)


@router.delete("/history", status_code=204)
def clear_history(db: Session = Depends(get_db), principal: Principal = Depends(edit)) -> None:
    sql_lab.forget(db, principal, None)


@router.delete("/history/{entry_id}", status_code=204)
def forget_entry(
    entry_id: uuid.UUID, db: Session = Depends(get_db), principal: Principal = Depends(edit)
) -> None:
    sql_lab.forget(db, principal, entry_id)


@router.post("/save", status_code=201)
def save_as_transform(
    body: SaveIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(edit),
) -> dict[str, Any]:
    """A new transform whose one step is this query."""
    dataset, next_ = sql_lab.save_as_transform(
        db, settings, actor, name=body.name, sql=body.sql, label=body.label
    )
    found = transforms.detail(db, settings, actor, dataset)
    found["next"] = next_
    return found
