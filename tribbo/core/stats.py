"""Números del panel. Solo hay datos desde que se encendió el bot."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from tribbo.core.models import DailyStats, MemberEvent, Raffle, RaffleEntry, Stream

MADRID = ZoneInfo("Europe/Madrid")
RETENTION_DAYS = 7


@dataclass(frozen=True)
class Retention:
    """De quienes entraron, cuántas personas seguían a los 7 días."""

    joined: int
    stayed: int

    @property
    def percent(self) -> int | None:
        return round(100 * self.stayed / self.joined) if self.joined else None


@dataclass(frozen=True)
class Summary:
    """Resumen de los últimos `days` días."""

    days: int
    history: list[DailyStats]  # un punto por día, del más antiguo al más reciente
    joins: int
    leaves: int
    retention: Retention
    raffles: int
    raffle_people: int
    streams: int
    stream_hours: float

    @property
    def latest(self) -> DailyStats | None:
        return self.history[-1] if self.history else None


async def save_today(session: AsyncSession, *, members: int, alerts: int, now: datetime) -> None:
    today = now.astimezone(MADRID).date()
    await session.merge(DailyStats(day=today, members=members, alerts=alerts))


async def summary(session: AsyncSession, now: datetime, days: int = 30) -> Summary:
    since = now - timedelta(days=days)
    events = await session.execute(
        select(MemberEvent.kind, func.count())
        .where(MemberEvent.occurred_at >= since)
        .group_by(MemberEvent.kind)
    )
    counts = {kind: count for kind, count in events}
    raffles, people = (
        await session.execute(
            select(func.count(Raffle.id.distinct()), func.count(RaffleEntry.member_id.distinct()))
            .select_from(Raffle)
            .outerjoin(RaffleEntry, RaffleEntry.raffle_id == Raffle.id)
            .where(Raffle.created_at >= since, Raffle.status != "cancelled")
        )
    ).one()
    streams = list(await session.scalars(select(Stream).where(Stream.started_at >= since)))
    seconds = sum((s.last_seen_at - s.started_at).total_seconds() for s in streams)
    return Summary(
        days=days,
        history=await _history(session, since.astimezone(MADRID).date()),
        joins=counts.get("join", 0),
        leaves=counts.get("leave", 0),
        retention=await _retention(session, now, days),
        raffles=raffles,
        raffle_people=people,
        # La continuación de un directo cortado no cuenta como otro.
        streams=sum(1 for s in streams if s.announced_at is not None),
        stream_hours=round(seconds / 3600, 1),
    )


async def _history(session: AsyncSession, since: date) -> list[DailyStats]:
    query = select(DailyStats).where(DailyStats.day >= since).order_by(DailyStats.day)
    return list(await session.scalars(query))


async def _retention(session: AsyncSession, now: datetime, days: int) -> Retention:
    """Mira a quienes entraron hace más de 7 días: del resto aún no se puede saber."""
    until = now - timedelta(days=RETENTION_DAYS)
    join, leave = aliased(MemberEvent), aliased(MemberEvent)
    rows = await session.execute(
        select(join.member_id, join.occurred_at, func.min(leave.occurred_at))
        .outerjoin(
            leave,
            (leave.member_id == join.member_id)
            & (leave.kind == "leave")
            & (leave.occurred_at > join.occurred_at),
        )
        .where(
            join.kind == "join",
            join.occurred_at >= until - timedelta(days=days),
            join.occurred_at < until,
        )
        .group_by(join.id, join.member_id, join.occurred_at)
        .order_by(join.occurred_at)
    )
    # Cuenta la última entrada de cada persona: salir y volver no la cuenta dos veces.
    stayed: dict[int, bool] = {}
    for member_id, joined_at, left_at in rows:
        limit = joined_at + timedelta(days=RETENTION_DAYS)
        stayed[member_id] = left_at is None or left_at >= limit
    return Retention(joined=len(stayed), stayed=sum(stayed.values()))
