import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from tribbo.api import maintenance
from tribbo.core import audit
from tribbo.core.models import AuditEntry


@pytest.fixture
def two_rounds(monkeypatch):
    """Sustituye la espera de un día: corta el bucle en la segunda vuelta."""
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(maintenance.asyncio, "sleep", fake_sleep)
    return waits


async def test_expired_entries_are_deleted_for_good(sessions, two_rounds):
    async with sessions.begin() as session:
        audit.record(session, source="web", action="reciente")
        old = audit.record(session, source="web", action="antigua")
        old.created_at = datetime.now(UTC) - timedelta(days=100)
    with pytest.raises(asyncio.CancelledError):
        await maintenance.run_daily(sessions)
    async with sessions() as session:
        assert (await session.scalars(select(AuditEntry.action))).all() == ["reciente"]
    assert two_rounds == [maintenance.DAY] * 2


async def test_a_failure_does_not_stop_the_next_rounds(sessions, two_rounds, monkeypatch, caplog):
    async def fail(_session):
        raise RuntimeError("dato-privado")

    monkeypatch.setattr(maintenance.audit, "delete_expired", fail)
    with pytest.raises(asyncio.CancelledError):
        await maintenance.run_daily(sessions)
    assert len(two_rounds) == 2
    assert "RuntimeError" in caplog.text
    assert "dato-privado" not in caplog.text
