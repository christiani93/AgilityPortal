"""waitlist part 2: Event.payment_deadline_days + capacity_warning_sent_at

Revision ID: waitlist02
Revises: waitlist01
Create Date: 2026-12-30 09:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = 'waitlist02'
down_revision = 'waitlist01'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('events', sa.Column(
        'payment_deadline_days', sa.Integer(), nullable=False, server_default='7'))
    op.add_column('events', sa.Column(
        'capacity_warning_sent_at', sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column('events', 'capacity_warning_sent_at')
    op.drop_column('events', 'payment_deadline_days')
