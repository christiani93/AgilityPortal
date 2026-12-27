"""Confirmation-Policy (Veranstalter-Default + Event-Override) + Registration Zahlungs-/Bestätigungs-Audit

Revision ID: reg_confirm_01
Revises: sao_01
Create Date: 2026-12-27

Teilnehmer-Anmeldung V1:
- organisers.default_confirmation_policy  (AUTO | ON_PAYMENT, Default AUTO) — massgeblich
- events.confirmation_policy              (AUTO | ON_PAYMENT, NULL = Veranstalter erben)
- registrations.confirmed_at / paid_at    (Audit: wann bestätigt / Zahlungseingang erfasst)

ENUMs inline via sa.Enum() — MariaDB/MySQL-kompatibel, KEIN 'CREATE TYPE'. Idempotent
(add_column nur falls Spalte fehlt), damit No-op bei erneutem Lauf.
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'reg_confirm_01'
down_revision = 'sao_01'
branch_labels = None
depends_on = None


def _has_column(bind, table, column):
    return column in [c['name'] for c in sa.inspect(bind).get_columns(table)]


def upgrade():
    bind = op.get_bind()
    policy_enum = sa.Enum('AUTO', 'ON_PAYMENT', name='confirmation_policy')

    if not _has_column(bind, 'organisers', 'default_confirmation_policy'):
        op.add_column('organisers', sa.Column(
            'default_confirmation_policy', policy_enum,
            nullable=False, server_default='AUTO'))

    if not _has_column(bind, 'events', 'confirmation_policy'):
        op.add_column('events', sa.Column(
            'confirmation_policy', policy_enum, nullable=True))

    if not _has_column(bind, 'registrations', 'confirmed_at'):
        op.add_column('registrations', sa.Column('confirmed_at', sa.DateTime(), nullable=True))
    if not _has_column(bind, 'registrations', 'paid_at'):
        op.add_column('registrations', sa.Column('paid_at', sa.DateTime(), nullable=True))


def downgrade():
    bind = op.get_bind()
    if _has_column(bind, 'registrations', 'paid_at'):
        op.drop_column('registrations', 'paid_at')
    if _has_column(bind, 'registrations', 'confirmed_at'):
        op.drop_column('registrations', 'confirmed_at')
    if _has_column(bind, 'events', 'confirmation_policy'):
        op.drop_column('events', 'confirmation_policy')
    if _has_column(bind, 'organisers', 'default_confirmation_policy'):
        op.drop_column('organisers', 'default_confirmation_policy')
