"""Directos: qué se guarda, cuándo se avisa y cómo se habla con Twitch."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from tribbo.api.twitch import TwitchClient, TwitchError
from tribbo.core import streams
from tribbo.core.models import BotTask, Stream
from tribbo.core.streams import LiveStream

START = datetime(2027, 1, 1, 20, tzinfo=UTC)


def live(id_: str = "a", start: datetime = START, title: str = "Jugando") -> LiveStream:
    return LiveStream(twitch_id=id_, title=title, game="Tetris", started_at=start)


@pytest.fixture
def at(sessions):
    """Lo que dice Twitch a cada minuto desde el inicio."""

    async def update(minute: float, stream: LiveStream | None) -> None:
        async with sessions.begin() as session:
            await streams.update(session, stream, START + timedelta(minutes=minute))

    return update


@pytest.fixture
def saved(sessions):
    async def read() -> tuple[list[Stream], int]:
        async with sessions() as session:
            found = (await session.scalars(select(Stream).order_by(Stream.id))).all()
            return list(found), len((await session.scalars(select(BotTask))).all())

    return read


async def test_one_announcement_per_stream(at, saved):
    for minute in range(1, 4):
        await at(minute, live(title=f"Título {minute}"))
    await at(4, None)
    found, announcements = await saved()
    assert announcements == 1
    assert found[0].title == "Título 3"
    assert found[0].ended_at == START + timedelta(minutes=3)


@pytest.mark.parametrize(("gap", "announcements"), [(29, 1), (31, 2)])
async def test_a_cut_shorter_than_30_minutes_is_not_announced_again(at, saved, gap, announcements):
    await at(1, live())
    await at(10, live())
    await at(11, None)
    back = 10 + gap
    await at(back, live("b", START + timedelta(minutes=back)))
    found, count = await saved()
    assert (count, found[1].is_resumed) == (announcements, announcements == 1)


async def test_change_of_stream_between_two_checks(at, saved):
    await at(1, live())
    await at(5, live("b", START + timedelta(minutes=4)))
    found, announcements = await saved()
    assert [stream.ended_at is None for stream in found] == [False, True]
    assert announcements == 1


async def test_twitch_forgetting_the_stream_for_a_moment(at, saved):
    await at(1, live())
    await at(2, None)
    await at(60, live())
    found, announcements = await saved()
    assert (len(found), found[0].ended_at, announcements) == (1, None, 1)


async def test_no_late_announcements(at, saved):
    await at(61, live())
    found, announcements = await saved()
    assert (len(found), found[0].announced_at, announcements) == (1, None, 0)
    assert found[0].is_resumed is False


def twitch(settings, streams_response, token_status=200):
    """Cliente con un Twitch simulado, y la lista de rutas pedidas."""
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path == "/oauth2/token":
            return httpx.Response(token_status, json={"access_token": "t", "expires_in": 5000})
        assert request.headers["Authorization"] == "Bearer t"
        return streams_response(paths)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return TwitchClient(settings, http), paths


async def test_reading_the_stream(settings):
    data = {"id": "9", "title": "T", "game_name": "G", "started_at": "2027-01-01T20:00:00Z"}
    client, paths = twitch(settings, lambda _: httpx.Response(200, json={"data": [data]}))
    for _ in range(2):
        assert await client.get_stream() == LiveStream("9", "T", "G", START)
    assert paths.count("/oauth2/token") == 1


async def test_offline(settings):
    client, _ = twitch(settings, lambda _: httpx.Response(200, json={"data": []}))
    assert await client.get_stream() is None


async def test_expired_token_is_renewed(settings):
    def answer(paths):
        first = paths.count("/helix/streams") == 1
        return httpx.Response(401 if first else 200, json={"data": []})

    client, paths = twitch(settings, answer)
    assert await client.get_stream() is None
    assert paths.count("/oauth2/token") == 2


@pytest.mark.parametrize(("status", "token_status"), [(500, 200), (401, 200), (200, 403)])
async def test_failures_are_not_taken_as_offline(settings, status, token_status):
    client, _ = twitch(settings, lambda _: httpx.Response(status, json={"data": []}), token_status)
    with pytest.raises(TwitchError) as error:
        await client.get_stream()
    assert "secret" not in str(error.value)


async def test_the_web_stops_showing_a_stream_without_news(at, sessions):
    await at(1, live())
    async with sessions() as session:
        for minute, is_live in ((5, True), (12, False)):
            found = await streams.live_now(session, START + timedelta(minutes=minute))
            assert (found is not None) == is_live
