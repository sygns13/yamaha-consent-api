"""Recepción de conformidades desde KIZUNA (M2, sección 2.3): RN-03, RN-04 y RN-05 (spec v1.11).

Cada solicitud sigue el flujo completo (enlace nuevo + WhatsApp), aunque el cliente + Dealer ya tenga otros
registros (decisión del responsable del 29/11/2026: el servicio lo consume KIZUNA y, si reenvía, el cliente debe
volver a recibir el mensaje):

- IdentifierId nuevo → registro nuevo, independiente de los anteriores del mismo cliente + Dealer (201 CREATED). Los
  registros anteriores no se tocan y sus enlaces siguen vigentes.
- Mismo IdentifierId (reenvío, RN-04) → se actualizan los datos del cliente y se envía un WhatsApp con un enlace
  nuevo (200 UPDATED). Los enlaces anteriores de esa transacción siguen vigentes hasta que el cliente responda con
  alguno (M4 invalida los demás). Si el registro estaba respondido conserva su respuesta hasta la nueva; si estaba
  rechazado (NO_ACEPTADO, RN-01) se reactiva como PENDIENTE.

Ya no se crean copias vinculadas (source_transaction_id): la columna queda solo con los datos históricos.

Todo ocurre en una sola transacción, serializada por transaction_id con un advisory lock de PostgreSQL
(pg_advisory_xact_lock): en el caso CREATED todavía no existe la fila que habría que bloquear.
"""

import enum
import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.integrations.whatsapp import WhatsAppSender, WhatsAppSendResult
from app.models import (
    ACTION_CREATED,
    ACTION_UPDATED,
    Consent,
    ConsentLink,
    ConsentRequest,
    ConsentStatus,
    WhatsappMessage,
    WhatsappStatus,
)
from app.schemas.consent import ConsentRequestData
from app.utils.tokens import generate_link_token

logger = logging.getLogger(__name__)


class RegistrationResult(enum.StrEnum):
    CREATED = "CREATED"
    UPDATED = "UPDATED"


@dataclass(frozen=True)
class RegistrationOutcome:
    result: RegistrationResult
    # Registro creado (CREATED) o reenviado (UPDATED): siempre el del IdentifierId recibido.
    consent: Consent
    # El WhatsApp del enlace nuevo: en CREATED y en UPDATED.
    whatsapp: WhatsappMessage


async def register_consent(
    session: AsyncSession,
    request: ConsentRequestData,
    *,
    sender: WhatsAppSender,
    settings: Settings,
) -> RegistrationOutcome:
    """Registra la solicitud de KIZUNA. `request` ya viene normalizado y validado (ConsentRequestData)."""
    if request.requested_at is None:
        # requestDateTime es opcional: sin él vale la hora del sistema al recibir la solicitud.
        request = request.model_copy(update={"requested_at": datetime.now(UTC)})
    async with session.begin():
        await _advisory_lock(session, "transaction", request.transaction_id)

        # Paso 2: reenvío de la misma transacción (RN-04). FOR UPDATE: si en paralelo el cliente está respondiendo
        # (M4), se espera a que termine.
        existing = await session.get(Consent, request.transaction_id, with_for_update=True)
        if existing is not None:
            return await _resend(session, existing, request, sender=sender, settings=settings)

        # Paso 3: IdentifierId nuevo (también RN-03 con otro Dealer y RN-05 tras un rechazo).
        return await _create(session, request, sender=sender, settings=settings)


async def _advisory_lock(session: AsyncSession, namespace: str, *parts: str) -> None:
    # Clave de 64 bits derivada del SHA-256: una colisión solo serializaría de más, nunca permite duplicados.
    digest = hashlib.sha256("\x1f".join((namespace, *parts)).encode("utf-8")).digest()
    key = int.from_bytes(digest[:8], "big", signed=True)
    await session.execute(text("SELECT pg_advisory_xact_lock(CAST(:key AS bigint))"), {"key": key})


