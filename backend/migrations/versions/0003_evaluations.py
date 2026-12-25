"""Test cases and evaluations."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "evaluation_cases",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("harness_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_evaluation_cases_created_by")
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "harness_id"],
            ["harnesses.workspace_id", "harnesses.id"],
            name=op.f("fk_evaluation_cases_workspace_id_harness_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_cases")),
    )
    op.create_index(
        op.f("ix_evaluation_cases_harness_id_created_at_id"),
        "evaluation_cases",
        ["harness_id", "created_at", "id"],
        unique=False,
    )
    op.create_table(
        "evaluations",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("harness_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["harness_id", "revision"],
            ["harness_revisions.harness_id", "harness_revisions.number"],
            name=op.f("fk_evaluations_harness_id_revision"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_evaluations_user_id")),
        sa.ForeignKeyConstraint(
            ["workspace_id", "harness_id"],
            ["harnesses.workspace_id", "harnesses.id"],
            name=op.f("fk_evaluations_workspace_id_harness_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluations")),
    )
    op.create_index(
        op.f("ix_evaluations_harness_id_started_at"),
        "evaluations",
        ["harness_id", "started_at"],
        unique=False,
    )
    op.create_index(
        "uq_evaluations_running",
        "evaluations",
        ["workspace_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_table(
        "evaluation_results",
        sa.Column("evaluation_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("case_name", sa.String(length=200), nullable=False),
        sa.Column("case_content", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("case_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("checks", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("output", sa.Text(), nullable=True),
        sa.Column("model", sa.String(length=200), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("steps", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["evaluation_id"],
            ["evaluations.id"],
            name=op.f("fk_evaluation_results_evaluation_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_results")),
        sa.UniqueConstraint(
            "evaluation_id", "position", name=op.f("uq_evaluation_results_evaluation_id_position")
        ),
    )


def downgrade() -> None:
    op.drop_table("evaluation_results")
    op.drop_index(
        "uq_evaluations_running",
        table_name="evaluations",
        postgresql_where=sa.text("status = 'running'"),
    )
    op.drop_index(op.f("ix_evaluations_harness_id_started_at"), table_name="evaluations")
    op.drop_table("evaluations")
    op.drop_index(
        op.f("ix_evaluation_cases_harness_id_created_at_id"), table_name="evaluation_cases"
    )
    op.drop_table("evaluation_cases")
