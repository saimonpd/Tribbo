"""Tareas que la API deja al bot: orden, fallos y repeticiones."""

import asyncio
import logging

import aiohttp
import discord
import pytest
from fakes import http_error, settle

from tribbo.bot.api import ApiError
from tribbo.bot.tasks import POLL_SECONDS, Tasks


@pytest.fixture
async def work(server):
    """Cambia los sorteos por dos tareas de mentira: `ok` y `rota`, que falla con `errors`."""
    cog = server.bot.get_cog("Tasks")
    done, errors = [], []

    async def ok(payload):
        done.append(payload["n"])

    async def broken(payload):
        if errors:
            raise errors[0]
        done.append(payload["n"])

    cog._handlers = {"ok": ok, "rota": broken}
    return done, errors


async def test_tasks_are_done_in_order_every_3_seconds(api, clock, work):
    done, _ = work
    api.add_task("ok", n=1)
    api.add_task("ok", n=2)
    await clock.advance(POLL_SECONDS)
    assert (done, api.finished) == ([1, 2], [1, 2])
    api.add_task("ok", n=3)
    await clock.advance(POLL_SECONDS - 1)
    assert done == [1, 2]
    await clock.advance(1)
    assert (done, api.finished) == ([1, 2, 3], [1, 2, 3])


@pytest.mark.parametrize(
    "error",
    [
        http_error(discord.DiscordServerError, 503, 0),
        http_error(discord.HTTPException, 429, 0),
        aiohttp.ClientConnectionError("dato privado"),
        TimeoutError("dato privado"),
        ApiError("sin respuesta"),
    ],
)
async def test_outages_are_retried_less_and_less(api, clock, work, caplog, error):
    done, errors = work
    errors.append(error)
    api.add_task("rota", n=1)
    api.add_task("ok", n=2)
    await clock.advance(1000)
    assert (done, api.finished) == ([2], [2])  # no bloquea a las demás
    assert caplog.text.count("Tarea 1 (rota) en espera") < 10
    assert "privado" not in caplog.text

    errors.clear()
    await clock.advance(303)
    assert (done, api.finished) == ([2, 1], [2, 1])


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (http_error(discord.Forbidden, 403, 50001), "falta un permiso"),
        (http_error(discord.NotFound, 404, 10003), "ya no existe"),
        (http_error(discord.HTTPException, 400, 50035), "Discord responde 400"),
        (ApiError("respuesta 409", rejected=True), "respuesta 409"),
        (KeyError("raffle_id"), "KeyError"),
    ],
)
async def test_what_cannot_be_fixed_is_not_repeated(api, clock, work, caplog, error, text):
    done, errors = work
    errors.append(error)
    api.add_task("rota", n=1)
    api.add_task("ok", n=2)
    await clock.advance(60)
    assert (done, api.finished) == ([2], [1, 2])
    assert caplog.text.count("Tarea 1 (rota) descartada") == 1
    assert text in caplog.text


async def test_unknown_tasks_stay_pending_with_a_single_warning(api, clock, work, caplog):
    done, _ = work
    api.add_task("futura", n=1)
    api.add_task("futura", n=2)
    api.add_task("ok", n=3)
    await clock.advance(60)
    assert (done, api.finished) == ([3], [3])
    assert caplog.text.count("«futura»") == 1


async def test_a_done_task_is_not_repeated_if_the_api_does_not_know(api, clock, work):
    done, _ = work
    task_id = api.add_task("ok", n=1)
    api.refuse(f"/tasks/{task_id}/done", 500)
    await clock.advance(30)
    assert (done, api.finished) == ([1], [])
    api.errors.clear()
    await clock.advance(POLL_SECONDS)
    assert (done, api.finished) == ([1], [1])


async def test_api_down_is_logged_once(api, clock, work, caplog):
    caplog.set_level(logging.INFO, "tribbo")
    done, _ = work
    api.down = True
    await clock.advance(60)
    assert caplog.text.count("No se pueden pedir las tareas") == 1
    api.down = False
    api.add_task("ok", n=1)
    await clock.advance(POLL_SECONDS)
    assert done == [1]
    assert "vuelve a dar las tareas" in caplog.text


async def test_shutting_down_lets_the_current_task_finish(server, api, clock):
    started, go = asyncio.Event(), asyncio.Event()

    async def slow(_payload):
        started.set()
        await go.wait()

    server.bot.get_cog("Tasks")._handlers = {"lenta": slow}
    task_id = api.add_task("lenta")
    await clock.advance(POLL_SECONDS)
    assert started.is_set()
    closing = asyncio.create_task(server.bot.close())
    await settle()
    assert not closing.done()
    go.set()
    await closing
    assert api.finished == [task_id]


async def test_every_task_is_registered(server):
    tasks: Tasks = server.bot.get_cog("Tasks")
    assert set(tasks._handlers) == {"raffle.refresh", "raffle.winners", "stream.live"}
