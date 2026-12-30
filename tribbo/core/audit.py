"""Registro de auditoría: quién hizo qué y cuándo."""

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from tribbo.core.models import AuditEntry

RETENTION = timedelta(days=90)


def record(
    session: AsyncSession,
    *,
    source: Literal["discord", "web"],
    action: str,
    actor_id: int | None = None,
    target_id: int | None = None,
    details: dict[str, Any] | None = None,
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
    )
    session.add(entry)
    return entry


async def delete_expired(session: AsyncSession, now: datetime | None = None) -> int:
    """Borra lo que supera el plazo de conservación y devuelve cuántas entradas eran."""
    limit = (now or datetime.now(UTC)) - RETENTION
    result = await session.execute(delete(AuditEntry).where(AuditEntry.created_at < limit))
    return result.rowcount
