"""API pública para la landing (M4): validación del enlace y registro de las respuestas del cliente (RN-01).

El enlace se busca por sha256(token): el token en claro nunca se guarda ni se loguea. El envío ocurre en una sola
transacción con la fila del enlace bloqueada (SELECT ... FOR UPDATE), así que de dos envíos simultáneos solo uno se
registra: el segundo espera, ve used_at y recibe 410 USED.

Desde la spec v1.11 una transacción puede tener varios enlaces (cada reenvío de KIZUNA, RN-04, envía uno nuevo). Una
respuesta por transacción y envío (decisión del responsable del 29/11/2026): al responder con un enlace, los demás
enlaces sin usar de esa transacción quedan usados (la landing muestra "Ya registraste tus respuestas"). La última
respuesta reemplaza a la anterior.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import Consent, ConsentEvidence, ConsentLink, ConsentStatus
from app.schemas.public import ConsentSubmitRequest, LinkStatus
from app.services.kizuna_notifications import enqueue_notifications
from app.utils.tokens import hash_token

logger = logging.getLogger(__name__)


class LinkNotFoundError(Exception):
    """No existe un enlace con ese token: 404."""


class LinkUnavailableError(Exception):
    """El enlace venció o ya fue usado: 410 con su link_status."""

    def __init__(self, link_status: LinkStatus) -> None:
        super().__init__(link_status.value)
        self.link_status = link_status


@dataclass(frozen=True)
class SubmissionEvidence:
    """Datos de la petición que se guardan como evidencia. Son datos personales: no se loguean."""

    ip_address: str | None
    user_agent: str | None


@dataclass(frozen=True)
class SubmissionOutcome:
    status: ConsentStatus
    transaction_id: str
    # La notificación a KIZUNA de esta respuesta; se dispara después del commit.
    notification_ids: list[uuid.UUID]


def link_status(link: ConsentLink, now: datetime) -> LinkStatus:
    # Un enlace usado es USED aunque además haya vencido: el cliente ya respondió.
    if link.used_at is not None:
        return LinkStatus.USED
    if now > link.expires_at:
        return LinkStatus.EXPIRED
    return LinkStatus.VALID


@dataclass(frozen=True)
class LinkInfo:
    status: LinkStatus
    # dealerName que envió KIZUNA (se muestra en la landing); None si no lo envió.
    dealer_name: str | None


async def get_link_info(session: AsyncSession, token: str) -> LinkInfo | None:
    """Estado del enlace y nombre del Dealer de su registro, o None si el token no existe."""
    row = (
        await session.execute(
            select(ConsentLink, Consent.dealer_name)
            .join(Consent, Consent.transaction_id == ConsentLink.transaction_id)
            .where(ConsentLink.token_hash == hash_token(token))
        )
    ).first()
    if row is None:
        return None
    link, dealer_name = row
    return LinkInfo(status=link_status(link, datetime.now(UTC)), dealer_name=dealer_name)


async def submit_consent(
    session: AsyncSession,
    token: str,
    answers: ConsentSubmitRequest,
    *,
    evidence: SubmissionEvidence,
    settings: Settings,
) -> SubmissionOutcome:
    """Registra la respuesta del cliente en el registro del enlace e invalida los demás enlaces sin usar."""
    async with session.begin():
        # Paso 2: el bloqueo va antes de validar; si no, dos envíos simultáneos verían el enlace sin usar.
        link = await session.scalar(
            select(ConsentLink).where(ConsentLink.token_hash == hash_token(token)).with_for_update()
        )
        if link is None:
            raise LinkNotFoundError

        # Paso 1.
        now = datetime.now(UTC)
        status = link_status(link, now)
        if status is not LinkStatus.VALID:
            logger.info(
                "Envío rechazado: el enlace no está vigente",
                extra={"transaction_id": link.transaction_id, "link_status": status.value},
            )
            raise LinkUnavailableError(status)

        # Fila del registro bloqueada: un reenvío de KIZUNA en paralelo (RN-04) espera a que termine esta respuesta.
        consent = await session.get(Consent, link.transaction_id, with_for_update=True)

        # Paso 3: la evidencia guarda lo que el cliente envió, tal cual (incluidos los null).
        session.add(
            ConsentEvidence(
                transaction_id=consent.transaction_id,
                link_id=link.id,
                ip_address=evidence.ip_address,
                user_agent=evidence.user_agent,
                policy_version=settings.privacy_policy_version,
                # TODO(PENDIENTE-14): URL y versión vigentes de la política de privacidad.
                policy_url=settings.privacy_policy_url,
                answers=answers.model_dump(),
                submitted_at=now,
            )
        )

        # Pasos 4 a 6. Una respuesta anterior (de otro envío) queda reemplazada.
        previous_status = consent.status
        _apply_answers(consent, answers, now)
        link.used_at = now

        # Paso 7: una respuesta por transacción y envío. Los demás enlaces sin usar quedan usados.
        other_links = await session.execute(
            update(ConsentLink)
            .where(
                ConsentLink.transaction_id == consent.transaction_id,
                ConsentLink.id != link.id,
                ConsentLink.used_at.is_(None),
            )
            .values(used_at=now, updated_at=now)
        )

        # Paso 8: la notificación a KIZUNA (reemplaza a las anteriores de esta transacción aún sin enviar).
        notification_ids = await enqueue_notifications(session, [consent], settings=settings)

        logger.info(
            "Respuesta del cliente registrada",
            extra={
                "transaction_id": consent.transaction_id,
                "status": consent.status.value,
                "previous_status": previous_status.value,
                "other_links_closed": other_links.rowcount,
            },
        )
        return SubmissionOutcome(
            status=consent.status,
            transaction_id=consent.transaction_id,
            notification_ids=notification_ids,
        )


def _apply_answers(consent: Consent, answers: ConsentSubmitRequest, now: datetime) -> None:
    # Un check que llega null se registra como false (decisión del dueño): con respuesta nunca quedan nulos.
    consent.consent_personal_data = bool(answers.personal_data)
    consent.responded_at = now
    if answers.personal_data:
        # Paso 4. Un registro respondido antes (otro envío, RN-04) toma esta respuesta. Un rechazo nunca llega aquí con
        # is_deleted = 1: el reenvío lo reactiva y responder cierra los demás enlaces.
        consent.status = ConsentStatus.ACEPTADO
        consent.is_deleted = 0
        consent.deleted_at = None
        consent.consent_marketing_yamaha = bool(answers.marketing_yamaha)
        consent.consent_marketing_dealer = bool(answers.marketing_dealer)
        return

    # Paso 5, RN-01: borrado lógico. Solo se anula el nombre; el marketing no se conserva (queda en false). Se
    # mantienen customerId, dealerCode, teléfono (trazabilidad), transacción, additional_info, evidencia y WhatsApp.
    consent.status = ConsentStatus.NO_ACEPTADO
    consent.is_deleted = 1
    consent.deleted_at = now
    consent.full_name = None
    consent.consent_marketing_yamaha = False
    consent.consent_marketing_dealer = False
