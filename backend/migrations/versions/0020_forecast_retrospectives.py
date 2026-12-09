"""Append-only post-resolution forecast error retrospective log."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "forecast_retrospectives",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("forecast_id", sa.Uuid(), sa.ForeignKey("forecasts.id"), nullable=False),
        sa.Column("outcome", sa.String(40), nullable=False),
        sa.Column("brier_score", sa.Numeric(8, 6)),
        sa.Column("error_category", sa.String(40), nullable=False),
        sa.Column("reviewer", sa.String(120), nullable=False),
        sa.Column("root_cause", sa.Text(), nullable=False),
        sa.Column("lesson_learned", sa.Text(), nullable=False),
        sa.Column("evidence_snapshot", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint(
            "error_category IN ('accurate','timing_mismatch','direction_error',"
            "'assumption_invalidated','external_shock','data_unavailable','overconfident')",
            name="ck_forecast_retrospective_category",
        ),
    )
    op.create_index("ix_forecast_retrospectives_forecast_id", "forecast_retrospectives", ["forecast_id"])


def downgrade():
    op.drop_index("ix_forecast_retrospectives_forecast_id", table_name="forecast_retrospectives")
    op.drop_table("forecast_retrospectives")
