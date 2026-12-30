import asyncpg
import httpx
import pytest

from tribbo.api.app import create_app
from tribbo.core.database import create_engine, create_session_factory


def client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test")


async def test_health(settings, sessions):
    app = create_app(settings)
    app.state.sessions = sessions
    async with client(app) as http:
        response = await http.get("/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok", "database": "ok"})


async def test_health_without_database_does_not_leak_the_connection(settings, caplog):
    app = create_app(settings)
    engine = create_engine(settings)  # apunta a un puerto cerrado
    app.state.sessions = create_session_factory(engine)
    async with client(app) as http:
        response = await http.get("/health")
    await engine.dispose()
    assert response.status_code == 503
    for private in ("clave", "nadie", "localhost"):
        assert private not in response.text + caplog.text


@pytest.mark.parametrize(
    "failure",
    [asyncpg.InvalidPasswordError, asyncpg.TooManyConnectionsError, TimeoutError],
)
async def test_health_reports_driver_errors_as_unavailable(settings, monkeypatch, caplog, failure):
    """Arranca la app como en producción; solo se simula el driver de Postgres."""

    async def fake_connect(*args, **kwargs):
        raise failure("dato-privado")

    monkeypatch.setattr(asyncpg, "connect", fake_connect)
    app = create_app(settings)
    async with app.router.lifespan_context(app), client(app) as http:
        response = await http.get("/health")
    assert (response.status_code, response.json()) == (
        503,
        {"status": "error", "database": "error"},
    )
    assert "dato-privado" not in caplog.text


@pytest.mark.parametrize(("environment", "status"), [("development", 200), ("production", 404)])
async def test_docs_are_only_available_in_development(settings, environment, status):
    app = create_app(settings.model_copy(update={"environment": environment}))
    async with client(app) as http:
        assert (await http.get("/docs")).status_code == status
        assert (await http.get("/openapi.json")).status_code == status
