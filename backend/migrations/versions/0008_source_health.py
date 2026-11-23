"""Keep the last successful fetch and bounded rate-limit streak.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sources", sa.Column("rate_limit_streak", sa.Integer(), server_default="0", nullable=False))
    op.execute("UPDATE sources SET last_success_at = last_fetched_at WHERE last_status = 'ok'")


def downgrade() -> None:
    op.drop_column("sources", "rate_limit_streak")
    op.drop_column("sources", "last_success_at")
