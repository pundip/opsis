"""REST routes for connectors, connections, uploads, datasets and jobs.

Routers only translate HTTP to service calls. All rules live in opsis.services.
"""

from __future__ import annotations

import re
import shutil
import uuid
from types import EllipsisType
from typing import Any

from fastapi import APIRouter, Depends, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from opsis.api.deps import get_db, get_settings, require
from opsis.auth.principal import Permission, Principal
from opsis.connectors.file import ALLOWED_SUFFIXES
from opsis.db.models import Dataset, Job
from opsis.errors import ApiError
from opsis.services import access, connections, dataset_settings, datasets, raw_data, schedules
from opsis.settings import Settings

router = APIRouter(prefix="/api")

manage = require(Permission.CONNECTIONS_MANAGE)
edit = require(Permission.DATASETS_EDIT)


# ---- Connectors and connections -------------------------------------------------


class ConnectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    connectorId: str
    config: dict[str, Any]


class ConnectionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    config: dict[str, Any] | None = None


class ConnectionTest(BaseModel):
    connectorId: str
    config: dict[str, Any]
    connectionId: uuid.UUID | None = None  # reuse saved secrets for fields left blank


@router.get("/connectors")
def list_connectors(
    settings: Settings = Depends(get_settings), _: Principal = Depends(edit)
) -> list[dict[str, Any]]:
    return connections.list_connectors(settings)


@router.get("/connections")
def list_connections(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(edit),
) -> list[dict[str, Any]]:
    return connections.list_connections(db, settings)


