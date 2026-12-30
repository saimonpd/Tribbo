"""Reglas de permisos según los roles de Discord."""

import pytest

from tribbo.core.members import Member, is_admin, is_moderator


@pytest.mark.parametrize(
    ("roles", "admin", "moderator"),
    [
        (set(), False, False),
        ({3}, True, True),  # admin
        ({4}, False, True),  # moderación
        ({5, 6}, False, False),  # sub y avisos de directo no dan permisos
        ({2}, False, False),  # el ID del servidor es el de @everyone
    ],
)
def test_permissions_by_role(settings, roles, admin, moderator):
    member = Member(id=77, name="Ana", role_ids=frozenset(roles))
    assert is_admin(member, settings) is admin
    assert is_moderator(member, settings) is moderator
