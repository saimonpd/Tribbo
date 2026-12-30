"""Reglas de los sorteos. Son las mismas desde Discord y desde la web."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tribbo.core import audit, bot_tasks
from tribbo.core.members import Member
from tribbo.core.models import Raffle, RaffleDraw, RaffleEntry

# Se borran con sus participantes al año de acabar.
RETENTION = timedelta(days=365)
MAX_PRIZE = 200
MAX_DESCRIPTION = 1000
MIN_DURATION = timedelta(minutes=1)
MAX_DURATION = timedelta(days=60)


class RaffleError(Exception):
    """No se puede hacer. El mensaje se enseña tal cual en Discord y en la web."""


class JoinResult(StrEnum):
    JOINED = "joined"
    ALREADY = "already"
    CLOSED = "closed"
    SUBS_ONLY = "subs_only"


@dataclass(frozen=True)
class RaffleData:
    """Lo que decide quien crea o edita un sorteo."""

    prize: str
    ends_at: datetime
    description: str = ""
    subs_only: bool = False
    winners: int = 1
    claim_hours: int | None = None

    def validated(self, now: datetime) -> dict[str, object]:
        prize, description = self.prize.strip(), self.description.strip()
        if not 1 <= len(prize) <= MAX_PRIZE:
            raise RaffleError(f"El premio debe tener entre 1 y {MAX_PRIZE} caracteres.")
        if len(description) > MAX_DESCRIPTION:
            raise RaffleError(f"La descripción no puede pasar de {MAX_DESCRIPTION} caracteres.")
        if not 1 <= self.winners <= 10:
            raise RaffleError("Puede haber entre 1 y 10 ganadores.")
        if self.claim_hours is not None and not 1 <= self.claim_hours <= 168:
            raise RaffleError("El plazo para reclamar va de 1 a 168 horas.")
        # Un minuto de margen: «60 días» no debe fallar por lo que tarda la petición.
        if not MIN_DURATION <= self.ends_at - now <= MAX_DURATION + timedelta(minutes=1):
            raise RaffleError("El sorteo debe durar entre 1 minuto y 60 días.")
        return vars(self) | {"prize": prize, "description": description}


def can_enter(member: Member | None, raffle: Raffle, sub_role_id: int) -> bool:
    """Se comprueba al participar y otra vez al sacar ganador."""
    return member is not None and (not raffle.subs_only or sub_role_id in member.role_ids)


async def find(session: AsyncSession, raffle_id: int, *, lock: bool = False) -> Raffle:
    raffle = await session.get(Raffle, raffle_id, with_for_update=lock, populate_existing=lock)
    if raffle is None:
        raise RaffleError("Ese sorteo no existe.")
    return raffle


async def recent(session: AsyncSession, *, limit: int = 50) -> list[Raffle]:
    return list(await session.scalars(select(Raffle).order_by(Raffle.id.desc()).limit(limit)))


async def count_entries(session: AsyncSession, raffle_ids: list[int]) -> dict[int, int]:
    query = (
        select(RaffleEntry.raffle_id, func.count())
        .where(RaffleEntry.raffle_id.in_(raffle_ids))
        .group_by(RaffleEntry.raffle_id)
    )
    counts = {id_: count for id_, count in await session.execute(query)}
    return {id_: counts.get(id_, 0) for id_ in raffle_ids}


async def draws(session: AsyncSession, raffle_id: int) -> list[RaffleDraw]:
    """Todas las tiradas, también las de premios que pasaron a otra persona."""
    query = select(RaffleDraw).where(RaffleDraw.raffle_id == raffle_id).order_by(RaffleDraw.id)
    return list(await session.scalars(query))


async def create(
    session: AsyncSession, data: RaffleData, *, actor_id: int, source: audit.Source
) -> Raffle:
    raffle = Raffle(**data.validated(datetime.now(UTC)), created_by=actor_id)
    session.add(raffle)
    await session.flush()
    _record(session, "raffle.create", raffle, actor_id, source)
    bot_tasks.add(session, "raffle.refresh", raffle_id=raffle.id)
    return raffle


async def edit(session: AsyncSession, raffle_id: int, data: RaffleData, *, actor_id: int) -> Raffle:
    raffle = await find(session, raffle_id, lock=True)
    _require_open(raffle)
    changes = {}
    for name, value in data.validated(datetime.now(UTC)).items():
        before = getattr(raffle, name)
        if before != value:
            setattr(raffle, name, value)
            changes[name] = {"before": _plain(before), "after": _plain(value)}
    if not changes:
        return raffle
    _record(session, "raffle.edit", raffle, actor_id, "web", changes=changes)
    bot_tasks.add(session, "raffle.refresh", raffle_id=raffle.id)
    return raffle


async def cancel(
    session: AsyncSession, raffle_id: int, *, actor_id: int, source: audit.Source
) -> None:
    raffle = await find(session, raffle_id, lock=True)
    # También los cerrados: si Discord falla, pueden quedarse un rato esperando ganador.
    if raffle.status not in {"open", "closed"}:
        raise RaffleError("Este sorteo ya ha terminado.")
    raffle.status = "cancelled"
    _record(session, "raffle.cancel", raffle, actor_id, source)
    bot_tasks.add(session, "raffle.refresh", raffle_id=raffle.id)


async def join(
    session: AsyncSession, raffle_id: int, member: Member | None, sub_role_id: int
) -> JoinResult:
    # El bloqueo evita que alguien entre justo mientras se cierra.
    raffle = await find(session, raffle_id, lock=True)
    if raffle.status != "open" or raffle.ends_at <= datetime.now(UTC):
        return JoinResult.CLOSED
    if member is None:
        raise RaffleError("Tienes que estar en el servidor de Discord para participar.")
    if not can_enter(member, raffle, sub_role_id):
        return JoinResult.SUBS_ONLY
    try:
        async with session.begin_nested():
            session.add(RaffleEntry(raffle_id=raffle_id, member_id=member.id))
    except IntegrityError:
        return JoinResult.ALREADY
    return JoinResult.JOINED


async def close(
    session: AsyncSession,
    raffle_id: int,
    *,
    actor_id: int | None,
    source: audit.Source,
    due: datetime | None = None,
) -> None:
    """Deja de admitir participantes. Falta sacar ganador.

    Con `due`, solo si ya ha llegado su hora: un admin ha podido ampliarla hace un instante.
    """
    raffle = await find(session, raffle_id, lock=True)
    _require_open(raffle)
    if due is not None and raffle.ends_at > due:
        raise RaffleError("A este sorteo le han ampliado el plazo.")
    raffle.status = "closed"
    _record(session, "raffle.close", raffle, actor_id, source)
    bot_tasks.add(session, "raffle.refresh", raffle_id=raffle.id)


async def publish_unfinished(session: AsyncSession) -> None:
    """Al elegir canal, los sorteos creados sin él también tienen que salir."""
    query = select(Raffle.id).where(Raffle.status.in_(("open", "closed")))
    for raffle_id in await session.scalars(query):
        bot_tasks.add(session, "raffle.refresh", raffle_id=raffle_id)

    # Premios con plazo que nadie sabe que ha ganado.
    query = (
        select(RaffleDraw)
        .join(Raffle, Raffle.id == RaffleDraw.raffle_id)
        .where(
            Raffle.claim_hours.is_not(None),
            RaffleDraw.claim_until.is_(None),
            RaffleDraw.claimed_at.is_(None),
            RaffleDraw.replaced_at.is_(None),
        )
        .order_by(RaffleDraw.id)
    )
    unannounced: dict[int, list[int]] = {}
    for draw in await session.scalars(query):
        unannounced.setdefault(draw.raffle_id, []).append(draw.id)
    for raffle_id, draw_ids in unannounced.items():
        bot_tasks.add(session, "raffle.refresh", raffle_id=raffle_id)
        bot_tasks.add(session, "raffle.winners", raffle_id=raffle_id, draw_ids=draw_ids)


async def announced(session: AsyncSession, raffle_id: int, draw_ids: list[int]) -> None:
    """El bot ya ha avisado a estas personas: ahora empieza su plazo para reclamar."""
    raffle = await find(session, raffle_id, lock=True)
    if raffle.claim_hours is None:
        return
    until = datetime.now(UTC) + timedelta(hours=raffle.claim_hours)
    for draw in await draws(session, raffle_id):
        if draw.id in draw_ids and draw.claim_until is None and draw.replaced_at is None:
            draw.claim_until = until
    bot_tasks.add(session, "raffle.refresh", raffle_id=raffle_id)


async def candidates(session: AsyncSession, raffle_id: int) -> list[int]:
    """Participantes que no han salido todavía en ninguna tirada."""
    drawn = select(RaffleDraw.member_id).where(RaffleDraw.raffle_id == raffle_id)
    query = select(RaffleEntry.member_id).where(
        RaffleEntry.raffle_id == raffle_id, RaffleEntry.member_id.not_in(drawn)
    )
    return list(await session.scalars(query))


async def save_winners(
    session: AsyncSession,
    raffle_id: int,
    member_ids: list[int],
    *,
    actor_id: int | None,
    source: audit.Source,
) -> None:
    """Primera tirada: guarda el resultado y avisa al bot."""
    raffle = await find(session, raffle_id, lock=True)
    if raffle.status != "closed":
        raise RaffleError("Este sorteo ya tiene resultado.")
    raffle.status = "drawn"
    await _add_draws(session, raffle, member_ids, actor_id)
    _record(session, "raffle.draw", raffle, actor_id, source, winners=_as_text(member_ids))


async def replace_winner(
    session: AsyncSession,
    draw_id: int,
    member_id: int | None,
    *,
    actor_id: int | None,
    source: audit.Source,
    even_if_claimed: bool = False,
) -> None:
    """Pasa el premio a otra persona, o a nadie si no queda quien pueda ganar.

    `even_if_claimed`: quien lo pide ya sabía que estaba reclamado.
    """
    draw = await find_draw(session, draw_id)
    if draw.replaced_at is not None:
        raise RaffleError("Ese premio ya pasó a otra persona.")
    if draw.claimed_at is not None and not even_if_claimed:
        raise RaffleError("Acaban de reclamar ese premio. Revisa el sorteo antes de repetirlo.")
    raffle = await find(session, draw.raffle_id, lock=True)
    draw.replaced_at = datetime.now(UTC)
    new = [] if member_id is None else [member_id]
    await _add_draws(session, raffle, new, actor_id)
    _record(
        session,
        "raffle.redraw",
        raffle,
        actor_id,
        source,
        replaced=str(draw.member_id),
        winners=_as_text(new),
    )


async def claim(session: AsyncSession, raffle_id: int, member_id: int) -> None:
    now = datetime.now(UTC)
    query = select(RaffleDraw).where(
        RaffleDraw.raffle_id == raffle_id,
        RaffleDraw.member_id == member_id,
        RaffleDraw.replaced_at.is_(None),
    )
    draw = await session.scalar(query.with_for_update())
    if draw is None:
        raise RaffleError("Este premio no es tuyo, así que no puedes reclamarlo.")
    if draw.claimed_at is not None:
        raise RaffleError("Ya habías reclamado este premio.")
    if draw.claim_until is not None and draw.claim_until <= now:
        raise RaffleError("El plazo para reclamar este premio ya ha terminado.")
    draw.claimed_at = now
    bot_tasks.add(session, "raffle.refresh", raffle_id=raffle_id)


async def to_draw(session: AsyncSession, now: datetime) -> list[Raffle]:
    """Los que han llegado a su hora y los cerrados a los que les falta el resultado."""
    query = select(Raffle).where(
        (Raffle.status == "closed") | ((Raffle.status == "open") & (Raffle.ends_at <= now))
    )
    return list(await session.scalars(query.order_by(Raffle.ends_at)))


async def unclaimed(session: AsyncSession, now: datetime) -> list[RaffleDraw]:
    """Premios sin reclamar a los que se les ha acabado el plazo."""
    query = select(RaffleDraw).where(
        RaffleDraw.claim_until <= now,
        RaffleDraw.claimed_at.is_(None),
        RaffleDraw.replaced_at.is_(None),
    )
    return list(await session.scalars(query))


async def delete_expired(session: AsyncSession, now: datetime | None = None) -> int:
    limit = (now or datetime.now(UTC)) - RETENTION
    old = select(Raffle.id).where(Raffle.ends_at < limit)
    for table in (RaffleEntry, RaffleDraw):
        await session.execute(delete(table).where(table.raffle_id.in_(old)))
    result = await session.execute(delete(Raffle).where(Raffle.ends_at < limit))
    return result.rowcount


async def find_draw(session: AsyncSession, draw_id: int) -> RaffleDraw:
    draw = await session.get(RaffleDraw, draw_id, with_for_update=True, populate_existing=True)
    if draw is None:
        raise RaffleError("Esa tirada no existe.")
    return draw


async def _add_draws(
    session: AsyncSession, raffle: Raffle, member_ids: list[int], actor_id: int | None
) -> None:
    # `claim_until` queda vacío hasta que el bot lo anuncie: ver `announced`.
    new = [
        RaffleDraw(
            raffle_id=raffle.id, member_id=member_id, drawn_at=datetime.now(UTC), drawn_by=actor_id
        )
        for member_id in member_ids
    ]
    session.add_all(new)
    await session.flush()
    bot_tasks.add(session, "raffle.refresh", raffle_id=raffle.id)
    bot_tasks.add(session, "raffle.winners", raffle_id=raffle.id, draw_ids=[d.id for d in new])


def _require_open(raffle: Raffle) -> None:
    if raffle.status != "open":
        raise RaffleError("Este sorteo ya no está abierto.")


def _plain(value: object) -> object:
    """Las fechas, como texto para poder guardarlas en JSON."""
    return value.astimezone(UTC).isoformat() if isinstance(value, datetime) else value


def _as_text(ids: list[int]) -> list[str]:
    return [str(id_) for id_ in ids]


def _record(
    session: AsyncSession,
    action: str,
    raffle: Raffle,
    actor_id: int | None,
    source: audit.Source,
    **details: object,
) -> None:
    details = {"raffle_id": raffle.id, "prize": raffle.prize} | details
    audit.record(session, source=source, action=action, actor_id=actor_id, details=details)
