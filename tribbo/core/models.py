"""Tablas de la base de datos."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, CheckConstraint, DateTime, Identity, Integer, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tribbo.core.database import Base

# Los tests rápidos usan SQLite, que no tiene estos tipos.
BigId = BigInteger().with_variant(Integer, "sqlite")
Json = JSONB().with_variant(JSON, "sqlite")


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
