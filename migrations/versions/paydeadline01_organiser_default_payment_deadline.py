"""Veranstalter-Default für Zahlungsfrist + Event.payment_deadline_days vererbbar

Organiser.default_payment_deadline_days (neu, default 7). Event.payment_deadline_days
wird nullable (NULL = Veranstalter-Default erben, analog confirmation_policy).
Bestehende Events standen alle auf dem blossen Default 7 (Feld war nie im UI
einstellbar) → auf NULL setzen, damit sie den Veranstalter-Default erben.

Revision ID: paydeadline01
Revises: waitlist02
Create Date: 2026-12-31 12:30:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = 'paydeadline01'
down_revision = 'waitlist02'
branch_labels = None
depends_on = None


def upgrade():
    # Veranstalter-Default
    op.add_column('organisers', sa.Column(
        'default_payment_deadline_days', sa.Integer(),
        nullable=False, server_default='7'))

    # Event-Frist wird Override (NULL = erben); server_default entfernen
    op.alter_column(
        'events', 'payment_deadline_days',
        existing_type=sa.Integer(),
        nullable=True,
        existing_nullable=False,
        server_default=None,
        existing_server_default=sa.text("'7'"),
    )
    # Bestehende Events: nur die unangetasteten Default-7 auf NULL (erben),
    # ein evtl. je gesetzter abweichender Wert bleibt als Override erhalten.
    op.execute("UPDATE events SET payment_deadline_days = NULL "
               "WHERE payment_deadline_days = 7")


def downgrade():
    op.execute("UPDATE events SET payment_deadline_days = 7 "
               "WHERE payment_deadline_days IS NULL")
    op.alter_column(
        'events', 'payment_deadline_days',
        existing_type=sa.Integer(),
        nullable=False,
        existing_nullable=True,
        server_default='7',
    )
    op.drop_column('organisers', 'default_payment_deadline_days')
