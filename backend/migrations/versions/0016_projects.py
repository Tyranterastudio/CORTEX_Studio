"""Projects: some of a workspace's harnesses, with access of their own.

Going back makes the harnesses of private projects visible to the whole workspace again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=False),
        sa.Column("private", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_projects_workspace_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_projects")),
        sa.UniqueConstraint("workspace_id", "id", name=op.f("uq_projects_workspace_id_id")),
        sa.UniqueConstraint("workspace_id", "name", name=op.f("uq_projects_workspace_id_name")),
    )
    op.create_table(
        "project_members",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('developer', 'evaluator', 'operator', 'viewer')",
            name=op.f("ck_project_members_role_known"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name=op.f("fk_project_members_workspace_id_project_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            name=op.f("fk_project_members_workspace_id_user_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("project_id", "user_id", name=op.f("pk_project_members")),
    )
    op.create_index(
        op.f("ix_project_members_workspace_id_user_id"),
        "project_members",
        ["workspace_id", "user_id"],
        unique=False,
    )
    op.add_column("harnesses", sa.Column("project_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_harnesses_project_id"), "harnesses", ["project_id"], unique=False)
    op.create_foreign_key(
        op.f("fk_harnesses_workspace_id_project_id"),
        "harnesses",
        "projects",
        ["workspace_id", "project_id"],
        ["workspace_id", "id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_harnesses_workspace_id_project_id"), "harnesses", type_="foreignkey"
    )
    op.drop_index(op.f("ix_harnesses_project_id"), table_name="harnesses")
    op.drop_column("harnesses", "project_id")
    op.drop_index(op.f("ix_project_members_workspace_id_user_id"), table_name="project_members")
    op.drop_table("project_members")
    op.drop_table("projects")
