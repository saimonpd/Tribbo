"""Botón para activar o desactivar los avisos de directos."""

import logging

import discord

logger = logging.getLogger(__name__)

ALERTS_ON = "Avisos activados. Te mencionaremos cuando empiece un directo."
ALERTS_OFF = "Avisos desactivados. Ya no te mencionaremos en los directos."
FAILED = "No hemos podido cambiar tus avisos. Prueba otra vez en un minuto."
NOT_ALLOWED = "No tenemos permiso para cambiar tus avisos. Díselo a alguien de moderación."


class AlertsView(discord.ui.View):
    """Sirve para cualquier mensaje. Sin caducidad y con `custom_id` fijo sobrevive a reinicios."""

    def __init__(self, role_id: int) -> None:
        super().__init__(timeout=None)
        self._role_id = role_id

    @discord.ui.button(
        label="Activar/desactivar avisos",
        style=discord.ButtonStyle.secondary,
        custom_id="tribbo:stream-alerts",
    )
    async def toggle(
        self, interaction: discord.Interaction, _button: discord.ui.Button["AlertsView"]
    ) -> None:
        # Cambiar un rol puede tardar más de los 3 segundos que da Discord para responder.
        await interaction.response.defer(ephemeral=True, thinking=True)
        text = await self._toggle_role(interaction.user)
        await interaction.followup.send(
            text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )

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
        except discord.HTTPException as error:
            logger.warning("No se ha cambiado el rol de avisos (código %s)", error.code)
            return FAILED
        return ALERTS_OFF if has_role else ALERTS_ON
