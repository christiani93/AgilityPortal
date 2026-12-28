"""organiser bank fields for swiss-qr + merge heads clubmismatch01/reg_confirm_01

Revision ID: qrpay01
Revises: clubmismatch01, reg_confirm_01
Create Date: 2026-12-28 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'qrpay01'
down_revision = ('clubmismatch01', 'reg_confirm_01')
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('organisers', sa.Column('payment_iban', sa.String(length=34), nullable=True))
    op.add_column('organisers', sa.Column('payment_creditor_name', sa.String(length=70), nullable=True))
    op.add_column('organisers', sa.Column('payment_creditor_address', sa.String(length=70), nullable=True))
    op.add_column('organisers', sa.Column('payment_creditor_postal_code', sa.String(length=16), nullable=True))
    op.add_column('organisers', sa.Column('payment_creditor_city', sa.String(length=35), nullable=True))
    op.add_column('organisers', sa.Column('payment_creditor_country', sa.String(length=2), nullable=True))


def downgrade():
    op.drop_column('organisers', 'payment_creditor_country')
    op.drop_column('organisers', 'payment_creditor_city')
    op.drop_column('organisers', 'payment_creditor_postal_code')
    op.drop_column('organisers', 'payment_creditor_address')
    op.drop_column('organisers', 'payment_creditor_name')
    op.drop_column('organisers', 'payment_iban')
