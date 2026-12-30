import ssl

import asyncpg
import pytest
from sqlalchemy.exc import SQLAlchemyError

from tribbo.core.database import create_engine


async def test_connection_always_verifies_the_server(settings, monkeypatch):
    received = {}

    async def fake_connect(*args, **kwargs):
        received.update(kwargs)
        raise asyncpg.InterfaceError("sin red en los tests")

    monkeypatch.setattr(asyncpg, "connect", fake_connect)
    engine = create_engine(settings)
    with pytest.raises(SQLAlchemyError):
        async with engine.connect():
            pass
    await engine.dispose()

    context = received["ssl"]
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname
