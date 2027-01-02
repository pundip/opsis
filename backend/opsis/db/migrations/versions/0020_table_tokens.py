"""Tables for other tools: an access token can be limited to reading chosen tables (v3 L4,
ADR-048).

`access_tokens.tables`: the ids of those datasets. NULL, as for every token made before this,
means that the token is not limited to tables.

Revision ID: 0020
Revises: 0019
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("access_tokens", sa.Column("tables", JSONB(), nullable=True))


def downgrade() -> None:
    # The version before would take a token for chosen tables for one without limits.
    op.execute("DELETE FROM access_tokens WHERE tables IS NOT NULL")
    op.drop_column("access_tokens", "tables")
