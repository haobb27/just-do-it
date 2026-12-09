"""Paper trading positions table for forward-looking quant signal verification."""
import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "paper_positions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("event_id", sa.Uuid(), sa.ForeignKey("events.id", ondelete="SET NULL"), nullable=True),
        sa.Column("event_title", sa.String(300), nullable=False, server_default=""),
        sa.Column("ticker", sa.String(20), nullable=False),
        sa.Column("name_zh", sa.String(80), nullable=False, server_default=""),
        sa.Column("sector", sa.String(60), nullable=False, server_default="全球资产"),
        sa.Column("currency", sa.String(12), nullable=False, server_default="USD"),
        sa.Column("side", sa.String(10), nullable=False, server_default="long"),
        sa.Column("notional_usd", sa.Numeric(12, 2), nullable=False, server_default="10000.00"),
        sa.Column("predicted_probability", sa.Integer(), nullable=False, server_default="65"),
        sa.Column("target_hold_days", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("entry_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("exit_price", sa.Numeric(14, 4), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="open"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("side IN ('long','short')", name="ck_paper_pos_side"),
        sa.CheckConstraint("status IN ('open','closed')", name="ck_paper_pos_status"),
        sa.CheckConstraint("notional_usd > 0", name="ck_paper_pos_notional"),
    )
    op.create_index("ix_paper_positions_event_id", "paper_positions", ["event_id"])
    op.create_index("ix_paper_positions_ticker", "paper_positions", ["ticker"])
    op.create_index("ix_paper_positions_status", "paper_positions", ["status"])


def downgrade():
    op.drop_index("ix_paper_positions_status", table_name="paper_positions")
    op.drop_index("ix_paper_positions_ticker", table_name="paper_positions")
    op.drop_index("ix_paper_positions_event_id", table_name="paper_positions")
    op.drop_table("paper_positions")
