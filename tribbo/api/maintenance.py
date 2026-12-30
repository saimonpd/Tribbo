"""Tareas de limpieza que la API repite cada día."""

import asyncio
import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tribbo.core import audit, bot_tasks, member_events, raffles

logger = logging.getLogger(__name__)

DAY = 24 * 60 * 60


async def run_daily(sessions: async_sessionmaker[AsyncSession]) -> None:
    """Borra lo caducado al arrancar y después cada día. Un fallo no detiene las siguientes."""
    while True:
        try:
            async with sessions.begin() as session:
                entries = await audit.delete_expired(session)
                events = await member_events.delete_expired(session)
                await bot_tasks.delete_expired(session)
                await raffles.delete_expired(session)
            logger.info("Limpieza: %s de auditoría y %s de entradas y salidas", entries, events)
        except Exception as error:  # solo el tipo: el mensaje puede llevar datos privados
            logger.error("No se ha podido hacer la limpieza diaria (%s)", type(error).__name__)
        await asyncio.sleep(DAY)
