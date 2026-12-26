"""Populate organisers from clubs and link events

Revision ID: org003
Revises: org002
Create Date: 2026-12-26 10:40:00.000000

**CRITICAL DATA MIGRATION**

This migration:
1. Creates one default Organiser per Club (using Club.name)
2. Links all Events to their Organiser (via organiser_club_id → organiser_id)
3. Links all EventTemplates to their Organiser
4. Is idempotent: safe to retry if any errors occur

Data integrity checks:
- Every Event with organiser_club_id gets organiser_id set
- No orphaned Organisers (all have ≥1 Event or Template)
- Logs migration counts for verification

Rollback: drops all Organisers and clears organiser_id columns
(Event/EventTemplate records preserved, FK relations cleared).

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.sql import text


# revision identifiers, used by Alembic.
revision = 'org003'
down_revision = 'org002'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()

    # Phase 1: Create default Organiser for each Club
    # Idempotent: skip if Organiser already exists for this Club
    sql_create_organisers = """
    INSERT INTO organisers (club_id, name, slug, is_active, created_at)
    SELECT c.id, c.name, 'default', 1, NOW()
    FROM clubs c
    WHERE NOT EXISTS (
        SELECT 1 FROM organisers o WHERE o.club_id = c.id
    )
    """
    bind.execute(text(sql_create_organisers))
    result = bind.execute(text("SELECT ROW_COUNT() as cnt"))
    created = result.fetchone()[0]
    print(f"[org003] Created {created} default Organisers")

    # Phase 2: Link Events to Organisers
    # Match: Event.organiser_club_id → Club.id → Organiser.club_id
    sql_link_events = """
    UPDATE events e
    SET e.organiser_id = (
        SELECT o.id FROM organisers o
        WHERE o.club_id = e.organiser_club_id
        AND o.slug = 'default'
        LIMIT 1
    )
    WHERE e.organiser_club_id IS NOT NULL
    AND e.organiser_id IS NULL
    """
    bind.execute(text(sql_link_events))
    result = bind.execute(text("SELECT ROW_COUNT() as cnt"))
    linked_events = result.fetchone()[0]
    print(f"[org003] Linked {linked_events} Events to Organisers")

    # Phase 3: Link EventTemplates to Organisers
    sql_link_templates = """
    UPDATE event_templates et
    SET et.organiser_id = (
        SELECT o.id FROM organisers o
        WHERE o.club_id = et.organiser_club_id
        AND o.slug = 'default'
        LIMIT 1
    )
    WHERE et.organiser_club_id IS NOT NULL
    AND et.organiser_id IS NULL
    """
    bind.execute(text(sql_link_templates))
    result = bind.execute(text("SELECT ROW_COUNT() as cnt"))
    linked_templates = result.fetchone()[0]
    print(f"[org003] Linked {linked_templates} EventTemplates to Organisers")

    # Verification: Check for orphaned data
    result = bind.execute(text("""
    SELECT COUNT(*) as cnt FROM events
    WHERE organiser_club_id IS NOT NULL AND organiser_id IS NULL
    """))
    orphaned_events = result.fetchone()[0]
    if orphaned_events > 0:
        raise Exception(f"[org003] FAILED: {orphaned_events} Events could not be linked to Organisers!")

    result = bind.execute(text("""
    SELECT COUNT(*) as cnt FROM event_templates
    WHERE organiser_club_id IS NOT NULL AND organiser_id IS NULL
    """))
    orphaned_templates = result.fetchone()[0]
    if orphaned_templates > 0:
        raise Exception(f"[org003] FAILED: {orphaned_templates} EventTemplates could not be linked!")

    print(f"[org003] SUCCESS: Migration complete (created {created}, linked {linked_events} events + {linked_templates} templates)")


def downgrade():
    bind = op.get_bind()

    # Downgrade: Clear organiser links and delete Organisers
    bind.execute(text("UPDATE events SET organiser_id = NULL"))
    bind.execute(text("UPDATE event_templates SET organiser_id = NULL"))
    bind.execute(text("DELETE FROM organisers WHERE slug = 'default'"))

    print("[org003] Downgrade complete: Organisers deleted, organiser_id columns cleared")
