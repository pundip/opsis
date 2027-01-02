"""History: for how long a dataset keeps earlier versions, and versions kept by hand (L5,
ADR-051).

Revision ID: 0021
Revises: 0020
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("datasets", sa.Column("history", postgresql.JSONB(), nullable=True))
    op.add_column("snapshots", sa.Column("kept_as", sa.String(100), nullable=True))


def downgrade() -> None:
    op.drop_column("snapshots", "kept_as")
    op.drop_column("datasets", "history")
