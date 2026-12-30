"""Números del panel y búsqueda en la auditoría."""

from datetime import UTC, date, datetime, timedelta

import pytest

from tribbo.core import audit, member_events, stats
from tribbo.core.audit import Filters
from tribbo.core.models import Raffle, RaffleEntry, Stream

NOW = datetime(2027, 6, 30, 12, tzinfo=UTC)


def ago(**delta) -> datetime:
    return NOW - timedelta(**delta)


@pytest.fixture
async def session(sessions):
    async with sessions() as session:
        yield session


async def test_without_data(session):
    result = await stats.summary(session, NOW)
    assert (result.latest, result.joins, result.raffles) == (None, 0, 0)
    assert result.retention.percent is None


async def test_the_last_photo_of_the_day_wins_in_madrid_time(session):
    # Las 22:30 UTC de verano ya son el día siguiente en Madrid.
    for hour, minute, members in ((10, 0, 5), (12, 0, 7), (22, 30, 9)):
        when = datetime(2027, 6, 29, hour, minute, tzinfo=UTC)
        await stats.save_today(session, members=members, alerts=1, now=when)
    history = (await stats.summary(session, NOW)).history
    assert [(d.day, d.members) for d in history] == [(date(2027, 6, 29), 7), (date(2027, 6, 30), 9)]


async def test_retention(session):
    events = [
        (1, "join", ago(days=20)),  # sigue
        (2, "join", ago(days=20)),  # se fue al segundo día
        (2, "leave", ago(days=18)),
        (3, "join", ago(days=20)),  # se fue, pero pasada la semana
        (3, "leave", ago(days=10)),
        (4, "join", ago(days=25)),  # salió, volvió y sigue
        (4, "leave", ago(days=24)),
        (4, "join", ago(days=15)),
        (5, "join", ago(days=2)),  # demasiado reciente para saberlo
    ]
    for member_id, kind, when in events:
        await member_events.record(session, member_id=member_id, kind=kind, occurred_at=when)
    result = await stats.summary(session, NOW)
    assert (result.retention.joined, result.retention.stayed) == (4, 3)
    assert result.retention.percent == 75
    assert (result.joins, result.leaves) == (6, 3)


async def test_raffles_and_streams(session):
    for id_, status in ((1, "drawn"), (2, "open"), (3, "cancelled")):
        session.add(
            Raffle(id=id_, prize="x", status=status, ends_at=NOW, created_at=NOW, created_by=1)
        )
        session.add_all(RaffleEntry(raffle_id=id_, member_id=m) for m in (1, id_ + 1))
    for id_, is_resumed in (("a", False), ("b", True)):
        start = ago(hours=3)
        session.add(
            Stream(
                twitch_id=id_,
                title="",
                game="",
                started_at=start,
                last_seen_at=start + timedelta(minutes=90),
                is_resumed=is_resumed,
            )
        )
    result = await stats.summary(session, NOW)
    assert (result.raffles, result.raffle_people) == (2, 3)
    assert (result.streams, result.stream_hours) == (1, 3.0)


async def test_audit_search(session):
    rows = [("ban", 1, 2), ("kick", 1, 3), ("raffle.create", 2, None), ("ban", 3, 1)]
    for minutes, (action, actor, target) in enumerate(rows):
        source = "web" if "." in action else "discord"
        audit.record(
            session,
            source=source,
            action=action,
            actor_id=actor,
            target_id=target,
            created_at=ago(minutes=minutes),
        )
    await session.flush()

    async def search(**filters) -> list[tuple[str, int]]:
        found = await audit.search(session, Filters(**filters))
        return [(entry.action, entry.actor_id) for entry in found]

    assert [actor for _, actor in await search()] == [1, 1, 2, 3]
    assert await search(actions=("ban",)) == [("ban", 1), ("ban", 3)]
    assert await search(source="web") == [("raffle.create", 2)]
    assert await search(person_id=2) == [("ban", 1), ("raffle.create", 2)]
    assert await search(since=ago(minutes=1), until=NOW) == [("kick", 1)]


async def test_audit_pages_follow_the_date_even_with_late_entries(session):
    # La última en guardarse es la más antigua: la recuperó el bot tras un corte.
    for minutes in (0, 1, 1, 5, 3):
        audit.record(
            session, source="discord", action=str(minutes), created_at=ago(minutes=minutes)
        )
        await session.flush()
    seen, last = [], None
    while page := await audit.search(session, Filters(), before_id=last, limit=2):
        seen += [entry.action for entry in page]
        last = page[-1].id
    assert seen == ["0", "1", "1", "3", "5"]
