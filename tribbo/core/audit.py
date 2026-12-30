"""Registro de auditoría: quién hizo qué y cuándo."""

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tribbo.core.models import AuditEntry

RETENTION = timedelta(days=90)

Source = Literal["discord", "web"]


def record(
    session: AsyncSession,
    *,
    source: Source,
    action: str,
    actor_id: int | None = None,
    target_id: int | None = None,
    details: dict[str, Any] | None = None,
    created_at: datetime | None = None,
    discord_entry_id: int | None = None,
) -> AuditEntry:
    """Apunta una acción. Se guarda en la misma transacción que el cambio que describe.

    `details` no debe llevar contenido de mensajes, correos ni IPs.
    """
    entry = AuditEntry(
        source=source,
        action=action,
        actor_id=actor_id,
        target_id=target_id,
        details=details or {},
        discord_entry_id=discord_entry_id,
    )
    if created_at is not None:
        entry.created_at = created_at
    session.add(entry)
    return entry


async def last_discord_entry_id(session: AsyncSession) -> int | None:
    """Última entrada de Discord apuntada: desde ahí se pone al día el bot al arrancar."""
    return await session.scalar(select(func.max(AuditEntry.discord_entry_id)))


async def is_recorded(session: AsyncSession, discord_entry_id: int) -> bool:
    query = select(AuditEntry.id).where(AuditEntry.discord_entry_id == discord_entry_id)
    return await session.scalar(query) is not None


async def delete_expired(session: AsyncSession, now: datetime | None = None) -> int:
    """Borra lo que supera el plazo de conservación y devuelve cuántas entradas eran."""
    limit = (now or datetime.now(UTC)) - RETENTION
    result = await session.execute(delete(AuditEntry).where(AuditEntry.created_at < limit))
    return result.rowcount
