"""Mock de KIZUNA para pruebas locales (M5). No se despliega en Producción.

Es independiente del backend (no importa `app`): corre en su propio contenedor.

Imita las rutas reales de KIZUNA (INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md, 3.7), para que la configuración local
tenga la forma de la real (<base> = http://localhost:8081/ymdp_api):
- POST /ymdp_api/token: Token API, OAuth 2.0 password grant (form-urlencoded: grant_type=password, username,
  password). Credenciales válidas: MOCK_USERNAME / MOCK_PASSWORD (por defecto mock-user / mock-password). Credenciales
  malas → 400 invalid_grant ("Invalid credentials"); otro grant → 400 unsupported_grant_type.
- POST /ymdp_api/api/consent/consent-response: Consent Response API (contrato v2: identifierId, customerId,
  dealerCode, consentDateTime con offset y los tres checks booleanos). Responde con el cuerpo de KIZUNA
  {IdentifierId, Received, Status, Message}. Inválido → 400 Invalid. MOCK_CONSENT_STATUS fuerza la respuesta:
  Accepted (por defecto), Superseded, Mismatch, NotFound o Error.
- POST /kizuna/consent-result: alias de la ruta anterior (mismo contrato v2), para configuraciones locales existentes.

Variables de entorno (se leen en cada petición):
- MOCK_FAIL_TIMES=N: responde 500 (Status Error) a las primeras N peticiones del Consent Response API.
- MOCK_RESPONSE_DELAY_SECONDS=S: espera S segundos antes de responder (simula un timeout).
- MOCK_REQUIRE_AUTH=true: el Consent Response API exige un Bearer vigente emitido por el mock (si no, 401).
- MOCK_TOKEN_EXPIRES_IN: expires_in de los tokens (por defecto 3600).
- MOCK_TOKEN_FAIL_TIMES=N: responde 500 a los primeros N pedidos de token (de los dos endpoints de token).

Modo client_credentials (INTEGRACION_KIZUNA_OAUTH2.spec.md, sección 6; historial): POST /kizuna/oauth/token imita a
Entra ID con MOCK_CLIENT_ID / MOCK_CLIENT_SECRET (por defecto mock-client / mock-secret). Los tokens de los dos
endpoints de token valen para las dos rutas del callback.

Nunca registra en el log la contraseña, el secreto ni los tokens.
"""

import asyncio
import base64
import binascii
import logging
import os
import secrets
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, unquote_plus

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
logger = logging.getLogger("kizuna_mock")

KIZUNA_BASE_PATH = "/ymdp_api"
TOKEN_PATH = f"{KIZUNA_BASE_PATH}/token"
CONSENT_RESPONSE_PATH = f"{KIZUNA_BASE_PATH}/api/consent/consent-response"
LEGACY_CONSENT_PATH = "/kizuna/consent-result"

# Largos máximos de KIZUNA (sección 2.2).
TEXT_FIELDS = {"identifierId": 50, "customerId": 50, "dealerCode": 30}
BOOLEAN_FIELDS = ("personalDataConsent", "marketingConsentYMDP", "marketingConsentDealer")

# Respuestas documentadas por KIZUNA (sección 2.3): HTTP, Status, Received, Message.
CONSENT_RESPONSES: dict[str, tuple[int, str, bool, str]] = {
    "accepted": (200, "Accepted", True, "Consent response applied."),
    "superseded": (
        200,
        "Superseded",
        True,
        "Consent response stored; a newer consent request exists for this unit.",
    ),
    "mismatch": (400, "Mismatch", False, "CustomerId / DealerCode do not match the consent request."),
    "notfound": (404, "NotFound", False, "IdentifierId not found."),
    "error": (500, "Error", False, "Consent response could not be processed."),
}


class MockState:
    def __init__(self) -> None:
        self.total_requests = 0
        self.received: list[dict[str, Any]] = []
        self.token_requests = 0
        # Tokens emitidos y vigentes (DELETE /kizuna/oauth/tokens los invalida).
        self.tokens: set[str] = set()


state = MockState()
app = FastAPI(title="KIZUNA mock", version="0.3.0")


def mask_document(value: str) -> str:
    """Mismo criterio que app/utils/masking.py: solo los últimos 4 caracteres visibles."""
    return "*" * len(value) if len(value) <= 4 else "*" * (len(value) - 4) + value[-4:]


def env_flag(name: str) -> bool:
    return os.getenv(name, "false").strip().lower() == "true"


def bearer_token(request: Request) -> str | None:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def same_secret(given: str | None, wanted: str) -> bool:
    return given is not None and secrets.compare_digest(given.encode("utf-8"), wanted.encode("utf-8"))


# --- Consent Response API ---


