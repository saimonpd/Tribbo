"""Páginas de la web."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from tribbo.api.auth import Admin, CurrentMember
from tribbo.core.members import is_admin
from tribbo.web.rendering import render

router = APIRouter(include_in_schema=False)


@router.get("/")
async def home(request: Request, member: CurrentMember) -> HTMLResponse:
    can_manage = member is not None and is_admin(member, request.app.state.settings)
    return render(request, "home.html", member=member, can_manage=can_manage)


@router.get("/admin")
async def admin(request: Request, member: Admin) -> HTMLResponse:
    return render(request, "admin.html", member=member, can_manage=True)
