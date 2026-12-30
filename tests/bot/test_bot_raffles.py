"""Sorteos en Discord: mensaje, resultado y botones."""

from datetime import UTC, datetime, timedelta

import discord
import pytest
from fakes import RAFFLES_CHANNEL, button_ids, draw, http_error, raffle

from tribbo.bot import raffle_texts as texts
from tribbo.core.raffles import JoinResult

JOIN, CLAIM = "tribbo:raffle-join:7", "tribbo:raffle-claim:7"
EPHEMERAL = 64
PUBLISHED = {"channel_id": str(RAFFLES_CHANNEL), "message_id": "555"}
MESSAGE_GONE = http_error(discord.NotFound, 404, 10008)


async def refresh(api, clock, **fields):
    api.raffles[7] = raffle(**fields)
    api.add_task("raffle.refresh", raffle_id=7)
    await clock.advance(3)


async def winners(api, clock, draw_ids, **fields):
    api.raffles[7] = raffle(status="drawn", **fields)
    api.add_task("raffle.winners", raffle_id=7, draw_ids=draw_ids)
    await clock.advance(3)


async def test_a_new_raffle_is_published_and_its_message_saved(server, api, clock):
    await refresh(api, clock)
    [sent] = server.sent
    assert sent["channel_id"] == RAFFLES_CHANNEL
    assert sent["embeds"][0]["color"] == 0x40ACBF
    assert sent["allowed_mentions"] == {"parse": []}
    assert button_ids(sent) == [JOIN]
    message = {"channel_id": str(RAFFLES_CHANNEL), "message_id": "10001"}
    assert api.raffle_calls == [("/raffles/7/message", message)]
    assert api.finished == [1]

    api.add_task("raffle.refresh", raffle_id=7)
    await clock.advance(3)
    assert (len(server.sent), server.edits[0]["id"]) == (1, 10001)


@pytest.mark.parametrize("status", ["closed", "drawn", "cancelled"])
async def test_a_finished_raffle_loses_its_button(server, api, clock, status):
    await refresh(api, clock, status=status, **PUBLISHED)
    [edit] = server.edits
    assert (edit["id"], edit["components"]) == (555, [])
    assert edit["allowed_mentions"] == {"parse": []}
    assert (server.sent, api.raffle_calls) == ([], [])


async def test_a_deleted_message_is_published_again(server, api, clock):
    server.edit_error = MESSAGE_GONE
    await refresh(api, clock, **PUBLISHED)
    assert len(server.sent) == 1
    assert api.raffles[7]["message_id"] == "10001"


async def test_a_raffle_cancelled_before_being_published_is_not_shown(server, api, clock):
    await refresh(api, clock, status="cancelled")
    assert (server.sent, api.finished) == ([], [1])


async def test_the_message_is_not_duplicated_if_it_could_not_be_saved(server, api, clock):
    api.refuse("/raffles/7/message", 500)
    await refresh(api, clock)
    await clock.advance(30)
    assert (len(server.sent), api.finished) == (1, [])
    api.errors.clear()
    await clock.advance(60)
    assert (len(server.sent), api.finished) == (1, [1])
    assert api.raffles[7]["message_id"] == "10001"


async def test_without_channel_nothing_is_published(server, api, clock, caplog):
    api.settings["raffles_channel_id"] = None
    await refresh(api, clock)
    await winners(api, clock, [])
    assert (server.sent, api.finished) == ([], [1, 2])
    assert caplog.text.count("falta el canal en los ajustes") == 2
    # Un canal recién elegido se usa ya, sin esperar los 30 segundos de los ajustes.
    api.settings["raffles_channel_id"] = str(RAFFLES_CHANNEL)
    await refresh(api, clock)
    assert len(server.sent) == 1


async def test_a_deleted_channel_is_not_retried(server, api, clock, caplog):
    server.send_error = http_error(discord.NotFound, 404, 10003)
    await refresh(api, clock)
    assert api.finished == [1]
    assert "el canal ya no existe" in caplog.text


# Resultado


async def test_only_winners_are_mentioned(server, api, clock):
    until = (datetime.now(UTC) + timedelta(hours=24)).isoformat()
    draws = [draw(1, 100, claim_until=until), draw(2, 101, claim_until=until), draw(3, 102)]
    prize = "@everyone <@999>"
    await winners(api, clock, [1, 2], draws=draws, claim_hours=24, prize=prize)
    [sent] = server.sent
    assert sent["allowed_mentions"] == {"parse": [], "users": [100, 101]}
    assert "<@100> y <@101>" in sent["content"]
    assert button_ids(sent) == [CLAIM]


