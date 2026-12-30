"""API interna que usa el bot."""

from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import func, select

from tribbo.api import internal
from tribbo.api.app import create_app
from tribbo.core import server_settings
from tribbo.core.models import AuditEntry, MemberEvent

NOW = datetime(2027, 1, 1, tzinfo=UTC).isoformat()
ENTRY = {
    "discord_entry_id": str(2**62),
    "action": "ban",
    "actor_id": "5",
    "target_id": "6",
    "created_at": NOW,
    "details": {"reason": "spam"},
}


@pytest.fixture
async def bot(settings, sessions):
    app = create_app(settings)
    app.state.sessions = sessions
    token = settings.internal_api_token.get_secret_value()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        yield client


@pytest.mark.parametrize("header", ["", "Bearer ", "Bearer otro", "i" * 48, "Bearer ñ"])
async def test_every_route_needs_the_token(bot, header):
    headers = {"Authorization": header.encode()}
    paths = {route.path for route in internal.router.routes}
    assert len(paths) >= 4
    for path in paths:
        for method in ("GET", "POST"):
            response = await bot.request(method, path, headers=headers, json={})
            assert response.status_code in {401, 405}, path


async def test_default_settings(bot):
    data = (await bot.get("/internal/settings")).json()
    assert data["welcome_channel_id"] is None
    assert "{nombre}" in data["welcome_message"]


async def test_ids_travel_as_text(bot, sessions):
    async with sessions.begin() as session:
        (await server_settings.get(session)).welcome_channel_id = 2**62
    data = (await bot.get("/internal/settings")).json()
    assert data["welcome_channel_id"] == str(2**62)


async def test_member_events_are_saved(bot, sessions):
    event = {"member_id": "7", "kind": "join", "occurred_at": NOW}
    for _ in range(2):  # un reintento del bot no cuenta dos veces
        assert (await bot.post("/internal/members/events", json=event)).status_code == 204
    bad = event | {"kind": "otra"}
    assert (await bot.post("/internal/members/events", json=bad)).status_code == 422
    async with sessions() as session:
        assert (await session.scalars(select(MemberEvent.member_id))).all() == [7]


async def test_audit_entries_are_not_duplicated(bot, sessions):
    assert (await bot.get("/internal/audit/last")).json() == {"discord_entry_id": None}
    for _ in range(2):
        assert (await bot.post("/internal/audit", json=ENTRY)).status_code == 204
    async with sessions() as session:
        assert await session.scalar(select(func.count(AuditEntry.id))) == 1
    last = (await bot.get("/internal/audit/last")).json()
    assert last == {"discord_entry_id": ENTRY["discord_entry_id"]}


async def test_unknown_internal_paths_answer_json(bot):
    response = await bot.get("/internal/no-existe")
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


@pytest.mark.parametrize(
    "headers",
    [{"Content-Length": "200000"}, {"Transfer-Encoding": "chunked"}, {"Content-Length": "x"}],
)
async def test_huge_bodies_are_rejected_before_reading_them(bot, headers):
    response = await bot.post("/internal/audit", content=b"{}", headers=headers)
    assert response.status_code == 413
