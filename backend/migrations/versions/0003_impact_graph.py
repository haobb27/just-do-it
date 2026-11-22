"""Add event impact details and graph edges without updating historical rows."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "impact_details",
        sa.Column("impact_id", sa.Uuid(), sa.ForeignKey("impact_relations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("target_entity_id", sa.Uuid(), sa.ForeignKey("entities.id"), nullable=True),
        sa.Column("reasoning", sa.Text(), nullable=False),
        sa.Column("uncertainties", JSONB(), nullable=False),
        sa.Column("analysis_version", sa.String(40), nullable=False),
        sa.Column("origin", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "impact_change_links",
        sa.Column("impact_id", sa.Uuid(), sa.ForeignKey("impact_details.impact_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("change_id", sa.Uuid(), sa.ForeignKey("event_changes.id", ondelete="CASCADE"), primary_key=True),
    )
    op.create_index("ix_impact_change_links_change_id", "impact_change_links", ["change_id"])
    op.create_table(
        "impact_parent_links",
        sa.Column("impact_id", sa.Uuid(), sa.ForeignKey("impact_details.impact_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("parent_id", sa.Uuid(), sa.ForeignKey("impact_details.impact_id", ondelete="CASCADE"), primary_key=True),
        sa.CheckConstraint("impact_id <> parent_id", name="ck_impact_no_self_parent"),
    )
    op.create_index("ix_impact_parent_links_parent_id", "impact_parent_links", ["parent_id"])


def downgrade():
    op.drop_table("impact_parent_links")
    op.drop_table("impact_change_links")
    op.drop_table("impact_details")
