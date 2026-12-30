"""Un Discord y una API de mentira. discord.py es el de verdad y recibe datos como los reales."""

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import discord
import httpx

from tribbo.bot.client import TribboBot

BOT = 1  # el resto de IDs salen de la configuración inventada de tests/conftest.py
HOME = 2
ALERTS_ROLE = 6
WELCOME_ROLE = 7
OTHER_ROLE = 8
CHANNEL = 50
MODERATOR = 900
OTHER_GUILD = 999
NOW = datetime(2027, 1, 1, 12, tzinfo=UTC)

real_sleep = asyncio.sleep


async def settle() -> None:
    """Deja avanzar todas las tareas que no estén esperando a que pase el tiempo."""
    for _ in range(60):
        await real_sleep(0)


class Clock:
    """Las esperas solo terminan cuando el test adelanta el reloj."""

    def __init__(self) -> None:
        self.now = 0.0
        self.waits: list[float] = []
        self._sleeping: list[tuple[float, asyncio.Event]] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        event = asyncio.Event()
        self._sleeping.append((self.now + seconds, event))
        await event.wait()

    async def advance(self, seconds: float) -> None:
        await settle()
        end = self.now + seconds
        while due := [item for item in self._sleeping if item[0] <= end]:
            item = min(due, key=lambda item: item[0])
            self._sleeping.remove(item)
            self.now = item[0]
            item[1].set()
            await settle()
        self.now = end
        await settle()


class FakeApi:
    def __init__(self) -> None:
        self.down = False
        self.rejected: set[str] = set()
        self.events: list[tuple[str, str]] = []
        self.audit: dict[int, dict[str, Any]] = {}
        self.calls: list[str] = []
        self.settings: dict[str, Any] = {
            "welcome_channel_id": str(CHANNEL),
            "welcome_role_id": str(WELCOME_ROLE),
            "welcome_message": "¡Hola, {nombre}! Esto es {servidor}.",
            "raffles_channel_id": None,
            "streams_channel_id": None,
        }

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if self.down:
            raise httpx.ConnectError("caída", request=request)
        if path == "/internal/settings":
            return httpx.Response(200, json=self.settings)
        if path == "/internal/audit/last":
            last = max(self.audit, default=None)
            return httpx.Response(200, json={"discord_entry_id": last and str(last)})
        body = json.loads(request.content)
        if path == "/internal/members/events":
            self.events.append((body["kind"], body["member_id"]))
        elif body["discord_entry_id"] in self.rejected:
            return httpx.Response(422)
        else:
            self.audit.setdefault(int(body["discord_entry_id"]), body)
        return httpx.Response(204)


