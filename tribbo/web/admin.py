"""Panel de admins: la entrada y los ajustes del servidor."""

import asyncio
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from tribbo.api.auth import Admin, Discord, verify_csrf
from tribbo.api.internal import Transaction
from tribbo.core import server_settings
from tribbo.core.members import Member
from tribbo.core.server_settings import MAX_WELCOME, Changes
from tribbo.web.rendering import show

router = APIRouter(prefix="/admin")

SETTINGS_PATH = "/admin/ajustes"
RAFFLES_PATH = "/admin/sorteos"
STATS_PATH = "/admin/estadisticas"
AUDIT_PATH = "/admin/auditoria"


@dataclass(frozen=True)
class Section:
    path: str
    name: str
    description: str


# Cada apartado nuevo del panel se añade aquí: sale en la entrada y en su menú.
SECTIONS = (
    Section(RAFFLES_PATH, "Sorteos", "Crear sorteos, sacar ganadores y ver cómo van."),
    Section(STATS_PATH, "Estadísticas", "Cuánta gente hay, quién se queda y cuánto se participa."),
    Section(AUDIT_PATH, "Auditoría", "Quién ha hecho qué en el servidor y en la web."),
    Section(SETTINGS_PATH, "Ajustes", "La bienvenida y los canales de sorteos y directos."),
)


@dataclass(frozen=True)
class Select:
    """Una lista desplegable de canales o de roles de Discord."""

    name: str
    label: str
    help: str
    empty: str
    options: dict[str, str]  # ID como texto y nombre visible
    value: str
    error: str
    missing: str  # aviso si lo guardado ya no está en Discord


@dataclass(frozen=True)
class SelectSpec:
    name: str
    label: str
    help: str
    empty: str
    is_role: bool = False


SELECTS = (
    SelectSpec(
        "welcome_channel_id",
        "Canal de bienvenida",
        "Aquí saludamos a quien llega.",
        "No saludar",
    ),
    SelectSpec(
        "welcome_role_id",
        "Rol de bienvenida",
        "Se le da a quien llega. Solo salen los roles que el bot puede dar.",
        "Sin rol",
        is_role=True,
    ),
    SelectSpec(
        "raffles_channel_id",
        "Canal de sorteos",
        "Aquí se anunciarán los sorteos.",
        "Sin canal todavía",
    ),
    SelectSpec(
        "streams_channel_id",
        "Canal de directos",
        "Aquí se avisará cuando empiece un directo.",
        "Sin canal todavía",
    ),
)


@router.get("")
async def panel(request: Request, member: Admin) -> HTMLResponse:
    return show(request, "admin.html", member, sections=SECTIONS)


@router.get("/ajustes")
async def read_settings(
    request: Request, member: Admin, discord: Discord, session: Transaction
) -> HTMLResponse:
    options = await discord_options(discord)
    saved = await saved_values(session)
    saved_notice = "guardado" in request.query_params
    return settings_page(request, member, options, saved, saved, saved_notice=saved_notice)


@router.post("/ajustes", dependencies=[Depends(verify_csrf)])
async def save_settings(
    request: Request,
    member: Admin,
    discord: Discord,
    session: Transaction,
    welcome_channel_id: Annotated[str, Form()] = "",
    welcome_role_id: Annotated[str, Form()] = "",
    welcome_message: Annotated[str, Form()] = "",
    raffles_channel_id: Annotated[str, Form()] = "",
    streams_channel_id: Annotated[str, Form()] = "",
) -> Response:
    values = {
        "welcome_channel_id": welcome_channel_id,
        "welcome_role_id": welcome_role_id,
        # El navegador manda los saltos de línea como dos caracteres, y el NUL no se puede guardar.
        "welcome_message": welcome_message.replace("\r\n", "\n").replace("\0", ""),
        "raffles_channel_id": raffles_channel_id,
        "streams_channel_id": streams_channel_id,
    }
    options = await discord_options(discord)
    errors = validate(values, options)
    if errors:
        saved = await saved_values(session)
        return settings_page(request, member, options, values, saved, errors=errors)

    ids = {spec.name: int(values[spec.name]) if values[spec.name] else None for spec in SELECTS}
    changes = Changes(welcome_message=values["welcome_message"], **ids)
    await server_settings.update(session, changes, actor_id=member.id)
    return RedirectResponse(f"{SETTINGS_PATH}?guardado=1", 303)


async def discord_options(discord: Discord) -> dict[str, dict[str, str]]:
    """Lo que se puede elegir en cada lista, según Discord ahora mismo."""
    found = await asyncio.gather(discord.get_channels(), discord.get_assignable_roles())
    channels = {str(channel.id): f"#{channel.name}" for channel in found[0]}
    roles = {str(role.id): role.name for role in found[1]}
    return {spec.name: roles if spec.is_role else channels for spec in SELECTS}


async def saved_values(session: AsyncSession) -> dict[str, str]:
    """Lo guardado, tal como se escribe en el formulario."""
    settings = await server_settings.get(session)
    ids = {spec.name: str(getattr(settings, spec.name) or "") for spec in SELECTS}
    return ids | {"welcome_message": settings.welcome_message}


def validate(values: dict[str, str], options: dict[str, dict[str, str]]) -> dict[str, str]:
    """Errores por campo, en el orden del formulario. Nada de lo que llega se da por bueno."""
    errors = {}
    for spec in SELECTS:
        if values[spec.name] and values[spec.name] not in options[spec.name]:
            thing = "rol" if spec.is_role else "canal"
            errors[spec.name] = f"Ese {thing} no está disponible. Elige otro de la lista."
        if spec.name == "welcome_role_id":  # el mensaje va justo después en el formulario
            message = values["welcome_message"].strip()
            if not message:
                errors["welcome_message"] = "Escribe el mensaje de bienvenida."
            elif len(message) > MAX_WELCOME:
                errors["welcome_message"] = (
                    f"El mensaje tiene {len(message)} caracteres y caben {MAX_WELCOME}. Acórtalo."
                )
    return errors


def settings_page(
    request: Request,
    member: Member,
    options: dict[str, dict[str, str]],
    values: dict[str, str],
    saved: dict[str, str],
    *,
    errors: dict[str, str] | None = None,
    saved_notice: bool = False,
) -> HTMLResponse:
    errors = errors or {}
    selects = {}
    for spec in SELECTS:
        missing = ""
        gone = saved[spec.name] and saved[spec.name] not in options[spec.name]
        if gone and spec.name not in errors:  # con un error, ya se explica qué hacer
            missing = (
                "El rol que había elegido ya no existe o el bot ya no puede darlo."
                if spec.is_role
                else "El canal que había elegido ya no existe en Discord."
            )
        selects[spec.name] = Select(
            name=spec.name,
            label=spec.label,
            help=spec.help,
            empty=spec.empty,
            options=options[spec.name],
            # Si lo enviado no vale, se vuelve a lo guardado: reenviar no debe apagar nada.
            value=values[spec.name] if spec.name not in errors else saved[spec.name],
            error=errors.get(spec.name, ""),
            missing=missing,
        )
    return show(
        request,
        "settings.html",
        member,
        status=422 if errors else 200,
        sections=SECTIONS,
        selects=selects,
        message=values["welcome_message"],
        max_message=MAX_WELCOME,
        labels={spec.name: spec.label for spec in SELECTS}
        | {"welcome_message": "Mensaje de bienvenida"},
        errors=errors,
        saved_notice=saved_notice,
    )
