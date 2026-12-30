"""Bienvenida: rol, saludo y registro de entradas y salidas."""

import aiohttp
import discord
import pytest
from fakes import CHANNEL, HOME, OTHER_GUILD, WELCOME_ROLE, http_error


async def test_a_new_member_gets_role_and_greeting(server, api, clock):
    server.join(100)
    await clock.advance(9)
    assert server.role_changes == [("add", 100, WELCOME_ROLE)]
    assert api.events == [("join", "100")]
    assert server.sent == []  # aún puede entrar más gente

    await clock.advance(1)
    [message] = server.sent
    assert message["channel_id"] == CHANNEL
    assert message["content"] == "¡Hola, <@100>! Esto es La Tribu."
    assert message["allowed_mentions"] == {"parse": [], "users": [100]}
    [button] = message["components"][0]["components"]
    assert button["custom_id"] == "tribbo:stream-alerts"


async def test_people_who_join_together_share_one_greeting(server, clock):
    for member_id in range(100, 112):
        server.join(member_id)
    await clock.advance(9)
    server.join(112)
    await clock.advance(1)
    [message] = server.sent
    assert message["content"].count("<@") == 10
    assert "y 3 personas más" in message["content"]
    # Quien no sale en el texto tampoco recibe el aviso.
    assert server.mention_ids() == [list(range(100, 110))]

    server.join(200)  # empieza otro grupo
    await clock.advance(10)
    assert server.mention_ids()[1:] == [[200]]


async def test_template_cannot_mention_everyone(server, api, clock):
    api.settings["welcome_message"] = "@everyone <@&3> <@55> {nombre}"
    server.join(100)
    await clock.advance(10)
    assert server.sent[0]["allowed_mentions"]["parse"] == []
    assert server.mention_ids() == [[100]]


async def test_bots_and_other_servers_are_ignored(server, api, clock):
    server.join(100, bot=True)
    server.leave(100, bot=True)
    server.join(101, guild=OTHER_GUILD)
    server.leave(101, guild=OTHER_GUILD)
    await clock.advance(10)
    assert (api.events, server.sent, server.role_changes) == ([], [], [])


async def test_pending_members_wait_until_they_accept_the_rules(server, api, clock):
    server.join(100, pending=True)
    await clock.advance(60)
    assert api.events == [("join", "100")]
    assert (server.sent, server.role_changes) == ([], [])

    server.accept_rules(100)
    await clock.advance(10)
    assert api.events == [("join", "100")]
    assert server.role_changes == [("add", 100, WELCOME_ROLE)]
    assert server.mention_ids() == [[100]]

    server.accept_rules(100)  # cualquier otro cambio del miembro
    await clock.advance(10)
    assert len(server.sent) == 1


async def test_who_leaves_before_the_greeting_is_not_greeted(server, api, clock):
    server.join(100)
    server.join(101)
    await clock.advance(5)
    server.leave(100)
    await clock.advance(5)
    assert server.mention_ids() == [[101]]
    assert api.events[-1] == ("leave", "100")

    server.join(102)
    await clock.advance(5)
    server.leave(102)
    await clock.advance(5)
    assert len(server.sent) == 1


async def test_leaving_is_recorded_even_if_the_bot_did_not_know_them(server, api, clock):
    server.leave(100)
    await clock.advance(0)
    assert api.events == [("leave", "100")]


async def test_without_channel_or_role_only_the_event_is_recorded(server, api, clock):
    api.settings |= {"welcome_channel_id": None, "welcome_role_id": None}
    server.join(100)
    await clock.advance(10)
    assert api.events == [("join", "100")]
    assert (server.sent, server.role_changes) == ([], [])


async def test_a_deleted_channel_does_not_break_the_next_greeting(server, api, clock, caplog):
    api.settings["welcome_channel_id"] = "12345"
    server.join(100)
    await clock.advance(10)
    assert "canal de bienvenida" in caplog.text
    api.settings["welcome_channel_id"] = str(CHANNEL)
    await clock.advance(30)
    server.join(101)
    await clock.advance(10)
    assert server.mention_ids() == [[101]]


async def test_greets_even_if_the_role_cannot_be_given(server, clock, caplog):
    server.role_error = http_error(discord.Forbidden, 403, 50013)
    server.join(100)
    await clock.advance(10)
    assert server.mention_ids() == [[100]]
    assert "no puede dar el rol" in caplog.text


async def test_a_greeting_that_cannot_be_sent_does_not_block_the_next(server, clock, caplog):
    server.send_error = http_error(discord.Forbidden, 403, 50001)
    server.join(100)
    await clock.advance(10)
    assert "código 50001" in caplog.text
    server.send_error = None
    server.join(101)
    await clock.advance(10)
    assert server.mention_ids() == [[101]]


async def test_api_down_does_not_delay_role_or_greeting(server, api, clock):
    server.join(100)
    await clock.advance(60)  # ya conoce los ajustes, pero han caducado
    api.down = True
    server.join(101)
    await clock.advance(10)
    assert server.role_changes[-1] == ("add", 101, WELCOME_ROLE)
    assert server.mention_ids() == [[100], [101]]
    assert api.events == [("join", "100")]

    api.down = False
    await clock.advance(60)
    assert api.events == [("join", "100"), ("join", "101")]


async def test_api_down_since_the_start_and_back(server, api, clock):
    api.down = True
    server.join(100)
    await clock.advance(11)
    assert server.sent == []
    api.down = False
    await clock.advance(10)
    assert server.role_changes == [("add", 100, WELCOME_ROLE)]
    assert server.mention_ids() == [[100]]
    assert api.events == [("join", "100")]


async def test_gives_up_after_a_few_tries_and_keeps_working(server, api, clock, caplog):
    api.down = True
    server.join(100)
    await clock.advance(600)
    assert api.calls.count("/internal/members/events") == 4
    assert "Se ha perdido un evento" in caplog.text
    assert "100" not in " ".join(caplog.messages)  # a quién le ha pasado no va al log
    api.down = False
    server.join(101)
    await clock.advance(10)
    assert server.mention_ids() == [[101]]


async def test_pending_greetings_are_sent_when_shutting_down(server, clock, caplog):
    server.join(100)
    await clock.advance(5)
    await server.bot.close()
    assert server.mention_ids() == [[100]]
    assert "Tareas sin acabar" not in caplog.text


async def test_network_cuts_are_logged_and_the_bot_keeps_working(server, clock, caplog):
    server.role_error = server.send_error = aiohttp.ClientConnectionError()
    server.join(100)
    await clock.advance(10)
    assert "No se ha dado el rol" in caplog.text
    assert "No se ha enviado el saludo" in caplog.text
    server.role_error = server.send_error = None
    server.join(101)
    await clock.advance(10)
    assert server.mention_ids() == [[101]]


async def test_many_arrivals_with_the_api_down_share_the_failure(server, api, clock):
    api.down = True
    for member_id in range(100, 130):
        server.join(member_id)
    await clock.advance(0)
    assert api.calls.count("/internal/settings") == 1


@pytest.mark.parametrize("guild_id", [HOME, OTHER_GUILD])
async def test_warns_only_about_other_servers(server, guild_id, caplog):
    await server.bot.on_guild_join(server.bot.get_guild(guild_id))
    assert ("lo ignora" in caplog.text) == (guild_id == OTHER_GUILD)
