"""Salida hacia KIZUNA: Token API (password grant) + Consent Response API.

INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md, secciones 3.1–3.3 y 3.6 (criterios R1.1–R1.5 y R1.7). El mock de
KIZUNA (sus rutas /ymdp_api/...) se usa como transporte ASGI, sin red; las respuestas que el mock no simula usan un
httpx.MockTransport que enruta por ruta.
"""

import base64
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.integrations.kizuna_client import (
    KizunaConfigurationError,
    build_kizuna_payload,
    check_kizuna_settings,
)
from app.integrations.kizuna_oauth import KizunaTokenProvider, get_kizuna_token_provider
from app.models import Consent, KizunaNotification, NotificationStatus
from app.services.kizuna_notifications import KizunaNotifier
from mocks.kizuna_mock import main as kizuna_mock
from tests.db_helpers import Sessions
from tests.test_kizuna_notifications import create_many, create_notification, get_notification

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BASE = "http://kizuna-mock:8081/ymdp_api"
TOKEN_PATH = "/ymdp_api/token"
CALLBACK_PATH = "/ymdp_api/api/consent/consent-response"
USERNAME = "mock-user"
PASSWORD = "mock-password"
LIMA = ZoneInfo("America/Lima")
V2_KEYS = {
    "identifierId",
    "customerId",
    "dealerCode",
    "consentDateTime",
    "personalDataConsent",
    "marketingConsentYMDP",
    "marketingConsentDealer",
}


@pytest.fixture(autouse=True)
def password_settings(test_settings: Settings) -> Settings:
    test_settings.kizuna_callback_enabled = True
    test_settings.kizuna_callback_url = f"{BASE}/api/consent/consent-response"
    test_settings.kizuna_callback_max_retries = 3
    test_settings.kizuna_callback_backoff_seconds = [5, 30, 120]
    test_settings.kizuna_callback_timeout_seconds = 10
    test_settings.kizuna_callback_auth_mode = "oauth2"
    test_settings.kizuna_callback_auth_header = ""
    test_settings.kizuna_oauth_grant_type = "password"
    test_settings.kizuna_oauth_token_url = f"{BASE}/token"
    test_settings.kizuna_oauth_username = USERNAME
    test_settings.kizuna_oauth_password = SecretStr(PASSWORD)
    test_settings.kizuna_oauth_client_id = ""
    test_settings.kizuna_oauth_client_secret = SecretStr("")
    test_settings.kizuna_oauth_scope = ""
    test_settings.kizuna_oauth_client_auth_method = "client_secret_post"
    test_settings.kizuna_oauth_refresh_margin_seconds = 300
    return test_settings