async def test_without_deadline_there_is_no_claim_button(server, api, clock):
    await winners(api, clock, [1], draws=[draw(1, 100)])
    assert button_ids(server.sent[0]) == []


async def test_no_winner_is_explained(server, api, clock):
    await winners(api, clock, [], claim_hours=24)
    [sent] = server.sent
    assert "sin ganador" in sent["content"]
    assert sent["allowed_mentions"] == {"parse": [], "users": []}
    assert button_ids(sent) == []


async def test_who_lost_the_prize_is_not_congratulated(server, api, clock):
    late = draw(1, 100, replaced_at=datetime.now(UTC).isoformat())
    await winners(api, clock, [1], draws=[late])
    assert (server.sent, api.finished) == ([], [1])


async def test_the_deadline_starts_after_announcing_and_it_is_not_repeated(server, api, clock):
    """Si la API cae justo tras publicar, se confirma después sin volver a felicitar."""
    api.refuse("/raffles/7/announced", 500)
    await winners(api, clock, [1], draws=[draw(1, 100)], claim_hours=2)
    assert (len(server.sent), api.finished) == (1, [])
    api.errors.clear()
    await clock.advance(60)
    assert (len(server.sent), api.finished) == (1, [1])
    assert api.raffle_calls == [("/raffles/7/announced", {"draw_ids": [1]})]


@pytest.mark.parametrize("status", ["drawn", "cancelled"])
async def test_a_finished_message_deleted_on_purpose_stays_deleted(server, api, clock, status):
    server.edit_error = MESSAGE_GONE
    await refresh(api, clock, status=status, **PUBLISHED)
    assert (server.sent, api.finished) == ([], [1])


# Botones


@pytest.mark.parametrize("result", list(JoinResult))
async def test_join_answers_in_private(server, api, result):
    api.raffles[7] = raffle(**PUBLISHED)
    api.join_result = result.value
    await server.press(JOIN)  # botón de antes de arrancar: el bot no lo ha visto nunca
    assert api.raffle_calls == [("/raffles/7/entries", {"member_id": "100"})]
    wait, answer = server.answers
    assert (wait["type"], wait["flags"]) == (5, EPHEMERAL)
    assert (answer["content"], answer["flags"]) == (texts.JOIN_ANSWERS[result], EPHEMERAL)


@pytest.mark.parametrize(("status", "text"), [(409, "Motivo de la API"), (500, texts.JOIN_FAILED)])
async def test_join_errors(server, api, clock, status, text):
    api.refuse("/raffles/7/entries", status)
    await server.press(JOIN)
    assert server.answers[-1]["content"] == text
    await clock.advance(10)
    assert server.edits == []


async def test_the_counter_is_updated_once_every_5_seconds(server, api, clock):
    api.raffles[7] = raffle(**PUBLISHED)
    for member_id in range(100, 130):
        await server.press(JOIN, member_id=member_id)
    await clock.advance(4)
    assert server.edits == []
    await clock.advance(1)
    [edit] = server.edits
    counter = {f["name"]: f["value"] for f in edit["embeds"][0]["fields"]}["Participantes"]
    assert counter == "30"

    await server.press(JOIN, member_id=200)
    await clock.advance(5)
    assert len(server.edits) == 2
    await clock.advance(60)
    assert len(server.edits) == 2


async def test_a_failed_counter_does_not_stop_the_next(server, api, clock, caplog):
    api.raffles[7] = raffle(**PUBLISHED)
    server.edit_error = http_error(discord.DiscordServerError, 503, 0)
    await server.press(JOIN)
    await clock.advance(5)
    assert "no se ha actualizado" in caplog.text
    server.edit_error = None
    await server.press(JOIN, member_id=101)
    await clock.advance(5)
    assert len(server.edits) == 1


@pytest.mark.parametrize(
    ("status", "text"),
    [(None, texts.CLAIMED), (409, "Motivo de la API"), (503, texts.CLAIM_FAILED)],
)
async def test_claim(server, api, status, text):
    if status:
        api.refuse("/raffles/7/claim", status)
    await server.press(CLAIM)
    assert (server.answers[-1]["content"], server.answers[-1]["flags"]) == (text, EPHEMERAL)
    if status is None:
        assert api.raffle_calls == [("/raffles/7/claim", {"member_id": "100"})]
