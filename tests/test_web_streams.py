"""Directos en la web: la página, la franja de la portada y cuándo se carga el reproductor."""

# Los fixtures importados de test_login se reciben como parámetros: no es una redefinición.
# ruff: noqa: F811

import asyncio
import html
import re
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy.exc import OperationalError
from test_login import fake, web  # noqa: F401

from tribbo.core.models import Stream
from tribbo.web import pages

PATHS = ["/", "/directos"]
TWITCH = "https://www.twitch.tv/canal"
ASK = "Ver el directo aquí</a>"


@pytest.fixture(autouse=True)
def database(web, sessions):
    web._transport.app.state.sessions = sessions


@pytest.fixture
def start(sessions):
    async def add(title="Jugando un rato", game="Tetris", ended=False):
        moment = datetime(2027, 1, 1, 19, tzinfo=UTC)
        async with sessions.begin() as session:
            session.add(
                Stream(
                    twitch_id="1",
                    title=title,
                    game=game,
                    started_at=moment,
                    last_seen_at=datetime.now(UTC),
                    ended_at=moment if ended else None,
                )
            )

    return add


def iframes(page):
    return [html.unescape(src) for src in re.findall(r'<iframe src="([^"]+)"', page)]


@pytest.mark.parametrize("path", PATHS)
async def test_the_live_stream_is_shown(web, start, path):
    await start()
    page = (await web.get(path)).text
    assert "Jugando un rato" in page
    assert "Tetris" in page
    assert f'href="{path}?ver=1#reproductor">{ASK}' in page
    assert "propias cookies" in page
    assert f'href="{TWITCH}"' in page
    assert iframes(page) == []
    assert page.count("<h1>") == 1


async def test_the_page_says_since_when_in_madrid_time(web, start):
    await start()
    page = (await web.get("/directos")).text
    assert "viernes 1 de enero de 2027 a las 20:00" in page


async def test_the_home_banner_goes_before_the_hero(web, start):
    await start()
    page = (await web.get("/")).text
    assert page.index("En directo ahora") < page.index('class="hero"')


@pytest.mark.parametrize("path", PATHS)
async def test_without_stream(web, start, path):
    await start(ended=True)
    page = (await web.get(path + "?ver=1")).text
    assert "En directo ahora" not in page
    assert "Jugando un rato" not in page
    assert iframes(page) == []
    if path == "/directos":
        assert "no está en directo" in page
        assert f'href="{TWITCH}"' in page


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize(
    ("origin", "parent"),
    [
        ("http://localhost:8000", "localhost"),
        ("https://tribbo.lan", "tribbo.lan"),
        ("https://192.0.2.7:8443", "192.0.2.7"),
    ],
)
async def test_the_player_loads_only_when_asked(web, start, path, origin, parent):
    await start()
    [src] = iframes((await web.get(f"{origin}{path}?ver=1")).text)
    url = urlsplit(src)
    assert (url.scheme, url.netloc) == ("https", "player.twitch.tv")
    query = parse_qs(url.query)
    assert query == {"channel": ["canal"], "parent": [parent], "autoplay": ["false"]}
    page = (await web.get(f"{origin}{path}?ver=1")).text
    assert 'title="Directo de canal en Twitch" allowfullscreen' in page
    # En pantallas estrechas el CSS cambia el reproductor por este botón.
    assert f'class="button narrow-only" href="{TWITCH}"' in page


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("origin", ["http://tribbo.lan", "http://127.0.0.1:8000"])
async def test_without_https_there_is_a_button_to_twitch(web, start, path, origin):
    await start()
    page = (await web.get(f"{origin}{path}?ver=1")).text
    assert iframes(page) == []
    assert ASK not in page
    assert f'class="button" href="{TWITCH}">Ver el directo en Twitch' in page


@pytest.mark.parametrize("path", PATHS)
async def test_title_and_game_are_escaped(web, start, path):
    await start(title="<script>alert(1)</script>", game='"><img src=x>')
    page = (await web.get(path)).text
    assert "<script" not in page
    assert "<img" not in page
    assert "&lt;script&gt;" in page


class Broken:
    """Una base de datos que no responde."""

    def __init__(self, error):
        self.error = error

    def __call__(self):
        raise self.error


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize(
    "error",
    [OSError("dato privado"), OperationalError("select", {}, Exception("dato privado"))],
)
async def test_with_the_database_down_the_page_still_works(web, caplog, path, error):
    web._transport.app.state.sessions = Broken(error)
    response = await web.get(path)
    assert response.status_code == 200
    assert "En directo ahora" not in response.text
    assert "No se sabe si hay directo" in caplog.text
    assert "privado" not in caplog.text


async def test_a_database_that_hangs_does_not_hang_the_page(web, monkeypatch, caplog):
    class Hanging:
        async def __aenter__(self):
            await asyncio.Event().wait()

        async def __aexit__(self, *_):
            return None

    monkeypatch.setattr(pages, "LIVE_SECONDS", 0)
    web._transport.app.state.sessions = Hanging
    assert (await web.get("/directos")).status_code == 200
    assert "TimeoutError" in caplog.text


async def test_privacy_explains_the_player_cookies(web):
    page = (await web.get("/privacidad")).text
    assert "Twitch pone sus propias cookies" in page


async def test_home_no_longer_talks_about_the_future(web):
    page = (await web.get("/")).text
    for old in ("preparando", "podrás", "Podrás", "muy pronto"):
        assert old not in page


@pytest.mark.parametrize(
    ("site", "loaded"), [("same-origin", 1), ("cross-site", 0), ("none", 0), ("same-site", 0)]
)
async def test_links_from_outside_do_not_load_twitch(web, start, site, loaded):
    await start()
    page = (await web.get("/directos?ver=1", headers={"Sec-Fetch-Site": site})).text
    assert len(iframes(page)) == loaded
    assert (ASK in page) == (not loaded)
