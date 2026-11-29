"""Integración de punta a punta en local: KIZUNA → enlace → landing (GET y submit) → callback al mock de KIZUNA.

Usa el entorno local real:
- PostgreSQL de docker compose (base de pruebas `<db>_test`, ver conftest.py).
- El mock de KIZUNA de docker compose por HTTP real (`docker compose up -d kizuna-mock`, puerto 8081). Si no
  responde, los tests se saltan. Otra URL: KIZUNA_MOCK_URL=http://host:puerto.

La API corre en el proceso del test (ASGI): así se obtiene el token que llevaría el WhatsApp, que nunca se guarda ni
se loguea. El WhatsApp no se envía (sender de prueba). Las tareas en segundo plano (callback a KIZUNA) terminan antes
de que el cliente de prueba reciba la respuesta.

Ejecutar solo estos tests: pytest -m integration
"""

import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.models import ConsentLink, KizunaNotification, NotificationStatus, WhatsappMessage
from app.utils.tokens import hash_token
from tests.conftest import TEST_API_KEY, RecordingWhatsAppSender
from tests.db_helpers import Sessions, all_rows

pytestmark = pytest.mark.integration

MOCK_URL = os.getenv("KIZUNA_MOCK_URL", "http://localhost:8081").rstrip("/")
CUSTOMER: dict[str, Any] = {
    "customerId": "12345678",
    "customerName": "juan  pérez   gómez",
    "customerPhone": "+51 987 654 321",
    "customerEmail": "juan.perez@mail.com",
    "dealerName": "ABC Motors",
    "dealerCode": "DEALER-001",
    "requestDateTime": "2026-11-02T10:35:00-05:00",
    "additionalInfo": {"canal": "tienda"},
}
ACCEPT = {"personalDataConsent": True, "marketingConsentYMDP": False, "marketingConsentDEALER": True}
REJECT_ALL = {"personalDataConsent": False, "marketingConsentYMDP": False, "marketingConsentDEALER": False}


def checks(queried: dict[str, Any]) -> tuple[bool | None, bool | None, bool | None]:
    """Checks de la consulta de KIZUNA (contrato v1.4, sin cambios: marketingConsentDEALER)."""
    return queried["personalDataConsent"], queried["marketingConsentYMDP"], queried["marketingConsentDEALER"]


def callback_checks(payload: dict[str, Any]) -> tuple[bool, bool, bool]:
    """Checks del callback (contrato v2 del Consent Response API: marketingConsentDealer)."""
    return payload["personalDataConsent"], payload["marketingConsentYMDP"], payload["marketingConsentDealer"]


@pytest.fixture
async def kizuna_mock() -> AsyncIterator[httpx.AsyncClient]:
    """Cliente del mock de KIZUNA de docker compose, con la lista de recibidos vacía."""
    async with httpx.AsyncClient(base_url=MOCK_URL, timeout=5) as client:
        try:
            await client.delete("/kizuna/received")
        except httpx.HTTPError:
            pytest.skip(f"Mock de KIZUNA no disponible en {MOCK_URL}: docker compose up -d kizuna-mock")
        yield client


@pytest.fixture(autouse=True)
def e2e_settings(test_settings: Settings) -> Settings:
    test_settings.kizuna_callback_enabled = True
    test_settings.kizuna_callback_url = f"{MOCK_URL}/ymdp_api/api/consent/consent-response"
    # Por si el contenedor tiene MOCK_FAIL_TIMES: esperas cortas entre reintentos.
    test_settings.kizuna_callback_backoff_seconds = [0.2]
    test_settings.privacy_policy_url = "https://www.yamaha.com.pe/politica-de-privacidad"
    return test_settings


