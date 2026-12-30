"""El bot cuenta cuánta gente hay y lo manda a la API cada hora."""

import json

import discord
import httpx
import pytest
from fakes import ALERTS_ROLE, HOME, OTHER_GUILD, member, settle
from sqlalchemy import select

from tribbo.api.app import create_app
from tribbo.bot import stats
from tribbo.bot.api import ApiClient, create_http
from tribbo.core.models import DailyStats


@pytest.fixture
def sent(api):
    """Lo que llega a `/internal/stats`. Tiene que pedirse antes que `start_bot`."""
    received = []
    handle = api.handle

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/internal/stats":
            return handle(request)
        if api.down:
            raise httpx.ConnectError("caída", request=request)
        received.append(json.loads(request.content))
        return httpx.Response(204)

    api.handle = answer
    return received


def add(server, member_id, *, bot=False, alerts=False, guild=HOME):
    data = member(member_id, bot=bot) | {"roles": [str(ALERTS_ROLE)] if alerts else []}
    server.state.parse_guild_member_add({"guild_id": str(guild), **data})


async def test_counts_people_on_connect_and_then_every_hour(api, sent, start_bot, clock):
    server = await start_bot()
    add(server, 100)
    add(server, 101, alerts=True)
    add(server, 102, bot=True, alerts=True)
    add(server, 103, guild=OTHER_GUILD)
    await settle()
    assert sent == [{"members": 2, "alerts": 1}]

    add(server, 104, alerts=True)
    await clock.advance(stats.EVERY_SECONDS - 1)
    assert len(sent) == 1
    await clock.advance(1)
    assert sent[1] == {"members": 3, "alerts": 2}


async def test_a_failing_api_is_retried_the_next_hour(api, sent, start_bot, clock, caplog):
    server = await start_bot()
    add(server, 100)
    api.down = True
    await settle()
    assert "No se han guardado las estadísticas" in caplog.text
    api.down = False
    await clock.advance(stats.EVERY_SECONDS)
    assert sent == [{"members": 1, "alerts": 0}]


async def test_waits_for_the_member_list(api, sent, start_bot, monkeypatch):
    server = await start_bot()
    guild = server.bot.home
    add(server, 100)
    guild._member_count = 2  # Discord dice que hay más de los que han llegado

    async def chunk(self, *, cache=True):
        assert sent == []
        add(server, 101)
        self._member_count = 2

    monkeypatch.setattr(discord.Guild, "chunk", chunk)
    await settle()
    assert sent == [{"members": 2, "alerts": 0}]


async def test_sends_nothing_without_the_list(api, sent, start_bot, clock, monkeypatch):
    server = await start_bot()
    server.bot.home._member_count = 5

    async def chunk(self, *, cache=True):
        raise TimeoutError

    monkeypatch.setattr(discord.Guild, "chunk", chunk)
    await clock.advance(stats.EVERY_SECONDS)
    assert sent == []


async def test_the_real_api_accepts_the_count(settings, sessions):
    app = create_app(settings)
    app.state.sessions = sessions
    real = create_http(settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url=real.base_url, headers=real.headers
    ) as http:
        await ApiClient(http).save_stats(members=12, alerts=3)
    await real.aclose()
    async with sessions() as session:
        saved = (await session.scalars(select(DailyStats))).one()
    assert (saved.members, saved.alerts) == (12, 3)


async def test_after_a_failure_it_tries_again_soon(api, sent, start_bot, clock):
    api.down = True
    server = await start_bot()
    server.join(100)
    await clock.advance(1)
    api.down = False
    await clock.advance(stats.RETRY_SECONDS)
    assert len(sent) == 1
