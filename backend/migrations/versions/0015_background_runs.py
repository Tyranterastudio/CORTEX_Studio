"""Runs that applications start and come back for."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "background_runs",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("harness_id", sa.Uuid(), nullable=False),
        sa.Column("access_key_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("key_id", sa.String(length=200), nullable=True),
        sa.Column("sealed", sa.LargeBinary(), nullable=True),
        sa.Column("owner", sa.Uuid(), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("acted", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(key_id IS NULL) = (sealed IS NULL)", name=op.f("ck_background_runs_sealed_with_a_key")
        ),
        sa.CheckConstraint(
            "ended_at IS NOT NULL OR sealed IS NOT NULL",
            name=op.f("ck_background_runs_open_has_input"),
        ),
        sa.ForeignKeyConstraint(
            ["access_key_id"],
            ["access_keys.id"],
            name=op.f("fk_background_runs_access_key_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["harness_id", "revision"],
            ["harness_revisions.harness_id", "harness_revisions.number"],
            name=op.f("fk_background_runs_harness_id_revision"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "harness_id"],
            ["harnesses.workspace_id", "harnesses.id"],
            name=op.f("fk_background_runs_workspace_id_harness_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_background_runs")),
    )
    unfinished = sa.text("ended_at IS NULL")
    op.create_index(
        "ix_background_runs_queue", "background_runs", ["created_at"], postgresql_where=unfinished
    )
    op.create_index(
        "ix_background_runs_waiting",
        "background_runs",
        ["workspace_id"],
        postgresql_where=unfinished,
    )
    op.create_index(op.f("ix_background_runs_ended_at"), "background_runs", ["ended_at"])
    # Not known for a run whose process was lost.
    op.alter_column("harness_runs", "model_calls", nullable=True)


def downgrade() -> None:
    op.drop_table("background_runs")
    op.execute("UPDATE harness_runs SET model_calls = 0 WHERE model_calls IS NULL")
    op.alter_column("harness_runs", "model_calls", nullable=False)
