"""Llamadas a Discord que hace la API: login y consulta de miembros."""

import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from tribbo.core.config import Settings
from tribbo.core.members import Member

API = "https://discord.com/api/v10"
UNKNOWN_MEMBER = 10007
# Quitar un rol en Discord tarda como mucho esto en notarse en la web.
CACHE_SECONDS = 30
NAME_CACHE_SECONDS = 60 * 60
# Espera tras un aviso de límite si Discord no dice cuánto.
DEFAULT_WAIT_SECONDS = 5


# Texto y anuncios.
TEXT_CHANNELS = {0, 5}
# Permisos que no debe recibir quien acaba de llegar, por el número de bit de Discord.
DANGEROUS_BITS = {
    1: "expulsar",
    2: "banear",
    3: "administrador",
    4: "gestionar canales",
    5: "gestionar el servidor",
    7: "ver la auditoría",
    13: "gestionar mensajes",
    17: "mencionar a todo el mundo",
    22: "silenciar en voz",
    23: "ensordecer en voz",
    24: "mover en voz",
    27: "gestionar apodos",
    28: "gestionar roles",
    29: "gestionar webhooks",
    30: "gestionar emojis",
    33: "gestionar eventos",
    34: "gestionar hilos",
    40: "aislar",
    51: "fijar mensajes",
}
DANGEROUS_PERMISSIONS = sum(1 << bit for bit in DANGEROUS_BITS)


@dataclass(frozen=True)
class Channel:
    id: int
    name: str


@dataclass(frozen=True)
class Role:
    id: int
    name: str


class DiscordError(Exception):
    """Discord no responde o rechaza la petición. Nunca incluye claves ni datos."""


class RateLimitedError(DiscordError):
    """Discord pide esperar `seconds` antes de seguir."""

    def __init__(self, seconds: float) -> None:
        super().__init__("en espera por límite de peticiones")
        self.seconds = seconds


