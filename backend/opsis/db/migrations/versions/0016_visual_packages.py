"""Imported visuals (v2 V5, ADR-034 and ADR-042).

`visual_packages`: the packages admins upload. One waits (`installed_at` is null) until an
admin installs it, and each installed version is kept side by side with the others. The
file itself is in the row, so the two can never disagree, and a backup of the database has
them all.

Revision ID: 0016
Revises: 0015
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)
NOW = sa.func.now()


def upgrade() -> None:
    op.create_table(
        "visual_packages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("visual", sa.String(32), nullable=False),
        sa.Column("version", sa.String(20), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=False),
        sa.Column("icon", sa.Text(), nullable=True),
        sa.Column("warnings", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("file", sa.LargeBinary(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        sa.Column("uploaded_at", TS, nullable=False, server_default=NOW),
        sa.Column("installed_by", sa.Uuid(), nullable=True),
        sa.Column("installed_at", TS, nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.PrimaryKeyConstraint("id", name="pk_visual_packages"),
        sa.ForeignKeyConstraint(
            ["uploaded_by"],
            ["users.id"],
            name="fk_visual_packages_uploaded_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["installed_by"],
            ["users.id"],
            name="fk_visual_packages_installed_by_users",
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "uq_visual_packages_installed",
        "visual_packages",
        ["visual", "version"],
        unique=True,
        postgresql_where=sa.text("installed_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("visual_packages")
