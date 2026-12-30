"""Tablas de la base de datos."""

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Dialect,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    TypeDecorator,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tribbo.core.database import Base

# Los tests rápidos usan SQLite, que no tiene estos tipos.
BigId = BigInteger().with_variant(Integer, "sqlite")
Json = JSONB().with_variant(JSON, "sqlite")


class UtcDateTime(TypeDecorator[datetime]):
    """Fecha con zona horaria. SQLite la pierde al guardar, así que aquí se recupera."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return value.astimezone(UTC) if value else None

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


DEFAULT_WELCOME = "¡Hola, {nombre}! Te damos la bienvenida a {servidor}. Pasa y ponte a gusto."


class AuditEntry(Base):
    """Una acción de moderación o un cambio hecho por un admin. No se edita nunca."""

    __tablename__ = "audit_entries"
    __table_args__ = (CheckConstraint("source in ('discord', 'web')", name="source"),)

    id: Mapped[int] = mapped_column(BigId, Identity(always=True), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, server_default=func.now(), index=True)
    source: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    # IDs de Discord. Vacíos si la acción no tiene autor o destinatario conocido.
    actor_id: Mapped[int | None] = mapped_column(BigInteger)
    target_id: Mapped[int | None] = mapped_column(BigInteger)
    details: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    # Entrada original en Discord. Evita apuntarla dos veces si el bot se reinicia.
    discord_entry_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)


class ServerSettings(Base):
    """Ajustes que los admins cambian desde la web. Una sola fila."""

    __tablename__ = "server_settings"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False, default=1)
    # Sin canal, esa función está apagada.
    welcome_channel_id: Mapped[int | None] = mapped_column(BigInteger)
    welcome_role_id: Mapped[int | None] = mapped_column(BigInteger)
    welcome_message: Mapped[str] = mapped_column(Text, default=DEFAULT_WELCOME)
    raffles_channel_id: Mapped[int | None] = mapped_column(BigInteger)
    streams_channel_id: Mapped[int | None] = mapped_column(BigInteger)


class MemberEvent(Base):
    """Una entrada o salida del servidor. Sirve para las estadísticas."""

    __tablename__ = "member_events"
    __table_args__ = (
        CheckConstraint("kind in ('join', 'leave')", name="kind"),
        UniqueConstraint("member_id", "kind", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigId, Identity(always=True), primary_key=True)
    member_id: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, index=True)


class Raffle(Base):
    """Un sorteo.

    open: se puede participar. closed: cerrado, falta sacar ganador. drawn: ya tiene resultado.
    """

    __tablename__ = "raffles"
    __table_args__ = (
        CheckConstraint("status in ('open', 'closed', 'drawn', 'cancelled')", name="status"),
        CheckConstraint("winners between 1 and 10", name="winners"),
        CheckConstraint("claim_hours between 1 and 168", name="claim_hours"),
        # Los pendientes se consultan cada pocos segundos; los acabados, casi nunca.
        Index(
            "raffles_pending_idx",
            "ends_at",
            postgresql_where=text("status in ('open', 'closed')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigId, Identity(always=True), primary_key=True)
    prize: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(Text, default="open")
    subs_only: Mapped[bool] = mapped_column(default=False)
    winners: Mapped[int] = mapped_column(Integer, default=1)
    # Horas para reclamar el premio. Vacío: sin plazo.
    claim_hours: Mapped[int | None] = mapped_column(Integer)
    ends_at: Mapped[datetime] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, server_default=func.now())
    created_by: Mapped[int] = mapped_column(BigInteger)
    # Mensaje del sorteo en Discord, cuando el bot lo publica.
    channel_id: Mapped[int | None] = mapped_column(BigInteger)
    message_id: Mapped[int | None] = mapped_column(BigInteger)


class RaffleEntry(Base):
    """Una participación. La clave impide apuntarse dos veces."""

    __tablename__ = "raffle_entries"

    raffle_id: Mapped[int] = mapped_column(
        ForeignKey(Raffle.id, ondelete="cascade"), primary_key=True
    )
    member_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, server_default=func.now())


class RaffleDraw(Base):
    """Una persona elegida. Quién salió y cuándo no se cambia nunca."""

    __tablename__ = "raffle_draws"

    id: Mapped[int] = mapped_column(BigId, Identity(always=True), primary_key=True)
    raffle_id: Mapped[int] = mapped_column(ForeignKey(Raffle.id, ondelete="cascade"), index=True)
    member_id: Mapped[int] = mapped_column(BigInteger)
    drawn_at: Mapped[datetime] = mapped_column(UtcDateTime)
    # Vacío si lo sacó el sistema al acabar el plazo.
    drawn_by: Mapped[int | None] = mapped_column(BigInteger)
    # Vacío hasta que el bot lo anuncia, o si el sorteo no tiene plazo.
    claim_until: Mapped[datetime | None] = mapped_column(UtcDateTime)
    claimed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    # Con fecha, el premio pasó a otra persona.
    replaced_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class BotTask(Base):
    """Algo que el bot tiene que hacer en Discord. Espera aquí si el bot está apagado."""

    __tablename__ = "bot_tasks"
    __table_args__ = (
        Index("bot_tasks_pending_idx", "id", postgresql_where=text("done_at is null")),
    )

    id: Mapped[int] = mapped_column(BigId, Identity(always=True), primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, server_default=func.now())
    done_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class Stream(Base):
    """Un directo de Twitch."""

    __tablename__ = "streams"

    id: Mapped[int] = mapped_column(BigId, Identity(always=True), primary_key=True)
    # Twitch da un ID nuevo cada vez que se corta y vuelve.
    twitch_id: Mapped[str] = mapped_column(Text, unique=True)
    title: Mapped[str] = mapped_column(Text)
    game: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(UtcDateTime)
    # Vacío mientras sigue en marcha.
    ended_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    # Es la continuación de uno que se cortó hace poco: ni se avisa ni cuenta como otro.
    is_resumed: Mapped[bool] = mapped_column(default=False)
    # Vacío si no se avisó: por ser continuación o por enterarnos demasiado tarde.
    announced_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class DailyStats(Base):
    """Foto diaria del servidor. El bot la actualiza cada hora y queda la última del día."""

    __tablename__ = "daily_stats"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    members: Mapped[int] = mapped_column(Integer)
    # Personas con el rol de avisos de directos.
    alerts: Mapped[int] = mapped_column(Integer)
