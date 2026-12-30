"""Login con Discord, sesión y permisos."""

import secrets
import time
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse

from tribbo.api.discord import DiscordClient
from tribbo.core.members import Member, is_admin
from tribbo.web.rendering import PageError

router = APIRouter(prefix="/auth", include_in_schema=False)

SESSION_SECONDS = 7 * 24 * 60 * 60


def login_expired() -> PageError:
    return PageError(
        400, "No hemos podido terminar de entrar", "Ha caducado o se ha quedado a medias.", True
    )


def get_discord(request: Request) -> DiscordClient:
    return request.app.state.discord


Discord = Annotated[DiscordClient, Depends(get_discord)]


async def current_member(request: Request, discord: Discord) -> Member | None:
    """Quién ha entrado. Se consulta en Discord: la cookie solo guarda el ID."""
    user_id = request.session.get("user_id")
    if user_id is None:
        return None
    # La cookie se vuelve a firmar con cada cambio: sin esto, una copia se renovaría sin fin.
    if time.time() - request.session.get("since", 0) > SESSION_SECONDS:
        request.session.clear()
        return None
    member = await discord.get_member(int(user_id))
    if member is None:  # ha salido del servidor
        request.session.clear()
    return member


CurrentMember = Annotated[Member | None, Depends(current_member)]


async def require_admin(request: Request, member: CurrentMember) -> Member:
    if member is None:
        raise PageError(401, "Entra para ver esta página", "Necesitas tu cuenta de Discord.", True)
    if not is_admin(member, request.app.state.settings):
        raise PageError(
            403,
            "Esta página es solo para admins",
            "Si crees que deberías tener acceso, pídelo a quien lleva el servidor.",
        )
    return member


Admin = Annotated[Member, Depends(require_admin)]


async def verify_csrf(request: Request, csrf: Annotated[str, Form()] = "") -> None:
    """Obligatorio en toda acción que cambie algo desde la web."""
    expected = request.session.get("csrf", "")
    if not expected or not secrets.compare_digest(expected.encode(), csrf.encode()):
        raise PageError(
            403, "No hemos podido hacer ese cambio", "Vuelve atrás, recarga y prueba otra vez."
        )


@router.get("/discord/login")
async def login(request: Request, discord: Discord) -> RedirectResponse:
    # 127.0.0.1 y localhost no comparten cookies: hay que empezar donde Discord nos devolverá.
    callback = urlsplit(request.app.state.settings.discord_redirect_uri)
    if request.url.hostname != callback.hostname:
        return RedirectResponse(f"{callback.scheme}://{callback.netloc}{request.url.path}", 303)

    state = secrets.token_urlsafe(32)
    request.session["state"] = state
    return RedirectResponse(discord.authorize_url(state), 303)


@router.get("/discord/callback")
async def callback(
    request: Request, discord: Discord, code: str = "", state: str = "", error: str = ""
) -> RedirectResponse:
    expected = request.session.pop("state", "")
    if not expected or not secrets.compare_digest(expected.encode(), state.encode()):
        raise login_expired()
    if error == "access_denied":  # ha pulsado «Cancelar» en Discord
        return RedirectResponse("/", 303)
    user_id = await discord.identify(code) if code else None
    if user_id is None:
        raise login_expired()

    if await discord.get_member(user_id, fresh=True) is None:
        raise PageError(
            403,
            "Todavía no estás en el servidor",
            "Únete al servidor de Discord con esta misma cuenta y vuelve a entrar.",
            True,
        )
    request.session.clear()
    request.session["user_id"] = str(user_id)
    request.session["since"] = int(time.time())
    request.session["csrf"] = secrets.token_urlsafe(32)
    return RedirectResponse("/", 303)


@router.post("/logout", dependencies=[Depends(verify_csrf)])
async def logout(request: Request) -> RedirectResponse:
    request.session.clear()
    return RedirectResponse("/", 303)
