"""Add Organiser table

Revision ID: org001
Revises: eval01
Create Date: 2026-12-26 10:30:00.000000

Creates the organisers table to support multiple independent organisers (Veranstalter)
per Club (Verein), each with their own Bexio customer ID.

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'org001'
down_revision = 'eval01'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'organisers',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('club_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('slug', sa.String(length=100), nullable=False),
        sa.Column('bexio_customer_id', sa.Integer(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default='1'),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('created_by_id', sa.Integer(), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(['club_id'], ['clubs.id'], name='fk_organisers_club_id'),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], name='fk_organisers_created_by_id'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('club_id', 'slug', name='uq_organiser_club_slug'),
    )

    # Create index on club_id for efficient queries
    op.create_index(op.f('ix_organisers_club_id'), 'organisers', ['club_id'], unique=False)


def downgrade():
    op.drop_index(op.f('ix_organisers_club_id'), table_name='organisers')
    op.drop_table('organisers')
