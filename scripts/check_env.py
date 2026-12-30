"""Comprueba el archivo .env sin enseñar nunca los valores.

    .venv/bin/python scripts/check_env.py            # formato
    .venv/bin/python scripts/check_env.py --online   # además, prueba cada servicio

Las pruebas con --online solo leen: no cambian nada en Discord, Twitch ni Supabase.
"""

import asyncio
import re
import ssl
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

import httpx
from dotenv import dotenv_values
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

ROOT = Path(__file__).resolve().parent.parent
DISCORD_API = "https://discord.com/api/v10"
SUPABASE_CA = ROOT / "certs/supabase-ca-2021.crt"

ADMINISTRATOR = 1 << 3
NEEDED_PERMISSIONS = {
    "View Audit Log": 1 << 7,
    "View Channels": 1 << 10,
    "Send Messages": 1 << 11,
    "Embed Links": 1 << 14,
    "Read Message History": 1 << 16,
    "Manage Roles": 1 << 28,
}
MEMBERS_INTENT_FLAGS = (1 << 14) | (1 << 15)

Env = Mapping[str, str]


# --- Formato ---


def matches(pattern: str, problem: str) -> Callable[[str], str | None]:
    return lambda value: None if re.fullmatch(pattern, value) else problem


def check_database_url(value: str) -> str | None:
    try:
        url = make_url(value)
    except Exception:  # el error original incluye la cadena con la contraseña
        return "no tiene formato de dirección de base de datos"
    if url.drivername != "postgresql+asyncpg":
        return "debe empezar por postgresql+asyncpg://"
    if not url.password or "PASSWORD" in url.password.upper() or "CONTRASEÑA" in url.password:
        return "falta poner tu contraseña"
    if url.password.startswith("[") and url.password.endswith("]"):
        return "quita los corchetes [ ] de alrededor de la contraseña"
    if not re.fullmatch(r"[a-z0-9.-]+\.supabase\.(com|co)", url.host or ""):
        return "el servidor no parece de Supabase (¿hay un símbolo raro en la contraseña?)"
    if url.port == 6543:
        return "es la cadena Transaction pooler; usa Session pooler (puerto 5432)"
    return None


discord_id = matches(r"\d{17,20}", "debe ser un ID de Discord: solo números, de 17 a 20 cifras")
long_secret = matches(r"\S{32,}", "es demasiado corta: genera una con el comando de la guía")

FORMATS: dict[str, Callable[[str], str | None]] = {
    "ENVIRONMENT": matches("development|production", "debe ser development o production"),
    "DISCORD_BOT_TOKEN": matches(r"[\w-]+\.[\w-]+\.[\w-]+", "no parece un token de bot"),
    "DISCORD_CLIENT_ID": discord_id,
    "DISCORD_REDIRECT_URI": matches(
        r"https?://\S+/auth/discord/callback", "debe terminar en /auth/discord/callback"
    ),
    "DISCORD_GUILD_ID": discord_id,
    "DISCORD_ADMIN_ROLE_ID": discord_id,
    "DISCORD_MOD_ROLE_ID": discord_id,
    "DISCORD_SUB_ROLE_ID": discord_id,
    "DISCORD_STREAM_ALERTS_ROLE_ID": discord_id,
    "TWITCH_CHANNEL": matches(r"\w{3,25}", "debe ser solo el nombre, sin twitch.tv/"),
    "DATABASE_URL": check_database_url,
    "SESSION_SECRET": long_secret,
    "INTERNAL_API_TOKEN": long_secret,
    "API_BASE_URL": matches(r"https?://[^\s/]+", "debe ser como http://localhost:8000"),
}


def check_format(env: Env, expected: list[str]) -> dict[str, str]:
    """Devuelve los problemas encontrados, por variable y sin incluir valores."""
    problems = {}
    for name in expected:
        value = env.get(name) or ""
        if not value:
            problems[name] = "está vacía o no existe"
        elif name in FORMATS and (problem := FORMATS[name](value)):
            problems[name] = problem

    # El ID del servidor también es el del rol @everyone: usarlo como rol daría acceso a todos.
    ids = [n for n in expected if n == "DISCORD_GUILD_ID" or n.endswith("_ROLE_ID")]
    for group in (ids, ["SESSION_SECRET", "INTERNAL_API_TOKEN"]):
        seen: dict[str, str] = {}
        for name in group:
            value = env.get(name) or ""
            if value in seen:
                problems.setdefault(name, f"repite el valor de {seen[value]}")
            elif value:
                seen[value] = name
    return problems


# --- Pruebas con los servicios ---


def report(ok: bool, message: str) -> bool:
    print(f"  {'✓' if ok else '✗'} {message}")
    return ok


