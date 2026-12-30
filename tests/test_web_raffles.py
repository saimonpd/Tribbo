"""Sorteos en la web: panel y página pública, con Discord simulado y SQLite."""

# Los fixtures importados de test_login se reciben como parámetros: no es una redefinición.
# ruff: noqa: F811

import html
import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select
from test_login import ADMIN_ROLE, MOD_ROLE, ORIGIN, FakeDiscord, log_in

from tribbo.api.app import create_app
from tribbo.api.discord import DiscordClient
from tribbo.api.raffles import RaffleService
from tribbo.core import raffles, server_settings
from tribbo.core.models import AuditEntry, Raffle, RaffleEntry
from tribbo.core.raffles import RaffleData
from tribbo.core.server_settings import Changes
from tribbo.web import dates

PATH = "/admin/sorteos"
ADMIN = 77
# IDs largos como los de Discord, para poder buscarlos en las páginas.
ANA, LEO, GONE = 111111111111111111, 222222222222222222, 333333333333333333


class FakeGuild(FakeDiscord):
    """Quien entra es el 77 (admin); el resto son participantes."""

    def __init__(self):
        super().__init__()
        self.roles = [ADMIN_ROLE]
        self.others = {ANA: "Marta", LEO: "Leo"}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v10")
        found = re.fullmatch(r"/guilds/2/members/(\d+)", path)
        if not self.is_down and found and int(found[1]) != ADMIN:
            member_id = int(found[1])
            if member_id not in self.others:
                return httpx.Response(404, json={"code": 10007})
            user = {"id": found[1], "username": self.others[member_id]}
            return httpx.Response(200, json={"user": user, "roles": []})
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
        app.state.raffles = RaffleService(settings, sessions, app.state.discord)
        yield browser


@pytest.fixture
def new_raffle(sessions):
    async def create(people: tuple[int, ...] = (), **values) -> int:
        data = RaffleData(
            **({"prize": "Taza", "ends_at": datetime.now(UTC) + timedelta(days=1)} | values)
        )
        async with sessions.begin() as session:
            raffle = await raffles.create(session, data, actor_id=1, source="web")
            session.add_all(RaffleEntry(raffle_id=raffle.id, member_id=i) for i in people)
        return raffle.id

    return create


async def state(sessions, raffle_id):
    async with sessions() as session:
        return await raffles.find(session, raffle_id), await raffles.draws(session, raffle_id)


async def csrf_of(web) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', (await web.get("/")).text)[1]


def fields(**values) -> dict[str, str]:
    end = dates.to_field(datetime.now(UTC) + timedelta(days=2))
    return {"prize": "Teclado", "ends_at": end, "winners": "1"} | values


async def post(web, path, **data) -> httpx.Response:
    return await web.post(path, data={"csrf": await csrf_of(web)} | data)


def input_value(page: str, name: str) -> str:
    return html.unescape(re.search(rf'<input id="{name}"[^>]*value="([^"]*)"', page)[1])


async def draw(web, raffle_id):
    response = await post(web, f"{PATH}/{raffle_id}/sacar")
    assert response.status_code == 303
    return response


GET_PATHS = ["", "/nuevo", "/{id}", "/{id}/editar", "/{id}/sacar", "/{id}/cancelar"]
POST_PATHS = ["/nuevo", "/{id}/editar", "/{id}/sacar", "/{id}/cancelar", "/{id}/repetir/1"]


@pytest.mark.parametrize("roles", [[MOD_ROLE], []])
async def test_only_admins(web, fake, sessions, new_raffle, roles):
    raffle_id = await new_raffle((ANA,))
    fake.roles = roles
    await log_in(web)
    for path in GET_PATHS + ["/{id}/repetir/1"]:
        assert (await web.get(PATH + path.format(id=raffle_id))).status_code == 403, path
    for path in POST_PATHS:
        response = await post(web, PATH + path.format(id=raffle_id), **fields())
        assert response.status_code == 403, path
    raffle, draws = await state(sessions, raffle_id)
    assert (raffle.status, raffle.prize, draws) == ("open", "Taza", [])


async def test_without_login(web, new_raffle):
    raffle_id = await new_raffle()
    for path in GET_PATHS:
        assert (await web.get(PATH + path.format(id=raffle_id))).status_code == 401, path
    for path in POST_PATHS:
        response = await web.post(PATH + path.format(id=raffle_id), data=fields())
        assert response.status_code == 403, path


