"""Casos límite del login: caché de roles, fallos de Discord, caducidad y arranque."""

# Los fixtures importados de test_login se reciben como parámetros: no es una redefinición.
# ruff: noqa: F811

import re
import time
from types import SimpleNamespace

import httpx
import pytest
from itsdangerous import TimestampSigner
from test_login import ADMIN_ROLE, ORIGIN, FakeDiscord, log_in, start_login, web  # noqa: F401

from tribbo.api import auth, discord
from tribbo.api.app import create_app
from tribbo.api.discord import DiscordClient


class FailingDiscord(FakeDiscord):
    """El mismo Discord simulado, con rutas que se pueden romper."""

    def __init__(self):
        super().__init__()
        self.failures: dict[str, tuple[int, dict]] = {}  # trozo de ruta -> respuesta

    def __call__(self, request: httpx.Request) -> httpx.Response:
        for path, (status, body) in self.failures.items():
            if path in request.url.path:
                return httpx.Response(status, json=body)
        return super().__call__(request)


@pytest.fixture
def fake():
    return FailingDiscord()


@pytest.fixture
def clock(monkeypatch):
    """Reloj de la caché, parado hasta que el test lo mueva."""
    now = [1000.0]
    monkeypatch.setattr(discord, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


async def test_a_removed_admin_role_is_noticed_after_30_seconds(web, fake, clock):
    fake.roles = [ADMIN_ROLE]
    await log_in(web)
    fake.roles = []
    clock[0] += 29
    assert (await web.get("/admin")).status_code == 200
    clock[0] += 2
    assert (await web.get("/admin")).status_code == 403


async def test_using_the_panel_does_not_extend_the_cache(web, fake, clock):
    fake.roles = [ADMIN_ROLE]
    await log_in(web)
    fake.roles = []
    for _ in range(3):
        clock[0] += 11
        response = await web.get("/admin")
    assert response.status_code == 403


async def test_logging_in_again_does_not_use_the_cache(web, fake, clock):
    await log_in(web)
    fake.roles = None  # sale del servidor mientras la caché sigue viva
    assert (await log_in(web)).status_code == 403


async def test_each_person_keeps_their_own_roles(settings):
    def handler(request):
        user_id = request.url.path.rsplit("/", 1)[1]
        roles = [ADMIN_ROLE] if user_id == "1" else []
        user = {"id": user_id, "username": f"u{user_id}"}
        return httpx.Response(200, json={"user": user, "roles": roles})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = DiscordClient(settings, http)
        for user_id in (1, 2, 1, 2):
            member = await client.get_member(user_id)
            assert member.id == user_id
            assert member.role_ids == ({3} if user_id == 1 else set())


@pytest.mark.parametrize(
    ("nick", "global_name", "shown"),
    [("Apodo", "Global", "Apodo"), (None, "Global", "Global"), (None, None, "usuario")],
)
async def test_name_shown(settings, nick, global_name, shown):
    user = {"id": "1", "username": "usuario", "global_name": global_name}
    body = {"user": user, "nick": nick, "roles": []}
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=body))
    async with httpx.AsyncClient(transport=transport) as http:
        assert (await DiscordClient(settings, http).get_member(1)).name == shown


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (401, {"code": 0}),  # token del bot mal puesto
        (403, {"code": 50001}),  # el bot no tiene acceso
        (404, {"code": 10004}),  # servidor mal configurado, no que la persona haya salido
        (429, {"retry_after": 1}),
        (500, {}),
    ],
)
async def test_discord_errors_deny_access_but_keep_the_session(web, fake, clock, status, body):
    fake.roles = [ADMIN_ROLE]
    await log_in(web)
    clock[0] += 60
    fake.failures["/members/"] = (status, body)
    assert (await web.get("/admin")).status_code == 503
    fake.failures.clear()
    clock[0] += 60
    assert (await web.get("/admin")).status_code == 200


@pytest.mark.parametrize(
    ("path", "status"),
    [("/oauth2/token", 401), ("/oauth2/token", 500), ("/users/@me", 500)],
)
async def test_discord_failing_during_login(web, fake, path, status):
    fake.failures[path] = (status, {})
    assert (await log_in(web)).status_code == 503
    assert (await web.get("/admin")).status_code == 401


