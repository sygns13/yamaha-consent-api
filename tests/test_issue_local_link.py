"""scripts/issue_local_link.py: token del enlace para probar en local (Postman, landing)."""

import re
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.models import Consent, ConsentStatus
from scripts import issue_local_link
from tests.conftest import TEST_API_KEY, RecordingWhatsAppSender
from tests.db_helpers import Sessions

BODY: dict[str, Any] = {
    "IdentifierId": "TRX-1",
    "customerId": "12345678",
    "customerName": "juan pérez",
    "customerPhone": "987654321",
    "dealerCode": "DEALER-001",
}


@pytest.fixture(autouse=True)
def use_test_database(session_factory: Sessions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(issue_local_link, "SessionLocal", session_factory)


async def register(client: httpx.AsyncClient, **overrides: Any) -> None:
    response = await client.post(
        "/api/v1/consents", json={"_request": {**BODY, **overrides}}, headers={"X-API-Key": TEST_API_KEY}
    )
    assert response.status_code in (200, 201), response.text


async def link_status(client: httpx.AsyncClient, token: str) -> int | str:
    response = await client.get(f"/api/v1/public/consent-links/{token}")
    return response.json()["linkStatus"] if response.status_code == 200 else response.status_code


async def test_issued_token_opens_the_link_and_replaces_the_old_one(
    api_client: httpx.AsyncClient, whatsapp_sender: RecordingWhatsAppSender
) -> None:
    await register(api_client)
    whatsapp_token = whatsapp_sender.calls[-1]["token"]

    token = await issue_local_link.issue_link("TRX-1")

    assert token != whatsapp_token
    assert await link_status(api_client, token) == "VALID"
    # Un solo enlace por registro, como en Producción: el token del WhatsApp deja de servir.
    assert await link_status(api_client, whatsapp_token) == 404
    submitted = await api_client.post(
        f"/api/v1/public/consent-links/{token}/submit",
        json={"personalDataConsent": True, "marketingConsentYMDP": True, "marketingConsentDEALER": True},
    )
    assert submitted.json() == {"status": "ACEPTADO"}


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        ("missing", "No existe la transacción"),
        ("copy", "es una copia vinculada"),
        ("answered", "no tiene un enlace sin usar"),
    ],
)
async def test_refuses_transactions_without_a_usable_link(
    api_client: httpx.AsyncClient,
    whatsapp_sender: RecordingWhatsAppSender,
    session_factory: Sessions,
    setup: str,
    message: str,
) -> None:
    target = "TRX-1"
    if setup != "missing":
        await register(api_client)
    if setup == "copy":
        # Copia vinculada histórica (anterior a la spec v1.11): no tiene enlace.
        async with session_factory.begin() as session:
            session.add(
                Consent(
                    transaction_id="TRX-2",
                    source_transaction_id="TRX-1",
                    customer_id="12345678",
                    dealer_code="DEALER-001",
                    phone="987654321",
                    requested_at=(await session.get(Consent, "TRX-1")).requested_at,
                    status=ConsentStatus.PENDIENTE,
                    is_deleted=0,
                )
            )
        target = "TRX-2"
    if setup == "answered":
        token = whatsapp_sender.calls[-1]["token"]
        await api_client.post(
            f"/api/v1/public/consent-links/{token}/submit",
            json={
                "personalDataConsent": True,
                "marketingConsentYMDP": False,
                "marketingConsentDEALER": False,
            },
        )

    with pytest.raises(issue_local_link.IssueLinkError, match=re.escape(message)):
        await issue_local_link.issue_link(target)


async def test_answered_transaction_resent_by_kizuna_gets_a_token(
    api_client: httpx.AsyncClient, whatsapp_sender: RecordingWhatsAppSender
) -> None:
    # Spec v1.11: el reenvío del mismo IdentifierId crea un enlace nuevo aunque el registro ya tenga respuesta.
    await register(api_client)
    await api_client.post(
        f"/api/v1/public/consent-links/{whatsapp_sender.calls[-1]['token']}/submit",
        json={"personalDataConsent": True, "marketingConsentYMDP": False, "marketingConsentDEALER": False},
    )
    await register(api_client)

    token = await issue_local_link.issue_link("TRX-1")
    assert await link_status(api_client, token) == "VALID"


async def test_refuses_to_run_in_production(
    monkeypatch: pytest.MonkeyPatch, test_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    test_settings.app_env = "production"
    monkeypatch.setattr(issue_local_link, "get_settings", lambda: test_settings)
    assert await issue_local_link.main("TRX-1") == 2
    assert "solo para desarrollo local" in capsys.readouterr().err
