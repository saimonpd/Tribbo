"""Cliente de la API interna. El bot no toca la base de datos: todo pasa por aquí."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import httpx

from tribbo.bot.audit_entries import AuditEvent
from tribbo.core.config import Settings

SETTINGS_SECONDS = 30
# Cuánto se recuerda que la API no responde. Menos que la primera espera de `retry`.
FAILED_SECONDS = 1
RETRY_WAITS = (2, 10, 60)


class ApiError(Exception):
    """La API no responde o rechaza la petición. Nunca incluye claves ni datos."""

    def __init__(self, message: str, *, rejected: bool = False) -> None:
        super().__init__(message)
        # La API no acepta estos datos: repetir la petición daría lo mismo.
        self.rejected = rejected


@dataclass(frozen=True)
class ServerSettings:
    """Ajustes de la web que usa el bot."""

    welcome_channel_id: int | None
    welcome_role_id: int | None
    welcome_message: str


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

    async def get_settings(self) -> ServerSettings:
        """Ajustes del servidor. Si la API falla, los últimos conocidos.

        Solo lanza `ApiError` si aún no se han podido leer ninguna vez.
        """
        async with self._settings_lock:  # si entran 50 personas a la vez, una sola petición
            if self._settings is None and time.monotonic() < self._settings_failed_until:
                # Sin esto, cada persona en la cola esperaría su propio intento de 10 segundos.
                raise ApiError("aún no se han podido leer los ajustes")
            if self._settings is None or time.monotonic() >= self._settings_expire:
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
        data = self._json(await self._request("GET", "/internal/audit/last"))
        try:
            return _to_id(data["discord_entry_id"])
        except (KeyError, TypeError, ValueError):
            raise ApiError("respuesta inesperada") from None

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

    async def _read_settings(self) -> ServerSettings:
        data = self._json(await self._request("GET", "/internal/settings"))
        try:
            return ServerSettings(
                welcome_channel_id=_to_id(data["welcome_channel_id"]),
                welcome_role_id=_to_id(data["welcome_role_id"]),
                welcome_message=data["welcome_message"],
            )
        except (KeyError, TypeError, ValueError):
            raise ApiError("respuesta inesperada") from None

    async def _request(self, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            response = await self._http.request(method, path, **options)
        except httpx.HTTPError as error:
            raise ApiError(f"sin respuesta ({type(error).__name__})") from None
        if not response.is_success:
            rejected = response.status_code in {
                httpx.codes.BAD_REQUEST,
                httpx.codes.UNPROCESSABLE_ENTITY,
            }
            raise ApiError(f"respuesta {response.status_code}", rejected=rejected)
        return response

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError:
            raise ApiError("respuesta inesperada") from None


def _to_id(value: str | None) -> int | None:
    return None if value is None else int(value)


def _to_text(value: int | None) -> str | None:
    return None if value is None else str(value)
