"""Add observed response counts without changing stored historical attempts."""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("source_fetch_attempts", sa.Column("returned", sa.Integer(), nullable=True))
    op.add_column("source_fetch_attempts", sa.Column("pages", sa.Integer(), nullable=True))


def downgrade():
    op.drop_column("source_fetch_attempts", "pages")
    op.drop_column("source_fetch_attempts", "returned")
