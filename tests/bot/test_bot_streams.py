"""Aviso de directo: a quién menciona, qué enseña y cuándo no se publica."""

import json
from datetime import timedelta

import discord
import pytest
from fakes import ALERTS_ROLE, STREAMS_CHANNEL, button_ids, http_error

from tribbo.bot import alerts

URL = "https://www.twitch.tv/canal"
ALERTS_BUTTON = "tribbo:stream-alerts"


@pytest.fixture(autouse=True)
def channel(api):
    api.settings["streams_channel_id"] = str(STREAMS_CHANNEL)


def live(api, *, title="Jugando un rato", game="Tetris", **options):
    return api.add_task("stream.live", stream_id=4, title=title, game=game, **options)


def buttons(sent):
    return [button for row in sent["components"] for button in row["components"]]


async def test_announcement_mentions_only_the_alerts_role(server, api, clock):
    live(api)
    await clock.advance(3)
    [sent] = server.sent
    assert sent["channel_id"] == STREAMS_CHANNEL
    assert sent["allowed_mentions"] == {"parse": [], "roles": [ALERTS_ROLE]}
    assert sent["content"] == f"<@&{ALERTS_ROLE}> ¡canal está en directo!"
    [embed] = sent["embeds"]
    assert (embed["title"], embed["url"], embed["color"]) == ("Jugando un rato", URL, 0x40ACBF)
    assert [field["value"] for field in embed["fields"]] == ["Tetris", URL]
    link, toggle = buttons(sent)
    assert (link["label"], link["url"]) == ("Ver el directo", URL)
    assert (toggle["label"], toggle["custom_id"]) == (alerts.LABEL, ALERTS_BUTTON)
    assert button_ids(sent) == [ALERTS_BUTTON]
    assert api.finished == [1]


async def test_the_alerts_button_works_on_the_announcement_and_after_a_restart(
    start_bot, api, clock
):
    first = await start_bot()
    live(api)
    await clock.advance(3)
    await first.press(ALERTS_BUTTON, message_id=10_001)  # el ID del aviso recién publicado
    assert first.role_changes == [("add", 100, ALERTS_ROLE)]
    await first.bot.close()

    second = await start_bot()
    await second.press(ALERTS_BUTTON, message_id=10_001)
    assert second.role_changes == [("add", 100, ALERTS_ROLE)]
    assert second.answers[-1]["content"] == alerts.ALERTS_ON


@pytest.mark.parametrize(("minutes", "published"), [(29, 1), (31, 0)])
async def test_old_tasks_are_done_without_announcing(server, api, clock, minutes, published):
    live(api, age=timedelta(minutes=minutes))
    await clock.advance(3)
    assert (len(server.sent), api.finished) == (published, [1])


async def test_without_channel_the_task_is_done_and_logged(server, api, clock, caplog):
    api.settings["streams_channel_id"] = None
    live(api)
    await clock.advance(3)
    assert (server.sent, api.finished) == ([], [1])
    assert "falta el canal en los ajustes" in caplog.text


async def test_markdown_and_mentions_are_escaped(server, api, clock):
    live(api, title="**Ya** @everyone <@&6>\n[aquí](https://malo.example)", game="@here _x_")
    await clock.advance(3)
    [sent] = server.sent
    [embed] = sent["embeds"]
    title, game = embed["title"], embed["fields"][0]["value"]
    assert r"\*\*Ya\*\*" in title
    assert r"\[aquí\]" in title
    assert "\n" not in title
    for text in (title, game):
        assert "@everyone" not in text
        assert "@here" not in text
    assert r"\_x\_" in game
    assert "everyone" not in json.dumps(sent["allowed_mentions"])


async def test_long_and_empty_texts_fit_in_the_embed(server, api, clock):
    live(api, title="*" * 600, game="g" * 2000)
    live(api, title="  ", game="")
    await clock.advance(3)
    long, empty = (sent["embeds"][0] for sent in server.sent)
    assert len(long["title"]) <= 256
    assert long["title"].endswith("*…")
    assert len(long["fields"][0]["value"]) == 1024
    assert empty["title"] == "Directo sin título"
    assert [field["name"] for field in empty["fields"]] == ["Dónde verlo"]


async def test_it_is_not_published_twice_if_the_api_fails_right_after(server, api, clock):
    task_id = live(api)
    api.refuse(f"/tasks/{task_id}/done", 500)
    await clock.advance(30)
    api.down = True
    await clock.advance(30)
    api.down = False
    api.errors.clear()
    await clock.advance(3)
    assert (len(server.sent), api.finished) == (1, [task_id])


async def test_a_discord_outage_is_retried_with_the_same_nonce(server, api, clock):
    server.send_error = http_error(discord.DiscordServerError, 503, 0)
    live(api)
    await clock.advance(3)
    assert api.finished == []
    server.send_error = None
    await clock.advance(10)
    [sent] = server.sent
    assert (sent["nonce"], sent["enforce_nonce"]) == ("directo-4", True)
    assert api.finished == [1]
