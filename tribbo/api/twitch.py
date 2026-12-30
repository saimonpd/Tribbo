"""Consulta a Twitch si el canal está en directo."""

import asyncio
import logging
import time
from datetime import UTC, datetime

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tribbo.core import streams
from tribbo.core.config import Settings
from tribbo.core.streams import LiveStream

logger = logging.getLogger(__name__)

CHECK_SECONDS = 60


class TwitchError(Exception):
    """Twitch no responde o rechaza la petición. Nunca incluye claves."""


class TwitchClient:
    def __init__(self, settings: Settings, http: httpx.AsyncClient) -> None:
        self._settings = settings
        self._http = http
        self._token = ""
        self._token_expires = 0.0

    async def get_stream(self) -> LiveStream | None:
        """El directo en marcha, o `None` si el canal está apagado."""
        response = await self._ask()
        if response.status_code == httpx.codes.UNAUTHORIZED:  # token retirado antes de tiempo
            self._token_expires = 0.0
            response = await self._ask()
        if not response.is_success:
            raise TwitchError(f"respuesta {response.status_code}")
        found = response.json()["data"]
        if not found:
            return None
        stream = found[0]
        return LiveStream(
            twitch_id=stream["id"],
            title=stream["title"],
            game=stream["game_name"],
            started_at=datetime.fromisoformat(stream["started_at"]),
        )

    async def _ask(self) -> httpx.Response:
        return await self._request(
            "GET",
            "https://api.twitch.tv/helix/streams",
            params={"user_login": self._settings.twitch_channel.lower()},
            headers={
                "Authorization": f"Bearer {await self._get_token()}",
                "Client-Id": self._settings.twitch_client_id,
            },
        )

    async def _get_token(self) -> str:
        if time.monotonic() >= self._token_expires:
            response = await self._request(
                "POST",
                "https://id.twitch.tv/oauth2/token",
                data={
                    "client_id": self._settings.twitch_client_id,
                    "client_secret": self._settings.twitch_client_secret.get_secret_value(),
                    "grant_type": "client_credentials",
                },
            )
            if not response.is_success:
                raise TwitchError(f"no acepta las claves (respuesta {response.status_code})")
            data = response.json()
            self._token = data["access_token"]
            self._token_expires = time.monotonic() + data["expires_in"] - 60
        return self._token

    async def _request(self, method: str, url: str, **options: object) -> httpx.Response:
        try:
            return await self._http.request(method, url, **options)
        except httpx.HTTPError as error:
            raise TwitchError(f"sin respuesta ({type(error).__name__})") from None


async def watch(twitch: TwitchClient, sessions: async_sessionmaker[AsyncSession]) -> None:
    """Mira cada minuto. Si Twitch falla, no se da el directo por acabado."""
    while True:
        try:
            live = await twitch.get_stream()
            async with sessions.begin() as session:
                await streams.update(session, live, datetime.now(UTC))
        except TwitchError as error:
            logger.warning("No se sabe si hay directo: %s", error)
        except Exception as error:  # solo el tipo: el mensaje puede llevar datos privados
            logger.error("Fallo al revisar el directo (%s)", type(error).__name__)
        await asyncio.sleep(CHECK_SECONDS)
