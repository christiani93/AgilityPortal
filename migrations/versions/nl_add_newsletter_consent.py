"""Reconcile newsletter consent columns on people (koordiniert mit AdminPortal).

Die 3 Spalten (newsletter_consent, newsletter_consent_at, newsletter_doi_confirmed)
wurden vom AdminPortal am 2026-12-06 direkt per ALTER in der geteilten DB
xahizivi_main angelegt (ausserhalb von Alembic). Diese Migration bringt den
Alembic-Verlauf wieder in Deckung, OHNE auf Prod einen Duplicate-Column-Fehler
auszulösen: jede Spalte wird NUR hinzugefügt, wenn sie laut Inspector fehlt.
→ Auf Prod ein No-op; ein frischer DB-Aufbau aus den Migrationen erhält sie.

Revision ID: nl001
Revises: m03001
Create Date: 2026-12-06 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'nl001'
down_revision = 'm03001'
branch_labels = None
depends_on = None


_COLS = {
    'newsletter_consent': sa.Column('newsletter_consent', sa.Boolean(), nullable=False, server_default='0'),
    'newsletter_consent_at': sa.Column('newsletter_consent_at', sa.DateTime(), nullable=True),
    'newsletter_doi_confirmed': sa.Column('newsletter_doi_confirmed', sa.Boolean(), nullable=False, server_default='0'),
}


def _existing_columns():
    bind = op.get_bind()
    return {c['name'] for c in sa.inspect(bind).get_columns('people')}


def upgrade():
    have = _existing_columns()
    for name, col in _COLS.items():
        if name not in have:
            op.add_column('people', col)


def downgrade():
    # Spalten gehören konzeptionell dem AdminPortal (Brevo-Sync) → bewusst NICHT
    # droppen, um dessen Betrieb nicht zu brechen.
    pass
