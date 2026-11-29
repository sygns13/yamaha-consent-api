"""independent transactions

Spec v1.11 (RN-04, decisión del responsable del 29/11/2026): cada IdentifierId nuevo es un registro independiente con
su enlace y su WhatsApp, aunque el cliente + Dealer ya tenga otros registros activos. Se quita el índice único parcial
`uq_consents_active_customer_dealer` (como máximo un registro principal activo por cliente + Dealer).

No se tocan datos: las copias vinculadas que ya existen (`source_transaction_id`) quedan como están (históricas).

Downgrade: vuelve a crear el índice. Falla si ya hay más de un registro activo (sin `source_transaction_id`) para un
mismo cliente + Dealer: hay que resolverlos antes.

Revision ID: c3d8e1f0a9b2
Revises: b5a099c1a2b8
Create Date: 2026-11-29 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c3d8e1f0a9b2'
down_revision: Union[str, Sequence[str], None] = 'b5a099c1a2b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UNIQUE_ACTIVE = 'uq_consents_active_customer_dealer'
UNIQUE_COLUMNS = ['customer_id', 'dealer_code']
UNIQUE_WHERE = 'is_deleted = 0 AND source_transaction_id IS NULL'


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_index(UNIQUE_ACTIVE, table_name='consents', postgresql_where=sa.text(UNIQUE_WHERE))


def downgrade() -> None:
    """Downgrade schema."""
    op.create_index(UNIQUE_ACTIVE, 'consents', UNIQUE_COLUMNS, unique=True, postgresql_where=sa.text(UNIQUE_WHERE))
