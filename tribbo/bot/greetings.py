"""Textos de bienvenida. Sin red."""

import re
from collections.abc import Sequence

MAX_MESSAGE = 2000  # límite de Discord
MAX_MENTIONS = 10


def greet(member_ids: Sequence[int], template: str, server: str) -> tuple[str, list[int]]:
    """Devuelve el mensaje de bienvenida y a quién menciona."""
    if len(member_ids) == 1:
        # `replace` y no `format`: el texto lo escribe un admin y `format` da acceso a atributos.
        # El nombre del servidor va el último para que no se sustituya nada dentro de él.
        text = template.replace("{nombre}", _mention(member_ids[0])).replace("{servidor}", server)
        return _shorten(text), list(member_ids)

    mentioned = list(member_ids[:MAX_MENTIONS])
    people = [_mention(member_id) for member_id in mentioned]
    rest = len(member_ids) - len(mentioned)
    if rest:
        people.append("1 persona más" if rest == 1 else f"{rest} personas más")
    names = f"{', '.join(people[:-1])} y {people[-1]}"
    text = f"¡Hola, {names}! Os damos la bienvenida a {server}. Pasad y poneos a gusto."
    return _shorten(text), mentioned


def _mention(member_id: int) -> str:
    return f"<@{member_id}>"


def _shorten(text: str) -> str:
    if len(text) <= MAX_MESSAGE:
        return text
    # Una mención cortada por la mitad se vería como un número suelto.
    return re.sub(r"<[^<>\s]*$", "", text[: MAX_MESSAGE - 1]) + "…"
