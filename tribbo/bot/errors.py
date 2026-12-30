"""Fallos al hablar con Discord."""

import aiohttp
import discord

# discord.py deja salir los cortes de red con el error original, sin convertirlo.
DISCORD_ERRORS = (discord.HTTPException, aiohttp.ClientError, OSError)


def describe(error: Exception) -> str:
    """Para el log: el código de Discord o el tipo de corte, sin datos de nadie."""
    if isinstance(error, discord.HTTPException):
        return f"código {error.code}"
    return type(error).__name__
