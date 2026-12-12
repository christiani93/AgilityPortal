"""event_runs: category / class_level NULL-bar für gemischte Läufe (Open Best of Day)

Ermöglicht EINEN gemischten Lauf ohne feste Kategorie/Klasse (category/class_level
= NULL). Der Unique-Constraint uq_event_run bleibt unverändert; NULLs sind in
MySQL/SQLite distinkt, daher ist der Constraint bei Mixed-Läufen nicht restriktiv.

Revision ID: mixed01
Revises: oldie01
Create Date: 2026-12-12
"""
from alembic import op
import sqlalchemy as sa


revision = 'mixed01'
down_revision = 'oldie01'
branch_labels = None
depends_on = None


def _is_nullable(bind, table, column):
    for c in sa.inspect(bind).get_columns(table):
        if c['name'] == column:
            return bool(c.get('nullable'))
    return False


def upgrade():
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == 'mysql':
        # MySQL: in-place MODIFY, idempotent-geschützt (erneuter Lauf no-op).
        if not _is_nullable(bind, 'event_runs', 'category'):
            op.execute("ALTER TABLE event_runs MODIFY COLUMN category VARCHAR(5) NULL")
        if not _is_nullable(bind, 'event_runs', 'class_level'):
            op.execute("ALTER TABLE event_runs MODIFY COLUMN class_level INTEGER NULL")
    else:
        # SQLite & andere: batch-Mode (re-create-table) übernimmt den bestehenden
        # uq_event_run-Constraint automatisch.
        with op.batch_alter_table('event_runs') as batch_op:
            batch_op.alter_column('category',
                                  existing_type=sa.String(length=5), nullable=True)
            batch_op.alter_column('class_level',
                                  existing_type=sa.Integer(), nullable=True)


def downgrade():
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == 'mysql':
        op.execute("ALTER TABLE event_runs MODIFY COLUMN category VARCHAR(5) NOT NULL")
        op.execute("ALTER TABLE event_runs MODIFY COLUMN class_level INTEGER NOT NULL")
    else:
        with op.batch_alter_table('event_runs') as batch_op:
            batch_op.alter_column('category',
                                  existing_type=sa.String(length=5), nullable=False)
            batch_op.alter_column('class_level',
                                  existing_type=sa.Integer(), nullable=False)
