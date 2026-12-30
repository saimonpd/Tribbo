"""Panel de admins: los sorteos."""

import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tribbo.api.auth import Admin, Discord, verify_csrf
from tribbo.api.discord import DiscordError
from tribbo.core import raffles, server_settings
from tribbo.core.members import Member
from tribbo.core.models import Raffle, RaffleDraw
from tribbo.core.raffles import MAX_DESCRIPTION, MAX_PRIZE, MIN_DURATION, RaffleData, RaffleError
from tribbo.web import dates
from tribbo.web.admin import RAFFLES_PATH, SECTIONS
from tribbo.web.raffle_views import member_names
from tribbo.web.rendering import PageError, show

router = APIRouter(prefix=RAFFLES_PATH)

# Los avisos tras cada acción. Se llaman igual que el botón que la hace.
DONE = {
    "creado": "Sorteo creado",
    "editado": "Cambios guardados",
    "sacado": "Ganador sacado",
    "repetido": "Ganador repetido",
    "cancelado": "Sorteo cancelado",
}
NO_WINNER = "Sorteo cerrado sin ganador: no había nadie que pudiera ganarlo."

LABELS = {
    "prize": "Premio",
    "description": "Descripción",
    "ends_at": "Fecha y hora de fin",
    "winners": "Ganadores",
    "claim_hours": "Horas para reclamar",
}

PostOnly = [Depends(verify_csrf)]


@dataclass(frozen=True)
class RaffleForm:
    """El formulario tal como se ha escrito, para no perder nada si hay un error."""

    prize: str = ""
    description: str = ""
    ends_at: str = ""
    subs_only: str = ""
    winners: str = "1"
    claim_hours: str = ""


def read_form(
    prize: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    ends_at: Annotated[str, Form()] = "",
    subs_only: Annotated[str, Form()] = "",
    winners: Annotated[str, Form()] = "",
    claim_hours: Annotated[str, Form()] = "",
) -> RaffleForm:
    # El navegador manda los saltos de línea como dos caracteres, y el NUL no se puede guardar.
    return RaffleForm(
        prize=prize.replace("\0", ""),
        description=description.replace("\r\n", "\n").replace("\0", ""),
        ends_at=ends_at,
        subs_only=subs_only,
        winners=winners.strip(),
        claim_hours=claim_hours.strip(),
    )


Written = Annotated[RaffleForm, Depends(read_form)]


def parse(form: RaffleForm, saved_end: datetime | None) -> tuple[RaffleData | None, dict[str, str]]:
    """Los datos del sorteo, o los errores de cada campo en el orden del formulario."""
    now = datetime.now(UTC)
    errors: dict[str, str] = {}
    values: dict[str, object] = {"prize": form.prize, "description": form.description}

    # El campo no tiene segundos: sin cambios, se conserva la hora exacta que había.
    if saved_end and form.ends_at == dates.to_field(saved_end):
        values["ends_at"] = saved_end
    else:
        try:
            values["ends_at"] = dates.from_field(form.ends_at)
        except ValueError as error:
            errors["ends_at"] = str(error)

    for name, written in (("winners", form.winners), ("claim_hours", form.claim_hours)):
        if name == "claim_hours" and not written:
            values[name] = None
        elif re.fullmatch(r"-?\d{1,9}", written, re.ASCII):
            values[name] = int(written)
        else:
            errors[name] = "Escribe un número sin decimales."

    # Cada campo se prueba con los demás correctos: así las reglas dicen de cuál es cada error.
    correct = RaffleData(prize="Premio", ends_at=now + 2 * MIN_DURATION)
    for name, value in values.items():
        try:
            replace(correct, **{name: value}).validated(now)
        except RaffleError as error:
            errors[name] = str(error)

    if errors:
        return None, {name: errors[name] for name in LABELS if name in errors}
    return RaffleData(subs_only=bool(form.subs_only), **values), {}


async def channel_is_missing(request: Request) -> bool:
    async with request.app.state.sessions.begin() as session:
        return (await server_settings.get(session)).raffles_channel_id is None


def not_found() -> PageError:
    return PageError(404, "Ese sorteo no existe", "Puede que el enlace esté mal escrito.")


