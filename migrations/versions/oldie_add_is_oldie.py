"""Add dogs.is_oldie (Oldie als zusaetzliche Klasse; TKAMO-Lizenzcheck-Ausschluss).

Oldie-Hunde (TKAMO-Sonderklasse fuer aeltere Hunde) starten in der Oldie-Klasse
statt in 1/2/3 und duerfen laut Weisung 2027 §2.2.2 NICHT im Lizenzcheck-Upload
stehen. Dieses Flag ist die Portal-seitige Datenquelle dafuer (gesetzt in der
Klassen-Verwaltung, DogClassForm).

Idempotent (wie nl001): die Spalte wird NUR hinzugefuegt, wenn sie laut Inspector
fehlt — so ist ein erneutes Upgrade auf einer DB, in der die Spalte bereits
existiert, ein No-op (shared MySQL xahizivi_main).

Revision ID: oldie01
Revises: nl001
Create Date: 2026-12-07 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'oldie01'
down_revision = 'nl001'
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return column in {c["name"] for c in inspector.get_columns(table)}


def upgrade():
    if not _has_column("dogs", "is_oldie"):
        op.add_column(
            "dogs",
            sa.Column("is_oldie", sa.Boolean(), nullable=False, server_default="0"),
        )


def downgrade():
    if _has_column("dogs", "is_oldie"):
        op.drop_column("dogs", "is_oldie")
