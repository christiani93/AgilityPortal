"""Add WKO-Bestätigung fields to registrations table.

SW-Guide M-01: Teilnehmer bestätigt beim Online-Anmelden die Wettkampfordnung (WKO).
- wko_accepted     : Boolean, ob die WKO bestätigt wurde (Pflicht-Checkbox im Self-Service).
- wko_accepted_at  : Zeitstempel der Bestätigung (nullable).
- wko_by_organizer : Boolean, True wenn die Anmeldung manuell durch den Veranstalter
                     angelegt wurde (stellvertretend bestätigt), statt Self-Service.

Handvergebene kurze Revision-ID (statt Autogen-Hash) wegen geteilter MySQL /
Alembic-Kollisionsrisiko – analog bccs/fmbb/skbs. server_default='0' nötig, weil
die Spalte NOT NULL ist und Bestandszeilen einen Wert brauchen.

Revision ID: wko001
Revises: skbs001
Create Date: 2026-12-06 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'wko001'
down_revision = 'skbs001'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('registrations', sa.Column('wko_accepted', sa.Boolean(), nullable=False, server_default='0'))
    op.add_column('registrations', sa.Column('wko_accepted_at', sa.DateTime(), nullable=True))
    op.add_column('registrations', sa.Column('wko_by_organizer', sa.Boolean(), nullable=False, server_default='0'))


def downgrade():
    op.drop_column('registrations', 'wko_by_organizer')
    op.drop_column('registrations', 'wko_accepted_at')
    op.drop_column('registrations', 'wko_accepted')
