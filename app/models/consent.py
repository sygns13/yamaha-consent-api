from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
)
from sqlalchemy.dialects.postgresql import CHAR, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import ConsentStatus, consent_status_enum
from app.models.mixins import TimestampMixin


class Consent(TimestampMixin, Base):
    """Registro central, uno por transacción de KIZUNA (IdentifierId), con sus enlaces y WhatsApp.

    Cliente (customer_id) + Dealer (dealer_code) NO es único: desde la spec v1.11 cada IdentifierId nuevo es un
    registro independiente, aunque el cliente + Dealer tenga otros activos (se quitó el índice único parcial
    uq_consents_active_customer_dealer, migración c3d8e1f0a9b2).

    Hasta la spec v1.10 un IdentifierId nuevo con un registro activo se guardaba como **copia vinculada**
    (source_transaction_id), sin enlace ni WhatsApp. Ya no se crean: la columna queda solo con esos datos históricos.
    """

    __tablename__ = "consents"
    __table_args__ = (
        CheckConstraint("is_deleted IN (0, 1)", name="is_deleted_bool"),
        CheckConstraint("source_transaction_id <> transaction_id", name="source_not_self"),
        Index(None, "customer_id", "dealer_code", "is_deleted"),
        Index(None, "created_at"),
    )

    # IdentifierId de KIZUNA.
    transaction_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    # customerId de KIZUNA: identificador del cliente (alfanumérico, sin tipo de documento).
    customer_id: Mapped[str] = mapped_column(String(20), nullable=False)
    # dealerCode de KIZUNA: junto con customer_id identifica al cliente (RN-03, RN-04, RN-05).
    dealer_code: Mapped[str] = mapped_column(String(100), nullable=False)
    # dealerName de KIZUNA (opcional). Se actualiza en un reenvío (RN-04) si llega.
    dealer_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    # Se anula en el borrado lógico (RN-01).
    full_name: Mapped[str | None] = mapped_column(String(250), nullable=True)
    # 9 dígitos sin prefijo de país. Se conserva siempre, también tras el rechazo.
    phone: Mapped[str] = mapped_column(CHAR(9), nullable=False)
    # customerEmail de KIZUNA (opcional). Un valor inválido se guarda como null: nunca rechaza la solicitud.
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    # requestDateTime de KIZUNA; si no lo envía, la hora del sistema al recibir la solicitud.
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    additional_info: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[ConsentStatus] = mapped_column(
        consent_status_enum,
        nullable=False,
        index=True,
        default=ConsentStatus.PENDIENTE,
        server_default=ConsentStatus.PENDIENTE.value,
    )
    # Nulos solo mientras el registro está PENDIENTE. Con respuesta nunca quedan nulos: lo que no se marcó (o llegó
    # nulo) y el marketing de un rechazo (RN-01) se guardan como false.
    consent_personal_data: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    consent_marketing_yamaha: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    consent_marketing_dealer: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 0 = vigente, 1 = borrado lógico (equivalente a TINYINT).
    is_deleted: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0, server_default="0")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Histórico (hasta la spec v1.10): en las copias vinculadas, el registro principal del que copiaban las respuestas.
    # Desde la v1.11 no se escribe.
    source_transaction_id: Mapped[str | None] = mapped_column(
        String(100), ForeignKey("consents.transaction_id"), nullable=True, index=True
    )
