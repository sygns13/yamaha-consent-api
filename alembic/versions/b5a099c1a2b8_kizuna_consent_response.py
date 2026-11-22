"""kizuna consent response

Salida hacia el Consent Response API de KIZUNA (INTEGRACION_KIZUNA_CONSENT_RESPONSE.spec.md, sección 3.4):

1. Columna `kizuna_notifications.kizuna_status`: el `Status` de la última respuesta de KIZUNA que lo trajo.
2. Las notificaciones **no enviadas** (`PENDIENTE` y `FALLIDO`, que pueden reenviarse a mano) guardan el payload v1
   (se fija al crearlas): se renombran sus claves al contrato v2 (`IdentifierId` → `identifierId`,
   `marketingConsentDEALER` → `marketingConsentDealer`). Las `ENVIADO` quedan como registro de lo que se envió
   (propuesta).

Downgrade: la operación inversa sobre las no enviadas y `DROP COLUMN kizuna_status`.

Revision ID: b5a099c1a2b8
Revises: b6b72cd353a6
Create Date: 2026-11-21 20:15:04.761375

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b5a099c1a2b8'
down_revision: Union[str, Sequence[str], None] = 'b6b72cd353a6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _rename_payload_keys(old_id: str, old_dealer: str, new_id: str, new_dealer: str) -> None:
    """Renombra las dos claves del payload en las notificaciones que aún no se enviaron.

    Los nombres son constantes de esta migración (no hay datos externos en el SQL).
    """
    op.execute(
        f"UPDATE kizuna_notifications "
        f"SET payload = (payload - '{old_id}' - '{old_dealer}') "
        f"|| jsonb_build_object('{new_id}', payload->'{old_id}', '{new_dealer}', payload->'{old_dealer}') "
        f"WHERE status <> 'ENVIADO' AND payload ? '{old_id}'"
    )


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('kizuna_notifications', sa.Column('kizuna_status', sa.String(length=30), nullable=True))
    _rename_payload_keys('IdentifierId', 'marketingConsentDEALER', 'identifierId', 'marketingConsentDealer')


def downgrade() -> None:
    """Downgrade schema."""
    _rename_payload_keys('identifierId', 'marketingConsentDealer', 'IdentifierId', 'marketingConsentDEALER')
    op.drop_column('kizuna_notifications', 'kizuna_status')
