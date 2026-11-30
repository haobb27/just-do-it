"""Append-only human decisions on frozen impact evidence."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "impact_reviews",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("impact_id", sa.Uuid(), sa.ForeignKey("impact_relations.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("decision", sa.String(30), nullable=False),
        sa.Column("reviewer", sa.String(120), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.UniqueConstraint("impact_id", "version", name="uq_impact_review_version"),
    )


def downgrade():
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM impact_reviews) OR EXISTS
            (SELECT FROM forecasts WHERE definition->'admission' IS NOT NULL AND definition->'admission' <> 'null'::jsonb
             OR status IN ('draft','pending_review','simulation') AND definition IS NOT NULL)
        THEN RAISE EXCEPTION 'Preserve B1.4 review and draft records before downgrade'; END IF;
    END $$""")
    op.drop_table("impact_reviews")
