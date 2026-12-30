"""Esquema privado y registro de auditoría"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "7fe5e2be4118"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_entries",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=True),
        sa.Column("target_id", sa.BigInteger(), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint("source in ('discord', 'web')", name=op.f("audit_entries_source_check")),
        sa.PrimaryKeyConstraint("id", name=op.f("audit_entries_pkey")),
        schema="tribbo",
    )
    op.create_index(
        op.f("audit_entries_created_at_idx"), "audit_entries", ["created_at"], schema="tribbo"
    )
    # Sin políticas: solo entra la API, que se conecta como dueña de las tablas.
    op.execute("alter table tribbo.audit_entries enable row level security")
    op.execute("alter table tribbo.alembic_version enable row level security")


def downgrade() -> None:
    op.execute("alter table tribbo.alembic_version disable row level security")
    op.drop_table("audit_entries", schema="tribbo")
