"""API interna: solo la usa el bot, con INTERNAL_API_TOKEN.

Los IDs de Discord viajan como texto, porque no caben en un número de JavaScript.
"""

import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, PlainSerializer
from sqlalchemy.ext.asyncio import AsyncSession

from tribbo.api.auth import Discord
from tribbo.api.raffles import RaffleService
from tribbo.core import audit, bot_tasks, member_events, raffles, server_settings, stats
from tribbo.core.members import is_moderator
from tribbo.core.models import Raffle
from tribbo.core.raffles import JoinResult, RaffleData

PREFIX = "/internal"

DiscordId = Annotated[int, Field(gt=0, lt=2**63), PlainSerializer(str, return_type=str)]


async def verify_bot(request: Request, authorization: Annotated[str, Header()] = "") -> None:
    token = request.app.state.settings.internal_api_token.get_secret_value()
    if not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token interno no válido")


async def transaction(request: Request) -> AsyncIterator[AsyncSession]:
    """Una transacción por petición: se guarda todo o nada."""
    async with request.app.state.sessions.begin() as session:
        yield session


# «function» confirma la transacción antes de responder: si falla, el bot se entera.
Transaction = Annotated[AsyncSession, Depends(transaction, scope="function")]

router = APIRouter(prefix=PREFIX, dependencies=[Depends(verify_bot)])


class SettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    welcome_channel_id: DiscordId | None
    welcome_role_id: DiscordId | None
    welcome_message: str
    raffles_channel_id: DiscordId | None
    streams_channel_id: DiscordId | None


class MemberEventIn(BaseModel):
    member_id: DiscordId
    kind: Literal["join", "leave"]
    occurred_at: datetime


class AuditEntryIn(BaseModel):
    discord_entry_id: DiscordId
    action: str = Field(min_length=1, max_length=64)
    actor_id: DiscordId | None = None
    target_id: DiscordId | None = None
    created_at: datetime
    details: dict[str, Any] = {}


class LastAuditEntry(BaseModel):
    discord_entry_id: DiscordId | None


@router.get("/settings")
async def read_settings(session: Transaction) -> SettingsOut:
    return SettingsOut.model_validate(await server_settings.get(session))


@router.post("/members/events", status_code=status.HTTP_204_NO_CONTENT)
async def add_member_event(event: MemberEventIn, session: Transaction) -> None:
    await member_events.record(
        session, member_id=event.member_id, kind=event.kind, occurred_at=event.occurred_at
    )


@router.get("/audit/last")
async def last_audit_entry(session: Transaction) -> LastAuditEntry:
    return LastAuditEntry(discord_entry_id=await audit.last_discord_entry_id(session))


@router.post("/audit", status_code=status.HTTP_204_NO_CONTENT)
async def add_audit_entry(entry: AuditEntryIn, session: Transaction) -> None:
    """Apunta una acción de moderación. Repetir la misma no la duplica."""
    if await audit.is_recorded(session, entry.discord_entry_id):
        return
    audit.record(
        session,
        source="discord",
        action=entry.action,
        actor_id=entry.actor_id,
        target_id=entry.target_id,
        details=entry.details,
        created_at=entry.created_at,
        discord_entry_id=entry.discord_entry_id,
    )


# --- Tareas para el bot ---


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    payload: dict[str, Any]
    created_at: datetime


@router.get("/tasks")
async def pending_tasks(session: Transaction) -> list[TaskOut]:
    return [TaskOut.model_validate(task) for task in await bot_tasks.pending(session)]


@router.post("/tasks/{task_id}/done", status_code=status.HTTP_204_NO_CONTENT)
async def finish_task(task_id: int, session: Transaction) -> None:
    await bot_tasks.finish(session, task_id)


# --- Sorteos ---


class RaffleIn(BaseModel):
    actor_id: DiscordId
    prize: str
    description: str = ""
    duration_minutes: int = Field(ge=1, le=60 * 24 * 60)
    subs_only: bool = False
    winners: int = 1
    claim_hours: int | None = None


class ActorIn(BaseModel):
    actor_id: DiscordId


class RedrawIn(ActorIn):
    even_if_claimed: bool = False


class AnnouncedIn(BaseModel):
    draw_ids: list[int]


class MemberIn(BaseModel):
    member_id: DiscordId


class MessageIn(BaseModel):
    channel_id: DiscordId
    message_id: DiscordId


class DrawOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    member_id: DiscordId
    claim_until: datetime | None
    claimed_at: datetime | None
    replaced_at: datetime | None


class RaffleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    prize: str
    description: str
    status: Literal["open", "closed", "drawn", "cancelled"]
    subs_only: bool
    winners: int
    claim_hours: int | None
    ends_at: datetime
    channel_id: DiscordId | None
    message_id: DiscordId | None
    entries: int = 0
    draws: list[DrawOut] = []


