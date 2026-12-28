"""Prompt text that a workspace's harnesses share, with its revisions."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "prompt_fragments",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=False),
        sa.Column("head_revision", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint("head_revision >= 1", name=op.f("ck_prompt_fragments_head_positive")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_prompt_fragments_created_by")
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_prompt_fragments_workspace_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_prompt_fragments")),
        sa.UniqueConstraint(
            "workspace_id", "name", name=op.f("uq_prompt_fragments_workspace_id_name")
        ),
    )
    op.create_table(
        "prompt_fragment_revisions",
        sa.Column("fragment_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("message", sa.String(length=200), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "number >= 1", name=op.f("ck_prompt_fragment_revisions_number_positive")
        ),
        sa.ForeignKeyConstraint(
            ["author_id"], ["users.id"], name=op.f("fk_prompt_fragment_revisions_author_id")
        ),
        sa.ForeignKeyConstraint(
            ["fragment_id"],
            ["prompt_fragments.id"],
            name=op.f("fk_prompt_fragment_revisions_fragment_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_prompt_fragment_revisions")),
        sa.UniqueConstraint(
            "fragment_id", "number", name=op.f("uq_prompt_fragment_revisions_fragment_id_number")
        ),
    )
    op.execute(
        "CREATE TRIGGER prompt_fragment_revisions_append_only "
        "BEFORE UPDATE OR DELETE ON prompt_fragment_revisions "
        "FOR EACH ROW EXECUTE FUNCTION reject_change()"
    )


def downgrade() -> None:
    op.drop_table("prompt_fragment_revisions")
    op.drop_table("prompt_fragments")