async def load(request: Request, raffle_id: int) -> tuple[Raffle, int, list[RaffleDraw]]:
    """El sorteo, cuánta gente participa y sus tiradas."""
    async with request.app.state.sessions() as session:
        # Un número que no cabe en la base de datos tampoco es un sorteo.
        raffle = await session.get(Raffle, raffle_id) if raffle_id < 2**63 else None
        if raffle is None:
            raise not_found()
        entries = (await raffles.count_entries(session, [raffle_id]))[raffle_id]
        return raffle, entries, await raffles.draws(session, raffle_id)


def require_status(raffle: Raffle, *allowed: str) -> None:
    if raffle.status not in allowed:
        raise PageError(409, "Este sorteo ya no admite cambios", "Vuelve al sorteo y revísalo.")


def find_draw(draws: list[RaffleDraw], draw_id: int) -> RaffleDraw:
    draw = next((d for d in draws if d.id == draw_id), None)
    if draw is None:
        raise not_found()
    if draw.replaced_at is not None:
        raise PageError(409, "Ese premio ya pasó a otra persona", "Vuelve al sorteo y revísalo.")
    return draw


def done(raffle_id: int, what: str) -> RedirectResponse:
    return RedirectResponse(f"{RAFFLES_PATH}/{raffle_id}?hecho={what}", 303)


@router.get("")
async def list_raffles(request: Request, member: Admin) -> HTMLResponse:
    async with request.app.state.sessions() as session:
        found = await raffles.recent(session)
        counts = await raffles.count_entries(session, [r.id for r in found])
    return show(
        request,
        "admin_raffles.html",
        member,
        sections=SECTIONS,
        raffles=found,
        counts=counts,
        now=datetime.now(UTC),
        no_channel=await channel_is_missing(request),
    )


async def form_page(
    request: Request,
    member: Member,
    form: RaffleForm,
    raffle_id: int | None = None,
    *,
    errors: dict[str, str] | None = None,
    failure: str = "",
) -> HTMLResponse:
    return show(
        request,
        "admin_raffle_form.html",
        member,
        status=422 if errors or failure else 200,
        sections=SECTIONS,
        form_values=form,
        raffle_id=raffle_id,
        errors=errors or {},
        failure=failure,
        labels=LABELS,
        max_prize=MAX_PRIZE,
        max_description=MAX_DESCRIPTION,
        no_channel=await channel_is_missing(request),
    )


@router.get("/nuevo")
async def new_raffle(request: Request, member: Admin) -> HTMLResponse:
    return await form_page(request, member, RaffleForm())


@router.post("/nuevo", dependencies=PostOnly)
async def create_raffle(request: Request, member: Admin, form: Written) -> Response:
    data, errors = parse(form, None)
    if data is None:
        return await form_page(request, member, form, errors=errors)
    try:
        async with request.app.state.sessions.begin() as session:
            raffle = await raffles.create(session, data, actor_id=member.id, source="web")
    except RaffleError as error:
        return await form_page(request, member, form, failure=str(error))
    return done(raffle.id, "creado")


@router.get("/{raffle_id:int}/editar")
async def edit_form(request: Request, member: Admin, raffle_id: int) -> HTMLResponse:
    raffle, _, _ = await load(request, raffle_id)
    require_status(raffle, "open")
    form = RaffleForm(
        prize=raffle.prize,
        description=raffle.description,
        ends_at=dates.to_field(raffle.ends_at),
        subs_only="on" if raffle.subs_only else "",
        winners=str(raffle.winners),
        claim_hours=str(raffle.claim_hours or ""),
    )
    return await form_page(request, member, form, raffle_id)


@router.post("/{raffle_id:int}/editar", dependencies=PostOnly)
async def edit_raffle(request: Request, member: Admin, raffle_id: int, form: Written) -> Response:
    raffle, _, _ = await load(request, raffle_id)
    require_status(raffle, "open")
    data, errors = parse(form, raffle.ends_at)
    if data is None:
        return await form_page(request, member, form, raffle_id, errors=errors)
    try:
        async with request.app.state.sessions.begin() as session:
            await raffles.edit(session, raffle_id, data, actor_id=member.id)
    except RaffleError as error:
        return await form_page(request, member, form, raffle_id, failure=str(error))
    return done(raffle_id, "editado")