@dataclass
class LocalFlow:
    """Los pasos del flujo, como los haría cada actor."""

    api: httpx.AsyncClient
    mock: httpx.AsyncClient
    sender: RecordingWhatsAppSender
    sessions: Sessions

    async def kizuna_sends(self, transaction_id: str, **overrides: Any) -> tuple[httpx.Response, str | None]:
        """KIZUNA → POST /api/v1/consents. Devuelve la respuesta y el token del WhatsApp (None si no se envió)."""
        sent_before = len(self.sender.calls)
        response = await self.api.post(
            "/api/v1/consents",
            json={"_request": {**CUSTOMER, "IdentifierId": transaction_id, **overrides}},
            headers={"X-API-Key": TEST_API_KEY},
        )
        assert response.status_code in (200, 201), response.text
        token = self.sender.calls[-1]["token"] if len(self.sender.calls) > sent_before else None
        return response, token

    async def customer_opens(self, token: str) -> dict[str, Any]:
        """Landing → GET /api/v1/public/consent-links/{token} (sin API Key)."""
        response = await self.api.get(f"/api/v1/public/consent-links/{token}", headers={"X-API-Key": ""})
        assert response.status_code == 200, response.text
        return response.json()

    async def customer_submits(self, token: str, answers: dict[str, bool]) -> httpx.Response:
        """Landing → POST /api/v1/public/consent-links/{token}/submit (sin API Key)."""
        return await self.api.post(
            f"/api/v1/public/consent-links/{token}/submit", json=answers, headers={"X-API-Key": ""}
        )

    async def kizuna_received(self) -> dict[str, dict[str, Any]]:
        """Payloads que recibió el mock de KIZUNA (Received=true), por identifierId."""
        received = (await self.mock.get("/kizuna/received")).json()["received"]
        payloads = [item["payload"] for item in received]
        by_id = {payload["identifierId"]: payload for payload in payloads}
        assert len(by_id) == len(payloads), "KIZUNA recibió dos veces el mismo IdentifierId"
        return by_id

    async def kizuna_received_all(self) -> list[dict[str, Any]]:
        """Todos los payloads (Received=true) en orden de llegada: desde la spec v1.11 un mismo IdentifierId puede
        responderse más de una vez (reenvío de KIZUNA, RN-04)."""
        received = (await self.mock.get("/kizuna/received")).json()["received"]
        return [item["payload"] for item in received]

    async def kizuna_queries(self, transaction_id: str) -> dict[str, Any]:
        response = await self.api.get(
            f"/api/v1/consents/{transaction_id}", headers={"X-API-Key": TEST_API_KEY}
        )
        assert response.status_code == 200, response.text
        return response.json()

    async def notifications(self) -> dict[str, KizunaNotification]:
        return {n.transaction_id: n for n in await all_rows(self.sessions, KizunaNotification)}


@pytest.fixture
def flow(
    api_client: httpx.AsyncClient,
    kizuna_mock: httpx.AsyncClient,
    whatsapp_sender: RecordingWhatsAppSender,
    session_factory: Sessions,
) -> LocalFlow:
    return LocalFlow(api=api_client, mock=kizuna_mock, sender=whatsapp_sender, sessions=session_factory)


async def assert_link_generated(flow: LocalFlow, transaction_id: str, token: str, settings: Settings) -> None:
    """El enlace existe solo como hash, vence en LINK_TTL_HOURS y el WhatsApp salió al número normalizado."""
    links = [
        link for link in await all_rows(flow.sessions, ConsentLink) if link.transaction_id == transaction_id
    ]
    assert [link.token_hash for link in links] == [hash_token(token)]
    assert links[0].expires_at - links[0].created_at == timedelta(hours=settings.link_ttl_hours)
    messages = [
        m for m in await all_rows(flow.sessions, WhatsappMessage) if m.transaction_id == transaction_id
    ]
    assert [m.to_phone for m in messages] == ["whatsapp:+51987654321"]


# --- Caso aceptado ---


