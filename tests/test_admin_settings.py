"""Ajustes del servidor desde el panel, con Discord simulado y SQLite."""

# Los fixtures importados de test_login se reciben como parámetros: no es una redefinición.
# ruff: noqa: F811

import html
import re

import httpx
import pytest
from sqlalchemy import select
from test_login import ADMIN_ROLE, MOD_ROLE, ORIGIN, FakeDiscord, log_in

from tribbo.api.app import create_app
from tribbo.api.discord import DiscordClient
from tribbo.core import server_settings
from tribbo.core.models import DEFAULT_WELCOME, AuditEntry
from tribbo.core.server_settings import Changes

PATH = "/admin/ajustes"


class FakeGuild(FakeDiscord):
    """Además de las personas, responde con los canales y los roles del servidor."""

    def __init__(self):
        super().__init__()
        self.roles = [ADMIN_ROLE]
        self.channels = [
            {"id": "100", "name": "general", "type": 0, "position": 1},
            {"id": "101", "name": "anuncios", "type": 5, "position": 2},
            {"id": "102", "name": "voz", "type": 2, "position": 3},
        ]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v10")
        if self.is_down:
            return super().__call__(request)
        if path == "/guilds/2/channels":
            return httpx.Response(200, json=self.channels)
        if path == "/guilds/2/roles":
            roles = [("2", "@everyone", 0), ("200", "Tribu", 1), ("201", "Bot", 5)]
            roles += [("3", "Admin", 3)]
            return httpx.Response(
                200,
                json=[
                    {"id": i, "name": n, "position": p, "managed": False, "permissions": "0"}
                    for i, n, p in roles
                ],
            )
        if path == "/guilds/2/members/1":  # el propio bot
            return httpx.Response(200, json={"roles": ["201"]})
        return super().__call__(request)


@pytest.fixture
def fake():
    return FakeGuild()


@pytest.fixture
async def web(settings, fake, sessions):
    app = create_app(settings)
    app.state.sessions = sessions
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(fake)) as to_discord,
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=ORIGIN) as browser,
    ):
        app.state.discord = DiscordClient(settings, to_discord)
        yield browser


async def csrf_of(web) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', (await web.get("/")).text)[1]


async def save(web, **values) -> httpx.Response:
    data = {
        "csrf": await csrf_of(web),
        "welcome_channel_id": "100",
        "welcome_role_id": "200",
        "welcome_message": "Hola, {nombre}",
        "raffles_channel_id": "101",
        "streams_channel_id": "",
    }
    return await web.post(PATH, data=data | values)


async def stored(sessions):
    async with sessions.begin() as session:
        settings = await server_settings.get(session)
        entries = (await session.scalars(select(AuditEntry))).all()
    return settings, entries


def selected(page: str, name: str) -> str:
    """Valor elegido en una lista; vacío si es la primera opción."""
    options = re.search(rf'<select id="{name}".*?</select>', page, re.S)[0]
    found = re.search(r'<option value="(\d+)" selected>', options)
    return found[1] if found else ""


def textarea(page: str) -> str:
    content = re.search(r"<textarea[^>]*>\n(.*?)</textarea>", page, re.S)[1]
    return html.unescape(content)


async def assert_untouched(sessions):
    settings, entries = await stored(sessions)
    assert settings.welcome_channel_id is None
    assert settings.welcome_message == DEFAULT_WELCOME
    assert entries == []


@pytest.mark.parametrize(("roles", "status"), [([MOD_ROLE], 403), ([], 403)])
async def test_only_admins_read_and_save(web, fake, sessions, roles, status):
    fake.roles = roles
    await log_in(web)
    assert (await web.get(PATH)).status_code == status
    assert (await save(web)).status_code == status
    await assert_untouched(sessions)


async def test_without_login(web, sessions):
    assert (await web.get(PATH)).status_code == 401
    assert (await web.post(PATH, data={"welcome_message": "x"})).status_code == 403
    await assert_untouched(sessions)


@pytest.mark.parametrize("csrf", ["", "inventado"])
async def test_saving_needs_the_csrf_token(web, sessions, csrf):
    await log_in(web)
    assert (await save(web, csrf=csrf)).status_code == 403
    await assert_untouched(sessions)


async def test_the_form_offers_what_discord_has(web):
    await log_in(web)
    page = (await web.get(PATH)).text
    for text in ("#general", "#anuncios", "Tribu", "No saludar", "Sin rol", "Sin canal todavía"):
        assert text in page
    assert "#voz" not in page
    assert ">Admin<" not in page
    assert 'role="status"' not in page
    assert textarea(page) == DEFAULT_WELCOME