@router.post("/connections", status_code=201)
def create_connection(
    body: ConnectionIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    connection = connections.create(
        db, settings, actor, name=body.name, connector_id=body.connectorId, config=body.config
    )
    return connections.serialize(settings, connection)


@router.post("/connections/test")
def test_connection_settings(
    body: ConnectionTest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(manage),
) -> dict[str, Any]:
    return connections.test_unsaved(db, settings, body.connectorId, body.config, body.connectionId)


@router.get("/connections/{connection_id}")
def get_connection(
    connection_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(edit),
) -> dict[str, Any]:
    return connections.serialize(settings, connections.get(db, connection_id))


@router.patch("/connections/{connection_id}")
def update_connection(
    connection_id: uuid.UUID,
    body: ConnectionPatch,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    connection = connections.update(
        db, settings, actor, connections.get(db, connection_id), name=body.name, config=body.config
    )
    return connections.serialize(settings, connection)


@router.delete("/connections/{connection_id}", status_code=204)
def delete_connection(
    connection_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> None:
    connections.delete(db, settings, actor, connections.get(db, connection_id))


@router.post("/connections/{connection_id}/test")
def test_saved_connection(
    connection_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(manage),
) -> dict[str, Any]:
    return connections.test_saved(db, settings, connections.get(db, connection_id))


@router.get("/connections/{connection_id}/streams")
def list_streams(
    connection_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(edit),
) -> list[dict[str, Any]]:
    streams = connections.discover(settings, connections.get(db, connection_id))
    return [
        {**connections.stream_dict(s), "suggestedName": datasets.suggest_name(s.name)}
        for s in streams
    ]


# ---- Uploads --------------------------------------------------------------------


class FilesIn(BaseModel):
    """Changes to the files that a connection's tables are made of."""

    add: list[str] = Field(default=[], max_length=500)  # as /api/uploads answers them
    remove: list[str] = []  # by name
    named: bool | None = None  # whether a column says which file a row came from


@router.post("/connections/{connection_id}/files")
def change_files(
    connection_id: uuid.UUID,
    body: FilesIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(manage),
) -> dict[str, Any]:
    """Add files to a file connection or take some away, and load its datasets again."""
    connection = connections.get(db, connection_id)
    using = datasets.of_connection(db, connection)
    access.require_datasets(db, actor, {dataset.name for dataset in using})
    try:
        if any(datasets.is_loading(db, dataset) for dataset in using):
            message = "The dataset is refreshing now. Try again when it has finished."
            raise ApiError(409, "refresh_running", message)
        connections.change_files(
            db, settings, actor, connection, add=body.add, remove=body.remove, named=body.named
        )
    except ApiError:
        connections.discard_uploads(db, settings, body.add)  # they have to be sent again
        raise
    jobs = [datasets.request_refresh(db, actor, dataset) for dataset in using]
    return {
        **connections.describe_files(settings, connection),
        "jobs": [
            datasets.job_dict(job, dataset_id=str(dataset.id))
            for job, dataset in zip(jobs, using, strict=True)
        ],
    }


def _safe_filename(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", name.replace("\\", "/").split("/")[-1]).strip(" .")
    return name[:150] or "upload"


@router.post("/uploads", status_code=201)
def upload_file(
    request: Request,
    file: UploadFile,
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(manage),
) -> dict[str, Any]:
    """Store an uploaded CSV or Excel file. The returned `file` goes into a
    file connection's settings."""
    limit = settings.max_upload_mb * 1024 * 1024
    too_big = ApiError(
        413, "file_too_large", f"The file is larger than the {settings.max_upload_mb} MB limit."
    )
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit + 1024 * 1024:
        raise too_big
    filename = _safe_filename(file.filename or "")
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix not in ALLOWED_SUFFIXES:
        allowed = ", ".join(sorted(ALLOWED_SUFFIXES))
        raise ApiError(422, "unsupported_file", f"Upload one of these file types: {allowed}.")

    upload_id = uuid.uuid4().hex
    folder = connections.uploads_dir(settings) / upload_id
    folder.mkdir(parents=True)
    size = 0
    try:
        with (folder / filename).open("wb") as target:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise too_big
                target.write(chunk)
        if size == 0:
            raise ApiError(422, "empty_file", "The file is empty.")
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return {"file": f"{upload_id}/{filename}", "filename": filename, "sizeBytes": size}


# ---- Datasets -------------------------------------------------------------------


class DatasetIn(BaseModel):
    name: str = Field(min_length=1, max_length=63)
    label: str | None = Field(default=None, max_length=200)
    connectionId: uuid.UUID
    stream: str = Field(min_length=1, max_length=300)
    refreshMode: str = "full"
    cursorField: str | None = None
    primaryKey: list[str] = []
    columns: list[str] | None = None
    removeDeleted: bool = False  # of a merge: rows that the source deleted go here too
    # Loads whose raw data is kept: 0 none, -1 all. None: as new datasets do.
    rawKeep: int | None = Field(default=None, ge=raw_data.ALL, le=raw_data.MOST)
    refresh: bool = True  # queue the first refresh straight away


class DatasetChange(BaseModel):
    """What is to change. A field that is left out stays as it is."""

    label: str | None = Field(default=None, max_length=200)
    stream: str | None = Field(default=None, min_length=1, max_length=300)
    refreshMode: str | None = None
    cursorField: str | None = None
    primaryKey: list[str] | None = None
    columns: list[str] | None = None  # None: every column, also those the source adds later
    removeDeleted: bool | None = None
    rawKeep: int | None = Field(default=None, ge=raw_data.ALL, le=raw_data.MOST)

    def given(self) -> dict[str, Any]:
        """The fields that were sent. Only the cursor and the columns can be set to null."""
        empty = {"label": "", "primaryKey": []}
        found = {}
        for name in self.model_fields_set:
            value = getattr(self, name)
            if value is None and name not in ("cursorField", "columns"):
                if name not in empty:
                    continue
                value = empty[name]
            found[dataset_settings.FIELDS[name]] = value
        return found


class RefreshIn(BaseModel):
    full: bool = False  # rebuild from scratch, ignoring the incremental cursor


class ColumnTypesIn(BaseModel):
    # {column: {"type": "date", "format": "%d/%m/%Y"}}; a column left out (or None)
    # goes back to the type the source gives it.
    overrides: dict[str, dict[str, Any] | None]


def _allowed(db: Session, dataset_id: uuid.UUID, principal: Principal) -> Dataset:
    """A dataset, if the caller may use it (restricted datasets)."""
    dataset = datasets.get(db, dataset_id)
    access.require_datasets(db, principal, {dataset.name})
    return dataset


def _detail(
    db: Session, settings: Settings, principal: Principal, dataset: Dataset
) -> dict[str, Any]:
    """The dataset with its refresh report. Sample values are left out when
    row-level security hides some of its rows from the caller."""
    found = datasets.detail(db, dataset, settings=settings, principal=principal)
    if str(dataset.id) in datasets.samples_hidden_from(db, settings, principal, {str(dataset.id)}):
        found = datasets.without_samples(found)
    return found


def _page(
    db: Session,
    settings: Settings,
    principal: Principal,
    dataset: Dataset,
    job: Job | None | EllipsisType = ...,
) -> dict[str, Any]:
    """What the dataset's page shows, after a change with the job that the change started."""
    found = _detail(db, settings, principal, dataset)
    if not isinstance(job, EllipsisType):
        found["job"] = datasets.job_dict(job, dataset_id=str(dataset.id)) if job else None
    if settings.feature_scheduled_refresh:
        found["schedule"] = schedules.refresh_schedule(db, settings, dataset)
    return found


@router.get("/datasets")
def list_datasets(
    db: Session = Depends(get_db), principal: Principal = Depends(edit)
) -> list[dict[str, Any]]:
    blocked = access.blocked_datasets(db, principal)
    return [d for d in datasets.list_datasets(db) if d["name"] not in blocked]


@router.post("/datasets", status_code=201)
def create_dataset(
    body: DatasetIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(edit),
) -> dict[str, Any]:
    dataset = datasets.create(
        db,
        settings,
        actor,
        name=body.name,
        label=body.label,
        connection_id=body.connectionId,
        stream=body.stream,
        refresh_mode=body.refreshMode,
        cursor_field=body.cursorField,
        primary_key=body.primaryKey,
        columns=body.columns,
        raw_keep=body.rawKeep,
        remove_deleted=body.removeDeleted,
    )
    if body.refresh:
        datasets.request_refresh(db, actor, dataset)
    return datasets.detail(db, dataset)


@router.get("/datasets/{dataset_id}")
def get_dataset(
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(edit),
) -> dict[str, Any]:
    return _page(db, settings, principal, _allowed(db, dataset_id, principal))


@router.post("/datasets/raw-data")
def keep_raw_data_everywhere(
    db: Session = Depends(get_db), actor: Principal = Depends(edit)
) -> dict[str, Any]:
    """Switch raw data on for every dataset that keeps none and that the caller may use."""
    return {"changed": raw_data.switch_on(db, actor, access.blocked_datasets(db, actor))}


@router.post("/datasets/{dataset_id}/plan")
def plan_change(
    dataset_id: uuid.UUID,
    body: DatasetChange,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(edit),
) -> dict[str, Any]:
    """What a change of the dataset's settings would do. Changes nothing."""
    dataset = _allowed(db, dataset_id, actor)
    return dataset_settings.plan(db, settings, actor, dataset, body.given())


@router.patch("/datasets/{dataset_id}")
def change_dataset(
    dataset_id: uuid.UUID,
    body: DatasetChange,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(edit),
) -> dict[str, Any]:
    """Change the dataset's settings, and load it again when they need that."""
    dataset = _allowed(db, dataset_id, actor)
    job = dataset_settings.change(db, settings, actor, dataset, body.given())
    return _page(db, settings, actor, dataset, job)


@router.post("/datasets/{dataset_id}/rebuild", status_code=202)
def rebuild_dataset(
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(edit),
) -> dict[str, Any]:
    """Make the table again from its raw data, without the source."""
    job = raw_data.request(db, settings, actor, _allowed(db, dataset_id, actor))
    return datasets.job_dict(job, dataset_id=str(dataset_id))


@router.delete("/datasets/{dataset_id}", status_code=204)
def delete_dataset(
    dataset_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(edit),
) -> None:
    datasets.delete(db, settings, actor, _allowed(db, dataset_id, actor))


@router.post("/datasets/{dataset_id}/refresh", status_code=202)
def refresh_dataset(
    dataset_id: uuid.UUID,
    body: RefreshIn | None = None,
    db: Session = Depends(get_db),
    actor: Principal = Depends(edit),
) -> dict[str, Any]:
    job = datasets.request_refresh(
        db, actor, _allowed(db, dataset_id, actor), full=bool(body and body.full)
    )
    return datasets.job_dict(job, dataset_id=str(dataset_id))


@router.put("/datasets/{dataset_id}/columns")
def set_column_types(
    dataset_id: uuid.UUID,
    body: ColumnTypesIn,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    actor: Principal = Depends(edit),
) -> dict[str, Any]:
    """Choose column types by hand. The dataset is rebuilt with them straight away."""
    dataset = _allowed(db, dataset_id, actor)
    job = datasets.set_overrides(db, settings, actor, dataset, body.overrides)
    return _page(db, settings, actor, dataset, job)


@router.get("/datasets/{dataset_id}/preview")
def preview_dataset(
    dataset_id: uuid.UUID,
    request: Request,
    limit: int = 100,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(edit),
) -> dict[str, Any]:
    return datasets.preview(
        db,
        settings,
        _allowed(db, dataset_id, principal),
        limit,
        principal=principal,
        runtime=request.app.state.query_runtime,
    )


@router.get("/datasets/{dataset_id}/snapshots")
def list_snapshots(
    dataset_id: uuid.UUID, db: Session = Depends(get_db), principal: Principal = Depends(edit)
) -> list[dict[str, Any]]:
    return datasets.list_snapshots(db, _allowed(db, dataset_id, principal))


# ---- Jobs -----------------------------------------------------------------------


@router.get("/jobs")
def list_jobs(
    datasetId: uuid.UUID | None = None,
    limit: int = 50,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(edit),
) -> list[dict[str, Any]]:
    return datasets.list_jobs(db, datasetId, limit, settings=settings, principal=principal)


@router.get("/jobs/{job_id}")
def get_job(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: Principal = Depends(edit),
) -> dict[str, Any]:
    return datasets.get_job(db, job_id, settings=settings, principal=principal)
