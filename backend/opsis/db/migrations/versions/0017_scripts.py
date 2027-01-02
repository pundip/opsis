"""Python scripts as sources (v3 L1, ADR-046).

`scripts`: one row for each connection that is a script. Its code is in `script_versions`,
and what each run said is in `script_runs`, next to the run's job.

Revision ID: 0017
Revises: 0016
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)
NOW = sa.func.now()


def upgrade() -> None:
    op.create_table(
        "scripts",
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("timeout_minutes", sa.Integer(), nullable=False),
        sa.Column("state", postgresql.JSONB(), nullable=True),
        sa.Column("tables", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("updated_at", TS, nullable=False, server_default=NOW),
        sa.PrimaryKeyConstraint("connection_id", name="pk_scripts"),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["connections.id"],
            name="fk_scripts_connection_id_connections",
            ondelete="CASCADE",
        ),
    )
    op.create_table(
        "script_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("packages", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.PrimaryKeyConstraint("id", name="pk_script_versions"),
        sa.UniqueConstraint("connection_id", "version", name="uq_script_versions_connection_id"),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["scripts.connection_id"],
            name="fk_script_versions_connection_id_scripts",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            name="fk_script_versions_author_id_users",
            ondelete="SET NULL",
        ),
    )
    op.create_table(
        "script_runs",
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("from_start", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("log", sa.Text(), nullable=False, server_default=""),
        sa.Column("error", postgresql.JSONB(), nullable=True),
        sa.Column("stop_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.PrimaryKeyConstraint("job_id", name="pk_script_runs"),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name="fk_script_runs_job_id_jobs", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["scripts.connection_id"],
            name="fk_script_runs_connection_id_scripts",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_script_runs_connection_id", "script_runs", ["connection_id"])


def downgrade() -> None:
    op.drop_table("script_runs")
    op.drop_table("script_versions")
    op.drop_table("scripts")
