"""Aviso en Discord de que ha empezado un directo. Cuándo toca avisar lo decide la API."""

import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import discord
from discord.ext import commands

from tribbo.bot.alerts import alerts_button
from tribbo.bot.raffle_texts import escape
from tribbo.bot.raffle_views import COLOR
from tribbo.bot.tasks import TaskHandler

if TYPE_CHECKING:
    from tribbo.bot.client import TribboBot

logger = logging.getLogger(__name__)

# Con el bot apagado, avisar mucho después llevaría a un directo que quizá ya ha acabado.
LATE = timedelta(minutes=30)
# Límites de Discord para cada parte del embed.
MAX_TITLE = 256
MAX_FIELD = 1024


class Streams(commands.Cog):
    def __init__(self, bot: "TribboBot") -> None:
        self.bot = bot
        self.task_handlers: dict[str, TaskHandler] = {"stream.live": self._on_live}

    async def _on_live(self, payload: dict[str, Any]) -> None:
        stream_id = payload["stream_id"]
        if datetime.now(UTC) - payload["created_at"] > LATE:
            logger.info("Directo %s sin avisar: la tarea es de hace demasiado", stream_id)
            return
        settings = await self.bot.api.get_settings(fresh=True)
        if settings.streams_channel_id is None:
            logger.warning("Directo %s sin avisar: falta el canal en los ajustes", stream_id)
            return

        channel = self.bot.get_partial_messageable(settings.streams_channel_id)
        name = self.bot.config.twitch_channel
        url = f"https://www.twitch.tv/{name}"
        role_id = self.bot.config.discord_stream_alerts_role_id
        await channel.send(
            f"<@&{role_id}> ¡{escape(name)} está en directo!",
            embed=_embed(payload["title"], payload["game"], url),
            view=_buttons(url),
            allowed_mentions=discord.AllowedMentions(
                everyone=False, users=False, replied_user=False, roles=[discord.Object(role_id)]
            ),
            # Si se corta la red tras publicarlo, al reintentar Discord no lo repite
            # (solo lo recuerda unos minutos).
            nonce=f"directo-{stream_id}",
        )


def _embed(title: str, game: str, url: str) -> discord.Embed:
    embed = discord.Embed(
        title=_clean(title, MAX_TITLE) or "Directo sin título", url=url, color=COLOR
    )
    if game := _clean(game, MAX_FIELD):
        embed.add_field(name="Juego", value=game)
    embed.add_field(name="Dónde verlo", value=url, inline=False)
    return embed


def _clean(text: str, limit: int) -> str:
    """Texto ajeno: en una línea, sin Markdown ni menciones y dentro del límite."""
    text = discord.utils.escape_mentions(escape(" ".join(text.split())))
    if len(text) <= limit:
        return text
    # Una barra suelta al final se vería tal cual.
    return text[: limit - 1].rstrip("\\") + "…"


def _buttons(url: str) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label="Ver el directo", url=url))
    view.add_item(alerts_button())
    # Parada, discord.py no la guarda: el botón de avisos lo atiende siempre `AlertsView`,
    # la que se registra al arrancar.
    view.stop()
    return view
