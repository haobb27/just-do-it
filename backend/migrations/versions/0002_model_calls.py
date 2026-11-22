"""Persist model attempt reservations and safe usage diagnostics."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "model_calls",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("news_item_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.String(36), nullable=True),
        sa.Column("provider", sa.String(60), nullable=False),
        sa.Column("model_name", sa.String(200), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("stage", sa.String(40), nullable=False),
        sa.Column("error_code", sa.String(80), nullable=True),
        sa.Column("diagnostic", postgresql.JSONB(), nullable=False),
        sa.Column("usage", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["news_item_id"], ["news_items.id"]),
        sa.CheckConstraint("status IN ('running', 'succeeded', 'failed', 'interrupted')", name="ck_model_call_status"),
    )
    op.create_index("ix_model_calls_news_item_id", "model_calls", ["news_item_id"])
    op.create_index(
        "uq_model_call_running_news", "model_calls", ["news_item_id"], unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )


def downgrade():
    op.drop_index("uq_model_call_running_news", table_name="model_calls")
    op.drop_index("ix_model_calls_news_item_id", table_name="model_calls")
    op.drop_table("model_calls")
