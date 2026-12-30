"""Estadísticas del panel, con Discord simulado y SQLite."""

# Los fixtures importados de otros tests se reciben como parámetros: no es una redefinición.
# ruff: noqa: F811

import re
from datetime import UTC, date, datetime, timedelta

import pytest
from test_admin_settings import fake, web  # noqa: F401
from test_login import MOD_ROLE, log_in

from tribbo.core.models import DailyStats, MemberEvent, Raffle, RaffleEntry, Stream
from tribbo.web.admin_stats import build_chart, number

PATH = "/admin/estadisticas"
NOW = datetime.now(UTC)
TODAY = NOW.date()


async def add(sessions, *rows):
    async with sessions.begin() as session:
        session.add_all(rows)


def days(*members):
    start = TODAY - timedelta(days=len(members) - 1)
    return [
        DailyStats(day=start + timedelta(days=i), members=m, alerts=1)
        for i, m in enumerate(members)
    ]


def text_of(page: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", page).split())


@pytest.mark.parametrize("roles", [[MOD_ROLE], []])
async def test_only_admins(web, fake, roles):
    fake.roles = roles
    await log_in(web)
    assert (await web.get(PATH)).status_code == 403


async def test_needs_login(web):
    assert (await web.get(PATH)).status_code == 401


async def test_without_data_it_says_so_instead_of_zero_percent(web):
    await log_in(web)
    page = (await web.get(PATH)).text
    text = text_of(page)
    assert "Solo hay datos desde que se encendió el bot" in text
    for expected in (
        "Todavía no hay ningún recuento",
        "Aún no hay datos suficientes",
        "No consta ninguna alta ni baja",
        "No hay sorteos creados",
        "No consta ningún directo",
        "Aún no sabemos cuánta gente",
    ):
        assert expected in text
    assert "0 %" not in text
    assert "<svg viewBox" not in page
    assert "<table" not in page


async def test_one_day_has_a_table_but_no_chart(web, sessions):
    await add(sessions, *days(5))
    await log_in(web)
    page = (await web.get(PATH)).text
    assert "Con un solo día" in page
    assert "<polyline" not in page
    assert "<table" in page


async def test_every_kind_of_data(web, sessions):
    stream_start = NOW - timedelta(days=1)
    await add(
        sessions,
        *days(10, 12, 15),
        Raffle(id=1, prize="x", status="open", ends_at=NOW, created_at=NOW, created_by=1),
        RaffleEntry(raffle_id=1, member_id=8),
        Stream(
            twitch_id="a",
            title="",
            game="",
            started_at=stream_start,
            last_seen_at=stream_start + timedelta(minutes=150),
            announced_at=stream_start,
        ),
        *(
            MemberEvent(member_id=m, kind=k, occurred_at=NOW - timedelta(days=d))
            for m, k, d in ((1, "join", 20), (2, "join", 20), (2, "leave", 19), (3, "join", 2))
        ),
    )
    await log_in(web)
    page = (await web.get(PATH)).text
    text = text_of(page)
    for expected in (
        "15 personas en el servidor",
        "+2 de diferencia",
        "Altas: 3. Bajas: 1.",
        "50 % seguía aquí",
        "Seguían 1 de 2 personas",
        "1 persona distinta ha participado",
        "2,5 horas en directo",
        "1 persona tiene los avisos activados",
    ):
        assert expected in text
    assert '<polyline class="line"' in page
    assert page.count('<path class="dot"') == 3
    assert "<details>" in page
    assert "style=" not in page


@pytest.mark.parametrize(
    ("query", "period"),
    [("", 30), ("?dias=7", 7), ("?dias=90", 90), ("?dias=8", 30), ("?dias=abc", 30)]
    + [("?dias=07", 30), ("?dias=-7", 30), (f"?dias={'9' * 40}", 30)],
)
async def test_periods(web, query, period):
    await log_in(web)
    response = await web.get(PATH + query)
    assert response.status_code == 200
    assert f'href="{PATH}?dias={period}" aria-current="true"' in response.text


def test_chart_with_equal_values_runs_through_the_middle():
    chart = build_chart(days(7, 7, 7))
    assert chart.line == "0.00,50.00 50.00,50.00 100.00,50.00"
    assert chart.ticks == (8, 7, 6)
    assert build_chart(days(0, 0)).ticks == (2, 1, 0)


def test_chart_with_many_days_and_gaps():
    chart = build_chart(days(*range(100, 190)))
    assert chart.dots == []
    assert chart.ticks == (190, 145, 100)
    assert len(chart.line.split()) == 90
    gap = [DailyStats(day=date(2027, 1, d), members=d, alerts=0) for d in (1, 2, 5)]
    assert build_chart(gap).line.split()[1].startswith("25.00,")


def test_chart_needs_two_days():
    assert build_chart([]) is None
    assert build_chart(days(3)) is None


def test_numbers_are_written_as_in_spain():
    assert [number(n) for n in (0, 2.5, 1234, 12345, -3)] == ["0", "2,5", "1234", "12.345", "-3"]
