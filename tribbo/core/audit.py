"""Registro de auditoría: quién hizo qué y cuándo."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import delete, func, select, tuple_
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


@dataclass(frozen=True)
class Filters:
    """Lo que se puede pedir al registro. Lo vacío no filtra."""

    actions: tuple[str, ...] = ()
    source: Source | None = None
    person_id: int | None = None  # quien lo hizo o a quien le pasó
    since: datetime | None = None
    until: datetime | None = None


async def search(
    session: AsyncSession, filters: Filters, *, before_id: int | None = None, limit: int = 50
) -> list[AuditEntry]:
    """Entradas de la más reciente a la más antigua. `before_id` pide la página siguiente."""
    query = select(AuditEntry).order_by(AuditEntry.created_at.desc(), AuditEntry.id.desc())
    if filters.actions:
        query = query.where(AuditEntry.action.in_(filters.actions))
    if filters.source:
        query = query.where(AuditEntry.source == filters.source)
    if filters.person_id:
        person = filters.person_id
        query = query.where((AuditEntry.actor_id == person) | (AuditEntry.target_id == person))
    if filters.since:
        query = query.where(AuditEntry.created_at >= filters.since)
    if filters.until:
        query = query.where(AuditEntry.created_at < filters.until)
    if before_id is not None:
        # El orden es por fecha: las entradas recuperadas tras un corte tienen un ID más nuevo.
        last = await session.get(AuditEntry, before_id)
        if last is not None:
            place = tuple_(AuditEntry.created_at, AuditEntry.id)
            query = query.where(place < (last.created_at, last.id))
    return list(await session.scalars(query.limit(limit)))
