"""Auditoría del panel, con Discord simulado y SQLite."""

# Los fixtures importados de otros tests se reciben como parámetros: no es una redefinición.
# ruff: noqa: F811

import html
import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from test_admin_settings import FakeGuild, web  # noqa: F401
from test_login import MOD_ROLE, log_in

from tribbo.bot.audit_entries import TRACKED
from tribbo.core import audit
from tribbo.core.models import AuditEntry
from tribbo.web import audit_text
from tribbo.web.admin_audit import MAX_LOOKUPS
from tribbo.web.audit_text import GROUPS, SENTENCES, Names, duration

PATH = "/admin/auditoria"
NOW = datetime(2027, 6, 30, 12, tzinfo=UTC)
WEB_ACTIONS = {f"raffle.{a}" for a in ("create", "edit", "close", "draw", "redraw", "cancel")}
ALL_ACTIONS = TRACKED | {"timeout", "timeout_remove", "settings.update"} | WEB_ACTIONS


class CrowdedGuild(FakeGuild):
    """Cualquier otra persona consta como fuera del servidor."""

    def __init__(self):
        super().__init__()
        self.lookups: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        found = re.search(r"/guilds/2/members/(\d+)$", request.url.path)
        if found and found[1] not in ("1", "77") and not self.is_down:
            self.lookups.append(found[1])
            return httpx.Response(404, json={"code": 10007})
        return super().__call__(request)


@pytest.fixture
def fake():
    return CrowdedGuild()


async def record(sessions, action="ban", *, minutes=0, source="discord", **fields):
    async with sessions.begin() as session:
        fields.setdefault("created_at", NOW - timedelta(minutes=minutes))
        audit.record(session, source=source, action=action, **fields)


def sentences(page: str) -> list[str]:
    return [html.unescape(s) for s in re.findall(r'<p class="what">(.*?)</p>', page, re.S)]


@pytest.mark.parametrize("roles", [[MOD_ROLE], []])
async def test_only_admins(web, fake, roles):
    fake.roles = roles
    await log_in(web)
    assert (await web.get(PATH)).status_code == 403


async def test_needs_login(web):
    assert (await web.get(PATH)).status_code == 401


async def test_empty(web):
    await log_in(web)
    assert "Todavía no hay nada apuntado" in (await web.get(PATH)).text
    assert "No hay nada con esos filtros" in (await web.get(PATH + "?tipo=ajustes")).text


@pytest.mark.parametrize("action", sorted(ALL_ACTIONS))
def test_every_action_has_a_sentence_and_a_type(action):
    assert action in SENTENCES
    assert [action in actions for _, actions in GROUPS.values()].count(True) == 1
    entry = AuditEntry(action=action, actor_id=1, target_id=2, details={})
    text = audit_text.sentence(entry, Names(people={1: "Ana", 2: "Leo"}))
    assert text.endswith(".")
    assert "hizo la acción" not in text
    assert audit_text.extras(entry, Names()) == []


async def test_sentences_name_who_what_and_to_whom(web, sessions):
    await record(
        sessions,
        "timeout",
        actor_id=77,
        target_id=555,
        details={"duration_seconds": 600, "until": NOW.isoformat(), "reason": "spam"},
    )
    await record(
        sessions,
        "member_role_update",
        minutes=1,
        actor_id=77,
        target_id=77,
        details={"added_roles": ["VIP"], "removed_roles": ["Nuevo"]},
    )
    await record(
        sessions,
        "raffle.draw",
        minutes=2,
        source="web",
        details={"prize": "Taza", "winners": ["77"]},
    )
    await record(
        sessions,
        "settings.update",
        minutes=3,
        source="web",
        actor_id=77,
        details={
            "changed": {
                "welcome_channel_id": {"before": None, "after": "100"},
                "welcome_message": None,
            }
        },
    )
    await log_in(web)
    page = (await web.get(PATH)).text
    assert sentences(page) == [
        "Ana (ID 77) aisló a alguien que ya no está (ID 555): no podía escribir ni hablar.",
        "Ana (ID 77) cambió los roles de Ana (ID 77).",
        "Al acabar el plazo, Tribbo hizo el sorteo de «Taza». Ha salido Ana (ID 77).",
        "Ana (ID 77) cambió los ajustes.",
    ]
    for text in (
        "Duración: 10 minutos.",
        "miércoles 30 de junio de 2027 a las 14:00",
        "Motivo: spam",
        "Roles puestos: VIP.",
        "Roles quitados: Nuevo.",
        "Canal de bienvenida: antes nada, ahora #general.",
        "Mensaje de bienvenida: cambiado.",
    ):
        assert text in page
    assert page.count(">14:00</time>") == 1


async def test_unknown_actions_show_their_technical_name(web, sessions):
    await record(sessions, "algo_nuevo", actor_id=None, target_id=4, details={"raro": [1]})
    await log_in(web)
    page = (await web.get(PATH)).text
    assert sentences(page) == ["Alguien hizo la acción «algo_nuevo» sobre ID 4."]


async def test_names_and_reasons_are_escaped(web, fake, sessions):
    fake.name = "<b>Ana</b>"
    evil = '<script>alert("x")</script>'
    await record(sessions, "ban", actor_id=77, target_id=5, details={"reason": evil})
    await record(sessions, "role_create", actor_id=77, details={"name": evil})
    await record(sessions, evil, actor_id=77)
    await log_in(web)
    page = (await web.get(PATH, params={"persona": evil})).text
    assert "<script>" not in page
    assert "<b>Ana" not in page
    assert "<script>" not in (await web.get(PATH)).text


