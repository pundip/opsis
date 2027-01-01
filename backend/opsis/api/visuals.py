"""Imported visuals: the admin routes for packages, and the pages they run in (ADR-042)."""

from __future__ import annotations

import gzip
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from opsis.api.deps import get_db, get_settings, require
from opsis.api.errors import ApiError
from opsis.auth.principal import Permission, Principal
from opsis.services import dashboards, visuals
from opsis.settings import Settings
from opsis.visuals import frame
from opsis.visuals import package as packages

router = APIRouter(prefix="/api/visual-packages")
# Not under /api: each of these is a page, with a policy of its own.
frames_router = APIRouter(prefix="/visual-frames", include_in_schema=False)

manage = require(Permission.VISUALS_MANAGE)
manage_read = require(Permission.VISUALS_MANAGE, read_only=True)


class EnabledIn(BaseModel):
    enabled: bool


class PreviewIn(BaseModel):
    """What the playground shows a package with: fields of a dataset, by role."""

    uploadId: uuid.UUID | None = None  # an upload, or else an installed version
    visual: str | None = None
    version: str | None = None
    dataset: str | None = None
    bindings: dict[str, list[Any]]
    limit: int | None = Field(default=None, ge=1, le=10_000)


@router.get("")
def list_packages(db: Session = Depends(get_db), _: Principal = Depends(manage)) -> dict[str, Any]:
    """The installed versions, with the dashboards that use each, and the uploads that wait
    to be installed."""
    return visuals.overview(db)


@router.get("/authoring-prompt")
def authoring_prompt(
    settings: Settings = Depends(get_settings), _: Principal = Depends(manage)
) -> dict[str, str]:
    """What to give an AI, with a description of the visual that is wanted."""
    return {"prompt": settings.visual_prompt.read_text(encoding="utf-8")}


@router.post("/uploads", status_code=201)
def upload_package(
    request: Request,
    file: UploadFile,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    """Check a package and keep it for the playground. 422 says everything wrong with it, in
    `details`."""
    limit = int(packages.rules(settings.spec_dir)["limits"]["zipBytes"])
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit + 1024 * 1024:
        raise ApiError(413, "file_too_large", f"A package is at most {limit // 1024 // 1024} MB.")
    return visuals.upload(db, settings, actor, file.file.read(limit + 1))


@router.get("/uploads/{upload_id}")
def get_upload(
    upload_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(manage),
) -> dict[str, Any]:
    return visuals.detail(db, settings, visuals.pending(db, upload_id))


@router.post("/uploads/{upload_id}/install")
def install_upload(
    upload_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    return visuals.install(db, settings, actor, upload_id)


@router.delete("/uploads/{upload_id}", status_code=204)
def discard_upload(
    upload_id: uuid.UUID, db: Session = Depends(get_db), _: Principal = Depends(manage)
) -> None:
    visuals.discard(db, upload_id)


@router.post("/preview-data")
def preview_data(
    body: PreviewIn,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(manage_read),
) -> dict[str, Any]:
    """The rows a package would get on a dashboard, for the playground."""
    if body.uploadId is not None:
        row = visuals.pending(db, body.uploadId)
    else:
        row = visuals.installed(db, body.visual or "", body.version or "")
    return dashboards.preview_visual(
        db,
        settings,
        request.app.state.query_runtime,
        principal,
        visuals.manifest(row, settings),
        dataset=body.dataset,
        bindings=body.bindings,
        limit=body.limit,
    )


@router.get("/installed/{visual}/{version}")
def get_package(
    visual: str,
    version: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(manage),
) -> dict[str, Any]:
    return visuals.detail(db, settings, visuals.installed(db, visual, version))


@router.patch("/installed/{visual}/{version}")
def switch_package(
    visual: str,
    version: str,
    body: EnabledIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    """Switch a version on or off."""
    row = visuals.installed(db, visual, version)
    return visuals.set_enabled(db, settings, actor, row, body.enabled)


@router.delete("/installed/{visual}/{version}", status_code=204)
def remove_package(
    visual: str, version: str, db: Session = Depends(get_db), actor: Principal = Depends(manage)
) -> None:
    """Remove a version that no dashboard uses. 409 lists those that do in `details`."""
    visuals.remove(db, actor, visuals.installed(db, visual, version))


@router.get("/installed/{visual}/{version}/file")
def download_package(
    visual: str, version: str, db: Session = Depends(get_db), _: Principal = Depends(manage)
) -> Response:
    """The package as it was uploaded."""
    row = visuals.installed(db, visual, version)
    return Response(
        row.file,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{row.visual}-{row.version}.opsisviz"'
        },
    )


# ---- the pages -----------------------------------------------------------------------------


def _page(request: Request, made: bytes, caching: str) -> Response:
    headers = {**frame.headers(), "Cache-Control": caching, "Vary": "Accept-Encoding"}
    if "gzip" in request.headers.get("accept-encoding", ""):
        headers["Content-Encoding"] = "gzip"
    else:
        made = gzip.decompress(made)
    return Response(made, media_type="text/html; charset=utf-8", headers=headers)


# The dash keeps it apart from every visual, whose ids have none.
@frames_router.get("/not-installed/{upload_id}")
def uploaded_frame(
    upload_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(manage),
) -> Response:
    """A package that is being tried out: for admins only."""
    made, _revision = visuals.page(db, settings, visuals.pending(db, upload_id))
    return _page(request, made, "no-store")


@frames_router.get("/{visual}/{version}")
def installed_frame(
    visual: str,
    version: str,
    request: Request,
    v: str | None = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    """An installed visual, for anyone who may see a dashboard, by a public link included. It
    holds code and no data, and is no use without the page around it. Its address has the
    revision, so a browser can keep it for good."""
    row = visuals.installed(db, visual, version)
    if not row.enabled:
        raise ApiError(404, "not_found", f"An admin has switched {visual!r} {version} off.")
    made, revision = visuals.page(db, settings, row)
    return _page(
        request, made, "public, max-age=31536000, immutable" if v == revision else "no-cache"
    )
