"""deploy/cloudrun.env.yaml debe declarar todas las variables del backend salvo los secretos (M7)."""

import re
from pathlib import Path

from app.core.config import Settings

PROJECT_ROOT = Path(__file__).resolve().parents[1]
# Se montan desde Secret Manager con --set-secrets (sección M7 de la spec y sección 9.1 del spec del BackOffice).
SECRETS = {
    "DATABASE_URL",
    "API_KEY",
    "TWILIO_AUTH_TOKEN",
    "KIZUNA_CALLBACK_AUTH_VALUE",
    "KIZUNA_OAUTH_CLIENT_SECRET",
    # Contraseña del Token API de KIZUNA (INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md, sección 4).
    "KIZUNA_OAUTH_PASSWORD",
    "SMTP_PASSWORD",
}


def cloudrun_env() -> dict[str, str]:
    text = (PROJECT_ROOT / "deploy" / "cloudrun.env.yaml").read_text(encoding="utf-8")
    return dict(re.findall(r'^([A-Z][A-Z0-9_]*):\s*"(.*?)"', text, re.MULTILINE))


def test_template_declares_every_non_secret_setting() -> None:
    settings = {name.upper() for name in Settings.model_fields}
    assert sorted(settings - SECRETS - cloudrun_env().keys()) == []
    assert sorted(cloudrun_env().keys() - settings) == []


def test_template_has_no_secrets() -> None:
    assert not SECRETS & cloudrun_env().keys()


def test_template_production_defaults() -> None:
    env = cloudrun_env()
    assert env["APP_ENV"] == "production"
    # INTEGRACION_KIZUNA_CLOUD_RUN_IAM.spec.md: este archivo es el del servicio público (sin endpoints de KIZUNA). El
    # del servicio privado se genera con scripts/kizuna_env.py. API_KEY_ENABLED=true queda como protección (C8).
    assert env["API_SURFACE"] == "public"
    assert env["KIZUNA_INBOUND_AUTH"] == "api_key"
    assert env["API_KEY_ENABLED"] == "true"
    assert env["TWILIO_SIGNATURE_VALIDATION_ENABLED"] == "true"
    # M7, paso 5: apagado hasta tener el endpoint real de KIZUNA.
    assert env["KIZUNA_CALLBACK_ENABLED"] == "false"
    # INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md, sección 4: Token API de KIZUNA (password grant), sin client_id ni
    # scope, y el Consent Response API. El repo lleva marcadores (<KIZUNA_BASE_URL>, <usuario>); la copia local de
    # Cloud Shell, los valores reales: estas comprobaciones valen para las dos (guía de Producción, 7.1).
    assert env["KIZUNA_CALLBACK_AUTH_MODE"] == "oauth2"
    assert env["KIZUNA_CALLBACK_AUTH_HEADER"] == ""
    assert env["KIZUNA_OAUTH_GRANT_TYPE"] == "password"
    assert env["KIZUNA_OAUTH_TOKEN_URL"].endswith("/token")
    assert env["KIZUNA_CALLBACK_URL"].endswith("/api/consent/consent-response")
    base = env["KIZUNA_OAUTH_TOKEN_URL"].removesuffix("/token")
    assert env["KIZUNA_CALLBACK_URL"] == f"{base}/api/consent/consent-response"
    assert (env["KIZUNA_OAUTH_CLIENT_ID"], env["KIZUNA_OAUTH_SCOPE"]) == ("", "")
    # Lectura acordada con KIZUNA (3.5, propuesta).
    assert env["KIZUNA_CALLBACK_TIMEOUT_SECONDS"] == "60"
    # BackOffice: con APP_ENV=production la cookie de sesión debe ser Secure (si no, la app no arranca).
    assert env["BACKOFFICE_SESSION_COOKIE_SECURE"] == "true"
    # Apagado hasta que exista el secreto SMTP_PASSWORD (sección 10.3, paso 5).
    assert env["EMAIL_SEND_ENABLED"] == "false"


def test_every_setting_is_in_env_example() -> None:
    text = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    declared = set(re.findall(r"^([A-Z][A-Z0-9_]*)=", text, re.MULTILINE))
    assert sorted({name.upper() for name in Settings.model_fields} - declared) == []
