"""Sorteos: une las reglas, la base de datos y los roles de Discord."""

import asyncio
import logging
import secrets
from collections.abc import Awaitable
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tribbo.api.discord import DiscordClient, DiscordError, RateLimitedError
from tribbo.core import audit, raffles
from tribbo.core.config import Settings
from tribbo.core.members import Member
from tribbo.core.models import Raffle
from tribbo.core.raffles import JoinResult, RaffleError

logger = logging.getLogger(__name__)

CHECK_SECONDS = 15
# Veces que una tirada espera a Discord antes de dejarlo para el siguiente intento.
MAX_WAITS = 10
MAX_WAIT_SECONDS = 30


class RaffleService:
    def __init__(
        self,
        settings: Settings,
        sessions: async_sessionmaker[AsyncSession],
        discord: DiscordClient,
    ) -> None:
        self._settings = settings
        self._sessions = sessions
        self._discord = discord
        # Un solo proceso saca ganadores: así no coinciden la tirada automática y la manual.
        self._drawing = asyncio.Lock()

    async def join(self, raffle_id: int, member_id: int) -> JoinResult:
        member = await self._discord.get_member(member_id)
        async with self._sessions.begin() as session:
            role = self._settings.discord_sub_role_id
            return await raffles.join(session, raffle_id, member, role)

    async def draw(self, raffle_id: int, *, actor_id: int, source: audit.Source) -> None:
        """Cierra el sorteo y saca los ganadores.

        Si Discord falla a mitad, se queda cerrado y `run` lo intenta de nuevo.
        """
        async with self._drawing:
            async with self._sessions.begin() as session:
                await raffles.close(session, raffle_id, actor_id=actor_id, source=source)
            try:
                await self._finish(raffle_id, actor_id, source)
            except DiscordError:
                raise RaffleError(
                    "Discord no responde. El sorteo queda cerrado y habrá ganador cuando vuelva."
                ) from None

    async def redraw(
        self, draw_id: int, *, actor_id: int, source: audit.Source, even_if_claimed: bool = False
    ) -> None:
        """Quien lo pide no puede salir: si no, un moderador repetiría hasta que le tocara."""
        async with self._drawing:
            async with self._sessions() as session:
                draw = await raffles.find_draw(session, draw_id)
                raffle = await raffles.find(session, draw.raffle_id)
            winners = await self._choose(raffle, 1, excluded=actor_id)
            if not winners:
                raise RaffleError("No queda nadie más que pueda ganar este sorteo.")
            async with self._sessions.begin() as session:
                await raffles.replace_winner(
                    session,
                    draw_id,
                    winners[0],
                    actor_id=actor_id,
                    source=source,
                    even_if_claimed=even_if_claimed,
                )

    async def run(self) -> None:
        """Saca ganadores a su hora y pasa los premios sin reclamar."""
        while True:
            try:
                await self.check(datetime.now(UTC))
            except Exception as error:  # solo el tipo: el mensaje puede llevar datos privados
                logger.error("Fallo al revisar los sorteos (%s)", type(error).__name__)
            await asyncio.sleep(CHECK_SECONDS)

    async def check(self, now: datetime) -> None:
        async with self._drawing:
            async with self._sessions() as session:
                pending = await raffles.to_draw(session, now)
                expired = await raffles.unclaimed(session, now)
            for raffle in pending:
                await self._try(self._draw_on_time(raffle, now))
            for draw in expired:
                await self._try(self._pass_on(draw.id, draw.raffle_id))

    async def _try(self, work: Awaitable[None]) -> None:
        """Un sorteo con problemas no debe parar los demás."""
        try:
            await work
        except (RaffleError, DiscordError) as error:
            logger.warning("Un sorteo queda para el próximo intento: %s", error)
        except Exception as error:  # solo el tipo: el mensaje puede llevar datos privados
            logger.error("Fallo inesperado en un sorteo (%s)", type(error).__name__)

    async def _draw_on_time(self, raffle: Raffle, now: datetime) -> None:
        if raffle.status == "open":
            async with self._sessions.begin() as session:
                await raffles.close(session, raffle.id, actor_id=None, source="web", due=now)
        await self._finish(raffle.id, None, "web")

    async def _pass_on(self, draw_id: int, raffle_id: int) -> None:
        async with self._sessions() as session:
            raffle = await raffles.find(session, raffle_id)
        winners = await self._choose(raffle, 1)
        async with self._sessions.begin() as session:
            new = winners[0] if winners else None
            await raffles.replace_winner(session, draw_id, new, actor_id=None, source="web")

    async def _finish(self, raffle_id: int, actor_id: int | None, source: audit.Source) -> None:
        async with self._sessions() as session:
            raffle = await raffles.find(session, raffle_id)
        winners = await self._choose(raffle, raffle.winners)
        async with self._sessions.begin() as session:
            await raffles.save_winners(
                session, raffle_id, winners, actor_id=actor_id, source=source
            )

    async def _choose(
        self, raffle: Raffle, count: int, *, excluded: int | None = None
    ) -> list[int]:
        """Elige al azar entre quienes siguen cumpliendo los requisitos."""
        async with self._sessions() as session:
            found = await raffles.candidates(session, raffle.id)
        remaining = [member_id for member_id in found if member_id != excluded]
        winners: list[int] = []
        while remaining and len(winners) < count:
            member_id = remaining.pop(secrets.randbelow(len(remaining)))
            member = await self._ask_patiently(member_id)
            if raffles.can_enter(member, raffle, self._settings.discord_sub_role_id):
                winners.append(member_id)
        return winners

    async def _ask_patiently(self, member_id: int) -> Member | None:
        """Con mucha gente, Discord pide pausas: se espera en vez de empezar la tirada de cero."""
        for _ in range(MAX_WAITS):
            try:
                return await self._discord.get_member(member_id, fresh=True)
            except RateLimitedError as error:
                if error.seconds > MAX_WAIT_SECONDS:
                    raise
                await asyncio.sleep(error.seconds)
        raise DiscordError("demasiadas esperas seguidas")
