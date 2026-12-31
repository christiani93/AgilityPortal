"""Sonderwertungs-Zuschläge pro Event (SKBS-SM / FMBB / BCCS-SM), additiv

Drei nullable Numeric-Spalten an events. NULL/0 = kein Zuschlag. Preis einer
Anmeldung = entry_fee + Summe der Zuschläge ihrer aktiven Wertungs-Flags
(Registration.total_fee).

Revision ID: surcharge01
Revises: paydeadline01
Create Date: 2026-12-31 13:30:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = 'surcharge01'
down_revision = 'paydeadline01'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('events', sa.Column('surcharge_skbs_sm', sa.Numeric(10, 2), nullable=True))
    op.add_column('events', sa.Column('surcharge_fmbb', sa.Numeric(10, 2), nullable=True))
    op.add_column('events', sa.Column('surcharge_bccs_sm', sa.Numeric(10, 2), nullable=True))


def downgrade():
    op.drop_column('events', 'surcharge_bccs_sm')
    op.drop_column('events', 'surcharge_fmbb')
    op.drop_column('events', 'surcharge_skbs_sm')
