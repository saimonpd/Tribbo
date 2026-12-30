"""Foto diaria del servidor"""

import sqlalchemy as sa
from alembic import op

revision = "5f1c55fb6d59"
down_revision = "25cb46d6efd0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "daily_stats",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("members", sa.Integer(), nullable=False),
        sa.Column("alerts", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("day", name=op.f("daily_stats_pkey")),
        schema="tribbo",
    )
    op.execute("alter table tribbo.daily_stats enable row level security")


def downgrade() -> None:
    op.drop_table("daily_stats", schema="tribbo")
