"""Páginas de la web."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from tribbo.api.auth import CurrentMember
from tribbo.web import admin
from tribbo.web.rendering import show

router = APIRouter(include_in_schema=False)
router.include_router(admin.router)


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
