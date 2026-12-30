"""Comandos /sorteo: permisos, confirmaciones y autocompletado."""

from datetime import UTC, datetime

import discord
import pytest
from fakes import HOME, MODERATOR, RAFFLES_CHANNEL, button_ids, draw, raffle

from tribbo.bot import raffle_commands as commands

EPHEMERAL = 64
ACTOR = {"actor_id": str(MODERATOR)}


def last(server):
    return server.answers[-1]["content"]


def choices(server):
    return {choice["value"]: choice["name"] for choice in server.answers[-1]["choices"]}


async def confirm(server, question):
    [custom_id] = button_ids(question)
    await server.press(custom_id, member_id=MODERATOR, message_id=question["id"])


async def test_hidden_from_who_cannot_manage_messages(server):
    tree = server.bot.tree
    [command] = tree.get_commands(guild=discord.Object(HOME))
    data = command.to_dict(tree)
    assert data["default_member_permissions"] == discord.Permissions(manage_messages=True).value
    assert [option["name"] for option in data["options"]] == [
        "crear",
        "sacar",
        "cancelar",
        "repetir",
    ]
    assert tree.get_commands() == []


async def test_create(server, api):
    await server.command(
        "crear",
        premio="Taza",
        duracion="1d 12h",
        solo_subs=True,
        ganadores=2,
        plazo_reclamar=24,
        descripcion="Con asa",
    )
    new = {
        "prize": "Taza",
        "description": "Con asa",
        "duration_minutes": 2160,
        "subs_only": True,
        "winners": 2,
        "claim_hours": 24,
    }
    assert api.raffle_calls == [("/raffles", ACTOR | new)]
    assert f"<#{RAFFLES_CHANNEL}>" in last(server)
    assert [answer["flags"] for answer in server.answers] == [EPHEMERAL, EPHEMERAL]


async def test_create_with_defaults(server, api):
    await server.command("crear", premio="Taza", duracion="30m")
    [(_, sent)] = api.raffle_calls
    assert (sent["subs_only"], sent["winners"], sent["claim_hours"]) == (False, 1, None)
    assert sent["description"] == ""


@pytest.mark.parametrize(
    ("duration", "text"),
    [
        ("un rato", commands.BAD_DURATION),
        ("0m", commands.DURATION_LIMITS),
        ("60d 1m", commands.DURATION_LIMITS),
    ],
)
async def test_create_with_a_wrong_duration(server, api, duration, text):
    await server.command("crear", premio="Taza", duracion=duration)
    assert (last(server), api.raffle_calls) == (text, [])


async def test_create_without_channel_warns_first(server, api):
    api.settings["raffles_channel_id"] = None
    await server.command("crear", premio="Taza", duracion="2h")
    assert (last(server), api.raffle_calls) == (commands.NO_CHANNEL, [])
    # Al elegir el canal en el panel, el comando funciona sin esperar.
    api.settings["raffles_channel_id"] = str(RAFFLES_CHANNEL)
    await server.command("crear", premio="Taza", duracion="2h")
    assert len(api.raffle_calls) == 1


@pytest.mark.parametrize(
    ("status", "text"),
    [(403, "Motivo de la API"), (409, "Motivo de la API"), (500, commands.UNSURE)],
)
async def test_create_errors(server, api, status, text):
    api.refuse("/raffles", status)
    await server.command("crear", premio="Taza", duracion="2h")
    assert last(server) == text


@pytest.mark.parametrize(
    ("name", "options", "path"),
    [
        ("sacar", {}, "/raffles/7/draw"),
        ("cancelar", {}, "/raffles/7/cancel"),
        ("repetir", {"persona": "3"}, "/draws/3/redraw"),
    ],
)
async def test_actions_need_confirmation(server, api, name, options, path):
    status = "drawn" if name == "repetir" else "open"
    api.raffles[7] = raffle(status=status, draws=[draw(3, 100)])
    await server.command(name, sorteo="7", **options)
    question = server.answers[-1]
    assert ("**Taza**" in question["content"], question["flags"]) == (True, EPHEMERAL)
    assert question["allowed_mentions"] == {"parse": []}
    assert api.raffle_calls == []

    await confirm(server, question)
    sent = ACTOR | ({"even_if_claimed": False} if name == "repetir" else {})
    assert api.raffle_calls == [(path, sent)]
    working, result = server.answers[-2:]
    assert (working["content"], working["components"]) == (commands.WORKING, [])
    assert result["content"] not in {commands.WORKING, commands.UNSURE}

    await confirm(server, question)
    assert len(api.raffle_calls) == 1  # el segundo clic no repite nada


