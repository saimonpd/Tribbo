"""Un Discord y una API de mentira. discord.py es el de verdad y recibe datos como los reales."""

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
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
RAFFLES_CHANNEL = 51
STREAMS_CHANNEL = 52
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
            "raffles_channel_id": str(RAFFLES_CHANNEL),
            "streams_channel_id": None,
        }
        self.tasks: list[dict[str, Any]] = []
        self.finished: list[int] = []
        self.raffles: dict[int, dict[str, Any]] = {}
        self.join_result = "joined"
        # Respuestas de error por ruta, y lo que pide el bot sobre los sorteos.
        self.errors: dict[str, httpx.Response] = {}
        self.raffle_calls: list[tuple[str, dict[str, Any]]] = []

    def add_task(self, kind: str, *, age: timedelta = timedelta(), **payload: Any) -> int:
        task_id = len(self.tasks) + 1
        created_at = (datetime.now(UTC) - age).isoformat()
        task = {"id": task_id, "kind": kind, "payload": payload, "created_at": created_at}
        self.tasks.append(task)
        return task_id

    def refuse(self, path: str, status: int, detail: str = "Motivo de la API") -> None:
        self.errors[f"/internal{path}"] = httpx.Response(status, json={"detail": detail})

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path != "/internal/tasks":  # se piden cada 3 segundos y taparían las demás
            self.calls.append(path)
        if self.down:
            raise httpx.ConnectError("caída", request=request)
        if path in self.errors:
            return self.errors[path]
        if path.startswith("/internal/tasks"):
            return self._handle_task(path)
        if path.startswith(("/internal/raffles", "/internal/draws")):
            body = json.loads(request.content) if request.content else None
            return self._handle_raffle(path.removeprefix("/internal"), body)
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

    def _handle_task(self, path: str) -> httpx.Response:
        if path == "/internal/tasks":
            pending = [task for task in self.tasks if task["id"] not in self.finished]
            return httpx.Response(200, json=pending[:20])
        self.finished.append(int(path.split("/")[-2]))
        return httpx.Response(204)

    def _handle_raffle(self, path: str, body: dict[str, Any] | None) -> httpx.Response:
        if body is None:
            if path == "/raffles":
                newest_first = sorted(self.raffles.values(), key=lambda raffle: -raffle["id"])
                empty = {"entries": 0, "draws": []}
                return httpx.Response(200, json=[raffle | empty for raffle in newest_first])
            return httpx.Response(200, json=self.raffles[int(path.split("/")[-1])])
        self.raffle_calls.append((path, body))
        if path.endswith("/entries"):
            raffle = self.raffles[int(path.split("/")[-2])]
            raffle["entries"] += self.join_result == "joined"
            return httpx.Response(200, json={"result": self.join_result})
        if path.endswith("/message"):
            self.raffles[int(path.split("/")[-2])] |= body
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
        self.edits: list[dict[str, Any]] = []
        self.edit_error: Exception | None = None
        # Lo que ve quien usa un botón o un comando.
        self.answers: list[dict[str, Any]] = []
        methods = ("send_message", "edit_message", "add_role", "remove_role", "get_audit_logs")
        for method in methods:
            setattr(bot.http, method, getattr(self, method))

    # Peticiones del bot a Discord

    async def send_message(self, channel_id: int, *, params: Any) -> dict[str, Any]:
        if self.send_error:
            raise self.send_error
        self.sent.append({"channel_id": channel_id} | params.payload)
        return message(10_000 + len(self.sent), channel_id, params.payload)

    async def edit_message(
        self, channel_id: int, message_id: int, *, params: Any
    ) -> dict[str, Any]:
        if self.edit_error:
            raise self.edit_error
        self.edits.append({"channel_id": channel_id, "id": message_id} | params.payload)
        return message(message_id, channel_id, params.payload)

    async def answer(self, route: Any, _session: Any = None, **options: Any) -> dict[str, Any]:
        """Sustituye a la parte de discord.py que responde a los botones y los comandos."""
        payload = options.get("payload") or {}
        if route.path.endswith("/callback"):
            payload = {"type": payload["type"]} | (payload.get("data") or {})
        message_id = 20_000 + len(self.answers)
        self.answers.append({"id": message_id} | payload)
        if route.path.endswith("/callback"):
            return {"interaction": {"id": "1", "type": 3}}
        return message(message_id, RAFFLES_CHANNEL, payload)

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

    async def press(self, custom_id: str, *, member_id: int = 100, message_id: int = 77) -> None:
        """Pulsa un botón. El mensaje puede ser de antes de que arrancara este bot."""
        button = {"type": 2, "style": 1, "label": "x", "custom_id": custom_id}
        content = {"components": [{"type": 1, "components": [button]}]}
        await self._interact(
            3,
            member_id,
            {"component_type": 2, "custom_id": custom_id},
            message=message(message_id, RAFFLES_CHANNEL, content),
        )

    async def command(self, name: str, *, member_id: int = MODERATOR, **options: Any) -> None:
        """Usa `/sorteo`. Con `focused` pide el autocompletado de esa opción."""
        focused = options.pop("focused", None)
        kinds = {bool: 5, int: 4, str: 3}
        given = [
            {"name": key, "type": kinds[type(value)], "value": value}
            | ({"focused": True} if key == focused else {})
            for key, value in options.items()
        ]
        data = {
            "id": "5",
            "name": "sorteo",
            "type": 1,
            "guild_id": str(HOME),
            "options": [{"name": name, "type": 1, "options": given}],
        }
        await self._interact(4 if focused else 2, member_id, data)

    async def _interact(
        self, kind: int, member_id: int, data: dict[str, Any], **extra: Any
    ) -> None:
        self.state.parse_interaction_create(
            {
                "id": "1",
                "application_id": str(BOT),
                "type": kind,
                "token": "x",
                "version": 1,
                "guild_id": str(HOME),
                "channel_id": str(RAFFLES_CHANNEL),
                "member": member(member_id) | {"permissions": "0"},
                "data": data,
                "attachment_size_limit": 0,
                "entitlements": [],
            }
            | extra
        )
        await settle()

    def connect(self) -> None:
        self.state.dispatch("connect")

    def mention_ids(self) -> list[list[str]]:
        return [message["allowed_mentions"].get("users", []) for message in self.sent]


def message(message_id: int, channel_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(message_id),
        "channel_id": str(channel_id),
        "author": user(BOT, bot=True),
        "content": payload.get("content") or "",
        "components": payload.get("components") or [],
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


def raffle(raffle_id: int = 7, **fields: Any) -> dict[str, Any]:
    """Un sorteo abierto, como lo cuenta la API."""
    return {
        "id": raffle_id,
        "prize": "Taza",
        "description": "",
        "status": "open",
        "subs_only": False,
        "winners": 1,
        "claim_hours": None,
        "ends_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
        "channel_id": None,
        "message_id": None,
        "entries": 0,
        "draws": [],
    } | fields


def draw(draw_id: int, member_id: int, **fields: Any) -> dict[str, Any]:
    empty = {"claim_until": None, "claimed_at": None, "replaced_at": None}
    return {"id": draw_id, "member_id": str(member_id)} | empty | fields


def button_ids(sent: dict[str, Any]) -> list[str]:
    return re.findall(r'"custom_id": "([^"]+)"', json.dumps(sent.get("components")))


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
