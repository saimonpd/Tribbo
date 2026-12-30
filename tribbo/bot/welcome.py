"""Bienvenida: rol, saludo en grupo y registro de entradas y salidas."""

import asyncio
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

import discord
from discord.ext import commands

from tribbo.bot.api import ApiError, ServerSettings, retry
from tribbo.bot.errors import DISCORD_ERRORS, describe
from tribbo.bot.greetings import greet

if TYPE_CHECKING:
    from tribbo.bot.client import TribboBot

logger = logging.getLogger(__name__)

GREETING_DELAY = 10


class Welcome(commands.Cog):
    def __init__(self, bot: "TribboBot") -> None:
        self.bot = bot
        # Un dict en vez de un set para saludar en orden de llegada.
        self._waiting: dict[int, None] = {}
        self._timer: asyncio.Task[None] | None = None

    def stop_waiting(self) -> None:
        """Al apagar no se espera a que venza el temporizador: saluda `cog_unload`."""
        if self._timer is not None:
            self._timer.cancel()

    async def cog_unload(self) -> None:
        # Al apagar no se deja a nadie sin saludo.
        if self._waiting:
            await self._greet(await self.bot.api.get_settings())

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot or not self.bot.is_home(member.guild.id):
            return
        self._record(member.id, "join", member.joined_at or datetime.now(UTC))
        # Con las normas sin aceptar no puede escribir: se le recibe cuando las acepte.
        if not member.pending:
            self._receive(member)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if after.bot or not self.bot.is_home(after.guild.id):
            return
        if before.pending and not after.pending:
            self._receive(after)

    # La versión «raw» llega siempre; la normal, solo si discord.py recordaba a la persona.
    @commands.Cog.listener()
    async def on_raw_member_remove(self, event: discord.RawMemberRemoveEvent) -> None:
        if event.user.bot or not self.bot.is_home(event.guild_id):
            return
        self._waiting.pop(event.user.id, None)
        self._record(event.user.id, "leave", datetime.now(UTC))

    def _record(self, member_id: int, kind: Literal["join", "leave"], when: datetime) -> None:
        self.bot.run_in_background(self._send_event(member_id, kind, when))

    async def _send_event(
        self, member_id: int, kind: Literal["join", "leave"], when: datetime
    ) -> None:
        try:
            await retry(lambda: self.bot.api.add_member_event(member_id, kind, when))
        except ApiError as error:
            logger.error("Se ha perdido un evento «%s»: %s", kind, error)

    def _receive(self, member: discord.Member) -> None:
        """Da el rol y apunta a la persona para el próximo saludo."""
        self.bot.run_in_background(self._give_role(member))
        self._waiting[member.id] = None
        if self._timer is None:
            self._timer = self.bot.run_in_background(self._greet_later())

    async def _give_role(self, member: discord.Member) -> None:
        try:
            settings = await retry(self.bot.api.get_settings)
            if settings.welcome_role_id:
                role = discord.Object(settings.welcome_role_id)
                await member.add_roles(role, reason="Rol de bienvenida")
        except ApiError as error:
            logger.error("Alguien se queda sin rol de bienvenida: %s", error)
        except discord.Forbidden:
            logger.error("El bot no puede dar el rol de bienvenida: revisa el orden de los roles")
        except DISCORD_ERRORS as error:  # por ejemplo, si ya se ha ido
            logger.warning("No se ha dado el rol de bienvenida (%s)", describe(error))

    async def _greet_later(self) -> None:
        try:
            await asyncio.sleep(GREETING_DELAY)
            settings = await retry(self.bot.api.get_settings)
        except ApiError as error:
            logger.error("No se puede saludar: %s", error)
            self._waiting.clear()
            return
        finally:
            self._timer = None  # desde aquí ya no se puede cortar: el saludo está saliendo
        await self._greet(settings)

    async def _greet(self, settings: ServerSettings) -> None:
        member_ids = list(self._waiting)
        self._waiting.clear()
        guild = self.bot.home
        if not member_ids or settings.welcome_channel_id is None or guild is None:
            return
        channel = guild.get_channel(settings.welcome_channel_id)
        if channel is None:
            logger.error("El canal de bienvenida no existe o el bot no puede verlo")
            return
        text, mentioned = greet(member_ids, settings.welcome_message, guild.name)
        mentions = discord.AllowedMentions(
            everyone=False,
            roles=False,
            replied_user=False,
            users=[discord.Object(member_id) for member_id in mentioned],
        )
        try:
            await channel.send(text, allowed_mentions=mentions, view=self.bot.alerts_view)
        except DISCORD_ERRORS as error:
            logger.error("No se ha enviado el saludo (%s)", describe(error))