async def test_a_closed_raffle_waiting_for_a_winner_can_be_cancelled(server, api):
    api.raffles[7] = raffle(status="closed")
    await server.command("cancelar", sorteo="7")
    await confirm(server, server.answers[-1])
    assert api.raffle_calls == [("/raffles/7/cancel", ACTOR)]


@pytest.mark.parametrize(
    ("status", "text"),
    [(403, "Motivo de la API"), (409, "Motivo de la API"), (500, commands.UNSURE)],
)
async def test_the_api_has_the_last_word(server, api, status, text):
    api.raffles[7] = raffle()
    api.refuse("/raffles/7/draw", status)
    await server.command("sacar", sorteo="7")
    await confirm(server, server.answers[-1])
    assert last(server) == text


async def test_confirmation_expires(server, api):
    api.raffles[7] = raffle()
    await server.command("cancelar", sorteo="7")
    [view] = [
        item.view
        for items in server.state._view_store._views.values()
        for item in items.values()
        if isinstance(item.view, commands.ConfirmView)
    ]
    await view.on_timeout()
    assert (last(server), server.answers[-1]["components"]) == (commands.EXPIRED, [])
    assert api.raffle_calls == []


@pytest.mark.parametrize(
    ("name", "options", "text"),
    [
        ("sacar", {"sorteo": "la taza"}, commands.CHOOSE_RAFFLE),
        ("cancelar", {"sorteo": "../7"}, commands.CHOOSE_RAFFLE),
        ("sacar", {"sorteo": "7"}, commands.NOT_OPEN),
        ("cancelar", {"sorteo": "7"}, commands.FINISHED),
        ("repetir", {"sorteo": "7", "persona": "1"}, commands.CHOOSE_WINNER),  # ya no lo tiene
        ("repetir", {"sorteo": "7", "persona": "Ana"}, commands.CHOOSE_WINNER),
    ],
)
async def test_wrong_choices_are_explained(server, api, name, options, text):
    replaced = draw(1, 100, replaced_at=datetime.now(UTC).isoformat())
    api.raffles[7] = raffle(status="drawn", draws=[replaced, draw(2, 101)])
    await server.command(name, **options)
    assert (last(server), api.raffle_calls) == (text, [])


async def test_redraw_warns_if_already_claimed(server, api):
    claimed = draw(3, 100, claimed_at=datetime.now(UTC).isoformat())
    api.raffles[7] = raffle(status="drawn", draws=[claimed])
    await server.command("repetir", sorteo="7", persona="3")
    assert "ya lo había reclamado" in last(server)


async def test_raffle_autocomplete(server, api):
    api.raffles = {
        1: raffle(1, prize="Taza"),
        2: raffle(2, prize="Camiseta"),
        3: raffle(3, prize="Taza", status="drawn"),
        4: raffle(4, status="closed"),
    }
    await server.command("sacar", sorteo="", focused="sorteo")
    assert choices(server) == {"2": "n.º 2 · Camiseta", "1": "n.º 1 · Taza"}
    await server.command("cancelar", sorteo="", focused="sorteo")
    assert list(choices(server)) == ["4", "2", "1"]
    await server.command("sacar", sorteo="cami", focused="sorteo")
    assert list(choices(server)) == ["2"]
    await server.command("repetir", sorteo="", focused="sorteo")
    assert list(choices(server)) == ["3"]


async def test_winner_autocomplete(server, api):
    server.join(101)
    replaced = draw(1, 100, replaced_at=datetime.now(UTC).isoformat())
    api.raffles[7] = raffle(status="drawn", draws=[replaced, draw(2, 101), draw(3, 102)])
    await server.command("repetir", sorteo="7", persona="", focused="persona")
    assert choices(server) == {"2": "persona101", "3": "Alguien que ya no está (102)"}


async def test_autocomplete_is_empty_when_the_api_fails(server, api):
    api.down = True
    await server.command("sacar", sorteo="", focused="sorteo")
    assert choices(server) == {}
    await server.command("repetir", sorteo="7", persona="", focused="persona")
    assert choices(server) == {}