@pytest.mark.parametrize("path", POST_PATHS)
async def test_every_action_needs_csrf(web, sessions, new_raffle, path):
    raffle_id = await new_raffle((ANA,))
    await log_in(web)
    response = await web.post(PATH + path.format(id=raffle_id), data=fields(csrf="inventado"))
    assert response.status_code == 403
    async with sessions() as session:
        assert [(r.status, r.prize) for r in await raffles.recent(session)] == [("open", "Taza")]


async def test_empty_list_invites_to_create_and_warns_about_the_channel(web, sessions):
    await log_in(web)
    page = (await web.get(PATH)).text
    assert "Crea el primero" in page
    assert f'href="{PATH}/nuevo"' in page
    assert 'href="/admin/ajustes">Elígelo' in page
    assert f'href="{PATH}" aria-current="page"' in page
    async with sessions.begin() as session:
        await server_settings.update(session, Changes(None, None, "Hola", 100, None), actor_id=1)
    assert "Elígelo" not in (await web.get(PATH)).text


async def test_creates_and_audits(web, sessions):
    await log_in(web)
    data = fields(description="una\r\ndos", subs_only="on", winners="3", claim_hours="24")
    response = await post(web, f"{PATH}/nuevo", **data)
    assert response.status_code == 303
    async with sessions() as session:
        [raffle] = await raffles.recent(session)
        [entry] = (await session.scalars(select(AuditEntry))).all()
    assert (raffle.prize, raffle.description) == ("Teclado", "una\ndos")
    assert (raffle.subs_only, raffle.winners, raffle.claim_hours) == (True, 3, 24)
    assert (entry.action, entry.actor_id, entry.source) == ("raffle.create", ADMIN, "web")
    page = (await web.get(response.headers["location"])).text
    assert re.search(r'role="status"[^>]*>Sorteo creado<', page)
    assert "Teclado" in (await web.get(PATH)).text


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("prize", "  "),
        ("prize", "a" * 201),
        ("description", "a" * 1001),
        ("ends_at", ""),
        ("ends_at", "mañana"),
        ("ends_at", "0001-01-01T00:00"),
        ("ends_at", "9999-12-31T23:59"),
        ("ends_at", "2020-01-01T10:00"),
        ("winners", "0"),
        ("winners", "11"),
        ("winners", "dos"),
        ("claim_hours", "169"),
        ("claim_hours", "1.5"),
    ],
)
async def test_errors_go_next_to_the_field_and_keep_what_was_typed(web, sessions, field, value):
    await log_in(web)
    data = fields(description="Con funda", subs_only="on") | {field: value}
    response = await post(web, f"{PATH}/nuevo", **data)
    assert response.status_code == 422
    page = response.text
    assert f'href="#{field}"' in page
    assert f'id="{field}-error"' in page
    assert page.count('aria-invalid="true"') == 1
    for name in ("prize", "ends_at", "winners"):
        assert input_value(page, name) == data[name]
    assert data["description"] in page
    assert re.search(r'name="subs_only" type="checkbox" checked', page)
    async with sessions() as session:
        assert await raffles.recent(session) == []


@pytest.mark.parametrize(
    ("written", "utc"),
    [
        ("2027-07-15T18:00", datetime(2027, 7, 15, 16, tzinfo=UTC)),
        ("2027-01-15T18:00", datetime(2027, 1, 15, 17, tzinfo=UTC)),
        ("2027-10-31T02:30", datetime(2027, 10, 31, 0, 30, tzinfo=UTC)),  # hora repetida
    ],
)
def test_dates_are_read_in_madrid(written, utc):
    assert dates.from_field(written) == utc
    assert dates.to_field(utc) == written


def test_the_skipped_hour_is_rejected():
    with pytest.raises(ValueError, match="cambio de hora"):
        dates.from_field("2027-03-28T02:30")


def test_dates_are_written_in_spanish():
    summer = datetime(2027, 7, 15, 16, tzinfo=UTC)
    assert dates.readable(summer) == "jueves 15 de julio de 2027 a las 18:00"
    assert dates.machine(summer) == "2027-07-15T18:00+02:00"