@pytest.mark.parametrize("extra", [{}, {"error": "server_error"}])
async def test_callback_without_a_code_is_rejected(web, extra):
    params = {"state": await start_login(web), **extra}
    assert (await web.get("/auth/discord/callback", params=params)).status_code == 400


async def test_the_csrf_token_of_an_old_session_stops_working(web):
    async def csrf():
        return re.search(r'name="csrf" value="([^"]+)"', (await web.get("/")).text)[1]

    await log_in(web)
    old = await csrf()
    await log_in(web)
    assert await csrf() != old
    assert (await web.post("/auth/logout", data={"csrf": old})).status_code == 403


async def test_the_session_expires_after_a_week(web, fake, monkeypatch):
    now = [1_800_000_000]
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda _: now[0])
    fake.roles = [ADMIN_ROLE]
    await log_in(web)
    cookie = web.cookies["tribbo_session"]
    for age, status in ((7 * 24 * 60 * 60 - 1, 200), (7 * 24 * 60 * 60 + 1, 401)):
        now[0] = 1_800_000_000 + age
        web.cookies.clear()
        web.cookies.set("tribbo_session", cookie)
        assert (await web.get("/admin")).status_code == status


async def test_a_copied_cookie_cannot_be_renewed(web, fake, monkeypatch):
    """Empezar otro login vuelve a firmar la cookie, pero no alarga la sesión."""
    now = [time.time()]
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda _: int(now[0]))
    monkeypatch.setattr(auth.time, "time", lambda: now[0])
    fake.roles = [ADMIN_ROLE]
    await log_in(web)
    now[0] += 6 * 24 * 60 * 60
    await start_login(web)
    assert (await web.get("/admin")).status_code == 200
    now[0] += 2 * 24 * 60 * 60
    assert (await web.get("/admin")).status_code == 401


async def test_expelled_people_do_not_cause_a_request_per_visit(settings):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(404, json={"code": 10007})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = DiscordClient(settings, http)
        assert [await client.get_member(1) for _ in range(5)] == [None] * 5
    assert len(requests) == 1


async def test_rate_limits_are_respected(settings, clock):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(429, headers={"Retry-After": "20"}, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = DiscordClient(settings, http)
        for seconds, expected in ((0, 1), (19, 1), (2, 2)):
            clock[0] += seconds
            with pytest.raises(discord.DiscordError):
                await client.get_member(1)
            assert len(requests) == expected


async def test_unexpected_errors_show_our_page_without_details(settings):
    app = create_app(settings)

    async def fail():
        raise RuntimeError("dato-privado")

    app.get("/roto")(fail)
    transport = httpx.ASGITransport(app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url=ORIGIN) as browser:
        response = await browser.get("/roto")
    assert response.status_code == 500
    assert "Algo se ha roto" in response.text
    assert "dato-privado" not in response.text
    assert "default-src 'self'" in response.headers["content-security-policy"]


async def test_wrong_method_shows_our_page(web):
    response = await web.get("/auth/logout")
    assert response.status_code == 405
    assert "Esta página no existe" in response.text


async def test_warnings_keep_the_logout_button(web):
    await log_in(web)
    assert "Salir" in (await web.get("/admin")).text


async def test_the_files_the_page_asks_for_are_served(web):
    paths = re.findall(r'href="(/static/[^"]+)"', (await web.get("/")).text)
    assert len(paths) == 3
    for path in paths:
        response = await web.get(path)
        assert response.status_code == 200, path
        assert response.headers["x-content-type-options"] == "nosniff"


async def test_the_real_startup_leaves_login_ready(settings, monkeypatch):
    async def no_twitch(*_):
        """Los tests no salen a la red."""

    monkeypatch.setattr("tribbo.api.app.watch", no_twitch)
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=ORIGIN) as browser,
    ):
        response = await browser.get("/auth/discord/login")
    assert response.headers["location"].startswith("https://discord.com/oauth2/authorize?")
