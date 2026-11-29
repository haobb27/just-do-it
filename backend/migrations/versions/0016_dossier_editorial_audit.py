"""Add an append-only editorial audit and reversible membership visibility."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "dossier_actions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), sa.ForeignKey("event_dossiers.id")),
        sa.Column("other_dossier_id", sa.Uuid(), sa.ForeignKey("event_dossiers.id")),
        sa.Column("candidate_id", sa.Uuid(), sa.ForeignKey("news_matches.id")),
        sa.Column("reverses_id", sa.Uuid(), sa.ForeignKey("dossier_actions.id"), unique=True),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.CheckConstraint("kind IN ('merge','review','split','undo','brief')", name="ck_dossier_action_kind"),
    )
    op.create_index("ix_dossier_actions_dossier_time", "dossier_actions", ["dossier_id", "created_at"])
    op.create_index("ix_dossier_actions_other_time", "dossier_actions", ["other_dossier_id", "created_at"])
    op.create_table(
        "dossier_visibility",
        sa.Column("dossier_id", sa.Uuid(), primary_key=True),
        sa.Column("news_id", sa.Uuid(), primary_key=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["dossier_id", "news_id"], ["dossier_articles.dossier_id", "dossier_articles.news_id"]),
    )


def downgrade():
    op.drop_table("dossier_visibility")
    op.drop_table("dossier_actions")
