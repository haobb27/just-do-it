"""Auto-recorded prediction accuracy tracking table (3-4 day self-verification loop + market ticker anchor)."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "prediction_checks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("events.id", ondelete="CASCADE"), nullable=False),
        sa.Column("impact_id", sa.Uuid(), sa.ForeignKey("impact_relations.id", ondelete="CASCADE"), nullable=True),
        sa.Column("event_title", sa.String(300), nullable=False),
        sa.Column("target", sa.String(160), nullable=False),
        sa.Column("prediction_text", sa.Text(), nullable=False),
        sa.Column("direction", sa.String(20), nullable=False, server_default="unknown"),
        sa.Column("depth_layer", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("predicted_probability", sa.Integer(), nullable=False, server_default="65"),
        sa.Column("mapped_tickers", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("baseline_prices", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("latest_prices", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("check_interval_days", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("next_check_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("check_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(30), nullable=False, server_default="tracking"),
        sa.Column("verdict_summary", sa.Text(), nullable=True),
        sa.Column("matched_evidence", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("predicted_probability >= 5 AND predicted_probability <= 92", name="ck_pred_check_prob_range"),
        sa.CheckConstraint(
            "status IN ('tracking','verified_hit','verified_partial','verified_miss','inconclusive')",
            name="ck_pred_check_status",
        ),
        sa.UniqueConstraint("event_id", "impact_id", name="uq_prediction_checks_event_impact"),
    )
    op.create_index("ix_prediction_checks_next_check_at", "prediction_checks", ["next_check_at"])
    op.create_index("ix_prediction_checks_event_id", "prediction_checks", ["event_id"])


def downgrade():
    op.drop_index("ix_prediction_checks_event_id", table_name="prediction_checks")
    op.drop_index("ix_prediction_checks_next_check_at", table_name="prediction_checks")
    op.drop_table("prediction_checks")
