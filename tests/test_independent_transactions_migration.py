"""Migración c3d8e1f0a9b2 (REQUERIMIENTOS_TECNICOS.md v1.11, RN-04): quita el índice único parcial de cliente + Dealer.

Sobre una base vacía temporal propia (`<DATABASE_URL>_it_migrations`, se crea al empezar y se elimina al terminar; no
toca la base de desarrollo ni la de tests).
"""

import asyncio
from collections.abc import Iterator

import asyncpg
import pytest
from sqlalchemy import make_url

from alembic import command
from app.core.config import get_settings
from tests.test_bo_migrations import _alembic, _config_for, _recreate, _scalar

DB_SUFFIX = "_it_migrations"
PREVIOUS_HEAD = "b5a099c1a2b8"
REVISION = "c3d8e1f0a9b2"
INDEX = "uq_consents_active_customer_dealer"


@pytest.fixture
def database_url() -> Iterator[str]:
    url = make_url(get_settings().database_url)
    name = f"{url.database}{DB_SUFFIX}"
    admin_dsn = url.set(drivername="postgresql", database="postgres").render_as_string(hide_password=False)
    try:
        asyncio.run(_recreate(admin_dsn, name, create=True))
    except (OSError, asyncpg.PostgresError) as exc:
        pytest.skip(f"PostgreSQL no disponible para los tests: {exc}")
    try:
        yield url.set(database=name).render_as_string(hide_password=False)
    finally:
        asyncio.run(_recreate(admin_dsn, name, create=False))


def _has_index(url: str) -> bool:
    return bool(_scalar(url, f"SELECT count(*) FROM pg_indexes WHERE indexname = '{INDEX}'"))


async def _insert_active(dsn: str, *transaction_ids: str) -> None:
    """Registros activos (sin copia vinculada) del mismo cliente + Dealer."""
    conn = await asyncpg.connect(dsn, timeout=10)
    try:
        for transaction_id in transaction_ids:
            await conn.execute(
                "INSERT INTO consents (transaction_id, customer_id, dealer_code, full_name, phone, requested_at, "
                "status, is_deleted) VALUES ($1, '12345678', 'CL0001', 'JUAN', '987654321', now(), 'PENDIENTE', 0)",
                transaction_id,
            )
    finally:
        await conn.close()


def test_upgrade_allows_several_active_records_and_downgrade_restores_the_index(database_url: str) -> None:
    url = database_url
    dsn = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    _alembic(url, "upgrade", PREVIOUS_HEAD)
    assert _has_index(url)

    _alembic(url, "upgrade", REVISION)
    assert _scalar(url, "SELECT version_num FROM alembic_version") == REVISION
    assert not _has_index(url)
    asyncio.run(_insert_active(dsn, "TRX-1", "TRX-2"))
    assert _scalar(url, "SELECT count(*) FROM consents") == 2
    command.check(_config_for(url))

    # Con dos activos del mismo cliente + Dealer el índice no se puede volver a crear: hay que resolverlos antes.
    with pytest.raises(Exception, match=INDEX):
        _alembic(url, "downgrade", PREVIOUS_HEAD)
    assert _scalar(url, "SELECT version_num FROM alembic_version") == REVISION

    _scalar(url, "DELETE FROM consents WHERE transaction_id = 'TRX-2' RETURNING 1")
    _alembic(url, "downgrade", PREVIOUS_HEAD)
    assert _scalar(url, "SELECT version_num FROM alembic_version") == PREVIOUS_HEAD
    assert _has_index(url)