async def _resend(
    session: AsyncSession,
    consent: Consent,
    request: ConsentRequestData,
    *,
    sender: WhatsAppSender,
    settings: Settings,
) -> RegistrationOutcome:
    """RN-04: actualiza los datos del cliente y envía un WhatsApp con un enlace nuevo.

    Correo y nombre del Dealer son opcionales: si KIZUNA no los envía (o el correo es inválido) se conserva el valor
    anterior. customerId y dealerCode del registro no cambian.
    """
    if (consent.customer_id, consent.dealer_code) != (request.customer_id, request.dealer_code):
        logger.warning(
            "Reenvío de una transacción con customerId o dealerCode distintos: se conservan los del registro",
            extra={"transaction_id": request.transaction_id},
        )
    consent.full_name = request.full_name
    consent.phone = request.phone
    if request.email is not None:
        consent.email = request.email
    if request.dealer_name is not None:
        consent.dealer_name = request.dealer_name
    # Si KIZUNA no envía additional_info se conserva el valor anterior; si lo envía (incluso null), se reemplaza.
    if "additional_info" in request.model_fields_set:
        consent.additional_info = request.additional_info

    previous_status = consent.status
    if consent.is_deleted == 1:
        # Estaba rechazado (RN-01): se reactiva como PENDIENTE hasta la nueva respuesta. El rechazo anterior queda en
        # la evidencia y en su notificación a KIZUNA.
        consent.status = ConsentStatus.PENDIENTE
        consent.is_deleted = 0
        consent.deleted_at = None
        consent.consent_personal_data = None
        consent.consent_marketing_yamaha = None
        consent.consent_marketing_dealer = None
        consent.responded_at = None
    # Un registro ACEPTADO conserva su respuesta hasta que el cliente vuelva a responder.

    session.add(
        ConsentRequest(
            transaction_id=request.transaction_id,
            consent_transaction_id=consent.transaction_id,
            action=ACTION_UPDATED,
        )
    )
    message = await _issue_link_and_send(session, consent, sender=sender, settings=settings)
    logger.info(
        "Solicitud de KIZUNA: reenvío de la transacción (RN-04), enlace y WhatsApp nuevos",
        extra={
            "transaction_id": consent.transaction_id,
            "result": RegistrationResult.UPDATED.value,
            "previous_status": previous_status.value,
            "status": consent.status.value,
            "whatsapp_status": message.status.value,
            "whatsapp_error_code": message.error_code,
        },
    )
    return RegistrationOutcome(result=RegistrationResult.UPDATED, consent=consent, whatsapp=message)


async def _create(
    session: AsyncSession,
    request: ConsentRequestData,
    *,
    sender: WhatsAppSender,
    settings: Settings,
) -> RegistrationOutcome:
    consent = Consent(
        transaction_id=request.transaction_id,
        customer_id=request.customer_id,
        dealer_code=request.dealer_code,
        dealer_name=request.dealer_name,
        full_name=request.full_name,
        phone=request.phone,
        email=request.email,
        requested_at=request.requested_at,
        additional_info=request.additional_info,
        status=ConsentStatus.PENDIENTE,
        is_deleted=0,
    )
    session.add(consent)
    await session.flush()

    session.add(
        ConsentRequest(
            transaction_id=request.transaction_id,
            consent_transaction_id=consent.transaction_id,
            action=ACTION_CREATED,
        )
    )
    message = await _issue_link_and_send(session, consent, sender=sender, settings=settings)
    logger.info(
        "Solicitud de KIZUNA: registro creado",
        extra={
            "transaction_id": consent.transaction_id,
            "result": RegistrationResult.CREATED.value,
            "whatsapp_status": message.status.value,
            "whatsapp_error_code": message.error_code,
        },
    )
    return RegistrationOutcome(result=RegistrationResult.CREATED, consent=consent, whatsapp=message)


async def _issue_link_and_send(
    session: AsyncSession, consent: Consent, *, sender: WhatsAppSender, settings: Settings
) -> WhatsappMessage:
    """Crea un enlace nuevo (token nuevo, solo se guarda su hash) y envía el WhatsApp al teléfono del registro."""
    token, token_hash = generate_link_token()
    now = datetime.now(UTC)
    link = ConsentLink(
        transaction_id=consent.transaction_id,
        token_hash=token_hash,
        created_at=now,
        updated_at=now,
        expires_at=now + timedelta(hours=settings.link_ttl_hours),
    )
    session.add(link)
    await session.flush()

    to_phone = f"whatsapp:+{settings.phone_country_prefix}{consent.phone}"
    result = await _send_whatsapp(sender, to=to_phone, token=token, transaction_id=consent.transaction_id)
    message = WhatsappMessage(
        transaction_id=consent.transaction_id,
        link_id=link.id,
        twilio_message_sid=result.message_sid,
        to_phone=to_phone,
        content_sid=settings.twilio_content_sid,
        status=result.status,
        error_code=result.error_code,
        error_message=result.error_message,
    )
    session.add(message)
    await session.flush()
    return message


async def _send_whatsapp(
    sender: WhatsAppSender, *, to: str, token: str, transaction_id: str
) -> WhatsAppSendResult:
    """Un fallo del envío nunca anula el registro (paso 4): queda como `failed` en whatsapp_messages."""
    try:
        return await sender.send_consent_link(to=to, token=token, transaction_id=transaction_id)
    except Exception as exc:  # noqa: BLE001 — paso 4: ningún error del envío puede anular el registro
        # Solo el tipo de error en el log: el mensaje podría incluir el teléfono.
        logger.error(
            "Error inesperado al enviar el WhatsApp",
            extra={"transaction_id": transaction_id, "error_type": type(exc).__name__},
        )
        return WhatsAppSendResult(
            status=WhatsappStatus.FAILED, error_message=f"{type(exc).__name__}: {exc}"[:1000]
        )
