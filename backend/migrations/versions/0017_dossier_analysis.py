"""Version dossier analyses without changing the identity of single-news events."""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("events", sa.Column("analysis_dossier_id", sa.Uuid(), nullable=True))
    op.add_column("events", sa.Column("analysis_key", sa.String(64), nullable=True))
    op.create_foreign_key("fk_events_analysis_dossier", "events", "event_dossiers", ["analysis_dossier_id"], ["id"])
    op.create_unique_constraint("uq_events_dossier_analysis", "events", ["analysis_dossier_id", "analysis_key"])
    op.create_check_constraint("ck_events_dossier_analysis_pair", "events",
                               "(analysis_dossier_id IS NULL) = (analysis_key IS NULL)")
    op.drop_constraint("events_news_item_id_key", "events", type_="unique")
    op.create_index("uq_events_single_news", "events", ["news_item_id"], unique=True,
                    postgresql_where=sa.text("analysis_dossier_id IS NULL"))


def downgrade():
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM events WHERE analysis_dossier_id IS NOT NULL) THEN
            RAISE EXCEPTION 'Archive dossier analysis versions before downgrading to 0016';
        END IF;
    END $$""")
    op.drop_index("uq_events_single_news", table_name="events")
    op.create_unique_constraint("events_news_item_id_key", "events", ["news_item_id"])
    op.drop_constraint("ck_events_dossier_analysis_pair", "events", type_="check")
    op.drop_constraint("uq_events_dossier_analysis", "events", type_="unique")
    op.drop_constraint("fk_events_analysis_dossier", "events", type_="foreignkey")
    op.drop_column("events", "analysis_key")
    op.drop_column("events", "analysis_dossier_id")
