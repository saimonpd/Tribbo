"""El bot de Discord. Cada función va en su propio cog, que se añade en `setup_hook`."""

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

import discord
from discord.ext import commands

from tribbo.bot.alerts import AlertsView
from tribbo.bot.api import ApiClient
from tribbo.bot.audit import Audit
from tribbo.bot.raffle_commands import RaffleCommands
from tribbo.bot.raffles import Raffles
from tribbo.bot.stats import Stats
from tribbo.bot.streams import Streams
from tribbo.bot.tasks import Tasks
from tribbo.bot.welcome import Welcome
from tribbo.core.config import Settings

logger = logging.getLogger(__name__)

SHUTDOWN_SECONDS = 5


class TribboBot(commands.Bot):
    def __init__(self, config: Settings, api: ApiClient, *, sync_commands: bool = False) -> None:
        super().__init__(
            # Solo hay comandos de barra: este prefijo es obligatorio, pero no se usa.
            command_prefix=commands.when_mentioned,
            help_command=None,
            intents=discord.Intents(guilds=True, members=True, moderation=True),
            allowed_mentions=discord.AllowedMentions.none(),
            max_messages=None,
        )
        self.config = config
        self.api = api
        self.alerts_view = AlertsView(config.discord_stream_alerts_role_id)
        self._sync_commands = sync_commands
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def home(self) -> discord.Guild | None:
        """El único servidor que atiende el bot."""
        return self.get_guild(self.config.discord_guild_id)

    def is_home(self, guild_id: int) -> bool:
        return guild_id == self.config.discord_guild_id

    async def setup_hook(self) -> None:
        self.add_view(self.alerts_view)
        guild = discord.Object(self.config.discord_guild_id)
        raffles = Raffles(self)
        streams = Streams(self)
        # Cada función que recibe tareas de la API añade aquí las suyas.
        tasks = Tasks(self, raffles.task_handlers | streams.task_handlers)
        cogs = (
            Welcome(self),
            Audit(self),
            raffles,
            RaffleCommands(self),
            streams,
            tasks,
            Stats(self),
        )
        for cog in cogs:
            await self.add_cog(cog, guild=guild)
        if self._sync_commands:
            try:
                synced = await self.tree.sync(guild=guild)
                logger.info("Comandos sincronizados: %s", len(synced))
            except discord.HTTPException as error:
                logger.error("No se han sincronizado los comandos (código %s)", error.code)

    async def on_ready(self) -> None:
        if self.home is None:
            logger.error("El bot no está en el servidor de DISCORD_GUILD_ID: invítalo")
        else:
            logger.info("Bot conectado")
        for guild in self.guilds:
            await self.on_guild_join(guild)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        if not self.is_home(guild.id):
            logger.warning("El bot está en otro servidor (%s) y lo ignora", guild.id)

    def run_in_background(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        """Lanza una tarea sin esperarla. Al apagar se le dan unos segundos para acabar."""
        task = asyncio.create_task(work)
        # asyncio no guarda las tareas: sin esta referencia podrían desaparecer a medias.
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def close(self) -> None:
        if isinstance(welcome := self.get_cog("Welcome"), Welcome):
            welcome.stop_waiting()
        if self._tasks:
            _, unfinished = await asyncio.wait(self._tasks, timeout=SHUTDOWN_SECONDS)
            for task in unfinished:
                task.cancel()
            if unfinished:
                logger.warning("Tareas sin acabar al apagar: %s", len(unfinished))
                await asyncio.wait(unfinished)
        await super().close()
