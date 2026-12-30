"""Ajustes del servidor que se cambian desde la web."""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from tribbo.core import audit, raffles
from tribbo.core.models import ServerSettings

MAX_WELCOME = 1000


@dataclass(frozen=True)
class Changes:
    welcome_channel_id: int | None
    welcome_role_id: int | None
    welcome_message: str
    raffles_channel_id: int | None
    streams_channel_id: int | None


async def get(session: AsyncSession) -> ServerSettings:
    settings = await session.get(ServerSettings, 1)
    if settings is None:
        settings = ServerSettings(id=1)
        session.add(settings)
        await session.flush()
    return settings


async def update(session: AsyncSession, changes: Changes, *, actor_id: int) -> list[str]:
    """Guarda los cambios, los apunta en la auditoría y devuelve qué campos han cambiado."""
    message = changes.welcome_message.strip()
    if not message or len(message) > MAX_WELCOME:
        raise ValueError(f"El mensaje debe tener entre 1 y {MAX_WELCOME} caracteres")
    settings = await get(session)
    changed: dict[str, dict[str, str | None] | None] = {}
    for name, value in (vars(changes) | {"welcome_message": message}).items():
        before = getattr(settings, name)
        if before != value:
            setattr(settings, name, value)
            # Del mensaje basta con saber que cambió; de canales y roles, cuál era y cuál es.
            is_id = name != "welcome_message"
            changed[name] = (
                {"before": _as_text(before), "after": _as_text(value)} if is_id else None
            )
    if changed:
        audit.record(
            session,
            source="web",
            action="settings.update",
            actor_id=actor_id,
            details={"changed": changed},
        )
    if "raffles_channel_id" in changed and settings.raffles_channel_id is not None:
        await raffles.publish_unfinished(session)
    return list(changed)


def _as_text(id_: int | None) -> str | None:
    return None if id_ is None else str(id_)
