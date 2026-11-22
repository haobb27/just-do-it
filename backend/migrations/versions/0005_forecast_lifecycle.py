"""Add versioned forecasts, source datasets, outcome review history and backtests."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("forecasts", sa.Column("definition", JSONB(), nullable=True))
    for name, target in (("impact_id", "impact_relations"), ("scenario_id", "scenarios")):
        op.add_column("forecasts", sa.Column(name, sa.Uuid(), nullable=True))
        op.create_foreign_key(f"fk_forecasts_{name}", "forecasts", target, [name], ["id"])
    op.create_table(
        "forecast_datasets",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_id", sa.Uuid(), sa.ForeignKey("sources.id"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("data", JSONB(), nullable=False),
    )
    op.create_table(
        "forecast_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("forecast_id", sa.Uuid(), sa.ForeignKey("forecasts.id"), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), sa.ForeignKey("forecast_datasets.id"), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("data", JSONB(), nullable=False),
        sa.UniqueConstraint("forecast_id", "version", name="uq_forecast_version"),
    )
    op.create_table(
        "forecast_reviews",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("forecast_id", sa.Uuid(), sa.ForeignKey("forecasts.id"), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("data", JSONB(), nullable=False),
        sa.UniqueConstraint("forecast_id", "sequence", name="uq_forecast_review_sequence"),
    )
    op.create_table(
        "forecast_backtests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), sa.ForeignKey("forecast_datasets.id"), nullable=False),
        sa.Column("data", JSONB(), nullable=False),
    )
    op.create_index("ix_forecast_backtests_dataset_id", "forecast_backtests", ["dataset_id"])


def downgrade():
    for table in ("forecast_backtests", "forecast_reviews", "forecast_versions", "forecast_datasets"):
        op.drop_table(table)
    for name in ("scenario_id", "impact_id"):
        op.drop_constraint(f"fk_forecasts_{name}", "forecasts", type_="foreignkey")
        op.drop_column("forecasts", name)
    op.drop_column("forecasts", "definition")
