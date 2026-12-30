"""Directos de Twitch"""

import sqlalchemy as sa
from alembic import op

revision = "25cb46d6efd0"
down_revision = "3f58ec334761"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "streams",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("twitch_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("game", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_resumed", sa.Boolean(), nullable=False),
        sa.Column("announced_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("streams_pkey")),
        sa.UniqueConstraint("twitch_id", name=op.f("streams_twitch_id_key")),
        schema="tribbo",
    )
    op.create_index(
        op.f("streams_started_at_idx"), "streams", ["started_at"], unique=False, schema="tribbo"
    )
    op.execute("alter table tribbo.streams enable row level security")


def downgrade() -> None:
    op.drop_index(op.f("streams_started_at_idx"), table_name="streams", schema="tribbo")
    op.drop_table("streams", schema="tribbo")
