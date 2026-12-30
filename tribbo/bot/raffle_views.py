"""Embed y botones de los sorteos."""

from typing import TYPE_CHECKING, Any, Self

import discord

from tribbo.bot.raffle_texts import Card

if TYPE_CHECKING:
    import re

    from tribbo.bot.raffles import Raffles

COLOR = discord.Color(0x40ACBF)


def build_embed(card: Card) -> discord.Embed:
    embed = discord.Embed(title=card.title, description=card.text, color=COLOR)
    for name, value in card.fields:
        embed.add_field(name=name, value=value)
    return embed


# El ID del sorteo va dentro del `custom_id`: así los botones funcionan tras reiniciar el bot.
class JoinButton(
    discord.ui.DynamicItem[discord.ui.Button[Any]], template=r"tribbo:raffle-join:([0-9]{1,18})"
):
    def __init__(self, raffle_id: int) -> None:
        super().__init__(
            discord.ui.Button(
                label="Participar",
                style=discord.ButtonStyle.primary,
                custom_id=f"tribbo:raffle-join:{raffle_id}",
            )
        )
        self._raffle_id = raffle_id

    @classmethod
    async def from_custom_id(
        cls, _interaction: discord.Interaction, _item: Any, match: "re.Match[str]"
    ) -> Self:
        return cls(int(match[1]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await _raffles(interaction).join(interaction, self._raffle_id)


class ClaimButton(
    discord.ui.DynamicItem[discord.ui.Button[Any]], template=r"tribbo:raffle-claim:([0-9]{1,18})"
):
    def __init__(self, raffle_id: int) -> None:
        super().__init__(
            discord.ui.Button(
                label="Reclamar premio",
                style=discord.ButtonStyle.success,
                custom_id=f"tribbo:raffle-claim:{raffle_id}",
            )
        )
        self._raffle_id = raffle_id

    @classmethod
    async def from_custom_id(
        cls, _interaction: discord.Interaction, _item: Any, match: "re.Match[str]"
    ) -> Self:
        return cls(int(match[1]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await _raffles(interaction).claim(interaction, self._raffle_id)


def with_button(button: JoinButton | ClaimButton) -> discord.ui.View:
    return discord.ui.View(timeout=None).add_item(button)


async def answer(interaction: discord.Interaction, text: str) -> None:
    """Respuesta que solo ve quien ha usado el botón o el comando, tras un `defer`."""
    await interaction.followup.send(
        text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
    )


def _raffles(interaction: discord.Interaction) -> "Raffles":
    return interaction.client.get_cog("Raffles")