async def test_accepted(flow: LocalFlow, e2e_settings: Settings) -> None:
    response, token = await flow.kizuna_sends("TRX-OK-1")
    assert response.status_code == 201
    assert response.json()["result"] == "CREATED"
    assert token is not None
    await assert_link_generated(flow, "TRX-OK-1", token, e2e_settings)

    assert await flow.customer_opens(token) == {
        "linkStatus": "VALID",
        "privacyPolicyUrl": "https://www.yamaha.com.pe/politica-de-privacidad",
        "dealerName": "ABC Motors",
    }

    submitted = await flow.customer_submits(token, ACCEPT)
    assert submitted.status_code == 200
    assert submitted.json() == {"status": "ACEPTADO"}

    # El callback llegó al mock de KIZUNA.
    callbacks = await flow.kizuna_received()
    assert list(callbacks) == ["TRX-OK-1"]
    callback = callbacks["TRX-OK-1"]
    # Contrato v2 del Consent Response API de KIZUNA.
    assert {k: v for k, v in callback.items() if k != "consentDateTime"} == {
        "identifierId": "TRX-OK-1",
        "customerId": "12345678",
        "dealerCode": "DEALER-001",
        "personalDataConsent": True,
        "marketingConsentYMDP": False,
        "marketingConsentDealer": True,
    }
    # Hora de Lima.
    assert callback["consentDateTime"].endswith("-05:00")
    notification = (await flow.notifications())["TRX-OK-1"]
    assert (notification.status, notification.attempts, notification.kizuna_status) == (
        NotificationStatus.ENVIADO,
        1,
        "Accepted",
    )

    # La consulta de KIZUNA coincide con el callback, y el enlace ya no sirve.
    queried = await flow.kizuna_queries("TRX-OK-1")
    assert (queried["status"], checks(queried), queried["consentDateTime"]) == (
        "ACEPTADO",
        callback_checks(callback),
        callback["consentDateTime"],
    )
    assert (await flow.customer_opens(token))["linkStatus"] == "USED"
    resubmitted = await flow.customer_submits(token, REJECT_ALL)
    assert (resubmitted.status_code, resubmitted.json()["linkStatus"]) == (410, "USED")
    assert len(await flow.kizuna_received()) == 1


# --- RN-01: todos los checks desmarcados ---


async def test_rn01_all_unchecked(flow: LocalFlow) -> None:
    _, token = await flow.kizuna_sends("TRX-RN01-1")
    assert (await flow.customer_opens(token))["linkStatus"] == "VALID"

    submitted = await flow.customer_submits(token, REJECT_ALL)
    # El rechazo se registra (no es un error) y la landing redirige a /gracias.
    assert submitted.status_code == 200
    assert submitted.json() == {"status": "NO_ACEPTADO"}

    callback = (await flow.kizuna_received())["TRX-RN01-1"]
    assert callback_checks(callback) == (False, False, False)
    assert (callback["customerId"], callback["dealerCode"]) == ("12345678", "DEALER-001")

    queried = await flow.kizuna_queries("TRX-RN01-1")
    assert (queried["status"], queried["isDeleted"]) == ("NO_ACEPTADO", 1)
    assert checks(queried) == callback_checks(callback)
    assert (await flow.notifications())["TRX-RN01-1"].status == NotificationStatus.ENVIADO


# --- RN-04 (spec v1.11): cada envío de KIZUNA sigue el flujo completo ---


async def test_rn04_new_transaction_id_for_the_same_customer(flow: LocalFlow) -> None:
    _, first_token = await flow.kizuna_sends("TRX-RN04-1")

    # KIZUNA envía el mismo cliente y Dealer con otro ID: registro, enlace y WhatsApp nuevos.
    response, second_token = await flow.kizuna_sends("TRX-RN04-2", customerPhone="911 222 333")
    assert response.status_code == 201
    body = response.json()
    assert (body["result"], body["affectedIdentifierId"], body["status"], body["whatsapp"]["status"]) == (
        "CREATED",
        "TRX-RN04-2",
        "PENDIENTE",
        "queued",
    )
    assert second_token is not None and second_token != first_token
    assert len(flow.sender.calls) == 2
    assert await flow.kizuna_received() == {}

    # Los dos enlaces sirven: cada respuesta llega a KIZUNA con su propio ID.
    assert (await flow.customer_opens(first_token))["linkStatus"] == "VALID"
    assert (await flow.customer_submits(second_token, ACCEPT)).json() == {"status": "ACEPTADO"}
    assert (await flow.customer_submits(first_token, REJECT_ALL)).json() == {"status": "NO_ACEPTADO"}

    callbacks = await flow.kizuna_received()
    assert sorted(callbacks) == ["TRX-RN04-1", "TRX-RN04-2"]
    assert callback_checks(callbacks["TRX-RN04-2"]) == (True, False, True)
    assert callback_checks(callbacks["TRX-RN04-1"]) == (False, False, False)
    assert (await flow.kizuna_queries("TRX-RN04-2"))["status"] == "ACEPTADO"
    assert (await flow.kizuna_queries("TRX-RN04-1"))["status"] == "NO_ACEPTADO"


