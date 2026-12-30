"""Botón de avisos de directos."""

from types import SimpleNamespace

import aiohttp
import discord
import pytest
from fakes import ALERTS_ROLE, BOT, CHANNEL, HOME, http_error, member, settle, user

from tribbo.bot import alerts


@pytest.fixture
def answers(monkeypatch):
    """Lo que ve quien pulsa el botón."""
    seen = []

    async def defer(_response, *, ephemeral=False, thinking=False):
        seen.append(("espera", ephemeral))

    async def send(_webhook, text, *, ephemeral=False, **_options):
        seen.append((text, ephemeral))

    monkeypatch.setattr(discord.InteractionResponse, "defer", defer)
    monkeypatch.setattr(discord.InteractionResponse, "send_message", send)
    monkeypatch.setattr(discord.Webhook, "send", send)
    return seen


async def press(server, *, roles=()):
    """Pulsa el botón de un mensaje enviado antes de que arrancara este bot."""
    server.state.parse_interaction_create(
        {
            "id": "1",
            "application_id": str(BOT),
            "type": 3,
            "token": "x",
            "version": 1,
            "guild_id": str(HOME),
            "channel_id": str(CHANNEL),
            "member": member(100) | {"roles": [str(r) for r in roles], "permissions": "0"},
            "data": {"component_type": 2, "custom_id": "tribbo:stream-alerts"},
            "message": {
                "id": "77",
                "channel_id": str(CHANNEL),
                "author": user(BOT, bot=True),
                "content": "",
                "timestamp": "2027-01-01T00:00:00+00:00",
                "edited_timestamp": None,
                "tts": False,
                "mention_everyone": False,
                "mentions": [],
                "attachments": [],
                "embeds": [],
                "pinned": False,
                "type": 0,
            },
            "attachment_size_limit": 0,
            "entitlements": [],
        }
    )
    await settle()


async def test_old_buttons_work_after_a_restart(server, answers):
    await press(server)
    assert server.role_changes == [("add", 100, ALERTS_ROLE)]
    assert answers == [("espera", True), (alerts.ALERTS_ON, True)]


async def test_pressing_again_turns_alerts_off(server, answers):
    await press(server, roles=[ALERTS_ROLE])
    assert server.role_changes == [("remove", 100, ALERTS_ROLE)]
    assert answers[-1] == (alerts.ALERTS_OFF, True)


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (http_error(discord.Forbidden, 403, 50013), alerts.NOT_ALLOWED),
        (http_error(discord.DiscordServerError, 503, 0), alerts.FAILED),
        (aiohttp.ClientConnectionError(), alerts.FAILED),
        (TimeoutError(), alerts.FAILED),
    ],
)
async def test_failures_are_explained_in_private(server, answers, error, text):
    server.role_error = error
    await press(server)
    assert answers[-1] == (text, True)


async def test_pressing_too_fast_does_not_reach_discord(server, answers, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(alerts, "time", SimpleNamespace(monotonic=lambda: now[0]))
    await press(server)
    await press(server)
    assert len(server.role_changes) == 1
    assert answers[-1] == (alerts.TOO_FAST, True)
    now[0] += alerts.WAIT_SECONDS
    await press(server)
    assert len(server.role_changes) == 2
