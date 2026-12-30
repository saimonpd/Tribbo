"""Conexión con Postgres. Solo la API la usa; el bot pasa siempre por la API."""

import ssl
from typing import Any

from sqlalchemy import MetaData, event
from sqlalchemy.engine import ExceptionContext
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from tribbo.core.config import ROOT, Settings

# Esquema privado: la API pública de Supabase solo enseña `public`.
SCHEMA = "tribbo"
SUPABASE_CA = ROOT / "certs/supabase-ca-2021.crt"


class Base(DeclarativeBase):
    metadata = MetaData(
        schema=SCHEMA,
        # Nombres fijos para poder cambiar o borrar las restricciones en futuras migraciones.
        naming_convention={
            "ix": "%(table_name)s_%(column_0_N_name)s_idx",
            "uq": "%(table_name)s_%(column_0_N_name)s_key",
            "ck": "%(table_name)s_%(constraint_name)s_check",
            "fk": "%(table_name)s_%(column_0_N_name)s_fkey",
            "pk": "%(table_name)s_pkey",
        },
    )


def create_engine(settings: Settings, *, command_timeout: float | None = 30) -> AsyncEngine:
    engine = create_async_engine(
        settings.database_url.get_secret_value(),
        # El plan gratis reparte pocas conexiones entre todos los procesos.
        pool_size=5,
        max_overflow=2,
        pool_pre_ping=True,
        pool_recycle=300,
        # Los errores no deben incluir datos de la comunidad (ver también hide_row_data).
        hide_parameters=True,
        connect_args={
            # Verifica que el servidor es el de Supabase y cifra la conexión.
            "ssl": ssl.create_default_context(cafile=SUPABASE_CA),
            "timeout": 10,
            "command_timeout": command_timeout,
        },
    )
    event.listen(engine.sync_engine, "connect", limit_idle_transactions)
    event.listen(engine.sync_engine, "handle_error", hide_row_data)
    return engine


def limit_idle_transactions(connection: Any, _record: Any) -> None:
    """Corta las transacciones abandonadas, que retienen bloqueos.

    Se fija al conectar porque el pooler de Supabase ignora los parámetros de arranque.
    """
    connection.run_async(
        lambda driver: driver.execute("set idle_in_transaction_session_timeout = '30s'")
    )


def hide_row_data(context: ExceptionContext) -> None:
    """Quita de los errores el DETAIL de Postgres, que incluye los valores de la fila."""
    error: BaseException | None = context.original_exception
    while error is not None:
        if getattr(error, "detail", None):
            error.detail = None
        error = error.__cause__


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
