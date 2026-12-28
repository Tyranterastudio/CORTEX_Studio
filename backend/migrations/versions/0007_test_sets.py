"""Test sets and tags. Cases and evaluations from before go into a set called Main."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TAGS = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "test_sets",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("harness_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_test_sets_created_by")),
        sa.ForeignKeyConstraint(
            ["workspace_id", "harness_id"],
            ["harnesses.workspace_id", "harnesses.id"],
            name=op.f("fk_test_sets_workspace_id_harness_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_test_sets")),
        sa.UniqueConstraint("harness_id", "id", name=op.f("uq_test_sets_harness_id_id")),
        sa.UniqueConstraint("harness_id", "name", name=op.f("uq_test_sets_harness_id_name")),
    )
    op.execute("""
        INSERT INTO test_sets (id, workspace_id, harness_id, name, created_by, created_at)
        SELECT DISTINCT ON (harness_id)
            gen_random_uuid(), workspace_id, harness_id, 'Main', by_whom, at
        FROM (
            SELECT workspace_id, harness_id, created_by AS by_whom, created_at AS at
            FROM evaluation_cases
            UNION ALL
            SELECT workspace_id, harness_id, user_id, started_at FROM evaluations
        ) AS used
        ORDER BY harness_id, at
    """)

    op.add_column("evaluation_cases", sa.Column("set_id", sa.Uuid(), nullable=True))
    op.add_column("evaluation_cases", sa.Column("tags", TAGS, server_default="[]", nullable=False))
    op.add_column("evaluations", sa.Column("set_id", sa.Uuid(), nullable=True))
    op.add_column("evaluations", sa.Column("set_name", sa.String(length=100), nullable=True))
    op.add_column(
        "evaluation_results", sa.Column("case_tags", TAGS, server_default="[]", nullable=False)
    )
    op.execute("""
        UPDATE evaluation_cases SET set_id = test_sets.id
        FROM test_sets WHERE test_sets.harness_id = evaluation_cases.harness_id
    """)
    op.execute("""
        UPDATE evaluations SET set_id = test_sets.id, set_name = test_sets.name
        FROM test_sets WHERE test_sets.harness_id = evaluations.harness_id
    """)
    op.alter_column("evaluation_cases", "set_id", nullable=False)
    op.alter_column("evaluations", "set_id", nullable=False)
    op.alter_column("evaluations", "set_name", nullable=False)
    op.alter_column("evaluation_cases", "tags", server_default=None)
    op.alter_column("evaluation_results", "case_tags", server_default=None)

    op.create_foreign_key(
        op.f("fk_evaluation_cases_harness_id_set_id"),
        "evaluation_cases",
        "test_sets",
        ["harness_id", "set_id"],
        ["harness_id", "id"],
        ondelete="CASCADE",
    )
    op.drop_index(
        op.f("ix_evaluation_cases_harness_id_created_at_id"), table_name="evaluation_cases"
    )
    op.create_index(
        op.f("ix_evaluation_cases_set_id_created_at_id"),
        "evaluation_cases",
        ["set_id", "created_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_evaluation_cases_set_id_created_at_id"), table_name="evaluation_cases")
    op.create_index(
        op.f("ix_evaluation_cases_harness_id_created_at_id"),
        "evaluation_cases",
        ["harness_id", "created_at", "id"],
        unique=False,
    )
    op.drop_constraint(
        op.f("fk_evaluation_cases_harness_id_set_id"), "evaluation_cases", type_="foreignkey"
    )
    op.drop_column("evaluation_results", "case_tags")
    op.drop_column("evaluations", "set_name")
    op.drop_column("evaluations", "set_id")
    op.drop_column("evaluation_cases", "tags")
    op.drop_column("evaluation_cases", "set_id")
    op.drop_table("test_sets")
