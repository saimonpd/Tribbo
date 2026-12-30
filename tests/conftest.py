from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from tribbo.core.config import Settings
from tribbo.core.database import SCHEMA, Base


@pytest.fixture
def settings() -> Settings:
    """Configuración inventada: los tests no dependen del .env de nadie."""
    return Settings(
        _env_file=None,
        environment="development",
        discord_bot_token="token",
        discord_client_id=1,
        discord_client_secret="secret",
        discord_redirect_uri="http://localhost:8000/auth/discord/callback",
        discord_guild_id=2,
        discord_admin_role_id=3,
        discord_mod_role_id=4,
        discord_sub_role_id=5,
        discord_stream_alerts_role_id=6,
        twitch_client_id="twitch",
        twitch_client_secret="secret",
        twitch_channel="canal",
        database_url="postgresql+asyncpg://nadie:clave@localhost:1/nada",
        session_secret="s" * 48,
        internal_api_token="i" * 48,
        api_base_url="http://localhost:8000",
    )


@pytest.fixture
async def sessions() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Base de datos en memoria, vacía en cada test."""
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        # SQLite no tiene esquemas.
        execution_options={"schema_translate_map": {SCHEMA: None}},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()
