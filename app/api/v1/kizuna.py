"""Endpoints para KIZUNA (M2). Todos requieren autenticación: API Key, o el ID token de Google en el servicio
privado de Cloud Run (INTEGRACION_KIZUNA_CLOUD_RUN_IAM.spec.md)."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.security import KizunaAuthDep
from app.db.session import get_session
from app.integrations.whatsapp import WhatsAppSender, get_whatsapp_sender
from app.schemas import (
    ConsentCreateRequest,
    ConsentCreateResponse,
    ConsentDetail,
    ConsentListQuery,
    WhatsAppSendStatus,
)
from app.services.consent_queries import get_consent, list_consents
from app.services.consents import RegistrationResult, register_consent

router = APIRouter(prefix="/api/v1", tags=["kizuna"], dependencies=[KizunaAuthDep])

SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
SenderDep = Annotated[WhatsAppSender, Depends(get_whatsapp_sender)]

NOT_FOUND_DETAIL = "No existe un registro con ese IdentifierId"


class NotFoundResponse(BaseModel):
    detail: str


@router.post(
    "/consents",
    response_model=ConsentCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Registrar o actualizar un cliente desde KIZUNA",
    responses={
        status.HTTP_200_OK: {
            "model": ConsentCreateResponse,
            "description": (
                "UPDATED (RN-04): reenvío de un IdentifierId que ya existe; se actualizan los datos del cliente y se "
                "envía un WhatsApp con un enlace nuevo"
            ),
        },
        status.HTTP_201_CREATED: {
            "description": "CREATED: IdentifierId nuevo; registro, enlace y WhatsApp nuevos"
        },
    },
)
async def create_consent(
    body: ConsentCreateRequest,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    sender: SenderDep,
) -> ConsentCreateResponse:
    outcome = await register_consent(session, body.request, sender=sender, settings=settings)
    if outcome.result is RegistrationResult.UPDATED:
        response.status_code = status.HTTP_200_OK
    return ConsentCreateResponse(
        transaction_id=body.request.transaction_id,
        result=outcome.result.value,
        affected_transaction_id=outcome.consent.transaction_id,
        status=outcome.consent.status,
        whatsapp=WhatsAppSendStatus(status=outcome.whatsapp.status, error_code=outcome.whatsapp.error_code),
    )


@router.get(
    "/consents/{IdentifierId}",
    response_model=ConsentDetail,
    summary="Consultar un registro por IdentifierId",
    responses={
        status.HTTP_404_NOT_FOUND: {"model": NotFoundResponse, "description": "No existe el registro"}
    },
)
async def read_consent(
    transaction_id: Annotated[str, Path(alias="IdentifierId")], session: SessionDep
) -> ConsentDetail:
    """Incluye los registros borrados lógicamente (y las copias vinculadas anteriores a la spec v1.11). No devuelve
    nombre, teléfono ni correo."""
    consent = await get_consent(session, transaction_id)
    if consent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND_DETAIL)
    return ConsentDetail.from_consent(consent)


@router.get(
    "/consents",
    response_model=list[ConsentDetail],
    summary="Listar los registros de un cliente",
)
async def search_consents(
    query: Annotated[ConsentListQuery, Query()], session: SessionDep
) -> list[ConsentDetail]:
    """Registros del customerId (y del dealerCode, opcional), del más reciente al más antiguo.

    Incluye los borrados lógicamente. Sin resultados → 200 con lista vacía. El customerId se normaliza igual que al
    registrarlo (p. ej. "7629-9887" encuentra "76299887").
    """
    return [ConsentDetail.from_consent(consent) for consent in await list_consents(session, query)]
