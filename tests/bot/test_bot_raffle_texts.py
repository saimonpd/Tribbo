"""Textos, duración y contenido del mensaje en cada estado."""

from datetime import UTC, datetime, timedelta

import discord
import pytest
from fakes import draw, raffle

from tribbo.bot import raffle_texts as texts
from tribbo.bot.raffle_data import Raffle
from tribbo.bot.raffle_views import build_embed
from tribbo.core.raffles import MAX_DESCRIPTION, MAX_PRIZE, JoinResult

NOW = datetime(2027, 1, 1, 12, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
STAMP = int(LATER.timestamp())


def make(**fields):
    return Raffle.model_validate(raffle(ends_at=LATER) | fields)


def card(**fields):
    return texts.describe(make(**fields), NOW)


@pytest.mark.parametrize(
    ("text", "minutes"),
    [
        ("30m", 30),
        ("2h", 120),
        ("3d", 3 * 1440),
        ("1d 12h", 36 * 60),
        ("1d12h5m", 36 * 60 + 5),
        (" 2 H ", 120),
        ("0m", 0),
    ],
)
def test_duration(text, minutes):
    assert texts.parse_duration(text) == timedelta(minutes=minutes)


@pytest.mark.parametrize(
    "text", ["", " ", "30", "mañana", "2h y pico", "-2h", "1.5h", "12h 1d", "2x", "9" * 50 + "d"]
)
def test_duration_not_understood(text):
    assert texts.parse_duration(text) is None


def test_open_raffle():
    shown = card(entries=3, winners=2, subs_only=True, claim_hours=24, description="Con asa")
    assert shown.can_join
    assert shown.text == "**Taza**\nCon asa"
    assert dict(shown.fields) == {
        "Acaba": f"<t:{STAMP}:R>",
        "Participantes": "3",
        "Ganadores": "2",
        "Quién puede participar": "Solo para subs",
        "Plazo para reclamar": "24 horas",
    }
    assert "Quién puede participar" not in dict(card().fields)


@pytest.mark.parametrize("fields", [{"status": "closed"}, {"ends_at": NOW}])
def test_closed_raffle_is_drawing(fields):
    shown = card(**fields)
    assert ("sacando ganador" in shown.title, shown.can_join) == (True, False)


def test_drawn_raffle_shows_who_has_claimed():
    draws = [
        draw(1, 100, replaced_at=NOW),
        draw(2, 101, claimed_at=NOW, claim_until=LATER),
        draw(3, 102, claim_until=LATER),
        draw(4, 103),
    ]
    winners = dict(card(status="drawn", draws=draws).fields)["Ganadores"]
    assert winners.splitlines() == [
        "<@101>: premio reclamado",
        f"<@102>: sin reclamar, el plazo acaba <t:{STAMP}:R>",
        "<@103>",
    ]


def test_drawn_without_winner_and_cancelled():
    drawn = card(status="drawn", draws=[draw(1, 100, replaced_at=NOW)])
    assert dict(drawn.fields)["Ganadores"] == "No ha habido ganador."
    cancelled = card(status="cancelled")
    assert (cancelled.title, cancelled.can_join) == ("Sorteo cancelado", False)


@pytest.mark.parametrize(
    ("text", "escaped"),
    [
        ("**x** _y_ `z`", r"\*\*x\*\* \_y\_ \`z\`"),
        ("<@&3> <t:1:R>", r"\<@&3\> \<t:1:R\>"),
        ("[premio](https://malo.example)", r"\[premio\](https://malo.example)"),
        ("# Título", r"\# Título"),
        ("https://a.example/mi_foto_1", "https://a.example/mi_foto_1"),
    ],
)
def test_foreign_text_is_escaped(text, escaped):
    assert texts.escape(text) == escaped


def test_the_longest_raffle_fits_in_an_embed():
    draws = [draw(n, 2**62, claim_until=LATER) for n in range(10)]
    long = {"prize": "*" * MAX_PRIZE, "description": "_" * MAX_DESCRIPTION, "claim_hours": 168}
    for status in ("open", "closed", "drawn", "cancelled"):
        embed = build_embed(card(status=status, draws=draws, **long))
        assert len(embed.title) <= 256
        assert len(embed.description) <= 4096
        assert all(len(field.value) <= 1024 for field in embed.fields)
        assert len(embed) <= 6000
        assert embed.color == discord.Color(0x40ACBF)
    text, _ = texts.announce(make(status="drawn", draws=draws, **long), list(range(10)), NOW)
    assert len(text) <= 2000
    assert len(texts.choice_name(make(**long))) == 100


def test_announce_winners():
    one = make(status="drawn", draws=[draw(1, 100)])
    text = "🎉 ¡Enhorabuena, <@100>! Te llevas **Taza**."
    assert texts.announce(one, [1], NOW) == (text, [100])
    several = make(claim_hours=24, draws=[draw(n, 100 + n, claim_until=LATER) for n in range(3)])
    text, mentioned = texts.announce(several, [0, 1, 2], NOW)
    assert "<@100>, <@101> y <@102>! Os lleváis" in text
    assert f"<t:{STAMP}:f>" in text
    assert mentioned == [100, 101, 102]


def test_the_deadline_is_counted_from_the_announcement():
    raffle = make(status="drawn", claim_hours=2, draws=[draw(1, 100)])
    text, _ = texts.announce(raffle, [1], NOW)
    assert f"<t:{int(NOW.timestamp()) + 2 * 60 * 60}:f>" in text


def test_announce_only_who_still_has_the_prize():
    changed = make(draws=[draw(1, 100, replaced_at=NOW), draw(2, 101)])
    assert texts.announce(changed, [1], NOW) is None
    text, mentioned = texts.announce(changed, [2], NOW)
    assert (text.startswith("Hay cambio de ganador."), mentioned) == (True, [101])


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({}, "no ha participado nadie"),
        ({"entries": 4}, "requisitos"),
        ({"entries": 1, "draws": [draw(1, 100, replaced_at=NOW)]}, "se queda sin ganador"),
        # El otro ganador conserva su premio.
        ({"entries": 2, "draws": [draw(1, 100, replaced_at=NOW), draw(2, 101)]}, "sin dueño"),
    ],
)
def test_announce_without_winner(fields, reason):
    text, mentioned = texts.announce(make(**fields), [], NOW)
    assert (reason in text, mentioned) == (True, [])


def test_every_join_result_has_an_answer():
    assert set(texts.JOIN_ANSWERS) == set(JoinResult)
