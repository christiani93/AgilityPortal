"""restore: Edelweiss Finals to Template 3

Revision ID: 49dbf5dfe881
Revises: eval01
Create Date: 2026-12-26 09:11:58.961139

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.sql import text


# revision identifiers, used by Alembic.
revision = '49dbf5dfe881'
down_revision = 'eval01'
branch_labels = None
depends_on = None


def upgrade():
    # Restore the 4 Agility Final runs to Template ID 3 (Edelweiss Classic)
    # Deleted on 2026-10-09 when switching to Team-Challenge, now back to classic format.
    # Each final is for all classes (class_level=0 is wildcard for all Klassen 1+2+3).

    # Get max sort_index for new runs
    bind = op.get_bind()

    # Idempotenz: wenn die 4 Finals schon existieren, nichts tun (Migration kann
    # nach einem früheren Teil-Deploy erneut laufen).
    existing = bind.execute(text(
        "SELECT COUNT(*) FROM event_template_runs "
        "WHERE template_id = 3 AND run_type = 'agility' AND is_final = 1 AND class_level = 0"
    )).scalar() or 0
    if existing >= 4:
        return

    result = bind.execute(text(
        "SELECT MAX(sort_index) FROM event_template_runs WHERE template_id = 3"
    ))
    max_sort = result.scalar() or 0
    sort_index = max_sort + 1

    # Insert 4 Final runs: Agility Final S/M/I/L
    for i, category in enumerate(['S', 'M', 'I', 'L']):
        op.execute(
            f"""INSERT INTO event_template_runs (template_id, run_type, category, class_level, is_final, sort_index)
               VALUES (3, 'agility', '{category}', 0, 1, {sort_index + i})"""
        )


def downgrade():
    # Remove the 4 restored Final runs
    op.execute(
        "DELETE FROM event_template_runs WHERE template_id = 3 AND run_type = 'agility' AND is_final = 1 AND class_level = 0"
    )
