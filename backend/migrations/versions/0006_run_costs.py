"""What runs and test cases cost, estimated from list prices."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("evaluation_results", sa.Column("cost_usd", sa.Double(), nullable=True))
    op.add_column("harness_runs", sa.Column("cost_usd", sa.Double(), nullable=True))


def downgrade() -> None:
    op.drop_column("harness_runs", "cost_usd")
    op.drop_column("evaluation_results", "cost_usd")
