"""Entradas y salidas del servidor."""

from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from tribbo.core.models import MemberEvent

RETENTION = timedelta(days=365)


def record(
    session: AsyncSession, *, member_id: int, kind: Literal["join", "leave"], occurred_at: datetime
) -> MemberEvent:
    event = MemberEvent(member_id=member_id, kind=kind, occurred_at=occurred_at)
    session.add(event)
    return event


async def delete_expired(session: AsyncSession, now: datetime | None = None) -> int:
    """Borra lo que tiene más de un año y devuelve cuántas entradas eran."""
    limit = (now or datetime.now(UTC)) - RETENTION
    result = await session.execute(delete(MemberEvent).where(MemberEvent.occurred_at < limit))
    return result.rowcount