async def test_edits_and_keeps_the_exact_end_if_untouched(web, sessions, new_raffle):
    end = (datetime.now(UTC) + timedelta(days=1)).replace(second=42, microsecond=0)
    raffle_id = await new_raffle(ends_at=end)
    await log_in(web)
    page = (await web.get(f"{PATH}/{raffle_id}/editar")).text
    assert input_value(page, "prize") == "Taza"
    written = input_value(page, "ends_at")
    response = await post(web, f"{PATH}/{raffle_id}/editar", **fields(ends_at=written))
    assert response.status_code == 303
    raffle, _ = await state(sessions, raffle_id)
    assert (raffle.prize, raffle.ends_at) == ("Teclado", end)
    assert "Cambios guardados" in (await web.get(response.headers["location"])).text

    response = await post(web, f"{PATH}/{raffle_id}/editar", **fields(winners="20"))
    assert response.status_code == 422
    assert input_value(response.text, "winners") == "20"


async def test_draws_after_confirming(web, sessions, new_raffle):
    raffle_id = await new_raffle((ANA,), claim_hours=2)
    await log_in(web)
    confirm = (await web.get(f"{PATH}/{raffle_id}/sacar")).text
    assert "se cierra ahora" in confirm
    assert (await state(sessions, raffle_id))[0].status == "open"

    page = (await web.get((await draw(web, raffle_id)).headers["location"])).text
    raffle, [winner] = await state(sessions, raffle_id)
    assert (raffle.status, winner.member_id, winner.drawn_by) == ("drawn", ANA, ADMIN)
    assert "Ganador sacado" in page
    assert "Marta" in page
    assert "Su plazo empieza cuando el bot lo anuncie" in page
    assert str(ANA) not in page
    async with sessions.begin() as session:
        await raffles.announced(session, raffle_id, [winner.id])
    page = (await web.get(f"{PATH}/{raffle_id}")).text
    assert "Sin reclamar. Tiene hasta el" in page


async def test_draw_without_people_says_there_is_no_winner(web, new_raffle):
    raffle_id = await new_raffle()
    await log_in(web)
    page = (await web.get((await draw(web, raffle_id)).headers["location"])).text
    assert "Sorteo cerrado sin ganador" in page
    assert "Ganador sacado" not in page


async def test_redraws_and_shows_who_left(web, fake, sessions, new_raffle):
    raffle_id = await new_raffle((GONE,))
    fake.others[GONE] = "Iris"
    await log_in(web)
    await draw(web, raffle_id)
    _, [first] = await state(sessions, raffle_id)
    async with sessions.begin() as session:
        session.add(RaffleEntry(raffle_id=raffle_id, member_id=LEO))
    path = f"{PATH}/{raffle_id}/repetir/{first.id}"
    assert "deja de ser de Iris" in (await web.get(path)).text

    del fake.others[GONE]
    web_app = web._transport.app  # sin lo recordado, como pasados los 30 segundos
    web_app.state.discord._members.clear()
    web_app.state.discord._names.clear()
    response = await post(web, path)
    assert response.status_code == 303
    page = (await web.get(response.headers["location"])).text
    _, [old, new] = await state(sessions, raffle_id)
    assert (old.replaced_at is not None, new.member_id) == (True, LEO)
    assert "Ganador repetido" in page
    assert "Tiradas sustituidas" in page
    assert "Alguien que ya no está en el servidor" in page
    assert (await post(web, path)).status_code == 409


async def test_redraw_with_nobody_left_changes_nothing(web, fake, sessions, new_raffle):
    raffle_id = await new_raffle((ANA,))
    await log_in(web)
    await draw(web, raffle_id)
    _, [winner] = await state(sessions, raffle_id)
    response = await post(web, f"{PATH}/{raffle_id}/repetir/{winner.id}")
    assert response.status_code == 409
    assert "No queda nadie más" in response.text

    async with sessions.begin() as session:
        session.add(RaffleEntry(raffle_id=raffle_id, member_id=LEO))
    web._transport.app.state.discord._members.pop(LEO, None)
    token = await csrf_of(web)
    fake.is_down = True
    response = await web.post(f"{PATH}/{raffle_id}/repetir/{winner.id}", data={"csrf": token})
    assert response.status_code == 503
    assert "no se ha cambiado nada" in response.text
    assert len((await state(sessions, raffle_id))[1]) == 1


async def test_a_draw_from_another_raffle_is_not_found(web, sessions, new_raffle):
    first, second = await new_raffle((ANA, LEO)), await new_raffle()
    await log_in(web)
    await draw(web, first)
    _, [winner] = await state(sessions, first)
    path = f"{PATH}/{second}/repetir/{winner.id}"
    assert (await web.get(path)).status_code == 404
    assert (await post(web, path)).status_code == 404
    assert len((await state(sessions, first))[1]) == 1


