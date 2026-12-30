"""Arranca el bot.

.venv/bin/python -m tribbo.bot          # uso normal
.venv/bin/python -m tribbo.bot --sync   # además registra los comandos de barra en Discord

`--sync` solo hace falta cuando se añade, quita o cambia un comando.
"""

import argparse
import asyncio
import logging
import signal
import sys
from contextlib import suppress

import discord

from tribbo.bot.api import ApiClient, create_http
from tribbo.bot.client import TribboBot
from tribbo.core.config import Settings, get_settings

logger = logging.getLogger("tribbo.bot")

# Hay que arreglar la configuración: systemd no debe reiniciar el bot en bucle.
CONFIG_ERROR = 78


async def run(config: Settings, *, sync_commands: bool) -> None:
    async with (
        create_http(config) as http,
        TribboBot(config, ApiClient(http), sync_commands=sync_commands) as bot,
    ):
        running = asyncio.create_task(bot.start(config.discord_bot_token.get_secret_value()))
        # systemd para los servicios con SIGTERM, que por defecto corta sin cerrar nada.
        for stop in (signal.SIGINT, signal.SIGTERM):
            asyncio.get_running_loop().add_signal_handler(stop, running.cancel)
        with suppress(asyncio.CancelledError):
            await running
    logger.info("Bot apagado")


def main() -> int:
    parser = argparse.ArgumentParser(prog="tribbo.bot", description="Bot de Discord de Tribbo")
    parser.add_argument(
        "--sync", action="store_true", help="registra los comandos de barra en el servidor"
    )
    options = parser.parse_args()
    discord.utils.setup_logging(level=logging.INFO)
    # Apunta una línea por petición: mucho ruido y ningún dato útil.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        asyncio.run(run(get_settings(), sync_commands=options.sync))
    except discord.LoginFailure:
        logger.error("Discord no acepta la clave del bot. Revisa DISCORD_BOT_TOKEN.")
        return CONFIG_ERROR
    except discord.PrivilegedIntentsRequired:
        logger.error("Activa «Server Members Intent» en la página del bot en Discord.")
        return CONFIG_ERROR
    return 0


if __name__ == "__main__":
    sys.exit(main())
