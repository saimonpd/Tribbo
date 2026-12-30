"""Login, sesión y permisos, con un Discord simulado."""

import re
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from tribbo.api import discord
from tribbo.api.app import create_app
from tribbo.api.discord import DiscordClient

ORIGIN = "http://localhost:8000"
ADMIN_ROLE, MOD_ROLE = "3", "4"  # los de la configuración de conftest.py


class FakeDiscord:
    """Responde como la API de Discord. `roles` es None si la persona no está en el servidor."""

    def __init__(self):
        self.roles: list[str] | None = []
        self.name = "Ana"
        self.is_down = False
        self.member_requests = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.is_down:
            raise httpx.ConnectError("clave-privada")
        path = request.url.path.removeprefix("/api/v10")
        if path == "/oauth2/token":
            code = parse_qs(request.content.decode())["code"][0]
            if code != "bueno":
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "token-de-ana"})
        if path == "/users/@me":
            assert request.headers["Authorization"] == "Bearer token-de-ana"
            return httpx.Response(200, json={"id": "77"})
        assert path == "/guilds/2/members/77"
        assert request.headers["Authorization"] == "Bot token"
        self.member_requests += 1
        if self.roles is None:
            return httpx.Response(404, json={"code": 10007})
        user = {"id": "77", "username": "ana77", "global_name": self.name}
        return httpx.Response(200, json={"user": user, "nick": None, "roles": self.roles})


@pytest.fixture
def fake():
    return FakeDiscord()


@pytest.fixture
async def web(settings, fake):
    app = create_app(settings)
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(fake)) as to_discord,
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=ORIGIN) as browser,
    ):
        app.state.discord = DiscordClient(settings, to_discord)
        yield browser


@pytest.fixture
def no_cache(monkeypatch):
    monkeypatch.setattr(discord, "CACHE_SECONDS", 0)


async def start_login(web) -> str:
    response = await web.get("/auth/discord/login")
    query = parse_qs(urlsplit(response.headers["location"]).query)
    assert query["scope"] == ["identify"]
    return query["state"][0]


async def log_in(web) -> httpx.Response:
    state = await start_login(web)
    return await web.get("/auth/discord/callback", params={"code": "bueno", "state": state})


async def test_login_and_logout(web):
    response = await log_in(web)
    assert (response.status_code, response.headers["location"]) == (303, "/")
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie

    page = (await web.get("/")).text
    assert "Hola, Ana" in page
    csrf = re.search(r'name="csrf" value="([^"]+)"', page)[1]
    assert (await web.post("/auth/logout", data={"csrf": csrf})).status_code == 303
    assert "Entrar con Discord" in (await web.get("/")).text


@pytest.mark.parametrize("state", ["", "otro"])
async def test_callback_with_a_wrong_state_is_rejected(web, state):
    await start_login(web)
    response = await web.get("/auth/discord/callback", params={"code": "bueno", "state": state})
    assert response.status_code == 400
    assert "Entrar con Discord" in (await web.get("/")).text


async def test_state_works_only_once(web):
    state = await start_login(web)
    params = {"code": "bueno", "state": state}
    assert (await web.get("/auth/discord/callback", params=params)).status_code == 303
    assert (await web.get("/auth/discord/callback", params=params)).status_code == 400


async def test_invalid_code_is_rejected(web):
    params = {"code": "malo", "state": await start_login(web)}
    assert (await web.get("/auth/discord/callback", params=params)).status_code == 400


async def test_cancelling_in_discord_goes_back_home(web):
    params = {"error": "access_denied", "state": await start_login(web)}
    response = await web.get("/auth/discord/callback", params=params)
    assert (response.status_code, response.headers["location"]) == (303, "/")


async def test_people_outside_the_server_cannot_log_in(web, fake):
    fake.roles = None
    response = await log_in(web)
    assert response.status_code == 403
    assert "Todavía no estás en el servidor" in response.text
    assert "Entrar con Discord" in (await web.get("/")).text


async def test_login_starts_on_the_host_discord_returns_to(web):
    """uvicorn anuncia 127.0.0.1, que no comparte cookies con localhost."""
    response = await web.get("http://127.0.0.1:8000/auth/discord/login")
    assert response.headers["location"] == f"{ORIGIN}/auth/discord/login"


@pytest.mark.parametrize(("roles", "status"), [([ADMIN_ROLE], 200), ([MOD_ROLE], 403), ([], 403)])
async def test_only_admins_enter_the_panel(web, fake, roles, status):
    fake.roles = roles
    await log_in(web)
    assert (await web.get("/admin")).status_code == status
    assert ("/admin" in (await web.get("/")).text) == (status == 200)


async def test_panel_without_login(web):
    assert (await web.get("/admin")).status_code == 401


async def test_losing_the_role_closes_the_panel(web, fake, no_cache):
    fake.roles = [ADMIN_ROLE]
    await log_in(web)
    assert (await web.get("/admin")).status_code == 200
    fake.roles = []
    assert (await web.get("/admin")).status_code == 403


async def test_leaving_the_server_ends_the_session(web, fake, no_cache):
    await log_in(web)
    fake.roles = None
    assert "Entrar con Discord" in (await web.get("/")).text
    fake.roles = [ADMIN_ROLE]
    assert (await web.get("/admin")).status_code == 401


async def test_member_is_cached_for_a_while(web, fake):
    await log_in(web)
    for _ in range(5):
        await web.get("/")
    assert fake.member_requests == 1


@pytest.mark.parametrize("csrf", ["", "inventado", "ñ"])
async def test_logout_needs_the_csrf_token(web, csrf):
    await log_in(web)
    assert (await web.post("/auth/logout", data={"csrf": csrf})).status_code == 403
    assert "Hola, Ana" in (await web.get("/")).text


async def test_a_tampered_cookie_is_ignored(web):
    await log_in(web)
    cookie = web.cookies["tribbo_session"]
    web.cookies.clear()
    web.cookies.set("tribbo_session", "x" + cookie[1:])
    assert (await web.get("/admin")).status_code == 401


async def test_names_are_escaped(web, fake):
    fake.name = "<script>alert(1)</script>"
    await log_in(web)
    page = (await web.get("/")).text
    assert "<script>" not in page
    assert "&lt;script&gt;" in page


async def test_discord_down_shows_a_page_and_logs_nothing_private(web, fake, caplog, no_cache):
    await log_in(web)
    fake.is_down = True
    response = await web.get("/")
    assert response.status_code == 503
    assert "Discord no nos responde" in response.text
    assert "clave-privada" not in response.text + caplog.text


async def test_pages_have_security_headers(web):
    for path in ("/", "/no-existe"):
        headers = (await web.get(path)).headers
        assert "default-src 'self'" in headers["content-security-policy"]
        assert "frame-ancestors 'none'" in headers["content-security-policy"]
        assert headers["cache-control"] == "no-store"


async def test_unknown_page(web):
    response = await web.get("/no-existe")
    assert response.status_code == 404
    assert "Esta página no existe" in response.text


async def test_cookie_is_secure_with_https(settings):
    settings = settings.model_copy(
        update={"discord_redirect_uri": "https://tribbo.example/auth/discord/callback"}
    )
    app = create_app(settings)
    async with (
        httpx.AsyncClient() as to_discord,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="https://tribbo.example"
        ) as browser,
    ):
        app.state.discord = DiscordClient(settings, to_discord)
        response = await browser.get("/auth/discord/login")
    assert "secure" in response.headers["set-cookie"].lower()