class FakeDiscord:
    """Lo que haría Discord: manda eventos al bot y apunta lo que el bot le pide."""

    def __init__(self, bot: TribboBot) -> None:
        self.bot = bot
        self.state = bot._connection
        self.sent: list[dict[str, Any]] = []
        self.role_changes: list[tuple[str, int, int]] = []
        self.role_error: Exception | None = None
        self.send_error: Exception | None = None
        self.audit_error: Exception | None = None
        self.audit_log: list[dict[str, Any]] = []
        self.audit_requests = 0
        for method in ("send_message", "add_role", "remove_role", "get_audit_logs"):
            setattr(bot.http, method, getattr(self, method))

    # Peticiones del bot a Discord

    async def send_message(self, channel_id: int, *, params: Any) -> dict[str, Any]:
        if self.send_error:
            raise self.send_error
        self.sent.append({"channel_id": channel_id} | params.payload)
        return {
            "id": str(10_000 + len(self.sent)),
            "channel_id": str(channel_id),
            "author": user(BOT, bot=True),
            "content": params.payload["content"],
            "timestamp": NOW.isoformat(),
            "edited_timestamp": None,
            "tts": False,
            "mention_everyone": False,
            "mentions": [],
            "mention_roles": [],
            "attachments": [],
            "embeds": [],
            "pinned": False,
            "type": 0,
        }

    async def add_role(self, _guild: int, member: int, role: int, *, reason: str) -> None:
        self._change_role("add", member, role)

    async def remove_role(self, _guild: int, member: int, role: int, *, reason: str) -> None:
        self._change_role("remove", member, role)

    def _change_role(self, change: str, member: int, role: int) -> None:
        if self.role_error:
            raise self.role_error
        self.role_changes.append((change, member, role))

    async def get_audit_logs(
        self, _guild: int, *, limit: int, before: int | None = None, **_options: Any
    ) -> dict[str, Any]:
        self.audit_requests += 1
        if self.audit_error:
            raise self.audit_error
        newest_first = sorted(self.audit_log, key=lambda entry: -int(entry["id"]))
        entries = [e for e in newest_first if before is None or int(e["id"]) < before]
        return {"audit_log_entries": entries[:limit]}

    # Eventos de Discord al bot

    def join(
        self, member_id: int, *, pending: bool = False, bot: bool = False, guild: int = HOME
    ) -> None:
        self.state.parse_guild_member_add(
            {"guild_id": str(guild), **member(member_id, pending=pending, bot=bot)}
        )

    def accept_rules(self, member_id: int) -> None:
        self.state.parse_guild_member_update({"guild_id": str(HOME), **member(member_id)})

    def leave(self, member_id: int, *, bot: bool = False, guild: int = HOME) -> None:
        self.state.parse_guild_member_remove(
            {"guild_id": str(guild), "user": user(member_id, bot=bot)}
        )

    def moderate(self, payload: dict[str, Any], *, live: bool = True, guild: int = HOME) -> None:
        """Una acción de moderación. Con `live=False` pasa sin que el bot esté conectado."""
        if guild == HOME:
            self.audit_log.append(payload)
        if live:
            self.state.parse_guild_audit_log_entry_create({"guild_id": str(guild), **payload})

    def connect(self) -> None:
        self.state.dispatch("connect")

    def mention_ids(self) -> list[list[str]]:
        return [message["allowed_mentions"].get("users", []) for message in self.sent]


def user(user_id: int, *, bot: bool = False) -> dict[str, Any]:
    return {
        "id": str(user_id),
        "username": f"persona{user_id}",
        "discriminator": "0",
        "avatar": None,
        "bot": bot,
    }


def member(member_id: int, *, pending: bool = False, bot: bool = False) -> dict[str, Any]:
    return {
        "user": user(member_id, bot=bot),
        "roles": [],
        "joined_at": NOW.isoformat(),
        "pending": pending,
        "flags": 0,
        "deaf": False,
        "mute": False,
    }


def guild(guild_id: int) -> dict[str, Any]:
    names = {ALERTS_ROLE: "Avisos", WELCOME_ROLE: "Gente nueva", OTHER_ROLE: "VIP"}
    roles = [
        {
            "id": str(role_id),
            "name": name,
            "permissions": "0",
            "position": 1,
            "color": 0,
            "colors": {"primary_color": 0, "secondary_color": None, "tertiary_color": None},
            "hoist": False,
            "managed": False,
            "mentionable": False,
            "flags": 0,
        }
        for role_id, name in {guild_id: "@everyone", **names}.items()
    ]
    channel = {"id": str(CHANNEL), "name": "bienvenida", "type": 0, "position": 0}
    return {
        "id": str(guild_id),
        "name": "La Tribu",
        "roles": roles,
        "channels": [channel | {"permission_overwrites": []}],
        "members": [],
        "member_count": 0,
    }


def http_error(kind: type[discord.HTTPException], status: int, code: int) -> Exception:
    return kind(SimpleNamespace(status=status, reason=""), {"code": code, "message": ""})


def entry_id(minutes: int = 0) -> int:
    """ID como los de Discord, que llevan dentro la fecha: `minutes` después de ahora."""
    return discord.utils.time_snowflake(datetime.now(UTC)) + (minutes * 60_000 << 22)
