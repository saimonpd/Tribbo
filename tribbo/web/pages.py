"""Páginas de la web."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from tribbo.api.auth import Admin, CurrentMember
from tribbo.core.members import Member, is_admin
from tribbo.web.rendering import render

router = APIRouter(include_in_schema=False)


def show(request: Request, name: str, member: Member | None) -> HTMLResponse:
    can_manage = member is not None and is_admin(member, request.app.state.settings)
    return render(request, name, member=member, can_manage=can_manage)


@router.get("/")
async def home(request: Request, member: CurrentMember) -> HTMLResponse:
    return show(request, "home.html", member)


@router.get("/sorteos")
async def raffles(request: Request, member: CurrentMember) -> HTMLResponse:
    return show(request, "raffles.html", member)


@router.get("/directos")
async def streams(request: Request, member: CurrentMember) -> HTMLResponse:
    return show(request, "streams.html", member)


@router.get("/privacidad")
async def privacy(request: Request, member: CurrentMember) -> HTMLResponse:
    return show(request, "privacy.html", member)


@router.get("/admin")
async def admin(request: Request, member: Admin) -> HTMLResponse:
    return show(request, "admin.html", member)
