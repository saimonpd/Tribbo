"""Botón para activar o desactivar los avisos de directos."""

import logging
import time

import discord

from tribbo.bot.errors import DISCORD_ERRORS, describe

logger = logging.getLogger(__name__)

ALERTS_ON = "Avisos activados. Te mencionaremos cuando empiece un directo."
ALERTS_OFF = "Avisos desactivados. Ya no te mencionaremos en los directos."
FAILED = "No hemos podido cambiar tus avisos. Prueba otra vez en un minuto."
TOO_FAST = "Vas muy deprisa. Espera unos segundos y prueba otra vez."
NOT_ALLOWED = "No tenemos permiso para cambiar tus avisos. Díselo a alguien de moderación."

LABEL = "Activar/desactivar avisos"
CUSTOM_ID = "tribbo:stream-alerts"

# El límite de Discord para cambiar roles es común a todo el servidor: nadie debe gastarlo.
WAIT_SECONDS = 5


class AlertsView(discord.ui.View):
    """Sirve para cualquier mensaje. Sin caducidad y con `custom_id` fijo sobrevive a reinicios."""

    def __init__(self, role_id: int) -> None:
        super().__init__(timeout=None)
        self._role_id = role_id
        self._last_press: dict[int, float] = {}

    @discord.ui.button(label=LABEL, style=discord.ButtonStyle.secondary, custom_id=CUSTOM_ID)
    async def toggle(
        self, interaction: discord.Interaction, _button: discord.ui.Button["AlertsView"]
    ) -> None:
        if self._is_too_fast(interaction.user.id):
            await interaction.response.send_message(TOO_FAST, ephemeral=True)
            return
        # Cambiar un rol puede tardar más de los 3 segundos que da Discord para responder.
        await interaction.response.defer(ephemeral=True, thinking=True)
        text = await self._toggle_role(interaction.user)
        await interaction.followup.send(
            text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )

    def _is_too_fast(self, member_id: int) -> bool:
        now = time.monotonic()
        recent = {id_: when for id_, when in self._last_press.items() if now - when < WAIT_SECONDS}
        self._last_press = recent
        if member_id in recent:
            return True
        recent[member_id] = now
        return False

    async def _toggle_role(self, member: discord.Member) -> str:
        role = discord.Object(self._role_id)
        has_role = any(current.id == self._role_id for current in member.roles)
        try:
            if has_role:
                await member.remove_roles(role, reason="Botón de avisos")
            else:
                await member.add_roles(role, reason="Botón de avisos")
        except discord.Forbidden:
            logger.error("El bot no puede cambiar el rol de avisos: revisa el orden de los roles")
            return NOT_ALLOWED
        except DISCORD_ERRORS as error:
            logger.warning("No se ha cambiado el rol de avisos (%s)", describe(error))
            return FAILED
        return ALERTS_OFF if has_role else ALERTS_ON


def alerts_button() -> discord.ui.Button[discord.ui.View]:
    """El mismo botón, para un mensaje que lleve más. Lo atiende `AlertsView`."""
    return discord.ui.Button(label=LABEL, style=discord.ButtonStyle.secondary, custom_id=CUSTOM_ID)
