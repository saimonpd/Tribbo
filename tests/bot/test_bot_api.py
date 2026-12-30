"""Cliente de la API interna y arranque del bot."""

from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import select

from tribbo.api.app import create_app
from tribbo.bot.api import ApiClient, ApiError, create_http
from tribbo.bot.audit_entries import AuditEvent
from tribbo.bot.client import TribboBot
from tribbo.core import server_settings
from tribbo.core.models import AuditEntry, MemberEvent

NOW = datetime(2027, 1, 1, tzinfo=UTC)
BIG_ID = 2**62


def client_answering(response):
    transport = httpx.MockTransport(lambda _request: response)
    return ApiClient(httpx.AsyncClient(transport=transport, base_url="http://test"))


async def test_works_with_the_real_api(settings, sessions):
    app = create_app(settings)
    app.state.sessions = sessions
    async with sessions.begin() as session:
        (await server_settings.get(session)).welcome_channel_id = BIG_ID
    real = create_http(settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url=real.base_url, headers=real.headers
    ) as http:
        api = ApiClient(http)
        known = await api.get_settings()
        assert (known.welcome_channel_id, known.welcome_role_id) == (BIG_ID, None)
        assert await api.get_last_audit_id() is None
        event = AuditEvent(BIG_ID, "ban", 5, None, NOW, {"reason": "spam"})
        await api.add_audit_event(event)
        await api.add_audit_event(event)
        assert await api.get_last_audit_id() == BIG_ID
        await api.add_member_event(7, "leave", NOW)
    await real.aclose()
    async with sessions() as session:
        saved = (await session.scalars(select(AuditEntry))).one()
        assert (saved.action, saved.actor_id, saved.target_id) == ("ban", 5, None)
        assert (await session.scalars(select(MemberEvent))).one().kind == "leave"


async def test_settings_are_remembered_for_30_seconds(server, api, clock):
    client = server.bot.api
    await client.get_settings()
    api.settings["welcome_message"] = "Nuevo"
    clock.now = 29
    assert (await client.get_settings()).welcome_message != "Nuevo"
    clock.now = 30
    assert (await client.get_settings()).welcome_message == "Nuevo"
    assert len(api.calls) == 2


async def test_with_the_api_down_the_last_settings_are_used(server, api, clock):
    client = server.bot.api
    known = await client.get_settings()
    api.down = True
    clock.now = 60
    assert await client.get_settings() == known
    assert await client.get_settings() == known
    assert len(api.calls) == 2  # no insiste en cada entrada


async def test_unknown_settings_are_an_error(server, api):
    api.down = True
    with pytest.raises(ApiError):
        await server.bot.api.get_settings()


@pytest.mark.parametrize(
    ("response", "rejected"),
    [
        (httpx.Response(422, text="dato privado"), True),
        (httpx.Response(500, text="dato privado"), False),
        (httpx.Response(401, text="dato privado"), False),
        (httpx.Response(200, text="dato privado"), False),
        (httpx.Response(200, json=["dato privado"]), False),
        (httpx.Response(200, json={"discord_entry_id": "dato privado"}), False),
    ],
)
async def test_errors_say_nothing_private(response, rejected):
    with pytest.raises(ApiError) as caught:
        await client_answering(response).get_last_audit_id()
    assert caught.value.rejected == rejected
    assert "privado" not in str(caught.value)


async def test_the_token_does_not_go_through_a_proxy(settings, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:3128")
    async with create_http(settings) as http:
        assert http._mounts == {}
        assert http.headers["Authorization"] == f"Bearer {'i' * 48}"


async def test_minimal_intents_and_no_mentions(server):
    bot = server.bot
    assert {name for name, on in bot.intents if on} == {"guilds", "members", "moderation"}
    assert bot.allowed_mentions.to_dict() == {"parse": []}


@pytest.mark.parametrize("sync_commands", [False, True])
async def test_commands_are_synced_only_on_request(settings, monkeypatch, sync_commands):
    async with httpx.AsyncClient() as http:
        bot = TribboBot(settings, ApiClient(http), sync_commands=sync_commands)
        guilds = []

        async def sync(*, guild):
            guilds.append(guild.id)
            return []

        monkeypatch.setattr(bot.tree, "sync", sync)
        await bot._async_setup_hook()
        await bot.setup_hook()
        await bot.close()
    assert guilds == ([settings.discord_guild_id] if sync_commands else [])