def check_discord(env: Env, http: httpx.Client) -> bool:
    headers = {"Authorization": f"Bot {env['DISCORD_BOT_TOKEN']}"}

    def get(path: str) -> httpx.Response:
        return http.get(f"{DISCORD_API}{path}", headers=headers)

    response = get("/applications/@me")
    if not report(response.is_success, f"Token del bot (respuesta {response.status_code})"):
        return False
    app = response.json()
    results = [
        report(app["id"] == env["DISCORD_CLIENT_ID"], "El Client ID es el de este bot"),
        report(bool(app.get("flags", 0) & MEMBERS_INTENT_FLAGS), "Server Members Intent activado"),
        report(
            env["DISCORD_REDIRECT_URI"] in app.get("redirect_uris", []),
            "Redirect añadido en el portal",
        ),
    ]

    response = http.post(
        f"{DISCORD_API}/oauth2/token",
        data={"grant_type": "client_credentials", "scope": "identify"},
        auth=(env["DISCORD_CLIENT_ID"], env["DISCORD_CLIENT_SECRET"]),
    )
    results.append(report(response.is_success, f"Client Secret (respuesta {response.status_code})"))

    guild = f"/guilds/{env['DISCORD_GUILD_ID']}"
    response = get(f"{guild}/roles")
    if not report(response.is_success, f"El bot está en el servidor ({response.status_code})"):
        return False
    roles = {role["id"]: role for role in response.json()}
    member = get(f"{guild}/members/{app['bot']['id']}").raise_for_status().json()

    names = [n for n in env if n.startswith("DISCORD_") and n.endswith("_ROLE_ID")]
    for name in names:
        results.append(report(env[name] in roles, f"{name} existe en el servidor"))

    own = [roles[i] for i in [*member["roles"], env["DISCORD_GUILD_ID"]] if i in roles]
    top = max(role["position"] for role in own)
    permissions = 0
    for role in own:
        permissions |= int(role["permissions"])
    is_admin = bool(permissions & ADMINISTRATOR)
    results.append(report(not is_admin, "El bot no tiene permiso de Administrador"))
    missing = [n for n, bit in NEEDED_PERMISSIONS.items() if not permissions & bit]
    if not is_admin:
        detail = f" (faltan: {', '.join(missing)})" if missing else ""
        results.append(report(not missing, f"Permisos del bot{detail}"))

    for name, above in (
        ("DISCORD_STREAM_ALERTS_ROLE_ID", True),
        ("DISCORD_ADMIN_ROLE_ID", False),
        ("DISCORD_MOD_ROLE_ID", False),
    ):
        if role := roles.get(env[name]):
            ok = top > role["position"] if above else top < role["position"]
            place = "por encima" if above else "por debajo"
            results.append(report(ok, f"El rol del bot está {place} de {name}"))
    return all(results)


def check_twitch(env: Env, http: httpx.Client) -> bool:
    response = http.post(
        "https://id.twitch.tv/oauth2/token",
        data={
            "client_id": env["TWITCH_CLIENT_ID"],
            "client_secret": env["TWITCH_CLIENT_SECRET"],
            "grant_type": "client_credentials",
        },
    )
    if not report(response.is_success, f"Claves de Twitch (respuesta {response.status_code})"):
        return False
    response = http.get(
        "https://api.twitch.tv/helix/users",
        params={"login": env["TWITCH_CHANNEL"]},
        headers={
            "Authorization": f"Bearer {response.json()['access_token']}",
            "Client-Id": env["TWITCH_CLIENT_ID"],
        },
    )
    found = response.json().get("data", []) if response.is_success else []
    if not report(bool(found), "El canal existe"):
        return False
    kind = found[0]["broadcaster_type"]
    return report(kind in {"affiliate", "partner"}, "El canal es Afiliado o Partner")


async def check_database(env: Env) -> bool:
    # Sin esto, asyncpg aceptaría enviar la contraseña sin cifrar o a un servidor falso.
    tls = ssl.create_default_context(cafile=SUPABASE_CA)
    engine = create_async_engine(env["DATABASE_URL"], connect_args={"timeout": 15, "ssl": tls})
    try:
        async with engine.connect() as connection:
            await connection.execute(text("select 1"))
        return report(True, "Conexión con la base de datos")
    finally:
        await engine.dispose()


def check_online(env: Env) -> bool:
    results = []
    with httpx.Client(timeout=15) as http:
        for title, check in (
            ("Discord", lambda: check_discord(env, http)),
            ("Twitch", lambda: check_twitch(env, http)),
            ("Supabase", lambda: asyncio.run(check_database(env))),
        ):
            print(f"\n{title}")
            try:
                results.append(check())
            except Exception as error:  # solo el tipo: el mensaje puede llevar datos privados
                results.append(report(False, f"No se ha podido probar ({type(error).__name__})"))
    return all(results)


def main() -> int:
    path = ROOT / ".env"
    if not path.exists():
        print("No existe .env. Créalo con: cp .env.example .env")
        return 1
    expected = list(dotenv_values(ROOT / ".env.example"))
    env = {name: value or "" for name, value in dotenv_values(path).items()}

    problems = check_format(env, expected)
    print("Formato")
    for name in expected:
        report(name not in problems, f"{name}: {problems.get(name, 'bien')}")
    if extra := len(set(env) - set(expected)):
        # Sin nombres: una clave pegada en una línea suelta aparecería aquí como nombre.
        print(f"  Hay {extra} líneas que no corresponden a ninguna variable de .env.example")
    if path.stat().st_mode & 0o077:
        print("  Otros usuarios del equipo pueden leer .env. Se arregla con: chmod 600 .env")

    if "--online" not in sys.argv:
        return 1 if problems else 0
    if problems:
        print("\nArregla el formato antes de probar los servicios.")
        return 1
    return 0 if check_online(env) else 1


if __name__ == "__main__":
    sys.exit(main())
