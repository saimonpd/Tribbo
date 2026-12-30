"""Ajustes del servidor, entradas y salidas, y origen de la auditoría"""

import sqlalchemy as sa
from alembic import op

revision = "c0ecd42b5830"
down_revision = "7fe5e2be4118"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "member_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind in ('join', 'leave')", name=op.f("member_events_kind_check")),
        sa.PrimaryKeyConstraint("id", name=op.f("member_events_pkey")),
        schema="tribbo",
    )
    op.create_index(
        op.f("member_events_member_id_occurred_at_idx"),
        "member_events",
        ["member_id", "occurred_at"],
        unique=False,
        schema="tribbo",
    )
    op.create_index(
        op.f("member_events_occurred_at_idx"),
        "member_events",
        ["occurred_at"],
        unique=False,
        schema="tribbo",
    )
    op.create_table(
        "server_settings",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("welcome_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("welcome_role_id", sa.BigInteger(), nullable=True),
        sa.Column("welcome_message", sa.Text(), nullable=False),
        sa.Column("raffles_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("streams_channel_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint("id = 1", name=op.f("server_settings_single_row_check")),
        sa.PrimaryKeyConstraint("id", name=op.f("server_settings_pkey")),
        schema="tribbo",
    )
    op.add_column(
        "audit_entries",
        sa.Column("discord_entry_id", sa.BigInteger(), nullable=True),
        schema="tribbo",
    )
    op.create_unique_constraint(
        op.f("audit_entries_discord_entry_id_key"),
        "audit_entries",
        ["discord_entry_id"],
        schema="tribbo",
    )
    op.execute("alter table tribbo.member_events enable row level security")
    op.execute("alter table tribbo.server_settings enable row level security")
    op.execute(
        "insert into tribbo.server_settings (id, welcome_message) values (1, "
        "'¡Hola, {nombre}! Te damos la bienvenida a {servidor}. Pasa y ponte a gusto.')"
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("audit_entries_discord_entry_id_key"), "audit_entries", schema="tribbo", type_="unique"
    )
    op.drop_column("audit_entries", "discord_entry_id", schema="tribbo")
    op.drop_table("server_settings", schema="tribbo")
    op.drop_index(
        op.f("member_events_occurred_at_idx"), table_name="member_events", schema="tribbo"
    )
    op.drop_index(
        op.f("member_events_member_id_occurred_at_idx"), table_name="member_events", schema="tribbo"
    )
    op.drop_table("member_events", schema="tribbo")
