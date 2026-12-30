"""API interna: solo la usa el bot, con INTERNAL_API_TOKEN.

Los IDs de Discord viajan como texto, porque no caben en un número de JavaScript.
"""

import secrets
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, PlainSerializer
from sqlalchemy.ext.asyncio import AsyncSession

from tribbo.core import audit, member_events, server_settings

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
