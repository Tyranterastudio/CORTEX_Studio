"""Evaluations that survive a restart: who has one, how often it was taken, and why it ended."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# What is still running was left by a server that was killed. The next one goes on with it, except
# for these.
_END = """
    UPDATE evaluations AS e
    SET status = 'interrupted', finished_at = heartbeat_at, note = '{note}'
    WHERE status = 'running' AND {condition}
"""
# They have long been shown as interrupted, and nobody expects them to go on.
_OLD = _END.format(
    note="The server stopped while this was going on.",
    condition="heartbeat_at < now() - interval '1 day'",
)
# The server did not write down whether it had called a tool that changes something.
_MAY_HAVE_ACTED = _END.format(
    note="The server stopped while this was going on. A tool that can change something may have "
    "been called, so it was not run again, because that could repeat the change.",
    condition="""EXISTS (
        SELECT FROM harness_revisions AS r,
            jsonb_array_elements(coalesce(r.config -> 'tools' -> 'items', '[]')) AS tool
        WHERE r.harness_id = e.harness_id AND r.number = e.revision
            AND tool ->> 'effect' = 'write'
            AND coalesce(tool ->> 'approval', 'never') = 'never'
            AND coalesce((tool ->> 'enabled')::boolean, true)
    )""",
)


def upgrade() -> None:
    op.add_column("evaluations", sa.Column("owner", sa.Uuid(), nullable=True))
    op.add_column(
        "evaluations", sa.Column("attempts", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column(
        "evaluations", sa.Column("acted", sa.Boolean(), server_default="false", nullable=False)
    )
    op.add_column("evaluations", sa.Column("note", sa.Text(), nullable=True))
    op.execute(_OLD)
    op.execute(_MAY_HAVE_ACTED)


def downgrade() -> None:
    for column in ("note", "acted", "attempts", "owner"):
        op.drop_column("evaluations", column)
