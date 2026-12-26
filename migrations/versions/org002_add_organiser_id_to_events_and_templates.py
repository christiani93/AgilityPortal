"""Add organiser_id FK to events and event_templates

Revision ID: org002
Revises: org001
Create Date: 2026-12-26 10:35:00.000000

Adds organiser_id FK column (nullable) to events and event_templates tables.
organiser_club_id is kept for backward compatibility and will be dropped in Phase D.

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'org002'
down_revision = 'org001'
branch_labels = None
depends_on = None


def upgrade():
    # Add organiser_id column to events table
    op.add_column('events', sa.Column('organiser_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_events_organiser_id', 'events', 'organisers', ['organiser_id'], ['id'])
    op.create_index(op.f('ix_events_organiser_id'), 'events', ['organiser_id'], unique=False)

    # Add organiser_id column to event_templates table
    op.add_column('event_templates', sa.Column('organiser_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_event_templates_organiser_id', 'event_templates', 'organisers', ['organiser_id'], ['id'])
    op.create_index(op.f('ix_event_templates_organiser_id'), 'event_templates', ['organiser_id'], unique=False)


def downgrade():
    op.drop_index(op.f('ix_event_templates_organiser_id'), table_name='event_templates')
    op.drop_constraint('fk_event_templates_organiser_id', 'event_templates', type_='foreignkey')
    op.drop_column('event_templates', 'organiser_id')

    op.drop_index(op.f('ix_events_organiser_id'), table_name='events')
    op.drop_constraint('fk_events_organiser_id', 'events', type_='foreignkey')
    op.drop_column('events', 'organiser_id')
