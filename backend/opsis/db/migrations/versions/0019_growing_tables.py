"""Growing tables: rows that the source deleted can go from the table too (v3 L3, ADR-050).

`datasets.remove_deleted`: a merge asks the source which rows it does not have any more. Off
for every dataset made before this, whose deleted rows stay until a full refresh, as before.

Revision ID: 0019
Revises: 0018
"""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "datasets",
        sa.Column("remove_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("datasets", "remove_deleted")
