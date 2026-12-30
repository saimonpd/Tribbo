"""Lo que comparten las páginas de sorteos: la pública y las del panel."""

from tribbo.api.discord import DiscordClient, DiscordError

GONE = "Alguien que ya no está en el servidor"
UNKNOWN = "Nombre no disponible ahora mismo"


def unnamed(reason: str, member_id: int) -> str:
    """El final del ID distingue a varias personas sin nombre."""
    return f"{reason} (ID acabado en {str(member_id)[-4:]})"


async def member_names(discord: DiscordClient, member_ids: list[int]) -> dict[int, str]:
    """El nombre de cada persona según Discord. Si Discord falla, la página sale igual."""
    names = {member_id: unnamed(UNKNOWN, member_id) for member_id in member_ids}
    for member_id in names:
        try:
            member = await discord.get_member(member_id)
        except DiscordError:
            break  # insistir solo haría esperar más a quien mira la página
        names[member_id] = member.name if member else unnamed(GONE, member_id)
    return names
