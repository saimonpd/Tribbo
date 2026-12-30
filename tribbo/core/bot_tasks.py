"""Cola de tareas que la API deja al bot."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from tribbo.core.models import BotTask

# Publicar algo con más de un día de retraso confunde más que ayuda.
EXPIRES = timedelta(days=1)


def add(session: AsyncSession, kind: str, **payload: Any) -> None:
    """Se guarda en la misma transacción que el cambio que la provoca."""
    session.add(BotTask(kind=kind, payload=payload))


async def pending(
    session: AsyncSession, *, limit: int = 100, now: datetime | None = None
) -> list[BotTask]:
    since = (now or datetime.now(UTC)) - EXPIRES
    query = (
        select(BotTask)
        .where(BotTask.done_at.is_(None), BotTask.created_at >= since)
        .order_by(BotTask.id)
        .limit(limit)
    )
    return list(await session.scalars(query))


async def finish(session: AsyncSession, task_id: int) -> None:
    query = update(BotTask).where(BotTask.id == task_id, BotTask.done_at.is_(None))
    await session.execute(query.values(done_at=datetime.now(UTC)))


async def delete_expired(session: AsyncSession, now: datetime | None = None) -> int:
    limit = (now or datetime.now(UTC)) - EXPIRES
    result = await session.execute(delete(BotTask).where(BotTask.created_at < limit))
    return result.rowcount
