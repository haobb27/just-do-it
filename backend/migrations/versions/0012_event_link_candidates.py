"""Store discovery candidates independently of approved event links."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "event_link_candidates",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("pair_key", sa.String(73), nullable=False),
        sa.Column("source_event_id", sa.Uuid(), sa.ForeignKey("events.id"), nullable=False),
        sa.Column("target_event_id", sa.Uuid(), sa.ForeignKey("events.id"), nullable=False),
        sa.Column("event_link_id", sa.Uuid(), sa.ForeignKey("event_links.id")),
        sa.Column("relation_type", sa.String(32), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("rule_version", sa.String(40), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.Column("reviews", JSONB(), nullable=False),
        sa.UniqueConstraint("pair_key", "relation_type", name="uq_candidate_pair_kind"),
        sa.CheckConstraint("source_event_id <> target_event_id", name="ck_candidate_distinct_events"),
        sa.CheckConstraint("status IN ('pending','accepted','rejected','insufficient_evidence')", name="ck_candidate_status"),
        sa.CheckConstraint("(status = 'accepted') = (event_link_id IS NOT NULL)", name="ck_candidate_accepted_link"),
    )
    for column in ("source_event_id", "target_event_id"):
        op.create_index(f"ix_event_link_candidates_{column}", "event_link_candidates", [column])


def downgrade():
    op.drop_table("event_link_candidates")