def kizuna_response(status_code: int, identifier_id: str | None, status: str, message: str) -> JSONResponse:
    received = status_code < 300
    return JSONResponse(
        {"IdentifierId": identifier_id, "Received": received, "Status": status, "Message": message},
        status_code=status_code,
    )


def is_datetime_with_offset(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def capitalized(field: str) -> str:
    return field[0].upper() + field[1:]


def validation_problem(body: Any) -> str | None:
    """Mensaje de 400 Invalid (como los de KIZUNA), o None si el cuerpo cumple el contrato v2."""
    if not isinstance(body, dict):
        return "Request body is required."
    for field, max_length in TEXT_FIELDS.items():
        value = body.get(field)
        if not isinstance(value, str) or not value.strip():
            return f"{capitalized(field)} is required."
        if len(value) > max_length:
            return f"{capitalized(field)} exceeds the maximum length of {max_length}."
    if "consentDateTime" not in body:
        return "ConsentDateTime is required."
    if not is_datetime_with_offset(body["consentDateTime"]):
        return "ConsentDateTime is not a valid date."
    for field in BOOLEAN_FIELDS:
        if not isinstance(body.get(field), bool):
            return f"{capitalized(field)} is required."
    return None


def forced_response() -> tuple[int, str, bool, str]:
    wanted = os.getenv("MOCK_CONSENT_STATUS", "Accepted").strip()
    response = CONSENT_RESPONSES.get(wanted.lower())
    if response is None:
        logger.warning("MOCK_CONSENT_STATUS desconocido (%s): se responde Accepted", wanted)
        return CONSENT_RESPONSES["accepted"]
    return response


@app.post(CONSENT_RESPONSE_PATH)
@app.post(LEGACY_CONSENT_PATH)
async def consent_response(request: Request) -> JSONResponse:
    state.total_requests += 1
    attempt = state.total_requests
    try:
        body: Any = await request.json()
    except ValueError:
        body = None
    raw_id = body.get("identifierId") if isinstance(body, dict) else None
    identifier_id = raw_id if isinstance(raw_id, str) else None

    authenticated = bearer_token(request) in state.tokens
    if env_flag("MOCK_REQUIRE_AUTH") and not authenticated:
        logger.warning("Consent response sin un Bearer vigente para identifierId=%s", identifier_id)
        return JSONResponse({"error": "invalid_token"}, status_code=401)

    delay = float(os.getenv("MOCK_RESPONSE_DELAY_SECONDS", "0"))
    if delay > 0:
        await asyncio.sleep(delay)

    fail_times = int(os.getenv("MOCK_FAIL_TIMES", "0"))
    if attempt <= fail_times:
        logger.warning("Fallo simulado %s/%s para identifierId=%s", attempt, fail_times, identifier_id)
        _, status, _, message = CONSENT_RESPONSES["error"]
        return kizuna_response(500, identifier_id, status, message)

    problem = validation_problem(body)
    if problem is not None:
        logger.warning("Consent response inválida (Invalid): %s", problem)
        return kizuna_response(400, identifier_id, "Invalid", problem)

    status_code, status, received, message = forced_response()
    if received:
        state.received.append(
            {
                "received_at": datetime.now(UTC).isoformat(),
                "authenticated": authenticated,
                "kizuna_status": status,
                "payload": body,
            }
        )
    logger.info(
        "Consent response identifierId=%s customerId=%s personalDataConsent=%s Status=%s",
        identifier_id,
        mask_document(body["customerId"]),
        body["personalDataConsent"],
        status,
    )
    return kizuna_response(status_code, identifier_id, status, message)


# --- Token API de KIZUNA (password grant) y token al estilo Entra ID (client credentials) ---


def oauth_error(status_code: int, error: str, description: str) -> JSONResponse:
    return JSONResponse({"error": error, "error_description": description}, status_code=status_code)


def token_failure() -> JSONResponse | None:
    """Cuenta el pedido de token y simula MOCK_TOKEN_FAIL_TIMES."""
    state.token_requests += 1
    fail_times = int(os.getenv("MOCK_TOKEN_FAIL_TIMES", "0"))
    if state.token_requests <= fail_times:
        logger.warning("Fallo simulado del token %s/%s", state.token_requests, fail_times)
        return JSONResponse({"error": "temporarily_unavailable"}, status_code=500)
    return None


async def form_body(request: Request) -> dict[str, str] | None:
    """Cuerpo application/x-www-form-urlencoded, o None si llegó con otro Content-Type."""
    if not request.headers.get("Content-Type", "").startswith("application/x-www-form-urlencoded"):
        return None
    parsed = parse_qs((await request.body()).decode("utf-8"), keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items()}


def issue_token() -> tuple[str, int]:
    expires_in = int(os.getenv("MOCK_TOKEN_EXPIRES_IN", "3600"))
    access_token = secrets.token_urlsafe(32)
    state.tokens.add(access_token)
    logger.info("Token emitido (expires_in=%s)", expires_in)
    return access_token, expires_in


@app.post(TOKEN_PATH)
async def password_token(request: Request) -> JSONResponse:
    """Token API de KIZUNA: password grant, con sus respuestas (sección 2.1)."""
    if (failure := token_failure()) is not None:
        return failure
    form = await form_body(request)
    if form is None:
        return oauth_error(
            400, "invalid_request", "The request body must be application/x-www-form-urlencoded."
        )
    if "grant_type" not in form:
        return oauth_error(400, "invalid_request", "grant_type is required.")
    if form["grant_type"] != "password":
        return oauth_error(400, "unsupported_grant_type", "Only the password grant is supported.")
    expected_user = os.getenv("MOCK_USERNAME", "mock-user")
    expected_password = os.getenv("MOCK_PASSWORD", "mock-password")
    # Las dos comparaciones siempre (sin cortocircuito).
    valid_user = same_secret(form.get("username"), expected_user)
    valid_password = same_secret(form.get("password"), expected_password)
    if not (valid_user and valid_password):
        logger.warning("Pedido de token con credenciales inválidas")
        return oauth_error(400, "invalid_grant", "Invalid credentials")

    access_token, expires_in = issue_token()
    return JSONResponse({"access_token": access_token, "token_type": "bearer", "expires_in": expires_in})


def client_credentials(request: Request, form: dict[str, str]) -> tuple[str, str] | None:
    """Credenciales en el cuerpo (client_secret_post) o en Basic (client_secret_basic, RFC 6749 §2.3.1)."""
    scheme, _, encoded = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() == "basic":
        try:
            decoded = base64.b64decode(encoded.strip(), validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            return None
        client_id, separator, secret = decoded.partition(":")
        return (unquote_plus(client_id), unquote_plus(secret)) if separator else None
    if "client_id" in form and "client_secret" in form:
        return form["client_id"], form["client_secret"]
    return None


def valid_client(credentials: tuple[str, str] | None) -> bool:
    if credentials is None:
        return False
    expected = (os.getenv("MOCK_CLIENT_ID", "mock-client"), os.getenv("MOCK_CLIENT_SECRET", "mock-secret"))
    return all(same_secret(given, wanted) for given, wanted in zip(credentials, expected, strict=True))


@app.post("/kizuna/oauth/token")
async def client_credentials_token(request: Request) -> JSONResponse:
    """Client credentials, con las respuestas de Entra ID. El token es opaco para quien lo recibe."""
    if (failure := token_failure()) is not None:
        return failure
    form = await form_body(request)
    if form is None:
        return oauth_error(400, "invalid_request", "El cuerpo debe ser application/x-www-form-urlencoded")

    has_basic = request.headers.get("Authorization", "").lower().startswith("basic ")
    if has_basic and ("client_id" in form or "client_secret" in form):
        return oauth_error(400, "invalid_request", "Use un solo método de autenticación del cliente")
    if "grant_type" not in form:
        return oauth_error(400, "invalid_request", "Falta grant_type")
    if form["grant_type"] != "client_credentials":
        return oauth_error(400, "unsupported_grant_type", "Solo se admite client_credentials")
    if not form.get("scope"):
        return oauth_error(400, "invalid_request", "Falta scope")
    if not valid_client(client_credentials(request, form)):
        logger.warning("Pedido de token con credenciales inválidas")
        return oauth_error(401, "invalid_client", "Credenciales del cliente inválidas")

    access_token, expires_in = issue_token()
    return JSONResponse(
        {
            "token_type": "Bearer",
            "expires_in": expires_in,
            "ext_expires_in": expires_in,
            "access_token": access_token,
        }
    )


@app.delete("/kizuna/oauth/tokens", status_code=204)
async def revoke_tokens() -> Response:
    """Invalida los tokens emitidos (simula una revocación: el siguiente callback con ese token recibe 401)."""
    state.tokens.clear()
    return Response(status_code=204)


@app.get("/kizuna/received")
async def received() -> dict[str, Any]:
    """Payloads aceptados (Received=true: Accepted o Superseded), total de peticiones al Consent Response API
    (incluidas las que fallaron a propósito) y pedidos de token.
    """
    return {
        "total_requests": state.total_requests,
        "token_requests": state.token_requests,
        "received": state.received,
    }


@app.delete("/kizuna/received", status_code=204)
async def reset() -> Response:
    """Reinicia los contadores y la lista (útil entre pruebas). Los tokens emitidos siguen vigentes."""
    state.total_requests = 0
    state.token_requests = 0
    state.received.clear()
    return Response(status_code=204)
