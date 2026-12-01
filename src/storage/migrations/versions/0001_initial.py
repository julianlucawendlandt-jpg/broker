"""The snapshot, source and pull tables (docs/STORAGE.md).

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-27
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import BYTEA, JSONB, TIMESTAMP

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

TS = TIMESTAMP(timezone=True)


def upgrade() -> None:
    op.create_table(
        "source",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("tenant_id", sa.Text(), nullable=False, server_default="default"),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("connector", sa.Text(), nullable=False),
        sa.Column("config", JSONB(), nullable=False),
        sa.Column("acquisition_hash", sa.Text(), nullable=False),
        sa.Column("secret", BYTEA(), nullable=True),
        sa.Column("manifest_template", sa.Text(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.PrimaryKeyConstraint("id", name="source_pkey"),
        sa.UniqueConstraint("tenant_id", "name", name="source_tenant_id_name_key"),
    )
    op.create_table(
        "snapshot",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("tenant_id", sa.Text(), nullable=False, server_default="default"),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=True),
        sa.Column("pull_id", sa.Text(), nullable=True),
        sa.Column("parent_id", sa.Text(), nullable=True),
        sa.Column("acquisition_hash", sa.Text(), nullable=True),
        sa.Column("connector_state", JSONB(), nullable=True),
        sa.Column("origin_meta", JSONB(), nullable=False),
        sa.Column("label", sa.Text(), nullable=True),
        sa.Column("files", JSONB(), nullable=True),
        sa.Column("manifest_dataset", sa.Text(), nullable=True),
        sa.Column("manifest_adapter", sa.Text(), nullable=True),
        sa.Column("n_files", sa.Integer(), nullable=True),
        sa.Column("total_bytes", sa.BigInteger(), nullable=True),
        sa.Column("error", JSONB(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("committed_at", TS, nullable=True),
        sa.Column("expires_at", TS, nullable=True),
        sa.PrimaryKeyConstraint("id", name="snapshot_pkey"),
        sa.ForeignKeyConstraint(["source_id"], ["source.id"], ondelete="SET NULL",
                                name="snapshot_source_id_fkey"),
        sa.ForeignKeyConstraint(["parent_id"], ["snapshot.id"], ondelete="SET NULL",
                                name="snapshot_parent_id_fkey"),
        sa.CheckConstraint("status IN ('PENDING', 'COMMITTING', 'COMMITTED', 'FAILED')",
                           name="snapshot_status"),
        sa.CheckConstraint("origin IN ('UPLOAD', 'PULL')", name="snapshot_origin"),
        sa.CheckConstraint("(status = 'COMMITTED') = (files IS NOT NULL)",
                           name="snapshot_files"),
    )
    op.create_index("snapshot_tenant_status", "snapshot", ["tenant_id", "status"])
    op.create_index("snapshot_source_committed", "snapshot", ["source_id", "committed_at"])
    op.create_table(
        "pull",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("tenant_id", sa.Text(), nullable=False, server_default="default"),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("new_lineage", sa.Boolean(), nullable=False),
        sa.Column("parent_snapshot_id", sa.Text(), nullable=True),
        sa.Column("snapshot_id", sa.Text(), nullable=True),
        sa.Column("unchanged", sa.Boolean(), nullable=True),
        sa.Column("stats", JSONB(), nullable=True),
        sa.Column("error", JSONB(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("started_at", TS, nullable=True),
        sa.Column("finished_at", TS, nullable=True),
        sa.PrimaryKeyConstraint("id", name="pull_pkey"),
        sa.ForeignKeyConstraint(["source_id"], ["source.id"], ondelete="CASCADE",
                                name="pull_source_id_fkey"),
        sa.CheckConstraint("status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED')",
                           name="pull_status"),
    )
    op.create_index("pull_one_active", "pull", ["source_id"], unique=True,
                    postgresql_where=sa.text("status IN ('QUEUED', 'RUNNING')"))


def downgrade() -> None:
    op.drop_table("pull")
    op.drop_table("snapshot")
    op.drop_table("source")
