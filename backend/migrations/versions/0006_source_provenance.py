"""Track verified publisher links and source metadata.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("license_url", sa.Text(), nullable=True))
    op.add_column("news_items", sa.Column("official_url", sa.Text(), nullable=True))
    op.add_column("news_items", sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("news_items", sa.Column("source_category", sa.String(40), nullable=True))


def downgrade() -> None:
    op.drop_column("news_items", "source_category")
    op.drop_column("news_items", "source_updated_at")
    op.drop_column("news_items", "official_url")
    op.drop_column("sources", "license_url")
