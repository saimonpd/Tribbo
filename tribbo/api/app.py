"""Aplicación FastAPI.

.venv/bin/uvicorn tribbo.api.app:create_app --factory --reload
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request, Response, status
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from tribbo.api.maintenance import run_daily
from tribbo.core.config import Settings, get_settings
from tribbo.core.database import create_engine, create_session_factory

logger = logging.getLogger(__name__)


async def health(request: Request, response: Response) -> dict[str, str]:
    """Indica si la API y la base de datos responden."""
    try:
        async with request.app.state.sessions() as session:
            await session.execute(text("select 1"))
    except (SQLAlchemyError, OSError) as error:
        # Solo el tipo: el mensaje puede incluir datos de la conexión.
        logger.error("La base de datos no responde (%s)", type(error).__name__)
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "error", "database": "error"}
    return {"status": "ok", "database": "ok"}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        app.state.sessions = create_session_factory(engine)
        cleaning = asyncio.create_task(run_daily(app.state.sessions))
        yield
        cleaning.cancel()
        with suppress(asyncio.CancelledError):
            await cleaning
        await engine.dispose()

    is_development = settings.environment == "development"
    app = FastAPI(
        title="Tribbo",
        lifespan=lifespan,
        # La documentación interactiva solo hace falta mientras se desarrolla.
        openapi_url="/openapi.json" if is_development else None,
    )
    app.get("/health")(health)
    return app
