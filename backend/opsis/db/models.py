"""SQLAlchemy models. Postgres holds metadata only, never analytical data.

M1 baseline: users, sessions, audit_log, jobs. Any change here needs a matching
Alembic migration; tests/test_migrations.py fails when they drift apart.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSON, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

EMPTY_JSON = text("'{}'::jsonb")


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True)  # stored lower case
    display_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20))  # admin | editor | viewer
    password_hash: Mapped[str | None] = mapped_column(String(255))
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True)
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    is_builtin: Mapped[bool] = mapped_column(default=False, server_default=false())
    must_change_password: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Free-form attributes referenced by row-level security rules.
    attributes: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=EMPTY_JSON
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Session(Base):
    """Server-side browser session. The id is the SHA-256 of the cookie value."""

    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(400))


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ts: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    actor_type: Mapped[str] = mapped_column(String(20))  # user | agent | system
    # No foreign key: audit rows must survive user deletion.
    actor_id: Mapped[uuid.UUID | None] = mapped_column()
    action: Mapped[str] = mapped_column(String(100), index=True)
    target_type: Mapped[str | None] = mapped_column(String(50))
    target_id: Mapped[str | None] = mapped_column(String(100))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=EMPTY_JSON)
    ip: Mapped[str | None] = mapped_column(String(45))


class Connection(Base):
    """A configured source. Secret fields are stored encrypted, apart from the rest."""

    __tablename__ = "connections"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    connector_id: Mapped[str] = mapped_column(String(50))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=EMPTY_JSON)
    secrets: Mapped[str | None] = mapped_column(Text)  # Fernet token, never returned by the API
    last_test_ok: Mapped[bool | None] = mapped_column()
    last_test_message: Mapped[str | None] = mapped_column(Text)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A saved sign-in (Google Sheets OAuth): account, scopes, status. Never secret:
    # the refresh token is in `secrets`. See opsis/services/google_oauth.py.
    auth_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Dataset(Base):
    """One stream of a connection, pulled into local Parquet snapshots; or a transform
    (`kind = 'transform'`, no connection): a dataset defined in SQL over other datasets
    and transforms, built into snapshots the same way (ADR-032, ADR-040)."""

    __tablename__ = "datasets"
    __table_args__ = (
        CheckConstraint(
            "(kind = 'source' AND connection_id IS NOT NULL) "
            "OR (kind = 'transform' AND connection_id IS NULL)",
            name="kind",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # Identifier used in semantic queries ("gifts"), see spec/semantic-query.schema.json.
    name: Mapped[str] = mapped_column(String(63), unique=True)
    label: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20), default="source", server_default="source")
    connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("connections.id", ondelete="RESTRICT"), index=True
    )
    # A transform's newest saved definition (transform_versions.version).
    transform_version: Mapped[int | None] = mapped_column(Integer)
    stream: Mapped[str] = mapped_column(String(300))
    refresh_mode: Mapped[str] = mapped_column(String(20))  # full | append | merge
    cursor_field: Mapped[str | None] = mapped_column(String(200))
    primary_key: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    columns: Mapped[list[str] | None] = mapped_column(JSONB)  # None means all columns
    # Types chosen on the dataset page: {column: {"type": "date", "format": "%d/%m/%Y"}}.
    # Applied after the connector on every refresh, so they survive rediscovery.
    column_overrides: Mapped[dict[str, dict[str, Any]]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    state: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # connector cursor state
    # Its settings changed since the table was made: the next load starts afresh.
    full_next: Mapped[bool] = mapped_column(default=False, server_default=false())
    # How much raw data is kept (services/raw_data.py): 0 none, N the newest N full loads
    # with what was added to each since, -1 all.
    raw_keep: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # For how long earlier versions of the table stay (services/history.py): {"every": days,
    # "daily": days, "monthly": months}. NULL: history is off, and only the newest few stay.
    history: Mapped[dict[str, int] | None] = mapped_column(JSONB)
    # A merge also removes the rows that the source has deleted (services/refresh.py).
    remove_deleted: Mapped[bool] = mapped_column(default=False, server_default=false())

    @property
    def how_loaded(self) -> dict[str, Any]:
        """The settings that decide what a load brings and how. A load that ends with others
        than it began with is not used: they changed while it ran."""
        return {
            "stream": self.stream,
            "columns": self.columns,
            "mode": self.refresh_mode,
            "cursor": self.cursor_field,
            "key": list(self.primary_key or []),
            "types": dict(self.column_overrides or {}),
        }

    # Points at the snapshot readers use. Updated in one transaction with `state`.
    current_snapshot_id: Mapped[uuid.UUID | None] = mapped_column()
    # When true, only admins and the grantees in dataset_grants may use the dataset.
    restricted: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Who set the restriction. When an admin did, only an admin may lift it.
    restricted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    restricted_by_admin: Mapped[bool] = mapped_column(default=False, server_default=false())
    # A transform that reads restricted datasets may be used only by people who may use
    # all of them (R6). An admin may lift that for one transform: then only its own
    # restriction, if it has one, applies.
    inheritance_waived: Mapped[bool] = mapped_column(default=False, server_default=false())
    inheritance_waived_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Snapshot(Base):
    """An immutable Parquet directory on the data volume."""

    __tablename__ = "snapshots"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), index=True
    )
    row_count: Mapped[int] = mapped_column(BigInteger)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    columns: Mapped[list[dict[str, str]]] = mapped_column(JSONB)  # [{name, type}]
    # What the refresh changed: values stored as NULL per column, with reasons and
    # samples, and type suggestions (opsis.connectors.convert.Conversion.report).
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    mode: Mapped[str] = mapped_column(String(20))  # how this snapshot was built
    job_id: Mapped[uuid.UUID | None] = mapped_column()
    # A transform's build: {"transformVersion": n, "inputs": {name: {"snapshot": id,
    # "columns": [...]}}, "analysis": how its inputs' rules carry onto it (R3)}.
    provenance: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # The name under which somebody keeps this version, for as long as it has one.
    kept_as: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RawLoad(Base):
    """What one load of a dataset brought, kept as it came (storage/raw.py, ADR-049)."""

    __tablename__ = "raw_loads"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), index=True
    )
    # True for a load that the table was made afresh with, False for one that added to it.
    starts: Mapped[bool] = mapped_column()
    kind: Mapped[str] = mapped_column(String(20))  # rows | file | parts
    row_count: Mapped[int] = mapped_column(BigInteger)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    # rows: the source's columns. file: the settings that say how to read it.
    about: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SemanticModel(Base):
    """The semantic model of one dataset (spec/semantic-model.schema.json)."""

    __tablename__ = "semantic_models"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), unique=True
    )
    # JSON, not JSONB: JSONB re-sorts keys, and a model must keep the order its
    # author wrote (fields are listed and exported to YAML in that order).
    definition: Mapped[dict[str, Any]] = mapped_column(JSON)
    # Number of the newest row in semantic_model_versions for this dataset.
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # True until someone edits it: a generated starter can be regenerated safely.
    is_starter: Mapped[bool] = mapped_column(default=True, server_default=true())
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class SemanticModelVersion(Base):
    """An immutable copy of a model, written on every save.

    The same pattern as dashboard versions: rows are never updated, the author
    is a user, the agent or the system, and restoring makes a new version.
    """

    __tablename__ = "semantic_model_versions"
    __table_args__ = (UniqueConstraint("dataset_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    definition: Mapped[dict[str, Any]] = mapped_column(JSON)
    author_type: Mapped[str] = mapped_column(String(20))  # user | agent | system
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    message: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkspaceModel(Base):
    """The workspace model (ADR-031, spec/workspace-model.schema.json): one row.

    `definition` holds the tables someone wrote and the relationships; a dataset with
    data and no table entry is a starter table, generated from its columns when read.
    `layout` is where the Model view draws the tables: saved beside the model, not
    versioned. The v1 tables (semantic_models and their versions) are kept as they
    were at the migration, read only.
    """

    __tablename__ = "workspace_model"
    __table_args__ = (CheckConstraint("id = 1", name="one_row"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False, default=1)
    # JSON, not JSONB: the author's key order is kept (ADR-019).
    definition: Mapped[dict[str, Any]] = mapped_column(JSON)
    layout: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # Number of the newest row in workspace_model_versions.
    version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class WorkspaceModelVersion(Base):
    """An immutable copy of the workspace model, written on every save (the layout is
    not in it). Restoring makes a new version."""

    __tablename__ = "workspace_model_versions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    version: Mapped[int] = mapped_column(Integer, unique=True)
    definition: Mapped[dict[str, Any]] = mapped_column(JSON)
    author_type: Mapped[str] = mapped_column(String(20))  # user | agent | system
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    message: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Dashboard(Base):
    """A dashboard. Its content lives in dashboard_versions.

    Draft is always the newest version (`version`). Published is a pointer to
    one specific version; viewers and share links only ever read that one.
    """

    __tablename__ = "dashboards"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(200))  # copied from the newest spec, for lists
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    published_version: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class DashboardVersion(Base):
    """An immutable dashboard spec (spec/dashboard.schema.json), one row per save."""

    __tablename__ = "dashboard_versions"
    __table_args__ = (UniqueConstraint("dashboard_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    dashboard_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dashboards.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    spec: Mapped[dict[str, Any]] = mapped_column(JSON)  # JSON keeps the author's key order
    author_type: Mapped[str] = mapped_column(String(20))  # user | agent | system
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    message: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Job(Base):
    """Job queue row, claimed with SELECT ... FOR UPDATE SKIP LOCKED."""

    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_claim", "status", "run_after"),
        # At most one queued or running job per dedupe key (one refresh per dataset).
        Index(
            "uq_jobs_dedupe_active",
            "dedupe_key",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    type: Mapped[str] = mapped_column(String(50))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default=EMPTY_JSON)
    # queued | running | succeeded | failed | cancelled
    status: Mapped[str] = mapped_column(String(20), default="queued", server_default="queued")
    priority: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    dedupe_key: Mapped[str | None] = mapped_column(String(200))
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_by: Mapped[str | None] = mapped_column(String(100))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Jobs queued because something upstream changed (a refresh, then the transforms
    # that read it) share one chain id, so the Jobs page can show them together.
    chain_id: Mapped[uuid.UUID | None] = mapped_column(index=True)


class TransformVersion(Base):
    """An immutable copy of a transform's definition (spec/transform.schema.json),
    written on every save. Restoring makes a new version."""

    __tablename__ = "transform_versions"
    # The unique constraint also serves lookups by dataset (its first column).
    __table_args__ = (UniqueConstraint("dataset_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    # JSON, not JSONB: the author's key order is kept.
    definition: Mapped[dict[str, Any]] = mapped_column(JSON)
    # The datasets and transforms its SQL reads, by name: the dependency graph.
    inputs: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    author_type: Mapped[str] = mapped_column(String(20))  # user | agent | system
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    message: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Script(Base):
    """A Python script that fills datasets (v3 L1, ADR-046). Its name and its keys are those
    of its connection (connector "script"), which its datasets point to as to any other."""

    __tablename__ = "scripts"

    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("connections.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(Integer)  # the current one, in script_versions
    timeout_minutes: Mapped[int] = mapped_column(Integer)
    # What its last successful run wants to remember (opsis.state), for the next one.
    state: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # The tables of its last run that gave any: name, rows, columns.
    tables: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ScriptVersion(Base):
    """An unchangeable copy of a script's code and packages, written on every save that
    changes them. Restoring makes a new version."""

    __tablename__ = "script_versions"
    __table_args__ = (UniqueConstraint("connection_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scripts.connection_id", ondelete="CASCADE")
    )
    version: Mapped[int] = mapped_column(Integer)
    code: Mapped[str] = mapped_column(Text)
    packages: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    note: Mapped[str | None] = mapped_column(String(500))
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ScriptRun(Base):
    """What a run of a script said, for admins only: the job itself is for everybody."""

    __tablename__ = "script_runs"

    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
    )
    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scripts.connection_id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    from_start: Mapped[bool] = mapped_column(default=False, server_default=false())
    log: Mapped[str] = mapped_column(Text, default="", server_default="")  # without its keys
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    stop_requested: Mapped[bool] = mapped_column(default=False, server_default=false())


class SqlLabQuery(Base):
    """One query someone ran in SQL Lab: their history."""

    __tablename__ = "sql_lab_history"
    __table_args__ = (Index("ix_sql_lab_history_user", "user_id", "ran_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    sql: Mapped[str] = mapped_column(Text)
    row_count: Mapped[int | None] = mapped_column(Integer)
    elapsed_ms: Mapped[float | None] = mapped_column(Float)
    error: Mapped[str | None] = mapped_column(Text)
    ran_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ModelProposal(Base):
    """A change to the workspace model that the assistant proposed (JSON Patch on the
    version it read), shown to the person as a diff. Nothing changes until they apply
    it; it is then saved as a model version by the assistant."""

    __tablename__ = "model_proposals"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("assistant_conversations.id", ondelete="SET NULL")
    )
    base_version: Mapped[int] = mapped_column(Integer)
    ops: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    summary: Mapped[str] = mapped_column(String(500))
    # pending | applied | discarded
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    applied_version: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class VisualPackage(Base):
    """An imported visual's package (.opsisviz): one waiting to be tried out and installed
    (`installed_at` is null), or one installed version of a visual."""

    __tablename__ = "visual_packages"
    __table_args__ = (
        Index(
            "uq_visual_packages_installed",
            "visual",
            "version",
            unique=True,
            postgresql_where=text("installed_at IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    visual: Mapped[str] = mapped_column(String(32))  # the id in its manifest
    version: Mapped[str] = mapped_column(String(20))
    # JSON, not JSONB: the order of its roles and options is the author's.
    manifest: Mapped[dict[str, Any]] = mapped_column(JSON)
    icon: Mapped[str | None] = mapped_column(Text)  # as a data address
    warnings: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # The file as it was uploaded, at most 5 MB. Only read when asked for.
    file: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    installed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    installed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    enabled: Mapped[bool] = mapped_column(default=True, server_default=true())


class AccessToken(Base):
    """A personal access token, for the MCP server, scripts and other tools. Only a hash is
    stored; the token itself is shown once, when it is created."""

    __tablename__ = "access_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(100))
    # SHA-256 of the token, hex. The token is 256 random bits, so a fast hash is enough.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # The first characters of the token, to recognise it in a list.
    prefix: Mapped[str] = mapped_column(String(20))
    scopes: Mapped[list[str]] = mapped_column(JSONB)  # read | edit | publish | admin
    # The ids of the only datasets it may read, through /api/tables and nowhere else (v3 L4).
    # NULL: not limited to tables.
    tables: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_access_tokens_user_id", "user_id"),)


# ---- M6: sign-in, groups, access and sharing ---------------------------------------
#
# A "grantee" is written "user:<uuid>", "group:<uuid>" or "everyone" (every active
# user), so one column covers people, groups and the whole workspace.


class Group(Base):
    __tablename__ = "groups"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GroupMember(Base):
    __tablename__ = "group_members"

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DashboardShare(Base):
    """Who may view or edit a dashboard, besides its owner and the admins."""

    __tablename__ = "dashboard_shares"
    __table_args__ = (UniqueConstraint("dashboard_id", "grantee"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    dashboard_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dashboards.id", ondelete="CASCADE"), index=True
    )
    grantee: Mapped[str] = mapped_column(String(60))
    role: Mapped[str] = mapped_column(String(10))  # viewer | editor
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DatasetGrant(Base):
    """Who may use a restricted dataset (datasets.restricted), besides the admins."""

    __tablename__ = "dataset_grants"
    __table_args__ = (UniqueConstraint("dataset_id", "grantee"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), index=True
    )
    grantee: Mapped[str] = mapped_column(String(60))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ShareLink(Base):
    """A public, read-only link to the published version of a dashboard.
    Only the SHA-256 of the token is stored; the link is shown once."""

    __tablename__ = "share_links"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    dashboard_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dashboards.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefix: Mapped[str] = mapped_column(String(16))
    name: Mapped[str | None] = mapped_column(String(100))
    # The user attributes row-level security sees for everyone who opens the link.
    # Empty means every rule denies.
    attributes: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=EMPTY_JSON
    )
    password_hash: Mapped[str | None] = mapped_column(String(255))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    view_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LoginAttempt(Base):
    """Failed sign-in attempts per key ("email:...", "ip:...", "link:..."), for lockouts."""

    __tablename__ = "login_attempts"

    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    first_failure_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserLink(Base):
    """A one-time link to set a password: an invitation or a reset by an admin."""

    __tablename__ = "user_links"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    purpose: Mapped[str] = mapped_column(String(10))  # invite | reset
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AssistantConversation(Base):
    """One person's chat with the in-app assistant about one dashboard."""

    __tablename__ = "assistant_conversations"
    __table_args__ = (Index("ix_assistant_conversations_lookup", "dashboard_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    dashboard_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dashboards.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # The history can only be sent back to the provider and model that wrote it.
    provider: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(200))
    # Whose key answered: "key:<id>" (the person's own), "workspace" or "ollama". A
    # conversation continues only with the same one (an account's thinking blocks
    # are not for another account).
    option: Mapped[str | None] = mapped_column(String(80))
    input_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AssistantMessage(Base):
    """A message in the provider's own format, stored exactly as it is sent back.

    JSON rather than JSONB keeps the key order, so the history the provider sees
    is the same bytes every time (prompt caching and Claude's thinking blocks
    depend on that). Rows are only ever appended.
    """

    __tablename__ = "assistant_messages"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("assistant_conversations.id", ondelete="CASCADE"), index=True
    )
    message: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AssistantEntry(Base):
    """What the assistant panel shows: requests, replies, tool steps and notices."""

    __tablename__ = "assistant_entries"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("assistant_conversations.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(20))  # request | text | update | step | notice | done
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserApiKey(Base):
    """A person's own API key for the assistant (v2, ADR-036): Anthropic or OpenAI.

    The key is encrypted with ENCRYPTION_KEY and decrypted only to make a call on
    its owner's behalf. It is never returned: only its provider, label and last four
    characters are shown.
    """

    __tablename__ = "user_api_keys"
    __table_args__ = (UniqueConstraint("user_id", "label"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(20))  # anthropic | openai
    label: Mapped[str] = mapped_column(String(100))
    secret: Mapped[str] = mapped_column(Text)  # Fernet token
    last4: Mapped[str] = mapped_column(String(4))
    default_model: Mapped[str | None] = mapped_column(String(200))
    last_test_ok: Mapped[bool | None] = mapped_column()
    last_test_message: Mapped[str | None] = mapped_column(Text)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class CapabilityGrant(Base):
    """A capability an admin gives to, or takes from, a person or a group (ADR-030):
    "may use the workspace key" (v2 V1), "may export" (V7). services/grants.py."""

    __tablename__ = "capability_grants"
    __table_args__ = (UniqueConstraint("capability", "grantee"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    capability: Mapped[str] = mapped_column(String(60))
    grantee: Mapped[str] = mapped_column(String(60))  # user:<id> | group:<id>
    allowed: Mapped[bool] = mapped_column()
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkspaceSetting(Base):
    """A setting an admin changes in the app, without a restart (ADR-030)."""

    __tablename__ = "workspace_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AssistantChoice(Base):
    """What a person last chose in the assistant: their own key, the workspace key or
    Ollama, and a model for their own key."""

    __tablename__ = "assistant_choices"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    option: Mapped[str] = mapped_column(String(80))
    model: Mapped[str | None] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AssistantUsage(Base):
    """Tokens one assistant request used: per person, key and provider. Kept when the
    key is deleted (with its label), for the person's Account page."""

    __tablename__ = "assistant_usage"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_api_keys.id", ondelete="SET NULL")
    )
    key_label: Mapped[str | None] = mapped_column(String(100))
    source: Mapped[str] = mapped_column(String(20))  # own | workspace | ollama
    provider: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(200))
    input_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    cached_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Schedule(Base):
    """Something to do on a cron schedule, run by the job runner's scheduler.

    `key` names what it is for, so there is one row per thing: "refresh:<dataset
    id>", "snapshot:<dashboard id>:<user id>" (an emailed dashboard), "backup" and
    "cleanup". Times are cron expressions in the workspace timezone.
    """

    __tablename__ = "schedules"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(200), unique=True)
    kind: Mapped[str] = mapped_column(String(30))  # refresh | script | snapshot | backup | cleanup
    target_id: Mapped[uuid.UUID | None] = mapped_column()  # the dataset, script or dashboard
    # For a snapshot: the person it is emailed to, and whose access it is built with.
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    cron: Mapped[str] = mapped_column(String(100))
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
