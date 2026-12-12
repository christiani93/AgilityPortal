"""events: tkamo_bemerkungen (Freitext "Bemerkungen" aus TKAMO-Import, z.B. Best-of-Day-Hinweis)

Revision ID: tkbem01
Revises: chk01
Create Date: 2026-12-12
"""
from alembic import op
import sqlalchemy as sa


revision = 'tkbem01'
down_revision = 'chk01'
branch_labels = None
depends_on = None


def _column_exists(bind, table, column):
    return column in [c['name'] for c in sa.inspect(bind).get_columns(table)]


def upgrade():
    bind = op.get_bind()
    if not _column_exists(bind, 'events', 'tkamo_bemerkungen'):
        op.add_column('events', sa.Column('tkamo_bemerkungen', sa.Text(), nullable=True))


def downgrade():
    bind = op.get_bind()
    if _column_exists(bind, 'events', 'tkamo_bemerkungen'):
        op.drop_column('events', 'tkamo_bemerkungen')
