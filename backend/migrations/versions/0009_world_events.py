"""Add optional domain classification and context to the existing event graph.

Revision ID: 0009
Revises: 0008
"""

from alembic import op
from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import JSONB

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("events", Column("world", JSONB, nullable=True))
    op.add_column("impact_details", Column("world", JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("impact_details", "world")
    op.drop_column("events", "world")