async def test_rn04_same_transaction_id_resent_after_acceptance(flow: LocalFlow) -> None:
    _, first_token = await flow.kizuna_sends("TRX-RN04A-1")
    await flow.customer_submits(first_token, ACCEPT)
    assert list(await flow.kizuna_received()) == ["TRX-RN04A-1"]

    # KIZUNA reenvía el mismo ID: 200 UPDATED con WhatsApp y enlace nuevos; conserva la respuesta hasta la nueva.
    response, second_token = await flow.kizuna_sends("TRX-RN04A-1")
    assert (response.status_code, response.json()["result"], response.json()["status"]) == (
        200,
        "UPDATED",
        "ACEPTADO",
    )
    assert response.json()["whatsapp"]["status"] == "queued"
    assert second_token is not None and second_token != first_token
    assert (await flow.customer_opens(first_token))["linkStatus"] == "USED"
    assert (await flow.customer_opens(second_token))["linkStatus"] == "VALID"

    # El cliente vuelve a responder: KIZUNA recibe la respuesta nueva con el mismo ID.
    assert (await flow.customer_submits(second_token, REJECT_ALL)).json() == {"status": "NO_ACEPTADO"}
    payloads = await flow.kizuna_received_all()
    assert [p["identifierId"] for p in payloads] == ["TRX-RN04A-1", "TRX-RN04A-1"]
    assert [callback_checks(p) for p in payloads] == [(True, False, True), (False, False, False)]
    assert (await flow.kizuna_queries("TRX-RN04A-1"))["status"] == "NO_ACEPTADO"


# --- RN-05: nueva compra tras un rechazo ---


async def test_rn05_new_purchase_after_rejection(flow: LocalFlow, e2e_settings: Settings) -> None:
    _, first_token = await flow.kizuna_sends("TRX-RN05-1")
    assert (await flow.customer_submits(first_token, REJECT_ALL)).json() == {"status": "NO_ACEPTADO"}

    # Nueva compra del mismo cliente y Dealer: registro, enlace y WhatsApp nuevos.
    response, second_token = await flow.kizuna_sends("TRX-RN05-2")
    assert response.status_code == 201
    assert (response.json()["result"], response.json()["affectedIdentifierId"]) == (
        "CREATED",
        "TRX-RN05-2",
    )
    assert second_token is not None and second_token != first_token
    await assert_link_generated(flow, "TRX-RN05-2", second_token, e2e_settings)
    assert len(flow.sender.calls) == 2

    # El enlace anterior ya no sirve; el nuevo sí, y esta vez el cliente acepta.
    assert (await flow.customer_opens(first_token))["linkStatus"] == "USED"
    assert (await flow.customer_opens(second_token))["linkStatus"] == "VALID"
    assert (await flow.customer_submits(second_token, ACCEPT)).json() == {"status": "ACEPTADO"}

    callbacks = await flow.kizuna_received()
    assert (
        callbacks["TRX-RN05-1"]["personalDataConsent"],
        callbacks["TRX-RN05-2"]["personalDataConsent"],
    ) == (
        False,
        True,
    )

    # La consulta por cliente muestra ambos registros, del más reciente al más antiguo.
    listing = await flow.api.get(
        "/api/v1/consents",
        params={"customerId": "12345678", "dealerCode": "DEALER-001"},
        headers={"X-API-Key": TEST_API_KEY},
    )
    assert [(r["IdentifierId"], r["status"], r["isDeleted"]) for r in listing.json()] == [
        ("TRX-RN05-2", "ACEPTADO", 0),
        ("TRX-RN05-1", "NO_ACEPTADO", 1),
    ]


