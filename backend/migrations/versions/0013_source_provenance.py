"""Append source attestations, fetch history, material versions and duplicate links."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def identity_columns():
    return (
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def upgrade():
    op.create_table(
        "source_identities",
        sa.Column("source_id", sa.Uuid(), sa.ForeignKey("sources.id"), primary_key=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("trust_level", sa.String(30), nullable=False),
        sa.Column("verification_status", sa.String(30), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "source_fetch_attempts", *identity_columns(),
        sa.Column("source_id", sa.Uuid(), sa.ForeignKey("sources.id"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("http_status", sa.Integer()),
        sa.Column("result", sa.String(20), nullable=False),
        sa.Column("inserted", sa.Integer(), nullable=False),
        sa.Column("updated", sa.Integer(), nullable=False),
        sa.Column("duplicates", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(50)),
        sa.Column("failure_reason", sa.Text()),
        sa.Column("retry_after", sa.Text()),
        sa.Column("etag", sa.Text()),
        sa.Column("last_modified", sa.Text()),
        sa.CheckConstraint("result IN ('success','not_modified','failed','cooldown')", name="ck_source_fetch_result"),
    )
    op.create_index("ix_source_fetch_source_started", "source_fetch_attempts", ["source_id", "started_at"])
    op.create_table(
        "news_material_versions", *identity_columns(),
        sa.Column("news_id", sa.Uuid(), sa.ForeignKey("news_items.id"), nullable=False),
        sa.Column("capture_kind", sa.String(10), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("first_observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("canonical_url", sa.Text()),
        sa.Column("version_hash", sa.String(64), nullable=False),
        sa.Column("content_hash", sa.String(64)),
        sa.Column("payload", JSONB(), nullable=False),
        sa.UniqueConstraint("news_id", "capture_kind", "sequence", name="uq_news_material_sequence"),
        sa.CheckConstraint("capture_kind IN ('feed','page')", name="ck_news_material_kind"),
    )
    op.create_index("ix_news_material_canonical", "news_material_versions", ["canonical_url"])
    op.create_index("ix_news_material_content", "news_material_versions", ["content_hash"])
    op.create_table(
        "news_duplicates", *identity_columns(),
        sa.Column("left_id", sa.Uuid(), sa.ForeignKey("news_items.id"), nullable=False),
        sa.Column("right_id", sa.Uuid(), sa.ForeignKey("news_items.id"), nullable=False),
        sa.Column("reason", sa.String(30), nullable=False),
        sa.Column("matching_value", sa.Text(), nullable=False),
        sa.UniqueConstraint("left_id", "right_id", "reason", name="uq_news_duplicate_reason"),
        sa.CheckConstraint("left_id < right_id", name="ck_news_duplicate_order"),
    )
    op.create_index("ix_news_duplicates_right", "news_duplicates", ["right_id"])


def downgrade():
    connection = op.get_bind()
    tables = ("news_duplicates", "news_material_versions", "source_fetch_attempts", "source_identities")
    for table in tables:
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")):
            raise RuntimeError("Preserve provenance records before downgrading; restore into an independent database.")
    for table in tables:
        op.drop_table(table)