class DiscordClient:
    def __init__(self, settings: Settings, http: httpx.AsyncClient) -> None:
        self._settings = settings
        self._http = http
        # Caducidad y miembro, o None si no está en el servidor.
        self._members: dict[int, tuple[float, Member | None]] = {}
        self._blocked_until = 0.0
        self._names: dict[int, tuple[float, str | None]] = {}

    def authorize_url(self, state: str) -> str:
        query = {
            "client_id": self._settings.discord_client_id,
            "redirect_uri": self._settings.discord_redirect_uri,
            "response_type": "code",
            "scope": "identify",
            "state": state,
            "prompt": "none",  # no vuelve a pedir permiso a quien ya lo dio
        }
        return f"https://discord.com/oauth2/authorize?{urlencode(query)}"

    async def identify(self, code: str) -> int | None:
        """Cambia el código del login por el ID de la persona. `None` si el código no vale.

        El token de Discord se usa una vez y no se guarda.
        """
        response = await self._request(
            "POST",
            "/oauth2/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self._settings.discord_redirect_uri,
            },
            auth=(
                str(self._settings.discord_client_id),
                self._settings.discord_client_secret.get_secret_value(),
            ),
        )
        if response.status_code == httpx.codes.BAD_REQUEST:
            return None
        token = self._json(response)["access_token"]
        response = await self._request(
            "GET", "/users/@me", headers={"Authorization": f"Bearer {token}"}
        )
        return int(self._json(response)["id"])

    async def get_member(self, user_id: int, *, fresh: bool = False) -> Member | None:
        """Devuelve el miembro con sus roles, o `None` si no está en el servidor."""
        now = time.monotonic()
        cached = self._members.get(user_id)
        if cached and cached[0] > now and not fresh:
            return cached[1]

        bot_token = self._settings.discord_bot_token.get_secret_value()
        response = await self._request(
            "GET",
            f"/guilds/{self._settings.discord_guild_id}/members/{user_id}",
            headers={"Authorization": f"Bot {bot_token}"},
        )
        self._members = {k: v for k, v in self._members.items() if v[0] > now and k != user_id}
        if response.status_code == httpx.codes.NOT_FOUND and self._error_code(response) == (
            UNKNOWN_MEMBER
        ):
            self._members[user_id] = (now + CACHE_SECONDS, None)
            return None
        data = self._json(response)
        user = data["user"]
        member = Member(
            id=int(user["id"]),
            name=data.get("nick") or user.get("global_name") or user["username"],
            role_ids=frozenset(int(role) for role in data["roles"]),
        )
        self._members[user_id] = (now + CACHE_SECONDS, member)
        return member

    async def get_name(self, user_id: int) -> str | None:
        """Solo para enseñarlo: se recuerda más que los roles. `None` si no está en el servidor."""
        now = time.monotonic()
        cached = self._names.get(user_id)
        if cached and cached[0] > now:
            return cached[1]
        member = await self.get_member(user_id)
        self._names = {k: v for k, v in self._names.items() if v[0] > now}
        name = member.name if member else None
        self._names[user_id] = (now + NAME_CACHE_SECONDS, name)
        return name

    async def get_channels(self) -> list[Channel]:
        """Canales de texto y de anuncios, en el orden en que se ven en Discord."""
        channels = [c for c in await self._get_guild("/channels") if c["type"] in TEXT_CHANNELS]
        channels.sort(key=lambda c: c["position"])
        return [Channel(int(c["id"]), c["name"]) for c in channels]

    async def get_assignable_roles(self) -> list[Role]:
        """Roles que el bot puede dar: por debajo del suyo y sin poderes de gestión.

        Los que ya tienen otro uso quedan fuera aunque el orden en Discord esté mal.
        """
        roles = {int(role["id"]): role for role in await self._get_guild("/roles")}
        bot = await self._get_guild(f"/members/{self._settings.discord_client_id}")
        top = max((roles[int(i)]["position"] for i in bot["roles"] if int(i) in roles), default=0)
        excluded = {
            self._settings.discord_guild_id,  # @everyone
            self._settings.discord_admin_role_id,
            self._settings.discord_mod_role_id,
            self._settings.discord_sub_role_id,
            self._settings.discord_stream_alerts_role_id,
        }
        assignable = [
            role
            for id_, role in roles.items()
            if id_ not in excluded
            and not role["managed"]
            and role["position"] < top
            and not int(role["permissions"]) & DANGEROUS_PERMISSIONS
        ]
        assignable.sort(key=lambda role: -role["position"])
        return [Role(int(role["id"]), role["name"]) for role in assignable]

    async def _get_guild(self, path: str) -> Any:
        bot_token = self._settings.discord_bot_token.get_secret_value()
        response = await self._request(
            "GET",
            f"/guilds/{self._settings.discord_guild_id}{path}",
            headers={"Authorization": f"Bot {bot_token}"},
        )
        return self._json(response)

    async def _request(self, method: str, path: str, **options: Any) -> httpx.Response:
        # Insistir tras un aviso de límite puede acabar con la IP bloqueada, también para el bot.
        if (wait := self._blocked_until - time.monotonic()) > 0:
            raise RateLimitedError(wait)
        try:
            response = await self._http.request(method, f"{API}{path}", **options)
        except httpx.HTTPError as error:
            raise DiscordError(f"sin respuesta ({type(error).__name__})") from None
        if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
            wait = self._retry_after(response)
            self._blocked_until = time.monotonic() + wait
            raise RateLimitedError(wait)
        return response

    @staticmethod
    def _retry_after(response: httpx.Response) -> float:
        try:
            return float(response.headers["Retry-After"])
        except (KeyError, ValueError):
            return DEFAULT_WAIT_SECONDS

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        if not response.is_success:
            raise DiscordError(f"respuesta {response.status_code}")
        return response.json()

    @staticmethod
    def _error_code(response: httpx.Response) -> int | None:
        try:
            return response.json().get("code")
        except ValueError:
            return None