class JoinOut(BaseModel):
    result: JoinResult


def get_raffle_service(request: Request) -> RaffleService:
    return request.app.state.raffles


Raffles = Annotated[RaffleService, Depends(get_raffle_service)]


async def verify_moderator(actor: ActorIn | RaffleIn, request: Request, discord: Discord) -> None:
    """El bot dice quién ha usado el comando; el permiso se comprueba aquí."""
    member = await discord.get_member(actor.actor_id)
    if member is None or not is_moderator(member, request.app.state.settings):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solo pueden hacerlo admins y moderadores.")


async def describe(session: AsyncSession, raffle: Raffle) -> RaffleOut:
    out = RaffleOut.model_validate(raffle, from_attributes=True)
    out.entries = (await raffles.count_entries(session, [raffle.id]))[raffle.id]
    out.draws = [DrawOut.model_validate(d) for d in await raffles.draws(session, raffle.id)]
    return out


@router.get("/raffles")
async def recent_raffles(session: Transaction) -> list[RaffleOut]:
    """Los 25 últimos, sin participantes ni tiradas: para el autocompletado de los comandos."""
    return [RaffleOut.model_validate(r) for r in await raffles.recent(session, limit=25)]


@router.get("/raffles/{raffle_id}")
async def read_raffle(raffle_id: int, session: Transaction) -> RaffleOut:
    return await describe(session, await raffles.find(session, raffle_id))


@router.post("/raffles", status_code=status.HTTP_201_CREATED)
async def create_raffle(
    new: RaffleIn, request: Request, discord: Discord, session: Transaction
) -> RaffleOut:
    await verify_moderator(new, request, discord)
    data = RaffleData(
        prize=new.prize,
        description=new.description,
        # Un segundo de margen: «1 minuto» no debe quedarse corto por lo que tarda la petición.
        ends_at=datetime.now(UTC) + timedelta(minutes=new.duration_minutes, seconds=1),
        subs_only=new.subs_only,
        winners=new.winners,
        claim_hours=new.claim_hours,
    )
    raffle = await raffles.create(session, data, actor_id=new.actor_id, source="discord")
    return await describe(session, raffle)


@router.put("/raffles/{raffle_id}/message", status_code=status.HTTP_204_NO_CONTENT)
async def save_raffle_message(raffle_id: int, message: MessageIn, session: Transaction) -> None:
    raffle = await raffles.find(session, raffle_id, lock=True)
    raffle.channel_id, raffle.message_id = message.channel_id, message.message_id


@router.post("/raffles/{raffle_id}/announced", status_code=status.HTTP_204_NO_CONTENT)
async def winners_announced(raffle_id: int, new: AnnouncedIn, session: Transaction) -> None:
    await raffles.announced(session, raffle_id, new.draw_ids)


@router.post("/raffles/{raffle_id}/entries")
async def join_raffle(raffle_id: int, member: MemberIn, service: Raffles) -> JoinOut:
    return JoinOut(result=await service.join(raffle_id, member.member_id))


@router.post("/raffles/{raffle_id}/draw", status_code=status.HTTP_204_NO_CONTENT)
async def draw_raffle(
    raffle_id: int, actor: ActorIn, request: Request, discord: Discord, service: Raffles
) -> None:
    await verify_moderator(actor, request, discord)
    await service.draw(raffle_id, actor_id=actor.actor_id, source="discord")


@router.post("/raffles/{raffle_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_raffle(
    raffle_id: int, actor: ActorIn, request: Request, discord: Discord, session: Transaction
) -> None:
    await verify_moderator(actor, request, discord)
    await raffles.cancel(session, raffle_id, actor_id=actor.actor_id, source="discord")


@router.post("/draws/{draw_id}/redraw", status_code=status.HTTP_204_NO_CONTENT)
async def redraw(
    draw_id: int, actor: RedrawIn, request: Request, discord: Discord, service: Raffles
) -> None:
    await verify_moderator(actor, request, discord)
    await service.redraw(
        draw_id,
        actor_id=actor.actor_id,
        source="discord",
        even_if_claimed=actor.even_if_claimed,
    )


@router.post("/raffles/{raffle_id}/claim", status_code=status.HTTP_204_NO_CONTENT)
async def claim_prize(raffle_id: int, member: MemberIn, session: Transaction) -> None:
    await raffles.claim(session, raffle_id, member.member_id)


# --- Estadísticas ---


class StatsIn(BaseModel):
    members: int = Field(ge=0)
    alerts: int = Field(ge=0)


@router.post("/stats", status_code=status.HTTP_204_NO_CONTENT)
async def save_stats(new: StatsIn, session: Transaction) -> None:
    await stats.save_today(session, members=new.members, alerts=new.alerts, now=datetime.now(UTC))
