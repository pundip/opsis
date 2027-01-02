"""Raw data: what a source sent, kept beside the cleaned table (v3 L2, ADR-049).

`datasets.raw_keep`: how much is kept. 0 keeps nothing, which is what every dataset made
before this has; N keeps the newest N full loads, each with what was added to it since; -1
keeps everything.

`datasets.full_next`: the dataset's settings changed since its table was made, so its next
load starts afresh, whatever its refresh mode.

Revision ID: 0018
Revises: 0017
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "datasets", sa.Column("raw_keep", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "datasets", sa.Column("full_next", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.create_table(
        "raw_loads",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        # The load that this table was made afresh with, or one that added to it.
        sa.Column("starts", sa.Boolean(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("row_count", sa.BigInteger(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("about", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("id", name="pk_raw_loads"),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name="fk_raw_loads_dataset_id_datasets",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_raw_loads_dataset_id", "raw_loads", ["dataset_id"])


def downgrade() -> None:
    op.drop_table("raw_loads")
    op.drop_column("datasets", "full_next")
    op.drop_column("datasets", "raw_keep")
