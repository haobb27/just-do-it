"""Add a separate Simplified Chinese presentation cache.

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "translation_cache",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("news_id", sa.Uuid(), sa.ForeignKey("news_items.id", ondelete="CASCADE")),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("source_language", sa.String(12), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("method", sa.String(120), nullable=False),
        sa.Column("content", JSONB, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('translated', 'failed')", name="ck_translation_cache_status"),
    )
    op.create_index("ix_translation_cache_news_id", "translation_cache", ["news_id"])


def downgrade() -> None:
    op.drop_table("translation_cache")
