"""Mock de KIZUNA (mocks/kizuna_mock): rutas y respuestas de INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md, 3.7
(criterio R1.8), y el token al estilo Entra ID del modo client_credentials (INTEGRACION_KIZUNA_OAUTH2.spec.md, 6).
"""

import base64
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from mocks.kizuna_mock.main import app

# Contrato v2 del Consent Response API de KIZUNA (sección 2.2).
PAYLOAD: dict[str, Any] = {
    "identifierId": "100002001",
    "customerId": "12345678",
    "dealerCode": "CL0001",
    "consentDateTime": "2026-11-02T13:35:00-05:00",
    "personalDataConsent": True,
    "marketingConsentYMDP": False,
    "marketingConsentDealer": False,
}
URL = "/ymdp_api/api/consent/consent-response"
LEGACY_URL = "/kizuna/consent-result"
TOKEN_URL = "/ymdp_api/token"
PASSWORD_FORM = {"grant_type": "password", "username": "mock-user", "password": "mock-password"}
MOCK_VARIABLES = (
    "MOCK_FAIL_TIMES",
    "MOCK_RESPONSE_DELAY_SECONDS",
    "MOCK_REQUIRE_AUTH",
    "MOCK_USERNAME",
    "MOCK_PASSWORD",
    "MOCK_CONSENT_STATUS",
    "MOCK_CLIENT_ID",
    "MOCK_CLIENT_SECRET",
    "MOCK_TOKEN_EXPIRES_IN",
    "MOCK_TOKEN_FAIL_TIMES",
)


@pytest.fixture
async def client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    for name in MOCK_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://mock") as c:
        await c.delete("/kizuna/received")
        await c.delete("/kizuna/oauth/tokens")
        yield c


def kizuna_body(identifier_id: str | None, received: bool, status: str, message: str) -> dict[str, Any]:
    return {"IdentifierId": identifier_id, "Received": received, "Status": status, "Message": message}


# --- Consent Response API (sección 2.3) ---


@pytest.mark.parametrize("url", [URL, LEGACY_URL])
async def test_accepts_a_valid_payload(client: httpx.AsyncClient, url: str) -> None:
    response = await client.post(url, json=PAYLOAD)

    assert response.status_code == 200
    assert response.json() == kizuna_body("100002001", True, "Accepted", "Consent response applied.")
    listing = (await client.get("/kizuna/received")).json()
    assert listing["total_requests"] == 1
    (item,) = listing["received"]
    assert item["payload"] == PAYLOAD
    assert (item["kizuna_status"], item["authenticated"]) == ("Accepted", False)


async def test_accepts_a_rejection_with_all_false(client: httpx.AsyncClient) -> None:
    payload = {**PAYLOAD, "personalDataConsent": False}
    assert (await client.post(URL, json=payload)).status_code == 200


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({k: v for k, v in PAYLOAD.items() if k != "identifierId"}, "IdentifierId is required."),
        # El payload v1 (IdentifierId, marketingConsentDEALER) ya no cumple el contrato.
        (
            {"IdentifierId": "100002001", **{k: v for k, v in PAYLOAD.items() if k != "identifierId"}},
            "IdentifierId is required.",
        ),
        ({**PAYLOAD, "identifierId": "x" * 51}, "IdentifierId exceeds the maximum length of 50."),
        ({**PAYLOAD, "customerId": ""}, "CustomerId is required."),
        ({**PAYLOAD, "customerId": "1" * 51}, "CustomerId exceeds the maximum length of 50."),
        ({**PAYLOAD, "dealerCode": "D" * 31}, "DealerCode exceeds the maximum length of 30."),
        ({k: v for k, v in PAYLOAD.items() if k != "consentDateTime"}, "ConsentDateTime is required."),
        ({**PAYLOAD, "consentDateTime": "ayer"}, "ConsentDateTime is not a valid date."),
        ({**PAYLOAD, "consentDateTime": "2026-11-02T13:35:00"}, "ConsentDateTime is not a valid date."),
        ({**PAYLOAD, "marketingConsentYMDP": None}, "MarketingConsentYMDP is required."),
        ({**PAYLOAD, "personalDataConsent": "true"}, "PersonalDataConsent is required."),
        (
            {k: v for k, v in PAYLOAD.items() if k != "marketingConsentDealer"},
            "MarketingConsentDealer is required.",
        ),
    ],
)
async def test_an_invalid_payload_gets_400_invalid(
    client: httpx.AsyncClient, payload: dict[str, Any], message: str
) -> None:
    response = await client.post(URL, json=payload)

    assert response.status_code == 400
    expected_id = payload["identifierId"] if isinstance(payload.get("identifierId"), str) else None
    assert response.json() == kizuna_body(expected_id, False, "Invalid", message)
    assert (await client.get("/kizuna/received")).json()["received"] == []


