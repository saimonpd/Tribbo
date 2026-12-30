"""Hace en Discord las tareas que la API deja pendientes, como publicar un sorteo."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from typing import TYPE_CHECKING, Any

import aiohttp
import discord
from discord.ext import commands

from tribbo.bot.api import ApiError
from tribbo.bot.raffle_data import BotTask

if TYPE_CHECKING:
    from tribbo.bot.client import TribboBot

logger = logging.getLogger(__name__)

POLL_SECONDS = 3
# Si Discord o la API fallan se insiste cada vez menos. La API retira la tarea al cabo de un día.
RETRY_WAITS = (3, 10, 30, 60, 300)
SHUTDOWN_SECONDS = 5

type TaskHandler = Callable[[dict[str, Any]], Awaitable[None]]


class Tasks(commands.Cog):
    """Cada tipo de tarea tiene su función. Repetirla no debe hacer daño: puede llegar dos veces."""

    def __init__(self, bot: "TribboBot", handlers: Mapping[str, TaskHandler]) -> None:
        self.bot = bot
        self._handlers = handlers
        self._worker: asyncio.Task[None] | None = None
        self._busy = asyncio.Lock()
        self._api_failing = False
        self._unknown: set[str] = set()
        # Hechas, pero la API aún no lo sabe. Repetirlas duplicaría mensajes.
        self._unreported: set[int] = set()
        # Fallos de cada tarea y a partir de cuándo se vuelve a intentar.
        self._failed: dict[int, tuple[int, float]] = {}

    async def cog_load(self) -> None:
        self._worker = asyncio.create_task(self._run())

    async def cog_unload(self) -> None:
        # Cortar una tarea a medias podría repetir un mensaje al volver a arrancar.
        with suppress(TimeoutError):
            async with asyncio.timeout(SHUTDOWN_SECONDS):
                await self._busy.acquire()
        if self._worker:
            self._worker.cancel()

    async def _run(self) -> None:
        await self.bot.wait_until_ready()
        while True:
            async with self._busy:
                await self._check()
            await asyncio.sleep(POLL_SECONDS)

    async def _check(self) -> None:
        try:
            tasks = await self.bot.api.get_tasks()
        except ApiError as error:
            if not self._api_failing:  # una vez, no cada 3 segundos
                logger.warning("No se pueden pedir las tareas: %s", error)
            self._api_failing = True
            return
        if self._api_failing:
            logger.info("La API vuelve a dar las tareas")
            self._api_failing = False

        pending = {task.id for task in tasks}
        self._unreported &= pending
        self._failed = {id_: failure for id_, failure in self._failed.items() if id_ in pending}
        for task in tasks:
            if task.id in self._unreported or await self._do(task):
                await self._report(task)

    async def _do(self, task: BotTask) -> bool:
        """Hace la tarea. Devuelve `False` si tiene que seguir pendiente."""
        handler = self._handlers.get(task.kind)
        if handler is None:
            if task.kind not in self._unknown:
                self._unknown.add(task.kind)
                logger.warning("Tareas «%s» sin hacer: este bot no las conoce", task.kind)
            return False
        failures, retry_at = self._failed.get(task.id, (0, 0.0))
        if failures and time.monotonic() < retry_at:
            return False

        try:
            # Cuándo se creó, para no hacer tarde lo que ya no tiene sentido.
            await handler(task.payload | {"created_at": task.created_at})
        except Exception as error:
            if is_temporary(error):
                wait = RETRY_WAITS[min(failures, len(RETRY_WAITS) - 1)]
                self._failed[task.id] = (failures + 1, time.monotonic() + wait)
                logger.warning(
                    "Tarea %s (%s) en espera %s s: %s", task.id, task.kind, wait, explain(error)
                )
                return False
            if isinstance(error, ApiError | discord.HTTPException):
                logger.error("Tarea %s (%s) descartada: %s", task.id, task.kind, explain(error))
            else:
                logger.exception("Tarea %s (%s) descartada", task.id, task.kind)
        return True

    async def _report(self, task: BotTask) -> None:
        self._unreported.add(task.id)
        try:
            await self.bot.api.finish_task(task.id)
        except ApiError as error:
            logger.warning("Tarea %s hecha, pero la API no lo sabe aún: %s", task.id, error)
        else:
            self._unreported.discard(task.id)


def is_temporary(error: Exception) -> bool:
    """Indica si Discord o la API están caídos y tiene sentido volver a intentarlo."""
    if isinstance(error, ApiError):
        return not error.rejected
    if isinstance(error, discord.HTTPException):
        return error.status == 429 or error.status >= 500
    return isinstance(error, aiohttp.ClientError | OSError)  # OSError incluye TimeoutError


def explain(error: Exception) -> str:
    """Motivo para el log, sin datos privados."""
    if isinstance(error, ApiError):
        return f"API: {error}"
    if isinstance(error, discord.Forbidden):
        return f"al bot le falta un permiso en el canal (código {error.code})"
    if isinstance(error, discord.NotFound):
        return f"el canal ya no existe (código {error.code})"
    if isinstance(error, discord.HTTPException):
        return f"Discord responde {error.status} (código {error.code})"
    return type(error).__name__
