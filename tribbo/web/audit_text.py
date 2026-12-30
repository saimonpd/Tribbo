"""Cada entrada de la auditoría, contada en una frase. Sin red.

Los nombres y motivos son textos ajenos: aquí salen como texto normal y la plantilla los escapa.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from tribbo.core.models import AuditEntry
from tribbo.web import dates


@dataclass(frozen=True)
class Names:
    """Lo que se ha podido averiguar en Discord. Lo que falte sale con su ID."""

    people: Mapping[int, str] = field(default_factory=dict)
    channels: Mapping[str, str] = field(default_factory=dict)
    roles: Mapping[str, str] = field(default_factory=dict)

    def person(self, id_: int | str | None) -> str:
        if id_ is None:
            return "alguien"
        # Siempre con el ID: el apodo lo cambia cualquiera, también para hacerse pasar por otro.
        name = self.people.get(int(id_))
        return f"{name} (ID {id_})" if name else f"ID {id_}"


# Acciones en las que el destinatario es una persona, y no un canal o un rol.
TARGET_IS_PERSON = frozenset(
    {
        "ban",
        "unban",
        "kick",
        "timeout",
        "timeout_remove",
        "member_update",
        "member_role_update",
        "message_delete",
        "bot_add",
        "automod_block_message",
        "automod_flag_message",
        "automod_timeout_member",
        "automod_quarantine_user",
    }
)

# Los tipos por los que se puede filtrar.
GROUPS: dict[str, tuple[str, tuple[str, ...]]] = {
    "moderacion": (
        "Moderación",
        ("ban", "unban", "kick", "timeout", "timeout_remove", "member_prune"),
    ),
    "mensajes": ("Mensajes", ("message_delete", "message_bulk_delete")),
    "miembros": (
        "Miembros y roles",
        (
            "member_update",
            "member_role_update",
            "bot_add",
            "role_create",
            "role_update",
            "role_delete",
        ),
    ),
    "canales": (
        "Canales y servidor",
        (
            "channel_create",
            "channel_update",
            "channel_delete",
            "overwrite_create",
            "overwrite_update",
            "overwrite_delete",
            "webhook_create",
            "webhook_update",
            "webhook_delete",
        ),
    ),
    "automod": (
        "AutoMod",
        (
            "automod_rule_create",
            "automod_rule_update",
            "automod_rule_delete",
            "automod_block_message",
            "automod_flag_message",
            "automod_timeout_member",
            "automod_quarantine_user",
        ),
    ),
    "sorteos": (
        "Sorteos",
        (
            "raffle.create",
            "raffle.edit",
            "raffle.close",
            "raffle.draw",
            "raffle.redraw",
            "raffle.cancel",
        ),
    ),
    "ajustes": ("Ajustes", ("settings.update",)),
}


@dataclass(frozen=True)
class Context:
    entry: AuditEntry
    names: Names

    @property
    def details(self) -> dict[str, Any]:
        return self.entry.details

    @property
    def actor(self) -> str:
        return _capital(self.names.person(self.entry.actor_id))

    @property
    def target(self) -> str:
        return self.names.person(self.entry.target_id)

    @property
    def channel(self) -> str:
        """El canal, por lo guardado o por lo que diga Discord ahora."""
        id_ = str(self.details.get("channel_id") or self.entry.target_id or "")
        if name := self.details.get("channel"):
            return f"#{name}"
        return self.names.channels.get(id_) or (f"un canal (ID {id_})" if id_ else "un canal")

    def named(self, thing: str) -> str:
        """«el rol «VIP»»."""
        name = self.details.get("name") or self.entry.target_id
        return f"{thing} «{name}»" if name else thing

    @property
    def raffle(self) -> str:
        prize = self.details.get("prize")
        return f"el sorteo de «{prize}»" if prize else "un sorteo"

    @property
    def winners(self) -> str:
        return _join([self.names.person(id_) for id_ in self.details.get("winners") or []])


def _messages(c: Context) -> str:
    count = c.details.get("count")
    if count is None:
        return "mensajes"
    return "1 mensaje" if count == 1 else f"{count} mensajes"


def _draw(c: Context) -> str:
    who = c.actor if c.entry.actor_id else "Al acabar el plazo, Tribbo"
    several = len(c.details.get("winners") or []) > 1
    result = f"{'Han' if several else 'Ha'} salido {c.winners}."
    if not c.winners:
        result = "No había nadie que pudiera ganar."
    return f"{who} hizo {c.raffle}. {result}"


def _redraw(c: Context) -> str:
    who = c.actor if c.entry.actor_id else "Tribbo"
    before = c.names.person(c.details.get("replaced"))
    after = f"ahora es de {c.winners}" if c.winners else "no quedaba nadie más"
    return f"{who} repitió {c.raffle}: el premio era de {before} y {after}."


def _close(c: Context) -> str:
    who = c.actor if c.entry.actor_id else "Tribbo"
    return f"{who} cerró {c.raffle}."


SENTENCES: dict[str, Callable[[Context], str]] = {
    "ban": lambda c: f"{c.actor} baneó a {c.target}.",
    "unban": lambda c: f"{c.actor} quitó el baneo a {c.target}.",
    "kick": lambda c: f"{c.actor} expulsó a {c.target}.",
    "timeout": lambda c: f"{c.actor} aisló a {c.target}: no podía escribir ni hablar.",
    "timeout_remove": lambda c: f"{c.actor} quitó el aislamiento a {c.target}.",
    "member_update": lambda c: f"{c.actor} cambió los datos de {c.target}.",
    "member_role_update": lambda c: f"{c.actor} cambió los roles de {c.target}.",
    "member_prune": lambda c: f"{c.actor} expulsó de golpe a la gente inactiva.",
    "message_delete": lambda c: f"{c.actor} borró {_messages(c)} de {c.target} en {c.channel}.",
    "message_bulk_delete": lambda c: f"{c.actor} borró {_messages(c)} de golpe en {c.channel}.",
    "role_create": lambda c: f"{c.actor} creó {c.named('el rol')}.",
    "role_update": lambda c: f"{c.actor} cambió {c.named('el rol')}.",
    "role_delete": lambda c: f"{c.actor} borró {c.named('el rol')}.",
    "channel_create": lambda c: f"{c.actor} creó {c.named('el canal')}.",
    "channel_update": lambda c: f"{c.actor} cambió {c.named('el canal')}.",
    "channel_delete": lambda c: f"{c.actor} borró {c.named('el canal')}.",
    "overwrite_create": lambda c: f"{c.actor} añadió permisos especiales en {c.channel}.",
    "overwrite_update": lambda c: f"{c.actor} cambió los permisos de {c.channel}.",
    "overwrite_delete": lambda c: f"{c.actor} quitó permisos especiales en {c.channel}.",
    "webhook_create": lambda c: f"{c.actor} creó un webhook (publica mensajes desde fuera).",
    "webhook_update": lambda c: f"{c.actor} cambió un webhook (publica mensajes desde fuera).",
    "webhook_delete": lambda c: f"{c.actor} borró un webhook (publica mensajes desde fuera).",
    "bot_add": lambda c: f"{c.actor} añadió el bot {c.target}.",
    "automod_rule_create": lambda c: f"{c.actor} creó {c.named('la regla de AutoMod')}.",
    "automod_rule_update": lambda c: f"{c.actor} cambió {c.named('la regla de AutoMod')}.",
    "automod_rule_delete": lambda c: f"{c.actor} borró {c.named('la regla de AutoMod')}.",
    "automod_block_message": lambda c: f"AutoMod bloqueó un mensaje de {c.target} en {c.channel}.",
    "automod_flag_message": lambda c: f"AutoMod marcó un mensaje de {c.target} en {c.channel}.",
    "automod_timeout_member": lambda c: f"AutoMod aisló a {c.target}.",
    "automod_quarantine_user": lambda c: f"AutoMod puso en cuarentena a {c.target}.",
    "raffle.create": lambda c: f"{c.actor} creó {c.raffle}.",
    "raffle.edit": lambda c: f"{c.actor} editó {c.raffle}.",
    "raffle.close": _close,
    "raffle.draw": _draw,
    "raffle.redraw": _redraw,
    "raffle.cancel": lambda c: f"{c.actor} canceló {c.raffle}.",
    "settings.update": lambda c: f"{c.actor} cambió los ajustes.",
}

# Los campos que Discord dice que han cambiado.
FIELDS = {
    "actions": "las acciones",
    "bitrate": "la calidad del audio",
    "category": "la categoría",
    "color": "el color",
    "enabled": "si está activada",
    "exempt_channels": "los canales que se saltan la regla",
    "exempt_roles": "los roles que se saltan la regla",
    "hoist": "si se muestra por separado",
    "icon": "el icono",
    "mentionable": "si se puede mencionar",
    "name": "el nombre",
    "nsfw": "si es para mayores de edad",
    "overwrites": "los permisos",
    "permissions": "los permisos",
    "position": "el orden",
    "slowmode_delay": "el modo lento",
    "topic": "el tema",
    "trigger": "cuándo salta",
    "user_limit": "el límite de personas",
}

SETTINGS = {
    "welcome_channel_id": "Canal de bienvenida",
    "welcome_role_id": "Rol de bienvenida",
    "welcome_message": "Mensaje de bienvenida",
    "raffles_channel_id": "Canal de sorteos",
    "streams_channel_id": "Canal de directos",
}


def sentence(entry: AuditEntry, names: Names) -> str:
    context = Context(entry, names)
    write = SENTENCES.get(entry.action)
    if write:
        return write(context)
    about = f" sobre ID {entry.target_id}" if entry.target_id else ""
    return f"{context.actor} hizo la acción «{entry.action}»{about}."


def extras(entry: AuditEntry, names: Names) -> list[str]:
    """Los detalles útiles, uno por línea."""
    details = entry.details
    lines = []
    if seconds := details.get("duration_seconds"):
        lines.append(f"Duración: {duration(seconds)}.")
    if until := details.get("until"):
        lines.append(f"Hasta el {dates.readable(datetime.fromisoformat(until))}.")
    if added := details.get("added_roles"):
        lines.append(f"Roles puestos: {', '.join(added)}.")
    if removed := details.get("removed_roles"):
        lines.append(f"Roles quitados: {', '.join(removed)}.")
    if (old := details.get("old_name")) and old != details.get("name"):
        lines.append(f"Antes se llamaba «{old}».")
    changed = details.get("changed")
    if entry.action == "settings.update" and changed:
        lines += [_setting(name, change, names) for name, change in changed.items()]
    elif changed:
        lines.append(f"Ha cambiado: {_join([FIELDS.get(key, key) for key in changed])}.")
    if rule := details.get("rule"):
        lines.append(f"Regla: {rule}.")
    if reason := details.get("reason"):
        lines.append(f"Motivo: {reason}")
    return lines


def duration(seconds: int) -> str:
    """En la unidad más grande que lo cuente justo."""
    minutes = max(1, round(seconds / 60))
    for size, one, many in ((1440, "día", "días"), (60, "hora", "horas")):
        if minutes >= size and minutes % size == 0:
            count = minutes // size
            return f"{count} {one if count == 1 else many}"
    return f"{minutes} {'minuto' if minutes == 1 else 'minutos'}"


def _setting(name: str, change: dict[str, str | None] | None, names: Names) -> str:
    label = SETTINGS.get(name, name)
    if change is None:  # del mensaje solo se guarda que cambió
        return f"{label}: cambiado."
    known = names.roles if name == "welcome_role_id" else names.channels

    def show(id_: str | None) -> str:
        if id_ is None:
            return "nada"
        return known.get(id_) or f"ID {id_}"

    return f"{label}: antes {show(change['before'])}, ahora {show(change['after'])}."


def _capital(text: str) -> str:
    """Solo la frase que empieza por «alguien»: los nombres se respetan tal cual."""
    return "Alguien" if text == "alguien" else text


def _join(items: list[str]) -> str:
    if len(items) < 2:
        return "".join(items)
    return f"{', '.join(items[:-1])} y {items[-1]}"
