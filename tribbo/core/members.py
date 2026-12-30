"""Miembros del servidor de Discord y lo que puede hacer cada uno."""

from dataclasses import dataclass

from tribbo.core.config import Settings


@dataclass(frozen=True)
class Member:
    id: int
    name: str
    role_ids: frozenset[int]


def is_admin(member: Member, settings: Settings) -> bool:
    return settings.discord_admin_role_id in member.role_ids


def is_moderator(member: Member, settings: Settings) -> bool:
    """Puede gestionar sorteos. Los admins también."""
    return is_admin(member, settings) or settings.discord_mod_role_id in member.role_ids