# --- OAuth 2.0 del callback (INTEGRACION_KIZUNA_OAUTH2.spec.md, K1.11) ---


async def test_accepted_with_oauth2(flow: LocalFlow, e2e_settings: Settings) -> None:
    """El callback viaja con un Bearer que la API obtuvo del token endpoint del mock (imita a Entra ID).

    Credenciales del contenedor: MOCK_CLIENT_ID / MOCK_CLIENT_SECRET (por defecto mock-client / mock-secret); si se
    cambiaron, exportar las mismas en el entorno del test.
    """
    e2e_settings.kizuna_callback_auth_mode = "oauth2"
    e2e_settings.kizuna_oauth_token_url = f"{MOCK_URL}/kizuna/oauth/token"
    e2e_settings.kizuna_oauth_client_id = os.getenv("MOCK_CLIENT_ID", "mock-client")
    e2e_settings.kizuna_oauth_client_secret = SecretStr(os.getenv("MOCK_CLIENT_SECRET", "mock-secret"))
    e2e_settings.kizuna_oauth_scope = "api://kizuna-mock/.default"

    _, token = await flow.kizuna_sends("TRX-OAUTH-1")
    assert token is not None
    assert (await flow.customer_submits(token, ACCEPT)).json() == {"status": "ACEPTADO"}

    listing = (await flow.mock.get("/kizuna/received")).json()
    if "token_requests" not in listing:
        pytest.fail("El contenedor del mock es anterior a K1: docker compose up -d --build kizuna-mock")
    assert listing["token_requests"] == 1
    assert [(item["payload"]["identifierId"], item["authenticated"]) for item in listing["received"]] == [
        ("TRX-OAUTH-1", True)
    ]
    notification = (await flow.notifications())["TRX-OAUTH-1"]
    assert (notification.status, notification.attempts) == (NotificationStatus.ENVIADO, 1)


# --- Token API de KIZUNA (password grant) + Consent Response API (INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md, R1.9) ---


async def test_accepted_with_kizuna_token_api_password_grant(flow: LocalFlow, e2e_settings: Settings) -> None:
    """El callback viaja autenticado con un Bearer del Token API del mock (password grant), a las rutas de KIZUNA.

    Credenciales del contenedor: MOCK_USERNAME / MOCK_PASSWORD (por defecto mock-user / mock-password); si se
    cambiaron, exportar las mismas en el entorno del test. Pasa también con el contenedor levantado con
    MOCK_REQUIRE_AUTH=true (el mock rechaza con 401 cualquier callback sin un Bearer emitido por él).
    """
    e2e_settings.kizuna_callback_auth_mode = "oauth2"
    e2e_settings.kizuna_oauth_grant_type = "password"
    e2e_settings.kizuna_oauth_token_url = f"{MOCK_URL}/ymdp_api/token"
    e2e_settings.kizuna_oauth_username = os.getenv("MOCK_USERNAME", "mock-user")
    e2e_settings.kizuna_oauth_password = SecretStr(os.getenv("MOCK_PASSWORD", "mock-password"))

    _, token = await flow.kizuna_sends("TRX-PWD-1")
    assert token is not None
    assert (await flow.customer_submits(token, ACCEPT)).json() == {"status": "ACEPTADO"}

    listing = (await flow.mock.get("/kizuna/received")).json()
    (item,) = listing["received"]
    if "kizuna_status" not in item:
        pytest.fail("El contenedor del mock es anterior a R1: docker compose up -d --build kizuna-mock")
    assert listing["token_requests"] == 1
    assert (item["authenticated"], item["kizuna_status"]) == (True, "Accepted")
    assert set(item["payload"]) == {
        "identifierId",
        "customerId",
        "dealerCode",
        "consentDateTime",
        "personalDataConsent",
        "marketingConsentYMDP",
        "marketingConsentDealer",
    }
    assert callback_checks(item["payload"]) == (True, False, True)
    notification = (await flow.notifications())["TRX-PWD-1"]
    assert (notification.status, notification.attempts, notification.kizuna_status) == (
        NotificationStatus.ENVIADO,
        1,
        "Accepted",
    )