async def test_a_body_that_is_not_json_gets_400_invalid(client: httpx.AsyncClient) -> None:
    response = await client.post(URL, content=b"no es json", headers={"Content-Type": "application/json"})
    assert (response.status_code, response.json()["Status"]) == (400, "Invalid")


@pytest.mark.parametrize(
    ("forced", "status_code", "status", "received", "message"),
    [
        ("Accepted", 200, "Accepted", True, "Consent response applied."),
        (
            "Superseded",
            200,
            "Superseded",
            True,
            "Consent response stored; a newer consent request exists for this unit.",
        ),
        ("mismatch", 400, "Mismatch", False, "CustomerId / DealerCode do not match the consent request."),
        ("NotFound", 404, "NotFound", False, "IdentifierId not found."),
        ("Error", 500, "Error", False, "Consent response could not be processed."),
        ("otro", 200, "Accepted", True, "Consent response applied."),
    ],
)
async def test_mock_consent_status_forces_the_response(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    forced: str,
    status_code: int,
    status: str,
    received: bool,
    message: str,
) -> None:
    monkeypatch.setenv("MOCK_CONSENT_STATUS", forced)

    response = await client.post(URL, json=PAYLOAD)

    assert response.status_code == status_code
    assert response.json() == kizuna_body("100002001", received, status, message)
    listing = (await client.get("/kizuna/received")).json()
    # Solo lo que KIZUNA recibió (Received=true) queda en la lista.
    assert [item["kizuna_status"] for item in listing["received"]] == ([status] if received else [])


