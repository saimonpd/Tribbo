from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from tribbo.core import audit
from tribbo.core.models import AuditEntry

NOW = datetime(2027, 1, 1, 12, tzinfo=UTC)
# Los IDs de Discord no caben en 32 bits.
DISCORD_ID = 2**62


async def test_record_saves_the_entry(sessions):
    async with sessions.begin() as session:
        audit.record(
            session,
            source="web",
            action="raffle.create",
            actor_id=DISCORD_ID,
            details={"premio": "Una taza"},
        )
    async with sessions() as session:
        entry = (await session.scalars(select(AuditEntry))).one()
    assert (entry.source, entry.action, entry.actor_id) == ("web", "raffle.create", DISCORD_ID)
    assert entry.details == {"premio": "Una taza"}
    assert entry.created_at is not None


async def test_entry_disappears_if_the_change_fails(sessions):
    with pytest.raises(RuntimeError):
        async with sessions.begin() as session:
            audit.record(session, source="web", action="raffle.create")
            raise RuntimeError
    async with sessions() as session:
        assert (await session.scalars(select(AuditEntry))).all() == []


async def test_unknown_source_is_rejected(sessions):
    with pytest.raises(IntegrityError):
        async with sessions.begin() as session:
            audit.record(session, source="otra", action="x")


async def test_delete_expired_keeps_the_last_90_days(sessions):
    async with sessions.begin() as session:
        for days in (0, 89, 91, 400):
            entry = audit.record(session, source="discord", action=f"hace-{days}")
            entry.created_at = NOW - timedelta(days=days)
    async with sessions.begin() as session:
        assert await audit.delete_expired(session, now=NOW) == 2
        kept = (await session.scalars(select(AuditEntry.action))).all()
    assert sorted(kept) == ["hace-0", "hace-89"]


async def test_delete_expired_boundary_is_exactly_90_days(sessions):
    ages = {"justo": timedelta(days=90), "pasado": timedelta(days=90, seconds=1)}
    async with sessions.begin() as session:
        for action, age in ages.items():
            entry = audit.record(session, source="discord", action=action)
            entry.created_at = NOW - age
    async with sessions.begin() as session:
        assert await audit.delete_expired(session, now=NOW) == 1
        assert (await session.scalars(select(AuditEntry.action))).all() == ["justo"]


async def test_delete_expired_uses_the_current_time_by_default(sessions):
    async with sessions.begin() as session:
        audit.record(session, source="web", action="nueva")  # fecha puesta por la base de datos
        old = audit.record(session, source="web", action="antigua")
        old.created_at = datetime.now(UTC) - timedelta(days=91)
    async with sessions.begin() as session:
        assert await audit.delete_expired(session) == 1
        assert (await session.scalars(select(AuditEntry.action))).all() == ["nueva"]
