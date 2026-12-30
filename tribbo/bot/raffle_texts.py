"""Textos de los sorteos, duración y qué se enseña en cada estado. Sin red ni discord.py."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from tribbo.bot.raffle_data import Draw, Raffle
from tribbo.core.raffles import JoinResult

MAX_CHOICE = 100  # límite de Discord para cada opción del autocompletado

JOIN_ANSWERS = {
    JoinResult.JOINED: "¡Ya participas! Mucha suerte.",
    JoinResult.ALREADY: "Ya estabas participando. Solo queda esperar.",
    JoinResult.CLOSED: "Este sorteo ya ha terminado.",
    JoinResult.SUBS_ONLY: (
        "Este sorteo es solo para subs. Si ya lo eres, conecta tu cuenta de Twitch en los "
        "ajustes de Discord y prueba otra vez."
    ),
}
JOIN_FAILED = "No hemos podido apuntarte al sorteo. Prueba otra vez en un minuto."
CLAIMED = "Premio reclamado. ¡Que lo disfrutes!"
CLAIM_FAILED = "No hemos podido apuntar que reclamas el premio. Prueba otra vez en un minuto."

BAD_DURATION = "No entendemos esa duración. Escríbela así: 30m, 2h, 3d o 1d 12h."

_DURATION = re.compile(
    r"(?:([0-9]{1,5})\s*d)?\s*(?:([0-9]{1,5})\s*h)?\s*(?:([0-9]{1,5})\s*m)?", re.IGNORECASE
)
# Los enlaces se dejan igual, porque con barras dejarían de funcionar. Todo lo demás que Discord
# podría interpretar se escapa: así no hay menciones falsas ni enlaces con otro nombre.
_LINK_OR_MARKDOWN = re.compile(r"(https?://[^\s<>\[\]()|*`~\\]+)|([\\*_~`|\[\]<>#-])")


@dataclass(frozen=True)
class Card:
    """Contenido del mensaje de un sorteo."""

    title: str
    text: str
    fields: tuple[tuple[str, str], ...]
    can_join: bool = False


def parse_duration(text: str) -> timedelta | None:
    """Entiende «30m», «2h», «3d» o «1d 12h». Devuelve `None` si no lo consigue."""
    match = _DURATION.fullmatch(text.strip())
    if match is None or not any(match.groups()):
        return None
    days, hours, minutes = (int(part or 0) for part in match.groups())
    return timedelta(days=days, hours=hours, minutes=minutes)


def escape(text: str) -> str:
    """Como mucho duplica la longitud: premio y descripción caben siempre en un embed."""
    return _LINK_OR_MARKDOWN.sub(lambda match: match[1] or f"\\{match[2]}", text)


def prize_name(raffle: Raffle) -> str:
    """El premio en negrita y en una sola línea."""
    return f"**{escape(' '.join(raffle.prize.split()))}**"


def choice_name(raffle: Raffle) -> str:
    """Nombre en el autocompletado. El número distingue dos sorteos con el mismo premio."""
    name = f"n.º {raffle.id} · {' '.join(raffle.prize.split())}"
    return name if len(name) <= MAX_CHOICE else name[: MAX_CHOICE - 1] + "…"


def describe(raffle: Raffle, now: datetime) -> Card:
    text = prize_name(raffle)
    if raffle.description:
        text += f"\n{escape(raffle.description)}"

    if raffle.status == "cancelled":
        return Card("Sorteo cancelado", text, ())
    if raffle.status == "drawn":
        lines = [_winner_line(draw) for draw in raffle.current_draws]
        result = "\n".join(lines) or "No ha habido ganador."
        fields = (_winners_field(result), _entries_field(raffle))
        return Card("Sorteo terminado", text, fields)
    # Entre la hora de fin y la tirada pasan unos segundos en los que la API aún lo da por abierto.
    if raffle.status == "closed" or raffle.ends_at <= now:
        return Card("Sorteo cerrado: sacando ganador", text, (_entries_field(raffle),))

    fields = [
        ("Acaba", _relative(raffle.ends_at)),
        _entries_field(raffle),
        _winners_field(str(raffle.winners)),
    ]
    if raffle.subs_only:
        fields.append(("Quién puede participar", "Solo para subs"))
    if raffle.claim_hours:
        fields.append(("Plazo para reclamar", _hours(raffle.claim_hours)))
    return Card("🎁 Sorteo abierto", text, tuple(fields), can_join=True)


def announce(
    raffle: Raffle, draw_ids: Sequence[int], now: datetime
) -> tuple[str, list[int]] | None:
    """Mensaje con el resultado de una tirada y a quién menciona.

    Devuelve `None` si el premio ya ha pasado a otra persona: habrá otro mensaje para ella.
    """
    prize = prize_name(raffle)
    if not draw_ids:
        if raffle.current_draws:  # los demás ganadores conservan el suyo
            return f"Un premio de {prize} se queda sin dueño: no queda nadie que pueda ganarlo.", []
        if raffle.draws:
            return f"{prize} se queda sin ganador: no queda nadie más que pueda llevárselo.", []
        if raffle.entries:
            reason = "nadie de quienes participaban cumple ya los requisitos"
        else:
            reason = "esta vez no ha participado nadie"
        return f"El sorteo de {prize} se queda sin ganador: {reason}.", []

    winners = [draw for draw in raffle.current_draws if draw.id in draw_ids]
    if not winners:
        return None
    several = len(winners) > 1
    is_redraw = any(draw.replaced_at and draw.id < min(draw_ids) for draw in raffle.draws)
    names = join_names([mention(draw.member_id) for draw in winners])
    text = "Hay cambio de ganador. " if is_redraw else ""
    text += f"🎉 ¡Enhorabuena, {names}! {'Os lleváis' if several else 'Te llevas'} {prize}."
    if raffle.claim_hours:
        # El plazo empieza ahora, al anunciarlo: la API lo apunta en cuanto sale el mensaje.
        until = winners[0].claim_until or now + timedelta(hours=raffle.claim_hours)
        press = "Pulsad" if several else "Pulsa"
        text += (
            f"\n{press} «Reclamar premio» antes del <t:{int(until.timestamp())}:f> "
            f"({_relative(until)}) o pasará a otra persona."
        )
    return text, [draw.member_id for draw in winners]


def join_names(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} y {names[-1]}"


def mention(member_id: int) -> str:
    return f"<@{member_id}>"


def who_joined(count: int) -> str:
    if count == 0:
        return "Todavía no participa nadie."
    return "Participa 1 persona." if count == 1 else f"Participan {count} personas."


def _winner_line(draw: Draw) -> str:
    if draw.claimed_at:
        return f"{mention(draw.member_id)}: premio reclamado"
    if draw.claim_until:
        return (
            f"{mention(draw.member_id)}: sin reclamar, el plazo acaba {_relative(draw.claim_until)}"
        )
    return mention(draw.member_id)


def _entries_field(raffle: Raffle) -> tuple[str, str]:
    return "Participantes", str(raffle.entries)


def _winners_field(value: str) -> tuple[str, str]:
    return "Ganadores", value


def _hours(hours: int) -> str:
    return "1 hora" if hours == 1 else f"{hours} horas"


def _relative(when: datetime) -> str:
    return f"<t:{int(when.timestamp())}:R>"
