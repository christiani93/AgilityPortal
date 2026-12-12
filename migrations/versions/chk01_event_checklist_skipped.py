"""events: checklist_skipped (Turnier-vorbereiten-Checkliste, übersprungene optionale Schritte)

Revision ID: chk01
Revises: mixed01
Create Date: 2026-12-12
"""
from alembic import op
import sqlalchemy as sa


revision = 'chk01'
down_revision = 'mixed01'
branch_labels = None
depends_on = None


def _column_exists(bind, table, column):
    return column in [c['name'] for c in sa.inspect(bind).get_columns(table)]


def upgrade():
    bind = op.get_bind()
    if not _column_exists(bind, 'events', 'checklist_skipped'):
        op.add_column('events', sa.Column('checklist_skipped', sa.Text(), nullable=True))


def downgrade():
    bind = op.get_bind()
    if _column_exists(bind, 'events', 'checklist_skipped'):
        op.drop_column('events', 'checklist_skipped')
