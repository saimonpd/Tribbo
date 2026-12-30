"""Tareas de limpieza que la API repite cada día."""

import asyncio
import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tribbo.core import audit

logger = logging.getLogger(__name__)

DAY = 24 * 60 * 60


async def run_daily(sessions: async_sessionmaker[AsyncSession]) -> None:
    """Borra lo caducado al arrancar y después cada día. Un fallo no detiene las siguientes."""
    while True:
        try:
            async with sessions.begin() as session:
                deleted = await audit.delete_expired(session)
            logger.info("Auditoría: %s entradas caducadas borradas", deleted)
        except Exception as error:  # solo el tipo: el mensaje puede llevar datos privados
            logger.error("No se ha podido limpiar la auditoría (%s)", type(error).__name__)
        await asyncio.sleep(DAY)
