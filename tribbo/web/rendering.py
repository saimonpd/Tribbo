"""Plantillas y páginas de aviso."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from tribbo.core.members import Member, is_admin
from tribbo.web import dates

FOLDER = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=FOLDER / "templates")
templates.env.filters.update(fecha=dates.readable, iso=dates.machine)


@dataclass(eq=False)
class PageError(Exception):
    """Corta la petición y enseña una página que explica qué pasa y qué hacer."""

    status: int
    title: str
    text: str
    can_login: bool = False


def render(request: Request, name: str, status: int = 200, **context: Any) -> HTMLResponse:
    # Un fallo muy temprano puede llegar aquí antes de que exista la sesión.
    session = request.scope.get("session") or {}
    context["logged_in"] = "user_id" in session
    context["csrf"] = session.get("csrf", "")
    context["channel"] = request.app.state.settings.twitch_channel
    return templates.TemplateResponse(request, name, context, status_code=status)


def show(
    request: Request, name: str, member: Member | None, status: int = 200, **context: Any
) -> HTMLResponse:
    """Una página para quien la pide, haya entrado o no."""
    can_manage = member is not None and is_admin(member, request.app.state.settings)
    return render(request, name, status, member=member, can_manage=can_manage, **context)


async def show_page_error(request: Request, error: PageError) -> HTMLResponse:
    return render(request, "message.html", error.status, error=error)
