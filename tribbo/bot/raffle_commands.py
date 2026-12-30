"""Comandos /sorteo. El permiso lo comprueba la API; Discord solo los esconde."""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from tribbo.bot.api import ApiError
from tribbo.bot.raffle_data import Raffle
from tribbo.bot.raffle_texts import (
    BAD_DURATION,
    MAX_CHOICE,
    choice_name,
    mention,
    parse_duration,
    prize_name,
    who_joined,
)
from tribbo.bot.raffle_views import answer
from tribbo.core.raffles import MAX_DESCRIPTION, MAX_DURATION, MAX_PRIZE, MIN_DURATION

if TYPE_CHECKING:
    from tribbo.bot.client import TribboBot

logger = logging.getLogger(__name__)

MAX_CHOICES = 25  # límite de Discord
AUTOCOMPLETE_SECONDS = 2  # Discord espera 3
CONFIRM_SECONDS = 120
# Si Discord falla, un sorteo puede quedarse cerrado un rato sin ganador: también se cancela.
CANCELLABLE = {"open", "closed"}

NO_CHANNEL = (
    "Falta el canal de sorteos. Elígelo en los ajustes del panel y vuelve a crear el sorteo."
)
DURATION_LIMITS = "El sorteo debe durar entre 1 minuto y 60 días."
CHOOSE_RAFFLE = "No encontramos ese sorteo. Elige uno de la lista."
CHOOSE_WINNER = "Esa persona no tiene el premio de este sorteo. Elige una de la lista."
NOT_OPEN = "Este sorteo ya no está abierto."
FINISHED = "Este sorteo ya ha terminado."
WORKING = "Un momento…"
EXPIRED = "Se ha acabado el tiempo para confirmar. No hemos cambiado nada."
NOT_LOADED = "No hemos podido leer el sorteo. Prueba otra vez en un minuto."
# Puede que la API sí lo haya hecho y se haya perdido la respuesta.
UNSURE = "Algo ha fallado. Mira el canal de sorteos antes de probar otra vez, por si se ha hecho."


class ConfirmView(discord.ui.View):
    """Pide confirmación. Solo la ve quien usa el comando y no hace falta tras un reinicio."""

    def __init__(self, label: str, action: Callable[[], Awaitable[str]]) -> None:
        super().__init__(timeout=CONFIRM_SECONDS)
        self._action = action
        self.message: discord.WebhookMessage | None = None
        self.confirm.label = label

    @discord.ui.button(style=discord.ButtonStyle.danger)
    async def confirm(
        self, interaction: discord.Interaction, _button: discord.ui.Button["ConfirmView"]
    ) -> None:
        self.stop()  # un segundo clic no hace nada
        await interaction.response.edit_message(content=WORKING, view=None)
        text = await self._action()
        await interaction.edit_original_response(
            content=text, allowed_mentions=discord.AllowedMentions.none()
        )

    async def on_timeout(self) -> None:
        if self.message:
            with suppress(discord.HTTPException):  # puede que ya haya cerrado el mensaje
                await self.message.edit(content=EXPIRED, view=None)


