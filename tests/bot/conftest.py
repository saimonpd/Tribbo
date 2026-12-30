"""Fixtures del bot: un bot de verdad con un Discord y una API de mentira."""

import asyncio
from collections.abc import Callable
from typing import Any

import discord
import httpx
import pytest
from discord.webhook.async_ import AsyncWebhookAdapter
from fakes import (
    BOT,
    HOME,
    MODERATOR,
    OTHER_GUILD,
    Clock,
    FakeApi,
    FakeDiscord,
    entry_id,
    guild,
    user,
)

from tribbo.bot import api as api_module
from tribbo.bot import client, tasks
from tribbo.bot.api import ApiClient
from tribbo.bot.client import TribboBot


@pytest.fixture
def make_entry() -> Callable[..., dict[str, Any]]:
    def make(minutes: int, action: discord.AuditLogAction, **fields: Any) -> dict[str, Any]:
        return {
            "id": str(entry_id(minutes)),
            "action_type": action.value,
            "user_id": str(MODERATOR),
            "target_id": "100",
        } | fields

    return make


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(asyncio, "sleep", clock.sleep)
    monkeypatch.setattr(api_module, "time", clock)
    monkeypatch.setattr(tasks, "time", clock)
    monkeypatch.setattr(client, "SHUTDOWN_SECONDS", 0.01)
    return clock


@pytest.fixture
def api() -> FakeApi:
    return FakeApi()


@pytest.fixture
async def start_bot(settings, api, clock, monkeypatch):
    """Arranca bots sin conectarlos. Arrancar otro equivale a reiniciar."""
    started: list[FakeDiscord] = []
    transport = httpx.MockTransport(api.handle)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:

        async def start() -> FakeDiscord:
            bot = TribboBot(settings, ApiClient(http))
            await bot._async_setup_hook()
            server = FakeDiscord(bot)
            monkeypatch.setattr(AsyncWebhookAdapter, "request", server.answer)
            await bot.setup_hook()
            state = bot._connection
            state.user = discord.ClientUser(state=state, data=user(BOT, bot=True))
            for guild_id in (HOME, OTHER_GUILD):
                state._add_guild_from_data(guild(guild_id))
            bot._ready.set()
            started.append(server)
            return server

        yield start
        for server in started:
            await server.bot.close()


@pytest.fixture
async def server(start_bot) -> FakeDiscord:
    return await start_bot()