async def test_saves_audits_and_confirms(web, sessions):
    await log_in(web)
    response = await save(web)
    assert (response.status_code, response.headers["location"]) == (303, f"{PATH}?guardado=1")

    settings, entries = await stored(sessions)
    assert (settings.welcome_channel_id, settings.welcome_role_id) == (100, 200)
    assert (settings.raffles_channel_id, settings.streams_channel_id) == (101, None)
    assert settings.welcome_message == "Hola, {nombre}"
    assert [(e.action, e.actor_id, e.source) for e in entries] == [("settings.update", 77, "web")]

    page = (await web.get(response.headers["location"])).text
    assert re.search(r'role="status"[^>]*>Ajustes guardados<', page)
    assert selected(page, "welcome_channel_id") == "100"
    assert selected(page, "welcome_role_id") == "200"
    assert selected(page, "streams_channel_id") == ""


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("welcome_channel_id", "999"),
        ("welcome_channel_id", "102"),  # de voz
        ("raffles_channel_id", "no-es-un-numero"),
        ("streams_channel_id", "0100"),
        ("welcome_role_id", "3"),  # el de admin
        ("welcome_role_id", "201"),  # el del bot
        ("welcome_role_id", "100"),  # un canal
    ],
)
async def test_rejects_ids_that_are_not_in_the_lists(web, sessions, field, value):
    await log_in(web)
    response = await save(web, **{field: value})
    assert response.status_code == 422
    page = response.text
    assert 'role="alert"' in page
    assert f'href="#{field}"' in page
    assert f'id="{field}-error"' in page
    assert re.search(rf'<select id="{field}"[^>]*{field}-error" aria-invalid="true"', page)
    assert page.count('aria-invalid="true"') == 1
    await assert_untouched(sessions)


@pytest.mark.parametrize("message", ["", "   \r\n ", "a" * 1001])
async def test_rejects_an_empty_or_long_message_and_keeps_what_was_typed(web, sessions, message):
    await log_in(web)
    response = await save(web, welcome_message=message)
    assert response.status_code == 422
    page = response.text
    assert 'href="#welcome_message"' in page
    assert re.search(r'<textarea[^>]*welcome_message-error" aria-invalid="true"', page)
    assert textarea(page) == message.replace("\r\n", "\n")
    assert selected(page, "welcome_channel_id") == "100"
    assert selected(page, "raffles_channel_id") == "101"
    await assert_untouched(sessions)


async def test_line_breaks_count_as_one_character(web, sessions):
    await log_in(web)
    message = "a\r\n" * 499 + "bb"  # 1000 para quien escribe, 1499 al llegar
    assert (await save(web, welcome_message=message)).status_code == 303
    settings, _ = await stored(sessions)
    assert settings.welcome_message == message.replace("\r\n", "\n")


async def test_says_when_a_saved_value_is_gone(web, sessions):
    async with sessions.begin() as session:
        changes = Changes(900, 901, "Hola", 100, None)
        await server_settings.update(session, changes, actor_id=1)
    await log_in(web)
    page = (await web.get(PATH)).text
    assert "El canal que había elegido ya no existe" in page
    assert "El rol que había elegido ya no existe" in page
    assert 'id="welcome_channel_id-warning"' in page
    assert 'id="welcome_role_id-warning"' in page
    assert 'id="raffles_channel_id-warning"' not in page
    assert selected(page, "welcome_channel_id") == ""


async def test_names_from_discord_and_typed_text_are_escaped(web, fake):
    fake.channels[0]["name"] = '"><script>alert(1)</script>'
    await log_in(web)
    typed = "</textarea><script>alert(2)</script>"
    response = await save(web, welcome_channel_id="999", welcome_message=typed)
    assert "<script>" not in response.text
    assert "&lt;script&gt;alert(1)" in response.text
    assert textarea(response.text) == typed


async def test_discord_down_saves_nothing(web, fake, sessions):
    await log_in(web)
    csrf = await csrf_of(web)
    fake.is_down = True
    response = await web.post(PATH, data={"csrf": csrf, "welcome_message": "Hola"})
    assert response.status_code == 503
    await assert_untouched(sessions)


async def test_the_panel_links_to_the_settings(web):
    await log_in(web)
    panel = (await web.get("/admin")).text
    assert f'href="{PATH}"' in panel
    for link in set(re.findall(r'<a[^>]+href="(/[^"]*)"', panel)):
        assert (await web.get(link)).status_code in {200, 303}, link
    page = (await web.get(PATH)).text
    assert 'href="/admin" aria-current="true"' in page
    assert f'href="{PATH}" aria-current="page"' in page
