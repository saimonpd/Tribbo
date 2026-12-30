"""Cliente de la API interna. El bot no toca la base de datos: todo pasa por aquí."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import httpx

from tribbo.bot.audit_entries import AuditEvent
from tribbo.bot.raffle_data import BotTask, Raffle
from tribbo.core.config import Settings
from tribbo.core.raffles import JoinResult

SETTINGS_SECONDS = 30
# Cuánto se recuerda que la API no responde. Menos que la primera espera de `retry`.
FAILED_SECONDS = 1
RETRY_WAITS = (2, 10, 60)
# Sin permiso y «no se puede hacer»: la API explica el motivo en `detail`.
EXPLAINED = {httpx.codes.FORBIDDEN, httpx.codes.CONFLICT}
REJECTED = EXPLAINED | {httpx.codes.BAD_REQUEST, httpx.codes.UNPROCESSABLE_ENTITY}


class ApiError(Exception):
    """La API no responde o rechaza la petición. Nunca incluye claves ni datos."""

    def __init__(self, message: str, *, rejected: bool = False, detail: str | None = None) -> None:
        super().__init__(message)
        # La API no acepta estos datos: repetir la petición daría lo mismo.
        self.rejected = rejected
        # Explicación de la API para quien ha usado el botón o el comando. No va al log.
        self.detail = detail


@dataclass(frozen=True)
class ServerSettings:
    """Ajustes de la web que usa el bot."""

    welcome_channel_id: int | None
    welcome_role_id: int | None
    welcome_message: str
    raffles_channel_id: int | None
    streams_channel_id: int | None


async def retry[T](call: Callable[[], Awaitable[T]]) -> T:
    """Repite una llamada a la API unas pocas veces, esperando cada vez más."""
    for wait in RETRY_WAITS:
        try:
            return await call()
        except ApiError as error:
            if error.rejected:
                raise
        await asyncio.sleep(wait)
    return await call()


def create_http(config: Settings) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=config.api_base_url,
        headers={"Authorization": f"Bearer {config.internal_api_token.get_secret_value()}"},
        # Si entra mucha gente a la vez, las peticiones esperan turno en vez de fallar.
        timeout=httpx.Timeout(10, pool=None),
        limits=httpx.Limits(max_connections=10),
        # Sin esto, el token podría salir por un proxy configurado en la máquina.
        trust_env=False,
    )


class ApiClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http
        self._settings: ServerSettings | None = None
        self._settings_expire = 0.0
        self._settings_failed_until = 0.0
        self._settings_lock = asyncio.Lock()

    async def get_settings(self, *, fresh: bool = False) -> ServerSettings:
        """Ajustes del servidor. Si la API falla, los últimos conocidos.

        Con `fresh` se piden de nuevo, para lo que alguien acaba de cambiar en el panel.
        Solo lanza `ApiError` si aún no se han podido leer ninguna vez.
        """
        async with self._settings_lock:  # si entran 50 personas a la vez, una sola petición
            if self._settings is None and time.monotonic() < self._settings_failed_until:
                # Sin esto, cada persona en la cola esperaría su propio intento de 10 segundos.
                raise ApiError("aún no se han podido leer los ajustes")
            if fresh or self._settings is None or time.monotonic() >= self._settings_expire:
                try:
                    self._settings = await self._read_settings()
                except ApiError:
                    if self._settings is None:
                        self._settings_failed_until = time.monotonic() + FAILED_SECONDS
                        raise
                # También tras un fallo: con la API caída no hay que esperarla en cada entrada.
                self._settings_expire = time.monotonic() + SETTINGS_SECONDS
            return self._settings

    async def add_member_event(
        self, member_id: int, kind: Literal["join", "leave"], occurred_at: datetime
    ) -> None:
        event = {
            "member_id": str(member_id),
            "kind": kind,
            "occurred_at": occurred_at.isoformat(),
        }
        await self._request("POST", "/internal/members/events", json=event)

    async def get_last_audit_id(self) -> int | None:
        """Última entrada de auditoría de Discord que tiene guardada la API."""
        response = await self._request("GET", "/internal/audit/last")
        return _read(response, lambda data: _to_id(data["discord_entry_id"]))

    async def add_audit_event(self, event: AuditEvent) -> None:
        """Guarda una acción de moderación. Repetir la misma no la duplica."""
        entry = {
            "discord_entry_id": str(event.entry_id),
            "action": event.action,
            "actor_id": _to_text(event.actor_id),
            "target_id": _to_text(event.target_id),
            "created_at": event.created_at.isoformat(),
            "details": event.details,
        }
        await self._request("POST", "/internal/audit", json=entry)

    async def save_stats(self, *, members: int, alerts: int) -> None:
        """Cuántas personas hay ahora y cuántas tienen los avisos activados."""
        await self._request("POST", "/internal/stats", json={"members": members, "alerts": alerts})

    async def get_tasks(self) -> list[BotTask]:
        """Lo que la API ha dejado pendiente, en orden."""
        response = await self._request("GET", "/internal/tasks")
        return _read(response, lambda data: [BotTask.model_validate(task) for task in data])

    async def finish_task(self, task_id: int) -> None:
        await self._request("POST", f"/internal/tasks/{task_id}/done")

    async def get_raffles(self) -> list[Raffle]:
        """Los 25 últimos, sin participantes ni ganadores."""
        response = await self._request("GET", "/internal/raffles")
        return _read(response, lambda data: [Raffle.model_validate(raffle) for raffle in data])

    async def get_raffle(self, raffle_id: int) -> Raffle:
        response = await self._request("GET", f"/internal/raffles/{raffle_id}")
        return _read(response, Raffle.model_validate)

    async def create_raffle(
        self,
        *,
        actor_id: int,
        prize: str,
        duration_minutes: int,
        description: str,
        subs_only: bool,
        winners: int,
        claim_hours: int | None,
    ) -> None:
        raffle = {
            "actor_id": str(actor_id),
            "prize": prize,
            "description": description,
            "duration_minutes": duration_minutes,
            "subs_only": subs_only,
            "winners": winners,
            "claim_hours": claim_hours,
        }
        await self._request("POST", "/internal/raffles", json=raffle)

    async def save_raffle_message(self, raffle_id: int, channel_id: int, message_id: int) -> None:
        message = {"channel_id": str(channel_id), "message_id": str(message_id)}
        await self._request("PUT", f"/internal/raffles/{raffle_id}/message", json=message)

    async def join_raffle(self, raffle_id: int, member_id: int) -> JoinResult:
        response = await self._request(
            "POST", f"/internal/raffles/{raffle_id}/entries", json={"member_id": str(member_id)}
        )
        return _read(response, lambda data: JoinResult(data["result"]))

    async def claim_prize(self, raffle_id: int, member_id: int) -> None:
        await self._request(
            "POST", f"/internal/raffles/{raffle_id}/claim", json={"member_id": str(member_id)}
        )

    async def draw_raffle(self, raffle_id: int, actor_id: int) -> None:
        await self._act(f"/internal/raffles/{raffle_id}/draw", actor_id)

    async def cancel_raffle(self, raffle_id: int, actor_id: int) -> None:
        await self._act(f"/internal/raffles/{raffle_id}/cancel", actor_id)

    async def confirm_announcement(self, raffle_id: int, draw_ids: list[int]) -> None:
        """Desde este momento cuenta el plazo para reclamar."""
        body = {"draw_ids": draw_ids}
        await self._request("POST", f"/internal/raffles/{raffle_id}/announced", json=body)

    async def redraw(self, draw_id: int, actor_id: int, *, even_if_claimed: bool) -> None:
        path = f"/internal/draws/{draw_id}/redraw"
        await self._act(path, actor_id, even_if_claimed=even_if_claimed)

    async def _act(self, path: str, actor_id: int, **options: bool) -> None:
        """Acción de moderación: la API comprueba si esa persona puede hacerla."""
        await self._request("POST", path, json={"actor_id": str(actor_id)} | options)

    async def _read_settings(self) -> ServerSettings:
        return _read(
            await self._request("GET", "/internal/settings"),
            lambda data: ServerSettings(
                welcome_channel_id=_to_id(data["welcome_channel_id"]),
                welcome_role_id=_to_id(data["welcome_role_id"]),
                welcome_message=data["welcome_message"],
                raffles_channel_id=_to_id(data["raffles_channel_id"]),
                streams_channel_id=_to_id(data["streams_channel_id"]),
            ),
        )

    async def _request(self, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            response = await self._http.request(method, path, **options)
        except httpx.HTTPError as error:
            raise ApiError(f"sin respuesta ({type(error).__name__})") from None
        if not response.is_success:
            code = response.status_code
            detail = None
            if code in EXPLAINED:
                detail = _read(response, lambda data: str(data["detail"]))
            raise ApiError(f"respuesta {code}", rejected=code in REJECTED, detail=detail)
        return response


def _read[T](response: httpx.Response, convert: Callable[[Any], T]) -> T:
    """Convierte la respuesta. El error no dice qué ha llegado, porque puede ser privado."""
    try:
        return convert(response.json())
    except (KeyError, TypeError, ValueError):  # incluye los errores de pydantic
        raise ApiError("respuesta inesperada") from None


def _to_id(value: str | None) -> int | None:
    return None if value is None else int(value)


def _to_text(value: int | None) -> str | None:
    return None if value is None else str(value)
