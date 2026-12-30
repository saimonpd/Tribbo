"""Cada hora cuenta cuánta gente hay y se lo manda a la API. Solo números, sin nombres ni IDs."""

import asyncio
import logging
from typing import TYPE_CHECKING

from discord.ext import commands

from tribbo.bot.api import ApiError
from tribbo.bot.errors import DISCORD_ERRORS, describe

if TYPE_CHECKING:
    from tribbo.bot.client import TribboBot

logger = logging.getLogger(__name__)

EVERY_SECONDS = 60 * 60
# Tras un fallo se espera menos, para no dejar el día sin contar.
RETRY_SECONDS = 4 * 60
CHUNK_SECONDS = 60


class Stats(commands.Cog):
    def __init__(self, bot: "TribboBot") -> None:
        self.bot = bot
        self._worker: asyncio.Task[None] | None = None

    async def cog_load(self) -> None:
        self._worker = asyncio.create_task(self._run())

    async def cog_unload(self) -> None:
        if self._worker:
            self._worker.cancel()

    async def _run(self) -> None:
        await self.bot.wait_until_ready()
        while True:
            wait = RETRY_SECONDS
            try:
                if await self._send():
                    wait = EVERY_SECONDS
            except ApiError as error:
                logger.warning("No se han guardado las estadísticas: %s", error)
            except DISCORD_ERRORS as error:  # incluye que la lista de miembros tarde demasiado
                logger.warning("No se ha cargado la lista de miembros (%s)", describe(error))
            except Exception:
                # Sin esto, un fallo inesperado dejaría sin estadísticas hasta reiniciar.
                logger.exception("No se han podido contar los miembros")
            await asyncio.sleep(wait)

    async def _send(self) -> bool:
        """Devuelve `False` si todavía no se puede contar."""
        guild = self.bot.home
        if guild is None:
            return False
        if not guild.chunked:  # con la lista a medias saldrían menos personas de las que hay
            async with asyncio.timeout(CHUNK_SECONDS):
                await guild.chunk()
        # El bot siempre es miembro: una lista vacía es que aún no ha llegado.
        if not guild.members:
            return False
        people = [member for member in guild.members if not member.bot]
        role_id = self.bot.config.discord_stream_alerts_role_id
        alerts = sum(1 for member in people if member.get_role(role_id))
        await self.bot.api.save_stats(members=len(people), alerts=alerts)
        return True