async def test_cancels_after_confirming(web, sessions, new_raffle):
    raffle_id = await new_raffle()
    await log_in(web)
    assert "no se puede volver a abrir" in (await web.get(f"{PATH}/{raffle_id}/cancelar")).text
    response = await post(web, f"{PATH}/{raffle_id}/cancelar")
    assert "Sorteo cancelado" in (await web.get(response.headers["location"])).text
    assert (await state(sessions, raffle_id))[0].status == "cancelled"
    async with sessions() as session:
        entry = (await session.scalars(select(AuditEntry).order_by(AuditEntry.id.desc()))).first()
    assert (entry.action, entry.actor_id, entry.source) == ("raffle.cancel", ADMIN, "web")

    for action in ("editar", "sacar", "cancelar"):
        assert (await web.get(f"{PATH}/{raffle_id}/{action}")).status_code == 409
    assert (await post(web, f"{PATH}/{raffle_id}/editar", **fields())).status_code == 409
    for action, message in (("sacar", "ya no está abierto"), ("cancelar", "ya ha terminado")):
        response = await post(web, f"{PATH}/{raffle_id}/{action}")
        assert response.status_code == 409
        assert message in response.text


@pytest.mark.parametrize("raffle_id", ["999", "9" * 30])
async def test_unknown_raffle_has_its_own_page(web, raffle_id):
    await log_in(web)
    for path in ("", "/editar", "/sacar", "/cancelar", "/repetir/1"):
        response = await web.get(f"{PATH}/{raffle_id}{path}")
        assert response.status_code == 404
        assert "Ese sorteo no existe" in response.text
    for path in ("/editar", "/sacar", "/cancelar", "/repetir/1"):
        response = await post(web, f"{PATH}/{raffle_id}{path}", **fields())
        assert response.status_code == 404


async def test_typed_texts_are_escaped(web, new_raffle):
    evil = "<script>alert(1)</script>"
    raffle_id = await new_raffle(prize=evil, description=evil)
    await log_in(web)
    pages = ["/sorteos", PATH] + [
        f"{PATH}/{raffle_id}{p}" for p in ("", "/editar", "/sacar", "/cancelar")
    ]
    for path in pages:
        page = (await web.get(path)).text
        assert "<script>" not in page, path
        assert "&lt;script&gt;" in page, path


async def test_public_page_when_empty(web):
    page = (await web.get("/sorteos")).text
    assert "no hay ningún sorteo" in page
    assert "Discord" in page


async def test_public_page_never_leaks_names_or_ids(web, fake, sessions, new_raffle):
    drawn = await new_raffle((ANA,), prize="Cascos")
    await new_raffle((LEO,), prize="Ratón", subs_only=True)
    await log_in(web)
    await draw(web, drawn)
    logged = (await web.get("/sorteos")).text
    assert "Ganador: Marta" in logged
    assert str(ANA) not in logged

    web.cookies.clear()
    page = (await web.get("/sorteos")).text
    for text in ("Cascos", "Ratón", "Solo para subs", "Participantes: 1", "desde Discord"):
        assert text in page
    for secret in ("Marta", "Leo", str(ANA), str(LEO), str(ADMIN) + "<"):
        assert secret not in page
    assert "<button" not in page
    assert re.search(r'<time datetime="[^"]+[+-]\d\d:00">', page)


async def test_public_page_skips_cancelled(web, sessions, new_raffle):
    raffle_id = await new_raffle(prize="Secreto")
    async with sessions.begin() as session:
        (await session.get(Raffle, raffle_id)).status = "cancelled"
    assert "Secreto" not in (await web.get("/sorteos")).text


async def test_home_no_longer_announces_raffles_as_coming(web):
    page = (await web.get("/")).text
    coming = re.search(r'<section class="coming".*?</section>', page, re.S)[0]
    assert "orteo" not in coming
    assert 'href="/sorteos">Ver los sorteos' in page


async def test_draw_with_discord_down_explains_what_happens(web, fake, sessions, new_raffle):
    raffle_id = await new_raffle((ANA,))
    await log_in(web)
    token = await csrf_of(web)
    fake.is_down = True
    response = await web.post(f"{PATH}/{raffle_id}/sacar", data={"csrf": token})
    assert response.status_code == 409
    assert "El sorteo queda cerrado" in response.text
    assert "Cerrado, falta sacar ganador" in response.text
    assert (await state(sessions, raffle_id))[0].status == "closed"
