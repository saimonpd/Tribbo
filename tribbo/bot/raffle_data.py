"""Lo que cuenta la API de cada sorteo y de cada tarea. Sin red."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class BotTask(BaseModel):
    """Algo que la API pide hacer en Discord."""

    model_config = ConfigDict(frozen=True)

    id: int
    kind: str
    payload: dict[str, Any]
    created_at: datetime


class Draw(BaseModel):
    """Una persona elegida. Con `replaced_at`, el premio pasó a otra."""

    model_config = ConfigDict(frozen=True)

    id: int
    member_id: int
    claim_until: datetime | None
    claimed_at: datetime | None
    replaced_at: datetime | None


class Raffle(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    prize: str
    description: str
    status: Literal["open", "closed", "drawn", "cancelled"]
    subs_only: bool
    winners: int
    claim_hours: int | None
    ends_at: datetime
    channel_id: int | None
    message_id: int | None
    entries: int
    draws: list[Draw]

    @property
    def current_draws(self) -> list[Draw]:
        """Quienes tienen el premio ahora."""
        return [draw for draw in self.draws if draw.replaced_at is None]
