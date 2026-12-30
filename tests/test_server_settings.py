import pytest
from sqlalchemy import select

from tribbo.core import server_settings
from tribbo.core.models import AuditEntry
from tribbo.core.server_settings import Changes


def changes(**values) -> Changes:
    defaults = {
        "welcome_channel_id": None,
        "welcome_role_id": None,
        "welcome_message": "Hola, {nombre}",
        "raffles_channel_id": None,
        "streams_channel_id": None,
    }
    return Changes(**(defaults | values))


async def test_changes_are_saved_and_audited_once(sessions):
    for expected in (["welcome_channel_id", "welcome_message"], []):
        async with sessions.begin() as session:
            new = changes(welcome_channel_id=9)
            assert await server_settings.update(session, new, actor_id=1) == expected
    async with sessions() as session:
        assert (await server_settings.get(session)).welcome_channel_id == 9
        entry = (await session.scalars(select(AuditEntry))).one()
    assert (entry.action, entry.actor_id) == ("settings.update", 1)
    change = {"before": None, "after": "9"}
    assert entry.details == {"changed": {"welcome_channel_id": change, "welcome_message": None}}


@pytest.mark.parametrize("message", ["", "   ", "a" * 1001])
async def test_invalid_welcome_message(sessions, message):
    async with sessions() as session:
        with pytest.raises(ValueError, match="entre 1 y 1000"):
            await server_settings.update(session, changes(welcome_message=message), actor_id=1)
