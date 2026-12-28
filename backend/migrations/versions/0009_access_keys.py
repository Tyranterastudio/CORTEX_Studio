"""Access keys for applications, and which key asked for a run."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "access_keys",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("harness_id", sa.Uuid(), nullable=False),
        sa.Column("stage", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("ending", sa.String(length=4), nullable=False),
        sa.Column("runs_per_minute", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_access_keys_created_by")
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "harness_id"],
            ["harnesses.workspace_id", "harnesses.id"],
            name=op.f("fk_access_keys_workspace_id_harness_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access_keys")),
        sa.UniqueConstraint("key_hash", name=op.f("uq_access_keys_key_hash")),
    )
    op.create_index(op.f("ix_access_keys_harness_id"), "access_keys", ["harness_id"])
    op.add_column("harness_runs", sa.Column("access_key_id", sa.Uuid(), nullable=True))
    op.alter_column("harness_runs", "user_id", nullable=True)
    op.create_foreign_key(
        op.f("fk_harness_runs_access_key_id"),
        "harness_runs",
        "access_keys",
        ["access_key_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        op.f("ck_harness_runs_one_caller"),
        "harness_runs",
        "num_nonnulls(user_id, access_key_id) = 1",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_harness_runs_one_caller"), "harness_runs", type_="check")
    # Runs that applications asked for have no person to name, which the older schema needs.
    op.execute("DELETE FROM harness_runs WHERE user_id IS NULL")
    op.alter_column("harness_runs", "user_id", nullable=False)
    op.drop_column("harness_runs", "access_key_id")
    op.drop_table("access_keys")
