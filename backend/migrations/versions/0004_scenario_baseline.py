"""Persist scenario snapshots, evaluations and the selected event change."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("scenarios", sa.Column("baseline_snapshot", JSONB(), nullable=True))
    op.add_column("scenarios", sa.Column("baseline_hash", sa.String(64), nullable=True))
    op.add_column("scenarios", sa.Column("result", JSONB(), nullable=True))
    op.add_column("scenarios", sa.Column("revision", sa.Integer(), nullable=True))
    op.add_column("scenarios", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("scenario_variables", sa.Column("event_change_id", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_scenario_variable_change", "scenario_variables", "event_changes", ["event_change_id"], ["id"])


def downgrade():
    op.drop_constraint("fk_scenario_variable_change", "scenario_variables", type_="foreignkey")
    op.drop_column("scenario_variables", "event_change_id")
    for name in ("updated_at", "revision", "result", "baseline_hash", "baseline_snapshot"):
        op.drop_column("scenarios", name)
