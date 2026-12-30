"""Páginas de la web."""

import asyncio
import logging
from datetime import UTC, datetime
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from tribbo.api.auth import CurrentMember, Discord
from tribbo.core import raffles as raffle_rules
from tribbo.core import streams as stream_rules
from tribbo.core.members import Member
from tribbo.core.models import Raffle, Stream
from tribbo.web import admin, admin_audit, admin_raffles, admin_stats
from tribbo.web.raffle_views import member_names
from tribbo.web.rendering import show

logger = logging.getLogger(__name__)

router = APIRouter(include_in_schema=False)
router.include_router(admin.router)
router.include_router(admin_raffles.router)
router.include_router(admin_stats.router)
router.include_router(admin_audit.router)

# Pocos, porque con la sesión iniciada cada nombre es una consulta a Discord.
RESULTS_SHOWN = 5
# Lo que se espera a la base de datos para saber si hay directo antes de enseñar la página sin él.
LIVE_SECONDS = 3


async def live_stream(request: Request) -> Stream | None:
    """El directo en marcha. Es un añadido: ningún fallo al leerlo debe tirar la página."""
    try:
        async with asyncio.timeout(LIVE_SECONDS), request.app.state.sessions() as session:
            return await stream_rules.live_now(session, datetime.now(UTC))
    except Exception as error:  # solo el tipo: el mensaje puede llevar datos de la conexión
        logger.error("No se sabe si hay directo (%s)", type(error).__name__)
        return None


def player_url(request: Request) -> str | None:
    """La dirección del reproductor, o `None` si Twitch no lo dejaría cargar aquí."""
    host = request.url.hostname
    if request.url.scheme != "https" and host != "localhost":
        return None
    channel = request.app.state.settings.twitch_channel
    query = urlencode({"channel": channel, "parent": host, "autoplay": "false"})
    return f"https://player.twitch.tv/?{query}"


async def show_live(request: Request, name: str, member: Member | None, ver: str) -> HTMLResponse:
    """Una página con el directo, si lo hay. El reproductor solo se carga si se pide."""
    return show(
        request,
        name,
        member,
        stream=await live_stream(request),
        player=player_url(request),
        # Solo si ha pulsado en nuestra página: un enlace de fuera cargaría las cookies de Twitch.
        # Los navegadores antiguos no mandan esta cabecera.
        watching=ver == "1"
        and request.headers.get("sec-fetch-site", "same-origin") == "same-origin",
    )


@router.get("/")
async def home(request: Request, member: CurrentMember, ver: str = "") -> HTMLResponse:
    return await show_live(request, "home.html", member, ver)


@router.get("/sorteos")
async def raffles(request: Request, member: CurrentMember, discord: Discord) -> HTMLResponse:
    async with request.app.state.sessions() as session:
        current = list(
            await session.scalars(
                select(Raffle)
                .where(Raffle.status.in_(("open", "closed")))
                .order_by(Raffle.ends_at, Raffle.id)
            )
        )
        results = list(
            await session.scalars(
                select(Raffle)
                .where(Raffle.status == "drawn")
                .order_by(Raffle.ends_at.desc(), Raffle.id.desc())
                .limit(RESULTS_SHOWN)
            )
        )
        counts = await raffle_rules.count_entries(session, [r.id for r in current + results])
        winners = {}
        if member:  # sin sesión no se enseña quién ha ganado
            for raffle in results:
                draws = await raffle_rules.draws(session, raffle.id)
                winners[raffle.id] = [d.member_id for d in draws if d.replaced_at is None]

    names = await member_names(discord, [i for ids in winners.values() for i in ids])
    return show(
        request,
        "raffles.html",
        member,
        current=current,
        results=results,
        counts=counts,
        winners={key: [names[i] for i in ids] for key, ids in winners.items()},
        now=datetime.now(UTC),
    )


@router.get("/directos")
async def streams(request: Request, member: CurrentMember, ver: str = "") -> HTMLResponse:
    return await show_live(request, "streams.html", member, ver)


@router.get("/privacidad")
async def privacy(request: Request, member: CurrentMember) -> HTMLResponse:
    return show(request, "privacy.html", member)
