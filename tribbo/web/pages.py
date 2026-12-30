"""Páginas de la web."""

from datetime import UTC, datetime

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from tribbo.api.auth import CurrentMember, Discord
from tribbo.core import raffles as raffle_rules
from tribbo.core.models import Raffle
from tribbo.web import admin, admin_audit, admin_raffles, admin_stats
from tribbo.web.raffle_views import member_names
from tribbo.web.rendering import show

router = APIRouter(include_in_schema=False)
router.include_router(admin.router)
router.include_router(admin_raffles.router)
router.include_router(admin_stats.router)
router.include_router(admin_audit.router)

# Pocos, porque con la sesión iniciada cada nombre es una consulta a Discord.
RESULTS_SHOWN = 5


@router.get("/")
async def home(request: Request, member: CurrentMember) -> HTMLResponse:
    return show(request, "home.html", member)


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
async def streams(request: Request, member: CurrentMember) -> HTMLResponse:
    return show(request, "streams.html", member)


@router.get("/privacidad")
async def privacy(request: Request, member: CurrentMember) -> HTMLResponse:
    return show(request, "privacy.html", member)
