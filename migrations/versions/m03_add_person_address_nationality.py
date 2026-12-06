"""Add address + nationality fields to people table (SW-Guide M-03).

- street / postal_code / city : Postadresse der Person (für die Tierschutz-
  Teilnehmerliste M-10). Alle nullable → kein Backfill, blockiert bestehende
  Profile nicht.
- nationality : IOC-Ländercode (3-stellig, siehe app/ioc_codes.py), nullable.

Der Mikrochip bleibt bewusst nullable (Pflicht wird auf Formular-Ebene bei
Neuanlage/Bearbeitung erzwungen, nicht als DB-NOT-NULL → kein Backfill der
Bestandshunde mit NULL-Chip nötig).

Handvergebene Revision-ID (shared MySQL / Alembic-Kollision), analog
bccs/fmbb/skbs/wko.

Revision ID: m03001
Revises: wko001
Create Date: 2026-12-06 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'm03001'
down_revision = 'wko001'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('people', sa.Column('street', sa.String(length=160), nullable=True))
    op.add_column('people', sa.Column('postal_code', sa.String(length=20), nullable=True))
    op.add_column('people', sa.Column('city', sa.String(length=120), nullable=True))
    op.add_column('people', sa.Column('nationality', sa.String(length=3), nullable=True))


def downgrade():
    op.drop_column('people', 'nationality')
    op.drop_column('people', 'city')
    op.drop_column('people', 'postal_code')
    op.drop_column('people', 'street')
