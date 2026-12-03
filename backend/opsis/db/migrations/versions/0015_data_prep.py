"""Data prep (v2 V3, ADR-032 and ADR-040): transforms, their versions and builds, job
chains, SQL Lab history, and model changes the assistant proposes (agreed at the V2
review).

- A transform is a dataset of another kind (`datasets.kind = 'transform'`), with no
  connection. Its definitions are in `transform_versions`, one per save; the dataset
  row points at the newest (`transform_version`). A build's snapshot records the
  version it used and the input snapshots it read (`snapshots.provenance`).
- A transform that reads restricted datasets is restricted like them (R6), unless an
  admin lifted that (`datasets.inheritance_waived`, and who did it).
- Jobs queued because something upstream changed share a `chain_id`.
- `sql_lab_history`: each person's SQL Lab queries.
- `model_proposals`: a change to the workspace model the assistant proposed, which
  the person applies or discards. Nothing changes until they apply it.

Revision ID: 0015
Revises: 0014
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)
NOW = sa.func.now()


def upgrade() -> None:
    op.add_column(
        "datasets", sa.Column("kind", sa.String(20), nullable=False, server_default="source")
    )
    op.add_column("datasets", sa.Column("transform_version", sa.Integer(), nullable=True))
    op.add_column(
        "datasets",
        sa.Column(
            "inheritance_waived", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )
    op.add_column("datasets", sa.Column("inheritance_waived_by", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_datasets_inheritance_waived_by_users",
        "datasets",
        "users",
        ["inheritance_waived_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.alter_column("datasets", "connection_id", existing_type=sa.Uuid(), nullable=True)
    op.create_check_constraint(
        op.f("ck_datasets_kind"),
        "datasets",
        "(kind = 'source' AND connection_id IS NOT NULL) "
        "OR (kind = 'transform' AND connection_id IS NULL)",
    )

    op.create_table(
        "transform_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("definition", sa.JSON(), nullable=False),
        sa.Column("inputs", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("author_type", sa.String(20), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("message", sa.String(500), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.PrimaryKeyConstraint("id", name="pk_transform_versions"),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name="fk_transform_versions_dataset_id_datasets",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["users.id"],
            name="fk_transform_versions_author_id_users",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("dataset_id", "version", name="uq_transform_versions_dataset_id"),
    )
    op.add_column("snapshots", sa.Column("provenance", postgresql.JSONB(), nullable=True))
    op.add_column("jobs", sa.Column("chain_id", sa.Uuid(), nullable=True))
    op.create_index("ix_jobs_chain_id", "jobs", ["chain_id"])

    op.create_table(
        "sql_lab_history",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("elapsed_ms", sa.Float(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("ran_at", TS, nullable=False, server_default=NOW),
        sa.PrimaryKeyConstraint("id", name="pk_sql_lab_history"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_sql_lab_history_user_id_users", ondelete="CASCADE"
        ),
    )
    op.create_index("ix_sql_lab_history_user", "sql_lab_history", ["user_id", "ran_at"])

    op.create_table(
        "model_proposals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("base_version", sa.Integer(), nullable=False),
        sa.Column("ops", sa.JSON(), nullable=False),
        sa.Column("summary", sa.String(500), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("applied_version", sa.Integer(), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.Column("decided_at", TS, nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_model_proposals"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_model_proposals_user_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["assistant_conversations.id"],
            name="fk_model_proposals_conversation_id_assistant_conversations",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_model_proposals_user_id", "model_proposals", ["user_id"])


def downgrade() -> None:
    op.drop_table("model_proposals")
    op.drop_table("sql_lab_history")
    op.drop_index("ix_jobs_chain_id", table_name="jobs")
    op.drop_column("jobs", "chain_id")
    op.drop_column("snapshots", "provenance")
    op.drop_table("transform_versions")
    op.execute("DELETE FROM datasets WHERE kind = 'transform'")
    op.drop_constraint(op.f("ck_datasets_kind"), "datasets", type_="check")
    op.alter_column("datasets", "connection_id", existing_type=sa.Uuid(), nullable=False)
    op.drop_constraint("fk_datasets_inheritance_waived_by_users", "datasets", type_="foreignkey")
    op.drop_column("datasets", "inheritance_waived_by")
    op.drop_column("datasets", "inheritance_waived")
    op.drop_column("datasets", "transform_version")
    op.drop_column("datasets", "kind")