@pytest.fixture(autouse=True)
def mock_state(monkeypatch: pytest.MonkeyPatch) -> kizuna_mock.MockState:
    """Mock de KIZUNA limpio, sin fallos simulados, respondiendo Accepted y exigiendo Bearer."""
    for name in (
        "MOCK_FAIL_TIMES",
        "MOCK_RESPONSE_DELAY_SECONDS",
        "MOCK_USERNAME",
        "MOCK_PASSWORD",
        "MOCK_CONSENT_STATUS",
        "MOCK_TOKEN_EXPIRES_IN",
        "MOCK_TOKEN_FAIL_TIMES",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MOCK_REQUIRE_AUTH", "true")
    state = kizuna_mock.state
    state.total_requests = 0
    state.token_requests = 0
    state.received.clear()
    state.tokens.clear()
    return state


class RecordingTransport(httpx.AsyncBaseTransport):
    """Deja pasar las peticiones al transporte real y las guarda."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.requests: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return await self.inner.handle_async_request(request)

    def to(self, path: str) -> list[httpx.Request]:
        return [request for request in self.requests if request.url.path == path]


@pytest.fixture
def transport() -> RecordingTransport:
    return RecordingTransport(httpx.ASGITransport(app=kizuna_mock.app))


@pytest.fixture
def sleeps() -> list[float]:
    return []


@pytest.fixture
def make_notifier(
    password_settings: Settings, session_factory: Sessions, sleeps: list[float], transport: RecordingTransport
) -> Callable[..., KizunaNotifier]:
    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    def factory(custom: httpx.AsyncBaseTransport | None = None) -> KizunaNotifier:
        return KizunaNotifier(
            password_settings, session_factory, transport=custom or transport, sleep=record_sleep
        )

    return factory


Handler = Callable[[httpx.Request], httpx.Response]


def token_ok(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"access_token": "token-1", "token_type": "bearer", "expires_in": 3600})


def routed(callback: Handler, token: Handler = token_ok) -> RecordingTransport:
    """Token API y Consent Response API simulados por función (lo que el mock no cubre)."""

    def handler(request: httpx.Request) -> httpx.Response:
        return token(request) if request.url.path == TOKEN_PATH else callback(request)

    return RecordingTransport(httpx.MockTransport(handler))


def kizuna(
    status_code: int, status: str | None = None, received: bool | None = None, **extra: Any
) -> Handler:
    """Respuesta del Consent Response API con el cuerpo de la sección 2.3."""
    body: dict[str, Any] = {"IdentifierId": "TRX-1", **extra}
    if received is not None:
        body["Received"] = received
    if status is not None:
        body["Status"] = status
    return lambda _: httpx.Response(status_code, json=body)


def form(request: httpx.Request) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(request.content.decode()).items()}


async def send_one(
    sessions: Sessions,
    settings: Settings,
    notifier: KizunaNotifier,
    transaction_id: str = "TRX-1",
    customer_id: str = "12345678",
) -> KizunaNotification:
    notification_id = await create_notification(
        sessions, settings, transaction_id=transaction_id, customer_id=customer_id
    )
    await notifier.dispatch([notification_id])
    return await get_notification(sessions, notification_id)


def app_logs(caplog: pytest.LogCaptureFixture) -> str:
    # Los loggers "httpx" y "kizuna_mock" no son de la aplicación (cliente de prueba y mock).
    return "\n".join(
        f"{r.getMessage()} {json.dumps(r.__dict__, default=str)}"
        for r in caplog.records
        if r.name not in ("httpx", "kizuna_mock")
    )


# --- R1.1: pedido de token con grant password (3.1) ---


async def test_password_grant_sends_exactly_grant_type_username_and_password(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    transport: RecordingTransport,
    mock_state: kizuna_mock.MockState,
) -> None:
    notification = await send_one(session_factory, password_settings, make_notifier())

    assert (notification.status, notification.attempts, notification.kizuna_status) == (
        NotificationStatus.ENVIADO,
        1,
        "Accepted",
    )
    (request,) = transport.to(TOKEN_PATH)
    assert request.method == "POST"
    assert request.headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert request.headers["Accept"] == "application/json"
    assert "Authorization" not in request.headers
    assert form(request) == {"grant_type": "password", "username": USERNAME, "password": PASSWORD}
    # El callback lleva el Bearer emitido por el Token API (y llega autenticado al mock).
    (callback,) = transport.to(CALLBACK_PATH)
    (issued,) = mock_state.tokens
    assert callback.headers["Authorization"] == f"Bearer {issued}"
    assert [item["authenticated"] for item in mock_state.received] == [True]


async def test_token_and_callback_carry_the_configured_user_agent(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    transport: RecordingTransport,
) -> None:
    # KIZUNA Producción (balanceador de AWS) responde 403 al User-Agent de httpx (14/12/2026).
    assert Settings.model_fields["kizuna_http_user_agent"].default == (
        "Mozilla/5.0 (compatible; YMDP-ConsentPlatform/1.0)"
    )
    password_settings.kizuna_http_user_agent = "  Mozilla/5.0 (compatible; Prueba/1.0)  "
    notification = await send_one(session_factory, password_settings, make_notifier())

    assert notification.status == NotificationStatus.ENVIADO
    (token_request,) = transport.to(TOKEN_PATH)
    (callback,) = transport.to(CALLBACK_PATH)
    assert token_request.headers["User-Agent"] == "Mozilla/5.0 (compatible; Prueba/1.0)"
    assert callback.headers["User-Agent"] == "Mozilla/5.0 (compatible; Prueba/1.0)"


async def test_empty_user_agent_falls_back_to_httpx(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    transport: RecordingTransport,
) -> None:
    password_settings.kizuna_http_user_agent = " "
    await send_one(session_factory, password_settings, make_notifier())

    assert {request.headers["User-Agent"] for request in transport.requests} == {
        f"python-httpx/{httpx.__version__}"
    }


async def test_password_grant_encodes_special_characters(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MOCK_USERNAME", "usuario+uat@kizuna")
    monkeypatch.setenv("MOCK_PASSWORD", "cl@ve con&espacios=%")
    password_settings.kizuna_oauth_username = "usuario+uat@kizuna"
    password_settings.kizuna_oauth_password = SecretStr("cl@ve con&espacios=%")

    notification = await send_one(session_factory, password_settings, make_notifier())

    assert notification.status == NotificationStatus.ENVIADO


async def test_password_grant_sends_client_credentials_and_scope_only_when_configured(
    session_factory: Sessions, password_settings: Settings, make_notifier: Callable[..., KizunaNotifier]
) -> None:
    password_settings.kizuna_oauth_client_id = "cliente"
    password_settings.kizuna_oauth_client_secret = SecretStr("secreto")
    password_settings.kizuna_oauth_scope = "kizuna.api"
    transport = routed(kizuna(200, "Accepted", True))

    await send_one(session_factory, password_settings, make_notifier(transport))

    (request,) = transport.to(TOKEN_PATH)
    assert "Authorization" not in request.headers
    assert form(request) == {
        "grant_type": "password",
        "username": USERNAME,
        "password": PASSWORD,
        "scope": "kizuna.api",
        "client_id": "cliente",
        "client_secret": "secreto",
    }


async def test_password_grant_with_client_secret_basic(
    session_factory: Sessions, password_settings: Settings, make_notifier: Callable[..., KizunaNotifier]
) -> None:
    password_settings.kizuna_oauth_client_id = "cliente"
    password_settings.kizuna_oauth_client_secret = SecretStr("se:creto")
    password_settings.kizuna_oauth_client_auth_method = "client_secret_basic"
    transport = routed(kizuna(200, "Accepted", True))

    await send_one(session_factory, password_settings, make_notifier(transport))

    (request,) = transport.to(TOKEN_PATH)
    scheme, encoded = request.headers["Authorization"].split(" ")
    assert (scheme, base64.b64decode(encoded).decode()) == ("Basic", "cliente:se%3Acreto")
    assert form(request) == {"grant_type": "password", "username": USERNAME, "password": PASSWORD}


async def test_password_grant_with_a_client_id_and_no_secret(
    session_factory: Sessions, password_settings: Settings, make_notifier: Callable[..., KizunaNotifier]
) -> None:
    password_settings.kizuna_oauth_client_id = "cliente-publico"
    transport = routed(kizuna(200, "Accepted", True))

    await send_one(session_factory, password_settings, make_notifier(transport))

    (request,) = transport.to(TOKEN_PATH)
    assert form(request) == {
        "grant_type": "password",
        "username": USERNAME,
        "password": PASSWORD,
        "client_id": "cliente-publico",
    }


# --- R1.2: caché y renovación (sin cambios respecto de K1) ---


async def test_ten_concurrent_sends_request_a_single_token(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    mock_state: kizuna_mock.MockState,
) -> None:
    await create_many(session_factory, password_settings, 10)

    assert await make_notifier().reprocess_pending() == 10

    assert mock_state.token_requests == 1
    assert len(mock_state.received) == 10
    assert {item["kizuna_status"] for item in mock_state.received} == {"Accepted"}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_the_token_is_renewed_at_the_refresh_margin(password_settings: Settings) -> None:
    async def requests_after(moments: list[float]) -> int:
        clock = Clock()
        provider = KizunaTokenProvider(clock=clock)
        transport = routed(kizuna(200, "Accepted", True))
        start = clock.now
        async with httpx.AsyncClient(transport=transport) as client:
            for moment in moments:
                clock.now = start + moment
                await provider.get_token(client, password_settings)
        return len(transport.to(TOKEN_PATH))

    # expires_in 3600 − margen 300 = vigente 3300 s.
    assert await requests_after([0, 3299.9]) == 1
    assert await requests_after([0, 3300]) == 2


async def test_a_change_of_user_does_not_reuse_the_token(password_settings: Settings) -> None:
    provider = KizunaTokenProvider()
    transport = routed(kizuna(200, "Accepted", True))
    async with httpx.AsyncClient(transport=transport) as client:
        await provider.get_token(client, password_settings)
        await provider.get_token(client, password_settings)
        password_settings.kizuna_oauth_username = "otro-usuario"
        await provider.get_token(client, password_settings)
        password_settings.kizuna_oauth_grant_type = "client_credentials"
        await provider.get_token(client, password_settings)
    assert len(transport.to(TOKEN_PATH)) == 3


async def test_callback_401_renews_the_token_and_resends_once(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    mock_state: kizuna_mock.MockState,
    sleeps: list[float],
) -> None:
    await send_one(session_factory, password_settings, make_notifier(), "TRX-1", "10000001")
    # KIZUNA revoca el token que la API tiene en caché.
    mock_state.tokens.clear()

    notification = await send_one(session_factory, password_settings, make_notifier(), "TRX-2", "10000002")

    assert (notification.status, notification.attempts, notification.kizuna_status) == (
        NotificationStatus.ENVIADO,
        1,
        "Accepted",
    )
    assert mock_state.token_requests == 2
    assert mock_state.total_requests == 3  # 1 + (401 + reenvío)
    assert sleeps == []


async def test_a_second_401_ends_fallido(
    session_factory: Sessions, password_settings: Settings, make_notifier: Callable[..., KizunaNotifier]
) -> None:
    transport = routed(lambda _: httpx.Response(401, json={"Message": "Authorization has been denied."}))

    notification = await send_one(session_factory, password_settings, make_notifier(transport))

    assert (notification.status, notification.attempts, notification.last_http_status) == (
        NotificationStatus.FALLIDO,
        1,
        401,
    )
    assert notification.kizuna_status is None
    assert len(transport.to(TOKEN_PATH)) == 2
    assert len(transport.to(CALLBACK_PATH)) == 2


# --- R1.3: credenciales incorrectas y secretos ---


async def test_invalid_grant_ends_fallido_without_calling_the_callback(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    mock_state: kizuna_mock.MockState,
    sleeps: list[float],
) -> None:
    password_settings.kizuna_oauth_password = SecretStr("clave-equivocada")

    notification = await send_one(session_factory, password_settings, make_notifier())

    assert (notification.status, notification.attempts, notification.last_http_status) == (
        NotificationStatus.FALLIDO,
        1,
        400,
    )
    assert notification.last_error == "Token: HTTP 400: invalid_grant: Invalid credentials"
    assert notification.kizuna_status is None
    assert mock_state.total_requests == 0
    assert sleeps == []


@pytest.mark.parametrize(
    ("status_code", "body", "retryable"),
    [
        (401, {"error": "invalid_client"}, False),
        (400, {"error": "unsupported_grant_type"}, False),
        (503, {"error": "temporarily_unavailable"}, True),
    ],
)
async def test_token_error_policy_is_unchanged(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    status_code: int,
    body: dict[str, str],
    retryable: bool,
) -> None:
    transport = routed(kizuna(200, "Accepted", True), token=lambda _: httpx.Response(status_code, json=body))

    notification = await send_one(session_factory, password_settings, make_notifier(transport))

    assert notification.status == NotificationStatus.FALLIDO
    assert notification.attempts == (4 if retryable else 1)
    assert notification.last_error == f"Token: HTTP {status_code}: {body['error']}"
    assert transport.to(CALLBACK_PATH) == []


async def test_password_user_and_tokens_never_reach_logs_or_last_error(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    mock_state: kizuna_mock.MockState,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def echoing_token(_: httpx.Request) -> httpx.Response:
        # Un servidor que repite la contraseña en su error: no debe llegar a last_error.
        return httpx.Response(
            400, json={"error": "invalid_grant", "error_description": f"clave {PASSWORD} incorrecta"}
        )

    with caplog.at_level(logging.DEBUG):
        ok = await send_one(session_factory, password_settings, make_notifier(), "TRX-1", "10000001")
        # Sin el token en caché: el segundo envío pide uno nuevo al servidor que falla.
        get_kizuna_token_provider.cache_clear()
        failed = await send_one(
            session_factory,
            password_settings,
            make_notifier(routed(kizuna(200, "Accepted", True), token=echoing_token)),
            "TRX-2",
            "10000002",
        )

    assert ok.status == NotificationStatus.ENVIADO
    assert failed.last_error == "Token: HTTP 400: invalid_grant: clave **** incorrecta"
    (issued,) = mock_state.tokens
    logged = app_logs(caplog)
    assert "Token de KIZUNA obtenido" in logged
    for secret in (PASSWORD, USERNAME, issued, "Bearer"):
        assert secret not in logged
    for notification in (ok, failed):
        assert PASSWORD not in (notification.last_error or "")
        assert issued not in (notification.last_error or "")


# --- R1.4: payload v2 (3.2) ---


def consent(**values: Any) -> Consent:
    base: dict[str, Any] = {
        "transaction_id": "100002001",
        "customer_id": "76299887",
        "dealer_code": "CL0001",
        "consent_personal_data": True,
        "consent_marketing_yamaha": False,
        "consent_marketing_dealer": True,
        "responded_at": datetime(2026, 11, 2, 18, 35, 12, 987654, tzinfo=UTC),
        "is_deleted": 0,
    }
    return Consent(**{**base, **values})


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        # Principal aceptado.
        (consent(), (True, False, True)),
        # Copia vinculada (RN-04): su propio identifierId, los datos del principal.
        (consent(transaction_id="100002002", source_transaction_id="100002001"), (True, False, True)),
        # NO_ACEPTADO (RN-01): marketing en false aunque en la base hubiera quedado true.
        (
            consent(consent_personal_data=False, consent_marketing_yamaha=True, is_deleted=1),
            (False, False, False),
        ),
        # Checks en null → false.
        (
            consent(consent_personal_data=None, consent_marketing_yamaha=None, consent_marketing_dealer=None),
            (False, False, False),
        ),
    ],
)
def test_payload_has_exactly_the_seven_v2_keys(record: Consent, expected: tuple[bool, bool, bool]) -> None:
    payload = build_kizuna_payload(record, LIMA)

    assert set(payload) == V2_KEYS
    assert payload["identifierId"] == record.transaction_id
    assert (payload["customerId"], payload["dealerCode"]) == ("76299887", "CL0001")
    # Hora de Lima, sin fracciones de segundo.
    assert payload["consentDateTime"] == "2026-11-02T13:35:12-05:00"
    checks = (
        payload["personalDataConsent"],
        payload["marketingConsentYMDP"],
        payload["marketingConsentDealer"],
    )
    assert checks == expected
    assert all(isinstance(value, bool) for value in checks)


# --- R1.5: respuesta de KIZUNA (tabla 3.3) ---


async def test_accepted_ends_enviado(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="app.services.kizuna_notifications"):
        notification = await send_one(session_factory, password_settings, make_notifier())

    assert (notification.status, notification.attempts, notification.kizuna_status) == (
        NotificationStatus.ENVIADO,
        1,
        "Accepted",
    )
    assert (notification.last_http_status, notification.last_error) == (200, None)
    (sent,) = [r for r in caplog.records if r.getMessage() == "Respuesta enviada a KIZUNA"]
    assert sent.kizuna_status == "Accepted"
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


async def test_superseded_ends_enviado_and_is_logged_as_info(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("MOCK_CONSENT_STATUS", "Superseded")
    with caplog.at_level(logging.INFO, logger="app.services.kizuna_notifications"):
        notification = await send_one(session_factory, password_settings, make_notifier())

    assert (notification.status, notification.attempts, notification.kizuna_status) == (
        NotificationStatus.ENVIADO,
        1,
        "Superseded",
    )
    (sent,) = [r for r in caplog.records if r.getMessage() == "Respuesta enviada a KIZUNA"]
    assert (sent.levelno, sent.kizuna_status) == (logging.INFO, "Superseded")
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


async def test_2xx_with_received_false_ends_fallido_without_retry(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    sleeps: list[float],
) -> None:
    transport = routed(kizuna(200, "Accepted", False))

    notification = await send_one(session_factory, password_settings, make_notifier(transport))

    assert (notification.status, notification.attempts, notification.last_http_status) == (
        NotificationStatus.FALLIDO,
        1,
        200,
    )
    assert notification.kizuna_status == "Accepted"
    assert notification.last_error.startswith('HTTP 200: {"IdentifierId"')
    assert sleeps == []


@pytest.mark.parametrize(
    ("response", "kizuna_status"),
    [
        (httpx.Response(200), None),
        (httpx.Response(204), None),
        (httpx.Response(200, text="OK"), None),
        (httpx.Response(200, json=["no", "es", "objeto"]), None),
        (httpx.Response(200, json={"Received": True}), None),
        (httpx.Response(200, json={"Received": True, "Status": "Queued"}), "Queued"),
        (httpx.Response(201, json={"Status": ""}), None),
    ],
)
async def test_2xx_without_a_known_status_ends_enviado_with_warning(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    caplog: pytest.LogCaptureFixture,
    response: httpx.Response,
    kizuna_status: str | None,
) -> None:
    transport = routed(lambda _: response)
    with caplog.at_level(logging.WARNING, logger="app.services.kizuna_notifications"):
        notification = await send_one(session_factory, password_settings, make_notifier(transport))

    assert (notification.status, notification.attempts, notification.kizuna_status) == (
        NotificationStatus.ENVIADO,
        1,
        kizuna_status,
    )
    assert [r.getMessage() for r in caplog.records] == ["Respuesta de KIZUNA sin Status conocido"]


@pytest.mark.parametrize(
    ("status", "message"),
    [
        ("Invalid", "IdentifierId is required."),
        ("Mismatch", "CustomerId / DealerCode do not match the consent request."),
    ],
)
async def test_400_invalid_or_mismatch_ends_fallido_without_retry(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    sleeps: list[float],
    status: str,
    message: str,
) -> None:
    transport = routed(kizuna(400, status, False, Message=message))

    notification = await send_one(session_factory, password_settings, make_notifier(transport))

    assert (notification.status, notification.attempts, notification.last_http_status) == (
        NotificationStatus.FALLIDO,
        1,
        400,
    )
    assert notification.kizuna_status == status
    assert notification.last_error.startswith("HTTP 400: ")
    assert (
        f'"Status": "{status}"' in notification.last_error
        or f'"Status":"{status}"' in notification.last_error
    )
    assert sleeps == []


async def test_mismatch_from_the_mock(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MOCK_CONSENT_STATUS", "Mismatch")
    notification = await send_one(session_factory, password_settings, make_notifier())
    assert (notification.status, notification.attempts, notification.kizuna_status) == (
        NotificationStatus.FALLIDO,
        1,
        "Mismatch",
    )


async def test_404_not_found_ends_fallido_without_retry(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    monkeypatch: pytest.MonkeyPatch,
    sleeps: list[float],
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("MOCK_CONSENT_STATUS", "NotFound")
    with caplog.at_level(logging.ERROR, logger="app.services.kizuna_notifications"):
        notification = await send_one(session_factory, password_settings, make_notifier())

    assert (notification.status, notification.attempts, notification.last_http_status) == (
        NotificationStatus.FALLIDO,
        1,
        404,
    )
    assert notification.kizuna_status == "NotFound"
    assert sleeps == []
    (error,) = caplog.records
    assert error.getMessage() == "No se pudo enviar la respuesta a KIZUNA: respuesta no reintentable"
    assert error.kizuna_status == "NotFound"
    # El Message de KIZUNA no va al log.
    assert "IdentifierId not found" not in app_logs(caplog)


async def test_a_404_without_body_also_ends_fallido(
    session_factory: Sessions, password_settings: Settings, make_notifier: Callable[..., KizunaNotifier]
) -> None:
    notification = await send_one(
        session_factory, password_settings, make_notifier(routed(lambda _: httpx.Response(404)))
    )
    assert (notification.status, notification.attempts, notification.kizuna_status) == (
        NotificationStatus.FALLIDO,
        1,
        None,
    )
    assert notification.last_error == "HTTP 404"


@pytest.mark.parametrize("status_code", [403, 409, 422, 302])
async def test_403_other_4xx_and_3xx_end_fallido_without_retry(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    sleeps: list[float],
    status_code: int,
) -> None:
    transport = routed(lambda _: httpx.Response(status_code))

    notification = await send_one(session_factory, password_settings, make_notifier(transport))

    assert (notification.status, notification.attempts, notification.last_http_status) == (
        NotificationStatus.FALLIDO,
        1,
        status_code,
    )
    # 403 no renueva el token (solo el 401).
    assert len(transport.to(TOKEN_PATH)) == 1
    assert sleeps == []


async def test_500_error_is_retried_and_exhausted_ends_fallido(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    monkeypatch: pytest.MonkeyPatch,
    sleeps: list[float],
    mock_state: kizuna_mock.MockState,
) -> None:
    monkeypatch.setenv("MOCK_CONSENT_STATUS", "Error")

    notification = await send_one(session_factory, password_settings, make_notifier())

    assert (notification.status, notification.attempts, notification.last_http_status) == (
        NotificationStatus.FALLIDO,
        4,
        500,
    )
    assert notification.kizuna_status == "Error"
    assert sleeps == [5, 30, 120]
    assert mock_state.total_requests == 4
    # Un solo token para los cuatro intentos.
    assert mock_state.token_requests == 1


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(503, json={"IdentifierId": "TRX-1", "Received": False, "Status": "Error"}),
        httpx.Response(502),
        httpx.Response(429),
        httpx.ConnectError("sin conexión"),
        httpx.ReadTimeout("lento"),
    ],
)
async def test_5xx_429_and_network_errors_are_retried(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    sleeps: list[float],
    failure: httpx.Response | Exception,
) -> None:
    calls: list[int] = []

    def callback(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            if isinstance(failure, Exception):
                raise failure
            return failure
        return kizuna(200, "Accepted", True)(request)

    notification = await send_one(session_factory, password_settings, make_notifier(routed(callback)))

    assert (notification.status, notification.attempts, notification.kizuna_status) == (
        NotificationStatus.ENVIADO,
        2,
        "Accepted",
    )
    assert notification.last_error is None
    assert sleeps == [5]


async def test_kizuna_status_keeps_the_last_response_that_brought_it(
    session_factory: Sessions, password_settings: Settings, make_notifier: Callable[..., KizunaNotifier]
) -> None:
    responses: list[httpx.Response | Exception] = [
        httpx.Response(500, json={"Received": False, "Status": "Error"}),
        httpx.ConnectError("sin conexión"),
        httpx.Response(503),
        httpx.ReadTimeout("lento"),
    ]

    def callback(_: httpx.Request) -> httpx.Response:
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    notification = await send_one(session_factory, password_settings, make_notifier(routed(callback)))

    assert (notification.status, notification.attempts) == (NotificationStatus.FALLIDO, 4)
    assert notification.kizuna_status == "Error"
    assert notification.last_error == "Timeout: ReadTimeout"


@pytest.mark.parametrize(
    ("body", "status", "kizuna_status"),
    [
        (
            {"identifierid": "TRX-1", "received": False, "status": "Mismatch"},
            NotificationStatus.FALLIDO,
            "Mismatch",
        ),
        ({"RECEIVED": True, "STATUS": "accepted"}, NotificationStatus.ENVIADO, "accepted"),
        ({"Received": "false", "Status": "Accepted"}, NotificationStatus.ENVIADO, "Accepted"),
        ({"Received": True, "Status": "S" * 40}, NotificationStatus.ENVIADO, "S" * 30),
        ({"Received": True, "Status": 7}, NotificationStatus.ENVIADO, None),
    ],
)
async def test_response_keys_are_case_insensitive_and_values_are_checked(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    body: dict[str, Any],
    status: NotificationStatus,
    kizuna_status: str | None,
) -> None:
    # `Received` cuenta solo como booleano JSON ("false" texto no es false); Status se recorta a 30.
    transport = routed(lambda _: httpx.Response(200, json=body))

    notification = await send_one(session_factory, password_settings, make_notifier(transport))

    assert (notification.status, notification.kizuna_status) == (status, kizuna_status)


async def test_known_status_is_case_insensitive_for_the_warning(
    session_factory: Sessions,
    password_settings: Settings,
    make_notifier: Callable[..., KizunaNotifier],
    caplog: pytest.LogCaptureFixture,
) -> None:
    transport = routed(lambda _: httpx.Response(200, json={"Received": True, "Status": "SUPERSEDED"}))
    with caplog.at_level(logging.WARNING, logger="app.services.kizuna_notifications"):
        notification = await send_one(session_factory, password_settings, make_notifier(transport))
    assert notification.status == NotificationStatus.ENVIADO
    assert caplog.records == []


# --- R1.7: chequeo al arrancar (3.6) ---


def settings_with(**values: Any) -> Settings:
    base: dict[str, Any] = {
        "kizuna_callback_enabled": True,
        "kizuna_callback_url": f"{BASE}/api/consent/consent-response",
        "kizuna_callback_auth_mode": "oauth2",
        "kizuna_oauth_grant_type": "password",
        "kizuna_oauth_token_url": f"{BASE}/token",
        "kizuna_oauth_username": USERNAME,
        "kizuna_oauth_password": PASSWORD,
    }
    return Settings(_env_file=None, database_url="postgresql+asyncpg://x", **{**base, **values})


def test_startup_ok_with_password_grant_and_no_client_credentials(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="app.integrations.kizuna_client"):
        check_kizuna_settings(settings_with())
    assert caplog.records == []


@pytest.mark.parametrize(
    ("values", "problem"),
    [
        ({"kizuna_oauth_token_url": ""}, "falta KIZUNA_OAUTH_TOKEN_URL"),
        ({"kizuna_oauth_username": "  "}, "falta KIZUNA_OAUTH_USERNAME"),
        ({"kizuna_oauth_password": ""}, "falta KIZUNA_OAUTH_PASSWORD"),
        ({"kizuna_callback_auth_header": "X-Kizuna-Key"}, "KIZUNA_CALLBACK_AUTH_HEADER debe quedar vacío"),
        (
            {"app_env": "production", "kizuna_oauth_token_url": "https://kizuna.example/ymdp_api/token"},
            "KIZUNA_CALLBACK_URL debe ser https",
        ),
        (
            {
                "app_env": "production",
                "kizuna_callback_url": "https://kizuna.example/ymdp_api/api/consent/consent-response",
            },
            "KIZUNA_OAUTH_TOKEN_URL debe ser https",
        ),
        ({"kizuna_callback_url": ""}, "falta KIZUNA_CALLBACK_URL"),
    ],
)
def test_startup_fails_with_invalid_password_settings(values: dict[str, Any], problem: str) -> None:
    with pytest.raises(KizunaConfigurationError, match=problem):
        check_kizuna_settings(settings_with(**values))


def test_startup_error_names_the_grant(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.CRITICAL), pytest.raises(KizunaConfigurationError) as raised:
        check_kizuna_settings(settings_with(kizuna_oauth_password=""))
    assert "KIZUNA_OAUTH_GRANT_TYPE=password" in str(raised.value)
    assert [r.levelno for r in caplog.records if r.name == "app.integrations.kizuna_client"] == [
        logging.CRITICAL
    ]
    # El mensaje nombra la variable, nunca su valor.
    assert USERNAME not in str(raised.value)


def test_client_credentials_still_requires_its_four_values() -> None:
    with pytest.raises(KizunaConfigurationError, match="falta KIZUNA_OAUTH_CLIENT_ID"):
        check_kizuna_settings(settings_with(kizuna_oauth_grant_type="client_credentials"))


def test_startup_ok_in_production_with_https(caplog: pytest.LogCaptureFixture) -> None:
    settings = settings_with(
        app_env="production",
        kizuna_callback_url="https://kizuna.example/ymdp_api/api/consent/consent-response",
        kizuna_oauth_token_url="https://kizuna.example/ymdp_api/token",
        kizuna_callback_timeout_seconds=60,
    )
    with caplog.at_level(logging.WARNING, logger="app.integrations.kizuna_client"):
        check_kizuna_settings(settings)
    # Timeout 60 + espera 120 = 180 s < 10 minutos de reproceso: sin WARNING (3.5).
    assert caplog.records == []


def test_disabled_callback_skips_the_password_checks() -> None:
    check_kizuna_settings(settings_with(kizuna_callback_enabled=False, kizuna_oauth_password=""))


def test_grant_type_is_case_insensitive_and_validated() -> None:
    assert settings_with(kizuna_oauth_grant_type=" PASSWORD ").kizuna_oauth_grant_type == "password"
    with pytest.raises(ValidationError):
        settings_with(kizuna_oauth_grant_type="authorization_code")


def test_username_is_trimmed_and_password_is_secret() -> None:
    settings = settings_with(kizuna_oauth_username=f" {USERNAME}\n")
    assert settings.kizuna_oauth_username == USERNAME
    assert PASSWORD not in repr(settings)


# --- R1.11: Postman (3.9) ---


def postman_folder(name: str) -> dict[str, Any]:
    collection = json.loads((PROJECT_ROOT / "postman" / "collection.json").read_text(encoding="utf-8"))
    (folder,) = [item for item in collection["item"] if item["name"] == name]
    return folder


def postman_variables() -> dict[str, str]:
    collection = json.loads((PROJECT_ROOT / "postman" / "collection.json").read_text(encoding="utf-8"))
    return {variable["key"]: variable["value"] for variable in collection["variable"]}


def test_postman_outbound_folder_has_token_and_consent_response() -> None:
    folder = postman_folder("KIZUNA salida (Token + Consent Response)")
    assert folder["auth"] == {"type": "noauth"}
    variables = postman_variables()
    assert variables["kizuna_base_url"] == "http://localhost:8081/ymdp_api"
    # Las credenciales nunca van en la colección (repo público).
    assert (variables["kizuna_username"], variables["kizuna_password"], variables["kizuna_access_token"]) == (
        "",
        "",
        "",
    )

    token, consent_response = folder["item"]
    assert token["request"]["url"]["raw"] == "{{kizuna_base_url}}/token"
    assert {pair["key"]: pair["value"] for pair in token["request"]["body"]["urlencoded"]} == {
        "grant_type": "password",
        "username": "{{kizuna_username}}",
        "password": "{{kizuna_password}}",
    }
    assert "kizuna_access_token" in "\n".join(token["event"][0]["script"]["exec"])

    request = consent_response["request"]
    assert request["url"]["raw"] == "{{kizuna_base_url}}/api/consent/consent-response"
    headers = {header["key"]: header["value"] for header in request["header"]}
    assert headers["Authorization"] == "Bearer {{kizuna_access_token}}"
    assert set(json.loads(request["body"]["raw"])) == V2_KEYS
    examples = {
        (example["code"], json.loads(example["body"])["Status"]) for example in consent_response["response"]
    }
    assert examples == {
        (200, "Accepted"),
        (200, "Superseded"),
        (400, "Invalid"),
        (400, "Mismatch"),
        (404, "NotFound"),
        (500, "Error"),
    }


async def test_postman_requests_work_against_the_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Los dos requests de la carpeta, con las variables del mock, responden 200 (como en Postman)."""
    folder = postman_folder("KIZUNA salida (Token + Consent Response)")
    token_request, consent_request = (item["request"] for item in folder["item"])
    values = {"kizuna_username": "mock-user", "kizuna_password": "mock-password"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=kizuna_mock.app), base_url="http://mock/ymdp_api"
    ) as client:
        form_data = {
            pair["key"]: values.get(pair["value"].strip("{}"), pair["value"])
            for pair in token_request["body"]["urlencoded"]
        }
        token = await client.post("/token", data=form_data)
        assert token.status_code == 200
        response = await client.post(
            "/api/consent/consent-response",
            content=consent_request["body"]["raw"],
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token.json()['access_token']}",
            },
        )
    assert (response.status_code, response.json()["Status"]) == (200, "Accepted")


def test_postman_kizuna_folders_document_identifier_id() -> None:
    # Lo que usa KIZUNA (3.8): el alta acepta identifierId; el request de ejemplo sigue con IdentifierId.
    for name in ("KIZUNA (API Key)", "KIZUNA vía Cloud Run IAM"):
        register = postman_folder(name)["item"][0]
        assert "`identifierId`" in register["request"]["description"]
        assert '"IdentifierId"' in register["request"]["body"]["raw"]
