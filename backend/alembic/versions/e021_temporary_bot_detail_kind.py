"""Add a kind marker to temporary bot details."""

import sqlalchemy as sa

from alembic import op

revision = "e021"
down_revision = "e020"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "temporary_bot_details",
        sa.Column("kind", sa.String(16), nullable=False, server_default="generic"),
    )


def downgrade():
    op.drop_column("temporary_bot_details", "kind")