@app_commands.default_permissions(manage_messages=True)
@app_commands.guild_only()
class RaffleCommands(
    commands.GroupCog, group_name="sorteo", group_description="Crea y gestiona los sorteos"
):
    def __init__(self, bot: "TribboBot") -> None:
        self.bot = bot

    @app_commands.command(name="crear", description="Crea un sorteo y lo publica en su canal")
    @app_commands.rename(
        prize="premio",
        duration="duracion",
        subs_only="solo_subs",
        winners="ganadores",
        claim_hours="plazo_reclamar",
        description="descripcion",
    )
    @app_commands.describe(
        prize="Qué se sortea",
        duration="Cuánto dura: 30m, 2h, 3d o 1d 12h",
        subs_only="Solo para subs",
        winners="Cuántas personas ganan",
        claim_hours="Horas para reclamar el premio antes de que pase a otra persona",
        description="Detalles o condiciones del sorteo",
    )
    async def create(
        self,
        interaction: discord.Interaction,
        prize: app_commands.Range[str, 1, MAX_PRIZE],
        duration: str,
        subs_only: bool = False,
        winners: app_commands.Range[int, 1, 10] = 1,
        claim_hours: app_commands.Range[int, 1, 168] | None = None,
        description: app_commands.Range[str, 0, MAX_DESCRIPTION] = "",
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        length = parse_duration(duration)
        if length is None:
            await answer(interaction, BAD_DURATION)
            return
        if not MIN_DURATION <= length <= MAX_DURATION:
            await answer(interaction, DURATION_LIMITS)
            return
        try:
            settings = await self.bot.api.get_settings(fresh=True)
            if settings.raffles_channel_id is None:
                await answer(interaction, NO_CHANNEL)
                return
            await self.bot.api.create_raffle(
                actor_id=interaction.user.id,
                prize=prize,
                duration_minutes=int(length.total_seconds()) // 60,
                description=description,
                subs_only=subs_only,
                winners=winners,
                claim_hours=claim_hours,
            )
        except ApiError as error:
            await answer(interaction, _reason(error, UNSURE))
            return
        channel = f"<#{settings.raffles_channel_id}>"
        await answer(interaction, f"Sorteo creado. Saldrá en {channel} en unos segundos.")

    @app_commands.command(name="sacar", description="Cierra un sorteo y saca ganador ya")
    @app_commands.rename(raffle_id="sorteo")
    @app_commands.describe(raffle_id="Sorteo del que quieres sacar ganador")
    async def close(self, interaction: discord.Interaction, raffle_id: str) -> None:
        raffle = await self._find(interaction, raffle_id)
        if raffle is None:
            return
        if raffle.status != "open":
            await answer(interaction, NOT_OPEN)
            return
        await self._confirm(
            interaction,
            f"¿Cerramos el sorteo de {prize_name(raffle)} y sacamos ganador ya? "
            f"{who_joined(raffle.entries)}",
            "Sacar ganador",
            lambda: self.bot.api.draw_raffle(raffle.id, interaction.user.id),
            "Sorteo cerrado. El resultado saldrá en el canal en unos segundos.",
        )

    @app_commands.command(name="cancelar", description="Cancela un sorteo sin sacar ganador")
    @app_commands.rename(raffle_id="sorteo")
    @app_commands.describe(raffle_id="Sorteo que quieres cancelar")
    async def cancel(self, interaction: discord.Interaction, raffle_id: str) -> None:
        raffle = await self._find(interaction, raffle_id)
        if raffle is None:
            return
        if raffle.status not in CANCELLABLE:
            await answer(interaction, FINISHED)
            return
        await self._confirm(
            interaction,
            f"¿Cancelamos el sorteo de {prize_name(raffle)}? No habrá ganador y no se puede "
            "deshacer.",
            "Cancelar sorteo",
            lambda: self.bot.api.cancel_raffle(raffle.id, interaction.user.id),
            "Sorteo cancelado.",
        )

    @app_commands.command(name="repetir", description="Pasa un premio a otra persona al azar")
    @app_commands.rename(raffle_id="sorteo", draw_id="persona")
    @app_commands.describe(
        raffle_id="Sorteo que ya tiene ganador", draw_id="Quién se queda sin el premio"
    )
    async def redraw(self, interaction: discord.Interaction, raffle_id: str, draw_id: str) -> None:
        raffle = await self._find(interaction, raffle_id)
        if raffle is None:
            return
        draw = next((d for d in raffle.current_draws if str(d.id) == draw_id), None)
        if draw is None:
            await answer(interaction, CHOOSE_WINNER)
            return
        claimed = " Ojo: ya lo había reclamado." if draw.claimed_at else ""
        await self._confirm(
            interaction,
            f"¿Quitamos el premio {prize_name(raffle)} a {mention(draw.member_id)} y sacamos a "
            f"otra persona? No se puede deshacer.{claimed}",
            "Repetir ganador",
            lambda: self.bot.api.redraw(
                draw.id, interaction.user.id, even_if_claimed=draw.claimed_at is not None
            ),
            "Hecho. El nuevo resultado saldrá en el canal en unos segundos.",
        )

    @close.autocomplete("raffle_id")
    async def _open_raffles(
        self, _interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        return await self._raffle_choices({"open"}, current)

    @cancel.autocomplete("raffle_id")
    async def _cancellable_raffles(
        self, _interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        return await self._raffle_choices(CANCELLABLE, current)

    @redraw.autocomplete("raffle_id")
    async def _drawn_raffles(
        self, _interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        return await self._raffle_choices({"drawn"}, current)

    @redraw.autocomplete("draw_id")
    async def _winners(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        raffle_id = _to_id(getattr(interaction.namespace, "sorteo", None) or "")
        raffle = None
        if raffle_id is not None:
            raffle = await _in_time(self.bot.api.get_raffle(raffle_id))
        if raffle is None:
            return []
        names = {str(d.id): self._member_name(d.member_id) for d in raffle.current_draws}
        return _matching(names, current)

    async def _raffle_choices(
        self, statuses: set[str], current: str
    ) -> list[app_commands.Choice[str]]:
        raffles = await _in_time(self.bot.api.get_raffles()) or []
        return _matching(
            {str(r.id): choice_name(r) for r in raffles if r.status in statuses}, current
        )

    def _member_name(self, member_id: int) -> str:
        member = self.bot.home and self.bot.home.get_member(member_id)
        return member.display_name if member else f"Alguien que ya no está ({member_id})"

    async def _find(self, interaction: discord.Interaction, text: str) -> Raffle | None:
        """Lee el sorteo elegido. Si no puede, lo explica y devuelve `None`."""
        await interaction.response.defer(ephemeral=True)
        raffle_id = _to_id(text)
        if raffle_id is None:
            await answer(interaction, CHOOSE_RAFFLE)
            return None
        try:
            return await self.bot.api.get_raffle(raffle_id)
        except ApiError as error:
            await answer(interaction, _reason(error, NOT_LOADED))
            return None

    async def _confirm(
        self,
        interaction: discord.Interaction,
        question: str,
        label: str,
        call: Callable[[], Awaitable[None]],
        done: str,
    ) -> None:
        async def action() -> str:
            try:
                await call()
            except ApiError as error:
                return _reason(error, UNSURE)
            return done

        view = ConfirmView(label, action)
        view.message = await interaction.followup.send(
            question,
            view=view,
            ephemeral=True,
            wait=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )


def _reason(error: ApiError, fallback: str) -> str:
    if error.detail is None:
        logger.warning("Un comando de sorteos ha fallado: %s", error)
    return error.detail or fallback


def _to_id(text: str) -> int | None:
    """El autocompletado deja escribir cualquier cosa, no solo lo que hay en la lista."""
    return int(text) if re.fullmatch(r"[0-9]{1,18}", text) else None


async def _in_time[T](call: Awaitable[T]) -> T | None:
    """El autocompletado no puede usar `defer`: si la API tarda o falla, se queda vacío."""
    try:
        async with asyncio.timeout(AUTOCOMPLETE_SECONDS):
            return await call
    except (ApiError, TimeoutError) as error:
        logger.warning("Autocompletado de sorteos vacío (%s)", type(error).__name__)
        return None


def _matching(names: dict[str, str], current: str) -> list[app_commands.Choice[str]]:
    wanted = current.casefold()
    return [
        app_commands.Choice(name=name[:MAX_CHOICE], value=value)
        for value, name in names.items()
        if wanted in name.casefold()
    ][:MAX_CHOICES]
