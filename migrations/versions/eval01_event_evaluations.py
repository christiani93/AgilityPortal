"""events: evaluations (Sonderwertungen SKBS-SM / FMBB-Quali / BCCS-SM einzeln oder kombiniert aktivierbar)

Revision ID: eval01
Revises: tkbem01
Create Date: 2026-12-19
"""
from alembic import op
import sqlalchemy as sa


revision = 'eval01'
down_revision = 'tkbem01'
branch_labels = None
depends_on = None


def _column_exists(bind, table, column):
    return column in [c['name'] for c in sa.inspect(bind).get_columns(table)]


def upgrade():
    bind = op.get_bind()
    if not _column_exists(bind, 'events', 'evaluations'):
        op.add_column('events', sa.Column('evaluations', sa.Text(), nullable=True))


def downgrade():
    bind = op.get_bind()
    if _column_exists(bind, 'events', 'evaluations'):
        op.drop_column('events', 'evaluations')
