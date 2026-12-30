"""Panel de admins: la auditoría."""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from itertools import groupby
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from tribbo.api.auth import Admin, Discord
from tribbo.api.discord import DiscordClient, DiscordError
from tribbo.core import audit
from tribbo.core.models import AuditEntry
from tribbo.web import audit_text, dates
from tribbo.web.admin import AUDIT_PATH, SECTIONS
from tribbo.web.audit_text import GROUPS, Names
from tribbo.web.rendering import show

router = APIRouter(prefix=AUDIT_PATH)

PAGE_SIZE = 50
# Cada nombre es una consulta a Discord, que limita cuántas se pueden hacer seguidas.
MAX_LOOKUPS = 20
MAX_FAILURES = 2
SOURCES = {"discord": "Discord", "web": "La web"}
WHERE = {"discord": "En Discord", "web": "Desde la web"}


@dataclass(frozen=True)
class Written:
    """Los filtros tal como llegan en la dirección."""

    tipo: str = ""
    origen: str = ""
    persona: str = ""
    desde: str = ""
    hasta: str = ""


@dataclass(frozen=True)
class Line:
    moment: datetime
    text: str
    extras: list[str]
    source: str


def parse(written: Written) -> tuple[audit.Filters, dict[str, str], dict[str, str]]:
    """Los filtros que valen, los avisos de los que no y lo que hay que conservar al paginar."""
    errors: dict[str, str] = {}
    applied: dict[str, str] = {}
    actions: tuple[str, ...] = ()
    source = person_id = None

    if written.tipo in GROUPS:
        actions = GROUPS[written.tipo][1]
        applied["tipo"] = written.tipo
    elif written.tipo:
        errors["tipo"] = "Ese tipo no existe. Elige uno de la lista."

    if written.origen in SOURCES:
        source = applied["origen"] = written.origen
    elif written.origen:
        errors["origen"] = "Elige Discord o La web."

    if person := written.persona.strip():
        if re.fullmatch(r"\d{1,19}", person, re.ASCII) and 0 < int(person) < 2**63:
            person_id = int(person)
            applied["persona"] = person
        else:
            errors["persona"] = "Aquí va el ID de Discord, que son solo números. El nombre no vale."

    days: dict[str, date] = {}
    for name in ("desde", "hasta"):
        if value := getattr(written, name):
            if day := parse_day(value):
                days[name] = day
            else:
                errors[name] = "No entendemos esa fecha. Escríbela como día, mes y año."
    if len(days) == 2 and days["desde"] > days["hasta"]:
        errors["hasta"] = "«Hasta» es anterior a «Desde». Cambia una de las dos."
        del days["hasta"]
    applied |= {name: day.isoformat() for name, day in days.items()}

    filters = audit.Filters(
        actions=actions,
        source=source,
        person_id=person_id,
        since=midnight(days["desde"]) if "desde" in days else None,
        # «Hasta» incluye ese día entero: se corta al empezar el siguiente.
        until=midnight(days["hasta"] + timedelta(days=1)) if "hasta" in days else None,
    )
    return filters, errors, applied


def parse_day(value: str) -> date | None:
    # Los años extremos se salen de lo que admite Python al pasar a UTC.
    if not re.fullmatch(r"(19|20)\d\d-\d\d-\d\d", value, re.ASCII):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def midnight(day: date) -> datetime:
    """El comienzo del día en Madrid."""
    return datetime.combine(day, time(), dates.MADRID).astimezone(UTC)


def people_in(entries: list[AuditEntry]) -> list[int]:
    """Las personas que salen en la página, sin repetir y primero las de lo más reciente."""
    found: dict[int, None] = {}
    for entry in entries:
        ids = [entry.actor_id]
        if entry.action in audit_text.TARGET_IS_PERSON:
            ids.append(entry.target_id)
        if entry.action.startswith("raffle."):
            ids += [*entry.details.get("winners", []), entry.details.get("replaced")]
        found |= {int(id_): None for id_ in ids if id_}
    return list(found)


async def find_names(discord: DiscordClient, entries: list[AuditEntry]) -> Names:
    """Lo que se pueda averiguar. Si Discord falla, la página sale igual, con los ID."""
    people: dict[int, str] = {}
    failures = 0
    for id_ in people_in(entries)[:MAX_LOOKUPS]:
        try:
            member = await discord.get_member(id_)
        except DiscordError:
            failures += 1
            if failures == MAX_FAILURES:  # insistir solo haría esperar más
                break
            continue
        people[id_] = member.name if member else f"ID {id_} (ya no está en el servidor)"

    channels: dict[str, str] = {}
    roles: dict[str, str] = {}
    actions = {entry.action for entry in entries}
    try:
        if any(a == "settings.update" or a.startswith(("overwrite_", "message_")) for a in actions):
            channels = {str(c.id): f"#{c.name}" for c in await discord.get_channels()}
        if "settings.update" in actions:
            roles = {str(r.id): r.name for r in await discord.get_assignable_roles()}
    except DiscordError:
        pass  # quedan los ID
    return Names(people, channels, roles)


@router.get("")
async def read_audit(
    request: Request,
    member: Admin,
    discord: Discord,
    tipo: str = "",
    origen: str = "",
    persona: str = "",
    desde: str = "",
    hasta: str = "",
    antes: str = "",
) -> HTMLResponse:
    written = Written(tipo, origen, persona, desde, hasta)
    filters, errors, applied = parse(written)
    before_id = None
    if re.fullmatch(r"\d{1,18}", antes, re.ASCII):
        before_id = int(antes)

    async with request.app.state.sessions() as session:
        # Una de más dice si queda otra página.
        found = await audit.search(session, filters, before_id=before_id, limit=PAGE_SIZE + 1)
    entries = found[:PAGE_SIZE]
    names = await find_names(discord, entries)
    lines = [
        Line(
            moment=entry.created_at.astimezone(dates.MADRID),
            text=audit_text.sentence(entry, names),
            extras=audit_text.extras(entry, names),
            source=WHERE[entry.source],  # la base de datos no admite otro
        )
        for entry in entries
    ]
    older = ""
    if len(found) > PAGE_SIZE:
        older = f"{AUDIT_PATH}?{urlencode(applied | {'antes': entries[-1].id})}"
    return show(
        request,
        "admin_audit.html",
        member,
        sections=SECTIONS,
        days=[(day, list(group)) for day, group in groupby(lines, lambda x: x.moment.date())],
        written=written,
        errors=errors,
        filtered=bool(applied),
        newest=f"{AUDIT_PATH}?{urlencode(applied)}" if before_id is not None else "",
        older=older,
        types={key: label for key, (label, _) in GROUPS.items()},
        sources=SOURCES,
        long_day=dates.long_day,
    )
