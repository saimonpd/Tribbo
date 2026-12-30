"""Aplicación FastAPI: API y web.

.venv/bin/uvicorn tribbo.api.app:create_app --factory --reload --no-access-log
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware

from tribbo.api import auth, internal
from tribbo.api.discord import DiscordClient, DiscordError
from tribbo.api.maintenance import run_daily
from tribbo.api.raffles import RaffleService
from tribbo.api.twitch import TwitchClient, watch
from tribbo.core.config import Settings, get_settings
from tribbo.core.database import create_engine, create_session_factory
from tribbo.core.raffles import RaffleError
from tribbo.web import pages
from tribbo.web.rendering import FOLDER, PageError, show_page_error

logger = logging.getLogger(__name__)

MAX_BODY = 100_000
SECURITY_HEADERS = {
    # Solo se carga lo que sirve la propia web, más el reproductor de Twitch, y nadie puede
    # incrustarla en otra.
    "Content-Security-Policy": (
        "default-src 'self'; frame-src https://player.twitch.tv; base-uri 'none'; "
        "object-src 'none'; "
        "form-action 'self'; frame-ancestors 'none'"
    ),
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
}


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


async def limit_body(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Rechaza cuerpos enormes antes de leerlos: se cargan en memoria sin mirar quién los manda."""
    size = request.headers.get("content-length", "0")
    if "transfer-encoding" in request.headers or not size.isdecimal() or int(size) > MAX_BODY:
        return Response(status_code=status.HTTP_413_CONTENT_TOO_LARGE)
    return await call_next(request)


async def add_security_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    # La documentación de FastAPI, solo en desarrollo, carga sus estilos de un CDN.
    if request.url.path != request.app.docs_url:
        response.headers.update(SECURITY_HEADERS)
    if not request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


async def show_not_found(request: Request, error: HTTPException) -> Response:
    if request.url.path.startswith(internal.PREFIX):  # quien pregunta es el bot
        return JSONResponse({"detail": error.detail}, error.status_code)
    page = PageError(
        error.status_code, "Esta página no existe", "Puede que el enlace esté mal escrito."
    )
    return await show_page_error(request, page)


async def show_discord_error(request: Request, error: DiscordError) -> Response:
    logger.error("Fallo al hablar con Discord: %s", error)
    if request.url.path.startswith(internal.PREFIX):
        return JSONResponse({"detail": "Discord no nos responde. Prueba en un minuto."}, 503)
    page = PageError(503, "Discord no nos responde", "Prueba otra vez en un minuto.")
    return await show_page_error(request, page)


async def show_unexpected_error(request: Request, _error: Exception) -> HTMLResponse:
    """El error completo queda en el log; aquí no se enseña nada de él."""
    error = PageError(500, "Algo se ha roto", "Es cosa nuestra. Prueba otra vez en un rato.")
    response = await show_page_error(request, error)
    # Esta respuesta no pasa por add_security_headers.
    response.headers.update(SECURITY_HEADERS)
    return response


async def show_raffle_error(request: Request, error: RaffleError) -> Response:
    if request.url.path.startswith(internal.PREFIX):
        return JSONResponse({"detail": str(error)}, 409)
    return await show_page_error(request, PageError(409, "No se puede hacer", str(error)))


@asynccontextmanager
async def running(*loops: Coroutine[None, None, None]) -> AsyncIterator[None]:
    """Mantiene tareas de fondo mientras la API está encendida."""
    tasks = [asyncio.create_task(loop) for loop in loops]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        app.state.sessions = create_session_factory(engine)
        async with httpx.AsyncClient(timeout=10) as http:
            app.state.discord = DiscordClient(settings, http)
            app.state.raffles = RaffleService(settings, app.state.sessions, app.state.discord)
            loops = (
                run_daily(app.state.sessions),
                app.state.raffles.run(),
                watch(TwitchClient(settings, http), app.state.sessions),
            )
            async with running(*loops):
                yield
        await engine.dispose()

    is_development = settings.environment == "development"
    app = FastAPI(
        title="Tribbo",
        lifespan=lifespan,
        # La documentación interactiva solo hace falta mientras se desarrolla.
        openapi_url="/openapi.json" if is_development else None,
        docs_url="/docs" if is_development else None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret.get_secret_value(),
        session_cookie="tribbo_session",
        max_age=auth.SESSION_SECONDS,
        same_site="lax",
        https_only=settings.discord_redirect_uri.startswith("https://"),
    )
    app.middleware("http")(limit_body)
    app.middleware("http")(add_security_headers)
    app.add_exception_handler(404, show_not_found)
    app.add_exception_handler(405, show_not_found)
    app.add_exception_handler(Exception, show_unexpected_error)
    app.add_exception_handler(PageError, show_page_error)
    app.add_exception_handler(DiscordError, show_discord_error)
    app.add_exception_handler(RaffleError, show_raffle_error)

    app.get("/health")(health)
    app.include_router(internal.router)
    app.include_router(auth.router)
    app.include_router(pages.router)
    app.mount("/static", StaticFiles(directory=FOLDER / "static"), name="static")
    return app
