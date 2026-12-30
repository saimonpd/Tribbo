"""Entorno de Alembic. La conexión sale de .env, nunca de alembic.ini."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, text

import tribbo.core.models  # noqa: F401  (registra las tablas)
from tribbo.core.config import get_settings
from tribbo.core.database import SCHEMA, Base, create_engine

fileConfig(context.config.config_file_name, disable_existing_loggers=False)


def only_our_schema(name: str | None, kind: str, _parents: dict[str, str | None]) -> bool:
    """Ignora los esquemas propios de Supabase (auth, storage…)."""
    return kind != "schema" or name == SCHEMA


def run_migrations(connection: Connection) -> None:
    connection.execute(text("set local statement_timeout = 0"))
    # Debe existir antes de crear la tabla de versiones de Alembic.
    connection.execute(text(f"create schema if not exists {SCHEMA}"))
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        version_table_schema=SCHEMA,
        include_schemas=True,
        include_name=only_our_schema,
    )
    with context.begin_transaction():
        context.run_migrations()


async def main() -> None:
    # Una migración puede tardar más que una consulta de la API.
    engine = create_engine(get_settings(), command_timeout=None)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("El modo --sql no está disponible: las migraciones necesitan conexión.")
asyncio.run(main())
