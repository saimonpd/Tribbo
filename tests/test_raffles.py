"""Reglas de los sorteos, con un Discord simulado."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from tribbo.api import raffles as raffle_service
from tribbo.api.discord import DiscordError, RateLimitedError
from tribbo.api.raffles import RaffleService
from tribbo.core import bot_tasks, raffles, server_settings
from tribbo.core.members import Member
from tribbo.core.models import AuditEntry, BotTask, Raffle
from tribbo.core.raffles import JoinResult, RaffleData, RaffleError

ACTOR, SUB_ROLE = 900, 5  # el rol de sub de conftest.py


class FakeDiscord:
    """`members` guarda los roles de cada persona; quien no está, ha salido del servidor."""

    def __init__(self):
        self.members: dict[int, set[int]] = {}
        self.is_down = False

    async def get_member(self, user_id, *, fresh=False):
        if self.is_down:
            raise DiscordError("sin respuesta")
        roles = self.members.get(user_id)
        return None if roles is None else Member(user_id, f"m{user_id}", frozenset(roles))


@pytest.fixture
def discord():
    return FakeDiscord()


@pytest.fixture
def service(settings, sessions, discord):
    return RaffleService(settings, sessions, discord)


@pytest.fixture
def new_raffle(sessions, service, discord):
    async def create(people: int = 0, **values) -> int:
        data = RaffleData(
            **({"prize": "Taza", "ends_at": datetime.now(UTC) + timedelta(hours=1)} | values)
        )
        async with sessions.begin() as session:
            raffle = await raffles.create(session, data, actor_id=ACTOR, source="discord")
        for member_id in range(1, people + 1):
            discord.members[member_id] = {SUB_ROLE}
            assert await service.join(raffle.id, member_id) == JoinResult.JOINED
        return raffle.id

    return create


@pytest.fixture
def state(sessions):
    """Estado del sorteo y sus tiradas, tal como están guardados."""

    async def read(raffle_id: int):
        async with sessions() as session:
            return await raffles.find(session, raffle_id), await raffles.draws(session, raffle_id)

    return read


@pytest.mark.parametrize(
    "values",
    [
        {"prize": "  "},
        {"prize": "a" * 201},
        {"description": "a" * 1001},
        {"winners": 0},
        {"winners": 11},
        {"claim_hours": 0},
        {"claim_hours": 169},
        {"ends_at": datetime.now(UTC) - timedelta(minutes=5)},
        {"ends_at": datetime.now(UTC) + timedelta(days=61)},
    ],
)
async def test_invalid_raffles_are_rejected(new_raffle, values):
    with pytest.raises(RaffleError):
        await new_raffle(**values)


async def test_each_person_enters_once(new_raffle, service, sessions):
    raffle_id = await new_raffle(people=1)
    assert await service.join(raffle_id, 1) == JoinResult.ALREADY
    async with sessions() as session:
        assert await raffles.count_entries(session, [raffle_id]) == {raffle_id: 1}


async def test_who_can_enter(new_raffle, service, discord):
    raffle_id = await new_raffle(subs_only=True)
    discord.members = {1: set(), 2: {SUB_ROLE}}
    assert await service.join(raffle_id, 1) == JoinResult.SUBS_ONLY
    assert await service.join(raffle_id, 2) == JoinResult.JOINED
    with pytest.raises(RaffleError, match="estar en el servidor"):
        await service.join(raffle_id, 3)


async def test_nobody_enters_after_the_deadline(new_raffle, service, sessions, discord):
    raffle_id = await new_raffle()
    discord.members[1] = set()
    async with sessions.begin() as session:
        (await raffles.find(session, raffle_id)).ends_at = datetime.now(UTC)
    assert await service.join(raffle_id, 1) == JoinResult.CLOSED


async def test_draw_picks_different_people_and_tells_the_bot(new_raffle, service, state, sessions):
    raffle_id = await new_raffle(people=5, winners=3, claim_hours=24)
    await service.draw(raffle_id, actor_id=ACTOR, source="discord")
    raffle, draws = await state(raffle_id)
    assert raffle.status == "drawn"
    assert len({draw.member_id for draw in draws}) == 3
    assert all(draw.claim_until is None for draw in draws)
    async with sessions() as session:
        tasks = (await session.scalars(select(BotTask).order_by(BotTask.id.desc()))).first()
        actions = (await session.scalars(select(AuditEntry.action).order_by(AuditEntry.id))).all()
    assert (tasks.kind, len(tasks.payload["draw_ids"])) == ("raffle.winners", 3)
    assert actions == ["raffle.create", "raffle.close", "raffle.draw"]


async def test_a_raffle_is_drawn_only_once(new_raffle, service):
    raffle_id = await new_raffle(people=2)
    await service.draw(raffle_id, actor_id=ACTOR, source="web")
    with pytest.raises(RaffleError, match="ya no está abierto"):
        await service.draw(raffle_id, actor_id=ACTOR, source="web")


async def test_requirements_are_checked_again_when_drawing(new_raffle, service, discord, state):
    raffle_id = await new_raffle(people=3, subs_only=True, winners=3)
    discord.members = {2: set(), 3: {SUB_ROLE}}  # la 1 se ha ido y la 2 ya no es sub
    await service.draw(raffle_id, actor_id=ACTOR, source="web")
    assert [draw.member_id for draw in (await state(raffle_id))[1]] == [3]


async def test_raffle_without_valid_entries_ends_without_winner(new_raffle, service, state):
    raffle_id = await new_raffle()
    await service.draw(raffle_id, actor_id=ACTOR, source="web")
    raffle, draws = await state(raffle_id)
    assert (raffle.status, draws) == ("drawn", [])


async def test_raffles_are_drawn_on_time(new_raffle, service, state):
    raffle_id = await new_raffle(people=1)
    await service.check(datetime.now(UTC))
    assert (await state(raffle_id))[0].status == "open"
    await service.check(datetime.now(UTC) + timedelta(hours=2))
    raffle, draws = await state(raffle_id)
    assert (raffle.status, [d.drawn_by for d in draws]) == ("drawn", [None])


async def test_discord_down_leaves_the_draw_for_later(new_raffle, service, discord, state):
    raffle_id = await new_raffle(people=1)
    discord.is_down = True
    with pytest.raises(RaffleError, match="Discord no responde"):
        await service.draw(raffle_id, actor_id=ACTOR, source="web")
    await service.check(datetime.now(UTC))
    assert (await state(raffle_id))[0].status == "closed"
    discord.is_down = False
    await service.check(datetime.now(UTC))
    raffle, draws = await state(raffle_id)
    assert (raffle.status, len(draws)) == ("drawn", 1)


async def test_redraw_never_repeats_a_person(new_raffle, service, state):
    raffle_id = await new_raffle(people=3)
    await service.draw(raffle_id, actor_id=ACTOR, source="web")
    for _ in range(2):
        last = (await state(raffle_id))[1][-1]
        await service.redraw(last.id, actor_id=ACTOR, source="web")
    draws = (await state(raffle_id))[1]
    assert sorted(draw.member_id for draw in draws) == [1, 2, 3]
    assert [draw.replaced_at is not None for draw in draws] == [True, True, False]
    with pytest.raises(RaffleError, match="No queda nadie"):
        await service.redraw(draws[-1].id, actor_id=ACTOR, source="web")
    with pytest.raises(RaffleError):
        await service.redraw(draws[0].id, actor_id=ACTOR, source="web")


async def test_claiming(new_raffle, service, sessions, state):
    raffle_id = await new_raffle(people=2, claim_hours=1)
    await service.draw(raffle_id, actor_id=ACTOR, source="web")
    winner = (await state(raffle_id))[1][0].member_id
    async with sessions.begin() as session:
        with pytest.raises(RaffleError, match="no es tuyo"):
            await raffles.claim(session, raffle_id, 3 - winner)
        await raffles.claim(session, raffle_id, winner)
    async with sessions.begin() as session:
        with pytest.raises(RaffleError, match="Ya habías"):
            await raffles.claim(session, raffle_id, winner)
    await service.check(datetime.now(UTC) + timedelta(hours=2))
    assert len((await state(raffle_id))[1]) == 1  # reclamado: no pasa a otra persona


async def test_unclaimed_prizes_pass_on_until_nobody_is_left(new_raffle, service, sessions, state):
    raffle_id = await new_raffle(people=2, claim_hours=1)
    await service.draw(raffle_id, actor_id=ACTOR, source="web")
    first = (await state(raffle_id))[1][0].member_id
    late = datetime.now(UTC) + timedelta(hours=2)
    await service.check(late)
    assert len((await state(raffle_id))[1]) == 1  # sin anunciar no corre el plazo
    for _ in range(3):
        async with sessions.begin() as session:
            ids = [draw.id for draw in await raffles.draws(session, raffle_id)]
            await raffles.announced(session, raffle_id, ids)
        await service.check(late)
    draws = (await state(raffle_id))[1]
    assert [draw.member_id for draw in draws] == [first, 3 - first]
    assert all(draw.replaced_at for draw in draws)
    async with sessions.begin() as session:
        with pytest.raises(RaffleError):
            await raffles.claim(session, raffle_id, first)


async def test_only_open_raffles_can_change(new_raffle, sessions, state):
    raffle_id = await new_raffle()
    data = RaffleData(prize="Camiseta", ends_at=datetime.now(UTC) + timedelta(days=1))
    async with sessions.begin() as session:
        await raffles.edit(session, raffle_id, data, actor_id=ACTOR)
        await raffles.cancel(session, raffle_id, actor_id=ACTOR, source="web")
    raffle, _ = await state(raffle_id)
    assert (raffle.prize, raffle.status) == ("Camiseta", "cancelled")
    async with sessions.begin() as session:
        with pytest.raises(RaffleError):
            await raffles.edit(session, raffle_id, data, actor_id=ACTOR)


async def test_every_entry_can_win(new_raffle, service, sessions):
    raffle_id = await new_raffle(people=4)
    async with sessions() as session:
        raffle = await session.get(Raffle, raffle_id)
    seen = {(await service._choose(raffle, 1))[0] for _ in range(200)}
    assert seen == {1, 2, 3, 4}


async def test_a_raffle_stuck_without_winner_can_be_cancelled(
    new_raffle, service, sessions, state, discord
):
    raffle_id = await new_raffle(people=1)
    discord.is_down = True
    with pytest.raises(RaffleError):
        await service.draw(raffle_id, actor_id=ACTOR, source="web")
    async with sessions.begin() as session:
        await raffles.cancel(session, raffle_id, actor_id=ACTOR, source="web")
    discord.is_down = False
    await service.check(datetime.now(UTC))
    raffle, draws = await state(raffle_id)
    assert (raffle.status, draws) == ("cancelled", [])


async def test_old_raffles_are_deleted_with_their_people(new_raffle, service, sessions):
    old, recent = await new_raffle(people=2), await new_raffle(people=1)
    await service.draw(old, actor_id=ACTOR, source="web")
    now = datetime.now(UTC)
    async with sessions.begin() as session:
        (await raffles.find(session, old)).ends_at = now - timedelta(days=366)
    async with sessions.begin() as session:
        assert await raffles.delete_expired(session, now) == 1
    async with sessions() as session:
        assert [r.id for r in await raffles.recent(session)] == [recent]
        assert await raffles.count_entries(session, [old, recent]) == {old: 0, recent: 1}
        assert await raffles.draws(session, old) == []


async def test_sixty_days_is_allowed(new_raffle):
    await new_raffle(ends_at=datetime.now(UTC) + timedelta(days=60, seconds=1))


async def test_choosing_a_channel_publishes_unfinished_raffles(new_raffle, sessions):
    raffle_id, cancelled = await new_raffle(), await new_raffle()
    async with sessions.begin() as session:
        await raffles.cancel(session, cancelled, actor_id=ACTOR, source="web")
        for task in await bot_tasks.pending(session):
            await bot_tasks.finish(session, task.id)
    changes = server_settings.Changes(
        None, None, "Hola", raffles_channel_id=9, streams_channel_id=None
    )
    async with sessions.begin() as session:
        await server_settings.update(session, changes, actor_id=ACTOR)
    async with sessions() as session:
        tasks = await bot_tasks.pending(session)
    assert [(t.kind, t.payload) for t in tasks] == [("raffle.refresh", {"raffle_id": raffle_id})]


async def test_the_deadline_starts_only_once_when_announced(new_raffle, service, sessions, state):
    raffle_id = await new_raffle(people=1, claim_hours=24)
    await service.draw(raffle_id, actor_id=ACTOR, source="web")
    draw = (await state(raffle_id))[1][0]
    untils = []
    for _ in range(2):  # el bot puede repetirlo si no le llega la respuesta
        async with sessions.begin() as session:
            await raffles.announced(session, raffle_id, [draw.id])
        untils.append((await state(raffle_id))[1][0].claim_until)
    assert untils[0] == untils[1]
    assert timedelta(hours=23) < untils[0] - datetime.now(UTC) <= timedelta(hours=24)


async def test_a_prize_claimed_meanwhile_is_not_taken_away(new_raffle, service, sessions, state):
    raffle_id = await new_raffle(people=2, claim_hours=24)
    await service.draw(raffle_id, actor_id=ACTOR, source="web")
    draw = (await state(raffle_id))[1][0]
    async with sessions.begin() as session:
        await raffles.claim(session, raffle_id, draw.member_id)
    with pytest.raises(RaffleError, match="Acaban de reclamar"):
        await service.redraw(draw.id, actor_id=ACTOR, source="web")
    await service.redraw(draw.id, actor_id=ACTOR, source="web", even_if_claimed=True)
    assert len((await state(raffle_id))[1]) == 2


async def test_who_repeats_a_draw_cannot_win_it(new_raffle, service, state):
    raffle_id = await new_raffle(people=2)
    await service.draw(raffle_id, actor_id=ACTOR, source="web")
    draw = (await state(raffle_id))[1][0]
    with pytest.raises(RaffleError, match="No queda nadie"):
        await service.redraw(draw.id, actor_id=3 - draw.member_id, source="web")


async def test_extending_the_deadline_at_the_last_moment_is_respected(
    new_raffle, service, sessions, state
):
    raffle_id = await new_raffle(people=1)
    old, _ = await state(raffle_id)
    later = datetime.now(UTC) + timedelta(days=2)
    async with sessions.begin() as session:
        await raffles.edit(session, raffle_id, RaffleData(prize="Taza", ends_at=later), actor_id=1)
    with pytest.raises(RaffleError, match="ampliado"):
        await service._draw_on_time(old, old.ends_at)
    assert (await state(raffle_id))[0].status == "open"


async def test_a_broken_raffle_does_not_stop_the_others(new_raffle, service, state, monkeypatch):
    broken, healthy = await new_raffle(people=1), await new_raffle(people=1)
    original = service._draw_on_time

    async def draw(raffle, now):
        if raffle.id == broken:
            raise RuntimeError
        await original(raffle, now)

    monkeypatch.setattr(service, "_draw_on_time", draw)
    await service.check(datetime.now(UTC) + timedelta(hours=2))
    assert (await state(healthy))[0].status == "drawn"


async def test_a_draw_waits_when_discord_asks_to(new_raffle, service, discord, state, monkeypatch):
    raffle_id = await new_raffle(people=3, winners=3)
    waits, original = [], discord.get_member

    async def busy(user_id, *, fresh=False):
        if len(waits) < 2:
            raise RateLimitedError(4)
        return await original(user_id, fresh=fresh)

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(discord, "get_member", busy)
    monkeypatch.setattr(raffle_service.asyncio, "sleep", sleep)
    await service.draw(raffle_id, actor_id=ACTOR, source="web")
    assert waits == [4, 4]
    assert len((await state(raffle_id))[1]) == 3


async def test_the_audit_says_what_was_edited(new_raffle, sessions):
    raffle_id = await new_raffle(prize="Taza")
    async with sessions.begin() as session:
        ends_at = (await raffles.find(session, raffle_id)).ends_at
        data = RaffleData(prize="Camiseta", ends_at=ends_at, subs_only=True)
        for _ in range(2):  # guardar sin cambios no apunta nada
            await raffles.edit(session, raffle_id, data, actor_id=ACTOR)
        query = select(AuditEntry).where(AuditEntry.action == "raffle.edit")
        entry = (await session.scalars(query)).one()
    assert entry.details["changes"] == {
        "prize": {"before": "Taza", "after": "Camiseta"},
        "subs_only": {"before": False, "after": True},
    }


async def test_choosing_a_channel_announces_pending_winners(new_raffle, service, sessions, state):
    raffle_id = await new_raffle(people=1, claim_hours=24)
    await service.draw(raffle_id, actor_id=ACTOR, source="web")
    draw_id = (await state(raffle_id))[1][0].id
    async with sessions.begin() as session:
        for task in await bot_tasks.pending(session):
            await bot_tasks.finish(session, task.id)
        await raffles.publish_unfinished(session)
    async with sessions() as session:
        tasks = await bot_tasks.pending(session)
    assert [t.kind for t in tasks] == ["raffle.refresh", "raffle.winners"]
    assert tasks[1].payload == {"raffle_id": raffle_id, "draw_ids": [draw_id]}
