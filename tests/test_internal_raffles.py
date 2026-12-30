"""Sorteos y tareas a través de la API interna."""

import httpx
import pytest
from test_raffles import SUB_ROLE, FakeDiscord

from tribbo.api.app import create_app
from tribbo.api.raffles import RaffleService

MODERATOR, MEMBER = 50, 1
NEW = {"actor_id": str(MODERATOR), "prize": "Taza", "duration_minutes": 1}


@pytest.fixture
async def bot(settings, sessions):
    app = create_app(settings)
    discord = FakeDiscord()
    discord.members = {MODERATOR: {settings.discord_mod_role_id}, MEMBER: {SUB_ROLE}}
    app.state.sessions, app.state.discord = sessions, discord
    app.state.raffles = RaffleService(settings, sessions, discord)
    token = settings.internal_api_token.get_secret_value()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://test/internal",
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        yield client


async def test_whole_raffle(bot):
    raffle = (await bot.post("/raffles", json=NEW)).json()
    url = f"/raffles/{raffle['id']}"
    message = {"channel_id": "10", "message_id": str(2**62)}
    assert (await bot.put(f"{url}/message", json=message)).status_code == 204
    person = {"member_id": str(MEMBER)}
    for expected in ("joined", "already"):
        assert (await bot.post(f"{url}/entries", json=person)).json() == {"result": expected}
    actor = {"actor_id": str(MODERATOR)}
    assert (await bot.post(f"{url}/draw", json=actor)).status_code == 204
    assert (await bot.post(f"{url}/claim", json=person)).status_code == 204

    raffle = (await bot.get(url)).json()
    assert (raffle["status"], raffle["entries"], raffle["message_id"]) == ("drawn", 1, str(2**62))
    assert raffle["draws"][0]["member_id"] == str(MEMBER)
    assert raffle["draws"][0]["claimed_at"]
    assert [r["id"] for r in (await bot.get("/raffles")).json()] == [raffle["id"]]

    again = await bot.post(f"/draws/{raffle['draws'][0]['id']}/redraw", json=actor)
    assert (again.status_code, "No queda nadie" in again.json()["detail"]) == (409, True)


async def test_only_moderators_manage_raffles(bot):
    raffle = (await bot.post("/raffles", json=NEW)).json()
    for actor in (MEMBER, 999):
        body = {"actor_id": str(actor)}
        assert (await bot.post("/raffles", json=NEW | body)).status_code == 403
        for path in (f"/raffles/{raffle['id']}/draw", f"/raffles/{raffle['id']}/cancel"):
            assert (await bot.post(path, json=body)).status_code == 403
        assert (await bot.post("/draws/1/redraw", json=body)).status_code == 403
    assert (await bot.get(f"/raffles/{raffle['id']}")).json()["status"] == "open"


async def test_errors_explain_what_happens(bot):
    response = await bot.post("/raffles", json=NEW | {"prize": " "})
    assert response.status_code == 409
    assert "premio" in response.json()["detail"]
    assert (await bot.get("/raffles/999")).json() == {"detail": "Ese sorteo no existe."}


async def test_tasks_wait_until_the_bot_does_them(bot):
    await bot.post("/raffles", json=NEW)
    tasks = (await bot.get("/tasks")).json()
    assert [(t["kind"], t["payload"]) for t in tasks] == [("raffle.refresh", {"raffle_id": 1})]
    assert (await bot.post(f"/tasks/{tasks[0]['id']}/done")).status_code == 204
    assert (await bot.get("/tasks")).json() == []