async def test_fail_times_returns_500_error_first_n_requests(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_FAIL_TIMES", "3")
    responses = [await client.post(URL, json=PAYLOAD) for _ in range(4)]
    assert [response.status_code for response in responses] == [500, 500, 500, 200]
    assert responses[0].json() == kizuna_body(
        "100002001", False, "Error", "Consent response could not be processed."
    )

    listing = (await client.get("/kizuna/received")).json()
    assert listing["total_requests"] == 4
    assert len(listing["received"]) == 1


async def test_response_delay(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MOCK_RESPONSE_DELAY_SECONDS", "0.2")
    start = time.perf_counter()
    await client.post(URL, json=PAYLOAD)
    assert time.perf_counter() - start >= 0.2


async def test_logs_masked_document(client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="kizuna_mock"):
        await client.post(URL, json=PAYLOAD)
    assert "****5678" in caplog.text
    assert "12345678" not in caplog.text


# --- Token API de KIZUNA (password grant, sección 2.1) ---


async def get_token(client: httpx.AsyncClient) -> str:
    response = await client.post(TOKEN_URL, data=PASSWORD_FORM)
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


async def test_password_grant_issues_a_bearer_token(client: httpx.AsyncClient) -> None:
    response = await client.post(TOKEN_URL, data=PASSWORD_FORM)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"access_token", "token_type", "expires_in"}
    assert (body["token_type"], body["expires_in"]) == ("bearer", 3600)
    assert body["access_token"]
    assert (await client.get("/kizuna/received")).json()["token_requests"] == 1


async def test_password_grant_ignores_client_id_and_scope(client: httpx.AsyncClient) -> None:
    data = {**PASSWORD_FORM, "client_id": "algo", "client_secret": "otro", "scope": "x"}
    assert (await client.post(TOKEN_URL, data=data)).status_code == 200


async def test_password_grant_credentials_are_configurable(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_USERNAME", "usuario-uat")
    monkeypatch.setenv("MOCK_PASSWORD", "clave con espacios&=")
    data = {"grant_type": "password", "username": "usuario-uat", "password": "clave con espacios&="}
    assert (await client.post(TOKEN_URL, data=data)).status_code == 200
    assert (await client.post(TOKEN_URL, data=PASSWORD_FORM)).status_code == 400


@pytest.mark.parametrize(
    ("data", "error", "description"),
    [
        ({**PASSWORD_FORM, "password": "otra"}, "invalid_grant", "Invalid credentials"),
        ({**PASSWORD_FORM, "username": "otro"}, "invalid_grant", "Invalid credentials"),
        ({k: v for k, v in PASSWORD_FORM.items() if k != "password"}, "invalid_grant", "Invalid credentials"),
        ({**PASSWORD_FORM, "grant_type": "client_credentials"}, "unsupported_grant_type", None),
        ({k: v for k, v in PASSWORD_FORM.items() if k != "grant_type"}, "invalid_request", None),
    ],
)
async def test_password_grant_errors(
    client: httpx.AsyncClient, data: dict[str, str], error: str, description: str | None
) -> None:
    response = await client.post(TOKEN_URL, data=data)
    assert (response.status_code, response.json()["error"]) == (400, error)
    if description is not None:
        assert response.json()["error_description"] == description


async def test_password_grant_requires_form_urlencoded(client: httpx.AsyncClient) -> None:
    response = await client.post(TOKEN_URL, json=PASSWORD_FORM)
    assert (response.status_code, response.json()["error"]) == (400, "invalid_request")


async def test_token_fail_times_and_expires_in(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_TOKEN_FAIL_TIMES", "1")
    monkeypatch.setenv("MOCK_TOKEN_EXPIRES_IN", "60")
    assert (await client.post(TOKEN_URL, data=PASSWORD_FORM)).status_code == 500
    response = await client.post(TOKEN_URL, data=PASSWORD_FORM)
    assert (response.status_code, response.json()["expires_in"]) == (200, 60)


async def test_require_auth_accepts_only_issued_bearers(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_REQUIRE_AUTH", "true")
    token = await get_token(client)

    assert (await client.post(URL, json=PAYLOAD)).status_code == 401
    assert (await client.post(URL, json=PAYLOAD, headers={"Authorization": "Bearer otro"})).status_code == 401
    assert (
        await client.post(URL, json=PAYLOAD, headers={"Authorization": f"Bearer {token}"})
    ).status_code == 200

    # Revocación: el mismo token deja de servir.
    assert (await client.delete("/kizuna/oauth/tokens")).status_code == 204
    assert (
        await client.post(URL, json=PAYLOAD, headers={"Authorization": f"Bearer {token}"})
    ).status_code == 401

    listing = (await client.get("/kizuna/received")).json()
    assert listing["total_requests"] == 4
    assert [item["authenticated"] for item in listing["received"]] == [True]


async def test_require_auth_is_checked_before_the_payload(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_REQUIRE_AUTH", "true")
    assert (await client.post(URL, json={})).status_code == 401


async def test_without_require_auth_records_whether_the_bearer_was_valid(client: httpx.AsyncClient) -> None:
    token = await get_token(client)
    await client.post(URL, json=PAYLOAD)
    await client.post(URL, json=PAYLOAD, headers={"Authorization": f"Bearer {token}"})

    listing = (await client.get("/kizuna/received")).json()
    assert [item["authenticated"] for item in listing["received"]] == [False, True]


async def test_reset_clears_token_requests_but_keeps_tokens(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_REQUIRE_AUTH", "true")
    token = await get_token(client)
    await client.delete("/kizuna/received")

    assert (await client.get("/kizuna/received")).json()["token_requests"] == 0
    assert (
        await client.post(URL, json=PAYLOAD, headers={"Authorization": f"Bearer {token}"})
    ).status_code == 200


# --- Token al estilo Entra ID (modo client_credentials; INTEGRACION_KIZUNA_OAUTH2.spec.md, sección 6) ---

CLIENT_TOKEN_URL = "/kizuna/oauth/token"
CLIENT_FORM = {
    "grant_type": "client_credentials",
    "client_id": "mock-client",
    "client_secret": "mock-secret",
    "scope": "api://kizuna-mock/.default",
}


async def test_client_credentials_token_in_the_body(client: httpx.AsyncClient) -> None:
    response = await client.post(CLIENT_TOKEN_URL, data=CLIENT_FORM)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"token_type", "expires_in", "ext_expires_in", "access_token"}
    assert (body["token_type"], body["expires_in"], body["ext_expires_in"]) == ("Bearer", 3600, 3600)
    assert (await client.get("/kizuna/received")).json()["token_requests"] == 1


async def test_client_credentials_token_with_basic_credentials(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_CLIENT_SECRET", "a:b c+d")
    basic = base64.b64encode(b"mock-client:a%3Ab+c%2Bd").decode()
    response = await client.post(
        CLIENT_TOKEN_URL,
        data={"grant_type": "client_credentials", "scope": "x/.default"},
        headers={"Authorization": f"Basic {basic}"},
    )
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    ("data", "headers", "status_code", "error"),
    [
        ({**CLIENT_FORM, "client_secret": "otro"}, {}, 401, "invalid_client"),
        ({k: v for k, v in CLIENT_FORM.items() if k != "client_secret"}, {}, 401, "invalid_client"),
        ({k: v for k, v in CLIENT_FORM.items() if k != "grant_type"}, {}, 400, "invalid_request"),
        ({**CLIENT_FORM, "grant_type": "password"}, {}, 400, "unsupported_grant_type"),
        ({k: v for k, v in CLIENT_FORM.items() if k != "scope"}, {}, 400, "invalid_request"),
        (CLIENT_FORM, {"Authorization": "Basic bW9jay1jbGllbnQ6bW9jay1zZWNyZXQ="}, 400, "invalid_request"),
    ],
)
async def test_client_credentials_errors_follow_rfc_6749(
    client: httpx.AsyncClient, data: dict, headers: dict, status_code: int, error: str
) -> None:
    response = await client.post(CLIENT_TOKEN_URL, data=data, headers=headers)
    assert (response.status_code, response.json()["error"]) == (status_code, error)
    assert response.json()["error_description"]


async def test_client_credentials_requires_form_urlencoded(client: httpx.AsyncClient) -> None:
    response = await client.post(CLIENT_TOKEN_URL, json=CLIENT_FORM)
    assert (response.status_code, response.json()["error"]) == (400, "invalid_request")


async def test_tokens_of_both_endpoints_work_on_both_callback_routes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_REQUIRE_AUTH", "true")
    password_token = await get_token(client)
    client_token = (await client.post(CLIENT_TOKEN_URL, data=CLIENT_FORM)).json()["access_token"]
    for token in (password_token, client_token):
        for url in (URL, LEGACY_URL):
            headers = {"Authorization": f"Bearer {token}"}
            assert (await client.post(url, json=PAYLOAD, headers=headers)).status_code == 200


async def test_logs_never_contain_passwords_secrets_or_tokens(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_REQUIRE_AUTH", "true")
    with caplog.at_level(logging.DEBUG, logger="kizuna_mock"):
        token = await get_token(client)
        await client.post(TOKEN_URL, data={**PASSWORD_FORM, "password": "otra-clave"})
        client_token = (await client.post(CLIENT_TOKEN_URL, data=CLIENT_FORM)).json()["access_token"]
        await client.post(CLIENT_TOKEN_URL, data={**CLIENT_FORM, "client_secret": "otro-secreto"})
        await client.post(URL, json=PAYLOAD, headers={"Authorization": f"Bearer {token}"})
        await client.post(URL, json=PAYLOAD, headers={"Authorization": "Bearer token-falso"})
    for secret in (
        "mock-password",
        "otra-clave",
        "mock-user",
        "mock-secret",
        "otro-secreto",
        token,
        client_token,
        "token-falso",
    ):
        assert secret not in caplog.text