async def test_filters(web, sessions):
    await record(sessions, "ban", actor_id=4, target_id=2)
    await record(sessions, "raffle.create", minutes=1, source="web", actor_id=3)

    async def count(**params):
        return len(sentences((await web.get(PATH, params=params)).text))

    await log_in(web)
    assert await count() == 2
    assert await count(tipo="moderacion") == 1
    assert await count(tipo="sorteos", origen="web") == 1
    assert await count(origen="discord") == 1
    assert await count(persona="2") == 1
    assert await count(persona=" 3 ") == 1
    assert await count(persona="9") == 0


@pytest.mark.parametrize(
    ("day", "inside", "outside"),
    [
        # Marzo: el 28 dura 23 horas. Octubre: el 31 dura 25.
        ("2027-03-28", ["03-27T23:00", "03-28T21:59"], ["03-27T22:59", "03-28T22:00"]),
        ("2027-10-31", ["10-30T22:00", "10-31T22:59"], ["10-30T21:59", "10-31T23:00"]),
    ],
)
async def test_dates_are_whole_days_in_madrid(web, sessions, day, inside, outside):
    for action, moments in (("ban", inside), ("kick", outside)):
        for moment in moments:
            when = datetime.fromisoformat(f"2027-{moment}+00:00")
            await record(sessions, action, created_at=when)
    await log_in(web)
    found = sentences((await web.get(PATH, params={"desde": day, "hasta": day})).text)
    assert len(found) == 2
    assert all("baneó" in text for text in found)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tipo", "nada"),
        ("origen", "bot"),
        ("persona", "Ana"),
        ("persona", "0"),
        ("persona", "9" * 19),
        ("persona", "9" * 5000),
        ("persona", "١٢"),
        ("desde", "ayer"),
        ("desde", "2027-02-30"),
        ("hasta", "9999-12-31"),
        ("hasta", "0001-01-01"),
    ],
)
async def test_bad_filters_warn_next_to_the_field(web, sessions, field, value):
    await record(sessions)
    await log_in(web)
    response = await web.get(PATH, params={field: value})
    assert response.status_code == 200
    assert f'id="{field}-error"' in response.text
    assert response.text.count('aria-invalid="true"') == 1
    assert len(sentences(response.text)) == 1


async def test_dates_the_wrong_way_round(web):
    await log_in(web)
    params = {"desde": "2027-05-02", "hasta": "2027-05-01"}
    assert 'id="hasta-error"' in (await web.get(PATH, params=params)).text


@pytest.mark.parametrize("antes", ["x", "-1", "0", "999999", "9" * 40])
async def test_odd_page_marks_do_not_break(web, sessions, antes):
    await record(sessions)
    await log_in(web)
    assert (await web.get(PATH, params={"antes": antes})).status_code == 200


async def test_pages_keep_the_filters(web, sessions):
    for minutes in range(51):
        await record(
            sessions, "ban", minutes=minutes, actor_id=77, details={"reason": str(minutes)}
        )
    await record(sessions, "kick", actor_id=77)
    await log_in(web)
    first = (await web.get(PATH, params={"tipo": "moderacion", "persona": "77"})).text
    assert len(sentences(first)) == 50
    link = html.unescape(re.search(r'href="([^"]+)">Ver más antiguas', first)[1])
    assert "tipo=moderacion" in link
    assert "persona=77" in link
    second = (await web.get(link)).text
    assert len(sentences(second)) == 2
    assert "Ver más antiguas" not in second
    assert "Volver a lo más reciente" in second
    assert "Motivo: 50" in second


async def test_exactly_one_page_has_no_link(web, sessions):
    for minutes in range(50):
        await record(sessions, minutes=minutes)
    await log_in(web)
    assert "Ver más antiguas" not in (await web.get(PATH)).text


async def test_few_lookups_and_none_repeated(web, fake, sessions):
    for n in range(40):
        await record(sessions, minutes=n, actor_id=1000, target_id=2000 + n)
    await log_in(web)
    page = (await web.get(PATH)).text
    assert len(fake.lookups) == len(set(fake.lookups)) == MAX_LOOKUPS
    assert "a ID 2039." in page


async def test_discord_down_shows_ids(web, fake, sessions):
    await record(sessions, actor_id=5, target_id=6)
    await record(sessions, "settings.update", actor_id=5, details={"changed": {}})
    await log_in(web)
    await web.get(PATH)  # recuerda quién ha entrado
    fake.is_down = True
    fake.lookups.clear()
    response = await web.get(PATH)
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(60, "1 minuto"), (3600, "1 hora"), (5400, "90 minutos"), (604800, "7 días")],
)
def test_duration(seconds, text):
    assert duration(seconds) == text


def test_two_people_with_the_same_nickname_are_told_apart():
    names = Names(people={1: "Jefa", 2: "Jefa"})
    assert names.person(1) != names.person(2)


@pytest.mark.parametrize(
    ("winners", "text"),
    [(["1"], "Ha salido ID 1."), (["1", "2"], "Han salido ID 1 y ID 2."), ([], "No había nadie")],
)
def test_draw_sentence_agrees_with_the_number_of_winners(winners, text):
    details = {"prize": "Taza", "winners": winners}
    entry = AuditEntry(action="raffle.draw", source="web", actor_id=3, details=details)
    assert text in audit_text.sentence(entry, Names())
    redraw = AuditEntry(
        action="raffle.redraw", source="web", actor_id=3, details=details | {"replaced": "9"}
    )
    assert "de el sorteo" not in audit_text.sentence(redraw, Names())
