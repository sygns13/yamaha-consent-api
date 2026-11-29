"""Criterio R1.6: migración b5a099c1a2b8 (INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md, sección 3.4).

Sobre una base vacía temporal propia (`<DATABASE_URL>_kz_migrations`, se crea al empezar y se elimina al terminar; no
toca la base de desarrollo ni la de tests): con notificaciones PENDIENTE, FALLIDO y ENVIADO en el payload v1, el
upgrade agrega `kizuna_status` y pasa al contrato v2 solo las no enviadas; el downgrade lo revierte. `alembic check`
no encuentra diferencias entre los modelos y la base migrada.
"""

import asyncio
import json
import uuid
from collections.abc import Iterator

import asyncpg
import pytest
from sqlalchemy import make_url

from alembic import command
from app.core.config import get_settings
from tests.test_bo_migrations import _alembic, _config_for, _fetch, _recreate, _scalar

DB_SUFFIX = "_kz_migrations"
PREVIOUS_HEAD = "b6b72cd353a6"
REVISION = "b5a099c1a2b8"


def v1_payload(transaction_id: str) -> dict[str, object]:
    return {
        "IdentifierId": transaction_id,
        "customerId": "12345678",
        "dealerCode": "CL0001",
        "consentDateTime": "2026-11-02T13:35:00-05:00",
        "personalDataConsent": True,
        "marketingConsentYMDP": False,
        "marketingConsentDEALER": True,
    }


def v2_payload(transaction_id: str) -> dict[str, object]:
    payload = v1_payload(transaction_id)
    return {
        "identifierId": payload.pop("IdentifierId"),
        **{key: value for key, value in payload.items() if key != "marketingConsentDEALER"},
        "marketingConsentDealer": payload["marketingConsentDEALER"],
    }


NOTIFICATIONS = {"TRX-P": "PENDIENTE", "TRX-F": "FALLIDO", "TRX-E": "ENVIADO"}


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


async def _insert_notifications(dsn: str) -> None:
    """Un registro y una notificación (payload v1) por estado, con SQL directo (esquema de la head anterior)."""
    conn = await asyncpg.connect(dsn, timeout=10)
    try:
        for number, (transaction_id, status) in enumerate(NOTIFICATIONS.items()):
            # Un cliente distinto por registro (índice único parcial de cliente + dealer activos).
            await conn.execute(
                "INSERT INTO consents (transaction_id, customer_id, dealer_code, full_name, phone, requested_at, "
                "status, is_deleted) VALUES ($1, $2, 'CL0001', 'JUAN', '987654321', now(), 'ACEPTADO', 0)",
                transaction_id,
                f"1234567{number}",
            )
            await conn.execute(
                "INSERT INTO kizuna_notifications (id, transaction_id, payload, target_url, status, attempts) "
                "VALUES ($1, $2, $3::jsonb, 'http://kizuna-mock:8081/kizuna/consent-result', $4, 0)",
                uuid.uuid4(),
                transaction_id,
                json.dumps(v1_payload(transaction_id)),
                status,
            )
    finally:
        await conn.close()


def _payloads(url: str) -> dict[str, dict[str, object]]:
    rows = asyncio.run(
        _fetch(url, "SELECT transaction_id, payload::text AS payload FROM kizuna_notifications")
    )
    return {row["transaction_id"]: json.loads(row["payload"]) for row in rows}


def _has_kizuna_status(url: str) -> bool:
    return bool(
        _scalar(
            url,
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'kizuna_notifications' AND column_name = 'kizuna_status'",
        )
    )


def test_upgrade_renames_only_unsent_payloads_and_downgrade_reverts(database_url: str) -> None:
    url = database_url
    dsn = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    _alembic(url, "upgrade", PREVIOUS_HEAD)
    asyncio.run(_insert_notifications(dsn))
    before = _payloads(url)
    assert not _has_kizuna_status(url)

    # Hasta esta revisión (después vienen otras, p. ej. c3d8e1f0a9b2 de la spec v1.11).
    _alembic(url, "upgrade", REVISION)
    assert _scalar(url, "SELECT version_num FROM alembic_version") == REVISION
    assert _has_kizuna_status(url)
    assert (
        _scalar(
            url,
            "SELECT character_maximum_length FROM information_schema.columns "
            "WHERE table_name = 'kizuna_notifications' AND column_name = 'kizuna_status'",
        )
        == 30
    )
    assert _scalar(url, "SELECT count(*) FROM kizuna_notifications WHERE kizuna_status IS NOT NULL") == 0
    after = _payloads(url)
    # PENDIENTE y FALLIDO pasan a v2 (mismos valores); ENVIADO queda como registro de lo que se envió.
    assert after["TRX-P"] == v2_payload("TRX-P")
    assert after["TRX-F"] == v2_payload("TRX-F")
    assert after["TRX-E"] == before["TRX-E"] == v1_payload("TRX-E")
    # Consulta de diagnóstico del Anexo C: ningún payload v1 sin enviar.
    assert (
        _scalar(
            url,
            "SELECT count(*) FROM kizuna_notifications WHERE status <> 'ENVIADO' AND payload ? 'IdentifierId'",
        )
        == 0
    )

    # La base migrada hasta la head coincide con los modelos (alembic check).
    _alembic(url, "upgrade", "head")
    command.check(_config_for(url))

    _alembic(url, "downgrade", PREVIOUS_HEAD)
    assert _scalar(url, "SELECT version_num FROM alembic_version") == PREVIOUS_HEAD
    assert not _has_kizuna_status(url)
    assert _payloads(url) == before


def test_upgrade_is_a_no_op_for_payloads_already_in_v2(database_url: str) -> None:
    # Una notificación creada por la API nueva (v2) no cambia si el downgrade y el upgrade se repiten sobre ella.
    url = database_url
    _alembic(url, "upgrade", "head")
    dsn = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)

    async def insert_v2() -> None:
        conn = await asyncpg.connect(dsn, timeout=10)
        try:
            await conn.execute(
                "INSERT INTO consents (transaction_id, customer_id, dealer_code, full_name, phone, requested_at, "
                "status, is_deleted) VALUES ('TRX-V2', '12345678', 'CL0001', 'JUAN', '987654321', now(), "
                "'ACEPTADO', 0)"
            )
            await conn.execute(
                "INSERT INTO kizuna_notifications (id, transaction_id, payload, target_url, status, attempts, "
                "kizuna_status) VALUES ($1, 'TRX-V2', $2::jsonb, 'http://x', 'PENDIENTE', 1, 'Error')",
                uuid.uuid4(),
                json.dumps(v2_payload("TRX-V2")),
            )
        finally:
            await conn.close()

    asyncio.run(insert_v2())
    _alembic(url, "upgrade", "head")
    assert _payloads(url) == {"TRX-V2": v2_payload("TRX-V2")}

    _alembic(url, "downgrade", PREVIOUS_HEAD)
    assert _payloads(url) == {"TRX-V2": v1_payload("TRX-V2")}
    _alembic(url, "upgrade", "head")
    assert _payloads(url) == {"TRX-V2": v2_payload("TRX-V2")}
