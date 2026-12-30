"""Sorteos en Discord: mensaje, resultado y botones. Las reglas están en la API."""

import asyncio
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import aiohttp
import discord
from discord.ext import commands

from tribbo.bot.api import ApiError
from tribbo.bot.raffle_data import Raffle
from tribbo.bot.raffle_texts import (
    CLAIM_FAILED,
    CLAIMED,
    JOIN_ANSWERS,
    JOIN_FAILED,
    announce,
    describe,
)
from tribbo.bot.raffle_views import ClaimButton, JoinButton, answer, build_embed, with_button
from tribbo.bot.tasks import TaskHandler, explain
from tribbo.core.raffles import JoinResult

if TYPE_CHECKING:
    from tribbo.bot.client import TribboBot

logger = logging.getLogger(__name__)

COUNTER_SECONDS = 5


class Raffles(commands.Cog):
    def __init__(self, bot: "TribboBot") -> None:
        self.bot = bot
        self.task_handlers: dict[str, TaskHandler] = {
            "raffle.refresh": self._on_refresh,
            "raffle.winners": self._on_winners,
        }
        # De una en una: si dos coincidieran, la más antigua podría quedar encima o publicarse dos.
        self._refreshing = asyncio.Lock()
        # Mensajes publicados que la API aún no sabe: (canal, mensaje) de cada sorteo.
        self._unsaved: dict[int, tuple[int, int]] = {}
        # Resultados ya anunciados que la API aún no sabe.
        self._announced: set[tuple[int, ...]] = set()
        # Sorteos con el contador pendiente de actualizar.
        self._counting: set[int] = set()

    async def cog_load(self) -> None:
        self.bot.add_dynamic_items(JoinButton, ClaimButton)

    # Botones

    async def join(self, interaction: discord.Interaction, raffle_id: int) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            result = await self.bot.api.join_raffle(raffle_id, interaction.user.id)
        except ApiError as error:
            if error.detail is None:
                logger.warning("Alguien no ha podido participar: %s", error)
            await answer(interaction, error.detail or JOIN_FAILED)
            return
        # Si ya está cerrado y aún se ve el botón, el mensaje se ha quedado antiguo.
        if result in {JoinResult.JOINED, JoinResult.CLOSED}:
            self._refresh_soon(raffle_id)
        await answer(interaction, JOIN_ANSWERS[result])

    async def claim(self, interaction: discord.Interaction, raffle_id: int) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await self.bot.api.claim_prize(raffle_id, interaction.user.id)
        except ApiError as error:
            if error.detail is None:
                logger.warning("Alguien no ha podido reclamar su premio: %s", error)
            await answer(interaction, error.detail or CLAIM_FAILED)
            return
        await answer(interaction, CLAIMED)

    # Mensaje del sorteo

    def _refresh_soon(self, raffle_id: int) -> None:
        """Agrupa las participaciones: Discord limita cuántas veces se edita un mensaje."""
        if raffle_id not in self._counting:
            self._counting.add(raffle_id)
            self.bot.run_in_background(self._refresh_later(raffle_id))

    async def _refresh_later(self, raffle_id: int) -> None:
        try:
            await asyncio.sleep(COUNTER_SECONDS)
        finally:
            self._counting.discard(raffle_id)
        try:
            await self._refresh(raffle_id)
        except (ApiError, discord.HTTPException, aiohttp.ClientError, OSError) as error:
            # El contador se pondrá al día en la próxima actualización.
            logger.warning("El sorteo %s no se ha actualizado: %s", raffle_id, explain(error))

    async def _on_refresh(self, payload: dict[str, Any]) -> None:
        await self._refresh(payload["raffle_id"])

    async def _refresh(self, raffle_id: int) -> None:
        async with self._refreshing:
            raffle = await self.bot.api.get_raffle(raffle_id)
            message = self._unsaved.get(raffle_id)
            if message is None and raffle.channel_id and raffle.message_id:
                message = (raffle.channel_id, raffle.message_id)
            if message is None and raffle.status == "cancelled":
                return  # nadie llegó a verlo

            if message is None or not await self._edit(raffle, *message):
                if message is not None and raffle.status not in {"open", "closed"}:
                    return  # lo han borrado a propósito y ya no se puede participar
                message = await self._publish(raffle)
                if message is None:
                    return
                self._unsaved[raffle_id] = message
            if raffle_id in self._unsaved:
                await self.bot.api.save_raffle_message(raffle_id, *message)
                del self._unsaved[raffle_id]

    async def _edit(self, raffle: Raffle, channel_id: int, message_id: int) -> bool:
        """Actualiza el mensaje. Devuelve `False` si lo han borrado."""
        message = self.bot.get_partial_messageable(channel_id).get_partial_message(message_id)
        try:
            await message.edit(**self._content(raffle))
        except discord.NotFound:
            return False
        return True

    async def _publish(self, raffle: Raffle) -> tuple[int, int] | None:
        channel = await self._channel()
        if channel is None:
            logger.error("El sorteo %s no se publica: falta el canal en los ajustes", raffle.id)
            return None
        message = await channel.send(**self._content(raffle))
        return channel.id, message.id

    def _content(self, raffle: Raffle) -> dict[str, Any]:
        card = describe(raffle, datetime.now(UTC))
        return {
            "embed": build_embed(card),
            "view": with_button(JoinButton(raffle.id)) if card.can_join else None,
            "allowed_mentions": discord.AllowedMentions.none(),
        }

    # Resultado

    async def _on_winners(self, payload: dict[str, Any]) -> None:
        draw_ids = payload["draw_ids"]
        if tuple(draw_ids) not in self._announced:
            raffle = await self.bot.api.get_raffle(payload["raffle_id"])
            if not await self._announce(raffle, draw_ids):
                return
            self._announced.add(tuple(draw_ids))
        if draw_ids:
            await self.bot.api.confirm_announcement(payload["raffle_id"], draw_ids)
        self._announced.discard(tuple(draw_ids))

    async def _announce(self, raffle: Raffle, draw_ids: list[int]) -> bool:
        announcement = announce(raffle, draw_ids, datetime.now(UTC))
        if announcement is None:
            return False
        text, mentioned = announcement
        channel = await self._channel()
        if channel is None:
            logger.error("Sorteo %s sin anunciar: falta el canal en los ajustes", raffle.id)
            return False
        can_claim = raffle.claim_hours and mentioned
        await channel.send(
            text,
            view=with_button(ClaimButton(raffle.id)) if can_claim else None,
            allowed_mentions=discord.AllowedMentions(
                everyone=False,
                roles=False,
                replied_user=False,
                users=[discord.Object(member_id) for member_id in mentioned],
            ),
        )
        return True

    async def _channel(self) -> discord.PartialMessageable | None:
        # Sin mirar la caché del bot: si el canal no existe o falta permiso, lo dirá Discord.
        settings = await self.bot.api.get_settings(fresh=True)
        if settings.raffles_channel_id is None:
            return None
        return self.bot.get_partial_messageable(settings.raffles_channel_id)
