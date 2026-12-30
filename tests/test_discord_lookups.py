"""Canales y roles que se ofrecen en los ajustes del panel."""

import httpx
import pytest

from tribbo.api.discord import DANGEROUS_BITS, DiscordClient

BOT_ROLE = 20


def role(id_: int, *, position: int = 1, permissions: int = 0, managed: bool = False) -> dict:
    return {
        "id": str(id_),
        "name": f"rol {id_}",
        "position": position,
        "permissions": str(permissions),
        "managed": managed,
    }


async def assignable(settings, *roles: dict) -> list[int]:
    def answer(request):
        if request.url.path.endswith("/roles"):
            return httpx.Response(200, json=[role(BOT_ROLE, position=10), *roles])
        return httpx.Response(200, json={"roles": [str(BOT_ROLE)]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
        return [found.id for found in await DiscordClient(settings, http).get_assignable_roles()]


async def test_only_harmless_roles_below_the_bot(settings):
    roles = [
        role(30, position=2),
        role(31, position=9),
        role(32, position=10),  # a la misma altura que el bot
        role(33, position=11),
        role(34, managed=True),
    ]
    assert await assignable(settings, *roles) == [31, 30]


async def test_roles_with_another_use_are_not_offered(settings):
    special = [2, 3, 4, 5, 6]  # servidor, admin, moderación, subs y avisos en conftest.py
    assert await assignable(settings, *(role(id_) for id_ in special)) == []


@pytest.mark.parametrize("bit", DANGEROUS_BITS, ids=DANGEROUS_BITS.values())
async def test_roles_with_power_are_not_offered(settings, bit):
    assert await assignable(settings, role(30, permissions=1 << bit)) == []


async def test_text_channels_in_order(settings):
    channels = [
        {"id": "1", "name": "voz", "type": 2, "position": 0},
        {"id": "2", "name": "charla", "type": 0, "position": 2},
        {"id": "3", "name": "noticias", "type": 5, "position": 1},
    ]
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=channels))
    async with httpx.AsyncClient(transport=transport) as http:
        found = await DiscordClient(settings, http).get_channels()
    assert [channel.name for channel in found] == ["noticias", "charla"]
