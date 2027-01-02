"""Routes for dashboards as files (ADR-044), and the admin's controls for them."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from opsis.api.deps import get_db, get_settings, require, signed_in_person
from opsis.auth.principal import Permission, Principal
from opsis.exports.plan import Keep
from opsis.services import dashboards, export_access, exports, grants, workspace_settings
from opsis.settings import Settings

router = APIRouter(prefix="/api")

view = require(Permission.DASHBOARDS_VIEW, read_only=True)
manage = require(Permission.USERS_MANAGE)

Names = Annotated[list[str], Field(max_length=500)]


class KeepIn(BaseModel):
    """What stays as it is now in the file: filters and slicers at what is chosen in them,
    and tiles at what they show."""

    filters: Names = []
    slicers: Names = []  # by sync group, or slicer id
    items: Names = []


class ExportIn(BaseModel):
    format: Literal["html", "pdf", "png"] = "html"
    source: Literal["draft", "published"] = "published"
    state: dict[str, Any] | None = None  # as for a tile's data
    keep: KeepIn = Field(default_factory=KeepIn)
    layout: Literal["desktop", "phone"] = "desktop"  # of a PDF or a PNG
    page: str | None = Field(default=None, max_length=100)  # of a PNG

    def asked(self) -> exports.Asked:
        named = self.keep if self.format == "html" else KeepIn()  # a picture stays as it is
        kept = Keep(frozenset(named.filters), frozenset(named.slicers), frozenset(named.items))
        return exports.Asked(
            self.format, self.source, self.state or {}, kept, self.layout == "phone", self.page
        )


class ExportSettingsIn(BaseModel):
    interactive: bool | None = None
    maxMb: int | None = Field(default=None, ge=1, le=export_access.MAX_CAP_MB)


class GrantIn(BaseModel):
    grantee: str = Field(min_length=6, max_length=60)
    # True allows, False withholds (wins over a group's yes), None goes back to the default.
    allowed: bool | None


@router.post("/dashboards/{dashboard_id}/export/estimate")
def estimate(
    dashboard_id: uuid.UUID,
    body: ExportIn,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(view),
    _: Principal = Depends(signed_in_person),
) -> dict[str, Any]:
    """How large an interactive file would be, tile by tile, and what would be in it."""
    return exports.estimate(
        db,
        settings,
        request.app.state.query_runtime,
        principal,
        dashboards.get(db, dashboard_id),
        body.asked(),
    )


@router.post("/dashboards/{dashboard_id}/export")
def export(
    dashboard_id: uuid.UUID,
    body: ExportIn,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(view),
    _: Principal = Depends(signed_in_person),
) -> Response:
    """The dashboard as a file, as the caller sees it."""
    made = exports.export(
        db,
        settings,
        request.app.state.query_runtime,
        principal,
        dashboards.get(db, dashboard_id),
        body.asked(),
    )
    plain = made.name.encode("ascii", "ignore").decode().strip() or f"dashboard.{body.format}"
    return Response(
        made.content,
        media_type=made.media_type,
        headers={
            # Saved, and never shown as a page of Opsis's own.
            "Content-Disposition": f'attachment; filename="{plain}"; '
            f"filename*=UTF-8''{quote(made.name)}",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "no-store",
        },
    )


# ---- admins: who may export, and how -------------------------------------------------


@router.get("/export-access")
def get_access(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(manage),
) -> dict[str, Any]:
    people, groups = grants.overview(db, grants.EXPORT)
    return {**_settings(db, settings), "people": people, "groups": groups}


@router.put("/export-access/settings")
def put_settings(
    body: ExportSettingsIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    sent = body.model_dump(exclude_unset=True)
    if sent.get("interactive") is not None:
        workspace_settings.put(
            db, actor, workspace_settings.EXPORT_INTERACTIVE, sent["interactive"]
        )
    if "maxMb" in sent:
        workspace_settings.put(db, actor, workspace_settings.EXPORT_MAX_MB, sent["maxMb"])
    return _settings(db, settings)


@router.put("/export-access/grants")
def put_grant(
    body: GrantIn, db: Session = Depends(get_db), actor: Principal = Depends(manage)
) -> dict[str, Any]:
    grantee = grants.grantee_named(db, body.grantee)
    grants.set_grant(db, actor, grants.EXPORT, grantee, body.allowed)
    return {"grantee": grantee, "allowed": body.allowed}


def _settings(db: Session, settings: Settings) -> dict[str, Any]:
    return {
        "interactive": export_access.interactive_on(db),
        "maxMb": export_access.cap_mb(db, settings),
        "defaultMaxMb": settings.export_max_mb,
        "largestMaxMb": export_access.MAX_CAP_MB,
        "static": settings.feature_static_export,
    }
