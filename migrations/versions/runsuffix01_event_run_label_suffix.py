"""EventRun.label_suffix — freier Zusatztext für Open-/Spiel-Läufe (z.B. "Best of Day")

Revision ID: runsuffix01
Revises: qrpay01
Create Date: 2026-12-29
"""
from alembic import op
import sqlalchemy as sa


revision = 'runsuffix01'
down_revision = 'qrpay01'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('event_runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('label_suffix', sa.String(length=80), nullable=True))


def downgrade():
    with op.batch_alter_table('event_runs', schema=None) as batch_op:
        batch_op.drop_column('label_suffix')
