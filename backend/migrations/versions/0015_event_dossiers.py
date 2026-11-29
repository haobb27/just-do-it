"""Add reviewable news matches and append-only dossier sources."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "event_dossiers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("existing_event_id", sa.Uuid(), sa.ForeignKey("events.id"), unique=True),
        sa.Column("anchor_news_id", sa.Uuid(), sa.ForeignKey("news_items.id"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("summary_zh", sa.Text(), nullable=True),
        sa.Column("category", sa.String(40), nullable=False),
        sa.Column("entities", JSONB, nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True)),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "news_matches",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("left_id", sa.Uuid(), sa.ForeignKey("news_items.id"), nullable=False),
        sa.Column("right_id", sa.Uuid(), sa.ForeignKey("news_items.id"), nullable=False),
        sa.Column("relation", sa.String(24), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("signals", JSONB, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("review_note", sa.Text()),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("dossier_id", sa.Uuid(), sa.ForeignKey("event_dossiers.id")),
        sa.UniqueConstraint("left_id", "right_id", name="uq_news_matches_pair"),
        sa.CheckConstraint("left_id < right_id", name="ck_news_matches_pair_order"),
        sa.CheckConstraint("status IN ('pending','confirmed','rejected')", name="ck_news_matches_status"),
        sa.CheckConstraint(
            "relation IN ('same_event','reprint','related_event','shared_fact')", name="ck_news_matches_relation",
        ),
    )
    op.create_index("ix_news_matches_left_id", "news_matches", ["left_id"])
    op.create_index("ix_news_matches_right_id", "news_matches", ["right_id"])
    op.create_table(
        "dossier_articles",
        sa.Column("dossier_id", sa.Uuid(), sa.ForeignKey("event_dossiers.id"), primary_key=True),
        sa.Column("news_id", sa.Uuid(), sa.ForeignKey("news_items.id"), primary_key=True),
        sa.Column("candidate_id", sa.Uuid(), sa.ForeignKey("news_matches.id")),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("role", sa.String(24), nullable=False),
        sa.Column("origin", sa.Text()),
        sa.Column("snapshot", JSONB, nullable=False),
    )
    op.create_index("ix_dossier_articles_news_id", "dossier_articles", ["news_id"])


def downgrade():
    op.drop_table("dossier_articles")
    op.drop_table("news_matches")
    op.drop_table("event_dossiers")