async def detail_page(
    request: Request,
    member: Member,
    discord: Discord,
    raffle_id: int,
    *,
    status: int = 200,
    failure: str = "",
    notice: str = "",
) -> HTMLResponse:
    raffle, entries, draws = await load(request, raffle_id)
    winners = [d for d in draws if d.replaced_at is None]
    if notice == "sacado" and not winners:
        message = NO_WINNER
    else:
        message = DONE.get(notice, "")
    return show(
        request,
        "admin_raffle.html",
        member,
        status=status,
        sections=SECTIONS,
        raffle=raffle,
        entries=entries,
        winners=winners,
        replaced=[d for d in draws if d.replaced_at is not None],
        names=await member_names(discord, [d.member_id for d in draws]),
        now=datetime.now(UTC),
        notice=message,
        failure=failure,
        no_channel=await channel_is_missing(request),
    )


@router.get("/{raffle_id:int}")
async def read_raffle(
    request: Request, member: Admin, discord: Discord, raffle_id: int, hecho: str = ""
) -> HTMLResponse:
    return await detail_page(request, member, discord, raffle_id, notice=hecho)


def confirm_page(
    request: Request, member: Member, raffle: Raffle, action: str, **context: object
) -> HTMLResponse:
    return show(
        request,
        "admin_raffle_confirm.html",
        member,
        sections=SECTIONS,
        raffle=raffle,
        action=action,
        **context,
    )


@router.get("/{raffle_id:int}/sacar")
async def confirm_draw(request: Request, member: Admin, raffle_id: int) -> HTMLResponse:
    raffle, entries, _ = await load(request, raffle_id)
    require_status(raffle, "open")
    return confirm_page(request, member, raffle, "sacar", entries=entries)


@router.post("/{raffle_id:int}/sacar", dependencies=PostOnly)
async def draw_raffle(
    request: Request, member: Admin, discord: Discord, raffle_id: int
) -> Response:
    await load(request, raffle_id)
    try:
        await request.app.state.raffles.draw(raffle_id, actor_id=member.id, source="web")
    except RaffleError as error:
        return await detail_page(
            request, member, discord, raffle_id, status=409, failure=str(error)
        )
    return done(raffle_id, "sacado")


@router.get("/{raffle_id:int}/cancelar")
async def confirm_cancel(request: Request, member: Admin, raffle_id: int) -> HTMLResponse:
    raffle, entries, _ = await load(request, raffle_id)
    require_status(raffle, "open", "closed")
    return confirm_page(request, member, raffle, "cancelar", entries=entries)


@router.post("/{raffle_id:int}/cancelar", dependencies=PostOnly)
async def cancel_raffle(
    request: Request, member: Admin, discord: Discord, raffle_id: int
) -> Response:
    await load(request, raffle_id)
    try:
        async with request.app.state.sessions.begin() as session:
            await raffles.cancel(session, raffle_id, actor_id=member.id, source="web")
    except RaffleError as error:
        return await detail_page(
            request, member, discord, raffle_id, status=409, failure=str(error)
        )
    return done(raffle_id, "cancelado")


@router.get("/{raffle_id:int}/repetir/{draw_id:int}")
async def confirm_redraw(
    request: Request, member: Admin, discord: Discord, raffle_id: int, draw_id: int
) -> HTMLResponse:
    raffle, _, draws = await load(request, raffle_id)
    draw = find_draw(draws, draw_id)
    names = await member_names(discord, [draw.member_id])
    return confirm_page(request, member, raffle, "repetir", draw=draw, winner=names[draw.member_id])


@router.post("/{raffle_id:int}/repetir/{draw_id:int}", dependencies=PostOnly)
async def redraw(
    request: Request,
    member: Admin,
    discord: Discord,
    raffle_id: int,
    draw_id: int,
    claimed: Annotated[str, Form()] = "",
) -> Response:
    _, _, draws = await load(request, raffle_id)
    find_draw(draws, draw_id)  # la tirada tiene que ser de este sorteo
    try:
        await request.app.state.raffles.redraw(
            draw_id, actor_id=member.id, source="web", even_if_claimed=bool(claimed)
        )
    except RaffleError as error:
        return await detail_page(
            request, member, discord, raffle_id, status=409, failure=str(error)
        )
    except DiscordError:
        failure = "Discord no responde y no se ha cambiado nada. Prueba otra vez en un minuto."
        return await detail_page(request, member, discord, raffle_id, status=503, failure=failure)
    return done(raffle_id, "repetido")
