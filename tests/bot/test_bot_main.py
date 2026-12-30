"""Arranque y apagado del proceso."""

import asyncio
import os
import signal
import sys

import discord
import pytest

from tribbo.bot import __main__ as main_module
from tribbo.bot.client import TribboBot


@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM])
async def test_stop_signals_close_the_bot(settings, monkeypatch, stop):
    closed = []
    real_close = TribboBot.close

    async def start(_bot, _token):
        os.kill(os.getpid(), stop)
        await asyncio.Event().wait()

    async def close(bot):
        closed.append(True)
        await real_close(bot)

    monkeypatch.setattr(TribboBot, "start", start)
    monkeypatch.setattr(TribboBot, "close", close)
    async with asyncio.timeout(5):
        await main_module.run(settings, sync_commands=False)
    assert closed == [True]


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (discord.LoginFailure("clave"), "DISCORD_BOT_TOKEN"),
        (discord.PrivilegedIntentsRequired(None), "Server Members Intent"),
    ],
)
def test_configuration_errors_are_explained(settings, monkeypatch, caplog, error, text):
    async def run(_config, *, sync_commands):
        raise error

    monkeypatch.setattr(sys, "argv", ["tribbo.bot"])
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "run", run)
    monkeypatch.setattr(discord.utils, "setup_logging", lambda **_options: None)
    assert main_module.main() == main_module.CONFIG_ERROR
    assert text in caplog.text
