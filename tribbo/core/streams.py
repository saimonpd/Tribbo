"""Directos: cuándo empieza y acaba cada uno, y cuándo toca avisar."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tribbo.core import bot_tasks
from tribbo.core.models import Stream

# Si se corta y vuelve antes de esto, es el mismo directo para la comunidad.
RESUME_MARGIN = timedelta(minutes=30)
# Si la API ha estado apagada, no se avisa de algo que empezó hace mucho.
LATE = timedelta(hours=1)
# Sin noticias de Twitch durante más tiempo, ya no se puede decir que siga en directo.
STALE = timedelta(minutes=10)


@dataclass(frozen=True)
class LiveStream:
    """Lo que dice Twitch ahora mismo."""

    twitch_id: str
    title: str
    game: str
    started_at: datetime


async def current(session: AsyncSession) -> Stream | None:
    query = select(Stream).where(Stream.ended_at.is_(None)).order_by(Stream.id.desc()).limit(1)
    return await session.scalar(query)


async def live_now(session: AsyncSession, now: datetime) -> Stream | None:
    """Para enseñarlo en la web: el directo en marcha del que se sabe hace poco."""
    stream = await current(session)
    return stream if stream is not None and now - stream.last_seen_at < STALE else None


async def update(session: AsyncSession, live: LiveStream | None, now: datetime) -> None:
    """Pone al día lo guardado con lo que dice Twitch y avisa al bot si toca."""
    stream = await current(session)
    if stream is not None and (live is None or stream.twitch_id != live.twitch_id):
        # Acabó en algún momento desde la última vez que se vio.
        stream.ended_at = stream.last_seen_at
        await session.flush()
        stream = None
    if live is None:
        return
    if stream is None:
        stream = await _start(session, live, now)
    stream.title, stream.game, stream.last_seen_at = live.title, live.game, now


async def _start(session: AsyncSession, live: LiveStream, now: datetime) -> Stream:
    known = await session.scalar(select(Stream).where(Stream.twitch_id == live.twitch_id))
    if known is not None:  # Twitch dejó de darlo un momento, pero no se había cortado
        known.ended_at = None
        return known

    last_end = await session.scalar(select(Stream.ended_at).order_by(Stream.id.desc()).limit(1))
    resumed = last_end is not None and live.started_at - last_end < RESUME_MARGIN
    stream = Stream(
        twitch_id=live.twitch_id,
        title=live.title,
        game=live.game,
        started_at=live.started_at,
        last_seen_at=now,
        is_resumed=resumed,
    )
    session.add(stream)
    if not resumed and now - live.started_at < LATE:
        stream.announced_at = now
        await session.flush()
        bot_tasks.add(session, "stream.live", stream_id=stream.id, title=live.title, game=live.game)
    return stream
