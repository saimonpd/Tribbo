"""Traduce el registro de auditoría de Discord a lo que guarda la API. Sin red.

Nunca se guarda el contenido de los mensajes: solo quién, qué, cuándo y unos pocos detalles.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from discord import AuditLogEntry

MAX_REASON = 300

TRACKED = frozenset(
    {
        "ban",
        "unban",
        "kick",
        "member_update",
        "member_role_update",
        "member_prune",
        "message_delete",
        "message_bulk_delete",
        "role_create",
        "role_update",
        "role_delete",
        "channel_create",
        "channel_update",
        "channel_delete",
        "overwrite_create",
        "overwrite_update",
        "overwrite_delete",
        "webhook_create",
        "webhook_update",
        "webhook_delete",
        "bot_add",
        "automod_rule_create",
        "automod_rule_update",
        "automod_rule_delete",
        "automod_block_message",
        "automod_flag_message",
        "automod_timeout_member",
        "automod_quarantine_user",
    }
)


@dataclass(frozen=True)
class AuditEvent:
    entry_id: int
    action: str
    actor_id: int | None
    target_id: int | None
    created_at: datetime
    details: dict[str, Any]


def is_own_role_change(entry: AuditLogEntry, bot_id: int, role_ids: Collection[int]) -> bool:
    """Indica si es el propio bot dando o quitando los roles de bienvenida o de avisos.

    Se miran también los roles: si alguien robara la clave del bot y diera otros, quedaría apuntado.
    """
    if entry.action.name != "member_role_update" or entry.user_id != bot_id:
        return False
    return {role.id for role in _added(entry) + _removed(entry)} <= set(role_ids)


def describe(entry: AuditLogEntry) -> AuditEvent | None:
    """Devuelve lo que hay que guardar, o `None` si esa acción no interesa."""
    action = entry.action.name
    if action not in TRACKED:
        return None

    details: dict[str, Any] = {}
    if action == "member_update":
        # Discord usa la misma acción para los cambios de apodo, que no interesan.
        if not hasattr(entry.after, "timed_out_until"):
            return None
        until = entry.after.timed_out_until
        action = "timeout" if until else "timeout_remove"
        if until:
            details["until"] = until.isoformat()
            details["duration_seconds"] = round((until - entry.created_at).total_seconds())
    elif action == "member_role_update":
        details["added_roles"] = [_text(role.name) for role in _added(entry)]
        details["removed_roles"] = [_text(role.name) for role in _removed(entry)]
    elif action == "message_delete":
        details["count"] = entry.extra.count
        details |= _channel(entry.extra.channel)
    elif action == "message_bulk_delete":
        details["count"] = entry.extra.count
        details |= _channel(entry.target)
    elif action.startswith(("role_", "channel_", "automod_rule_")):
        details |= _named_object(entry)
    elif action.startswith("automod_"):
        details["rule"] = _text(entry.extra.automod_rule_name)
        details |= _channel(entry.extra.channel)

    if entry.reason:
        details["reason"] = _text(entry.reason, MAX_REASON)
    return AuditEvent(
        entry_id=entry.id,
        action=action,
        actor_id=entry.user_id or None,
        target_id=getattr(entry.target, "id", None) or None,
        created_at=entry.created_at,
        # Lo que Discord no dice no ocupa sitio.
        details={key: value for key, value in details.items() if value not in (None, [], "")},
    )


def _added(entry: AuditLogEntry) -> list[Any]:
    return getattr(entry.after, "roles", [])


def _removed(entry: AuditLogEntry) -> list[Any]:
    return getattr(entry.before, "roles", [])


def _channel(channel: Any) -> dict[str, Any]:
    if channel is None:
        return {}
    # Un canal ya borrado llega sin nombre.
    return {"channel": _text(getattr(channel, "name", None)), "channel_id": str(channel.id)}


def _named_object(entry: AuditLogEntry) -> dict[str, Any]:
    """Nombre del rol, canal o regla y, si se ha editado, qué campos han cambiado."""
    old = getattr(entry.before, "name", None)
    new = getattr(entry.after, "name", None)
    details: dict[str, Any] = {"name": _text(new or old or getattr(entry.target, "name", None))}
    if entry.action.name.endswith("_update"):
        details["old_name"] = _text(old)
        # Solo los nombres de los campos: los valores pueden ser largos o llevar palabras vetadas.
        # discord.py repite el color con las dos grafías inglesas.
        details["changed"] = sorted({key.replace("colour", "color") for key, _ in entry.after})
    return details


def _text(value: str | None, limit: int = 100) -> str | None:
    # Postgres rechaza el carácter nulo: una sola entrada con él atascaría todas las siguientes.
    return value.replace("\x00", "")[:limit] if value else None
