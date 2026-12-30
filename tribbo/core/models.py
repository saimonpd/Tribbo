"""Tablas de la base de datos."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    Identity,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tribbo.core.database import Base

# Los tests rápidos usan SQLite, que no tiene estos tipos.
BigId = BigInteger().with_variant(Integer, "sqlite")
Json = JSONB().with_variant(JSON, "sqlite")

DEFAULT_WELCOME = "¡Hola, {nombre}! Te damos la bienvenida a {servidor}. Pasa y ponte a gusto."


class AuditEntry(Base):
    """Una acción de moderación o un cambio hecho por un admin. No se edita nunca."""

    __tablename__ = "audit_entries"
    __table_args__ = (CheckConstraint("source in ('discord', 'web')", name="source"),)

    id: Mapped[int] = mapped_column(BigId, Identity(always=True), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    source: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    # IDs de Discord. Vacíos si la acción no tiene autor o destinatario conocido.
    actor_id: Mapped[int | None] = mapped_column(BigInteger)
    target_id: Mapped[int | None] = mapped_column(BigInteger)
    details: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    # Entrada original en Discord. Evita apuntarla dos veces si el bot se reinicia.
    discord_entry_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)


class ServerSettings(Base):
    """Ajustes que los admins cambian desde la web. Una sola fila."""

    __tablename__ = "server_settings"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False, default=1)
    # Sin canal, esa función está apagada.
    welcome_channel_id: Mapped[int | None] = mapped_column(BigInteger)
    welcome_role_id: Mapped[int | None] = mapped_column(BigInteger)
    welcome_message: Mapped[str] = mapped_column(Text, default=DEFAULT_WELCOME)
    raffles_channel_id: Mapped[int | None] = mapped_column(BigInteger)
    streams_channel_id: Mapped[int | None] = mapped_column(BigInteger)


class MemberEvent(Base):
    """Una entrada o salida del servidor. Sirve para las estadísticas."""

    __tablename__ = "member_events"
    __table_args__ = (
        CheckConstraint("kind in ('join', 'leave')", name="kind"),
        UniqueConstraint("member_id", "kind", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigId, Identity(always=True), primary_key=True)
    member_id: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
