"""Sorteos y cola de tareas del bot"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "3f58ec334761"
down_revision = "c0ecd42b5830"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bot_tasks",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("bot_tasks_pkey")),
        schema="tribbo",
    )
    op.create_index(
        "bot_tasks_pending_idx",
        "bot_tasks",
        ["id"],
        unique=False,
        schema="tribbo",
        postgresql_where=sa.text("done_at is null"),
    )
    op.create_table(
        "raffles",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("prize", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("subs_only", sa.Boolean(), nullable=False),
        sa.Column("winners", sa.Integer(), nullable=False),
        sa.Column("claim_hours", sa.Integer(), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=True),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "status in ('open', 'closed', 'drawn', 'cancelled')", name=op.f("raffles_status_check")
        ),
        sa.CheckConstraint("claim_hours between 1 and 168", name=op.f("raffles_claim_hours_check")),
        sa.CheckConstraint("winners between 1 and 10", name=op.f("raffles_winners_check")),
        sa.PrimaryKeyConstraint("id", name=op.f("raffles_pkey")),
        schema="tribbo",
    )
    op.create_index(
        "raffles_pending_idx",
        "raffles",
        ["ends_at"],
        unique=False,
        schema="tribbo",
        postgresql_where=sa.text("status in ('open', 'closed')"),
    )
    op.create_table(
        "raffle_draws",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("raffle_id", sa.BigInteger(), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("drawn_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("drawn_by", sa.BigInteger(), nullable=True),
        sa.Column("claim_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["raffle_id"],
            ["tribbo.raffles.id"],
            name=op.f("raffle_draws_raffle_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("raffle_draws_pkey")),
        schema="tribbo",
    )
    op.create_index(
        op.f("raffle_draws_raffle_id_idx"),
        "raffle_draws",
        ["raffle_id"],
        unique=False,
        schema="tribbo",
    )
    op.create_table(
        "raffle_entries",
        sa.Column("raffle_id", sa.BigInteger(), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["raffle_id"],
            ["tribbo.raffles.id"],
            name=op.f("raffle_entries_raffle_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("raffle_id", "member_id", name=op.f("raffle_entries_pkey")),
        schema="tribbo",
    )
    op.execute("alter table tribbo.bot_tasks enable row level security")
    op.execute("alter table tribbo.raffles enable row level security")
    op.execute("alter table tribbo.raffle_draws enable row level security")
    op.execute("alter table tribbo.raffle_entries enable row level security")


def downgrade() -> None:
    op.drop_table("raffle_entries", schema="tribbo")
    op.drop_index(op.f("raffle_draws_raffle_id_idx"), table_name="raffle_draws", schema="tribbo")
    op.drop_table("raffle_draws", schema="tribbo")
    op.drop_index(
        "raffles_pending_idx",
        table_name="raffles",
        schema="tribbo",
        postgresql_where=sa.text("status in ('open', 'closed')"),
    )
    op.drop_table("raffles", schema="tribbo")
    op.drop_index(
        "bot_tasks_pending_idx",
        table_name="bot_tasks",
        schema="tribbo",
        postgresql_where=sa.text("done_at is null"),
    )
    op.drop_table("bot_tasks", schema="tribbo")
