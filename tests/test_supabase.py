"""Pruebas contra la base de datos de desarrollo real. No dejan datos.

.venv/bin/python -m pytest -m supabase
"""

import traceback
from datetime import UTC, datetime, timedelta

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tribbo.core import audit, member_events, raffles, stats
from tribbo.core.audit import Filters
from tribbo.core.config import get_settings
from tribbo.core.database import SCHEMA, Base, create_engine, create_session_factory
from tribbo.core.members import Member
from tribbo.core.raffles import JoinResult, RaffleData

pytestmark = pytest.mark.supabase


@pytest.fixture
async def engine():
    settings = get_settings()
    if settings.environment != "development":
        pytest.exit("Estos tests no se lanzan contra producción.", returncode=1)
    engine = create_engine(settings)
    yield engine
    await engine.dispose()


async def test_migrations_match_the_models(engine):
    def differences(connection):
        options = {
            "version_table_schema": SCHEMA,
            "include_schemas": True,
            "include_name": lambda name, kind, _: kind != "schema" or name == SCHEMA,
        }
        return compare_metadata(MigrationContext.configure(connection, opts=options), Base.metadata)

    async with engine.connect() as connection:
        assert await connection.run_sync(differences) == []


async def test_supabase_public_api_cannot_reach_our_tables(engine):
    query = text("""
        select c.relname, c.relrowsecurity,
               has_schema_privilege('anon', n.oid, 'usage')
               or has_schema_privilege('authenticated', n.oid, 'usage') as is_reachable
        from pg_class c join pg_namespace n on n.oid = c.relnamespace
        where n.nspname = :schema and c.relkind in ('r', 'p')
    """)
    async with engine.connect() as connection:
        tables = (await connection.execute(query, {"schema": SCHEMA})).all()
    assert {t.relname for t in tables} >= {"audit_entries", "alembic_version"}
    assert [t.relname for t in tables if not t.relrowsecurity or t.is_reachable] == []


async def test_audit_on_postgres(engine):
    async with create_session_factory(engine)() as session:
        entry = audit.record(session, source="web", action="test", details={"a": [1, "ñ"]})
        await session.flush()
        await session.refresh(entry)
        assert entry.id > 0
        assert entry.created_at.tzinfo is not None
        assert entry.details == {"a": [1, "ñ"]}
        await audit.delete_expired(session)
        await session.rollback()


async def test_abandoned_transactions_are_cut(engine):
    """El pooler de Supabase ignora este límite si se pide al conectar."""
    async with engine.connect() as connection:
        value = await connection.scalar(text("show idle_in_transaction_session_timeout"))
    assert value == "30s"


async def test_migration_rejects_unknown_source(engine):
    """SQLite crea las tablas desde los modelos: esto comprueba la migración aplicada."""
    async with create_session_factory(engine)() as session:
        audit.record(session, source="otra", action="test")
        with pytest.raises(IntegrityError, match="audit_entries_source_check"):
            await session.flush()
        await session.rollback()


async def test_database_error_traceback_does_not_show_row_data(engine):
    """Una excepción sin capturar acaba entera, con sus causas, en el log del servidor."""
    async with create_session_factory(engine)() as session:
        audit.record(session, source="otra", action="test", details={"a": "dato-inventado"})
        with pytest.raises(IntegrityError) as error:
            await session.flush()
        await session.rollback()
    logged = "".join(traceback.format_exception(error.value))
    # Sin `assert ... not in logged`, para que pytest no vuelque la traza al fallar.
    leaked = "dato-inventado" in logged
    assert not leaked, "La traza incluye los datos de la fila (DETAIL de Postgres)"


async def test_raffle_on_postgres(engine):
    """Los bloqueos de fila no existen en SQLite."""
    async with create_session_factory(engine)() as session:
        data = RaffleData(prize="Prueba", ends_at=datetime.now(UTC) + timedelta(hours=1))
        raffle = await raffles.create(session, data, actor_id=1, source="web")
        member = Member(2**62, "Ana", frozenset())
        results = [await raffles.join(session, raffle.id, member, 5) for _ in range(2)]
        assert results == [JoinResult.JOINED, JoinResult.ALREADY]
        await raffles.close(session, raffle.id, actor_id=1, source="web")
        assert await raffles.candidates(session, raffle.id) == [member.id]
        await raffles.save_winners(session, raffle.id, [member.id], actor_id=1, source="web")
        await raffles.claim(session, raffle.id, member.id)
        assert await raffles.unclaimed(session, datetime.now(UTC)) == []
        await raffles.delete_expired(session)
        await session.rollback()


async def test_stats_and_audit_search_on_postgres(engine):
    now = datetime.now(UTC)
    async with create_session_factory(engine)() as session:
        for members in (3, 4):  # la segunda sustituye a la primera
            await stats.save_today(session, members=members, alerts=1, now=now)
        for days, kind in ((20, "join"), (18, "leave")):
            when = now - timedelta(days=days)
            await member_events.record(session, member_id=2**62, kind=kind, occurred_at=when)
        audit.record(session, source="web", action="prueba", actor_id=2**62)
        await session.flush()
        summary = await stats.summary(session, now)
        assert summary.latest.members == 4
        assert summary.retention.joined >= 1
        filters = Filters(actions=("prueba",), person_id=2**62, since=now - timedelta(days=1))
        [entry] = await audit.search(session, filters)
        assert await audit.search(session, filters, before_id=entry.id) == []
        await session.rollback()
