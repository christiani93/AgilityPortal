"""Merge der beiden offenen Heads: Edelweiss-Restore (49dbf5dfe881) + WM-Quali/Organiser (wm_quali_01)

Revision ID: merge01
Revises: 49dbf5dfe881, wm_quali_01
Create Date: 2026-12-26

Beide Heads zweigen von eval01 ab (Edelweiss-Finals-Restore vs. Organiser-Modell +
WM-Quali-Kette). Diese Merge-Migration führt sie zu einem einzigen Head zusammen,
damit `flask db upgrade` (ohne explizites Ziel) im Deploy-Script wieder funktioniert.
Kein Schema-Change — reine Zusammenführung.
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'merge01'
down_revision = ('49dbf5dfe881', 'wm_quali_01')
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
