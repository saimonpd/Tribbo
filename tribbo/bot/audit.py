"""Envía a la API las acciones de moderación del registro de auditoría de Discord."""

import asyncio
import logging
from datetime import UTC, datetime
from itertools import chain, repeat
from typing import TYPE_CHECKING

import aiohttp
import discord
from discord.ext import commands

from tribbo.bot.api import ApiError
from tribbo.bot.audit_entries import describe, is_own_role_change

if TYPE_CHECKING:
    from tribbo.bot.client import TribboBot

logger = logging.getLogger(__name__)

# Son 10 peticiones a Discord. De sobra para una parada larga en un solo servidor.
MAX_CATCH_UP = 1000
CATCH_UP_WAITS = (2, 10, 30, 120, 300)


class Audit(commands.Cog):
    """Un único trabajador guarda las entradas en orden y se para en el primer fallo.

    Así, la última que tiene la API marca siempre por dónde seguir, aunque el bot se reinicie:
    no quedan huecos en medio. Lo que falte se vuelve a pedir a Discord, que lo guarda 45 días.
    """

    def __init__(self, bot: "TribboBot") -> None:
        self.bot = bot
        # `None` es la orden de ponerse al día.
        self._queue: asyncio.Queue[discord.AuditLogEntry | None] = asyncio.Queue()
        # Si la API no tiene ninguna entrada, se empieza aquí y no se importa lo anterior.
        self._started = discord.utils.time_snowflake(datetime.now(UTC))
        self._worker: asyncio.Task[None] | None = None

    async def cog_load(self) -> None:
        self._worker = asyncio.create_task(self._run())

    async def cog_unload(self) -> None:
        if self._worker:
            self._worker.cancel()

    # «connect» llega antes que cualquier entrada nueva; «ready», segundos después. Con «ready»,
    # una entrada recién llegada podría guardarse antes y taparía las que faltan.
    @commands.Cog.listener()
    async def on_connect(self) -> None:
        self._queue.put_nowait(None)

    @commands.Cog.listener()
    async def on_resumed(self) -> None:
        self._queue.put_nowait(None)

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry) -> None:
        if self.bot.is_home(entry.guild.id):
            self._queue.put_nowait(entry)

    async def _run(self) -> None:
        await self.bot.wait_until_ready()
        while True:
            await self._process(await self._queue.get())

    async def _process(self, entry: discord.AuditLogEntry | None) -> None:
        if entry is not None and await self._save(entry):
            return
        # No se rinde: mientras falte algo, guardar entradas nuevas dejaría un hueco.
        for wait in chain(CATCH_UP_WAITS, repeat(CATCH_UP_WAITS[-1])):
            if await self._catch_up():
                return
            await asyncio.sleep(wait)

    async def _save(self, entry: discord.AuditLogEntry) -> bool:
        """Guarda una entrada. Devuelve `False` si hay que volver a intentarlo más tarde."""
        try:
            if await self._is_own(entry):
                return True
            event = describe(entry)
            if event is not None:
                await self.bot.api.add_audit_event(event)
        except ApiError as error:
            if not error.rejected:
                logger.warning("La auditoría se queda en espera: %s", error)
                return False
            logger.error("La API rechaza la entrada de auditoría %s: %s", entry.id, error)
        except Exception:
            # Una entrada que no se entiende no puede parar todas las demás.
            logger.exception("Entrada de auditoría %s descartada", entry.id)
        return True

    async def _is_own(self, entry: discord.AuditLogEntry) -> bool:
        if entry.user_id != self.bot.user.id:
            return False
        roles = {self.bot.config.discord_stream_alerts_role_id}
        settings = await self.bot.api.get_settings()
        if settings.welcome_role_id:
            roles.add(settings.welcome_role_id)
        return is_own_role_change(entry, self.bot.user.id, roles)

    async def _catch_up(self) -> bool:
        """Guarda lo que ha pasado desde la última entrada. `False` si se ha quedado a medias."""
        guild = self.bot.home
        if guild is None:
            return False
        try:
            last = await self.bot.api.get_last_audit_id()
            # Primero las más nuevas: si hay demasiadas, se pierden las más antiguas y no las de
            # hoy. Pedidas al revés, el límite se gastaría siempre en las mismas.
            entries = [
                entry
                async for entry in guild.audit_logs(
                    limit=MAX_CATCH_UP,
                    after=discord.Object(last or self._started),
                    oldest_first=False,
                )
            ]
        except ApiError as error:
            logger.warning("La auditoría no se ha podido poner al día: %s", error)
            return False
        except discord.Forbidden:
            logger.error("El bot no tiene permiso para ver el registro de auditoría")
            return True
        except (discord.HTTPException, aiohttp.ClientError, OSError) as error:
            logger.warning("Discord no da la auditoría (%s)", type(error).__name__)
            return False
        except Exception:
            # Sin esto, una entrada que discord.py no sabe leer pararía la auditoría para siempre.
            logger.exception("No se ha podido leer la auditoría atrasada")
            return True

        if len(entries) == MAX_CATCH_UP:
            logger.warning("Hay más de %s entradas atrasadas: faltarán las antiguas", MAX_CATCH_UP)
        for entry in reversed(entries):
            if not await self._save(entry):
                return False
        return True
