"""Add evidence-backed links between already stored events."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "event_links",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("source_event_id", sa.Uuid(), sa.ForeignKey("events.id"), nullable=False),
        sa.Column("target_event_id", sa.Uuid(), sa.ForeignKey("events.id"), nullable=False),
        sa.Column("relation_type", sa.String(32), nullable=False),
        sa.Column("source_evidence_ids", JSONB(), nullable=False),
        sa.Column("target_evidence_ids", JSONB(), nullable=False),
        sa.Column("shared_entity_id", sa.Uuid(), sa.ForeignKey("entities.id")),
        sa.Column("supporting_impact_id", sa.Uuid(), sa.ForeignKey("impact_details.impact_id")),
        sa.Column("target_change_id", sa.Uuid(), sa.ForeignKey("event_changes.id")),
        sa.Column("reasoning", sa.Text(), nullable=False),
        sa.Column("uncertainties", JSONB(), nullable=False),
        sa.Column("analysis_version", sa.String(40), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("source_event_id", "target_event_id", "relation_type", name="uq_event_link_pair_kind"),
        sa.CheckConstraint("source_event_id <> target_event_id", name="ck_event_link_distinct_endpoints"),
        sa.CheckConstraint(
            "(relation_type = 'shared_subject' AND source_event_id < target_event_id AND shared_entity_id IS NOT NULL "
            "AND supporting_impact_id IS NULL AND target_change_id IS NULL) OR "
            "(relation_type = 'precedes' AND shared_entity_id IS NULL AND supporting_impact_id IS NULL AND target_change_id IS NULL) OR "
            "(relation_type = 'possible_influence' AND shared_entity_id IS NULL AND supporting_impact_id IS NOT NULL)",
            name="ck_event_link_kind_fields",
        ),
    )
    op.create_index("ix_event_links_target_event_id", "event_links", ["target_event_id"])


def downgrade() -> None:
    op.drop_table("event_links")
